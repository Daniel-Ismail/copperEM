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
f_lo needs (post.f_lo, spec §6.5), and ends earlier if the field energy falls end_db (-50 dB) below its peak. The
estimate assumes the bound: it is the most a run takes (one that ends on its end criterion is shorter). openEMS's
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
caller gives another or None, estimate_check's and run_excitations' time_limit_s): each run gets the time left over
the runs left, and one still running at the end of its share is stopped the same way ("time_cap", the conservative
f_lo). openEMS still running ABORT_GRACE_S after its ABORT file is killed and the run fails. estimate_check gives a
preset's check before it runs: cells, openEMS's dt, steps to the 2D model's predicted ring-down (predict_ringdown),
runs, cached runs, wall time, whether it fits the limit and the f_lo reachable within it; default_preset picks the
finest validated preset that fits.

Speed. openEMS's FDTD update runs on every thread, but its Debye update on one (Engine_Ext_DebyeMaterial has no
threaded update): on the demo board, 4 threads, 31 MC/s with every dielectric Debye against 72 MC/s with only the
cavity's (csx.write_xml debye="cavity"). Its MUR walls cost as much again on a small mesh: a 64^3 block runs at 99 MC/s
with PEC walls and 53 MC/s with MUR (case 6's load, 4 threads), the case-6 run itself at 60. So calibrate() times a
block like the run (calibration_block(): the run mesh's z lines, its x and y lines scaled down to at most
CALIBRATION_MAX_CELLS cells, MUR walls) with the same share of Debye cells and the same pole count (debye_load()), on
the same number of threads, once per executable, threads, load and block (cached in memory and in
cache_dir()/fullwave/calibration.json): a few seconds. Measured against the runs: demo 28.6 vs 31.0 MC/s (every
dielectric Debye) and 67.9 vs 71.8 (the cavity's only), case 6 56.6 vs 60 MC/s.

Cancel and crash. openEMS runs in its own process group (session); cancel kills the whole group (SIGKILL; on Windows
taskkill /T) and waits for it, within CANCEL_WAIT_S, and the error is FullwaveError("cancelled"). A non-zero exit is a
FullwaveError with the last STDERR_TAIL lines of openEMS's error output (of its normal output if it wrote no errors).
The excitations finished before stay in the cache (FwCache), so a cancelled full check resumes."""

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
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from shapely import contains_xy

from ...constants import C0, EPS0, MU0
from . import FullwaveError
from .cache import END_DB, FwCache
from .csx import F_LO_RATIO, MAX_STEPS, materials, write_xml
from .geometry import FwModel
from .locate import OpenEms, cache_dir
from .mesh import FwMesh
from .post import (
    F_LO_PER_T,
    RINGDOWN_STOP_DB,
    RINGDOWN_WINDOW,
    RUN_FILE,
    FwRun,
    check_run,
    cut_at_ringdown,
    f_lo_rule,
    read_port,
    read_run,
    ringdown_now,
)
from .presets import PRESET_NAMES

DEBYE_DEFAULT = "cavity"  # csx.write_xml's debye for a run: only the cavities' dielectrics (module docstring)
R_T_RANGE = (0.1, 1.0)  # default_r_t's clamp, ohm (spec §6.2: "0.1-1 ohm")
SETUP_S_PER_CELL = 4.5e-6  # openEMS's set-up (operator, extensions) per cell: 16.5-18.2 s for the demo's 4.1 M cells
SETUPS_PER_RUN = 2  # estimate(): openEMS sets up twice per run, once for its time step (openems_dt), once to run
STDERR_TAIL = 20
CANCEL_WAIT_S = 2.0
CANCELLED = "cancelled"  # the FullwaveError of a cancel
FAILED_FILE = "FAILED"  # in a failed run's work directory: the error (module docstring)
CALIBRATION_CELLS = (64, 64, 64)  # lines of calibrate()'s block when it is given none (262,144 cells)
CALIBRATION_MAX_CELLS = 600_000  # calibration_block(): at most this many cells (a few seconds of openEMS)
CALIBRATION_STEPS = 200
TIME_LIMIT_S = 2700.0  # a check's default wall-clock limit, s (spec §6.7: 45 min, set-ups included)
WATCH_S = 2.0  # run_excitation reads the probe files this often for the ring-down stop, s
ABORT_FILE = "ABORT"  # openEMS stops gracefully, its probes whole, once this file is in its working directory
ABORT_GRACE_S = 30.0  # an openEMS still running this long after its ABORT file is killed (measured: 0.4 s)
REUSE_RTOL = 0.05  # a time-capped record is reused by a check whose share is at most this much larger ...
REUSE_ATOL_S = 0.1  # ... plus this (two checks of one limit start their runs a few ms apart)
PREDICT_T0_S = 50e-9  # predict_ringdown: the first window (at least 16 pulse lengths), doubled up to ...
PREDICT_T_MAX_S = 4e-6  # ... this; a board still ringing then has no prediction (the estimate takes the bound)


@dataclass(frozen=True)
class Estimate:
    cells: int
    steps: int
    runs: int
    seconds: float
    mcells_per_s: float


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


def debye_load(m: FwModel, mesh: FwMesh, f_top: float, f_lo: float | None, debye: str) -> tuple[float, int]:
    """(share of the mesh's nodes in a Debye material, the most poles of one): what openEMS's single-threaded Debye
    update has to do, for calibrate()."""
    z = np.asarray(mesh.z)

    def snap(v):  # z snapped to the mesh as csx.write_xml does
        return float(z[int(np.argmin(np.abs(z - v)))])

    slabs = [(snap(z0), snap(z1), len(fit[1])) for _, z0, z1, _, fit in materials(m, f_top, f_lo, debye)
             if fit is not None and fit[1]]
    if not slabs:
        return 0.0, 0
    in_z = np.zeros(len(z), dtype=bool)
    for z0, z1, _ in slabs:
        in_z |= (z >= z0) & (z <= z1)
    if m.outline.is_empty:
        in_xy = len(mesh.x) * len(mesh.y)
    else:
        in_xy = int(np.count_nonzero(contains_xy(m.outline, np.asarray(mesh.x)[:, None], np.asarray(mesh.y)[None, :])))
    return in_xy * int(np.count_nonzero(in_z)) / mesh.cells, max(p for _, _, p in slabs)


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


def _cal_key(exe: OpenEms, threads: int, share: float, poles: int, block: tuple[int, int, int]) -> str:
    nx, ny, nz = block
    return f"{_exe_id(exe)}|{int(threads)}|{share:.2f}|{int(poles)}|{nx}x{ny}x{nz}"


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


def _calibration_xml(path: Path, block: tuple[int, int, int], share: float, poles: int) -> None:
    """A block of `block` lines of uniform cells (0.1 mm), MUR walls as csx.write_xml's, a Gaussian soft source in
    the middle, the bottom `share` of its z lines a Debye material of `poles` poles (the rest vacuum), run for
    CALIBRATION_STEPS."""
    nx, ny, nz = block
    h = 0.1  # mm
    root = ET.Element("openEMS")
    fdtd = ET.SubElement(root, "FDTD", NumberOfTimesteps=str(CALIBRATION_STEPS), endCriteria="0")
    ET.SubElement(fdtd, "Excitation", Type="0", f0="5e9", fc="5e9")
    ET.SubElement(fdtd, "BoundaryCond", xmin="MUR", xmax="MUR", ymin="MUR", ymax="MUR", zmin="MUR", zmax="MUR")
    cs = ET.SubElement(root, "ContinuousStructure", CoordSystem="0")
    props = ET.SubElement(cs, "Properties")
    top = (nx - 1) * h, (ny - 1) * h, (nz - 1) * h
    n_debye = round(share * nz)
    if poles and n_debye:
        el = ET.SubElement(props, "DebyeMaterial", Name="debye", Isotropy="1")
        attrs = {"Epsilon": "4.0"}
        for k in range(1, poles + 1):
            attrs[f"EpsilonDelta_{k}"] = "0.05"
            attrs[f"EpsilonRelaxTime_{k}"] = repr(1e-9 * 3.0 ** (k - poles))
        ET.SubElement(el, "Property", **attrs)
        box = ET.SubElement(ET.SubElement(el, "Primitives"), "Box", Priority="10")
        ET.SubElement(box, "P1", X="0", Y="0", Z="0")
        ET.SubElement(box, "P2", X=repr(top[0]), Y=repr(top[1]), Z=repr((n_debye - 1) * h))
    exc = ET.SubElement(props, "Excitation", Name="source", Number="0", Enabled="1", Type="0", Excite="0,0,1",
                        Delay="0")
    box = ET.SubElement(ET.SubElement(exc, "Primitives"), "Box", Priority="0")
    mid = [repr(round(v / 2 / h) * h) for v in top]
    ET.SubElement(box, "P1", X=mid[0], Y=mid[1], Z=mid[2])
    ET.SubElement(box, "P2", X=mid[0], Y=mid[1], Z=repr(round(top[2] / 2 / h) * h + h))
    grid = ET.SubElement(cs, "RectilinearGrid", DeltaUnit="0.001", CoordSystem="0")
    for tag, n in zip(("XLines", "YLines", "ZLines"), (nx, ny, nz)):
        ET.SubElement(grid, tag).text = ",".join(repr(round(k * h, 6)) for k in range(n))
    ET.ElementTree(root).write(path, encoding="UTF-8", xml_declaration=True)


_SPEED = re.compile(r"^Speed:\s*([\d.eE+-]+)\s*MCells/s")


def calibrate(exe: OpenEms, threads: int, *, debye_share: float = 0.0, poles: int = 0,
              block: tuple[int, int, int] = CALIBRATION_CELLS) -> float:
    """openEMS's speed (MC/s, million cell updates per second) on this machine with `threads` threads, for a run
    whose share debye_share of cells is Debye with `poles` poles (debye_load()) on a mesh like `block`
    (calibration_block()): a short run of a block of that make-up (a few seconds), once per executable, threads,
    Debye load and block (module docstring)."""
    share = round(min(max(float(debye_share), 0.0), 1.0), 2)
    poles = int(poles) if share > 0 else 0
    block = tuple(int(n) for n in block)
    key = _cal_key(exe, threads, share, poles, block)
    hit = _recall(_CAL, _cal_file(), key)
    if hit is not None:
        return hit
    with tempfile.TemporaryDirectory(prefix="copperem-cal-") as tmp:
        _calibration_xml(Path(tmp) / "cal.xml", block, share, poles)
        try:
            run = subprocess.run([str(Path(exe.path)), "cal.xml", f"--numThreads={int(threads)}"], cwd=tmp,
                                 capture_output=True, text=True, errors="replace", timeout=300,
                                 stdin=subprocess.DEVNULL, check=False)
        except (OSError, subprocess.SubprocessError) as e:
            raise FullwaveError(f"the openEMS calibration run failed to start: {e}") from None
    speed = next((float(mm.group(1)) for line in run.stdout.splitlines() if (mm := _SPEED.match(line.strip()))),
                 None)
    if run.returncode != 0 or speed is None or not speed > 0:
        tail = "\n".join((run.stderr or run.stdout).splitlines()[-STDERR_TAIL:])
        raise FullwaveError(f"the openEMS calibration run failed (exit code {run.returncode}):\n{tail}")
    _remember(_CAL, _cal_file(), key, speed)
    return speed


def estimate(mesh: FwMesh, f_top: float, runs: int, mcps: float, *, dt: float, f_lo: float | None = None
             ) -> Estimate:
    """Cells, time steps per run (steps_for(f_lo, dt): the run's bound), runs and wall time (s) at mcps MC/s
    (calibrate()), with openEMS's set-ups per run (SETUPS_PER_RUN x SETUP_S_PER_CELL). dt: openEMS's step for the
    run's XML (openems_dt()); f_lo None: f_top / csx.F_LO_RATIO."""
    f_lo = f_top / F_LO_RATIO if f_lo is None else f_lo
    if not (mcps > 0 and dt > 0 and 0 < f_lo < f_top and runs >= 0):
        raise FullwaveError(f"bad estimate inputs: {mcps} MC/s, dt {dt} s, f_lo {f_lo} Hz, f_top {f_top} Hz, "
                            f"{runs} runs")
    cells = mesh.cells
    steps = steps_for(f_lo, dt)
    seconds = runs * (cells * steps / (mcps * 1e6) + SETUPS_PER_RUN * SETUP_S_PER_CELL * cells)
    return Estimate(cells, steps, int(runs), seconds, float(mcps))


def estimate_for(exe: OpenEms, threads: int, m: FwModel, mesh: FwMesh, s: FwSettings, runs: int, *,
                 excite: int = 0, cancel: threading.Event | None = None) -> Estimate:
    """estimate() of `runs` excitations of the check `s` on (m, mesh) with `threads` threads: the speed of a
    calibration like it (debye_load(), calibration_block(), calibrate()), and openEMS's time step for the XML of port
    `excite`'s run (openems_dt(): one openEMS set-up, unless cached; the run of that excitation then reuses it)."""
    share, poles = debye_load(m, mesh, s.f_top, s.f_lo, s.debye)
    mcps = calibrate(exe, threads, debye_share=share, poles=poles, block=calibration_block(mesh))
    with tempfile.TemporaryDirectory(prefix="copperem-dt-") as tmp:
        xml = Path(tmp) / "sim.xml"
        _write_run_xml(xml, m, mesh, s, excite)
        dt = openems_dt(exe, xml, threads=threads, cancel=cancel)
    return estimate(mesh, s.f_top, runs, mcps, dt=dt, f_lo=s.f_lo)


# ---- the estimate of a check per preset (spec §6.7) ---------------------------------------------------------------

def pulse_length(f_top: float) -> float:
    """The length (s) of the check's Gaussian pulse (csx.write_xml: centred at f0 = f_top / 2, 20 dB down at f0 +- fc,
    fc = f_top / 2): a Gaussian exp(-((t - t0) / tau)^2) has a spectrum 20 dB down at fc when
    (pi fc tau)^2 = ln 10, and it is 3 tau from its start (78 dB down) to its peak at t0, as long again after it."""
    tau = math.sqrt(math.log(10.0)) / (math.pi * f_top / 2)
    return 6.0 * tau


def predict_ringdown(zb: Callable[[np.ndarray], np.ndarray], excite: int, r_t: float, f_top: float, *,
                     db: float | None = None) -> float | None:
    """The time (s) after which every port's voltage and current stay `db` (post.RINGDOWN_STOP_DB) below their peaks,
    predicted from the 2D model: zb(f) (F, P, P) the board's impedance matrix at the ports, the check's pulse
    (pulse_length) driven through r_t into port `excite`, every other port terminated in r_t, the port signals by
    inverse FFT. The window is PREDICT_T0_S (at least 16 pulse lengths), doubled until the ring-down is within its
    first half (no wrap-around), up to PREDICT_T_MAX_S; None if the ports still ring then."""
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
        end = 0.0
        for x in sig:
            env = np.abs(x).max(axis=0)
            loud = np.flatnonzero(env > env.max() * 10 ** (-db / 20))
            end = max(end, float(t[loud[-1] + 1]) if loud.size and loud[-1] + 1 < n else math.inf)
        if end <= span / 2:
            return end
        span *= 2
    return None


@dataclass(frozen=True)
class CheckEstimate:
    """estimate_check(): one preset's check, before it runs (spec §6.7)."""

    preset: str
    cells: int
    dt: float  # openEMS's time step, s
    steps: int  # per run: to the predicted ring-down and the stop's window, else the run's bound
    runs: int
    cached_runs: int  # of them, in the cache already (free)
    seconds: float  # wall time of the runs left, set-ups included
    f_lo: float  # Hz: the lowest frequency it is trusted at, within the time limit (post.f_lo_rule)
    fits: bool  # seconds within the time limit
    ringdown_s: float | None  # the predicted ring-down (predict_ringdown), None: none (the bound taken)
    capped: bool  # it does not fit: its runs will be stopped by the time limit, trusted above f_lo only
    mcells_per_s: float


def estimate_check(exe: OpenEms, threads: int, m: FwModel, mesh: FwMesh, s: FwSettings, mode: str, *, load: int = 0,
                   time_limit_s: float | None = TIME_LIMIT_S, cache: FwCache | None = None,
                   ringdown_s: float | None = None, cancel: threading.Event | None = None) -> CheckEstimate:
    """The estimate of a check of (m, mesh) with settings s (its preset m.preset): mode "quick" one run (port `load`
    excited), "full" one per port. Cells, openEMS's time step (openems_dt, one set-up unless cached), steps per run
    (to ringdown_s, predict_ringdown's, over 1 - post.RINGDOWN_WINDOW for the stop's window, at most the run's bound
    steps_for(s.f_lo, dt); the bound without a prediction or without the stop), the runs and how many of them are in
    `cache`, the wall time of the others at the calibrated speed (calibrate(), set-ups included), whether it fits
    time_limit_s, and the f_lo reachable within it: post.f_lo_rule of the runs' simulated time when they fit, else of
    the steps each run's share of the limit holds ("time_cap", capped)."""
    if mode not in ("quick", "full"):
        raise FullwaveError(f"unknown check mode {mode!r}: quick or full")
    excite = [load] if mode == "quick" else list(range(len(m.ports)))
    share_d, poles = debye_load(m, mesh, s.f_top, s.f_lo, s.debye)
    mcps = calibrate(exe, threads, debye_share=share_d, poles=poles, block=calibration_block(mesh))
    with tempfile.TemporaryDirectory(prefix="copperem-dt-") as tmp:
        xml = Path(tmp) / "sim.xml"
        _write_run_xml(xml, m, mesh, s, excite[0])
        dt = openems_dt(exe, xml, threads=threads, cancel=cancel)
    bound = steps_for(s.f_lo, dt)
    steps, ended = bound, "max_steps"
    if ringdown_s is not None and s.stop_db is not None:
        want = math.ceil(ringdown_s / (1 - RINGDOWN_WINDOW) / dt - 1e-9)
        if want < bound:
            steps, ended = max(1, want), "ringdown"
    cached = 0
    if cache is not None:
        key = FwCache.key(m, mesh, s.r_t, s.f_top, f_lo=s.f_lo, end_db=s.end_db, debye=s.debye, version=exe.version,
                          stop_db=s.stop_db)
        names = tuple(n for n, _, _ in m.ports)
        for k in excite:
            hit = cache.get(key, k)
            if hit is not None and hit.names == names and hit.ended != "time_cap":
                cached += 1
    cells = mesh.cells
    setup = _setup_s(mesh)
    per_run = cells * steps / (mcps * 1e6) + setup
    todo = len(excite) - cached
    seconds = todo * per_run
    fits = time_limit_s is None or seconds <= time_limit_s
    if fits:
        f_lo = f_lo_rule(steps * dt, ended, s.f_lo)
    else:
        share = time_limit_s / todo
        steps_cap = (share - setup) * mcps * 1e6 / cells
        f_lo = f_lo_rule(steps_cap * dt, "time_cap", s.f_lo) if steps_cap > 0 else math.inf
    return CheckEstimate(m.preset, cells, dt, steps, len(excite), cached, seconds, f_lo, fits, ringdown_s, not fits,
                         float(mcps))


def default_preset(estimates: dict[str, CheckEstimate], validated: Callable[[str], tuple[bool, str]] | None = None
                   ) -> str:
    """The preset a check defaults to (spec §6.7): the finest validated one (validated(name), by default
    plane.validated.fullwave_validated) whose estimate fits the time limit; else Fast (its estimate shows it over)."""
    if validated is None:
        from ..plane.validated import fullwave_validated as validated
    for name in reversed(PRESET_NAMES):
        e = estimates.get(name)
        if e is not None and e.fits and validated(name)[0]:
            return name
    return "fast"


# ---- one run ------------------------------------------------------------------------------------------------------

_PROGRESS = re.compile(r"Timestep:\s*(\d+)\s*\|\|\s*Speed:\s*([\d.eE+-]+)\s*MC/s\s*\(\s*([\d.eE+-]+)\s*s/TS\s*\)"
                       r"(?:\s*\|\|\s*Energy:\s*~\s*([\d.eE+-]+)\s*\(\s*-?\s*([\d.]+)\s*dB\))?")
_DT = re.compile(r"^(?:FDTD timestep is:|Timestep \(s\)\s*:)\s*([\d.eE+-]+)")
_MAX = re.compile(r"Max\. number of timesteps:\s*(\d+)")
_END = re.compile(r"end-criteria of .*? reached after (\d+) timesteps")
_DONE = re.compile(r"^Time for (\d+) iterations")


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


def openems_dt(exe: OpenEms, xml: Path, *, threads: int = 1, cancel: threading.Event | None = None) -> float:
    """openEMS's own time step (s) for the XML file `xml`, as openEMS prints it (6 digits): openEMS run on it with
    --no-simulation (set-up only) in the file's directory, once per executable and the file's SHA-256 (memory and
    cache_dir()/fullwave/timestep.json; module docstring). Raises FullwaveError(CANCELLED) on a cancel, or with
    openEMS's output when it prints no step."""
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

    cmd = [str(Path(exe.path)), str(xml), "--no-simulation", f"--numThreads={int(threads)}"]
    rc, out_tail, err_tail = _run_child(cmd, xml.parent, cancel if cancel is not None else threading.Event(), on_out)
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
    rung down (post.ringdown_now): ended "ringdown". With a deadline (time.monotonic()), it is stopped then: ended
    "time_cap". Either stop is openEMS's ABORT file in workdir (it ends gracefully, every probe whole); one that is
    still running ABORT_GRACE_S later is killed and the run fails. Writes post.RUN_FILE (time step, steps run, how the
    run ended, wall time, its share of a time limit `budget_s` and the Debye fit's band edge `f_fit`, as given) and
    returns workdir. Raises FullwaveError("cancelled") once `cancel` is set (the process group killed), or with
    openEMS's error output when it fails (module docstring)."""
    workdir = Path(workdir)
    xml = Path(xml).resolve()
    t0 = time.monotonic()
    state: dict = {"dt": None, "max": None, "ended": None, "steps": None, "speed": None}
    watch = {"next": t0 + WATCH_S, "stop": None, "at": None}

    def stop(why: str) -> None:
        watch["stop"], watch["at"] = why, time.monotonic()
        with contextlib.suppress(OSError):
            (workdir / ABORT_FILE).write_text(why, encoding="utf-8")

    def poll() -> None:
        now = time.monotonic()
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
            "seconds": time.monotonic() - t0, "mcells_per_s": state["speed"], "budget_s": budget_s, "f_fit": f_fit,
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
            shutil.rmtree(d, ignore_errors=True)


def _setup_s(mesh: FwMesh) -> float:
    """openEMS's set-ups of one run, s (estimate())."""
    return SETUPS_PER_RUN * SETUP_S_PER_CELL * mesh.cells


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
                    started: float | None = None) -> list[FwRun]:
    """Run (or take from `cache`) the excitation of each port index in `excite` (FwModel.ports order; the quick check
    one, the full check all), each with every port terminated in s.r_t: the FwRun per excitation, in `excite`'s order,
    every port named. Each run: its own work directory, the XML, openEMS's time step for it (openems_dt()), max_steps
    = steps_for(s.f_lo, dt) written into it, the run (stopped on its ring-down with s.stop_db), post.read_run and
    post.check_run, then the cache (module docstring). Within time_limit_s (s, TIME_LIMIT_S unless given; None: no
    limit, the person's explicit choice; counted from `started`, a time.monotonic(), by default now) each run gets
    the time left over the runs left (its share) and is stopped when that is up (ended "time_cap", trusted above
    post.f_lo_rule's conservative f_lo only); a time-capped record is reused only by a check whose share is no
    larger. When the time left cannot hold a run's set-up, FullwaveError names the time limit (the runs finished
    before stay in the cache). progress gets run_excitation's events with "run" (1-based), "runs", "excite" (the
    port's name), "eta_s" (to the runs' bound, at most the time left within the limit) and, with a limit,
    "budget_s", and {"run", "runs", "excite", "cached": True} for a cached one. A cancel or a failure leaves the runs
    finished before in the cache."""
    t_start = time.monotonic() if started is None else started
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
    for n, k in enumerate(excite, 1):
        info = {"run": n, "runs": runs, "excite": names[k]}
        share = deadline = None
        if time_limit_s is not None and k not in final:
            now = time.monotonic()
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
            if share < _setup_s(mesh):
                raise FullwaveError(f"the time limit of {time_limit_s:.0f} s is used up: {max(left, 0.0):.0f} s left "
                                    f"for {runs - n + 1} more runs, {share:.1f} s each, under one run's set-up "
                                    f"({_setup_s(mesh):.1f} s); the {n - 1} runs before are kept")
            deadline = now + share
        base.mkdir(parents=True, exist_ok=True)
        _prune_failed(base, k)
        work = Path(tempfile.mkdtemp(prefix=f"exc_{k}.", dir=base))
        left = runs - n

        def report(ev: dict, info=info, left=left, share=share) -> None:
            eta = None
            if ev.get("s_per_step") and ev.get("steps"):  # to the bound, which a stopped run never reaches ...
                eta = ev["s_per_step"] * ((ev["steps"] - ev["step"]) + left * ev["steps"])
                if time_limit_s is not None:  # ... nor the check its time limit
                    eta = min(eta, max(0.0, t_start + time_limit_s - time.monotonic()))
            progress({**info, **ev, "eta_s": eta, **({"budget_s": share} if share is not None else {})})

        try:
            xml = work / "sim.xml"
            _write_run_xml(xml, m, mesh, s, k)
            _set_max_steps(xml, steps_for(s.f_lo, openems_dt(exe, xml, threads=threads, cancel=cancel)))
            run_excitation(exe, xml, work, threads, report, cancel, stop_db=s.stop_db, ports=len(names),
                           deadline=deadline, budget_s=share, f_fit=s.f_lo)
            run = cut_at_ringdown(read_run(work, names, k), s.stop_db)
            run = replace(run, rung_down=check_run(run))
            cache.put(key, k, run.u, run.i, t=run.t, names=run.names, dt=run.dt, steps=run.steps, ended=run.ended,
                      rung_down=run.rung_down, f_fit=run.f_fit, budget_s=run.budget_s)
        except FullwaveError as e:
            if str(e) == CANCELLED:
                shutil.rmtree(work, ignore_errors=True)
                raise
            with contextlib.suppress(OSError):
                (work / FAILED_FILE).write_text(str(e), encoding="utf-8")
            raise FullwaveError(f"{e}\n(this run's files are kept in {work})") from None
        except BaseException:
            shutil.rmtree(work, ignore_errors=True)
            raise
        shutil.rmtree(work, ignore_errors=True)
        out.append(run)
    return out
