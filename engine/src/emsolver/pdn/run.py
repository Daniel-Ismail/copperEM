"""PDN impedance seen by a load: decaps + VRM + plane capacitance in parallel, in series with the
plane's higher cavity modes (spreading inductance and resonances) between them and the load.

This is the M1 lumped-plus-cavity model: decaps are lumped at one node, the plane is the
bounding rectangle of the rail's largest fill. Both simplifications are reported as warnings
or in the manifest; a full multi-port plane model is later work.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from ..constants import C0
from ..model import Board, Zone
from ..notes import UNVALIDATED, Note
from .cavity import CavityPlane, plane_capacitance, z_cavity
from .elements import Decap, Vrm, z_decap, z_vrm
from .mounting import mount_l_validated

if TYPE_CHECKING:
    from .plane.run import PlaneQuality

ESL_CORNERS = (0.8, 1.2)
DERATE_CORNERS = (0.8, 1.1)
EPS_CORNERS = (0.95, 1.05)
CORNERS = tuple(itertools.product(ESL_CORNERS, DERATE_CORNERS, EPS_CORNERS))  # (ESL, derate, εr) scales per corner
IRREGULAR_FILL = 0.90
PEAK_RTOL = 1e-4  # every local maximum of |Z| and of the band's upper edge is refined to this frequency step
MAX_REFINE_ROUNDS = 60  # each round halves the step around every maximum: 2.9 % -> 1e-4 takes 9


@dataclass
class PdnResult:
    f: np.ndarray
    z: np.ndarray  # |Z|, ohm (nominal)
    z_lo: np.ndarray  # envelope over tolerance corners
    z_hi: np.ndarray
    z_target: float
    f_max: float
    markers: dict[str, tuple[float, float] | None]  # M1 worst point of the first band over target, M2 at f_max, M3 first mode
    unconfirmed: list[str]
    warnings: list[str]
    z_complex: np.ndarray = field(default_factory=lambda: np.zeros(0, complex))
    plane: CavityPlane | None = None
    ref_net: str = ""
    decaps: list[Decap] = field(default_factory=list)  # the models used, with their sources
    vrm: Vrm | None = None
    plane_layers: tuple[str, str] | None = None  # (rail plane, reference plane) of the cavity, None without one
    plane_adjacent: bool | None = None  # no other copper layer between the two plane layers in the stackup
    mounts: list[dict] = field(default_factory=list)  # per-ref mounting L records (decap_detect.mount_dicts)
    mount_validated: tuple[bool, str] | None = None  # mounting.mount_l_validated() when the ESL is split
    # the plane model's (pdn.plane.run.run_pdn_plane); the legacy model leaves them at these defaults
    model: str = "cavity"  # "2d": the plane model; "cavity": this module's lumped node plus rectangular cavity
    # per port in Z_board: {name, kind, ref, xy_mm, layer, n_vias, connection: "vias" | "on_plate" | "path"}, a
    # path port's also path_mm, path_r_ohm, path_l_h, entries, shared_with (plane/run.py _port_rows)
    ports: list[dict] = field(default_factory=list)
    z_board_key: str | None = None  # cache key of the plane model behind Z_board (touchstone, plane map, full-wave)
    effectiveness: list[dict] = field(default_factory=list)  # network.effectiveness rows at the cursor (M1, or f_max)
    quality: PlaneQuality | None = None
    legacy_z: np.ndarray | None = None  # |Z| of the legacy model on f (the A/B curve)
    other_loads: dict[str, np.ndarray] = field(default_factory=dict)  # |Z| at the other load ports on f
    # plane.validated.plane_model_validated(), and paths_validated() with it for a run with path islands or bridges
    # (plane/run.py: both must hold, _both)
    validated: tuple[bool, str] | None = None
    # the plane model's cavities, {upper, lower, rail_layer, ref_layer, d, eps_r, tan_d, area, bbox: [x0, y0, x1, y1]}
    # (m, m^2), for the findings and the report without the cache
    cavities: list[dict] = field(default_factory=list)
    # complex current through each element per 1 A into the load on f ("VRM", each decap group by name, "Plane C": they
    # sum to 1): the plane model's (network.element_currents); the legacy model's come from pdn.planemap.current_shares
    shares: dict[str, np.ndarray] = field(default_factory=dict)
    # the full-wave check behind the run (plane.run._fullwave, spec §6.4-§6.6, §7.3), None without one: {key, mode,
    # stale, used, f_lo, f_top, r_t, ports, runs, cells, rung_down, validated: [ok, why], comparison: None | {peaks,
    # max_db, at_hz, passed, band, worst, peak_tol, db_tol, causes}, source: per f "2d" | "fullwave" (None unless used),
    # notes}
    fullwave: dict | None = None


def _shoelace(ring) -> float:
    s = 0.0
    for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]):
        s += x0 * y1 - x1 * y0
    return abs(s) / 2


def find_plane_zone(board: Board, net: str) -> Zone | None:
    """The net's largest filled zone (teardrops are none): its layer is the plane layer, its bounding box the cavity."""
    zones = [z for z in board.zones if z.net == net and z.pours]
    return max(zones, key=lambda z: sum(_shoelace(r) for r in z.pours)) if zones else None


def _plane_zones(board: Board, net: str, ref_net: str) -> tuple[Zone | None, Zone | None]:
    """(rail plane zone, reference zone): the rail's largest fill and the reference-net fill on the nearest other
    layer (ties: the upper layer). Either is None when missing."""
    plane_zone = find_plane_zone(board, net)
    if plane_zone is None:
        return None, None
    st = board.stackup
    li = st.index(plane_zone.layer)
    refs = [z for z in board.zones if z.net == ref_net and z.pours and z.layer != plane_zone.layer]
    if not refs:
        return plane_zone, None
    return plane_zone, min(refs, key=lambda z: (abs(st.index(z.layer) - li), st.index(z.layer)))


def plane_layers(board: Board, net: str, ref_net: str) -> tuple[str, str] | None:
    """(rail plane layer, reference plane layer) of the cavity find_plane builds, or None if it builds none."""
    plane_zone, ref_zone = _plane_zones(board, net, ref_net)
    if plane_zone is None or ref_zone is None:
        return None
    return plane_zone.layer, ref_zone.layer


def find_plane(board: Board, net: str, ref_net: str, port_ref: str) -> tuple[CavityPlane | None, list[str]]:
    """Rectangular cavity for the rail's largest fill and the nearest reference-net fill."""
    plane, warnings, _ = find_plane_and_layers(board, net, ref_net, port_ref)
    return plane, warnings


def find_plane_and_layers(board: Board, net: str, ref_net: str, port_ref: str
                          ) -> tuple[CavityPlane | None, list[str], tuple[str, str] | None]:
    """find_plane plus the (rail plane layer, reference plane layer) of the cavity (plane_layers), or None with no
    cavity: one pass over the zones."""
    warnings: list[str] = []
    plane_zone, ref_zone = _plane_zones(board, net, ref_net)
    if plane_zone is None:
        return None, [Note(f"no plane found for {net}: cavity model skipped (lumped model only)", UNVALIDATED)], None
    if ref_zone is None:
        return None, [Note(f"no plane found for {ref_net} next to {net}: cavity model skipped (lumped model only)",
                           UNVALIDATED)], None
    st = board.stackup
    li = st.index(plane_zone.layer)
    lj = st.index(ref_zone.layer)
    pts = np.array([p for r in plane_zone.pours for p in r])
    x0, y0 = pts.min(axis=0)
    x1, y1 = pts.max(axis=0)
    a, b = x1 - x0, y1 - y0
    area = sum(_shoelace(r) for r in plane_zone.pours)
    if area < IRREGULAR_FILL * a * b:
        warnings.append(Note(f"cavity: rectangular approximation of irregular plane ({area / (a * b) * 100:.0f} % "
                             "of its bounding box is copper)", UNVALIDATED))
    lo, hi = sorted((li, lj))
    diel = st.dielectrics[lo:hi]
    d = st.z_between(plane_zone.layer, ref_zone.layer)
    t_d = sum(x.thickness for x in diel)
    eps = t_d / sum(x.thickness / x.eps_r for x in diel)
    tan_d = sum(x.thickness * x.loss_tangent for x in diel) / t_d
    port_pads = [p for p in board.pads if p.ref == port_ref and p.net == net]
    if port_pads:
        px = np.array([p.center for p in port_pads])
        cx, cy = px.mean(axis=0)
        ext = float(max(np.ptp(px[:, 0]), np.ptp(px[:, 1]), 1e-3))
    else:
        warnings.append(Note(f"port {port_ref} has no pad on {net}: port placed at the plane centre", UNVALIDATED))
        cx, cy, ext = (x0 + x1) / 2, (y0 + y1) / 2, 1e-3
    port = (float(np.clip(cx - x0, 0, a)), float(np.clip(cy - y0, 0, b)))
    t_cu = min(st.layer(plane_zone.layer).thickness, st.layer(ref_zone.layer).thickness)
    return (CavityPlane(float(a), float(b), float(d), float(eps), float(tan_d), port, ext, float(area), t_cu,
                        (float(x0), float(y0))), warnings, (plane_zone.layer, ref_zone.layer))


def check_pdn(board: Board, net: str, ref_net: str, port_ref: str) -> None:
    """Raise DcSetupError (close matches suggested) if the reference net or the port does not
    match the board. A wrong ref_net would otherwise find no decaps and no cavity and still
    produce a curve."""
    from ..dc.network import DcSetupError
    from ..dc.run import _suggest

    if ref_net not in board.nets:
        raise DcSetupError(f"net '{ref_net}' not found on the board{_suggest(ref_net, board.nets)}")
    if ref_net == net:
        raise DcSetupError(f"ref_net '{ref_net}' is the rail's own net: give the return net (e.g. GND)")
    refs = sorted({p.ref for p in board.pads} | {f.ref for f in board.footprints})
    if port_ref not in refs:
        on_net = sorted({p.ref for p in board.pads if p.net == net})
        raise DcSetupError(f"port {port_ref} not found on the board"
                           f"{_suggest(port_ref, on_net + [r for r in refs if r not in on_net])}")
    if not any(p.ref == port_ref and p.net == net for p in board.pads):
        nets = sorted({p.net for p in board.pads if p.ref == port_ref and p.net})
        raise DcSetupError(f"port {port_ref} has no pad on net '{net}' (its nets: {', '.join(nets) or 'none'})")


def _y_lumped(f, decaps, vrm, plane, esl_s=1.0, der_s=1.0, eps_s=1.0):
    """Admittance of the lumped node: VRM, decaps and plane capacitance in parallel."""
    w = 2 * np.pi * f
    y = 1.0 / z_vrm(vrm, f)
    for d in decaps:
        y = y + 1.0 / z_decap(d, f, esl_s, der_s)
    if plane is not None:
        y = y + 1j * w * plane_capacitance(plane, eps_s)
    return y


def _z_total(f, decaps, vrm, plane, esl_s=1.0, der_s=1.0, eps_s=1.0):
    z = 1.0 / _y_lumped(f, decaps, vrm, plane, esl_s, der_s, eps_s)
    return z + z_cavity(plane, f, eps_scale=eps_s) if plane is not None else z


ZOf = Callable[[np.ndarray, float, float, float], np.ndarray]  # z_of(f, esl_scale, derate_scale, eps_scale) -> Z (f,)


def legacy_z_of(decaps, vrm, plane) -> ZOf:
    """The legacy model's Z(f) at a tolerance corner, as _sweep and _refine_peaks take it."""
    return lambda f, esl_s, der_s, eps_s: _z_total(f, decaps, vrm, plane, esl_s, der_s, eps_s)


def _sweep(f, z_of: ZOf, corners=CORNERS) -> tuple[np.ndarray, np.ndarray]:
    """Nominal Z and |Z| at every tolerance corner (rows: `corners`, (ESL, derate, εr) scales; none gives (0, len(f))),
    at frequencies f, from z_of (either model)."""
    rows = [np.abs(z_of(f, e, dr, ep)) for e, dr, ep in corners]
    return z_of(f, 1.0, 1.0, 1.0), (np.vstack(rows) if rows else np.zeros((0, len(f))))


def _local_maxima(z: np.ndarray) -> np.ndarray:
    """Interior indices where z is >= both neighbours and > at least one."""
    c, lo, hi = z[1:-1], z[:-2], z[2:]
    return np.flatnonzero((c >= lo) & (c >= hi) & ((c > lo) | (c > hi))) + 1


def _refine_peaks(f, zc, corners, z_of: ZOf, scales=CORNERS):
    """Add points around every local maximum of |Z| and of the band's upper edge until the
    frequency step there is below PEAK_RTOL. A grid of fixed density misses high-Q
    anti-resonances (a Q = 50 peak midway between two 80/decade points reads 44 % low), which
    would turn a violation into a pass. Each round puts a point midway (in log f) on each side of
    every maximum, so a maximum is bracketed ever tighter; new maxima that appear (two peaks
    closer than the grid step) are refined in turn. z_of and the corner `scales` as _sweep (corners its rows);
    with no corners the maxima are those of |Z| alone."""
    step = np.log1p(PEAK_RTOL)
    lf = np.log(f)
    for _ in range(MAX_REFINE_ROUNDS):
        z = np.abs(zc)
        upper = np.maximum(z, corners.max(axis=0)) if len(corners) else z
        peaks = np.union1d(_local_maxima(z), _local_maxima(upper))
        new = [(lf[i] + lf[j]) / 2 for i in peaks for j in (i - 1, i + 1) if abs(lf[j] - lf[i]) > step]
        if not new:
            break
        fn = np.exp(np.unique(new))
        zc_n, corners_n = _sweep(fn, z_of, scales)
        order = np.argsort(np.concatenate([f, fn]), kind="stable")
        f = np.concatenate([f, fn])[order]
        lf = np.log(f)
        zc = np.concatenate([zc, zc_n])[order]
        corners = np.concatenate([corners, corners_n], axis=1)[:, order]
    return f, zc, corners


def _first_violation(f, z, z_target, f_max) -> tuple[float, float] | None:
    """Worst point of the first frequency band (up to f_max) where |Z| exceeds the target."""
    over = (z > z_target) & (f <= f_max)
    if not over.any():
        return None
    i0 = int(np.argmax(over))
    end = np.flatnonzero(~over[i0:])
    i1 = i0 + (int(end[0]) if len(end) else len(over) - i0)
    k = i0 + int(np.argmax(z[i0:i1]))
    return float(f[k]), float(z[k])


def run_pdn(board: Board, net: str, ref_net: str, port_ref: str, decaps: list[Decap], vrm: Vrm, v_rail: float,
            ripple: float, load_step: float, f_max: float, f: np.ndarray | None = None, *,
            mounts: list[dict] | None = None, mount_warnings: list[str] = ()) -> PdnResult:
    """|Z(f)| at the port on f (default 1e5..1e9 Hz, 80 points per decade) plus refined points
    around every peak. M1 is the worst point of the first band over Z_target up to f_max.
    `mounts` / `mount_warnings`: from decap_detect.decaps_with_mounting when the rail's ESL is split (switch
    computed_mount_l); None (switch off) leaves the result as before."""
    check_pdn(board, net, ref_net, port_ref)
    f = np.logspace(5, 9, 321) if f is None else np.unique(np.asarray(f, dtype=np.float64))
    plane, warnings, layers = find_plane_and_layers(board, net, ref_net, port_ref)
    z_target = v_rail * ripple / load_step
    z_of = legacy_z_of(decaps, vrm, plane)
    f, zc, corners = _refine_peaks(f, *_sweep(f, z_of), z_of)
    z = np.abs(zc)
    stack = np.vstack([z, corners])
    m1 = _first_violation(f, z, z_target, f_max)
    m2 = (float(f_max), float(np.abs(_z_total(np.array([f_max]), decaps, vrm, plane))[0]))
    m3 = None
    if plane is not None:
        f10 = C0 / (2 * max(plane.a, plane.b) * np.sqrt(plane.eps_r))
        m3 = (float(f10), float(np.abs(_z_total(np.array([f10]), decaps, vrm, plane))[0]))
    unconfirmed = [d.name for d in decaps if not d.confirmed]
    if vrm.source in ("default", "ai_extracted"):
        unconfirmed.append("VRM model")
    adjacent = None if layers is None else abs(board.stackup.index(layers[0]) - board.stackup.index(layers[1])) == 1
    validated = None
    if mounts is not None:
        validated = mount_l_validated()
        warnings = warnings + list(mount_warnings)
    return PdnResult(f, z, stack.min(axis=0), stack.max(axis=0), z_target, f_max, {"M1": m1, "M2": m2, "M3": m3},
                     unconfirmed, warnings, zc, plane, ref_net, list(decaps), vrm, layers, adjacent,
                     list(mounts or []), validated)
