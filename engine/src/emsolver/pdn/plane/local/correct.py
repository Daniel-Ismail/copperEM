"""ΔL of a port on its plate (design 2026-12-23-plate-field-solve §5, §7, §8.5): the 2D side on the window, the solve
of a window and its cache, the validated envelope and the recorded gate.

ΔL = L_field(W) - L_2D(W), both at F_FASTHENRY on the window problem W of window.py (§5):
- L_field: peec.field_l on the window Board and WindowSpec, at pitch g (None: peec.grid_pitch's).
- L_2D (l2d): the plane model's 2D chain (validated.chain_z, the path decks' chain) on the same window Board, in the
  run's configuration:
  - the rail: the nets of the part's pads in W (WindowSpec.plus: spec.net, minus: spec.ref_net); the sign-off port of
    the bridge search the port itself;
  - the port: find_ports on the window Board with the part's ref alone, as a decap (a port's kind sets only the
    severity of find_ports' notes); its path islands find_islands' on W, the port's connection "path" where they hold
    it, as validated._path_ports and run._paths have it;
  - the cavities: WindowSpec.cavities as they are, not found again. They are the run's, each at its index, clipped to
    W where both plates are W's layers and empty otherwise (ruling R1.5), each with the run's edge_m: the run's
    fringing (cavities.FRINGING, the run's default) is the 2D's here too. An empty one (no plate pair in W) is left
    out and the others numbered in order (mesh.build_system meshes every cavity it is given, by its position), the
    ring's shorts with them;
  - the closure: the ring, each of WindowSpec.shorts a zero-impedance short across its cavity at its barrel
    (validated.short_port, its column shorted), as the field side ties a barrel there. W's cut edges keep the run's
    edge_m, so the 2D grows them as free edges; the ring closes them where the field side closes them;
  - the branch: port_branches' as the run builds it (the two-pad body strip kept, Branches.body_h) where body, else
    validated._deck_branch's (the strip taken out: the field side then draws no body either);
  - the mesh at h_W (solve_window: min(run h, H_W_MAX_M), so that W is resolved; ΔL's independence of h_W is part of
    §8.5's convergence gate).
  The window Board is the field side's, each via as it holds it: a via whose pad crosses W's edge keeps its barrel and
  has its pad shrunk to the largest disc inside W (window.py), which both sides read (geometry.copper's via pad on the
  field side, Via.diameter / 2 as the pad radius in ports.py on the 2D side).

solve_window builds the window (window.window_board, body = kind "two_pad") and solves both sides, cached by
(window_digest, g, h_W, body): the window's copper and stack, so an element-only rerun and a repeated port reuse it.
At most CACHE_SIZE windows, the least recently used dropped first; one lock guards the cache, the solves run outside
it, so that ports solved side by side (threads.pmap) do not wait on each other.

The gate (local_validated, §7): the rows that the validation suite records (validation/make_local_cases.py, Task 7)
in local_cases.json, package data of emsolver.pdn, schema 1:
    {"schema": 1, "version": local_version(), "tolerances": TOLERANCES,
     "rows": [{"case", "kind" ("multi_pin" | "two_pad"), "held_out", "kria", "reference", "fasthenry_h", "field_h",
               "field_error", "l2d_h", "dl_h", "corrected_h", "error", "conv": {"g", "m", "r_ret", "h_w"}, "layers",
               "d_m": [...], "min_feature_m", "g_m", "cells"}, ...],
     "envelope": {kind: {"layers": [lo, hi], "d_m": [lo, hi]}, ...}}
error: the corrected 2D (L_2D of the deck plus ΔL) against FastHenry, relative; field_error: the field solve alone
against FastHenry (§8.2), a number, or null on a Kria window's row (kria true, exactly where its case is one of
KRIA_CASES: a flag that says otherwise makes the record unreadable), which has no field-solver deck of its own (any
other null makes the record unreadable); conv: ΔL's change, as a fraction of L_2D(W), from g to g / 2, m to
1.5 m, R_RET to 1.5 R_RET and h_W to h_W / 2 (§8.5). A kind passes when the file parses, its version is
local_version(), the kind has a row, each of its REQUIRED_CASES has a row of the kind (ruling R5.2), each row of it is
within its tolerances (TOLERANCES: |error| within "kria" on a Kria window, "case" otherwise; |field_error| within
"field" on every row but a Kria window's; every |conv| within "convergence"), and the mean |error| over its rows
within "mean". The two kinds pass or fail on their own; any other outcome, an unreadable file or stamp included, fails
closed with its reason. The tolerances are the code's (the spec's), not the file's: a record cannot widen them. The
record is read once per process (clear_cache drops it), by the gate and the envelope alike.

The envelope (envelope, §8.5): a port is corrected only where its window's copper layer count and each separation of
its cavities lie within the range of its kind's validated cases (the record's "envelope"), the window resolves at a
pitch of peec.G_STEPS (its smallest copper feature or gap at least 2 G_MIN_M: peec.grid_pitch), the solve's pitch is
no coarser than that one, and its cells at the solve's pitch are within peec.MAX_CELLS. In the plane run a port is
also out of it where a bridge of the run enters its window (bridged): W holds no bridge, the run's Z_board does.

The plane run's correction (correct_ports, §7): the ports of the set (paths.local_ports) side by side on the run's
pool (threads.pmap: first which of them are to be solved, then those, each window's FFTs on its share of the cores,
_fft_workers), inside run_pdn_plane's BLAS cap
(threads.capped). A port's reason not to be corrected is the first that holds: the two-pad switch off (a relief
port), the gate (checked before any window is built: a closed gate costs no solve), the envelope, the solve's
NotConverged or any other exception, branch.local_branch's refusal; never an exception out of the run. A corrected
port carries ΔL on its tie (Branches.local_h); one not corrected reads exactly as without the correction.

Units: m, H.
"""

from __future__ import annotations

import functools
import hashlib
import json
import math
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from importlib import resources

from ....constants import MU0, PLATING_DEFAULT_M
from ....model import Board
from ....notes import INFO, Note
from ....project import RailSpec
from .. import paths, threads
from ..branch import Branches, local_branch
from ..cavities import Cavity
from ..paths import PathIsland, find_islands
from ..ports import Port, find_ports
from ..validated import F_FASTHENRY, _deck_branch, chain_z, short_port
from . import LOCAL_SOURCES, peec
from .window import R_RET_M, WindowSpec, window_board, window_digest

H_W_MAX_M = 0.25e-3  # L_2D(W)'s mesh is at most this (§5: h_W = min(run h, 0.25 mm), so that W is resolved)
LOCAL_CASES_FILE = "local_cases.json"  # in emsolver.pdn, written by validation/make_local_cases.py (Task 7)
CACHE_SIZE = 256  # windows kept by solve_window's cache (two floats each, keyed by a digest)
SCHEMA = 1  # local_cases.json's schema
KINDS = ("multi_pin", "two_pad")  # the corrections (paths.local_ports' kinds), gated each on its own
# The cases each kind's gate rests on (ruling R5.2; spec §8.4: the held-out decks, a failing one fails the gate; §8.6:
# the Kria window, within 15 % before Kria's flag is lifted), as validation/make_local_cases.py records them: a record
# without one fails the kind closed. Written out here, since the engine imports nothing from tools/. The held-out path
# decks by their conforming redrawings' names (ruling R7.2; ruling R4.17: <name>_c, tools/fasthenry/solver_study.py),
# the same cases; the window decks and the Kria windows as make_cases.py names them.
REQUIRED_CASES = {
    "multi_pin": ("local_p2_gap0p1_c", "local_p2_gap0p4_c", "local_p6_c", "local_qfn16_ep", "local_th_connector",
                  "local_three_pad_via_in2", "local_kria_j_som240_1"),
    "two_pad": ("local_p2_gap0p1_body_c", "local_p2_gap0p4_body_c", "local_p6_body_c", "local_0402_relief_body_c",
                "local_kria_c115"),
}
# The gate's tolerances (§8; the plan's Global Constraints): the field solve alone against FastHenry, the corrected 2D
# per case, its mean |error| over a kind's cases, a Kria window's corrected 2D, and ΔL's convergence (of L_2D(W))
TOLERANCES = {"field": 0.05, "case": 0.15, "mean": 0.08, "kria": 0.15, "convergence": 0.03}
# The Kria windows (§8.6) among REQUIRED_CASES: a row is a Kria row (its "kria" flag, which lifts its field gate) where
# its case is one of them, and a record whose flag says otherwise cannot be read (Task 5 re-review)
KRIA_CASES = ("local_kria_j_som240_1", "local_kria_c115")
OFF = "the decap correction is off ([pdn] local_two_pad = false)"  # correct_ports' reason for a two-pad relief port
_CONV = {"g": "g to g / 2", "m": "m to 1.5 m", "r_ret": "R_RET to 1.5 R_RET", "h_w": "h_W to h_W / 2"}  # §8.5
_ROUND = 1e-9  # relative: a cavity separation this close to the validated range's end lies on it (float rounding of
#   a stack's sums of dielectric thicknesses, about 1e-16 relative; KiCad's 1 nm is 1e-5 of a 0.1 mm separation)
FEATURE_STEPS = 24  # smallest_feature's bisections: 2^-24 of its bracket (6e-11 m at G_MIN_M)


@dataclass(frozen=True)
class LocalResult:
    """A port's local correction (Task 6, correct_ports)."""
    port: str  # Port.name
    kind: str  # "multi_pin" or "two_pad" (paths.local_ports)
    local_h: float  # H: ΔL in series on the port's tie; 0.0 unless corrected
    local: str  # "corrected" or "not corrected: <reason>"
    field_h: float | None  # L_field(W), H, where solved
    l2d_h: float | None  # L_2D(W), H, where solved
    seconds: float  # the correction's wall time


# ---- the 2D side --------------------------------------------------------------------------------------------------

def _rail(wboard: Board, wspec: WindowSpec) -> RailSpec:
    """The window's rail (module docstring): spec.net the nets of the part's pads in WindowSpec.plus, spec.ref_net of
    those in minus, the sign-off port the part."""
    pads = {f"{q.ref}:{q.number}": q for q in wboard.pads}
    plus, minus = pads[wspec.plus[0]], pads[wspec.minus[0]]
    return RailSpec(plus.net, 1.0, "", [], ref_net=minus.net, port_ref=plus.ref)


def _as_run(br):
    return br


def l2d(wboard: Board, wspec: WindowSpec, h_w: float, body: bool) -> float:
    """L_2D(W) (H): the 2D chain on the window at F_FASTHENRY, mesh h_w (module docstring), the body strip as the run
    carries it where body. ValueError where the window's port is not found or Z_board leaves it out."""
    spec = _rail(wboard, wspec)
    held = [c for c in wspec.cavities if not c.poly.is_empty]  # an empty cavity has no plate pair in W
    cavities = [replace(c, index=k) for k, c in enumerate(held)]
    index = {c.index: k for k, c in enumerate(held)}
    found, stitches, _ = find_ports(wboard, spec, cavities, [spec.port_ref])
    port = next((p for p in found if p.ref == spec.port_ref), None)
    if port is None:
        raise ValueError(f"{wspec.port}: no port of {spec.port_ref} on the window")
    shorts = [short_port(k, replace(s, cavity=index[s.cavity])) for k, s in enumerate(wspec.shorts)]
    if port.name in {s.name for s in shorts}:
        raise ValueError(f"{wspec.port}: the port's name is a closure short's")
    islands, _ = find_islands(wboard, spec, cavities, [port, *shorts])
    if any(port.name in isl.ports for isl in islands):
        port = replace(port, connection="path")
    z, _ = chain_z(wboard, spec, cavities, [port], shorts, stitches, islands, [F_FASTHENRY], h_w,
                   _as_run if body else _deck_branch)
    return float(z[0, 0, 0].imag / (2 * math.pi * F_FASTHENRY))


# ---- a window's solve and its cache -------------------------------------------------------------------------------

_cache: OrderedDict = OrderedDict()
_lock = threading.Lock()


def clear_cache() -> None:
    """Drop every cached window solve, the cached record (local_cases.json, as local_validated and envelope read it)
    and the gate's cached verdicts (local_validated)."""
    with _lock:
        _cache.clear()
    _recorded.cache_clear()
    local_validated.cache_clear()


def solve_window(board: Board, spec: RailSpec, cavities: list[Cavity], port: Port, *, kind: str, h: float,
                 islands: Sequence[PathIsland] = (), g: float | None = None, r_ret: float = R_RET_M,
                 margin: float | None = None, h_w: float | None = None) -> tuple[float, float, Board, WindowSpec]:
    """(L_field, L_2D, window Board, WindowSpec) of `port` (a port of the run's correction set, kind its
    paths.local_ports kind): the window (window_board with body = kind "two_pad", islands, r_ret and margin), its field
    solve at pitch g (None: grid_pitch's) and its 2D side at h_w (None: min(h, H_W_MAX_M)), the run's h being h.
    Cached (module docstring). ValueError, NotConverged: window_board's, peec.field_l's and l2d's."""
    if kind not in KINDS:
        raise ValueError(f"{port.name}: no local correction of kind {kind!r} (one of {', '.join(KINDS)})")
    body = kind == "two_pad"
    wboard, wspec = window_board(board, spec, cavities, port, body, islands=islands, r_ret=r_ret, margin=margin)
    h_w = float(min(h, H_W_MAX_M) if h_w is None else h_w)
    key = (window_digest(wboard, wspec), g, h_w, body)
    with _lock:
        got = _cache.get(key)
        if got is not None:
            _cache.move_to_end(key)
    if got is None:
        got = (peec.field_l(wboard, wspec, g), l2d(wboard, wspec, h_w, body))
        with _lock:
            _cache[key] = got
            _cache.move_to_end(key)
            while len(_cache) > CACHE_SIZE:
                _cache.popitem(last=False)
    return got[0], got[1], wboard, wspec


# ---- the stamp ----------------------------------------------------------------------------------------------------

def _stamp() -> tuple[str | None, str]:
    """(local_version, why it is None)."""
    try:
        root = resources.files("emsolver.pdn.plane.local")
        digest = hashlib.sha256()
        for name in LOCAL_SOURCES:
            text = root.joinpath(name).read_bytes().replace(b"\r\n", b"\n")  # a CRLF checkout stamps as LF
            digest.update(name.encode() + b"\0" + text + b"\0")
    except Exception as e:  # noqa: BLE001 -- fail closed, whatever the resource reader raises
        return None, f"{type(e).__name__}: {e}"
    digest.update(repr((F_FASTHENRY, peec.SIGMA_CU, PLATING_DEFAULT_M, MU0, paths.PATH_MODEL_VERSION)).encode())
    return digest.hexdigest(), ""


def local_version() -> str | None:
    """The local solver's version stamp (§7): sha256 over each LOCAL_SOURCES file, read as package data
    (importlib.resources: the frozen sidecar ships them as data, build_sidecar.DATA), each fed as
    `<name>\\0<bytes>\\0` with its CRLF line ends read as LF (a Windows checkout, text there by default, stamps
    as the LF checkout that recorded the rows), then the repr of the constants it rests on from outside the package
    (the decks' frequency, copper's sigma, the barrels' plating, mu0, paths.PATH_MODEL_VERSION). None when a source
    cannot be read.

    What it does not cover: the 2D chain it is compared with (validated.chain_z and the plane model under it) and
    paths._on_its_plate, the correction set's rule that window.py reads (window's family pads), lie outside this
    package. PATH_MODEL_VERSION stands for paths.py's model in the stamp; a change of either that leaves it as it is
    leaves the stamp as it is too, and the validation suite's drift check of the recorded rows (Task 7) is what
    catches it."""
    return _stamp()[0]


# ---- the recorded gate --------------------------------------------------------------------------------------------

def load_local_cases() -> dict:
    """local_cases.json (LOCAL_CASES_FILE, package data of emsolver.pdn), parsed; FileNotFoundError where the package
    holds none."""
    return json.loads(resources.files("emsolver.pdn").joinpath(LOCAL_CASES_FILE).read_text(encoding="utf-8"))


def _number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _malformed(data) -> str:
    """Why `data` is not a local_cases.json of SCHEMA (module docstring), "" where it is one."""
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return f"schema {data.get('schema') if isinstance(data, dict) else None!r}, not {SCHEMA}"
    if not isinstance(data.get("version"), str) or not isinstance(data.get("rows"), list):
        return "no version or no rows"
    for k, r in enumerate(data["rows"]):
        if not (isinstance(r, dict) and isinstance(r.get("case"), str) and r.get("kind") in KINDS
                and isinstance(r.get("kria"), bool) and _number(r.get("error"))
                and (_number(r.get("field_error")) or (r["kria"] and r.get("field_error") is None))
                and isinstance(r.get("conv"), dict) and all(_number(r["conv"].get(c)) for c in _CONV)):
            return f"row {k} is not a gate row"
        if r["kria"] != (r["case"] in KRIA_CASES):
            return (f"row {k} ({r['case']}) has kria {r['kria']}, but {r['case']} is "
                    f"{'' if r['case'] in KRIA_CASES else 'not '}a Kria window (KRIA_CASES)")
    env = data.get("envelope")
    if not isinstance(env, dict):
        return "no envelope"
    for kind, rng in env.items():
        if not (isinstance(rng, dict) and all(isinstance(rng.get(key), list) and len(rng[key]) == 2
                                              and all(_number(v) for v in rng[key]) for key in ("layers", "d_m"))):
            return f"the {kind} envelope is not two ranges"
    return ""


@functools.cache
def _recorded() -> tuple[dict | None, str]:
    """(the record, "") or (None, why it cannot be read): read once per process, by the gate and the envelope alike
    (clear_cache drops it). The record is shared: read it, never change it."""
    try:
        data = load_local_cases()
    except FileNotFoundError:
        return None, "local_cases.json is missing"
    except Exception as e:  # noqa: BLE001 -- fail closed, whatever the reader or the parser raises
        return None, f"local_cases.json cannot be read: {type(e).__name__}: {e}"
    why = _malformed(data)
    return (None, f"local_cases.json cannot be read: {why}") if why else (data, "")


@functools.cache
def local_validated(kind: str) -> tuple[bool, str]:
    """Whether the `kind` correction ("multi_pin" or "two_pad") passes its recorded gate (module docstring), with the
    reason where it does not: (True, "") or (False, reason). Fails closed. Cached per process and kind: the record and
    the code do not change while the engine runs (clear_cache drops it)."""
    data, why = _recorded()
    if data is None:
        return False, why
    version, why = _stamp()
    if version is None:
        return False, f"the local solver's version stamp cannot be computed: {why}"
    if data["version"] != version:
        return False, "local_cases.json was recorded by another version of the local solver"
    rows = [r for r in data["rows"] if r["kind"] == kind]
    if not rows:
        return False, f"no recorded case of the {kind} correction"
    recorded = {r["case"] for r in rows}
    for case in REQUIRED_CASES.get(kind, ()):
        if case not in recorded:
            return False, f"{case}: a required case of the {kind} correction is not recorded"
    for r in rows:
        case, error = r["case"], r["error"]
        tol = TOLERANCES["kria"] if r["kria"] else TOLERANCES["case"]
        if not abs(error) <= tol:
            return False, f"{case}: corrected 2D {100 * error:+.1f} % vs FastHenry, tolerance {100 * tol:g} %"
        err = r["field_error"]
        if not r["kria"] and not abs(err) <= TOLERANCES["field"]:
            return False, (f"{case}: field solve {100 * err:+.1f} % vs FastHenry, tolerance "
                           f"{100 * TOLERANCES['field']:g} %")
        for key, what in _CONV.items():
            c = abs(r["conv"][key])
            if not c <= TOLERANCES["convergence"]:
                return False, (f"{case}: ΔL moves {100 * c:.1f} % of L_2D(W) under {what}, tolerance "
                               f"{100 * TOLERANCES['convergence']:g} %")
    mean = sum(abs(r["error"]) for r in rows) / len(rows)
    if not mean <= TOLERANCES["mean"]:
        return False, (f"mean |error| {100 * mean:.2f} % over the {len(rows)} {kind} cases, tolerance "
                       f"{100 * TOLERANCES['mean']:g} %")
    return True, ""


# ---- the envelope -------------------------------------------------------------------------------------------------

def smallest_feature(wboard: Board, wspec: WindowSpec) -> float:
    """The window's smallest copper feature or gap (m): 2 r for the largest r at which peec.grid_pitch's test holds
    (peec._resolves on peec.features' copper, grid_pitch's own: an opening or closing by r changes no topology),
    found by FEATURE_STEPS bisections of a bracket doubled from G_MIN_M until the test fails."""
    layers = peec.features(wboard, wspec)
    x0, y0, x1, y1 = wspec.bbox
    lo, hi = 0.0, peec.G_MIN_M
    while peec._resolves(layers, wspec.bbox, hi):
        lo, hi = hi, 2 * hi
        if hi > max(x1 - x0, y1 - y0):
            return 2 * lo
    for _ in range(FEATURE_STEPS):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if peec._resolves(layers, wspec.bbox, mid) else (lo, mid)
    return lo + hi


def separations(wspec: WindowSpec) -> list[float]:
    """The separations d (m) of W's cavities: those whose plates are both W's layers and that hold copper in W."""
    return [c.d for c in wspec.cavities if c.upper in wspec.layers and c.lower in wspec.layers and not c.poly.is_empty]


def envelope(wboard: Board, wspec: WindowSpec, g: float | None, kind: str) -> str | None:
    """None where the port's window lies in the `kind` correction's validated envelope (module docstring), else the
    reason; g the solve's pitch (None: grid_pitch's; one coarser than grid_pitch's is out, review M2: §8.5 asks the
    smallest feature to be at least 2 g). The record unreadable, or without the kind's envelope: its reason, as
    local_validated gives it."""
    data, why = _recorded()
    if data is None:
        return why
    rng = data["envelope"].get(kind)
    if rng is None:
        return f"no recorded case of the {kind} correction"
    lo, hi = rng["layers"]
    n = len(wspec.layers)
    if not lo <= n <= hi:
        return f"outside the validated envelope: {n} copper layers (validated {lo} to {hi})"
    d_lo, d_hi = rng["d_m"]
    for d in separations(wspec):
        if not d_lo * (1 - _ROUND) <= d <= d_hi * (1 + _ROUND):
            return (f"outside the validated envelope: cavity separation {d * 1e3:.3g} mm (validated "
                    f"{d_lo * 1e3:.3g} to {d_hi * 1e3:.3g} mm)")
    pitch = peec.grid_pitch(wboard, wspec)
    if pitch is None:
        x = smallest_feature(wboard, wspec)
        return (f"outside the validated envelope: its smallest copper feature is {x * 1e3:.3g} mm, below 2 x "
                f"{peec.G_MIN_M * 1e3:g} mm")
    if g is not None and g > pitch:
        return (f"outside the validated envelope: pitch {g * 1e3:g} mm, coarser than the {pitch * 1e3:g} mm its "
                f"smallest copper feature allows")
    if peec.cells(wboard, wspec, pitch if g is None else g) > peec.MAX_CELLS:
        return "window too large for the local solve"
    return None


def bridged(wspec: WindowSpec, islands: Sequence[PathIsland]) -> str | None:
    """The envelope's reason where a bridge of the run (an island of `islands` with no port, paths.find_bridges)
    enters the window, else None: an entry of it inside W (its bbox, edges included) on one of W's cavities (both
    plates W's layers, copper in W). W holds no bridge (window.py), so neither side of ΔL sees it, though the run's
    Z_board carries it there (Task 1's carry; PS_1V2's C48 and C61 on Kria, BGND.0), and no validated case has one."""
    held = {c.index for c in wspec.cavities
            if c.upper in wspec.layers and c.lower in wspec.layers and not c.poly.is_empty}
    x0, y0, x1, y1 = wspec.bbox
    for isl in islands:
        if not isl.ports and any(e.cavity in held and x0 <= e.xy[0] <= x1 and y0 <= e.xy[1] <= y1
                                 for e in isl.entries):
            return f"outside the validated envelope: the bridge {isl.key} enters its window (no validated case has one)"
    return None


# ---- the plane run's correction -----------------------------------------------------------------------------------

_fft_lock = threading.Lock()
_fft_runs = 0  # correct_ports calls solving ports side by side now
_fft_saved: int | None = None


@contextmanager
def _fft_workers(n: int) -> Iterator[None]:
    """peec.FFT_WORKERS at n inside the block where it is None (threads.workers()), restored when the last block ends
    (blocks of rails solved at once share the first one's n): the field solves of ports solved side by side
    (threads.pmap) share the cores instead of each taking them all (peec docstring: Threads). The FFT results move by
    about 1e-13 relative with it (L_field of the p4 window: 4e-14 from 1 to 4 workers), far under any tolerance."""
    global _fft_runs, _fft_saved
    with _fft_lock:
        if _fft_runs == 0:
            _fft_saved = peec.FFT_WORKERS
            if _fft_saved is None:
                peec.FFT_WORKERS = n
        _fft_runs += 1
    try:
        yield
    finally:
        with _fft_lock:
            _fft_runs -= 1
            if _fft_runs == 0:
                peec.FFT_WORKERS = _fft_saved


def _failure(e: Exception) -> str:
    """The reason of a port whose window or solve raised `e`."""
    if isinstance(e, peec.NotConverged):
        return "the local solve did not converge"
    return f"the local solve failed: {str(e) or type(e).__name__}"


def _refusal(board: Board, spec: RailSpec, cavities: list[Cavity], port: Port, kind: str,
             islands: Sequence[PathIsland]) -> tuple[str | None, float]:
    """(why the port is not solved, or None; the seconds it took to tell): the two-pad switch, the gate, then the
    envelope on the port's window. Never raises."""
    t0 = time.perf_counter()
    why = None
    try:
        if kind == "two_pad" and not spec.local_two_pad:
            why = OFF
        else:
            ok, gate = local_validated(kind)
            if not ok:
                why = f"the local gate has not passed ({gate})"  # before any window: a closed gate costs nothing
        if why is None:
            wboard, wspec = window_board(board, spec, cavities, port, kind == "two_pad", islands=islands)
            why = envelope(wboard, wspec, None, kind) or bridged(wspec, islands)
    except Exception as e:  # noqa: BLE001 -- the port reads as today, whatever the window raises
        why = _failure(e)
    return why, time.perf_counter() - t0


def _correct_one(board: Board, spec: RailSpec, cavities: list[Cavity], port: Port, kind: str,
                 islands: Sequence[PathIsland], br: Branches | None, h: float) -> tuple[Branches | None, LocalResult]:
    """One port that _refusal lets through: (its Branches, corrected or as given, and its LocalResult). Never
    raises."""
    t0 = time.perf_counter()
    field_h = l2d_h = None
    why = None
    got = br
    try:
        field_h, l2d_h, _, _ = solve_window(board, spec, cavities, port, kind=kind, h=h, islands=islands)
        if not math.isfinite(field_h - l2d_h):
            why = f"the local solve failed: ΔL is not finite (L_field {field_h!r} H, L_2D {l2d_h!r} H)"
        else:
            got, why = local_branch(br, port, field_h - l2d_h)
    except Exception as e:  # noqa: BLE001 -- the port reads as today, whatever the window or its solve raises
        why = _failure(e)
    seconds = time.perf_counter() - t0
    if why is not None:
        return br, LocalResult(port.name, kind, 0.0, f"not corrected: {why}", field_h, l2d_h, seconds)
    return got, LocalResult(port.name, kind, got.local_h, "corrected", field_h, l2d_h, seconds)


def correct_ports(board: Board, spec: RailSpec, cavities: list[Cavity], ports: list[Port],
                  islands: Sequence[PathIsland], branches: Sequence[Branches | None], h: float
                  ) -> tuple[list[Branches | None], dict[str, LocalResult], list[Note]]:
    """The plane run's local correction (design §7): (branches, each port of the correction set
    (paths.local_ports, two-pad parts per spec.local_two_pad) with ΔL on its tie where corrected (branch.local_branch)
    and the others as given; LocalResult per port of the set; an INFO note per port of the set). The ports of the set
    run side by side in two threads.pmap calls, both in the set's order: the refusals that need no solve (the switch,
    the gate, the envelope) over the whole set, then the solves over the ports left, whose FFTs share the cores among
    those alone. A port's reason not to be corrected is the
    first that holds of: a two-pad relief port with the switch off (OFF); its kind's gate (local_validated: checked
    before any window is built); the envelope (envelope, then bridged); the solve not converging; any other
    exception of the window or its solve; local_branch's refusal. A port not corrected reads exactly as today
    (local_h 0, its Branches as given). Never raises: run_pdn_plane completes whatever a window does. h: the run's
    mesh h (solve_window's h_W = min(h, H_W_MAX_M))."""
    out = list(branches)
    try:
        chosen = paths.local_ports(board, spec, cavities, ports, two_pad=spec.local_two_pad)
    except Exception as e:  # noqa: BLE001 -- no port is corrected; the flags stand
        return out, {}, [Note(f"no port is corrected by a local field solve: the correction set cannot be found "
                              f"({type(e).__name__}: {e})", INFO)]
    index = {p.name: i for i, p in enumerate(ports)}
    items = [(index[name], name, kind) for name, kind in chosen.items()]
    if not items:
        return out, {}, []

    def check(item):
        i, _, kind = item
        return _refusal(board, spec, cavities, ports[i], kind, islands)

    def solve(item):
        i, _, kind = item
        return _correct_one(board, spec, cavities, ports[i], kind, islands, branches[i], h)

    checked = threads.pmap(check, items)
    solvable = [item for item, (why, _) in zip(items, checked) if why is None]
    n = threads.workers()
    with _fft_workers(max(1, n // max(1, min(len(solvable), n)))):
        solved = iter(threads.pmap(solve, solvable))
    done = []
    for (i, name, kind), (why, seconds) in zip(items, checked):
        if why is None:
            br, res = next(solved)
            done.append((br, replace(res, seconds=seconds + res.seconds)))
        else:
            done.append((branches[i], LocalResult(name, kind, 0.0, f"not corrected: {why}", None, None, seconds)))
    local: dict[str, LocalResult] = {}
    notes: list[Note] = []
    for (i, name, _), (br, res) in zip(items, done):
        out[i] = br
        local[name] = res
        p = ports[i]
        if res.local == "corrected":
            text = f"its pad on the plate is corrected by a local field solve: {res.local_h * 1e12:+.1f} pH"
        else:
            text = f"its pad on the plate is not corrected by a local field solve: {res.local[len('not corrected: '):]}"
        notes.append(Note(f"{p.name} ({p.kind}): {text}", INFO))
    return out, local, notes
