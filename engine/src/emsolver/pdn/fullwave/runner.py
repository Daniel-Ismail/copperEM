"""openEMS as a child process (spec §6.1, §6.4): the time step and the estimate before a run, a calibration of the
machine's speed, the runs themselves (progress, cancel, crash), and the per-excitation loop with its cache.

openEMS is GPLv3: it is only ever started as a separate process on an XML file this package writes (csx.py), and its
probe files are read back (post.py). Nothing of it is imported or linked.

Time step. openEMS's own rule, not the plain CFL formula (which is 1.2x off on the demo board): timestep() reproduces
Operator::CalcTimestep_Var3 ("Rennings_2", openEMS's default; openEMS v0.37.0, FDTD/operator.cpp) on the
equivalent-circuit capacitances and inductances of every edge (Operator::Calc_ECPos, AverageMatQuarterCell: each
edge's eps averaged over its four quarter cells by area, the dielectrics as csx.write_xml writes them, a Debye
material with its eps_inf), the neighbour shifts reflected at the domain's ends as openEMS's AdrOp does. It matches
the step openEMS prints to its 6 digits (tests: -m openems).

Steps and f_lo. A run is bounded by max_steps = steps_for(f_lo, dt): the simulated time F_LO_PER_T / f_lo the target
f_lo needs (post.f_lo, spec §6.5), and ends earlier if the field energy falls end_db (-50 dB) below its peak. The
estimate assumes the bound: it is the most a run takes (one that ends on its end criterion is shorter). openEMS's
energy is the sum of every edge's V^2 and I^2, so the coarse air cells dominate it; behind MUR walls it stalls (case 6:
-22 dB from 4 ns to the 18 ns measured, while the port voltages fell below -100 dB), so in practice a run ends on its
bound.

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
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from shapely import contains_xy

from ...constants import EPS0, MU0
from . import FullwaveError
from .cache import END_DB, FwCache
from .csx import F_LO_RATIO, materials, write_xml
from .geometry import FwModel
from .locate import OpenEms, cache_dir
from .mesh import FwMesh
from .post import F_LO_PER_T, RUN_FILE, FwRun, read_run

DEBYE_DEFAULT = "cavity"  # csx.write_xml's debye for a run: only the cavities' dielectrics (module docstring)
R_T_RANGE = (0.1, 1.0)  # default_r_t's clamp, ohm (spec §6.2: "0.1-1 ohm")
SETUP_S_PER_CELL = 4.5e-6  # openEMS's set-up (operator, extensions) per cell: 16.6-18.2 s for the demo's 4.1 M cells
STDERR_TAIL = 20
CANCEL_WAIT_S = 2.0
CALIBRATION_CELLS = (64, 64, 64)  # lines of calibrate()'s block when it is given none (262,144 cells)
CALIBRATION_MAX_CELLS = 600_000  # calibration_block(): at most this many cells (a few seconds of openEMS)
CALIBRATION_STEPS = 200
_CHUNK_NODES = 1_000_000  # timestep(): nodes per slab of the mesh at a time (memory)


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


# ---- openEMS's time step ------------------------------------------------------------------------------------------

def _slabs(m: FwModel, mesh: FwMesh, f_top: float, f_lo: float | None, debye: str
           ) -> list[tuple[float, float, float, int]]:
    """(z0, z1, eps for the main update, Debye poles) of each stack slab, z snapped to the mesh as the writer does."""
    z = np.asarray(mesh.z)

    def snap(v):
        return float(z[int(np.argmin(np.abs(z - v)))])

    return [(snap(z0), snap(z1), fit[0] if fit is not None else eps_r, len(fit[1]) if fit is not None else 0)
            for _, z0, z1, eps_r, fit in materials(m, f_top, f_lo, debye)]


def _deltas(v: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(primary, dual, raw) edge lengths per line as openEMS's GetDiscDelta / GetRawDiscDelta have them: primary[i] =
    v[i+1] - v[i] (the last line repeats the one before), dual[i] the distance of the dual lines around line i (the
    first line: its primary cell; the last: the one before), raw[i + 1] = v[i+1] - v[i] for i in -1..n-1 (the raw
    delta before the first and after the last line is the first / last cell, negated)."""
    d = np.diff(v)
    primary = np.append(d, d[-1])
    dual = np.concatenate(([d[0]], (d[:-1] + d[1:]) / 2, [d[-1]]))
    raw = np.concatenate(([-d[0]], d, [-d[-1]]))
    return primary, dual, raw


def timestep(m: FwModel, mesh: FwMesh, *, f_top: float, f_lo: float | None = None, debye: str = "all") -> float:
    """The time step (s) openEMS takes for csx.write_xml(m, mesh, ..., f_top, f_lo=f_lo, debye=debye) (module
    docstring): Operator::CalcTimestep_Var3 on its equivalent circuit."""
    lines = [np.asarray(v, dtype=float) for v in (mesh.x, mesh.y, mesh.z)]
    n_lines = [len(v) for v in lines]
    if min(n_lines) < 2:
        raise FullwaveError("a mesh needs at least two lines on every axis")
    prim, dual, raw = zip(*(_deltas(v) for v in lines))
    slabs = _slabs(m, mesh, f_top, f_lo, debye)
    outline = m.outline

    def eps_at(c: list[np.ndarray]) -> np.ndarray:
        """eps_r at the points of the grid c[0] x c[1] x c[2] (1-D coordinate arrays)."""
        ez = np.ones(len(c[2]))
        for z0, z1, eps, _ in slabs:
            ez[(c[2] >= z0) & (c[2] <= z1)] = eps
        if outline.is_empty or np.all(ez == 1.0):
            return np.ones((len(c[0]), len(c[1]), len(c[2])))
        inside = contains_xy(outline, c[0][:, None], c[1][None, :])
        return np.where(inside[:, :, None], ez[None, None, :], 1.0)

    def ax(a: np.ndarray, k: int) -> np.ndarray:
        shape = [1, 1, 1]
        shape[k] = -1
        return a.reshape(shape)

    def ec(lo: int, hi: int) -> tuple[list[np.ndarray], list[np.ndarray]]:
        """C[n], L[n] (float32, as openEMS stores them) of the nodes with x index in [lo, hi)."""
        idx = [np.arange(lo, hi), np.arange(n_lines[1]), np.arange(n_lines[2])]
        cs, ls = [], []
        for n in range(3):
            p, pp = (n + 1) % 3, (n + 2) % 3
            acc = area = 0.0
            for a in (0, -1):
                for b in (0, -1):
                    c = [None, None, None]
                    c[n] = lines[n][idx[n]] + raw[n][idx[n] + 1] * 0.5
                    c[p] = lines[p][idx[p]] + (raw[p][idx[p] + 1] * 0.25 if a == 0 else -raw[p][idx[p]] * 0.25)
                    c[pp] = lines[pp][idx[pp]] + (raw[pp][idx[pp] + 1] * 0.25 if b == 0 else -raw[pp][idx[pp]] * 0.25)
                    wp = np.where(idx[p] + a >= 0, prim[p][np.maximum(idx[p] + a, 0)], 0.0)
                    wpp = np.where(idx[pp] + b >= 0, prim[pp][np.maximum(idx[pp] + b, 0)], 0.0)
                    w = ax(wp, p) * ax(wpp, pp)
                    acc = acc + eps_at(c) * w
                    area = area + w
            eps = acc / area
            cs.append((EPS0 * eps * ax(dual[p][idx[p]], p) * ax(dual[pp][idx[pp]], pp)
                       / ax(prim[n][idx[n]], n)).astype(np.float32).astype(float))
            ell = MU0 * ax(prim[p][idx[p]], p) * ax(prim[pp][idx[pp]], pp) / ax(dual[n][idx[n]], n)
            ls.append(np.broadcast_to(ell, (hi - lo, n_lines[1], n_lines[2])).astype(np.float32).astype(float))
        return cs, ls

    def sh(a: np.ndarray, k: int, s: int) -> np.ndarray:
        """a at position + s along k, the index clamped to the ends: at the domain's ends that is openEMS's
        reflection onto the end cell (AdrOp::SetReflection2Cell: -1 -> 0, n -> n - 1); at a slab's ends along x it
        only touches the halo lines, which are dropped."""
        return np.take(a, np.clip(np.arange(a.shape[k]) + s, 0, a.shape[k] - 1), axis=k)

    per_x = n_lines[1] * n_lines[2]
    chunk = max(1, _CHUNK_NODES // per_x)
    dt = math.inf
    for x0 in range(0, n_lines[0], chunk):
        x1 = min(n_lines[0], x0 + chunk)
        lo, hi = max(0, x0 - 1), min(n_lines[0], x1 + 1)  # a halo of one line on each side
        cs, ls = ec(lo, hi)
        for n in range(3):
            p, pp = (n + 1) % 3, (n + 2) % 3
            c = cs[n]
            w = 1 / (ls[pp] * sh(c, p, 1)) + 1 / (ls[pp] * c)
            w += 1 / (ls[p] * sh(c, pp, 1)) + 1 / (ls[p] * c)
            lm = sh(ls[pp], p, -1)  # Shift(nP, -1)
            w += 1 / (lm * c) + 1 / (lm * sh(c, p, -1))
            lmm = sh(sh(ls[p], p, -1), pp, -1)  # Shift(nPP, -1) on top of Shift(nP, -1): openEMS keeps both
            cm = sh(c, p, -1)
            w += 1 / (lmm * cm) + 1 / (lmm * sh(cm, pp, -1))
            for cp, cpp in ((cs[p], cs[pp]), (sh(cs[p], n, 1), sh(cs[pp], n, 1))):
                t = np.stack([1 / (ls[pp] * cp), 1 / (sh(ls[pp], p, -1) * cp), 1 / (ls[p] * cpp),
                              1 / (sh(ls[p], pp, -1) * cpp)])
                w += t.sum(axis=0) - 2 * t.min(axis=0)
            inner = w[x0 - lo: x0 - lo + (x1 - x0)]
            dt = min(dt, float(np.min(2 / np.sqrt(inner))))
    return dt


def debye_load(m: FwModel, mesh: FwMesh, f_top: float, f_lo: float | None, debye: str) -> tuple[float, int]:
    """(share of the mesh's nodes in a Debye material, the most poles of one): what openEMS's single-threaded Debye
    update has to do, for calibrate()."""
    z = np.asarray(mesh.z)
    slabs = [(z0, z1, poles) for z0, z1, _, poles in _slabs(m, mesh, f_top, f_lo, debye) if poles]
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

_CAL: dict[str, float] = {}
_CAL_LOCK = threading.Lock()


def _cal_key(exe: OpenEms, threads: int, share: float, poles: int, block: tuple[int, int, int]) -> str:
    try:
        st = Path(exe.path).stat()
        stamp = f"{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        stamp = "?"
    nx, ny, nz = block
    return f"{Path(exe.path).resolve()}|{exe.version}|{stamp}|{int(threads)}|{share:.2f}|{int(poles)}|{nx}x{ny}x{nz}"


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
    with _CAL_LOCK:
        if key in _CAL:
            return _CAL[key]
        try:
            disk = json.loads(_cal_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            disk = {}
        if isinstance(disk, dict) and isinstance(disk.get(key), (int, float)) and disk[key] > 0:
            _CAL[key] = float(disk[key])
            return _CAL[key]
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
    with _CAL_LOCK:
        _CAL[key] = speed
        try:
            disk = json.loads(_cal_file().read_text(encoding="utf-8"))
            disk = disk if isinstance(disk, dict) else {}
        except (OSError, ValueError):
            disk = {}
        disk[key] = speed
        with contextlib.suppress(OSError):
            _cal_file().parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix="calibration.", suffix=".tmp", dir=_cal_file().parent)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(disk, fh, indent=1)
            os.replace(tmp_name, _cal_file())
    return speed


def estimate(mesh: FwMesh, f_top: float, runs: int, mcps: float, *, dt: float, f_lo: float | None = None
             ) -> Estimate:
    """Cells, time steps per run (steps_for(f_lo, dt): the run's bound), runs and wall time (s) at mcps MC/s
    (calibrate()), with openEMS's set-up per run (SETUP_S_PER_CELL). dt: timestep() of the run's XML; f_lo None:
    f_top / csx.F_LO_RATIO."""
    f_lo = f_top / F_LO_RATIO if f_lo is None else f_lo
    if not (mcps > 0 and dt > 0 and 0 < f_lo < f_top and runs >= 0):
        raise FullwaveError(f"bad estimate inputs: {mcps} MC/s, dt {dt} s, f_lo {f_lo} Hz, f_top {f_top} Hz, "
                            f"{runs} runs")
    cells = mesh.cells
    steps = steps_for(f_lo, dt)
    seconds = runs * (cells * steps / (mcps * 1e6) + SETUP_S_PER_CELL * cells)
    return Estimate(cells, steps, int(runs), seconds, float(mcps))


def estimate_for(exe: OpenEms, threads: int, m: FwModel, mesh: FwMesh, s: FwSettings, runs: int) -> Estimate:
    """estimate() of `runs` excitations of the check `s` on (m, mesh) with `threads` threads: openEMS's time step for
    its XML (timestep()), the speed of a calibration like it (debye_load(), calibration_block(), calibrate())."""
    share, poles = debye_load(m, mesh, s.f_top, s.f_lo, s.debye)
    mcps = calibrate(exe, threads, debye_share=share, poles=poles, block=calibration_block(mesh))
    dt = timestep(m, mesh, f_top=s.f_top, f_lo=s.f_lo, debye=s.debye)
    return estimate(mesh, s.f_top, runs, mcps, dt=dt, f_lo=s.f_lo)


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


def run_excitation(exe: OpenEms, xml: Path, workdir: Path, threads: int, progress: Callable[[dict], None],
                   cancel: threading.Event) -> Path:
    """Run openEMS on `xml` in `workdir` (where it writes its probe files) with `threads` threads. progress gets
    {"step", "steps", "mcells_per_s", "s_per_step", "energy_db"} at openEMS's progress lines (about every 4 s).
    Writes post.RUN_FILE (time step, steps run, how the run ended, wall time) and returns workdir. Raises
    FullwaveError("cancelled") once `cancel` is set (the process group killed), or with openEMS's error output when it
    fails (module docstring)."""
    workdir = Path(workdir)
    xml = Path(xml).resolve()
    t0 = time.monotonic()
    try:
        proc = _popen([str(Path(exe.path)), str(xml), f"--numThreads={int(threads)}"], workdir)
    except OSError as e:
        raise FullwaveError(f"cannot start openEMS ({exe.path}): {e.strerror or e}") from None
    state: dict = {"dt": None, "max": None, "ended": None, "steps": None, "speed": None}
    out_tail: collections.deque[str] = collections.deque(maxlen=STDERR_TAIL)
    err_tail: collections.deque[str] = collections.deque(maxlen=STDERR_TAIL)

    def read_out() -> None:
        for raw in proc.stdout:
            line = raw.rstrip("\n")
            out_tail.append(line)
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

    def read_err() -> None:
        for raw in proc.stderr:
            line = raw.rstrip("\n")
            err_tail.append(line)
            if "Max. number of timesteps was reached" in line:
                state["ended"] = "max_steps"

    readers = [threading.Thread(target=read_out, daemon=True), threading.Thread(target=read_err, daemon=True)]
    for r in readers:
        r.start()
    try:
        while proc.poll() is None:
            if cancel.wait(0.05):
                _kill_group(proc)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(CANCEL_WAIT_S)
                raise FullwaveError("cancelled")
    except BaseException:
        if proc.poll() is None:
            _kill_group(proc)
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(CANCEL_WAIT_S)
        raise
    finally:
        for r in readers:
            r.join(timeout=1.0)
    rc = proc.returncode
    if rc != 0:
        why = f"exit code {rc}" if rc > 0 else f"killed by signal {-rc}"
        tail = list(err_tail) or list(out_tail)
        raise FullwaveError(f"openEMS failed ({why}); its last {len(tail)} lines of "
                            f"{'error ' if err_tail else ''}output:\n" + "\n".join(tail))
    if state["dt"] is None:
        raise FullwaveError("openEMS finished without printing its time step:\n" + "\n".join(out_tail))
    steps = state["steps"] if state["steps"] is not None else state["max"]
    ended = state["ended"] or ("max_steps" if steps is not None and steps == state["max"] else "end_db")
    info = {"dt": state["dt"], "steps": steps, "ended": ended, "max_steps": state["max"],
            "seconds": time.monotonic() - t0, "mcells_per_s": state["speed"]}
    if not (workdir / "port_ut_0").is_file():  # a clear error here, not a missing file later
        raise FullwaveError(f"openEMS finished without writing its probe files (port_ut_0) in {workdir}")
    (workdir / RUN_FILE).write_text(json.dumps(info, indent=1), encoding="utf-8")
    return workdir


# ---- the excitations of one check ---------------------------------------------------------------------------------

def run_excitations(exe: OpenEms, m: FwModel, mesh: FwMesh, s: FwSettings, excite: list[int], *, cache: FwCache,
                    threads: int, progress: Callable[[dict], None], cancel: threading.Event,
                    workroot: Path | None = None) -> list[FwRun]:
    """Run (or take from `cache`) the excitation of each port index in `excite` (FwModel.ports order; the quick check
    one, the full check all), each with every port terminated in s.r_t: the FwRun per excitation, in `excite`'s order,
    every port named. progress gets run_excitation's events with "run" (1-based), "runs", "excite" (the port's name)
    and "eta_s", and {"run", "runs", "excite", "cached": True} for a cached one. A cancel or a failure leaves the
    runs finished before in the cache (module docstring)."""
    names = [name for name, _, _ in m.ports]
    for k in excite:
        if not 0 <= k < len(names):
            raise FullwaveError(f"cannot excite port {k}: the model has {len(names)} ports")
    key = FwCache.key(m, mesh, s.r_t, s.f_top, f_lo=s.f_lo, end_db=s.end_db, debye=s.debye, version=exe.version)
    dt = timestep(m, mesh, f_top=s.f_top, f_lo=s.f_lo, debye=s.debye)
    max_steps = steps_for(s.f_lo, dt)
    root = Path(workroot) if workroot is not None else cache.root / "work"
    out: list[FwRun] = []
    runs = len(excite)
    for n, k in enumerate(excite, 1):
        base = {"run": n, "runs": runs, "excite": names[k]}
        hit = cache.get(key, k)
        if hit is not None and hit.names == tuple(names):
            out.append(hit)
            with contextlib.suppress(Exception):
                progress({**base, "cached": True})
            continue
        if cancel.is_set():
            raise FullwaveError("cancelled")
        work = root / key[:16] / f"exc_{k}"
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        write_xml(work / "sim.xml", m, mesh, k, s.r_t, s.f_top, s.end_db, max_steps=max_steps, f_lo=s.f_lo,
                  debye=s.debye)
        left = runs - n

        def report(ev: dict, base=base, left=left) -> None:
            eta = None
            if ev.get("s_per_step") and ev.get("steps"):
                eta = ev["s_per_step"] * ((ev["steps"] - ev["step"]) + left * ev["steps"])
            progress({**base, **ev, "eta_s": eta})

        run_excitation(exe, work / "sim.xml", work, threads, report, cancel)
        run = read_run(work, names, k)
        cache.put(key, k, run.u, run.i, t=run.t, names=run.names, dt=run.dt, steps=run.steps, ended=run.ended)
        out.append(run)
        shutil.rmtree(work, ignore_errors=True)
    return out
