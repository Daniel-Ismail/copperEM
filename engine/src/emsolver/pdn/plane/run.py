"""run_pdn_plane: one rail's PDN run on the plane model (spec §5, §7.3, §9; Task 12, carries C12.1-C12.10).

Orchestration, cache and run quality only; the physics is in the modules it calls (cavities, ports, branch, mesh,
nearfield, direct, modal, network).

The run.
1. Cavities (find_cavities). None: the legacy lumped model (pdn.run.run_pdn) with its notes, find_cavities' note
   first (Review Focus 3).
2. Ports and stitches (find_ports: decaps in the order of the groups' refs, loads, the VRM), each port's branch
   network (port_branches), the cell size h = auto_h(cavities, ports, stitches, f_top) (f_top the sweep's top).
3. Meshes. build_system at h and at h/2, each with its near-field correction computed once (near_correction; its
   notes kept, its ΔL passed to every solve; overlapping barrels are a DcSetupError naming both vias). h/2 is skipped,
   with an UNVALIDATED note naming h and the unknown count, when its unknowns would pass UNKNOWN_CAP (estimated as 4x
   those at h first), when a port branch would go non-passive (spec §5.2: the port's branch inductance, its plate
   segments and its columns' near-field correction at h/2, l_p + diag(plate_l) + ΔL_pp, not positive definite), when
   the stitch runs' inductance diag(run_l) + Λ_rr is not positive definite (modal.py's passivity condition), or when
   the modal model at h/2 is not passive. The sign-off mesh is h/2 when it runs (h then only gives the convergence
   check), else h.
4. The field model per mesh: modal.build_modal (tol MODAL_TOL); not passive (ModalModel.ok False): direct solves at
   every frequency (direct.z_vias_direct).
5. Sweep. Z_board (network.z_board, kept ports) at each εr scale of the corners, the elements attached per ESL and
   derate corner (network.z_elements, z_in), on pdn.run's grid with its peak refinement and corners (pdn.run._sweep,
   _refine_peaks: the legacy model's helpers, taking this model's z_of). The sign-off port is spec.port_ref; a
   sign-off port left out of Z_board gives the legacy model with an UNVALIDATED note naming why.
6. Guard (spec §5.4). Z_in at the sign-off port with the nominal elements, and Z_board's self term there less its
   plane capacitance 1 / (j w C), from the modal model against direct solves, at the check frequencies F_GUARD within
   the sweep, f_max and every refined peak of the nominal |Z_in|, each at the εr scales 0.95, 1 and 1.05: the worst
   relative difference must stay within GUARD_TOL. Over it: the model is rebuilt at MODAL_TOL / 10 and the sweep and
   the guard run again; over it again: direct solves at every frequency (a CAUTION note). The direct solves are kept
   with the mesh, so an element-only re-run solves only at check frequencies it has not seen. The h mesh of the
   convergence check follows the sign-off mesh's remedy (the same tol, or direct solves).
7. Convergence (spec §5.6): |Z_in| (nominal) at h on the sign-off curve's frequencies up to f_max, its peaks refined:
   delta = the largest relative difference of |Z_in|, peak_shift = the largest relative distance from a peak of
   either curve (up to f_max) to the nearest of the other's (inf when only one has peaks). Converged when delta <=
   CONV_DZ and peak_shift <= CONV_PEAK; otherwise, or when h/2 was skipped, not converged (UNVALIDATED note).
8. Markers. M1 the worst point of the first band over Z_target up to f_max; M2 at f_max; M3 the first local maximum
   of the nominal |Z_board| self term at the sign-off port above M3_F_MIN, refined to PEAK_RTOL, with |Z_in| there
   (None when there is none in the sweep). Effectiveness (network.effectiveness) at the cursor (M1, else f_max), with
   Z_board evaluated at F_LEFF, the cursor and M1 (C12.6). other_loads: |Z_in| at every other kept load port.
   legacy_z: the legacy model's |Z| on the same frequencies (the A/B curve).

Cache. A module-level LRU of CACHE_SIZE entries holds everything that does not depend on the elements: cavities,
ports, stitches, branches, the meshes with their near-field corrections, modal models and the guard's direct solves,
the legacy model's rectangle, the mount records. Key: a digest of the board's content (board sha256, stackup, pads,
tracks, arcs, vias, zones, footprints: a board changed in memory gets its own entry), net, ref_net, the ports' roles
(ports._roles: decaps' refs, loads, VRM) and f_top. An element-only change (C, ESR, ESL, derate, n, VRM, the
corners) reuses it: no mesh and no modal model is built again. z_board_key is the entry's key.

Mounting. With the plane model the mounting is each port's branch network, always computed from geometry (spec §4.3;
the switch computed_mount_l is the legacy model's: with it off the run says so in an INFO note). Each decap part's
element therefore carries its body ESL (_element_decaps, R12.6): the project's esl_body_h when given, else the split's
or the package's; a typed total ESL (an esl_h override) is used whole with network.element_notes' CAUTION note.
PdnResult.decaps are these groups; legacy_z keeps the groups as given. PdnResult.mounts holds every decap part's mount
record (decap_detect.mount_dicts, the 3D view's loops), used_in_pdn False; mount_validated None.

BLAS threads are capped (threads.capped) for the run and plane_model_validated (C12.3). Progress, when given, gets
{"phase": "mesh" | "modes" | "sweep" | "converge", "step", "steps"}.

Units: SI (m, H, ohm, Hz); mm only in the ports' xy_mm.
"""

from __future__ import annotations

import hashlib
import math
import pickle
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field, replace

import numpy as np
import scipy.sparse as sp
from scipy.spatial import cKDTree

from ...dc import DcSetupError
from ...model import Board
from ...notes import CAUTION, INFO, UNVALIDATED, Note
from ...project import RailSpec
from ..cavity import CavityPlane
from ..decap_detect import body_esl, mount_dicts, override_confirmed
from ..elements import Decap, Vrm
from ..run import (
    PEAK_RTOL,
    PdnResult,
    _first_violation,
    _local_maxima,
    _refine_peaks,
    _sweep,
    _z_total,
    check_pdn,
    find_plane_and_layers,
    run_pdn,
)
from .branch import Branches, port_branches
from .cavities import Cavity, find_cavities
from .direct import z_vias_direct
from .mesh import PlaneSystem, auto_h, build_system
from .modal import ModalModel, _positive_definite, build_modal
from .nearfield import near_correction
from .network import (
    F_LEFF,
    effectiveness,
    element_notes,
    port_columns,
    z_board,
    z_elements,
    z_in,
)
from .ports import Port, Stitch, _roles, find_ports
from .threads import capped
from .validated import plane_model_validated

UNKNOWN_CAP = 2_000_000  # h/2 is skipped above this many unknowns
MODAL_TOL = 1e-3  # build_modal's mode cut; a guard miss rebuilds once at MODAL_TOL / 10
GUARD_TOL = 5e-3  # spec §5.4
GUARD_EPS = (0.95, 1.0, 1.05)  # the εr scales the guard checks (spec §5.4: the εr corners)
F_GUARD = (1e5, 1e6, 1e7, 1e8, 1e9)  # Hz: fixed check frequencies (those within the sweep), with f_max and the peaks
CONV_DZ = 0.03  # spec §5.6: max relative change of |Z_in| from h to h/2 up to f_max
CONV_PEAK = 0.01  # spec §5.6: max relative shift of a peak of |Z_in| up to f_max
M3_F_MIN = 1e6  # Hz: M3 is the first plane resonance above this
PROXIMITY_MIN = 4.0  # R11.4: same-cavity via pairs closer than this x sqrt(r_p r_q) are outside the validated range
NAMES_MAX = 5  # a note lists at most this many vias or pairs
CACHE_SIZE = 4


@dataclass
class PlaneQuality:
    h: float  # m: the mesh the convergence check compares against (the sign-off mesh when h/2 is skipped)
    h2: float | None  # m: h/2 when it ran (the sign-off mesh), else None
    delta: float | None  # max relative change of |Z_in| from h to h/2 up to f_max
    peak_shift: float | None  # max relative shift of a peak of |Z_in| up to f_max
    converged: bool
    modes: int  # modes of the sign-off mesh's modal model (0: swept with direct solves)
    guard_err: float  # worst relative modal-vs-direct difference at the check frequencies (0: direct solves)
    solve_s: float  # wall time of the run, s
    unknowns: int  # unknowns of the sign-off mesh


@dataclass
class _Field:
    """One mesh and its via-level Z: the modal model, or direct solves where model is None."""

    sys: PlaneSystem
    dl: sp.csr_matrix  # near_correction(sys), computed once
    near_notes: list[Note]  # its notes
    model: ModalModel | None = None
    tol: float = MODAL_TOL
    direct_z: dict[tuple[float, float], np.ndarray] = field(default_factory=dict)  # (f, eps) -> direct solve

    @property
    def unknowns(self) -> int:
        return len(self.sys.c_geom)

    def direct(self, f: float, eps: float) -> np.ndarray:
        """z_vias_direct at f and eps, kept for the next guard."""
        key = (float(f), float(eps))
        got = self.direct_z.get(key)
        if got is None:
            got = self.direct_z[key] = z_vias_direct(self.sys, key[0], key[1], dl=self.dl)
        return got

    @property
    def vp(self) -> int:
        return int((self.sys.port_of >= 0).sum())

    def z_vias(self, f: np.ndarray, eps: float) -> np.ndarray:
        """(F, Vp, Vp) via-level Z: the modal model's, or direct solves."""
        if self.model is not None:
            return self.model.z_vias(f, eps)
        out = np.empty((len(f), self.vp, self.vp), complex)
        for i, x in enumerate(f):
            out[i] = z_vias_direct(self.sys, float(x), eps, dl=self.dl)
        return out


@dataclass
class _Plane:
    """A cache entry: what an element-only change reuses (module docstring)."""

    key: str
    cavities: list[Cavity]
    notes: list[Note]  # geometry, mesh, near-field and modal notes, skipped h/2
    ports: list[Port] = field(default_factory=list)
    stitches: list[Stitch] = field(default_factory=list)
    branches: list[Branches | None] = field(default_factory=list)
    fine: _Field | None = None  # the sign-off mesh
    coarse: _Field | None = None  # h, when h/2 runs (the convergence check)
    h: float = 0.0
    legacy: tuple[CavityPlane | None, tuple[str, str] | None] = (None, None)  # the legacy model's rectangle, layers
    lock: threading.Lock = field(default_factory=threading.Lock)  # one run at a time (the guard's remedy changes it)


_CACHE: OrderedDict[str, _Plane] = OrderedDict()
_CACHE_LOCK = threading.Lock()


def clear_cache() -> None:
    """Forget every cached plane model (tests; a long-lived engine evicts by LRU)."""
    with _CACHE_LOCK:
        _CACHE.clear()


def _digest(board: Board) -> str:
    """sha256 of the board's content (module docstring: Cache); kept on the instance (Board is frozen)."""
    got = board.__dict__.get("_emsolver_plane_digest")
    if got is None:
        blob = pickle.dumps((board.sha256, board.stackup, board.pads, board.tracks, board.arcs, board.vias, board.zones,
                             board.footprints), protocol=5)
        got = board.__dict__.setdefault("_emsolver_plane_digest", hashlib.sha256(blob).hexdigest())
    return got


def _key(board: Board, spec: RailSpec, decap_refs: list[str], f_top: float) -> str:
    return hashlib.sha256(repr((_digest(board), spec.net, spec.ref_net, _roles(spec, decap_refs), f_top))
                          .encode()).hexdigest()


def run_pdn_plane(board: Board, spec: RailSpec, decaps: list[Decap], vrm: Vrm, z_target: float, f_max: float,
                  f: np.ndarray | None = None, progress: Callable[[dict], None] | None = None, *,
                  mounts: list[dict] | None = None, mount_warnings: list[str] = ()) -> PdnResult:
    """The rail's PDN result on the plane model (module docstring): Z_in at spec.port_ref with corners, markers, ports,
    effectiveness, run quality, the legacy curve, the other loads, the validation state. f: the sweep grid (default
    1e5..1e9 Hz, 80 per decade), refined around every peak. mounts / mount_warnings: pipeline.pdn_models', for the
    legacy model where the run falls back to it (no cavity; the sign-off port not in the plane model)."""
    t0 = time.perf_counter()
    check_pdn(board, spec.net, spec.ref_net, spec.port_ref)
    grid = np.logspace(5, 9, 321) if f is None else np.unique(np.asarray(f, dtype=np.float64))
    report = progress or (lambda _: None)
    decap_refs = [ref for d in decaps for ref in d.refs]
    with capped():
        validated = plane_model_validated()
        plane = _plane(board, spec, decap_refs, float(grid.max()), report)
        if not plane.cavities:
            return _legacy(board, spec, decaps, vrm, z_target, f_max, f, plane.notes, mounts, mount_warnings)
        kept, zb_notes = _kept(plane.fine, plane)
        if not any(plane.ports[i].ref == spec.port_ref for i in kept):
            why = Note(f"{spec.port_ref}, the sign-off port, is not in the plane model (see the notes before): "
                       "legacy lumped model used", UNVALIDATED)
            return _legacy(board, spec, decaps, vrm, z_target, f_max, f, [*plane.notes, *zb_notes, why], mounts,
                           mount_warnings)
        lo, hi = grid.min(), grid.max()
        grid = np.unique(np.concatenate([grid, [x for x in (F_LEFF, f_max) if lo <= x <= hi]]))  # C12.6
        with plane.lock:
            return _run(board, spec, decaps, vrm, z_target, f_max, grid, plane, kept, zb_notes, validated, report,
                        t0)


def _legacy(board, spec, decaps, vrm, z_target, f_max, f, notes, mounts, mount_warnings) -> PdnResult:
    """The legacy model's result (z_target exactly: v_rail = z_target, ripple = load_step = 1), `notes` first."""
    r = run_pdn(board, spec.net, spec.ref_net, spec.port_ref, decaps, vrm, z_target, 1.0, 1.0, f_max, f,
                mounts=mounts, mount_warnings=mount_warnings)
    r.warnings = list(dict.fromkeys([*notes, *r.warnings]))
    return r


# ---- the element-independent part: cavities, ports, meshes, field models (cached) --------------------------------

def _plane(board: Board, spec: RailSpec, decap_refs: list[str], f_top: float, report) -> _Plane:
    key = _key(board, spec, decap_refs, f_top)
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            _CACHE.move_to_end(key)
            return hit
    plane = _build(board, spec, decap_refs, f_top, key, report)
    with _CACHE_LOCK:
        _CACHE[key] = plane
        while len(_CACHE) > CACHE_SIZE:
            _CACHE.popitem(last=False)
    return plane


def _build(board: Board, spec: RailSpec, decap_refs: list[str], f_top: float, key: str, report) -> _Plane:
    net, ref_net = spec.net, spec.ref_net
    cavities, notes = find_cavities(board, net, ref_net)
    if not cavities:
        return _Plane(key, [], list(notes))
    ports, stitches, port_notes = find_ports(board, spec, cavities, decap_refs)
    notes = [*notes, *port_notes, *_vrm_note(spec, decap_refs)]
    branches = [port_branches(board, p, net, ref_net, cavities) for p in ports]
    notes += [b.note for b in branches if b is not None and b.note is not None]
    h = auto_h(cavities, ports, stitches, f_top)
    report({"phase": "mesh", "step": 0, "steps": 2})
    coarse = _mesh(cavities, ports, stitches, h, net)
    report({"phase": "mesh", "step": 1, "steps": 2})
    fine, skip = _half(cavities, ports, stitches, branches, h, coarse.unknowns, net)
    report({"phase": "mesh", "step": 2, "steps": 2})
    meshes = [fine, coarse] if fine is not None else [coarse]
    model_notes: list[Note] = []
    for k, fld in enumerate(meshes):
        report({"phase": "modes", "step": k, "steps": len(meshes)})
        fld.model, got = _model(fld, f_top, MODAL_TOL)
        if fld is fine and fld.model is None:  # not passive at h/2: skipped, h signs off
            skip = Note(f"plane model: the convergence check at h/2 = {h / 2 * 1e3:.3g} mm ({fld.unknowns} unknowns) "
                        f"is skipped: its modal model is not passive ({'; '.join(got)}): not converged", UNVALIDATED)
            fine = None
        elif fld is (fine or coarse):
            model_notes = got
    report({"phase": "modes", "step": len(meshes), "steps": len(meshes)})
    sign = fine or coarse
    notes += [*sign.sys.notes, *sign.near_notes, *_proximity_notes(sign.sys), *model_notes, *([skip] if skip else [])]
    legacy, _, layers = find_plane_and_layers(board, net, ref_net, spec.port_ref)
    return _Plane(key, cavities, list(dict.fromkeys(notes)), ports, stitches, branches, sign,
                  coarse if fine is not None else None, h, (legacy, layers))


def _vrm_note(spec: RailSpec, decap_refs: list[str]) -> list[Note]:
    """M3.5: the VRM's ref already has a decap or load port, so there is no VRM port and no VRM element."""
    kind = dict(_roles(spec, decap_refs)).get(spec.source_ref)
    if not spec.source_ref or kind in (None, "vrm"):
        return []
    return [Note(f"{spec.source_ref}, the VRM, is also a {kind} port of the rail: it gets no VRM port, so the VRM "
                 "model is not attached in the plane model", UNVALIDATED)]


def _mesh(cavities, ports, stitches, h: float, net: str) -> _Field:
    sys = build_system(cavities, ports, stitches, h)
    try:
        dl, notes = near_correction(sys)
    except ValueError as e:  # overlapping barrels: a board error (C12.2)
        raise DcSetupError(f"rail {net}: the plane model cannot be built: {e}") from e
    return _Field(sys, sp.csr_matrix(dl), list(notes))


def _half(cavities, ports, stitches, branches, h: float, unknowns: int, net: str) -> tuple[_Field | None, Note | None]:
    """The h/2 mesh, or (None, the UNVALIDATED note why it is skipped) (module docstring, step 3)."""
    h2 = h / 2

    def skipped(why: str, n: int) -> tuple[None, Note]:
        return None, Note(f"plane model: the convergence check at h/2 = {h2 * 1e3:.3g} mm ({n} unknowns) is skipped: "
                          f"{why}: not converged", UNVALIDATED)

    if 4 * unknowns > UNKNOWN_CAP:
        return skipped(f"over the cap of {UNKNOWN_CAP} unknowns (h = {h * 1e3:.3g} mm has {unknowns})", 4 * unknowns)
    fld = _mesh(cavities, ports, stitches, h2, net)
    if fld.unknowns > UNKNOWN_CAP:
        return skipped(f"over the cap of {UNKNOWN_CAP} unknowns", fld.unknowns)
    bad = _non_passive_branches(fld, ports, branches)
    if bad:
        return skipped(f"the near-field correction leaves the branch of {_names(bad)} non-passive", fld.unknowns)
    m = sp.diags(fld.sys.run_l) + fld.sys.run_cols.T @ fld.dl @ fld.sys.run_cols
    if not _positive_definite(sp.csc_matrix(m)):
        return skipped("the near-field correction leaves the stitch runs' inductance not positive definite",
                       fld.unknowns)
    return fld, None


def _non_passive_branches(fld: _Field, ports: list[Port], branches: list[Branches | None]) -> list[str]:
    """Ports whose branch inductance with its plate segments and its columns' near-field correction, l_p +
    diag(plate_l) + ΔL_pp, is not positive definite on this mesh (spec §5.2)."""
    cols = port_columns(fld.sys)
    bad = []
    for port, br in zip(ports, branches):
        rows = [r for r, n in enumerate(port.nodes) if (n.key, n.cavity) in cols]
        if br is None or not rows:
            continue
        c = [cols[(port.nodes[r].key, port.nodes[r].cavity)] for r in rows]
        lp = np.full((len(rows), len(rows)), br.l[0, 0]) if br.tied else br.l[np.ix_(rows, rows)]
        tot = lp + np.diag([port.plate_l[r] for r in rows]) + fld.dl[c][:, c].toarray()
        if np.linalg.eigvalsh(0.5 * (tot + tot.T))[0] <= 0:
            bad.append(port.ref)
    return bad


def _model(fld: _Field, f_top: float, tol: float) -> tuple[ModalModel | None, list[Note]]:
    """build_modal on the mesh (its ΔL), or None (direct solves) where it is not passive; its notes."""
    model = build_modal(fld.sys, f_top, tol, dl=fld.dl)
    fld.tol = tol
    return (model if model.ok else None), list(model.notes)


def _proximity_notes(sys: PlaneSystem) -> list[Note]:
    """R11.4: same-cavity via pairs closer than PROXIMITY_MIN sqrt(r_p r_q) (proximity outside the validated range)."""
    pairs = []
    for c in range(len(sys.cavities)):
        nodes = {}
        for v in sys.vias:
            if v.cavity == c:
                nodes.setdefault(v.key, v)
        vs = list(nodes.values())
        if len(vs) < 2:
            continue
        xy = np.array([v.xy for v in vs])
        r = np.array([v.r for v in vs])
        for p, q in sorted(cKDTree(xy).query_pairs(PROXIMITY_MIN * float(r.max()))):
            s = math.hypot(*(xy[p] - xy[q]))
            if s < PROXIMITY_MIN * math.sqrt(r[p] * r[q]):
                pairs.append(f"{vs[p].key}-{vs[q].key}")
    if not pairs:
        return []
    return [Note(f"plane model: via pairs closer than {PROXIMITY_MIN:g} x their radii ({_names(pairs)}): their "
                 "proximity term is outside the validated range", UNVALIDATED)]


def _names(items: list[str]) -> str:
    more = len(items) - NAMES_MAX
    return ", ".join(items[:NAMES_MAX]) + (f" and {more} more" if more > 0 else "")


# ---- the run on the elements -----------------------------------------------------------------------------------

def _kept(fld: _Field, plane: _Plane) -> tuple[list[int], list[Note]]:
    """z_board's kept ports and notes on this mesh (no frequency evaluated)."""
    vp = int((fld.sys.port_of >= 0).sum())
    _, kept, notes = z_board(np.zeros((0, vp, vp)), np.zeros(0), plane.ports, plane.branches,
                             port_columns(fld.sys))
    return kept, notes


class _Curve:
    """z_of for pdn.run's sweep helpers on one mesh: Z_board per εr scale (cached for the last frequency array, so
    the corners of one call share it), the elements per ESL and derate corner, Z_in at the load. Nominal calls record
    the Z_board self term at the load (M3) and Z_in at the other loads per frequency."""

    def __init__(self, fld: _Field, plane: _Plane, decaps: list[Decap], vrm: Vrm, load_ref: str):
        self.fld, self.plane, self.decaps, self.vrm = fld, plane, decaps, vrm
        self.kept, _ = _kept(fld, plane)
        self.ports = [plane.ports[i] for i in self.kept]
        self.cols = port_columns(fld.sys)
        self.load = next(k for k, p in enumerate(self.ports) if p.ref == load_ref)
        self.others = [k for k, p in enumerate(self.ports) if p.kind == "load" and k != self.load]
        self._f: np.ndarray | None = None
        self._zb: dict[float, np.ndarray] = {}
        self.self_term: dict[float, complex] = {}
        self.other_z: dict[float, np.ndarray] = {}

    def zb(self, f: np.ndarray, eps: float) -> np.ndarray:
        zb, kept, _ = z_board(self.fld.z_vias(f, eps), f, self.plane.ports, self.plane.branches, self.cols)
        assert kept == self.kept
        return zb

    def __call__(self, f: np.ndarray, esl_s: float, der_s: float, eps_s: float) -> np.ndarray:
        if f is not self._f:
            self._f, self._zb = f, {}
        zb = self._zb.get(eps_s)
        if zb is None:
            zb = self._zb[eps_s] = self.zb(f, eps_s)
        zel = z_elements(f, self.ports, self.decaps, self.vrm, esl_s, der_s)
        z = z_in(zb, zel, self.load)
        if (esl_s, der_s, eps_s) == (1.0, 1.0, 1.0):
            others = np.array([z_in(zb, zel, k) for k in self.others]).reshape(len(self.others), len(f))
            for i, x in enumerate(f):
                self.self_term[float(x)] = complex(zb[i, self.load, self.load])
                self.other_z[float(x)] = others[:, i]
        return z

    def checked(self, z_vias: np.ndarray, f: float, eps: float) -> np.ndarray:
        """What the guard compares at one frequency: Z_in at the load with the nominal elements, and Z_board's self
        term there less its plane capacitance 1 / (j w eps C) (spec §5.4)."""
        fa = np.array([f])
        zb, _, _ = z_board(z_vias[None], fa, self.plane.ports, self.plane.branches, self.cols)
        zin = z_in(zb, z_elements(fa, self.ports, self.decaps, self.vrm), self.load)[0]
        return np.array([zin, zb[0, self.load, self.load] - 1 / (2j * math.pi * f * eps * self._c_plane())])

    def _c_plane(self) -> float:
        """The lossless plane capacitance of the load's constant-mode set (its first column's)."""
        m = self.fld.model
        node = self.ports[self.load].nodes[0]
        col = self.cols.get((node.key, node.cavity))
        if m is None or col is None or not len(m.c_total):
            return math.inf
        return float(m.c_total[m.set_of_port[col]])


def _sweep_curve(curve: _Curve, f: np.ndarray, report) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    report({"phase": "sweep", "step": 0, "steps": 1})
    out = _refine_peaks(f, *_sweep(f, curve), curve)
    report({"phase": "sweep", "step": 1, "steps": 1})
    return out


def _check_frequencies(f: np.ndarray, z: np.ndarray, f_max: float) -> np.ndarray:
    lo, hi = f.min() * (1 - 1e-12), f.max() * (1 + 1e-12)
    fixed = [x for x in (*F_GUARD, f_max) if lo <= x <= hi]
    return np.unique(np.concatenate([fixed, f[_local_maxima(z)]]))


def _guard(curve: _Curve, f_check: np.ndarray) -> float:
    """The worst relative modal-vs-direct difference of curve.checked over f_check and GUARD_EPS (0 for direct)."""
    fld = curve.fld
    if fld.model is None:
        return 0.0
    worst = 0.0
    for eps in GUARD_EPS:
        for x, zm in zip(f_check, fld.model.z_vias(f_check, eps)):
            a, b = curve.checked(zm, float(x), eps), curve.checked(fld.direct(float(x), eps), float(x), eps)
            worst = max(worst, float(np.max(np.abs(a - b) / np.abs(b))))
    return worst


def _element_decaps(board: Board, spec: RailSpec, decaps: list[Decap]) -> list[Decap]:
    """The decap groups as the plane model attaches them (spec §4.3, R12.6). The mounting is each port's branch network
    whatever the switch computed_mount_l says, so a group with parts on the board gets its body ESL (Decap.esl_body,
    which network.z_elements attaches): the project's esl_body_h when given, else the split's (the switch on), else
    the package's (decap_detect.body_esl). A group whose ESL is a typed total (an esl_h override and no esl_body_h)
    keeps it, used whole (network.element_notes notes it). unconfirmed_fields: esl_body in place of esl and mount (the
    branch network's own check is plane_model_validated), unconfirmed unless a confirmed esl_body_h gives it. Banks
    with no part are unchanged. Decap.esl and mounts are kept, so z_decap (the legacy model) gives what it gave."""
    given = {o.get("name"): (float(o["esl_body_h"]), override_confirmed(o))
             for o in spec.decap_overrides if "esl_body_h" in o}
    total = {o.get("name") for o in spec.decap_overrides if "esl_h" in o}
    out = []
    for d in decaps:
        if not d.refs or (d.name in total and d.name not in given):
            out.append(d)
            continue
        body, body_ok = given.get(d.name, (d.esl_body, False))
        if body is None:
            body = body_esl(board, d.refs[0])
        left = [f for f in d.unconfirmed_fields if f not in ("esl", "esl_body", "mount")]
        if not body_ok:
            left.insert(sum(f in ("c", "esr") for f in left), "esl_body")
        out.append(replace(d, esl_body=body, unconfirmed_fields=tuple(left), confirmed=not left))
    return out


def _run(board, spec, given: list[Decap], vrm, z_target, f_max, grid, plane: _Plane, kept, zb_notes, validated,
         report, t0) -> PdnResult:
    decaps = _element_decaps(board, spec, given)
    notes = [*plane.notes, *zb_notes, *element_notes([plane.ports[i] for i in kept], decaps)]
    if not spec.computed_mount_l and any(d.refs for d in decaps):
        notes.append(Note("plane model: the decaps' mounting is computed from the board (each port's branch network); "
                          "the switch computed_mount_l, off, applies to the legacy model only", INFO))
    fine = plane.fine
    curve = _Curve(fine, plane, decaps, vrm, spec.port_ref)
    f, zc, corners = _sweep_curve(curve, grid, report)
    err = _guard(curve, _check_frequencies(f, np.abs(zc), f_max))
    if err > GUARD_TOL and fine.tol > MODAL_TOL / 10 * (1 + 1e-9):  # rebuild once at tol / 10 (spec §5.4)
        report({"phase": "modes", "step": 0, "steps": 1})
        fine.model, _ = _model(fine, float(grid.max()), MODAL_TOL / 10)
        curve = _Curve(fine, plane, decaps, vrm, spec.port_ref)
        f, zc, corners = _sweep_curve(curve, grid, report)
        err = _guard(curve, _check_frequencies(f, np.abs(zc), f_max))
    if err > GUARD_TOL:  # still over: direct solves at every frequency
        notes.append(Note(f"plane model: the modal sweep misses its direct-solve check ({err * 100:.2g} % against "
                          f"{GUARD_TOL * 100:g} %): swept with direct solves", CAUTION))
        fine.model = None
        curve = _Curve(fine, plane, decaps, vrm, spec.port_ref)
        f, zc, corners = _sweep_curve(curve, grid, report)
        err = 0.0
    if plane.coarse is not None and plane.coarse.model is not None and (fine.model is None or
                                                                        plane.coarse.tol > fine.tol):
        plane.coarse.model = None if fine.model is None else _model(plane.coarse, float(grid.max()), fine.tol)[0]
    z = np.abs(zc)
    stack = np.vstack([z, corners])
    delta = shift = None
    if plane.coarse is not None:
        report({"phase": "converge", "step": 0, "steps": 1})
        if any(plane.ports[i].ref == spec.port_ref for i in _kept(plane.coarse, plane)[0]):
            delta, shift = _convergence(plane.coarse, plane, decaps, vrm, spec.port_ref, f, z, f_max)
        else:
            notes.append(Note(f"plane model not converged: {spec.port_ref} is not in the model at h = "
                              f"{plane.h * 1e3:.3g} mm, so the convergence check against h/2 is not made", UNVALIDATED))
        report({"phase": "converge", "step": 1, "steps": 1})
    converged = delta is not None and delta <= CONV_DZ and shift <= CONV_PEAK
    if delta is not None and not converged:
        notes.append(Note(f"plane model not converged: from h = {plane.h * 1e3:.3g} mm to h/2 |Z_in| changes by up "
                          f"to {delta * 100:.2g} % up to f_max (limit {CONV_DZ * 100:g} %) and its peaks shift by "
                          f"{shift * 100:.2g} % (limit {CONV_PEAK * 100:g} %)", UNVALIDATED))
    if not validated[0]:
        notes.append(Note(f"plane model not validated: {validated[1]}", UNVALIDATED))
    m1 = _first_violation(f, z, z_target, f_max)
    m2 = (float(f_max), float(abs(curve(np.array([float(f_max)]), 1.0, 1.0, 1.0)[0])))
    m3 = _m3(curve, f)
    cursor = m1[0] if m1 else float(f_max)
    f3 = np.unique([F_LEFF, cursor, *([m1[0]] if m1 else [])])
    zb3 = curve.zb(f3, 1.0)
    rows = effectiveness(zb3, z_elements(f3, curve.ports, decaps, vrm), f3, curve.load, curve.ports, cursor,
                         m1[0] if m1 else None)
    others = {curve.ports[k].ref: np.abs(np.array([curve.other_z[float(x)][i] for x in f]))
              for i, k in enumerate(curve.others)}
    legacy_plane, layers = plane.legacy
    st = board.stackup
    unconfirmed = [d.name for d in decaps if not d.confirmed]
    if vrm.source in ("default", "ai_extracted"):
        unconfirmed.append("VRM model")
    model = fine.model
    quality = PlaneQuality(plane.h, fine.sys.h if plane.coarse is not None else None, delta, shift, converged,
                           0 if model is None else len(model.k2), err, time.perf_counter() - t0, fine.unknowns)
    ports = [{"name": p.name, "kind": p.kind, "ref": p.ref, "xy_mm": [p.xy[0] * 1e3, p.xy[1] * 1e3],
              "layer": p.layer, "n_vias": sum((n.key, n.cavity) in curve.cols for n in p.nodes)} for p in curve.ports]
    return PdnResult(
        f, z, stack.min(axis=0), stack.max(axis=0), z_target, f_max, {"M1": m1, "M2": m2, "M3": m3}, unconfirmed,
        list(dict.fromkeys(notes)), zc, legacy_plane, spec.ref_net, list(decaps), vrm, layers,
        None if layers is None else abs(st.index(layers[0]) - st.index(layers[1])) == 1,
        _mounts(board, spec, plane, given), None, model="2d", ports=ports, z_board_key=plane.key,
        effectiveness=rows, quality=quality, legacy_z=np.abs(_z_total(f, given, vrm, legacy_plane)),
        other_loads=others, validated=validated)


def _m3(curve: _Curve, f: np.ndarray) -> tuple[float, float] | None:
    """The first local maximum of the nominal |Z_board| self term at the load above M3_F_MIN, refined to PEAK_RTOL
    (golden section in log f inside its grid bracket), with |Z_in| there."""
    zs = np.abs(np.array([curve.self_term[float(x)] for x in f]))
    peaks = [i for i in _local_maxima(zs) if f[i] > M3_F_MIN]
    if not peaks:
        return None
    i = peaks[0]
    a, b = math.log(f[i - 1]), math.log(f[i + 1])

    def g(lf: float) -> float:
        return float(abs(curve.zb(np.array([math.exp(lf)]), 1.0)[0, curve.load, curve.load]))

    r = (math.sqrt(5) - 1) / 2
    c, d = b - r * (b - a), a + r * (b - a)
    gc, gd = g(c), g(d)
    while b - a > math.log1p(PEAK_RTOL):
        if gc >= gd:
            b, d, gd = d, c, gc
            c = b - r * (b - a)
            gc = g(c)
        else:
            a, c, gc = c, d, gd
            d = a + r * (b - a)
            gd = g(d)
    fm = math.exp((a + b) / 2)
    if zs[i] > max(gc, gd):  # the grid point is higher than the bracket's search found (rounding): keep it
        fm = float(f[i])
    return float(fm), float(abs(curve(np.array([fm]), 1.0, 1.0, 1.0)[0]))


def _convergence(coarse: _Field, plane: _Plane, decaps, vrm, load_ref: str, f: np.ndarray, z: np.ndarray,
                 f_max: float) -> tuple[float, float]:
    """(delta, peak_shift) of the h mesh against the sign-off curve (f, z) up to f_max (module docstring, step 7)."""
    band = f <= f_max * (1 + 1e-12)
    fb, zb = f[band], z[band]
    curve = _Curve(coarse, plane, decaps, vrm, load_ref)
    zch = curve(fb, 1.0, 1.0, 1.0)
    delta = float(np.max(np.abs(np.abs(zch) - zb) / zb)) if len(fb) else 0.0
    fh, zch, _ = _refine_peaks(fb, zch, np.zeros((0, len(fb))), curve, ())
    keep = fh <= f_max * (1 + 1e-12)
    p2 = fb[_local_maxima(zb)]
    ph = fh[keep][_local_maxima(np.abs(zch[keep]))]
    if not len(p2) and not len(ph):
        return delta, 0.0
    if not len(p2) or not len(ph):
        return delta, math.inf

    def far(a: np.ndarray, b: np.ndarray) -> float:
        return float(max(np.min(np.abs(b / x - 1)) for x in a))

    return delta, max(far(p2, ph), far(ph, p2))


def _mounts(board: Board, spec: RailSpec, plane: _Plane, decaps: list[Decap]) -> list[dict]:
    """Every decap part's mount record, used_in_pdn False (module docstring: Mounting)."""
    return mount_dicts(board, spec.net, spec.ref_net, decaps, plane.legacy[1])
