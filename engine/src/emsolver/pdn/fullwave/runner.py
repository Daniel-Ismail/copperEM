"""openEMS as a child process (spec §6.1, §6.4): the time step and the estimate before a run, a calibration of the
machine's speed, the runs themselves (progress, cancel, crash), and the per-excitation loop with its cache.

openEMS is GPLv3: it is only ever started as a separate process on an XML file this package writes (csx.py), and its
probe files are read back (post.py). Nothing of it is imported or linked, and none of its code is reproduced here.

Time step. openEMS chooses its own time step from the mesh and the materials, and CopperEM does not reproduce that
rule: openems_dt() asks the executable. It runs openEMS on the run's XML with --no-simulation (set-up only: openEMS
prints "FDTD timestep is: ..." and exits) and caches the step per executable (path, version, size and mtime) and the
XML's SHA-256, in memory and in cache_dir()/fullwave/timestep.json beside the calibration. Each run therefore needs
one extra openEMS set-up: 16.5 s on the demo board with Debye on the cavities only, 17.4 s with Debye on every
dielectric (4 threads, measured), against hours of stepping. The step does not depend on NumberOfTimesteps (measured:
the same step with 10, 5,000 and 10^9 steps, and the run prints the step the set-up did; tests: -m openems). So the
runner writes the XML with csx.MAX_STEPS, asks for the step, and then rewrites only NumberOfTimesteps, to
steps_for(f_lo, dt) (_set_max_steps). cfl_dt() is a rough figure for before an XML exists, labelled as such: the
plain 3-D CFL bound of the mesh's smallest cells in vacuum. It is 1.2x shorter than openEMS's step on the demo board
and is never used for max_steps.

Work directories. Each run has a directory of its own, <workroot>/<key[:16]>/exc_<i>.<random> (tempfile.mkdtemp):
two runs of the same excitation at the same time never share files. The RPC job pool runs two jobs at once, and a
quick check and a full check both excite the sign-off port. The directory is removed once the run is in the cache,
and on a cancel. A run that fails in any other way keeps its directory for diagnosis: openEMS's XML and probe files,
with the error in FAILED_FILE. The error message names the directory. The next run of that excitation under the same
key removes it; only directories with FAILED_FILE are removed, and the run that owned one has finished. When two runs
of one excitation both finish, both put their own complete record. The cache's write is atomic (a temp file, then
os.replace), so the last complete record stays, never a mix of the two.

Steps and f_lo. A run is bounded by max_steps = steps_for(f_lo, dt): the simulated time F_LO_PER_T / f_lo the target
f_lo needs (post.f_lo, spec §6.5), and ends earlier if the field energy falls end_db (-50 dB) below its peak (or on
its ring-down, below). Without a predicted ring-down the estimate assumes the bound: the most a run takes. openEMS's
energy is the sum of every edge's V^2 and I^2, so the coarse air cells dominate it; behind MUR walls it stalls (case 6:
-22 dB from 4 ns to the 18 ns measured, while the port voltages fell below -100 dB), so in practice a run ends on its
bound. A run is cached only after post.check_run: its signals finite and not growing. One that has not rung down
(post.RINGDOWN_DB: a high-Q board stopped by its max_steps) is cached all the same, with rung_down False: refusing it
would throw away hours of stepping that are valid above f_lo; the comparison warns (compare.py).

Run-time controls (spec §6.7, Task 20a). A check's runs end on their ring-down: run_excitation reads the probe files
every WATCH_S while openEMS runs and, once every port's voltage and current are post.RINGDOWN_STOP_DB (50 dB) below
their peak over the last post.RINGDOWN_WINDOW of the time elapsed (post.ringdown_now), writes ABORT_FILE ("ABORT")
into the run's directory. openEMS looks for that file at every step and ends gracefully (its documented abort):
measured on case 6, it stopped 0.37 s after the file appeared, exit code 0, every probe file whole and ending on the
step it printed ("Time for N iterations"), the same samples as a run bounded at N steps (max difference 0), with a
misleading "Max. number of timesteps was reached" warning that is not taken for the reason. The record is then cut
where the stop first held (post.cut_at_ringdown: the same on every machine, whenever the poll noticed it) and is
trusted from post.f_lo_rule's ring-down f_lo. A check has a wall-clock limit (TIME_LIMIT_S, 45 min, unless the
caller gives another or None, estimate_check's and run_excitations' time_limit_s), and it is a hard bound (spec §6.7,
ruling R20.2): each run gets the time left over the runs left, its deadline its share less its tail (tail_s(): the
ABORT_GRACE_S openEMS has to stop, CANCEL_WAIT_S to kill it, POST_S to read and cache its record), so a check whose
runs are all stopped is still back within its limit, and a run whose share holds no more than its set-up and tail is
not started. One still running at its deadline is stopped the same way ("time_cap", the conservative f_lo); openEMS
still running ABORT_GRACE_S after its ABORT file is killed and the run fails.

The estimate. estimate_check is the only one (the RPC's pdn.fullwave.estimate shows it before the person picks a
preset): cells, openEMS's dt, the calibrated speed, each run's steps to its ring-down predicted from the 2D model
(predict_ringdown of the 2D Z_board with the full-wave ports' strap loop added, FwModel.strap_l: without it the demo's
ring-down was predicted 12 % short, with it 2 % long; with Task 20a fix round 2's strap loop and mesh, 23.67 ns
against the run's 23.99, 1.3 % short), runs, cached runs, wall time, whether it fits the limit and the f_lo
reachable within it. It fits when every run, FIT_MARGIN (1.25) times its estimate, fits its share less its tail. The
margin is for what the estimate cannot see (Task 20a follow-up R20.8): on the demo's Fast quick check the estimate
is now 24.3 min (94.9 MC/s calibrated, 193,386 steps) against a run of 25.3 min in the same session (92.2 MC/s,
196,032 steps: 4 % short), but the machine's own speed moves between sessions (the same run took 29.1 min at 80 MC/s
on another day, 1.2x the estimate), the calibration reads 0.86x the run's speed on Standard and 1.25x on Fine (below),
and the predicted ring-down is taken RINGDOWN_FACTOR times longer (below), but a board may ring longer still; a check
that does not fit ends with a time-capped f_lo several times higher.
default_preset picks the finest validated preset that fits, never one whose mesh was refused (mesh.check_shorts);
when none fits, none is preselected (each shows its over-limit estimate).

Speed. openEMS's FDTD update runs on every thread, but its Debye update on one (Engine_Ext_DebyeMaterial has no
threaded update): on the demo board, 4 threads, 31 MC/s with every dielectric Debye against 72 MC/s with only the
cavity's (csx.write_xml debye="cavity"). Its MUR walls cost as much again on a small mesh: a 64^3 block runs at 99 MC/s
with PEC walls and 53 MC/s with MUR (case 6's load, 4 threads), the case-6 run itself at 60. So calibrate() times a
block like the run (calibration_block(): the run mesh's z lines, its x and y lines scaled down to at most
CALIBRATION_MAX_CELLS cells, MUR walls) with the run's Debye load as the run has it (debye_load(): its share of Debye
nodes, its pole count and each Debye slab's z lines, the slabs between PEC sheets as the cavity's dielectric is between
its plates), on the same number of threads, once per executable, threads, load and block (cached in memory and in
cache_dir()/fullwave/calibration.json): 15-30 s, the median slope between two step counts (calibrate()). Where the
Debye nodes are matters as much as how many (Task 20a follow-up R20.8, the demo's Fast block, 4 threads): its share
as one layer on the block's bottom wall ran at 69 MC/s, in the block's middle 80, between PEC sheets 97, against 95-97
for the run's own XML; with one pole instead of seven 102. Against the demo's run XMLs, timed the same way in the same
session: Fast 97.2 and 98.1 against 97.3 MC/s (1.00x), Standard 87.9 and 85.5 against 100.8 (0.86x: the block
scaled down; at the run's own size it reads 102-103), Fine 71.7 and 70.8 against 57.0 (1.25x: Fine's run is slower
than the block at any size, 80 at its own; not explained). The machine's own speed moves by more than that between
sessions: the demo's Fast run XML timed at 83 to 97 MC/s on one day, and its runs ran at 80 and 93.

Per-preset correction (Task 20b). estimate_check takes a run at SPEED_FACTOR[preset] times the calibrated speed, so
that no preset's "fits" is optimistic on the speeds measured (Task 20a follow-up R20.8, the demo, 4 threads). Fine's
calibrations read 70.8-71.85 MC/s and its run XML 52.3-60.2 (four timings), up to 1.37x: its factor 0.72 puts its
estimate at or above the run's time on every pairing (71.85 x 0.72 = 51.7 <= 52.3), where it read about 20 % short.
Fast's (94.85-98.1 against 92.2-97.7, at most 1.06x: within FIT_MARGIN) and Standard's (82.5-87.9 against
96.9-104.6, 0.86x: long already) stay 1.0, so the demo's Fast estimate (24.3 min against the 25.3 min run) is
unchanged. The cause of Fine's bias is not known; the factor is the measured one, and should be measured again if
calibrate() or the Fine mesh changes. Re-timed with nothing else running (Task 20b fix round 1), Fast's calibration
reads 87.7-91.8 MC/s, against 83.6 MC/s for the demo's Fast run on Task 20b's real check (1.05-1.10x: within
FIT_MARGIN with the ring-down factor below).

The ring-down factor (Task 20b fix rounds 1 and 2). estimate_check takes each run's predicted ring-down times
RINGDOWN_FACTOR[preset]. Measured on every cached record (post.ringdown_at on the record against predict_ringdown of
the 2D model with the strap loop, as estimate_check takes it; no openEMS run): the demo's U1 quick check rang down
at 196,032 steps on Fast against 168,872 predicted (0.861) and at 228,706 on Standard against 196,051 (0.857),
while cases 6 and 7 ring down sooner than predicted on every preset (predicted 1.13-1.32x the record). Before Tasks
20c/20d the demo read 193,386 steps on Fast (0.987): the 2D model then carried the doubled surface loop at its
ports; without it the 2D ring at the load is at 571 MHz like the full-wave's but decays at 3.1 dB/ns against the
full-wave's 2.65 (2.9 before), so its ring-down is shorter. The error follows the board (within 3 % from preset to
preset on each board), so each preset takes one factor, 1.2: a round margin over the worst record's 1.1666 (ruling
R20.14; FIT_MARGIN stays on top): no record's run is longer than its estimate (the demo 1.03x long), cases 6 and 7
read 1.36-1.58x long (on the safe side). The factor is for the time only (steps, seconds, fits): a run's f_lo is
taken from its ring-down predicted without it, the higher f_lo (the run may ring down that soon; Task 20b fix round
2), so the estimate's f_lo is never below what a run that rings down as predicted reaches. Measure it again when the
2D model's ports change.

Threads. A check runs openEMS on every core this process may use (cores(): os.sched_getaffinity where the platform
has it, else os.cpu_count()), its set-ups, its calibration and its runs alike.

Cancel and crash. openEMS runs in its own process group (session); cancel kills the whole group (SIGKILL; on Windows
taskkill /T) and waits for it, within CANCEL_WAIT_S, and the error is FullwaveError("cancelled"). A non-zero exit is a
FullwaveError with the last STDERR_TAIL lines of openEMS's error output (of its normal output if it wrote no errors).
The excitations finished before stay in the cache (FwCache), so a cancelled full check resumes. The calibration's and
the time step's openEMS run the same way, with the check's cancel (calibrate(), openems_dt()): a calibration still
timing its block after CALIBRATION_TIMEOUT_S is killed and says so."""

from __future__ import annotations

import collections
import contextlib
import hashlib
import json
import math
import os
import re
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from shapely import contains_xy

from ...constants import C0, EPS0, MU0
from . import FullwaveError
from .cache import END_DB, FwCache
from .csx import MAX_STEPS, materials, write_xml
from .geometry import FwModel
from .locate import OpenEms, cache_dir
from .mesh import FwMesh
from .post import (
    F_LO_PER_T,
    RINGDOWN_STOP_DB,
    RUN_FILE,
    FwRun,
    check_run,
    cut_at_ringdown,
    f_lo_rule,
    read_port,
    read_run,
    ringdown_at,
    ringdown_now,
)
from .presets import PRESET_NAMES

DEBYE_DEFAULT = "cavity"  # csx.write_xml's debye for a run: only the cavities' dielectrics (module docstring)
R_T_RANGE = (0.1, 1.0)  # default_r_t's clamp, ohm (spec §6.2: "0.1-1 ohm")
SETUP_S_PER_CELL = 4.5e-6  # openEMS's set-up (operator, extensions) per cell: 16.5-18.2 s for the demo's 4.1 M cells
SETUPS_PER_RUN = 2  # _setup_s(): openEMS sets up twice per run, once for its time step (openems_dt), once to run
STDERR_TAIL = 20
CANCEL_WAIT_S = 2.0
REMOVE_WAIT_S = 2.0  # a run's work directory is removed within this, tried again while a killed openEMS holds files
CANCELLED = "cancelled"  # the FullwaveError of a cancel
FAILED_FILE = "FAILED"  # in a failed run's work directory: the error (module docstring)
CALIBRATION_CELLS = (64, 64, 64)  # lines of calibrate()'s block when it is given none (262,144 cells)
CALIBRATION_MAX_CELLS = 600_000  # calibration_block(): at most this many cells (a few seconds of openEMS)
CALIBRATION_STEPS = (100, 500)  # calibrate(): the block timed at both; its speed the slope between them
CALIBRATION_SLOPES = 3  # calibrate(): the median of at least this many slopes, cached when this many agree ...
CALIBRATION_AGREE = 0.10  # ... within this of their median
CALIBRATION_MAX_SLOPES = 5  # calibrate(): at most this many slopes; scattered still, their median, uncached
CALIBRATION_TIMEOUT_S = 300.0  # calibrate(): one timing of its block still running after this long is killed
# estimate_check: a run of the preset at this times the calibrated speed (module docstring: Per-preset correction)
SPEED_FACTOR = {"fast": 1.0, "standard": 1.0, "fine": 0.72}
# estimate_check: a run's predicted ring-down (predict_ringdown) times this (module docstring: The ring-down factor)
RINGDOWN_FACTOR = {"fast": 1.2, "standard": 1.2, "fine": 1.2}
PACE_SMOOTH = 0.25  # run_excitations' ETA: the weight of openEMS's newest pace reading in its exponential average
TIME_LIMIT_S = 2700.0  # a check's default wall-clock limit, s (spec §6.7: 45 min, set-ups included)
WATCH_S = 2.0  # run_excitation reads the probe files this often for the ring-down stop, s
ABORT_FILE = "ABORT"  # openEMS stops gracefully, its probes whole, once this file is in its working directory
ABORT_GRACE_S = 30.0  # an openEMS still running this long after its ABORT file is killed (measured: 0.4 s)
POST_S = 5.0  # tail_s(): a stopped run's record read, cut, checked and cached (well under a second measured)
FIT_MARGIN = 1.25  # estimate_check: a check fits when its runs' estimate times this fits (module docstring)
_clock = time.monotonic  # the runner's clock for its deadlines and shares (the time-limit tests put a fake one here)
REUSE_RTOL = 0.05  # a time-capped record is reused by a check whose share is at most this much larger ...
REUSE_ATOL_S = 0.1  # ... plus this (two checks of one limit start their runs a few ms apart)
PREDICT_T0_S = 50e-9  # predict_ringdown: the first window (at least 16 pulse lengths), doubled up to ...
PREDICT_T_MAX_S = 4e-6  # ... this; a board still ringing then has no prediction (the estimate takes the bound)


@dataclass(frozen=True)
class FwSettings:
    """What one full-wave check runs with (spec §6.4): every port terminated in r_t (ohm), a pulse up to f_top (Hz),
    the dielectrics fitted over [f_lo, f_top] and each run bounded by the simulated time f_lo needs, ending earlier at
    end_db; debye as csx.write_xml."""

    r_t: float
    f_top: float
    f_lo: float
    end_db: float = END_DB
    debye: str = DEBYE_DEFAULT
    stop_db: float | None = RINGDOWN_STOP_DB  # the ring-down stop (post.ringdown_at); None: every run to its bound


def default_r_t(m: FwModel) -> float:
    """R_t near the plane pair's characteristic impedance (spec §6.2): eta0 / sqrt(eps_r) d / sqrt(A) of its thinnest
    cavity (d its height, eps_r its dielectric's, A the board outline's area), clamped to R_T_RANGE."""
    area = m.outline.area if not m.outline.is_empty else 0.0
    best = None
    for lo, hi in m.cavities:
        inside = [(z1 - z0, e) for z0, z1, e, _ in m.dielectrics if z0 >= lo - 1e-12 and z1 <= hi + 1e-12]
        if not inside or area <= 0:
            continue
        d = hi - lo
        eps = d / sum(t / e for t, e in inside)
        z0 = math.sqrt(MU0 / (EPS0 * eps)) * d / math.sqrt(area)
        best = z0 if best is None else min(best, z0)
    if best is None:
        return R_T_RANGE[1]
    return min(max(best, R_T_RANGE[0]), R_T_RANGE[1])


def cores() -> int:
    """The cores this process may run on (os.sched_getaffinity where the platform has it, else os.cpu_count()): a
    check's openEMS threads (module docstring: Threads)."""
    try:
        return max(1, len(os.sched_getaffinity(0)))
    except (AttributeError, OSError):
        return max(1, os.cpu_count() or 1)


def steps_for(f_lo: float, dt: float) -> int:
    """max_steps of a run that is to be trusted down to f_lo (Hz) at time step dt (s): F_LO_PER_T / f_lo of simulated
    time (post.f_lo)."""
    return max(1, math.ceil(F_LO_PER_T / (f_lo * dt) - 1e-9))


# ---- the time step ------------------------------------------------------------------------------------------------

def cfl_dt(mesh: FwMesh) -> float:
    """A ROUGH time step (s) for before the run's XML exists, not openEMS's own (openems_dt() gives that): the plain
    3-D CFL bound 1 / (c0 sqrt(1/dx^2 + 1/dy^2 + 1/dz^2)) of the mesh's smallest cell on each axis, in vacuum. It is
    1.2x shorter than openEMS's step on the demo board. Never use it for max_steps (module docstring)."""
    lines = [np.asarray(v, dtype=float) for v in (mesh.x, mesh.y, mesh.z)]
    if min(len(v) for v in lines) < 2:
        raise FullwaveError("a mesh needs at least two lines on every axis")
    return 1.0 / (C0 * math.sqrt(sum(1.0 / float(np.min(np.diff(v))) ** 2 for v in lines)))


def debye_load(m: FwModel, mesh: FwMesh, f_top: float, f_lo: float | None,
               debye: str) -> tuple[float, int, tuple[int, ...]]:
    """(share of the mesh's nodes in a Debye material, the most poles of one, the z lines of each Debye slab bottom to
    top): what openEMS's single-threaded Debye update has to do, for calibrate()'s block."""
    z = np.asarray(mesh.z)

    def snap(v):  # z snapped to the mesh as csx.write_xml does
        return float(z[int(np.argmin(np.abs(z - v)))])

    slabs = sorted((snap(z0), snap(z1), len(fit[1])) for _, z0, z1, _, fit in materials(m, f_top, f_lo, debye)
                   if fit is not None and fit[1])
    if not slabs:
        return 0.0, 0, ()
    in_z = np.zeros(len(z), dtype=bool)
    lines = []
    for z0, z1, _ in slabs:
        in_z |= (z >= z0) & (z <= z1)
        lines.append(int(np.count_nonzero((z >= z0) & (z <= z1))))
    if m.outline.is_empty:
        in_xy = len(mesh.x) * len(mesh.y)
    else:
        in_xy = int(np.count_nonzero(contains_xy(m.outline, np.asarray(mesh.x)[:, None], np.asarray(mesh.y)[None, :])))
    return in_xy * int(np.count_nonzero(in_z)) / mesh.cells, max(p for _, _, p in slabs), tuple(lines)


# ---- calibration and estimate ---------------------------------------------------------------------------------------

_CAL: dict[str, float] = {}  # calibrate(): MC/s by _cal_key
_DT_CACHE: dict[str, float] = {}  # openems_dt(): s by executable and XML hash
_CAL_LOCK = threading.Lock()  # both, and their files


def _exe_id(exe: OpenEms) -> str:
    try:
        st = Path(exe.path).stat()
        stamp = f"{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        stamp = "?"
    return f"{Path(exe.path).resolve()}|{exe.version}|{stamp}"


def _cal_key(exe: OpenEms, threads: int, share: float, poles: int, block: tuple[int, int, int],
             slabs: tuple[int, ...]) -> str:
    """calibrate()'s cache key: the block's make-up and the method (the slope between CALIBRATION_STEPS, slabs between
    plates), so that a speed cached by the single end-of-run timing of a Debye layer before it (Task 20a fix round 2,
    1.2-1.5x slow) is never taken for one."""
    nx, ny, nz = block
    n1, n2 = CALIBRATION_STEPS
    return (f"{_exe_id(exe)}|{int(threads)}|{share:.3f}|{int(poles)}|slabs {'+'.join(map(str, slabs))}|"
            f"{nx}x{ny}x{nz}|slope {n1}-{n2} steps")


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _recall(memo: dict[str, float], path: Path, key: str) -> float | None:
    """The positive number stored under key, from memory or else from the JSON file `path`; None if there is none."""
    with _CAL_LOCK:
        if key in memo:
            return memo[key]
        v = _read_json(path).get(key)
        if isinstance(v, (int, float)) and v > 0:
            memo[key] = float(v)
            return memo[key]
    return None


def _remember(memo: dict[str, float], path: Path, key: str, value: float) -> None:
    """Store value under key in memory and in the JSON file `path` (written atomically; a failed write is only a
    lost cache entry)."""
    with _CAL_LOCK:
        memo[key] = value
        disk = _read_json(path)
        disk[key] = value
        with contextlib.suppress(OSError):
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=path.stem + ".", suffix=".tmp", dir=path.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(disk, fh, indent=1)
                os.replace(tmp_name, path)
            except OSError:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_name)
                raise


def calibration_block(mesh: FwMesh) -> tuple[int, int, int]:
    """Lines (x, y, z) of the calibration block for a run on `mesh`: its z lines, and its x and y lines scaled by the
    same factor down to at most CALIBRATION_MAX_CELLS cells (its own when it has fewer): the share of MUR wall cells
    stays close to the run's (module docstring)."""
    nx, ny, nz = len(mesh.x), len(mesh.y), len(mesh.z)
    scale = min(1.0, math.sqrt(CALIBRATION_MAX_CELLS / max(1, nx * ny * nz)))
    return max(8, round(nx * scale)), max(8, round(ny * scale)), max(8, nz)


def _cal_file() -> Path:
    return cache_dir() / "fullwave" / "calibration.json"


def _slab_layout(nz: int, share: float, slabs: tuple[int, ...]) -> tuple[list[tuple[int, int]], int]:
    """calibrate()'s block: (each Debye slab's first and last z line, bottom to top, stacked one vacuum line apart and
    centred off the MUR walls; how many y lines of the block they cover, so that their nodes are `share` of it per x
    line and z line of the block). No slabs given: one slab holding the share, at least two lines."""
    if not slabs:
        slabs = (max(2, round(share * nz)),)
    room = max(2, nz - 2)
    gap = 1 if sum(slabs) + len(slabs) - 1 <= room else 0
    spans, k = [], 0
    for n in slabs:
        n = max(2, min(int(n), room - k))
        if k + n > room:
            break
        spans.append((k, k + n - 1))
        k += n + gap
    used = spans[-1][1] + 1
    k0 = 1 + (room - used) // 2
    spans = [(a + k0, b + k0) for a, b in spans]
    return spans, sum(b - a + 1 for a, b in spans)


def _calibration_xml(path: Path, block: tuple[int, int, int], share: float, poles: int,
                     steps: int = CALIBRATION_STEPS[0], slabs: tuple[int, ...] = ()) -> None:
    """A block of `block` lines of uniform cells (0.1 mm), MUR walls as csx.write_xml's, run for `steps` steps (no end
    criterion: it runs them all), with the run's Debye load (debye_load()) as the run has it: each Debye slab of the
    run (its z lines, `slabs`) a Debye material of `poles` poles between two PEC sheets (the cavity's plates: the
    sheets' x and y edges are metal, so the slab's Debye edges are its z edges and those of its inner lines), over
    the part of the block's x-y nodes that makes the run's `share` of Debye nodes, the rest vacuum; a Gaussian soft
    source just above the top slab (module docstring)."""
    nx, ny, nz = block
    h = 0.1  # mm
    root = ET.Element("openEMS")
    fdtd = ET.SubElement(root, "FDTD", NumberOfTimesteps=str(int(steps)), endCriteria="1e-30")
    ET.SubElement(fdtd, "Excitation", Type="0", f0="5e9", fc="5e9")
    ET.SubElement(fdtd, "BoundaryCond", xmin="MUR", xmax="MUR", ymin="MUR", ymax="MUR", zmin="MUR", zmax="MUR")
    cs = ET.SubElement(root, "ContinuousStructure", CoordSystem="0")
    props = ET.SubElement(cs, "Properties")
    top = (nx - 1) * h, (ny - 1) * h, (nz - 1) * h
    z_src = round(top[2] / 2 / h)
    if poles and share > 0:
        spans, n_z = _slab_layout(nz, share, slabs)
        ny_d = min(ny, max(1, round(share * nz * ny / n_z)))
        y_hi = repr(round((ny_d - 1) * h, 6))
        el = ET.SubElement(props, "DebyeMaterial", Name="debye", Isotropy="1")
        attrs = {"Epsilon": "4.0"}
        for k in range(1, poles + 1):
            attrs[f"EpsilonDelta_{k}"] = "0.05"
            attrs[f"EpsilonRelaxTime_{k}"] = repr(1e-9 * 3.0 ** (k - poles))
        ET.SubElement(el, "Property", **attrs)
        prims = ET.SubElement(el, "Primitives")
        plates = ET.SubElement(ET.SubElement(props, "Metal", Name="plates"), "Primitives")
        for a, b in spans:
            box = ET.SubElement(prims, "Box", Priority="10")
            ET.SubElement(box, "P1", X="0", Y="0", Z=repr(round(a * h, 6)))
            ET.SubElement(box, "P2", X=repr(top[0]), Y=y_hi, Z=repr(round(b * h, 6)))
            for k in (a, b):
                sheet = ET.SubElement(plates, "Box", Priority="20")
                ET.SubElement(sheet, "P1", X="0", Y="0", Z=repr(round(k * h, 6)))
                ET.SubElement(sheet, "P2", X=repr(top[0]), Y=y_hi, Z=repr(round(k * h, 6)))
        z_src = min(spans[-1][1], nz - 2)
    exc = ET.SubElement(props, "Excitation", Name="source", Number="0", Enabled="1", Type="0", Excite="0,0,1",
                        Delay="0")
    box = ET.SubElement(ET.SubElement(exc, "Primitives"), "Box", Priority="0")
    mid = [repr(round(v / 2 / h) * h) for v in top[:2]]
    ET.SubElement(box, "P1", X=mid[0], Y=mid[1], Z=repr(round(z_src * h, 6)))
    ET.SubElement(box, "P2", X=mid[0], Y=mid[1], Z=repr(round((z_src + 1) * h, 6)))
    grid = ET.SubElement(cs, "RectilinearGrid", DeltaUnit="0.001", CoordSystem="0")
    for tag, n in zip(("XLines", "YLines", "ZLines"), (nx, ny, nz)):
        ET.SubElement(grid, tag).text = ",".join(repr(round(k * h, 6)) for k in range(n))
    ET.ElementTree(root).write(path, encoding="UTF-8", xml_declaration=True)


_TIMED = re.compile(r"^Time for (\d+) iterations with ([\d.eE+]+) cells\s*:\s*([\d.eE+-]+)\s*sec")


def _timed(exe: OpenEms, threads: int, cwd: str, xml: str, cancel: threading.Event | None = None
           ) -> tuple[int, float, float]:
    """(steps, cells, s): openEMS's own timing of its stepping loop on `xml` ("Time for N iterations with C cells :
    T sec"), openEMS run as a run is (_run_child: its own process group, killed on `cancel` with
    FullwaveError(CANCELLED)); one still running after CALIBRATION_TIMEOUT_S (wall clock) is killed and says so."""
    found: list[re.Match] = []
    t0 = time.monotonic()

    def on_out(line: str) -> None:
        if not found and (mm := _TIMED.match(line.strip())) is not None:
            found.append(mm)

    def on_poll() -> None:
        if time.monotonic() - t0 > CALIBRATION_TIMEOUT_S:
            raise FullwaveError(f"the openEMS calibration run (timing {xml}) took longer than "
                                f"{CALIBRATION_TIMEOUT_S:g} s: killed")

    cmd = [str(Path(exe.path)), xml, f"--numThreads={int(threads)}"]
    rc, out_tail, err_tail = _run_child(cmd, Path(cwd), cancel if cancel is not None else threading.Event(), on_out,
                                        on_poll=on_poll)
    if rc != 0 or not found:
        tail = "\n".join(err_tail or out_tail)
        raise FullwaveError(f"the openEMS calibration run failed (exit code {rc}):\n{tail}")
    got = found[0]
    return int(got.group(1)), float(got.group(2)), float(got.group(3))


def calibrate(exe: OpenEms, threads: int, *, debye_share: float = 0.0, poles: int = 0, slabs: tuple[int, ...] = (),
              block: tuple[int, int, int] = CALIBRATION_CELLS, cancel: threading.Event | None = None) -> float:
    """openEMS's speed (MC/s, million cell updates per second) on this machine with `threads` threads, for a run
    whose share debye_share of nodes is Debye with `poles` poles, in the slabs of `slabs` z lines (debye_load()), on a
    mesh like `block` (calibration_block()), once per executable, threads, Debye load and block (module docstring).
    The block holds the run's Debye slabs between PEC sheets, as the run has them between its planes
    (_calibration_xml): the same share as one layer on the block's bottom wall, without the sheets, timed the demo's
    Fast run 1.2-1.4x slow (Task 20a follow-up R20.8). Its speed is a slope: the block is timed at the two step
    counts CALIBRATION_STEPS, in turn, and the speed is the cells x steps between them over the time between them, so
    openEMS's start-up inside its timed loop cancels. The median of CALIBRATION_SLOPES slopes, more (up to
    CALIBRATION_MAX_SLOPES) until CALIBRATION_SLOPES of them agree within CALIBRATION_AGREE of their median; only then
    is it cached, so one disturbed timing is never kept. Still scattered: their median, for this estimate only.
    `cancel` stops it (FullwaveError(CANCELLED), its openEMS killed: _timed), nothing cached."""
    share = round(min(max(float(debye_share), 0.0), 1.0), 3)
    poles = int(poles) if share > 0 else 0
    slabs = tuple(int(n) for n in slabs) if poles else ()
    block = tuple(int(n) for n in block)
    key = _cal_key(exe, threads, share, poles, block, slabs)
    hit = _recall(_CAL, _cal_file(), key)
    if hit is not None:
        return hit
    slopes: list[float] = []
    tmp = tempfile.mkdtemp(prefix="copperem-cal-")
    try:
        for n in CALIBRATION_STEPS:
            _calibration_xml(Path(tmp) / f"cal_{n}.xml", block, share, poles, n, slabs)
        for _ in range(CALIBRATION_MAX_SLOPES):
            (n1, cells, t1), (n2, _, t2) = (_timed(exe, threads, tmp, f"cal_{n}.xml", cancel)
                                            for n in CALIBRATION_STEPS)
            if n2 > n1 and t2 > t1:  # else a timing too coarse or disturbed to give a slope: timed again
                slopes.append(cells * (n2 - n1) / (t2 - t1) / 1e6)
            if len(slopes) >= CALIBRATION_SLOPES:
                mid = statistics.median(slopes)
                if sum(abs(v / mid - 1.0) <= CALIBRATION_AGREE for v in slopes) >= CALIBRATION_SLOPES:
                    _remember(_CAL, _cal_file(), key, mid)
                    return mid
    finally:
        _remove_tree(Path(tmp))
    if not slopes:
        raise FullwaveError(f"the openEMS calibration gave no speed: {CALIBRATION_MAX_SLOPES} timings of its block "
                            f"at {CALIBRATION_STEPS[1]} steps took no longer than at {CALIBRATION_STEPS[0]}")
    return statistics.median(slopes)


def _speed_and_dt(exe: OpenEms, threads: int, m: FwModel, mesh: FwMesh, s: FwSettings, excite: int,
                  cancel: threading.Event | None = None) -> tuple[float, float]:
    """(MC/s, s): the calibrated speed of a run of the check `s` on (m, mesh) with `threads` threads (a block like it:
    debye_load(), calibration_block(), calibrate()) and openEMS's own time step for the XML of port `excite`'s run
    (openems_dt(): one openEMS set-up unless cached; the run of that excitation then reuses it); `cancel` stops
    either (FullwaveError(CANCELLED))."""
    share, poles, slabs = debye_load(m, mesh, s.f_top, s.f_lo, s.debye)
    mcps = calibrate(exe, threads, debye_share=share, poles=poles, slabs=slabs, block=calibration_block(mesh),
                     cancel=cancel)
    tmp = tempfile.mkdtemp(prefix="copperem-dt-")
    try:
        xml = Path(tmp) / "sim.xml"
        _write_run_xml(xml, m, mesh, s, excite)
        dt = openems_dt(exe, xml, threads=threads, cancel=cancel)
    finally:
        _remove_tree(Path(tmp))
    return mcps, dt


def _run_seconds(mesh: FwMesh, steps: int, mcps: float) -> float:
    """The wall time (s) of one run of `steps` steps on `mesh` at mcps MC/s, its openEMS set-ups included (_setup_s)."""
    return mesh.cells * steps / (mcps * 1e6) + _setup_s(mesh)


# ---- the estimate of a check per preset (spec §6.7) ---------------------------------------------------------------

def pulse_length(f_top: float) -> float:
    """The length (s) of the check's Gaussian pulse (csx.write_xml: centred at f0 = f_top / 2, 20 dB down at f0 +- fc,
    fc = f_top / 2): a Gaussian exp(-((t - t0) / tau)^2) has a spectrum 20 dB down at fc when
    (pi fc tau)^2 = ln 10, and it is 3 tau from its start (78 dB down) to its peak at t0, as long again after it."""
    tau = math.sqrt(math.log(10.0)) / (math.pi * f_top / 2)
    return 6.0 * tau


def predict_ringdown(zb: Callable[[np.ndarray], np.ndarray], excite: int, r_t: float, f_top: float, *,
                     db: float | None = None) -> float | None:
    """The time (s) at which the runner's ring-down stop (post.ringdown_at: every port's voltage and current `db`,
    post.RINGDOWN_STOP_DB, below their peaks over the last post.RINGDOWN_WINDOW of the time elapsed) would hold,
    predicted from the 2D model: zb(f) (F, P, P) the board's impedance matrix at the ports, the check's pulse
    (pulse_length) driven through r_t into port `excite`, every other port terminated in r_t, the port signals by
    inverse FFT. The window is PREDICT_T0_S (at least 16 pulse lengths), doubled until the stop holds within its
    first half (no wrap-around), up to PREDICT_T_MAX_S; None if the ports still ring then. estimate_check gives zb
    the full-wave ports' strap loop (FwModel.strap_l) first."""
    db = RINGDOWN_STOP_DB if db is None else db
    tau = pulse_length(f_top) / 6.0
    t0 = 3.0 * tau
    f0 = f_top / 2
    f_max = 1.5 * f_top  # the pulse is 80 dB down here
    dt = 1.0 / (2.0 * f_max)
    span = max(PREDICT_T0_S, 16 * pulse_length(f_top))
    while span <= PREDICT_T_MAX_S * (1 + 1e-9):
        n = math.ceil(span / dt)
        f = np.fft.rfftfreq(n, dt)[1:]
        z = np.asarray(zb(f), dtype=complex)
        p = z.shape[1]
        drive = np.zeros(p)
        drive[excite] = 1.0
        # V = (Z + R_t)^-1 Z vs (every port in R_t, the source vs at `excite`), I = (vs - V) / R_t
        a = z + r_t * np.eye(p)[None]
        v = np.linalg.solve(a, (z @ drive)[..., None])[..., 0]  # (F, P) per volt of source
        cur = (drive[None, :] - v) / r_t
        t = np.arange(n) * dt
        pulse = np.exp(-(((t - t0) / tau) ** 2)) * np.cos(2 * np.pi * f0 * (t - t0))
        spec = np.fft.rfft(pulse)[1:]
        sig = []
        for h in (v, cur):
            full = np.zeros((len(f) + 1, p), dtype=complex)
            full[1:] = h * spec[:, None]
            sig.append(np.fft.irfft(full, n, axis=0).T)  # (P, n)
        half = t <= span / 2
        end = ringdown_at(t[half], sig[0][:, half], sig[1][:, half], db=db)
        if end is not None:
            return end
        span *= 2
    return None


@dataclass(frozen=True)
class CheckEstimate:
    """estimate_check(): one preset's check, before it runs (spec §6.7)."""

    preset: str
    cells: int
    dt: float  # openEMS's time step, s
    steps: int  # per run, the longest: to its predicted ring-down, else the run's bound
    runs: int
    cached_runs: int  # of them, in the cache already (free)
    seconds: float  # wall time of the runs left, set-ups included: the best estimate, no margin
    # Hz: the lowest frequency it is trusted at, within the time limit (post.f_lo_rule), its runs' worst; of a run's
    # ring-down predicted without RINGDOWN_FACTOR (estimate_check: the higher f_lo)
    f_lo: float
    fits: bool  # its runs, FIT_MARGIN x their estimate each, within their shares of the time limit (no run capped)
    ringdown_s: float | None  # the longest predicted ring-down (predict_ringdown x RINGDOWN_FACTOR), None: none
    capped: bool  # it does not fit: its runs may be stopped by the time limit, then trusted above f_lo only
    mcells_per_s: float  # the calibrated speed times the preset's SPEED_FACTOR: what the runs are estimated at


def _with_straps(zb: Callable[[np.ndarray], np.ndarray], m: FwModel) -> Callable[[np.ndarray], np.ndarray]:
    """zb with each stacked-strap port's own residual loop (FwModel.strap_l) in series, as the full-wave port has it
    and compare.py adds it to the 2D port."""
    names = [n for n, _, _ in m.ports]
    loop = np.array([m.strap_l.get(n, 0.0) for n in names])
    if not loop.any():
        return zb

    def out(f: np.ndarray) -> np.ndarray:
        z = np.array(zb(f), dtype=complex)
        k = np.arange(len(names))
        z[:, k, k] += 2j * np.pi * np.asarray(f, dtype=float)[:, None] * loop[None, :]
        return z

    return out


def estimate_check(exe: OpenEms, threads: int, m: FwModel, mesh: FwMesh, s: FwSettings, mode: str, *, load: int = 0,
                   zb: Callable[[np.ndarray], np.ndarray] | None = None, time_limit_s: float | None = TIME_LIMIT_S,
                   cache: FwCache | None = None, started: float | None = None,
                   cancel: threading.Event | None = None) -> CheckEstimate:
    """The estimate of a check of (m, mesh) with settings s (its preset m.preset), the only one (the RPC's
    pdn.fullwave.estimate): mode "quick" one run (port `load` excited), "full" one per port. Cells, openEMS's time step
    and the calibrated speed (_speed_and_dt) times the preset's SPEED_FACTOR, each run's steps to its ring-down
    predicted from the 2D model (predict_ringdown of zb, the 2D Z_board at m's ports in their order, with the full-wave
    ports' strap loop added: _with_straps; times the preset's RINGDOWN_FACTOR; at most the run's bound steps_for(s.f_lo,
    dt); the bound without zb or without the stop), the runs and how many of them are in `cache`, the wall time of the
    others (_run_seconds), whether it fits and the f_lo reachable within the limit. Within time_limit_s (None: no
    limit), counted from `started` (a runner clock reading: the check's start, so the 2D run, the models and this
    estimate count; None: the start of this estimate, so its own calibration and time step set-up count), the runs are
    taken as run_excitations runs them: each in turn gets the time left over the runs left, less its tail (tail_s()); a
    run fits its share when FIT_MARGIN x its estimate does (module docstring). The check fits when every run does; f_lo
    is post.f_lo_rule of each run's simulated time to its ring-down predicted without RINGDOWN_FACTOR (the factor is
    for the time; the run may ring down that soon, and that f_lo is the higher, so never optimistic), the time-capped
    rule on the steps a capped run's share holds, the worst of the runs. `cancel` stops its calibration and time step
    set-up (FullwaveError(CANCELLED))."""
    if mode not in ("quick", "full"):
        raise FullwaveError(f"unknown check mode {mode!r}: quick or full")
    if started is None and time_limit_s is not None:
        started = _clock()
    excite = [load] if mode == "quick" else list(range(len(m.ports)))
    mcps, dt = _speed_and_dt(exe, threads, m, mesh, s, excite[0], cancel)
    mcps *= SPEED_FACTOR.get(m.preset, 1.0)  # module docstring: Per-preset correction
    t_now = _clock() if time_limit_s is not None else None  # after the set-up: this estimate's own time counts
    bound = steps_for(s.f_lo, dt)
    found: dict[int, float | None] = {k: None for k in excite}  # the 2D model's predicted ring-down, s
    if zb is not None and s.stop_db is not None:
        z_fw = _with_straps(zb, m)
        found = {k: predict_ringdown(z_fw, k, s.r_t, s.f_top, db=s.stop_db) for k in excite}
    factor = RINGDOWN_FACTOR.get(m.preset, max(RINGDOWN_FACTOR.values()))  # module docstring: the factor
    predicted = {k: None if t is None else factor * t for k, t in found.items()}

    def to_steps(t_rd: float | None) -> tuple[int, str]:
        want = math.ceil(t_rd / dt - 1e-9) if t_rd is not None else bound
        return (max(1, want), "ringdown") if want < bound else (bound, "max_steps")

    plan = {k: to_steps(t) for k, t in predicted.items()}  # the time: steps, seconds, fits
    plan_f = {k: to_steps(t) for k, t in found.items()}  # f_lo: the prediction without the factor (the higher f_lo)
    cached: dict[int, FwRun] = {}
    if cache is not None:
        key = FwCache.key(m, mesh, s.r_t, s.f_top, f_lo=s.f_lo, end_db=s.end_db, debye=s.debye, version=exe.version,
                          stop_db=s.stop_db)
        names = tuple(n for n, _, _ in m.ports)
        for k in excite:
            hit = cache.get(key, k)
            if hit is not None and hit.names == names and hit.ended != "time_cap":
                cached[k] = hit
    todo = [k for k in excite if k not in cached]
    seconds = sum(_run_seconds(mesh, plan[k][0], mcps) for k in todo)
    f_lo, fits = 0.0, True
    left = None if time_limit_s is None else time_limit_s - (t_now - started)
    for n, k in enumerate(todo):
        steps, ended = plan[k]
        need = FIT_MARGIN * _run_seconds(mesh, steps, mcps)
        if left is not None:
            share = left / (len(todo) - n)
            if need > share - tail_s():  # not within its share with the margin: it may be capped
                fits = False
                held = (share - tail_s() - _setup_s(mesh)) * mcps * 1e6 / mesh.cells
                if held < steps:  # nor without it: it will be
                    steps, ended, need = held, "time_cap", share
            left -= need
        f_run = (max(f_lo_rule(steps * dt, ended, s.f_lo), f_lo_rule(plan_f[k][0] * dt, plan_f[k][1], s.f_lo))
                 if steps > 0 else math.inf)  # a capped run's rule, else the unfactored ring-down's: the higher
        f_lo = max(f_lo, f_run)
    for hit in cached.values():
        f_lo = max(f_lo, hit.f_lo)
    rings = [t for t in predicted.values() if t is not None]
    return CheckEstimate(m.preset, mesh.cells, dt, max(plan[k][0] for k in excite), len(excite), len(cached),
                         seconds, f_lo, fits, max(rings) if rings else None, not fits, float(mcps))


def default_preset(estimates: Mapping[str, CheckEstimate | str],
                   validated: Callable[[str], tuple[bool, str]] | None = None) -> tuple[str | None, str]:
    """(the preset a check defaults to, why) (spec §6.7): the finest validated one (validated(name), by default
    plane.validated.fullwave_validated) whose estimate fits the time limit. When none fits, none is preselected
    (spec §6.7 as amended under R20.7): (None, why), the why giving each validated preset's estimate (over the limit,
    with FIT_MARGIN) and why each other preset cannot run. A preset whose model or mesh was refused (build_fw_model or
    build_mesh raised FullwaveError, mesh.check_shorts: "pick a finer preset") is given as the reason, a str in
    place of its CheckEstimate, and is never the default, nor is a preset without an estimate (Task 20a re-review 1,
    Minor 5). Every reason in the why is labelled with its preset."""
    if validated is None:
        from ..plane.validated import fullwave_validated as validated
    usable, why_not = [], []
    for name in PRESET_NAMES:  # coarse to fine
        e = estimates.get(name)
        if e is None:
            why_not.append(f"{name}: no estimate")
        elif isinstance(e, str):
            why_not.append(f"{name}: {e}")
        else:
            ok, why = validated(name)
            if ok:
                usable.append((name, e))
            else:  # fullwave_validated prefixes the coarse presets' reasons, not Fine's
                why_not.append(why if why.startswith(name) else f"{name}: {why}")
    for name, e in reversed(usable):
        if e.fits:
            return name, f"{name}: the finest validated preset that fits the time limit"
    if usable:
        over = ", ".join(f"{name} {e.seconds / 60:.1f} min" for name, e in usable)
        why = f"no validated preset fits the time limit (with its margin), so none is preselected: {over} estimated"
        return None, why + "".join(f"; {w}" for w in why_not)
    return None, "no preset can run: " + "; ".join(why_not)


# ---- one run ------------------------------------------------------------------------------------------------------

_PROGRESS = re.compile(r"Timestep:\s*(\d+)\s*\|\|\s*Speed:\s*([\d.eE+-]+)\s*MC/s\s*\(\s*([\d.eE+-]+)\s*s/TS\s*\)"
                       r"(?:\s*\|\|\s*Energy:\s*~\s*([\d.eE+-]+)\s*\(\s*-?\s*([\d.]+)\s*dB\))?")
_DT = re.compile(r"^(?:FDTD timestep is:|Timestep \(s\)\s*:)\s*([\d.eE+-]+)")
_MAX = re.compile(r"Max\. number of timesteps:\s*(\d+)")
_END = re.compile(r"end-criteria of .*? reached after (\d+) timesteps")
_DONE = re.compile(r"^Time for (\d+) iterations")
_SPEED = re.compile(r"^Speed:\s*([\d.eE+-]+)\s*MCells/s")


def _popen(cmd: list[str], cwd: Path) -> subprocess.Popen:
    kw: dict = {"cwd": cwd, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "stdin": subprocess.DEVNULL,
                "text": True, "errors": "replace", "bufsize": 1}
    if sys.platform == "win32":
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True  # its own process group: cancel kills openEMS and anything it started
    return subprocess.Popen(cmd, **kw)


def _kill_group(proc: subprocess.Popen) -> None:
    if sys.platform == "win32":
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=CANCEL_WAIT_S,
                           check=False)
        with contextlib.suppress(OSError):
            proc.kill()
        return
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)


def _remove_tree(path: Path) -> None:
    """Remove the directory `path` and what it holds, never raising. A file a killed openEMS still holds open stays
    for a moment on Windows (the delete is refused): tried again every 50 ms for up to REMOVE_WAIT_S, so that a
    cancelled or failed run leaves no work directory behind. Elsewhere one try."""
    if sys.platform != "win32":
        shutil.rmtree(path, ignore_errors=True)
        return
    end = time.monotonic() + REMOVE_WAIT_S
    while True:
        shutil.rmtree(path, ignore_errors=True)
        if not Path(path).exists() or time.monotonic() >= end:
            return
        time.sleep(0.05)


def _run_child(cmd: list[str], cwd: Path, cancel: threading.Event, on_out: Callable[[str], None] | None = None,
               on_err: Callable[[str], None] | None = None, on_poll: Callable[[], None] | None = None
               ) -> tuple[int, list[str], list[str]]:
    """Run openEMS (cmd) in cwd in its own process group, every line of its output and error output to on_out /
    on_err (their exceptions dropped: the pipes are always drained), on_poll called about every 50 ms while it runs
    (an exception from it kills the group and is raised). Returns (exit code, the last STDERR_TAIL lines of output, of
    error output). Raises FullwaveError(CANCELLED) once `cancel` is set, the group killed (module docstring)."""
    try:
        proc = _popen(cmd, cwd)
    except OSError as e:
        raise FullwaveError(f"cannot start openEMS ({cmd[0]}): {e.strerror or e}") from None
    out_tail: collections.deque[str] = collections.deque(maxlen=STDERR_TAIL)
    err_tail: collections.deque[str] = collections.deque(maxlen=STDERR_TAIL)

    def pump(stream, tail: collections.deque[str], handler: Callable[[str], None] | None) -> None:
        for raw in stream:
            line = raw.rstrip("\n")
            tail.append(line)
            if handler is not None:
                with contextlib.suppress(Exception):
                    handler(line)

    readers = [threading.Thread(target=pump, args=(proc.stdout, out_tail, on_out), daemon=True),
               threading.Thread(target=pump, args=(proc.stderr, err_tail, on_err), daemon=True)]
    for r in readers:
        r.start()
    try:
        while proc.poll() is None:
            if cancel.wait(0.05):
                _kill_group(proc)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(CANCEL_WAIT_S)
                raise FullwaveError(CANCELLED)
            if on_poll is not None and proc.poll() is None:
                on_poll()
    except BaseException:
        if proc.poll() is None:
            _kill_group(proc)
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(CANCEL_WAIT_S)
        raise
    finally:
        for r in readers:
            r.join(timeout=1.0)
    return proc.returncode, list(out_tail), list(err_tail)


def _dt_file() -> Path:
    return cache_dir() / "fullwave" / "timestep.json"


def openems_dt(exe: OpenEms, xml: Path, *, threads: int = 1, cancel: threading.Event | None = None,
               deadline: float | None = None) -> float:
    """openEMS's own time step (s) for the XML file `xml`, as openEMS prints it (6 digits): openEMS run on it with
    --no-simulation (set-up only) in the file's directory, once per executable and the file's SHA-256 (memory and
    cache_dir()/fullwave/timestep.json; module docstring). With a deadline (a _clock() reading: its run's, within the
    check's time limit) a set-up still going then is killed. Raises FullwaveError(CANCELLED) on a cancel, one naming
    the deadline when it passes, or with openEMS's output when it prints no step."""
    xml = Path(xml).resolve()
    try:
        digest = hashlib.sha256(xml.read_bytes()).hexdigest()
    except OSError as e:
        raise FullwaveError(f"cannot read {xml}: {e.strerror or e}") from None
    key = f"{_exe_id(exe)}|{digest}"
    hit = _recall(_DT_CACHE, _dt_file(), key)
    if hit is not None:
        return hit
    found: list[float] = []

    def on_out(line: str) -> None:
        if not found and (mm := _DT.match(line.strip())) is not None:
            found.append(float(mm.group(1)))

    def on_poll() -> None:
        if _clock() >= deadline:
            raise FullwaveError(f"openEMS's set-up for the time step of {xml.name} was still going at its run's "
                                "deadline (its share of the check's time limit, less its tail): killed")

    cmd = [str(Path(exe.path)), str(xml), "--no-simulation", f"--numThreads={int(threads)}"]
    rc, out_tail, err_tail = _run_child(cmd, xml.parent, cancel if cancel is not None else threading.Event(), on_out,
                                        on_poll=on_poll if deadline is not None else None)
    if not found or not found[0] > 0:
        tail = err_tail or out_tail
        raise FullwaveError(f"openEMS printed no time step for {xml.name} (set-up only, exit code {rc}); its last "
                            f"{len(tail)} lines of {'error ' if err_tail else ''}output:\n" + "\n".join(tail))
    _remember(_DT_CACHE, _dt_file(), key, found[0])
    return found[0]


_STEPS_ATTR = re.compile(rb'NumberOfTimesteps="\d+"')


def _write_run_xml(path: Path, m: FwModel, mesh: FwMesh, s: FwSettings, excite: int) -> None:
    """The XML of port excite's run of the check s, NumberOfTimesteps csx.MAX_STEPS: the file openems_dt() hashes
    (the same bytes for the estimate and the run)."""
    write_xml(path, m, mesh, excite, s.r_t, s.f_top, s.end_db, max_steps=MAX_STEPS, f_lo=s.f_lo, debye=s.debye)


def _set_max_steps(path: Path, steps: int) -> None:
    """Rewrite NumberOfTimesteps (the FDTD element's, the first) of the XML file and nothing else."""
    data = Path(path).read_bytes()
    new, n = _STEPS_ATTR.subn(f'NumberOfTimesteps="{int(steps)}"'.encode("ascii"), data, count=1)
    if n != 1:
        raise FullwaveError(f"{Path(path).name} has no NumberOfTimesteps to set")
    Path(path).write_bytes(new)


def run_excitation(exe: OpenEms, xml: Path, workdir: Path, threads: int, progress: Callable[[dict], None],
                   cancel: threading.Event, *, stop_db: float | None = None, ports: int = 0,
                   deadline: float | None = None, budget_s: float | None = None, f_fit: float | None = None) -> Path:
    """Run openEMS on `xml` in `workdir` (where it writes its probe files) with `threads` threads. progress gets
    {"step", "steps", "mcells_per_s", "s_per_step", "energy_db"} at openEMS's progress lines (about every 4 s).
    With stop_db, the probe files of its `ports` ports are read every WATCH_S and the run is stopped once they have
    rung down (post.ringdown_now): ended "ringdown". With a deadline (a _clock() reading), it is stopped then: ended
    "time_cap". Either stop is openEMS's ABORT file in workdir (it ends gracefully, every probe whole); one that is
    still running ABORT_GRACE_S later is killed and the run fails. Writes post.RUN_FILE (time step, steps run, how the
    run ended, wall time, its share of a time limit `budget_s` and the Debye fit's band edge `f_fit`, as given) and
    returns workdir. Raises FullwaveError("cancelled") once `cancel` is set (the process group killed), or with
    openEMS's error output when it fails (module docstring)."""
    workdir = Path(workdir)
    xml = Path(xml).resolve()
    t0 = _clock()
    state: dict = {"dt": None, "max": None, "ended": None, "steps": None, "speed": None}
    watch = {"next": t0 + WATCH_S, "stop": None, "at": None}

    def stop(why: str) -> None:
        watch["stop"], watch["at"] = why, _clock()
        with contextlib.suppress(OSError):
            (workdir / ABORT_FILE).write_text(why, encoding="utf-8")

    def poll() -> None:
        now = _clock()
        if watch["stop"] is not None:
            if now - watch["at"] > ABORT_GRACE_S:
                raise FullwaveError(f"openEMS did not stop within {ABORT_GRACE_S:g} s of its {ABORT_FILE} file "
                                    f"({watch['stop']}): killed")
            return
        if deadline is not None and now >= deadline:
            stop("time_cap")
        elif stop_db is not None and ports > 0 and now >= watch["next"]:
            watch["next"] = now + WATCH_S
            if _rung_down(workdir, ports, stop_db):
                stop("ringdown")

    def read_out(line: str) -> None:
        text = line.strip()
        if (mm := _PROGRESS.search(text)) is not None:
            ev = {"step": int(mm.group(1)), "steps": state["max"], "mcells_per_s": float(mm.group(2)),
                  "s_per_step": float(mm.group(3))}
            if mm.group(5) is not None:
                ev["energy_db"] = -float(mm.group(5))
            with contextlib.suppress(Exception):  # a failing callback must not stop the run
                progress(ev)
        elif (mm := _DT.match(text)) is not None:
            state["dt"] = float(mm.group(1))
        elif (mm := _MAX.search(text)) is not None:
            state["max"] = int(mm.group(1))
        elif (mm := _END.search(text)) is not None:
            state["ended"], state["steps"] = "end_db", int(mm.group(1))
        elif (mm := _DONE.match(text)) is not None:
            state["steps"] = int(mm.group(1))
        elif (mm := _SPEED.match(text)) is not None:
            state["speed"] = float(mm.group(1))

    def read_err(line: str) -> None:
        if "Max. number of timesteps was reached" in line:
            state["ended"] = "max_steps"

    rc, out_tail, err_tail = _run_child([str(Path(exe.path)), str(xml), f"--numThreads={int(threads)}"], workdir,
                                        cancel, read_out, read_err,
                                        poll if (stop_db is not None or deadline is not None) else None)
    if rc != 0:
        why = f"exit code {rc}" if rc > 0 else f"killed by signal {-rc}"
        tail = err_tail or out_tail
        raise FullwaveError(f"openEMS failed ({why}); its last {len(tail)} lines of "
                            f"{'error ' if err_tail else ''}output:\n" + "\n".join(tail))
    if state["dt"] is None:
        raise FullwaveError("openEMS finished without printing its time step:\n" + "\n".join(out_tail))
    steps = state["steps"] if state["steps"] is not None else state["max"]
    ended = state["ended"] or ("max_steps" if steps is not None and steps == state["max"] else "end_db")
    if watch["stop"] is not None:  # openEMS warns of its max. number of timesteps after an abort: not why it ended
        ended = watch["stop"]
    info = {"dt": state["dt"], "steps": steps, "ended": ended, "max_steps": state["max"],
            "seconds": _clock() - t0, "mcells_per_s": state["speed"], "budget_s": budget_s, "f_fit": f_fit,
            "stop_db": stop_db}
    if not (workdir / "port_ut_0").is_file():  # a clear error here, not a missing file later
        raise FullwaveError(f"openEMS finished without writing its probe files (port_ut_0) in {workdir}")
    (workdir / RUN_FILE).write_text(json.dumps(info, indent=1), encoding="utf-8")
    return workdir


def _rung_down(workdir: Path, ports: int, stop_db: float) -> bool:
    """Whether the probe files in workdir (being written: a partial last line is dropped) show every port rung down
    (post.ringdown_now); False while any is missing or empty."""
    try:
        recs = [read_port(workdir, k) for k in range(ports)]
    except (FullwaveError, ValueError, IndexError):
        return False
    n = min(len(t) for t, _, _ in recs)
    if n < 2:
        return False
    t = recs[0][0][:n]
    u = np.stack([r[1][:n] for r in recs])
    i = np.stack([r[2][:n] for r in recs])
    return ringdown_now(t, u, i, db=stop_db)


# ---- the excitations of one check ---------------------------------------------------------------------------------

def _prune_failed(base: Path, k: int) -> None:
    """Remove the work directories of excitation k's earlier failed runs under base (those with FAILED_FILE: their
    runs have finished; a live run's directory has none)."""
    for d in base.glob(f"exc_{int(k)}.*"):
        if (d / FAILED_FILE).is_file():
            _remove_tree(d)


def _setup_s(mesh: FwMesh) -> float:
    """openEMS's set-ups of one run, s (SETUPS_PER_RUN x SETUP_S_PER_CELL per cell: openems_dt's and the run's)."""
    return SETUPS_PER_RUN * SETUP_S_PER_CELL * mesh.cells


def tail_s() -> float:
    """The tail of a run stopped at its deadline, s, kept inside its share of the time limit so that the check is
    back by its limit (ruling R20.2, a hard bound): openEMS's grace to stop on its ABORT file (ABORT_GRACE_S; it
    stops within 0.4 s, measured), the wait for a killed process group (CANCEL_WAIT_S), then the record's read, cut,
    check and cache (POST_S)."""
    return ABORT_GRACE_S + CANCEL_WAIT_S + POST_S


def _reusable(hit: FwRun | None, names: list[str], share: float | None) -> bool:
    """Whether a cached record serves a run: any but a time-capped one; that one only within a time limit whose
    share is no larger than the one it had (it could do no better)."""
    if hit is None or hit.names != tuple(names):
        return False
    if hit.ended != "time_cap":
        return True
    return share is not None and hit.budget_s is not None and share <= hit.budget_s * (1 + REUSE_RTOL) + REUSE_ATOL_S


def run_excitations(exe: OpenEms, m: FwModel, mesh: FwMesh, s: FwSettings, excite: list[int], *, cache: FwCache,
                    threads: int, progress: Callable[[dict], None], cancel: threading.Event,
                    workroot: Path | None = None, time_limit_s: float | None = TIME_LIMIT_S,
                    started: float | None = None, estimate: CheckEstimate | None = None) -> list[FwRun]:
    """Run (or take from `cache`) the excitation of each port index in `excite` (FwModel.ports order; the quick check
    one, the full check all), each with every port terminated in s.r_t: the FwRun per excitation, in `excite`'s order,
    every port named. Each run: its own work directory, the XML, openEMS's time step for it (openems_dt()), max_steps
    = steps_for(s.f_lo, dt) written into it, the run (stopped on its ring-down with s.stop_db), post.read_run and
    post.check_run, then the cache (module docstring). Within time_limit_s (s, TIME_LIMIT_S unless given; None: no
    limit, the person's explicit choice; counted from `started`, a _clock() reading, by default now) each run gets
    the time left over the runs left (its share) and is stopped at its share less its tail (tail_s(), so the check
    is back within its limit even when every run is stopped: ended "time_cap", trusted above post.f_lo_rule's
    conservative f_lo only); a time-capped record is reused only by a check whose share is no larger. When a run's
    share cannot hold its set-up and tail, FullwaveError names the time limit (the runs finished before stay in the
    cache). progress gets, for each run to make, {"run" (1-based), "runs", "excite" (the port's name), "phase":
    "setup", "eta_s"} before its openEMS set-ups, then run_excitation's events with "phase": "run", "run", "runs",
    "excite" and "eta_s"; with a limit, both "budget_s". A cached run gets {"run", "runs", "excite", "cached": True}.
    eta_s is the time to the end of the runs still to make: this run's steps to go and, for each later run the cache
    does not serve, its steps and its openEMS set-ups (_setup_s), at openEMS's own pace (its s/TS readings, which jump
    from one progress line to the next, averaged over the run: exponential, PACE_SMOOTH); a run's steps are
    the check's `estimate` (estimate_check's CheckEstimate: to the predicted ring-down) where given, else its bound
    (which a stopped run never reaches); at most the time left within the limit; None (unknown) while a run is past
    the estimate's steps (it runs on to its ring-down, bound or share). Before openEMS reports its pace the
    set-up event's eta_s is the estimate's (its steps at its speed, set-ups included), None without one. A cancel or
    a failure leaves the runs finished before in the cache."""
    t_start = _clock() if started is None else started
    names = [name for name, _, _ in m.ports]
    for k in excite:
        if not 0 <= k < len(names):
            raise FullwaveError(f"cannot excite port {k}: the model has {len(names)} ports")
    key = FwCache.key(m, mesh, s.r_t, s.f_top, f_lo=s.f_lo, end_db=s.end_db, debye=s.debye, version=exe.version,
                      stop_db=s.stop_db)
    base = (Path(workroot) if workroot is not None else cache.root / "work") / key[:16]
    out: list[FwRun] = []
    runs = len(excite)
    hits = {k: cache.get(key, k) for k in excite}
    final = {k for k, h in hits.items() if h is not None and h.names == tuple(names) and h.ended != "time_cap"}
    per_est = None if estimate is None else max(1, int(estimate.steps))  # a run's steps by the estimate
    pace = (mesh.cells / (estimate.mcells_per_s * 1e6) if estimate is not None and estimate.mcells_per_s > 0
            else None)  # s a step, by the estimate (before openEMS reports its own)

    def within(eta: float | None) -> float | None:  # an ETA never past the check's time limit
        if eta is not None and time_limit_s is not None:
            eta = min(eta, max(0.0, t_start + time_limit_s - _clock()))
        return eta

    for n, k in enumerate(excite, 1):
        info = {"run": n, "runs": runs, "excite": names[k]}
        share = deadline = None
        if time_limit_s is not None and k not in final:
            now = _clock()
            left = time_limit_s - (now - t_start)
            share = left / sum(1 for j in excite[n - 1:] if j not in final)
        hit = hits[k]
        if k in final or _reusable(hit, names, share):
            out.append(hit)
            with contextlib.suppress(Exception):
                progress({**info, "cached": True})
            continue
        if cancel.is_set():
            raise FullwaveError(CANCELLED)
        if share is not None:
            if share < _setup_s(mesh) + tail_s():
                raise FullwaveError(f"the time limit of {time_limit_s:.0f} s is used up: {max(left, 0.0):.0f} s left "
                                    f"for {runs - n + 1} more runs, {share:.1f} s each, under one run's set-up and "
                                    f"tail ({_setup_s(mesh) + tail_s():.1f} s); the {n - 1} runs before are kept")
            deadline = now + share - tail_s()  # its tail inside its share: the check is back by its limit
        base.mkdir(parents=True, exist_ok=True)
        _prune_failed(base, k)
        work = Path(tempfile.mkdtemp(prefix=f"exc_{k}.", dir=base))
        later = sum(1 for j in excite[n:] if j not in final)  # the runs to make after this one: cached ones are free
        budget = {"budget_s": share} if share is not None else {}
        ahead = None if per_est is None or pace is None else (later + 1) * (_setup_s(mesh) + per_est * pace)
        with contextlib.suppress(Exception):  # a failing callback must not stop the check
            progress({**info, "phase": "setup", "eta_s": within(ahead), **budget})

        smooth = {"pace": None}  # this run's pace (s a step) by openEMS: its readings' exponential average

        def report(ev: dict, info=info, later=later, budget=budget, sm=smooth) -> None:
            eta = None
            if ev.get("s_per_step") and ev.get("steps"):  # the estimate's steps, else the bound (never past it)
                p = sm["pace"]  # openEMS's reading jumps line to line (PACE_SMOOTH)
                sm["pace"] = p = ev["s_per_step"] if p is None else p + PACE_SMOOTH * (ev["s_per_step"] - p)
                per = ev["steps"] if per_est is None else min(per_est, ev["steps"])
                if ev["step"] <= per:  # past the estimate's steps its end is not known: no ETA
                    eta = within(p * (per - ev["step"] + later * per) + later * _setup_s(mesh))
            progress({**info, "phase": "run", **ev, "eta_s": eta, **budget})

        try:
            xml = work / "sim.xml"
            _write_run_xml(xml, m, mesh, s, k)
            dt = openems_dt(exe, xml, threads=threads, cancel=cancel, deadline=deadline)  # in the run's share too
            _set_max_steps(xml, steps_for(s.f_lo, dt))
            run_excitation(exe, xml, work, threads, report, cancel, stop_db=s.stop_db, ports=len(names),
                           deadline=deadline, budget_s=share, f_fit=s.f_lo)
            run = cut_at_ringdown(read_run(work, names, k), s.stop_db)
            run = replace(run, rung_down=check_run(run))
            cache.put(key, k, run.u, run.i, t=run.t, names=run.names, dt=run.dt, steps=run.steps, ended=run.ended,
                      rung_down=run.rung_down, f_fit=run.f_fit, budget_s=run.budget_s)
        except FullwaveError as e:
            if str(e) == CANCELLED:
                _remove_tree(work)
                raise
            with contextlib.suppress(OSError):
                (work / FAILED_FILE).write_text(str(e), encoding="utf-8")
            raise FullwaveError(f"{e}\n(this run's files are kept in {work})") from None
        except BaseException:
            _remove_tree(work)
            raise
        _remove_tree(work)
        out.append(run)
    return out
