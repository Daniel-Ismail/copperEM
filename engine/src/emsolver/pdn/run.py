"""PDN impedance seen by a load: decaps + VRM + plane capacitance in parallel, in series with the
plane's higher cavity modes (spreading inductance and resonances) between them and the load.

This is the M1 lumped-plus-cavity model: decaps are lumped at one node, the plane is the
bounding rectangle of the rail's largest fill. Both simplifications are reported as warnings
or in the manifest; a full multi-port plane model is later work.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field

import numpy as np

from ..constants import C0
from ..model import Board
from ..notes import UNVALIDATED, Note
from .cavity import CavityPlane, plane_capacitance, z_cavity
from .elements import Decap, Vrm, z_decap, z_vrm

ESL_CORNERS = (0.8, 1.2)
DERATE_CORNERS = (0.8, 1.1)
EPS_CORNERS = (0.95, 1.05)
IRREGULAR_FILL = 0.90


@dataclass
class PdnResult:
    f: np.ndarray
    z: np.ndarray  # |Z|, ohm (nominal)
    z_lo: np.ndarray  # envelope over tolerance corners
    z_hi: np.ndarray
    z_target: float
    f_max: float
    markers: dict[str, tuple[float, float] | None]  # M1 first violation, M2 at f_max, M3 first cavity mode
    unconfirmed: list[str]
    warnings: list[str]
    z_complex: np.ndarray = field(default_factory=lambda: np.zeros(0, complex))
    plane: CavityPlane | None = None
    ref_net: str = ""
    decaps: list[Decap] = field(default_factory=list)  # the models used, with their sources
    vrm: Vrm | None = None


def _shoelace(ring) -> float:
    s = 0.0
    for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]):
        s += x0 * y1 - x1 * y0
    return abs(s) / 2


def find_plane(board: Board, net: str, ref_net: str, port_ref: str) -> tuple[CavityPlane | None, list[str]]:
    """Rectangular cavity for the rail's largest fill and the nearest reference-net fill."""
    warnings: list[str] = []
    zones = [z for z in board.zones if z.net == net and z.filled]
    if not zones:
        return None, [Note(f"no plane found for {net}: cavity model skipped (lumped model only)", UNVALIDATED)]
    plane_zone = max(zones, key=lambda z: sum(_shoelace(r) for r in z.filled))
    st = board.stackup
    li = st.index(plane_zone.layer)
    refs = [z for z in board.zones if z.net == ref_net and z.filled and z.layer != plane_zone.layer]
    if not refs:
        return None, [Note(f"no plane found for {ref_net} next to {net}: cavity model skipped (lumped model only)",
                           UNVALIDATED)]
    ref_zone = min(refs, key=lambda z: (abs(st.index(z.layer) - li), st.index(z.layer)))
    lj = st.index(ref_zone.layer)
    pts = np.array([p for r in plane_zone.filled for p in r])
    x0, y0 = pts.min(axis=0)
    x1, y1 = pts.max(axis=0)
    a, b = x1 - x0, y1 - y0
    area = sum(_shoelace(r) for r in plane_zone.filled)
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
    return CavityPlane(float(a), float(b), float(d), float(eps), float(tan_d), port, ext, float(area), t_cu), warnings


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


def _z_total(f, decaps, vrm, plane, esl_s=1.0, der_s=1.0, eps_s=1.0):
    w = 2 * np.pi * f
    y = 1.0 / z_vrm(vrm, f)
    for d in decaps:
        y = y + 1.0 / z_decap(d, f, esl_s, der_s)
    if plane is not None:
        y = y + 1j * w * plane_capacitance(plane, eps_s)
        return 1.0 / y + z_cavity(plane, f, eps_scale=eps_s)
    return 1.0 / y


def run_pdn(board: Board, net: str, ref_net: str, port_ref: str, decaps: list[Decap], vrm: Vrm, v_rail: float,
            ripple: float, load_step: float, f_max: float, f: np.ndarray | None = None) -> PdnResult:
    check_pdn(board, net, ref_net, port_ref)
    f = np.logspace(5, 9, 321) if f is None else np.asarray(f, dtype=np.float64)
    plane, warnings = find_plane(board, net, ref_net, port_ref)
    z_target = v_rail * ripple / load_step
    zc = _z_total(f, decaps, vrm, plane)
    z = np.abs(zc)
    corners = [np.abs(_z_total(f, decaps, vrm, plane, e, dr, ep))
               for e, dr, ep in itertools.product(ESL_CORNERS, DERATE_CORNERS, EPS_CORNERS)]
    stack = np.vstack([z, *corners])
    over = np.flatnonzero((z > z_target) & (f <= f_max))
    m1 = (float(f[over[0]]), float(z[over[0]])) if len(over) else None
    m2 = (float(f_max), float(np.abs(_z_total(np.array([f_max]), decaps, vrm, plane))[0]))
    m3 = None
    if plane is not None:
        f10 = C0 / (2 * max(plane.a, plane.b) * np.sqrt(plane.eps_r))
        m3 = (float(f10), float(np.abs(_z_total(np.array([f10]), decaps, vrm, plane))[0]))
    unconfirmed = [d.name for d in decaps if not d.confirmed]
    if vrm.source in ("default", "ai_extracted"):
        unconfirmed.append("VRM model")
    return PdnResult(f, z, stack.min(axis=0), stack.max(axis=0), z_target, f_max, {"M1": m1, "M2": m2, "M3": m3},
                     unconfirmed, warnings, zc, plane, ref_net, list(decaps), vrm)
