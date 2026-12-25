"""run_pdn_plane: one rail's PDN run on the plane model (spec §5, §7.3, §9; Task 12, carries C12.1-C12.10).

Orchestration, cache and run quality only; the physics is in the modules it calls (cavities, ports, branch, mesh,
nearfield, direct, modal, network).

The run.
1. Cavities (find_cavities). None: the legacy lumped model (pdn.run.run_pdn) with its notes, find_cavities' note
   first (Review Focus 3).
2. Ports and stitches (find_ports: decaps in the order of the groups' refs, loads, the VRM). Ports with no node, and
   ports with via nodes of one net whose pads of the other reach no via toward the near plate (mixed ports, Task 8b),
   reach the planes through copper outside the plates (copper-path plan Task 6, _paths): their path islands
   (paths.find_islands) and the bridges between plate pieces (paths.find_bridges), one list, port islands first, the
   entries port columns of every mesh (build_system, near_correction) and branches of Z_board (z_board). A port with
   no node is kept only with an island on each net it has pads off the plates of (paths.path_nets; ruling R4.8): one
   left out on either net is dropped before the mesh, with the islands it alone holds (find_islands' note names it;
   a VRM so dropped takes R-CI.6 below). A mixed port whose island search fails keeps today's handling (the
   addendum's "When it fails"): its flat mounting fallback, with that note and find_islands' naming the copper
   searched. A kept island port has connection "path" and no find_ports note; with no node it has no branch network
   (its island's R and L are its path), a mixed port has its vias' (port_branches: its own net's side alone, in
   series with the island in Z_board). A mixed port whose branch falls back (port_branches' flat default: its
   geometry search failed, or its l failed the checks every branch takes) has connection "vias" again: a vias port on
   its flat branch, its island's tie left open (z_board's CAUTION note), no path in its row or its reach note
   (_islands_of). With islands or bridges, paths_validated (case 9) starts beside the
   rest of the build (R5.4) and the run's validated flag is both gates': the first that fails, else both summaries;
   a run with none never calls it. Each other port's branch network (port_branches), the cell size h =
   auto_h(cavities, ports, stitches, f_top, islands) (f_top the sweep's top). A mesh at h estimated over
   BASE_UNKNOWN_CAP unknowns (the meshed area / h^2, mesh.auto_h_of) is never built: the legacy lumped model, with an
   UNVALIDATED "mesh too fine" note first naming the island whose neck sets h (N3). The local correction
   (local.correct.correct_ports, design 2026-12-23-plate-field-solve §7) then runs on the ports of its set
   (paths.local_ports, two-pad parts with spec.local_two_pad), side by side, before anything is meshed: where the
   kind's recorded gate passes and the window lies in the validated envelope, ΔL = L_field(W) - L_2D(W) goes on the
   port's tie (Branches.local_h, placed as body_h) and the port's relief and plate-pad CAUTIONs are dropped
   (_flag_notes); every port of the set has an INFO note and its row local_h and local (_Plane.local). A port not
   corrected, for whatever reason (a closed gate builds no window), reads exactly as without it; where its kind's gate
   has not passed, its row and note say so in plain words (local_gate_closed, ruling R8.1) and the report gives the
   gate's own reason.
3. Meshes: a convergence pair, both meshes at or above the via floor mesh.h_floor (5 x the largest attached via
   radius: every via column's near-field self correction >= 0, spec §5.2; R12.3; pad nodes and plate-edge entries do
   not set it, rulings R2.2, R4.10; an island's via entry does): (h, h/2) when h/2 is at or above the floor, else
   (h, floor) when the floor is at most CONV_RHO_MAX h, else
   (2h, h). build_system on each, with its near-field correction computed once (near_correction; its notes kept, its
   ΔL passed to every solve; overlapping barrels are a DcSetupError naming both vias). The pair's other mesh (not h)
   is skipped, with an UNVALIDATED note naming it and its unknown count, when its unknowns would pass UNKNOWN_CAP
   (estimated from those at h first), when a port branch would go non-passive (spec §5.2: the port's branch
   inductance, its plate segments and its columns' near-field correction, l_p + diag(plate_l) + ΔL_pp, not positive
   definite, over its via nodes: a pad node has no branch, and its ΔL_pp is the pad's own field, checked with the
   modal model, ruling R2.2, _non_passive_branches), when the stitch runs' inductance diag(run_l) + Λ_rr is not
   positive definite (modal.py's passivity condition), or when its modal model is not passive. The sign-off mesh is
   the pair's finer one (the coarser only gives the convergence check); h alone when skipped.
4. The field model per mesh: modal.build_modal (tol MODAL_TOL); not passive (ModalModel.ok False): direct solves at
   every frequency (direct.z_vias_direct).
5. Sweep. Z_board (network.z_board, kept ports) at each εr scale of the corners, the elements attached per ESL and
   derate corner (network.z_elements, z_in), on pdn.run's grid with its peak refinement and corners (pdn.run._sweep,
   _refine_peaks: the legacy model's helpers, taking this model's z_of). The sign-off port is spec.port_ref; a
   sign-off port left out of Z_board gives the legacy model with an UNVALIDATED note naming why. So does the VRM
   (spec.source_ref in its "vrm" role: not also a decap or load, _vrm_ref) left out of Z_board (CI-fix ruling R-CI.6):
   "<ref>, the VRM, is not connected to the planes in the plane model (see the notes before): legacy lumped model
   used", after the notes naming the copper searched (a regulator whose copper meets no plate of one of its nets:
   without it the curve has no VRM at all). Ports that do not reach the planes through their own vias get an INFO
   note each (_reach_notes): on a plate, "<ref> reaches the <upper>/<lower> plate on its pad"; through islands,
   "<ref> reaches the <upper>/<lower> plate through <mm> mm of copper: <R>, <L>" (an island on each net: "through
   <mm_a> mm of <net_a> copper and <mm_b> mm of <net_b> copper"), and a CAUTION where that path is longer than λ/10
   at f_max (λ in the dielectric on the board's inner side of the island's main layer, PathIsland.main_layer: the
   lumped R and L are approximate there).
6. Guard (spec §5.4). Z_in at the sign-off port with the elements attached, and Z_board's self term there less the
   constant (plane-capacitance) modes as both solves carry them, lossy (direct.constant_part: 1 / (j w eps sum_c C_c
   (1 - j tan_d,c)) per constant-mode set, from the solves' own Y'), which leaves the spreading; from the modal model
   against direct solves at the check points (_check_points): F_GUARD within the sweep and f_max at the εr
   scales 0.95, 1 and 1.05 with the nominal elements, every refined peak of the nominal |Z_in| at εr 1, and every
   refined peak of the band's upper edge at the corner that sets the edge there (its ESL, derate and εr scales). The worst relative
   difference must stay within GUARD_TOL. Over it: the model is rebuilt at MODAL_TOL / 10 and the sweep and
   the guard run again; over it again: direct solves at every frequency (a CAUTION note). The direct solves are kept
   with the mesh, so an element-only re-run solves only at check frequencies it has not seen. The first pair's
   coarser mesh follows the sign-off mesh's remedy (the same tol, or direct solves).
7. Convergence (spec §5.6, R12.3): |Z_in| (nominal) on the coarser mesh on the sign-off curve's frequencies up to
   f_max, its peaks refined: delta = the largest relative difference of |Z_in|, peak_shift = the largest relative
   distance from a peak of either curve (up to f_max) to the nearest of the other's (inf when only one has peaks).
   With rho = h_fine / h_coarse, converged when the finer result's estimated error (Richardson, second order: change
   x rho^2 / (1 - rho^2)) is within 1 % for delta and 1/3 % for peak_shift (_limits: CONV_DZ and CONV_PEAK at rho =
   1/2). Not converged: one more refinement (spec §5.6, R12.2), the sign-off mesh refined as in step 3 (h/2 or the
   floor; none when below the floor), checked as there, built once per cache entry; the sweep, the guard and the check
   run again on (sign-off mesh, refined mesh), the refined one signing off. Still not converged, or no pair:
   UNVALIDATED note. PlaneQuality records the pair compared and rho.
8. Markers. M1 the worst point of the first band over Z_target up to f_max; M2 at f_max; M3 the first local maximum
   of the nominal |Z_board| self term at the sign-off port above M3_F_MIN, refined to PEAK_RTOL, with |Z_in| there
   (None when there is none in the sweep). Effectiveness (network.effectiveness) at the cursor (M1, else f_max), with
   Z_board evaluated at F_LEFF and the cursor (C12.6); dz_removed_ohm (final review I1) on the 2D sweep's
   frequencies up to f_max where Z_board is kept (all of them unless past ZB_MEMO_BYTES: an INFO note then says how
   many), the same with or without a full-wave check. other_loads: |Z_in| at every other kept load port.
   shares: per element (the VRM, each decap group, the plane capacitance), the current through it per 1 A into the
   load on the sign-off curve's frequencies (network.element_currents; pdn.run's share). legacy_z: the legacy model's
   |Z| on the same frequencies (the A/B curve). ports (_port_rows): per kept port its connection ("vias", "on_plate",
   "path") and a path port's length, R, L (its islands', summed), entries and the ports it shares its copper with.

Full-wave (spec §6.4-§6.6, §7.3; fullwave.compare). With fullwave (a compare.FwResult) the run records it in
PdnResult.fullwave, and:
- stale (its hash no longer the board's): nothing else changes (an INFO note);
- current: compared with the 2D model (compare.compare: its terminated responses against the 2D Z_board with the same
  R_t, on the ports both models have; a 2D port the full-wave model left out, a floating pad or a region crop, is open
  on both sides and noted; board_facts names the causes that apply). A disagreement is the findings' PDN-FULLWAVE WARN.
  A run that did not ring down (FwResult.rung_down False) adds a CAUTION note. A check that cannot be compared (a
  FullwaveError from its runs, e.g. z_full_runs' cond check naming an open port at a frequency the comparison asks
  for, or an empty band) is a CAUTION "full-wave not compared: <reason>", never an abort: the 2D curve signs off;
- a current full check also signs off: its Z_in at the load with the elements attached (the run's decap groups and
  VRM on the full-wave ports, its ESL x derate corners at εr 1: the full-wave dielectric is the board's) on the sweep's
  frequencies in [f_lo, f_top], its peaks refined into the grid (pdn.run._refine_peaks; the 2D model evaluated at the
  new points); from f_lo up the curve and its band are the point-by-point maximum of the two (compare.signoff_curve),
  PdnResult.fullwave["source"] names the engine per frequency. M1 and M2 are read on it, M3 keeps the 2D model's
  first mode with the worse |Z_in| there; z_complex, the effectiveness, the other loads and the shares stay the 2D
  model's (curve_for checks z_complex against the cached curve). The full-wave Z_board keeps its stacked straps'
  residual loop (FwModel.strap_l) in the sign-off: a few tens of pH more at those ports, on the safe side; the
  comparison adds it to the 2D side instead (R17.2). An UNVALIDATED note while fullwave_validated(fw.preset) fails
  (each mesh preset is validated on its own, spec §6.7; PdnResult.fullwave["preset"]); a CAUTION note with its f_lo
  when a run was stopped by the check's time limit (PdnResult.fullwave["capped"]). A
  FullwaveError while its peaks are refined into the grid leaves the comparison and a CAUTION "full-wave not used":
  the 2D curve signs off.
- current, the sweep reaches past the comparison band's top (Task 19 review R19.3): to (1 + compare.MATCH)
  min(f_top, compare.BAND_FMAX f_max) where that is above the sweep's own top, at the default grid's 80 points a
  decade; else compare's rule 3 masks the band's top MATCH (a peak there could pair with one past the 2D side's end).
  The extension is evaluated on the run's own plane model (Task 20b fix round 1): the cache entry of the sweep
  without it (the key's f_top), so its mesh h and its modal model (modes kept to several times its f_top: modal.py's
  λ_cut), Z_board evaluated at the extra frequencies; no re-mesh, no new cache entry (which could evict the run's
  own: pdn.effectiveness and pdn.touchstone would then find it gone). A guard remedy rebuilds the modal model for
  the entry's own f_top (_Plane.f_top).
  PdnResult.fullwave["f_fw"] / ["z_fw"] give the full-wave curve on the sweep's frequencies in [f_lo, top]: a quick
  check's |Z| at the load with every other port in its termination (what it is compared on), a full check's |Z_in|
  with the elements (what signs off); None where it is not compared (a full check: not used).

Cache. A module-level LRU of CACHE_SIZE entries holds everything that does not depend on the elements: cavities,
ports, stitches, the path islands and bridges with the path gate, branches, the meshes with their near-field
corrections, modal models, the guard's direct solves and every Z_board value evaluated (per mesh, εr scale and
frequency, up to ZB_MEMO_BYTES per mesh; dropped when the mesh's model changes), the legacy model's rectangle, the
mount records. Key: a digest of the board's content (board sha256,
stackup, pads, tracks, arcs, vias, zones, footprints: a board changed in memory gets its own entry), net, ref_net, the
ports' roles (ports._roles: decaps' refs, loads, VRM), spec.source_ref (its _vrm_note is kept in the entry), f_top,
the path model's version (paths.PATH_MODEL_VERSION: islands and bridges) and the fringing switch (cavities.FRINGING,
when off).
An element-only change (C, ESR, ESL, derate, n, VRM,
the corners) reuses it (R12.7): no island, bridge, mesh or modal model is built again, and Z_board is evaluated only at
frequencies not seen before (the moved peaks), the elements attached to the kept values. z_board_key is the entry's
key. The plane maps (planemap.py) take the entry through plane_entry (built as here when there is none) and the mesh
the last run signed off on through signoff_mesh. The findings take a finished run's curve through curve_for: its
entry by z_board_key, never built again (None once evicted); on a mesh swept with direct solves only at the
frequencies the run evaluated (grid_only: no plane solve). An entry in use by a long task that will run the rail
again (pinned(): a full-wave check, whose finishing runs its PDN job's rail with the check) is never evicted while it
is in use: the LRU drops the least recently used entry not in use, and holds more than CACHE_SIZE while every entry
is in use.

Mounting. With the plane model the mounting is each port's branch network, always computed from geometry (spec §4.3;
the switch computed_mount_l is the legacy model's: set off by the user, RailSpec.computed_mount_l False, the run says so
in an INFO note; a rail that does not set it gets none, R12.9). Each decap part's
element therefore carries its body ESL (_element_decaps, R12.6): the project's esl_body_h when given, else the split's
or the package's; a typed total ESL (an esl_h override) is used whole with network.element_notes' CAUTION note.
PdnResult.decaps are these groups; legacy_z keeps the groups as given. PdnResult.mounts holds every decap part's mount
record (decap_detect.mount_dicts, the 3D view's loops), used_in_pdn False; mount_validated None.

Cores (R12.1). BLAS threads are capped (threads.capped) for the run and plane_model_validated (C12.3); the cores go
to independent work side by side instead (threads.pmap, threads.start): plane_model_validated beside the cache
entry's build (and paths_validated beside its meshes, where it has path islands or bridges), the pair's modal
models, the Z_board evaluations a sweep step needs (every εr scale's missing frequencies split evenly over the
workers; in this thread when the reduced system is below PARALLEL_MIN_N), the guard's direct solves, and the
convergence check (step 7) beside the guard once the sign-off sweep is done (dropped and redone when a remedy
follows). Every value is computed as in a serial run, so the result does not depend on the number of workers.

Progress (run_pdn_plane's progress, when given) gets {"phase": "mesh" | "modes" | "sweep" | "converge", "step",
"steps"}. It may raise to stop the run at that report (a full-wave check's warm-up rebuild cancelled or out of time:
rpc._fw_rebuilding), and the cache entry is never left half-built, by a stop or any other error: it is stored once
built whole (_plane), its extra refinement (step 7) once built (_finer: stopped within it, the entry is as before and
the next run builds it), every other change a run makes to it is whole at each report, and a convergence check
running beside the guard is waited for before the stop goes on (_wait: it sweeps the entry's coarser mesh, which
plane.lock guards only while the run lasts).

Units: SI (m, H, ohm, Hz); mm only in the ports' xy_mm.
"""

from __future__ import annotations

import contextlib
import hashlib
import math
import pickle
import threading
import time
from collections import Counter, OrderedDict
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field, replace

import numpy as np
import scipy.sparse as sp

from ...constants import C0
from ...dc import DcSetupError
from ...model import Board
from ...notes import CAUTION, INFO, UNVALIDATED, Note
from ...project import RailSpec
from ..cavity import CavityPlane
from ..decap_detect import body_esl, mount_dicts, override_confirmed
from ..elements import Decap, Vrm
from ..fullwave import FullwaveError
from ..fullwave.compare import (
    BAND_FMAX,
    MATCH,
    FwResult,
    board_facts,
    compare,
    signoff_curve,
    signoff_source,
)
from ..run import (
    CORNERS,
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
from . import cavities, paths
from .branch import Branches, port_branches
from .cavities import Cavity, find_cavities
from .direct import constant_part, z_vias_direct
from .local import correct as local_correct
from .local.correct import LocalResult, correct_ports
from .mesh import PlaneSystem, auto_h_of, build_system, h_floor
from .modal import ModalModel, _positive_definite, build_modal
from .nearfield import near_correction, proximity_pairs
from .network import (
    F_LEFF,
    effectiveness,
    element_currents,
    element_notes,
    port_columns,
    port_currents,
    z_board,
    z_elements,
    z_in,
)
from .paths import (
    PathIsland,
    find_bridges,
    find_islands,
    find_plate_pads,
    find_reliefs,
    path_nets,
)
from .ports import Port, Stitch, ViaNode, _roles, find_ports
from .threads import capped, pmap, start, workers
from .validated import fullwave_validated, paths_validated, plane_model_validated

UNKNOWN_CAP = 2_000_000  # a mesh of the convergence check is skipped above this many unknowns
BASE_UNKNOWN_CAP = 500_000  # a rail whose mesh at auto_h would pass this many unknowns (estimated before meshing) gets
# the legacy model with a "mesh too fine" note (N3): ~17 x the largest board measured (the 300-column BGA rail's 29696
# unknowns at sign-off, minutes); the modal build grows faster than linearly, and the pair's h / 2 mesh would pass
# UNKNOWN_CAP (4 x the unknowns)
LOCAL_KINDS = {"multi_pin": "multi-pin", "two_pad": "two-pad"}  # the local correction's kinds in plain words (R8.1)
MODAL_TOL = 1e-3  # build_modal's mode cut; a guard miss rebuilds once at MODAL_TOL / 10
GUARD_TOL = 5e-3  # spec §5.4
GUARD_EPS = (0.95, 1.0, 1.05)  # the εr scales the guard checks (spec §5.4: the εr corners)
F_GUARD = (1e5, 1e6, 1e7, 1e8, 1e9)  # Hz: fixed check frequencies (those within the sweep), with f_max and the peaks
CONV_DZ = 0.03  # spec §5.6: max relative change of |Z_in| from h to h/2 up to f_max (other ratios: _limits)
CONV_PEAK = 0.01  # spec §5.6: max relative shift of a peak of |Z_in| up to f_max
CONV_RHO_MAX = 0.75  # R12.3: the via floor is a pair's finer mesh only up to this ratio to the coarser
M3_F_MIN = 1e6  # Hz: M3 is the first plane resonance above this
PROXIMITY_MIN = 4.0  # R11.4: same-cavity via pairs closer than this x sqrt(r_p r_q) are outside the validated range
NAMES_MAX = 5  # a note lists at most this many vias or pairs
CACHE_SIZE = 4
CHUNKS_PER_WORKER = 2  # the frequencies a Z_board evaluation needs go to the workers in this many chunks each
# A reduced system (k + k_J) below PARALLEL_MIN_N is swept in this thread: about 1 ms a frequency against the ~2 ms a
# chunk costs in the pool and z_board (measured: the demo's 36, slower in the pool; the 8-layer board's 650, 26 ms a
# frequency, 3.5x on 4 workers).
PARALLEL_MIN_N = 256
ZB_MEMO_BYTES = 128 * 2**20  # per mesh: Z_board values kept for element-only re-runs (R12.7); past it, not kept


@dataclass
class PlaneQuality:
    h: float  # m: the coarser mesh of the convergence pair compared (the sign-off mesh when no pair ran)
    h2: float | None  # m: the pair's finer mesh, the sign-off mesh, when a pair ran, else None
    delta: float | None  # max relative change of |Z_in| from h to h2 up to f_max
    peak_shift: float | None  # max relative shift of a peak of |Z_in| up to f_max
    converged: bool
    modes: int  # modes of the sign-off mesh's modal model (0: swept with direct solves)
    guard_err: float  # worst relative modal-vs-direct difference at the check frequencies (0: direct solves)
    solve_s: float  # wall time of the run, s
    unknowns: int  # unknowns of the sign-off mesh
    rho: float | None = None  # h2 / h when a pair ran (R12.3: the limits on delta and peak_shift follow it)


@dataclass
class _Field:
    """One mesh and its via-level Z: the modal model, or direct solves where model is None."""

    sys: PlaneSystem
    dl: sp.csr_matrix  # near_correction(sys), computed once
    near_notes: list[Note]  # its notes
    model: ModalModel | None = None
    tol: float = MODAL_TOL
    model_notes: list[Note] = field(default_factory=list)  # build_modal's notes on this mesh
    direct_z: dict[tuple[float, float], np.ndarray] = field(default_factory=dict)  # (f, eps) -> direct solve
    zb_memo: dict[tuple[float, float], np.ndarray] = field(default_factory=dict)  # (eps, f) -> Z_board, kept ports

    def use(self, model: ModalModel | None) -> None:
        """Sweep with `model` (None: direct solves) from now on: the Z_board values of the one before are dropped."""
        self.model = model
        self.zb_memo.clear()

    def remember(self, eps: float, f: np.ndarray, zb: np.ndarray) -> None:
        """Keep Z_board (F, P, P) at f and eps for later runs (R12.7), within ZB_MEMO_BYTES."""
        room = (ZB_MEMO_BYTES - len(self.zb_memo) * zb[0].nbytes) // max(1, zb[0].nbytes) if len(zb) else 0
        for x, z in zip(f[:max(0, room)], zb):
            self.zb_memo[(float(eps), float(x))] = z

    @property
    def unknowns(self) -> int:
        return len(self.sys.c_geom)

    @property
    def notes(self) -> list[Note]:
        """Its mesh, near-field, close-pair and modal notes (the sign-off mesh's go into the result)."""
        return [*self.sys.notes, *self.near_notes, *_proximity_notes(self.sys), *self.model_notes]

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
    notes: list[Note]  # geometry and port notes, the skipped pair's (each mesh keeps its own: _Field.notes)
    ports: list[Port] = field(default_factory=list)
    stitches: list[Stitch] = field(default_factory=list)
    branches: list[Branches | None] = field(default_factory=list)
    fine: _Field | None = None  # the first pair's finer mesh (its sign-off), or the only mesh when it is skipped
    coarse: _Field | None = None  # the first pair's coarser mesh, None when skipped
    h: float = 0.0  # auto_h
    floor: float = 0.0  # mesh.h_floor: no mesh of the run is finer
    f_top: float = 0.0  # Hz: the top it was built for (its key; auto_h's and every modal model's f_top)
    finer: _Field | None = None  # one more refinement of fine (spec §5.6, R12.2), built when first needed
    finer_note: Note | None = None  # why there is none, once tried
    finer_tried: bool = False
    net: str = ""
    legacy: tuple[CavityPlane | None, tuple[str, str] | None] = (None, None)  # the legacy model's rectangle, layers
    lock: threading.Lock = field(default_factory=threading.Lock)  # one run at a time (the guard's remedy changes it)
    signoff: _Field | None = None  # the mesh the last run signed off on (fine or finer; the plane maps use it)
    vrm: str | None = None  # the VRM's ref in its "vrm" role (_vrm_ref; the key's roles name it), else None
    islands: list[PathIsland] = field(default_factory=list)  # the path islands of `ports`, then the bridges (step 2)
    path_gate: Future | None = None  # paths_validated, started beside the build when `islands` is not empty (R5.4)
    local: dict[str, LocalResult] = field(default_factory=dict)  # the local correction of each port of its set
    # (local.correct.correct_ports, by Port.name; branches carry the ΔL applied)


_CACHE: OrderedDict[str, _Plane] = OrderedDict()
_CACHE_LOCK = threading.Lock()
_PINNED: Counter[str] = Counter()  # entry key -> the users that keep it (pinned()); never evicted while counted


@contextlib.contextmanager
def pinned(key: str | None):
    """Keep the cache entry `key` (a result's z_board_key) from eviction for the block (module docstring: Cache): a
    full-wave check keeps its PDN job's while it runs, so other runs meanwhile do not evict it. An entry not cached
    now is kept once it is built (its key is pinned, not the entry); None pins nothing. Pins nest (counted)."""
    if key is None:
        yield
        return
    with _CACHE_LOCK:
        _PINNED[key] += 1
    try:
        yield
    finally:
        with _CACHE_LOCK:
            _PINNED[key] -= 1
            if _PINNED[key] <= 0:
                del _PINNED[key]
            _evict()


def cached(key: str | None) -> bool:
    """Whether the entry `key` (a result's z_board_key) is cached now."""
    with _CACHE_LOCK:
        return key is not None and key in _CACHE


def _evict() -> None:
    """Drop the least recently used entries not pinned until CACHE_SIZE are left (fewer pinned ones cannot be);
    _CACHE_LOCK held."""
    over = len(_CACHE) - CACHE_SIZE
    if over > 0:
        for key in [k for k in _CACHE if k not in _PINNED][:over]:
            del _CACHE[key]


def clear_cache() -> None:
    """Forget every cached plane model (tests; a long-lived engine evicts by LRU)."""
    with _CACHE_LOCK:
        _CACHE.clear()


def default_grid() -> np.ndarray:
    """The sweep run_pdn_plane takes without f (pdn.run's): 1e5 .. 1e9 Hz, 80 per decade."""
    return np.logspace(5, 9, 321)


def plane_entry(board: Board, spec: RailSpec, decaps: list[Decap], f_top: float | None = None) -> _Plane:
    """The rail's cache entry (module docstring: Cache) for these decap groups and the sweep's top frequency f_top
    (default: default_grid's, the run's without f): the cached one, else built and kept as run_pdn_plane builds it
    (BLAS threads capped). The rail is checked first, as run_pdn_plane checks it (check_pdn)."""
    check_pdn(board, spec.net, spec.ref_net, spec.port_ref)
    f_top = float(default_grid().max()) if f_top is None else float(f_top)
    with capped():
        return _plane(board, spec, [ref for d in decaps for ref in d.refs], f_top, lambda _: None)


def signoff_mesh(plane: _Plane, port_ref: str) -> _Field | None:
    """The mesh run_pdn_plane signs off on with this entry: the last run's (_Plane.signoff), else, before any run,
    the first pair's finer one; None where the run gives the legacy model instead (no cavity, or port_ref or the
    entry's VRM, _Plane.vrm, not in Z_board there)."""
    if not plane.cavities or not _has_port(plane.fine, plane, port_ref):
        return None
    if plane.vrm is not None and not _has_port(plane.fine, plane, plane.vrm):
        return None
    return plane.fine if plane.signoff is None else plane.signoff


def _digest(board: Board) -> str:
    """sha256 of the board's content (module docstring: Cache); kept on the instance (Board is frozen)."""
    got = board.__dict__.get("_emsolver_plane_digest")
    if got is None:
        blob = pickle.dumps((board.sha256, board.stackup, board.pads, board.tracks, board.arcs, board.vias, board.zones,
                             board.footprints), protocol=5)
        got = board.__dict__.setdefault("_emsolver_plane_digest", hashlib.sha256(blob).hexdigest())
    return got


def _key(board: Board, spec: RailSpec, decap_refs: list[str], f_top: float) -> str:
    # source_ref as well as the roles: a source that is also a decap or load has no role, but the entry holds its note
    return hashlib.sha256(repr((_digest(board), spec.net, spec.ref_net, _roles(spec, decap_refs), spec.source_ref, f_top,
                                paths.PATH_MODEL_VERSION, *(() if cavities.FRINGING else ("no fringing",)),
                                *(() if spec.local_two_pad else ("no two-pad correction",)))).encode()).hexdigest()


def run_pdn_plane(board: Board, spec: RailSpec, decaps: list[Decap], vrm: Vrm, z_target: float, f_max: float,
                  f: np.ndarray | None = None, progress: Callable[[dict], None] | None = None, *,
                  mounts: list[dict] | None = None, mount_warnings: list[str] = (),
                  fullwave: FwResult | None = None) -> PdnResult:
    """The rail's PDN result on the plane model (module docstring): Z_in at spec.port_ref with corners, markers, ports,
    effectiveness, run quality, the legacy curve, the other loads, the validation state. f: the sweep grid (default
    1e5..1e9 Hz, 80 per decade), refined around every peak. mounts / mount_warnings: pipeline.pdn_models', for the
    legacy model where the run falls back to it (no cavity; the sign-off port or the VRM not in the plane model,
    module docstring step 5). fullwave: the rail's full-wave check (compare.FwResult), compared and, a current full
    check, signing off with the 2D model (module docstring: Full-wave)."""
    t0 = time.perf_counter()
    check_pdn(board, spec.net, spec.ref_net, spec.port_ref)
    grid = default_grid() if f is None else np.unique(np.asarray(f, dtype=np.float64))
    f_top = float(grid.max())  # the plane model's (its cache key, h, modal cut): the sweep's top without the check
    if fullwave is not None and not fullwave.stale:
        grid = _past_the_band(grid, fullwave.f_top, f_max)  # on the same plane model (module docstring: Full-wave)
    report = progress or (lambda _: None)
    decap_refs = [ref for d in decaps for ref in d.refs]
    with capped():
        gate = start(plane_model_validated)  # once per process: beside the cache entry's build
        plane = _plane(board, spec, decap_refs, f_top, report)
        validated = gate.result()
        if plane.path_gate is not None:  # R5.4: a run with path islands or bridges is validated by both gates
            validated = _both(validated, plane.path_gate.result())
        if not plane.cavities:
            return _legacy(board, spec, decaps, vrm, z_target, f_max, f, plane.notes, mounts, mount_warnings)
        kept, zb_notes = _kept(plane.fine, plane)
        if not any(plane.ports[i].ref == spec.port_ref for i in kept):
            why = Note(f"{spec.port_ref}, the sign-off port, is not in the plane model (see the notes before): "
                       "legacy lumped model used", UNVALIDATED)
            return _legacy(board, spec, decaps, vrm, z_target, f_max, f, [*plane.notes, *plane.fine.notes, *zb_notes,
                                                                         why], mounts, mount_warnings)
        if plane.vrm is not None and not any(plane.ports[i].ref == plane.vrm for i in kept):  # R-CI.6
            why = Note(f"{plane.vrm}, the VRM, is not connected to the planes in the plane model (see the notes "
                       "before): legacy lumped model used", UNVALIDATED)
            return _legacy(board, spec, decaps, vrm, z_target, f_max, f, [*plane.notes, *plane.fine.notes, *zb_notes,
                                                                         why], mounts, mount_warnings)
        lo, hi = grid.min(), grid.max()
        grid = np.unique(np.concatenate([grid, [x for x in (F_LEFF, f_max) if lo <= x <= hi]]))  # C12.6
        with plane.lock:
            return _run(board, spec, decaps, vrm, z_target, f_max, grid, plane, validated, report, t0, fullwave)


def _past_the_band(grid: np.ndarray, f_top: float, f_max: float) -> np.ndarray:
    """The sweep `grid` reaching (1 + MATCH) min(f_top, BAND_FMAX f_max), the top of what compare judges a band's top
    resonance against (module docstring: Full-wave): extended at the default grid's density (80 points a decade)
    where that is above its top, else as it is."""
    top = (1 + MATCH) * min(float(f_top), BAND_FMAX * float(f_max))
    hi = float(grid.max())
    if not math.isfinite(top) or top <= hi * (1 + 1e-12):
        return grid
    n = max(1, math.ceil(80 * math.log10(top / hi)))
    return np.unique(np.concatenate([grid, np.geomspace(hi, top, n + 1)[1:]]))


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
        _evict()
    return plane


def _build(board: Board, spec: RailSpec, decap_refs: list[str], f_top: float, key: str, report) -> _Plane:
    net, ref_net = spec.net, spec.ref_net
    cavities, notes = find_cavities(board, net, ref_net)
    if not cavities:
        return _Plane(key, [], list(notes))
    ports, stitches, port_notes = find_ports(board, spec, cavities, decap_refs)
    ports, islands, gate, port_notes, path_notes = _paths(board, spec, cavities, ports, stitches, port_notes)
    notes = [*notes, *port_notes, *_vrm_note(spec, decap_refs), *path_notes]
    branches = [port_branches(board, p, net, ref_net, cavities) for p in ports]
    notes += [b.note for b in branches if b is not None and b.note is not None]
    ports = [replace(p, connection="vias") if p.nodes and p.connection == "path" and b is not None and b.fallback
             else p for p, b in zip(ports, branches)]  # a mixed port whose branch fell back (module docstring, 2.)
    plan = auto_h_of(cavities, ports, stitches, f_top, islands)
    if plan.cells > BASE_UNKNOWN_CAP:  # before anything is meshed: no plane model (run_pdn_plane: the legacy model)
        return _Plane(key, [], [_too_fine(plan, cavities, net, ref_net), *notes])
    h = plan.h
    branches, local, local_notes = correct_ports(board, spec, cavities, ports, islands, branches, h)
    local, local_notes = _plain_gate(ports, local, local_notes)
    flags = _flag_notes(ports, notes)
    lifted = {n for name, r in local.items() if r.local == "corrected" for n in flags.get(name, ())}
    notes = [*(n for n in notes if n not in lifted), *local_notes]
    floor = h_floor(ports, stitches, islands)
    hb = _finer_h(h, floor)
    report({"phase": "mesh", "step": 0, "steps": 2})
    base = _mesh(cavities, ports, stitches, h, net, islands)
    report({"phase": "mesh", "step": 1, "steps": 2})
    other, skip = _pair_mesh(cavities, ports, stitches, branches, 2 * h if hb is None else hb, base, net, islands)
    report({"phase": "mesh", "step": 2, "steps": 2})
    meshes = [base] if other is None else [base, other]
    report({"phase": "modes", "step": 0, "steps": len(meshes)})
    pmap(lambda fld: _model(fld, f_top, MODAL_TOL), meshes)  # side by side (threads.pmap)
    report({"phase": "modes", "step": len(meshes), "steps": len(meshes)})
    if other is not None and other.model is None:  # not passive: skipped, h signs off
        skip = _skipped(other, f"its modal model is not passive ({'; '.join(other.model_notes)})")
        other = None
    if other is None:
        coarse, fine = None, base
    else:
        coarse, fine = (base, other) if hb is not None else (other, base)
    legacy, _, layers = find_plane_and_layers(board, net, ref_net, spec.port_ref)
    return _Plane(key, cavities, list(dict.fromkeys([*notes, *([skip] if skip else [])])), ports, stitches, branches,
                  fine, coarse, h, floor, f_top, legacy=(legacy, layers), net=net, vrm=_vrm_ref(spec, decap_refs),
                  islands=islands, path_gate=gate, local=local)


def local_gate_closed(kind: str) -> str:
    """Why a port of the local correction set of `kind` ("multi_pin" or "two_pad") is not corrected while its kind's
    recorded FastHenry gate (local.correct.local_validated) has not passed, in plain words (ruling R8.1); the gate's own
    reason is in the report's plane model section (report.local_gate_reason)."""
    return f"the local correction has not passed its FastHenry validation for {LOCAL_KINDS[kind]} parts"


def _plain_gate(ports: list[Port], local: dict[str, LocalResult], notes: list[Note]
                ) -> tuple[dict[str, LocalResult], list[Note]]:
    """correct_ports' results and INFO notes with each closed-gate reason ("the local gate has not passed (<the gate's
    reason>)") in plain words (local_gate_closed, ruling R8.1); every other result and note as given. The frozen local
    package keeps its own wording, so the words are rendered here."""
    kinds = {p.name: p.kind for p in ports}
    out, plain = dict(local), {}
    for name, res in local.items():
        ok, why = local_correct.local_validated(res.kind)
        old = f"the local gate has not passed ({why})"
        if ok or res.local != f"not corrected: {old}":
            continue
        new = local_gate_closed(res.kind)
        out[name] = replace(res, local=f"not corrected: {new}")
        head = f"{name} ({kinds[name]}): its pad on the plate is not corrected by a local field solve: "
        plain[head + old] = head + new
    return out, [Note(plain[n], n.severity, n.net, n.code, n.layer, n.at_mm) if n in plain else n for n in notes]


def _flag_notes(ports: list[Port], notes: list[Note]) -> dict[str, list[Note]]:
    """Each port's relief and plate-pad CAUTIONs among `notes` (paths.find_reliefs', find_plate_pads'), by Port.name:
    a CAUTION that starts with "<name> (<kind>): " and says "through a thermal relief" or "the part has no body
    strip". The local correction lifts them for a port it corrects (design §7, Flags): its rail is no longer held."""
    out: dict[str, list[Note]] = {}
    for p in ports:
        head = f"{p.name} ({p.kind}): "
        mine = [n for n in notes if getattr(n, "severity", None) == CAUTION and n.startswith(head)
                and ("through a thermal relief" in n or "the part has no body strip" in n)]
        if mine:
            out[p.name] = mine
    return out


def _paths(board: Board, spec: RailSpec, cavities: list[Cavity], ports: list[Port], stitches: list[Stitch],
           port_notes: list[Note]) -> tuple[list[Port], list[PathIsland], Future | None, list[Note], list[Note]]:
    """Module docstring, step 2: the ports with no node reach the planes through their path islands (find_islands),
    the plate pieces left apart through bridges (find_bridges). (ports, islands, the path gate, port_notes, notes):
    - ruling R4.8: a port with no node is kept only with an island on each net it has pads off the plates of
      (paths.path_nets); one find_islands left out on either net is dropped with every island it alone holds (its
      notes, find_islands' and find_ports', say why); a mixed port (via nodes, Task 8b) is never dropped here: with
      no island it keeps its flat mounting fallback (the addendum's "When it fails"), find_islands' note saying so;
    - a port its islands connect has connection "path" and find_ports' note on it (not locally connected) is dropped;
      a port in the relief form (any connection form: a pad on a relief island, or a pad on its plate whose joint
      is a relief) has Port.relief (paths.find_reliefs, rulings R8.7, R8.11, R10.2: its rail is not signed off),
      and then a port in the plate-pad form (a part with no body strip whose pad lies on its plate, a relief pad
      aside) has Port.plate_pads (paths.find_plate_pads: its rail is not signed off either);
    - islands: the kept ports' islands, then the bridges among the kept ports and islands;
    - the path gate: paths_validated started beside the rest of the build (threads.start) where islands is not
      empty, else None (R5.4: an island-free run never calls it);
    - notes: find_islands', find_reliefs', find_plate_pads' and find_bridges' notes (every island's, relief port's,
      plate-pad port's and bridge's)."""
    found, notes = find_islands(board, spec, cavities, ports)
    need = path_nets(board, spec, cavities, ports)
    have: dict[str, set[str]] = {}
    for isl in found:
        for name in isl.ports:
            have.setdefault(name, set()).add(isl.net)
    nodes = {p.name for p in ports if p.nodes}
    drop = {name for name, nets in need.items() if name not in nodes and not set(nets) <= have.get(name, set())}
    on = set(have) - drop
    islands = [isl for isl in found if set(isl.ports) & on]
    gate = start(paths_validated) if islands else None
    said = {text for p in ports if p.name in on for text in p.notes}
    ports = [replace(p, connection="path") if p.name in on else p for p in ports if p.name not in drop]
    ports, relief_notes = find_reliefs(board, spec, cavities, ports, islands)
    ports, plate_notes = find_plate_pads(board, spec, cavities, ports)
    bridges, bridge_notes = find_bridges(board, spec, cavities, ports, stitches, islands)
    if bridges and gate is None:
        gate = start(paths_validated)
    return (ports, [*islands, *bridges], gate, [n for n in port_notes if n not in said],
            [*notes, *relief_notes, *plate_notes, *bridge_notes])


def _both(plane: tuple[bool, str], path: tuple[bool, str]) -> tuple[bool, str]:
    """The run's validated flag from the plane model's gate (cases 1-8, 9a) and the path gate (case 9): the first that
    fails, else both summaries (R5.4)."""
    if not plane[0]:
        return plane
    if not path[0]:
        return path
    return True, f"{plane[1]}; {path[1]}"


def _too_fine(plan, cavities: list[Cavity], net: str, ref_net: str) -> Note:
    """The UNVALIDATED note of a rail whose mesh at auto_h would pass BASE_UNKNOWN_CAP (mesh.AutoH `plan`): what sets
    h (the island whose neck does, named by its cavity's layers, its centre, area and neck), the estimated unknowns,
    and the legacy model used instead."""
    h_mm, cells = plan.h * 1e3, f"{plan.cells:,.0f}"
    if plan.island is not None:
        k, part, neck = plan.island
        c, (x, y) = cavities[k], part.centroid.coords[0]
        what = (f"the island of {net} on {c.rail_layer} over {ref_net} on {c.ref_layer} at ({x * 1e3:.3g}, "
                f"{y * 1e3:.3g}) mm ({part.area * 1e6:.3g} mm² and a {neck * 1e3:.3g} mm neck as meshed, with the "
                f"fringing extension) forces h = {h_mm:.3g} mm"
                + (" (with the via floor)" if plan.why == "floor" else ""))
    else:
        what = f"h = {h_mm:.3g} mm, set by {'the via floor' if plan.why == 'floor' else 'the top frequency'},"
    return Note(f"mesh too fine: {what}, about {cells} unknowns over the plane model's cap of "
                f"{BASE_UNKNOWN_CAP:,}: legacy lumped model used (widen or remove the island, or leave the rail on "
                "the legacy model)", UNVALIDATED)


def _finer_h(h: float, floor: float) -> float | None:
    """The finer mesh of a convergence pair over h, at or above the via floor (R12.3: every via column's near-field
    self correction >= 0; a pad node's may be negative, ruling R2.2: _non_passive_branches): h / 2, else the floor
    when it is at most CONV_RHO_MAX h, else None (the pair is then (2 h, h))."""
    if h / 2 >= floor * (1 - 1e-9):
        return h / 2
    if floor <= CONV_RHO_MAX * h * (1 + 1e-9):
        return floor
    return None


def _limits(rho: float) -> tuple[float, float]:
    """(delta, peak shift) limits of a pair at ratio rho = h_fine / h_coarse (R12.3): Richardson's estimate of the
    finer result's error, change x rho^2 / (1 - rho^2) (second order), within 1 % for |Z_in| and 1/3 % for the peaks:
    spec §5.6's CONV_DZ and CONV_PEAK at rho = 1/2, scaled by (1 - rho^2) / (3 rho^2)."""
    k = (1 - rho * rho) / (3 * rho * rho)
    return CONV_DZ * k, CONV_PEAK * k


def _vrm_ref(spec: RailSpec, decap_refs: list[str]) -> str | None:
    """spec.source_ref when it has the "vrm" role among the ports (_roles: not also a decap or load), else None (no
    source_ref, or one that is also a decap or load: _vrm_note)."""
    return spec.source_ref if spec.source_ref and dict(_roles(spec, decap_refs)).get(spec.source_ref) == "vrm" else None


def _vrm_note(spec: RailSpec, decap_refs: list[str]) -> list[Note]:
    """M3.5: the VRM's ref already has a decap or load port, so there is no VRM port and no VRM element."""
    kind = dict(_roles(spec, decap_refs)).get(spec.source_ref)
    if not spec.source_ref or kind in (None, "vrm"):
        return []
    return [Note(f"{spec.source_ref}, the VRM, is also a {kind} port of the rail: it gets no VRM port, so the VRM "
                 "model is not attached in the plane model", UNVALIDATED)]


def _mesh(cavities, ports, stitches, h: float, net: str, islands=()) -> _Field:
    sys = build_system(cavities, ports, stitches, h, islands)
    try:
        dl, notes = near_correction(sys)
    except ValueError as e:  # overlapping barrels: a board error (C12.2)
        raise DcSetupError(f"rail {net}: the plane model cannot be built: {e}") from e
    return _Field(sys, sp.csr_matrix(dl), list(notes))


def _skipped(fld: _Field | float, why: str, n: int | None = None) -> Note:
    h = fld if isinstance(fld, float) else fld.sys.h
    n = fld.unknowns if n is None else n
    return Note(f"plane model: the convergence mesh h = {h * 1e3:.3g} mm ({n} unknowns) is skipped: {why}: not "
                "converged", UNVALIDATED)


def _pair_mesh(cavities, ports, stitches, branches, h: float, ref: _Field, net: str, islands=()
               ) -> tuple[_Field | None, Note | None]:
    """The mesh at h for a convergence pair with `ref`, or (None, the UNVALIDATED note why it is skipped): over
    UNKNOWN_CAP (estimated from ref's unknowns first), a port branch non-passive with its near-field correction (its
    via nodes: _non_passive_branches), or the stitch runs' inductance not positive definite (module docstring, step
    3)."""
    est = round(ref.unknowns * (ref.sys.h / h) ** 2)
    if est > UNKNOWN_CAP:
        return None, _skipped(h, f"over the cap of {UNKNOWN_CAP} unknowns (h = {ref.sys.h * 1e3:.3g} mm has "
                                 f"{ref.unknowns})", est)
    fld = _mesh(cavities, ports, stitches, h, net, islands)
    if fld.unknowns > UNKNOWN_CAP:
        return None, _skipped(fld, f"over the cap of {UNKNOWN_CAP} unknowns")
    bad = _non_passive_branches(fld, ports, branches)
    if bad:
        return None, _skipped(fld, f"the near-field correction leaves the branch of {_names(bad)} non-passive")
    m = sp.diags(fld.sys.run_l) + fld.sys.run_cols.T @ fld.dl @ fld.sys.run_cols
    if not _positive_definite(sp.csc_matrix(m)):
        return None, _skipped(fld, "the near-field correction leaves the stitch runs' inductance not positive "
                                   "definite")
    return fld, None


def _finer(plane: _Plane, f_top: float, report) -> _Field | None:
    """One more refinement of plane.fine (spec §5.6, R12.2), built once per cache entry: _finer_h of fine's h, checked
    as _pair_mesh, with its modal model; None (plane.finer_note says why) when there is none. The entry records it
    only once it is built: a run stopped within it (module docstring: Progress) leaves the entry as it was."""
    if not plane.finer_tried:
        fld, note = None, None
        hc = _finer_h(plane.fine.sys.h, plane.floor)
        if hc is None:
            note = Note(f"plane model: no finer mesh than h = {plane.fine.sys.h * 1e3:.3g} mm at or above the via "
                        f"floor of {plane.floor * 1e3:.3g} mm for one more convergence step", UNVALIDATED)
        else:
            report({"phase": "mesh", "step": 0, "steps": 1})
            fld, note = _pair_mesh(plane.cavities, plane.ports, plane.stitches, plane.branches, hc, plane.fine,
                                   plane.net, plane.islands)
            report({"phase": "mesh", "step": 1, "steps": 1})
        if fld is not None:
            report({"phase": "modes", "step": 0, "steps": 1})
            _model(fld, f_top, MODAL_TOL)
            report({"phase": "modes", "step": 1, "steps": 1})
            if fld.model is None:
                fld, note = None, _skipped(fld, f"its modal model is not passive ({'; '.join(fld.model_notes)})")
        plane.finer, plane.finer_note, plane.finer_tried = fld, note, True
    return plane.finer


def _non_passive_branches(fld: _Field, ports: list[Port], branches: list[Branches | None]) -> list[str]:
    """Ports whose branch inductance with its plate segments and its columns' near-field correction, l_p +
    diag(plate_l) + ΔL_pp, is not positive definite on this mesh (spec §5.2), over the port's via nodes.

    A via node's ΔL_pp, which can go negative on a mesh finer than the floor, sits in series with its branch, so a
    sum not positive is a branch gone non-passive. A pad node (ViaNode.pad, ports.py rule A) is left out (ruling
    R2.2): it has no branch (l_p and plate_l 0), and its ΔL_pp, (µ0 d / 2π) ln(r_e / r_pad) on a cell centre,
    negative once r_pad > r_e = 0.1985 h (anywhere in a cell once r_pad > 0.72 h), is the finite pad's own field: the
    lattice's near field inside the pad taken out, whatever the mesh. What must stay passive there is the column's
    own Z_v, its lattice spreading inductance plus ΔL_pp, which is the port's whole lifted impedance: the modal
    model's static check covers it (modal.build_modal, M6.1: the port columns' static inductance, ΔL included, on the
    currents that charge no constant mode; not passive, the pair's mesh is skipped as "its modal model is not
    passive", and the sign-off mesh is swept with direct solves). A port of pad nodes only is never named."""
    cols = port_columns(fld.sys)
    bad = []
    for port, br in zip(ports, branches):
        rows = [r for r, n in enumerate(port.nodes) if not n.pad and (n.key, n.cavity) in cols]
        if br is None or not rows:
            continue
        c = [cols[(port.nodes[r].key, port.nodes[r].cavity)] for r in rows]
        lp = np.full((len(rows), len(rows)), br.l[0, 0]) if br.tied else br.l[np.ix_(rows, rows)]
        tot = lp + np.diag([port.plate_l[r] for r in rows]) + fld.dl[c][:, c].toarray()
        if np.linalg.eigvalsh(0.5 * (tot + tot.T))[0] <= 0:
            bad.append(port.ref)
    return bad


def _model(fld: _Field, f_top: float, tol: float) -> None:
    """build_modal on the mesh (its ΔL) into fld.model, None (direct solves) where it is not passive; its notes."""
    model = build_modal(fld.sys, f_top, tol, dl=fld.dl)
    fld.use(model if model.ok else None)
    fld.tol, fld.model_notes = tol, list(model.notes)


def _proximity_notes(sys: PlaneSystem) -> list[Note]:
    """R11.4: via pairs closer than PROXIMITY_MIN sqrt(r_p r_q) whose proximity term is outside the validated range:
    only pairs that get the term (nearfield.proximity_pairs: two barrels in one part of a cavity, both spreads on their
    vias). A pair with a contact node (a pad node, a path island's plate-edge entry: R4.7) or with a barrel whose
    spread is off its centre gets none, so it is left out (M2.1, M9.5)."""
    pairs = [f"{a}-{z}" for a, z in proximity_pairs(sys, PROXIMITY_MIN)]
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
                             port_columns(fld.sys), plane.islands)
    return kept, notes


class _Curve:
    """z_of for pdn.run's sweep helpers on one mesh: Z_board per εr scale, the elements per ESL and derate corner,
    Z_in at the load. Z_board is the mesh's (_Field.zb_memo) where it was evaluated before, by this run or an earlier
    one on other elements (they never change it, R12.7), else evaluated and kept; the last frequency array's is also
    held for the corners of one call. Nominal calls record the Z_board self term at the load (M3), Z_in at the
    other loads and the elements' shares of the load current (network.element_currents) per frequency. A grid_only
    curve (curve_for on a mesh swept with direct solves) evaluates nothing: it has Z_board only where the memo holds
    it (at_hand), and asking it for any other value raises LookupError."""

    def __init__(self, fld: _Field, plane: _Plane, decaps: list[Decap], vrm: Vrm, load_ref: str,
                 scales: tuple[float, ...] = GUARD_EPS, grid_only: bool = False):
        self.fld, self.plane, self.decaps, self.vrm = fld, plane, decaps, vrm
        self.scales = scales  # the εr scales the sweep asks for: a new frequency array's are evaluated together
        self.grid_only = grid_only
        self.kept, _ = _kept(fld, plane)
        self.ports = [plane.ports[i] for i in self.kept]
        self.cols = port_columns(fld.sys)
        self.load = next(k for k, p in enumerate(self.ports) if p.ref == load_ref)
        self.others = [k for k, p in enumerate(self.ports) if p.kind == "load" and k != self.load]
        self._f: np.ndarray | None = None
        self._zb: dict[float, np.ndarray] = {}
        self.self_term: dict[float, complex] = {}
        self.other_z: dict[float, np.ndarray] = {}
        self.shares: dict[float, dict[str, complex]] = {}
        self._const: dict[tuple[float, float], tuple[np.ndarray, np.ndarray]] = {}  # (f, eps) -> constant_part
        self._gp: np.ndarray | None | bool = False  # _pad_modes, False until worked out

    def zb(self, f: np.ndarray, eps: float) -> np.ndarray:
        """Z_board (F, P, P) at the kept ports at f and eps (class docstring)."""
        return self.zb_at(f, (eps,))[eps]

    def held(self, f: np.ndarray, eps: float = 1.0) -> np.ndarray:
        """The frequencies of f at which the mesh's memo keeps Z_board at eps (every one a sweep evaluated, up to
        ZB_MEMO_BYTES)."""
        return np.array([x for x in np.asarray(f, dtype=np.float64) if (float(eps), float(x)) in self.fld.zb_memo])

    def at_hand(self, f: np.ndarray, eps: float = 1.0) -> np.ndarray:
        """(F,) bool: where the curve gives Z_board at eps: everywhere (evaluated where not kept) unless grid_only, else
        where the memo holds it."""
        f = np.asarray(f, dtype=np.float64)
        if not self.grid_only:
            return np.ones(f.shape, dtype=bool)
        return np.array([(float(eps), float(x)) in self.fld.zb_memo for x in f], dtype=bool)

    def zb_at(self, f: np.ndarray, scales: tuple[float, ...]) -> dict[float, np.ndarray]:
        """Z_board (F, P, P) at f for each εr scale. The (scale, frequency) pairs not kept yet are evaluated side by
        side: split evenly over CHUNKS_PER_WORKER x workers() chunks (threads.pmap), a chunk evaluating its run of
        each scale in one call; in this thread when the reduced system is too small to gain (PARALLEL_MIN_N)."""
        f = np.asarray(f, dtype=np.float64)
        memo = self.fld.zb_memo
        got = {e: [memo.get((float(e), float(x))) for x in f] for e in scales}
        todo = [(e, i) for e, g in got.items() for i, z in enumerate(g) if z is None]
        if todo and self.grid_only:
            raise LookupError(f"no Z_board at {len(todo)} (scale, frequency) pairs: this curve evaluates none (its "
                              "mesh is swept with direct solves)")
        if todo:
            m = self.fld.model
            par = m is None or m.red_k.shape[1] + m.red_m.shape[0] >= PARALLEL_MIN_N
            chunks = np.array_split(np.arange(len(todo)), workers() * CHUNKS_PER_WORKER if par else 1)

            def runs(chunk: np.ndarray) -> list[tuple[float, np.ndarray]]:  # (scale, frequency indices)
                out: dict[float, list[int]] = {}
                for j in chunk:
                    out.setdefault(todo[j][0], []).append(todo[j][1])
                return [(e, np.array(idx, dtype=np.int64)) for e, idx in out.items()]

            def evaluate(chunk: np.ndarray) -> list[tuple[float, np.ndarray, np.ndarray]]:
                return [(e, idx, self._board(self.fld.z_vias(f[idx], e), f[idx])) for e, idx in runs(chunk)]

            work = [c for c in chunks if len(c)]
            for part in (pmap(evaluate, work) if par else [evaluate(c) for c in work]):
                for e, idx, z in part:
                    self.fld.remember(e, f[idx], z)
                    for i, zi in zip(idx, z):
                        got[e][i] = zi
        p = len(self.kept)
        return {e: np.array(g).reshape(len(f), p, p) for e, g in got.items()}

    def _board(self, z_vias: np.ndarray, f: np.ndarray) -> np.ndarray:
        zb, kept, _ = z_board(z_vias, f, self.plane.ports, self.plane.branches, self.cols, self.plane.islands)
        assert kept == self.kept
        return zb

    def __call__(self, f: np.ndarray, esl_s: float, der_s: float, eps_s: float) -> np.ndarray:
        if f is not self._f:
            self._f, self._zb = f, {}
        if eps_s not in self._zb:
            self._zb.update(self.zb_at(f, tuple(e for e in dict.fromkeys((eps_s, *self.scales)) if e not in self._zb)))
        zb = self._zb[eps_s]
        zel = z_elements(f, self.ports, self.decaps, self.vrm, esl_s, der_s)
        z = z_in(zb, zel, self.load)
        if (esl_s, der_s, eps_s) == (1.0, 1.0, 1.0):
            others = np.array([z_in(zb, zel, k) for k in self.others]).reshape(len(self.others), len(f))
            shares = element_currents(port_currents(zb, zel, self.load), zel, f, self.ports, self.decaps, self.vrm)
            for i, x in enumerate(f):
                self.self_term[float(x)] = complex(zb[i, self.load, self.load])
                self.other_z[float(x)] = others[:, i]
                self.shares[float(x)] = {k: complex(v[i]) for k, v in shares.items()}
        return z

    def checked(self, zb: np.ndarray, f: float, eps: float, esl_s: float = 1.0, der_s: float = 1.0,
                z_vias: Callable[[], np.ndarray] | None = None) -> np.ndarray:
        """What the guard compares at one check point (spec §5.4), from Z_board (P, P) at f and eps: Z_in at the load
        with the elements at the ESL and derate scales esl_s, der_s, and Z_board's self term at the load less the
        constant (plane-capacitance) modes both solves carry, lossy (direct.constant_part: G Y^-1 G^T at the via
        level, from the solves' own Y' with tan_d and the εr scale), which leaves the spreading. When each kept port's
        columns share one row of G (_pad_modes), that part lifts through the branch networks to Gp Y^-1 Gp^T exactly
        (z_board's system: with W = W_r + T Gp K Gp^T T^T, Z_board = Z_board,r + Gp K Gp^T), so the load's term is
        subtracted from Z_board; otherwise z_vias() gives the via-level Z zb came from, which is lifted again without
        it."""
        fa = np.array([f])
        zin = z_in(zb[None], z_elements(fa, self.ports, self.decaps, self.vrm, esl_s, der_s), self.load)[0]
        key = (float(f), float(eps))
        if key not in self._const:
            self._const[key] = constant_part(self.fld.sys, key[0], key[1])
        g, y = self._const[key]
        if not g.shape[1]:
            return np.array([zin, zb[self.load, self.load]])
        gp = self._pad_modes(g)
        if gp is not None:
            gl = gp[self.load]
            return np.array([zin, zb[self.load, self.load] - gl @ np.linalg.solve(y, gl)])
        rest = self._board((z_vias() - g @ np.linalg.solve(y, g.T))[None], fa)[0, self.load, self.load]
        return np.array([zin, rest])

    def _pad_modes(self, g: np.ndarray) -> np.ndarray | None:
        """(P, n): the row of G (direct.constant_part) each kept port's columns share, or None when a port's columns
        have different rows (a port over sets no stitch run joins), or the entry has path islands (their branches run
        between entry columns, which may lie in sets of their own: a bridge's do): checked then takes the constant
        modes out at the via level. G depends on the topology only, so this is worked out once."""
        if self._gp is False and self.plane.islands:
            self._gp = None
        if self._gp is False:
            rows = []
            for p in self.ports:
                r = g[[self.cols[(n.key, n.cavity)] for n in p.nodes if (n.key, n.cavity) in self.cols]]
                if not np.allclose(r, r[:1], rtol=0, atol=1e-9 * max(1.0, float(np.abs(g).max()))):
                    rows = None
                    break
                rows.append(r[0])
            self._gp = None if rows is None else np.array(rows)
        return self._gp


def _sweep_curve(curve: _Curve, f: np.ndarray, report) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    report({"phase": "sweep", "step": 0, "steps": 1})
    out = _refine_peaks(f, *_sweep(f, curve), curve)
    report({"phase": "sweep", "step": 1, "steps": 1})
    return out


def _check_points(f: np.ndarray, zc: np.ndarray, corners: np.ndarray, f_max: float
                  ) -> list[tuple[float, float, float, float]]:
    """The guard's check points (f, esl_s, der_s, eps_s) on a sweep refined by pdn.run._refine_peaks (f, the nominal
    Z_in, the corners' |Z_in| in CORNERS order) (spec §5.4: every refined peak, and the εr corners): F_GUARD within the
    sweep and f_max at the GUARD_EPS scales with the nominal elements; every local maximum of the nominal |Z_in| at
    εr 1 only (R12.10; the corners' peaks carry the other εr scales); every local maximum of the band's upper edge (the other peaks _refine_peaks refines) at the corner that sets the
    edge there, its ESL, derate and εr scales (the nominal where it is the edge)."""
    z = np.abs(zc)
    lo, hi = f.min() * (1 - 1e-12), f.max() * (1 + 1e-12)
    fixed = [x for x in (*F_GUARD, f_max) if lo <= x <= hi]
    points = [(float(x), 1.0, 1.0, eps) for eps in GUARD_EPS for x in np.unique(fixed)]
    points += [(float(x), 1.0, 1.0, 1.0) for x in f[_local_maxima(z)]]
    if len(corners):
        rows = np.vstack([z, corners])
        scales = [(1.0, 1.0, 1.0), *CORNERS]
        points += [(float(f[i]), *scales[int(np.argmax(rows[:, i]))]) for i in _local_maxima(rows.max(axis=0))]
    return list(dict.fromkeys(points))


def _guard(curve: _Curve, points: list[tuple[float, float, float, float]]) -> float:
    """The worst relative modal-vs-direct difference of curve.checked over the check points (f, esl_s, der_s, eps_s;
    _check_points), 0 for direct solves. The direct solves of new (f, eps) pairs run side by side (threads.pmap)."""
    fld = curve.fld
    if fld.model is None:
        return 0.0
    pairs = list(dict.fromkeys((x, eps) for x, _, _, eps in points))
    todo = [k for k in pairs if k not in fld.direct_z]
    for key, z in zip(todo, pmap(lambda k: z_vias_direct(fld.sys, k[0], k[1], dl=fld.dl), todo)):
        fld.direct_z[key] = z
    modal = {}
    for eps in dict.fromkeys(eps for _, eps in pairs):
        fs = [x for x, e in pairs if e == eps]
        modal.update({(x, eps): z for x, z in zip(fs, curve.zb(np.array(fs), eps))})
    worst = 0.0
    for x, esl_s, der_s, eps in points:
        zv = fld.direct(x, eps)
        zd = curve._board(zv[None], np.array([x]))[0]
        a = curve.checked(modal[(x, eps)], x, eps, esl_s, der_s,
                          lambda x=x, eps=eps: fld.model.z_vias(np.array([x]), eps)[0])
        b = curve.checked(zd, x, eps, esl_s, der_s, lambda zv=zv: zv)
        worst = max(worst, float(np.max(np.abs(a - b) / np.abs(b))))
    return worst


def _signoff(fld: _Field, plane: _Plane, decaps, vrm, load_ref: str, grid: np.ndarray, f_max: float, report,
             beside: Callable[[np.ndarray, np.ndarray], object] | None = None, f_top: float | None = None
             ) -> tuple[_Curve, np.ndarray, np.ndarray, np.ndarray, float, list[Note], Future | None]:
    """The sign-off sweep on one mesh with its guard and remedies (module docstring, steps 5 and 6): (curve, f, Z_in
    nominal, corners, guard error, the remedy's note, beside's future). beside(f, |Z_in|), when given, runs in a thread
    of its own (threads.start) while the guard's direct solves run; its future comes back when the sweep it was given
    signs off (the guard passed), else None (it is waited for and dropped)."""
    curve = _Curve(fld, plane, decaps, vrm, load_ref)
    f, zc, corners = _sweep_curve(curve, grid, report)
    early = None if beside is None else start(lambda: beside(f, np.abs(zc)))
    try:
        err = _guard(curve, _check_points(f, zc, corners, f_max))
    except BaseException:
        _wait(early)
        raise
    if err > GUARD_TOL and early is not None:
        early.exception()  # waited for: not the sign-off sweep
        early = None
    if err > GUARD_TOL and fld.tol > MODAL_TOL / 10 * (1 + 1e-9):  # rebuild once at tol / 10 (spec §5.4)
        report({"phase": "modes", "step": 0, "steps": 1})
        _model(fld, float(grid.max()) if f_top is None else f_top, MODAL_TOL / 10)
        report({"phase": "modes", "step": 1, "steps": 1})
        curve = _Curve(fld, plane, decaps, vrm, load_ref)
        f, zc, corners = _sweep_curve(curve, grid, report)
        err = _guard(curve, _check_points(f, zc, corners, f_max))
    if err <= GUARD_TOL:
        return curve, f, zc, corners, err, [], early
    note = Note(f"plane model: the modal sweep misses its direct-solve check ({err * 100:.2g} % against "
                f"{GUARD_TOL * 100:g} %): swept with direct solves", CAUTION)
    fld.use(None)  # still over: direct solves at every frequency
    curve = _Curve(fld, plane, decaps, vrm, load_ref)
    f, zc, corners = _sweep_curve(curve, grid, report)
    return curve, f, zc, corners, 0.0, [note], None


def _wait(early: Future | None) -> None:
    """Wait for the convergence check beside the guard (when there is one) on a run that is stopping: it sweeps the
    entry's coarser mesh, which plane.lock guards only while the run lasts (module docstring: Progress)."""
    if early is not None:
        early.exception()


def _has_port(fld: _Field, plane: _Plane, ref: str) -> bool:
    return any(plane.ports[i].ref == ref for i in _kept(fld, plane)[0])


def _pair(coarse: _Field | None, sign: _Field, plane: _Plane, decaps, vrm, load_ref: str, f: np.ndarray,
          z: np.ndarray, f_max: float, report) -> tuple[float | None, float | None, float | None, bool]:
    """(delta, peak_shift, rho, converged) of the pair (coarse, sign) against the sign-off curve (f, z); all None and
    False without a pair or when the sign-off port is not in the coarser mesh (module docstring, step 7)."""
    if coarse is None:
        return None, None, None, False
    rho = sign.sys.h / coarse.sys.h
    if not _has_port(coarse, plane, load_ref):
        return None, None, rho, False
    report({"phase": "converge", "step": 0, "steps": 1})
    delta, shift = _convergence(coarse, plane, decaps, vrm, load_ref, f, z, f_max)
    report({"phase": "converge", "step": 1, "steps": 1})
    dz, pk = _limits(rho)
    return delta, shift, rho, delta <= dz and shift <= pk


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


def _run(board, spec, given: list[Decap], vrm, z_target, f_max, grid, plane: _Plane, validated, report,
         t0, fullwave: FwResult | None = None) -> PdnResult:
    decaps = _element_decaps(board, spec, given)
    f_top = plane.f_top  # a modal model rebuilt below is the entry's: for its own top, whatever the sweep's
    sign, coarse = plane.fine, plane.coarse

    def signed(coarse: _Field | None, sign: _Field):
        """_signoff on sign, then _pair against coarse (the coarser mesh follows the sign-off mesh's remedy, module
        docstring step 6); the pair's check runs beside the guard when no remedy is pending on coarse."""
        beside = None
        if coarse is not None and coarse.model is not None and sign.model is not None and coarse.tol <= sign.tol:
            def beside(f, z):
                return _pair(coarse, sign, plane, decaps, vrm, spec.port_ref, f, z, f_max, lambda _: None)
        *out, early = _signoff(sign, plane, decaps, vrm, spec.port_ref, grid, f_max, report, beside, f_top)
        if early is not None:
            try:
                report({"phase": "converge", "step": 0, "steps": 1})
            except BaseException:  # a stop (module docstring: Progress)
                _wait(early)
                raise
            pair = early.result()
            report({"phase": "converge", "step": 1, "steps": 1})
            return *out, pair
        if coarse is not None and coarse.model is not None and (sign.model is None or coarse.tol > sign.tol):
            if sign.model is None:
                coarse.use(None)
            else:
                _model(coarse, f_top, sign.tol)
        return *out, _pair(coarse, sign, plane, decaps, vrm, spec.port_ref, out[1], np.abs(out[2]), f_max, report)

    curve, f, zc, corners, err, remedy, pair = signed(coarse, sign)
    tail = ""
    if coarse is not None and not pair[-1]:  # not converged: one more refinement (spec §5.6, R12.2)
        finer = _finer(plane, f_top, report)
        if finer is not None and _has_port(finer, plane, spec.port_ref):
            coarse, sign = sign, finer
            curve, f, zc, corners, err, remedy, pair = signed(coarse, sign)
        elif plane.finer_note is not None:
            tail = f"; {plane.finer_note}"
        else:
            tail = f"; {spec.port_ref} is not in the finer mesh h = {finer.sys.h * 1e3:.3g} mm"
    delta, shift, rho, converged = pair
    plane.signoff = sign
    kept, zb_notes = _kept(sign, plane)
    in_model = [plane.ports[i] for i in kept]
    notes = [*plane.notes, *sign.notes, *zb_notes, *_reach_notes(board, in_model, plane, f_max),
             *element_notes(in_model, decaps), *remedy]
    if spec.computed_mount_l is False and any(d.refs for d in decaps):  # set off by the user (R12.9)
        notes.append(Note("plane model: the decaps' mounting is computed from the board (each port's branch network); "
                          "the switch computed_mount_l, off, applies to the legacy model only", INFO))
    if coarse is not None and delta is None:
        notes.append(Note(f"plane model not converged: {spec.port_ref} is not in the model at h = "
                          f"{coarse.sys.h * 1e3:.3g} mm, so the convergence check against h = {sign.sys.h * 1e3:.3g} "
                          f"mm is not made{tail}", UNVALIDATED))
    elif delta is not None and not converged:
        dz, pk = _limits(rho)
        notes.append(Note(f"plane model not converged: from h = {coarse.sys.h * 1e3:.3g} mm to {sign.sys.h * 1e3:.3g} "
                          f"mm |Z_in| changes by up to {delta * 100:.2g} % up to f_max (limit {dz * 100:.2g} %) and "
                          f"its peaks shift by {shift * 100:.2g} % (limit {pk * 100:.2g} %){tail}", UNVALIDATED))
    band = f[f <= f_max * (1 + 1e-12)]
    held = curve.held(band)  # the 2D sweep's band, where Z_board is kept (dz_removed_ohm)
    if len(held) < len(band):
        notes.append(Note(f"decap effectiveness: ΔZ if removed takes the worst |Z| over {len(held)} of the "
                          f"{len(band)} frequencies up to f_max, where the run kept Z_board", INFO))
    fw = None if fullwave is None else _fullwave(board, spec, curve, f, zc, corners, f_max, fullwave)
    if fw is not None:
        f, zc, corners = fw.f, fw.zc, fw.corners
        notes += fw.notes
    z = np.abs(zc)
    stack = np.vstack([z, corners])
    z_lo, z_hi = stack.min(axis=0), stack.max(axis=0)
    if not validated[0]:
        notes.append(Note(f"plane model not validated: {validated[1]}", UNVALIDATED))
    m2 = (float(f_max), float(abs(curve(np.array([float(f_max)]), 1.0, 1.0, 1.0)[0])))
    m3 = _m3(curve, f)
    if fw is not None and fw.rows is not None:  # §7.3: the worse of the two from f_lo up
        z, z_lo, z_hi = signoff_curve(f, z, (z_lo, z_hi), fw.rows, fullwave.f_lo)
        fw.d["source"] = signoff_source(f, np.abs(zc), fw.rows, fullwave.f_lo)
        at = np.flatnonzero(f == f_max)
        if len(at):
            m2 = (float(f_max), float(z[at[0]]))
        if m3 is not None and fullwave.f_lo <= m3[0] <= min(fullwave.f_top, float(f.max())):
            m3 = (m3[0], max(m3[1], float(abs(fw.zin(np.array([m3[0]]), 1.0, 1.0)[0]))))
    m1 = _first_violation(f, z, z_target, f_max)
    cursor = m1[0] if m1 else float(f_max)
    f3 = np.unique([F_LEFF, cursor, *held])
    zb3 = curve.zb(f3, 1.0)
    rows = effectiveness(zb3, z_elements(f3, curve.ports, decaps, vrm), f3, curve.load, curve.ports, cursor,
                         np.isin(f3, held) if len(held) else None)
    apart = [e["ref"] for e in rows if e["l_eff_h"] is None]
    if apart:
        notes.append(Note(f"{', '.join(apart)} reach the load only capacitively in the plane model (no conductive path "
                          "to it on the planes): no loop inductance", CAUTION))
    others = {curve.ports[k].ref: np.abs(np.array([curve.other_z[float(x)][i] for x in f]))
              for i, k in enumerate(curve.others)}
    shares = {k: np.array([curve.shares[float(x)][k] for x in f]) for k in curve.shares[float(f[0])]}
    legacy_plane, layers = plane.legacy
    st = board.stackup
    unconfirmed = [d.name for d in decaps if not d.confirmed]
    if vrm.source in ("default", "ai_extracted"):
        unconfirmed.append("VRM model")
    model = sign.model
    quality = PlaneQuality(sign.sys.h if coarse is None else coarse.sys.h, None if coarse is None else sign.sys.h,
                           delta, shift, converged, 0 if model is None else len(model.k2), err,
                           time.perf_counter() - t0, sign.unknowns, rho)
    ports = _port_rows(curve.ports, plane.islands, curve.cols, plane.local)
    return PdnResult(
        f, z, z_lo, z_hi, z_target, f_max, {"M1": m1, "M2": m2, "M3": m3}, unconfirmed,
        list(dict.fromkeys(notes)), zc, legacy_plane, spec.ref_net, list(decaps), vrm, layers,
        None if layers is None else abs(st.index(layers[0]) - st.index(layers[1])) == 1,
        _mounts(board, spec, plane, given), None, model="2d", ports=ports, z_board_key=plane.key,
        effectiveness=rows, quality=quality, legacy_z=np.abs(_z_total(f, given, vrm, legacy_plane)),
        other_loads=others, validated=validated, cavities=[_cavity_dict(c) for c in plane.cavities], shares=shares,
        fullwave=None if fw is None else fw.d)


@dataclass
class _Fw:
    """_fullwave's result: the sweep (f, Z_in, corners) with the full-wave peaks added, the full-wave |Z_in| rows
    (nominal, band low, band high; NaN outside [f_lo, f_top]) when it signs off, its Z_in at the elements' ESL and
    derate scales, PdnResult.fullwave and the notes."""

    f: np.ndarray
    zc: np.ndarray
    corners: np.ndarray
    rows: np.ndarray | None
    zin: Callable[[np.ndarray, float, float], np.ndarray] | None
    d: dict
    notes: list[Note]


def _fw_corners() -> tuple[tuple[float, float, float], ...]:
    """The (ESL, derate) corners of CORNERS at εr 1: the full-wave's dielectric is the board's, not scaled."""
    return tuple(dict.fromkeys((e, d, 1.0) for e, d, _ in CORNERS))


def _comparison_dict(c) -> dict:
    def num(x: float) -> float | None:
        return float(x) if math.isfinite(x) else None

    return {"peaks": [[num(a), num(b), num(r)] for a, b, r in c.peaks], "max_db": float(c.max_db),
            "at_hz": float(c.at_hz), "passed": bool(c.passed), "band": [float(c.band[0]), float(c.band[1])],
            "worst": c.worst, "peak_tol": c.peak_tol, "db_tol": c.db_tol, "causes": list(c.causes),
            "compared": bool(c.compared), "reason": c.reason, "judged": [float(c.judged[0]), float(c.judged[1])]}


def _fullwave(board: Board, spec: RailSpec, curve: _Curve, f: np.ndarray, zc: np.ndarray, corners: np.ndarray,
              f_max: float, fw: FwResult) -> _Fw:
    """The full-wave check against the sign-off curve (module docstring: Full-wave)."""
    ok, why = fullwave_validated(fw.preset)
    d = {"key": fw.key, "mode": fw.mode, "stale": bool(fw.stale), "used": False, "f_lo": float(fw.f_lo),
         "f_top": float(fw.f_top), "r_t": float(fw.r_t), "ports": list(fw.names), "runs": int(fw.runs),
         "cells": int(fw.cells), "rung_down": bool(fw.rung_down), "validated": [bool(ok), why], "comparison": None,
         "source": None, "notes": list(fw.notes), "preset": fw.preset, "capped": bool(fw.capped), "f_fw": None,
         "z_fw": None}
    out = _Fw(f, zc, corners, None, None, d, [])
    if fw.stale:
        out.notes.append(Note("full-wave result stale (the board, its stackup, mesh, ports or R_t changed since it "
                              "ran): not used", INFO))
        return out
    if fw.capped:
        out.notes.append(Note("full-wave: " + "; ".join(n for n in fw.notes if "time limit" in n)
                              if any("time limit" in n for n in fw.notes) else
                              f"full-wave: a run was stopped by the time limit: trusted above f_lo "
                              f"{fw.f_lo / 1e6:.0f} MHz only (spec §6.7)", CAUTION))
    late = [n for n in fw.notes if "rung down" in n]  # runs at their max_steps (compare: not the time-capped ones)
    if not fw.rung_down and (late or not fw.capped):  # a capped check keeps them (Task 20a's review, minor 5)
        out.notes.append(Note("full-wave: " + "; ".join(late) + " (spec §6.5)" if late else
                              "full-wave: a run ended without ringing down (not rung down): stopped by its max_steps; "
                              "trusted above f_lo", CAUTION))
    names2 = [p.name for p in curve.ports]
    common = [n for n in fw.names if n in names2]
    load = names2[curve.load]
    d["notes"] += [f"{n}: in the 2D model but not in the full-wave model (left out there, see its notes): open on both "
                   "sides in the comparison, and its element is not on the full-wave Z_in" for n in names2
                   if n not in fw.names]
    extra = [n for n in fw.names if n not in names2]
    d["notes"] += [f"{n}: a full-wave port the 2D model has not: left open" for n in extra]
    if load not in common or (fw.mode == "quick" and (extra or fw.names[fw.excite] != load)):
        d["notes"].append(f"the full-wave check cannot be compared: {load}, the sign-off load, is not its excited port "
                          "or not in it, or its quick run terminates ports the 2D model has not")
        out.notes.append(Note(f"full-wave check not compared: {d['notes'][-1]}", CAUTION))
        return out
    iw = [fw.names.index(n) for n in common]
    i2 = [names2.index(n) for n in common]
    lc = common.index(load)
    strap = {n: v for n, v in fw.strap_l.items() if n in common}
    top = min(float(fw.f_top), float(f.max()))  # neither model past its own top
    memo: dict[bytes, np.ndarray] = {}

    def fw_at(ff: np.ndarray) -> np.ndarray:  # the runs' DFT once per frequency array (the corners share it)
        ff = np.asarray(ff, dtype=np.float64)
        key = ff.tobytes()
        if key not in memo:
            memo[key] = fw.at(ff)
        return memo[key]

    if fw.mode == "quick":
        fc = replace(fw, names=tuple(common), excite=lc, z_term=fw.z_term[:, iw], strap_l=strap, f_top=top,
                     evaluate=lambda ff: fw_at(ff)[:, iw],
                     loads=None if fw.loads is None else lambda ff: np.asarray(fw.loads(ff))[:, iw])
    else:
        fc = replace(fw, names=tuple(common), zb=None if fw.zb is None else fw.zb[:, iw][:, :, iw], strap_l=strap,
                     f_top=top, evaluate=lambda ff: fw_at(ff)[:, iw][:, :, iw])

    def zb_2d(ff: np.ndarray) -> np.ndarray:
        return curve.zb(np.asarray(ff, dtype=np.float64), 1.0)[:, i2][:, :, i2]

    try:  # z_full_runs' cond check (an open port) at a frequency the comparison asks for: a CAUTION, not an abort
        c = compare(fc, zb_2d, fw.r_t, lc, f_max, board_facts(board, spec.net, spec.ref_net))
    except FullwaveError as e:
        d["notes"].append(f"not compared: {e}")
        out.notes.append(Note(f"full-wave not compared: {e}", CAUTION))
        return out
    d["comparison"] = _comparison_dict(c)
    if not c.compared:
        out.notes.append(Note(f"full-wave not compared: {c.reason}", CAUTION))
        return out
    if fw.mode != "full":
        on = (f >= fw.f_lo) & (f <= top)  # the quick check's |Z| at the load, the others in their terminations
        if on.any():
            d["f_fw"], d["z_fw"] = f[on].tolist(), np.abs(fc.at(f[on])[:, lc]).tolist()
        return out
    ports = [curve.ports[i] for i in i2]

    def zin(ff: np.ndarray, esl_s: float, der_s: float) -> np.ndarray:
        ff = np.asarray(ff, dtype=np.float64)
        return z_in(fc.at(ff), z_elements(ff, ports, curve.decaps, curve.vrm, esl_s, der_s), lc)

    def z_of(ff, esl_s, der_s, _eps):
        return zin(ff, esl_s, der_s)

    on = (f >= fw.f_lo) & (f <= top)
    if on.sum() < 3:
        d["notes"].append("the full-wave band [f_lo, f_top] holds fewer than 3 of the sweep's frequencies: not used")
        return out
    scales = _fw_corners()
    try:
        fb, zw, rows = _refine_peaks(f[on], *_sweep(f[on], z_of, scales), z_of, scales)  # its peaks on the grid too
    except FullwaveError as e:
        d["notes"].append(f"not used for the sign-off: {e}")
        out.notes.append(Note(f"full-wave not used (the 2D curve signs off): {e}", CAUTION))
        return out
    new = np.setdiff1d(fb, f)
    if len(new):
        zc_new, corners_new = _sweep(new, curve)
        order = np.argsort(np.concatenate([f, new]), kind="stable")
        f = np.concatenate([f, new])[order]
        zc = np.concatenate([zc, zc_new])[order]
        corners = np.hstack([corners, corners_new])[:, order]
    at = (f >= fw.f_lo) & (f <= top)
    k = np.searchsorted(fb, f[at])
    nom = np.abs(zw)
    fw_rows = np.full((3, len(f)), np.nan)
    fw_rows[0, at] = nom[k]
    fw_rows[1, at] = np.minimum(nom, rows.min(axis=0))[k]
    fw_rows[2, at] = np.maximum(nom, rows.max(axis=0))[k]
    d["used"] = True
    d["f_fw"], d["z_fw"] = f[at].tolist(), fw_rows[0, at].tolist()
    if not ok:
        out.notes.append(Note(f"full-wave not validated: {why}", UNVALIDATED))
    return _Fw(f, zc, corners, fw_rows, zin, d, out.notes)


def port_nodes(plane: _Plane, port: Port) -> tuple[ViaNode, ...]:
    """Where the port's current enters the planes: its nodes (find_ports), then (a "path" port) the entries of its
    path islands (_Plane.islands; island order): a mixed port's its vias' and its island's."""
    return port.nodes + tuple(n for isl, _ in _islands_of(plane.islands, port) for n in isl.entries)


def _islands_of(islands: list[PathIsland], port: Port) -> list[tuple[PathIsland, int]]:
    """(island, the port's index in it) for each island carrying `port` (at most one per net: spec.net's first);
    none for a port with nodes that is not a "path" port (a mixed port whose branch fell back: _build, its island's
    tie left open in Z_board)."""
    if port.nodes and port.connection != "path":
        return []
    return [(isl, isl.ports.index(port.name)) for isl in islands if port.name in isl.ports]


def _port_rows(ports: list[Port], islands: list[PathIsland], cols: dict[tuple[str, int], int],
               local: dict[str, LocalResult] | None = None) -> list[dict]:
    """PdnResult.ports: per port of the port matrix (`ports`, the kept ones) name, kind, ref, xy_mm, layer, n_vias
    (its nodes with a column) and connection ("vias", "on_plate": its pads on a plate, "path": through path islands);
    a path port also path_mm, path_r_ohm, path_l_h (over its islands, of either net: in series, so summed), entries
    (its islands' entry keys, island order) and shared_with (the refs of the other ports of `ports` on its islands);
    a port in the relief form (Port.relief, ruling R8.7) also relief, its relief pads, and a port in the plate-pad
    form (Port.plate_pads, paths.find_plate_pads) also plate_pads, those pads (report.verdict reads both, unless the
    port is corrected); a port of the local correction set (`local`, _Plane.local) also local_h (H, ΔL on its tie, 0
    unless corrected) and local ("corrected" or "not corrected: <reason>")."""
    refs = {p.name: p.ref for p in ports}
    rows = []
    for p in ports:
        row = {"name": p.name, "kind": p.kind, "ref": p.ref, "xy_mm": [p.xy[0] * 1e3, p.xy[1] * 1e3], "layer": p.layer,
               "n_vias": sum((n.key, n.cavity) in cols for n in p.nodes), "connection": p.connection}
        on = _islands_of(islands, p)
        if on:
            others = dict.fromkeys(q for isl, _ in on for q in isl.ports if q != p.name and q in refs)
            row.update(connection="path", path_mm=sum(isl.port_mm[k] for isl, k in on),
                       path_r_ohm=sum(isl.port_r_ohm[k] for isl, k in on),
                       path_l_h=sum(isl.port_l_h[k] for isl, k in on),
                       entries=[n.key for isl, _ in on for n in isl.entries], shared_with=[refs[q] for q in others])
        if p.relief:
            row["relief"] = list(p.relief)
        if p.plate_pads:
            row["plate_pads"] = list(p.plate_pads)
        if local and p.name in local:
            row.update(local_h=local[p.name].local_h, local=local[p.name].local)
        rows.append(row)
    return rows


def _num(x: float) -> str:
    """A path's length (mm), R (mOhm) or L (nH) in its notes: one decimal, two significant digits below 1."""
    return f"{x:.1f}" if round(x, 1) >= 1 else f"{x:.2g}"


def _reach_notes(board: Board, ports: list[Port], plane: _Plane, f_max: float) -> list[Note]:
    """How each port of the port matrix (`ports`, the kept ones) that does not reach the planes through its own vias
    gets there (copper-path plan Task 6):
    - on a plate (ports.py rule A): INFO "<ref> reaches the <upper>/<lower> plate on its pad";
    - through path islands: INFO "<ref> reaches the <upper>/<lower> plate through <mm> mm of copper: <R>, <L>", or with
      an island on each net "... through <mm_a> mm of <net_a> copper and <mm_b> mm of <net_b> copper: <R>, <L>" (R and
      L summed, in series), a mixed port (Task 8b) "... through <mm> mm of <net_b> copper and its <net_a> vias: <R>,
      <L>" (its island's R and L), the plate that of its first island's first entry (the largest share); and a
      CAUTION where the path (summed) is longer than λ/10 at f_max, λ = c0 / (f_max sqrt(εr)), εr the dielectric's
      on the board's inner side of the island's main layer (PathIsland.main_layer; with an island on each net, of the
      one with the longer path), where the lumped R and L of the path are approximate."""
    st = board.stackup
    out = []
    for p in ports:
        on = _islands_of(plane.islands, p)
        if not on:
            if p.connection == "on_plate" and p.nodes:
                c = plane.cavities[p.nodes[0].cavity]
                out.append(Note(f"{p.ref} reaches the {c.upper}/{c.lower} plate on its pad", INFO))
            continue
        c = plane.cavities[on[0][0].entries[0].cavity]
        mm = sum(isl.port_mm[k] for isl, k in on)
        r = sum(isl.port_r_ohm[k] for isl, k in on)
        ll = sum(isl.port_l_h[k] for isl, k in on)
        how = (" and ".join(f"{_num(isl.port_mm[k])} mm of {isl.net} copper" for isl, k in on) if len(on) > 1
               else f"{_num(mm)} mm of {on[0][0].net} copper and its {p.nodes[0].net} vias" if p.nodes
               else f"{_num(mm)} mm of copper")
        out.append(Note(f"{p.ref} reaches the {c.upper}/{c.lower} plate through {how}: {_num(r * 1e3)} mΩ, "
                        f"{_num(ll * 1e9)} nH", INFO))
        main = max(on, key=lambda x: x[0].port_mm[x[1]])[0].main_layer
        k = st.index(main)
        eps = st.dielectrics[k if 2 * k < len(st.copper) - 1 else k - 1].eps_r  # inward of the main layer
        tenth = C0 / (f_max * math.sqrt(eps)) / 10 * 1e3  # mm
        if mm > tenth:
            out.append(Note(f"{p.ref} reaches the planes through {_num(mm)} mm of copper, longer than λ/10 at f_max "
                            f"({_num(tenth)} mm at {f_max / 1e6:.4g} MHz, εr {eps:.3g} under {main}): its path's "
                            "lumped R and L are approximate there", CAUTION))
    return out


def _cavity_dict(c: Cavity) -> dict:
    """PdnResult.cavities' entry of a cavity (SI)."""
    return {"upper": c.upper, "lower": c.lower, "rail_layer": c.rail_layer, "ref_layer": c.ref_layer, "d": c.d,
            "eps_r": c.eps_r, "tan_d": c.tan_d, "area": c.area, "bbox": [float(x) for x in c.poly.bounds]}


CURVE_RTOL = 1e-9  # curve_for: the cached curve must give the result's own Z_in to this relative tolerance


def curve_for(result: PdnResult, port_ref: str) -> _Curve | None:
    """The sign-off curve of a finished plane-model run, from its cache entry (result.z_board_key): Z_board at the kept
    ports at any frequency (_Curve.zb, the field model at new frequencies: no plane solve), with the result's
    elements (result.decaps, result.vrm) and load (port_ref, its sign-off port). On a mesh swept with direct solves
    (its field model None: the guard's last remedy, or a modal model that is not passive) a new frequency would be a
    plane solve, so the curve is grid_only: Z_board only at the frequencies the run evaluated and kept
    (_Curve.at_hand; past ZB_MEMO_BYTES some are not kept). None when the result is not the plane model's, when the
    entry is no longer cached, or when the entry's mesh no longer gives the result's own Z_in at f_max (else the
    sweep's top) and M1 (to CURVE_RTOL: another run on the entry has since changed its field model; on a grid_only
    curve those of them it holds, else the lowest and highest frequency of the run it holds; none held: None).

    The curve works on a copy of the sign-off mesh's record (its Z_board memo copied, taken under the entry's lock):
    a later run's remedy cannot change what it evaluates, and what it evaluates is not kept in the cache."""
    if result.model != "2d" or result.z_board_key is None or result.quality is None:
        return None
    with _CACHE_LOCK:
        plane = _CACHE.get(result.z_board_key)
    if plane is None:
        return None
    h = result.quality.h if result.quality.h2 is None else result.quality.h2
    with plane.lock:
        fld = next((x for x in (plane.fine, plane.finer) if x is not None and math.isclose(x.sys.h, h, rel_tol=1e-9)),
                   None)
        if fld is None or not _has_port(fld, plane, port_ref):
            return None
        fld = replace(fld, zb_memo=dict(fld.zb_memo))
    curve = _Curve(fld, plane, result.decaps, result.vrm, port_ref, (1.0,), grid_only=fld.model is None)
    if not len(result.f) or len(result.z_complex) != len(result.f):
        return None
    top = np.flatnonzero(result.f == result.f_max)
    idx = [int(top[0]) if len(top) else len(result.f) - 1]  # f_max, else the sweep's top
    m1 = result.markers.get("M1")
    if m1 is not None:
        idx += np.flatnonzero(result.f == m1[0]).tolist()
    idx = np.unique(idx)
    idx = idx[curve.at_hand(result.f[idx])]
    if not len(idx):  # grid_only past its memo's limit: the run's frequencies it does hold
        held = np.flatnonzero(curve.at_hand(result.f))
        idx = np.unique(held[[0, -1]]) if len(held) else held
    if not len(idx):
        return None
    at, want = result.f[idx], result.z_complex[idx]
    with capped():
        got = curve(at, 1.0, 1.0, 1.0)
    return curve if np.all(np.abs(got - want) <= CURVE_RTOL * np.abs(want)) else None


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
    curve = _Curve(coarse, plane, decaps, vrm, load_ref, (1.0,))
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
