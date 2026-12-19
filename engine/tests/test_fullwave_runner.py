"""openEMS as a child process (spec §6.1, §6.4): calibration, estimate, progress, cancel, crash, and the
per-excitation loop with its cache. A fake executable stands in for openEMS here; the openems-marked tests run the
real one (EMSOLVER_OPENEMS)."""

from __future__ import annotations

import math
import os
import re
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest
from test_fullwave_csx import _one_port_case
from test_fullwave_geometry import _board, _model

from emsolver.pdn.fullwave import FullwaveError
from emsolver.pdn.fullwave.cache import FwCache
from emsolver.pdn.fullwave.locate import OpenEms, locate_openems
from emsolver.pdn.fullwave.mesh import FwMesh, build_mesh
from emsolver.pdn.fullwave.post import read_run
from emsolver.pdn.fullwave.runner import (CALIBRATION_MAX_CELLS, FwSettings, _calibration_xml, calibrate,
                                          calibration_block, debye_load, estimate, estimate_for, run_excitation,
                                          run_excitations, steps_for, timestep)

F_TOP = 1e9

# A stand-in for openEMS: prints what openEMS prints (the lines the runner reads), writes every port's probe files,
# and behaves as FAKE_OEMS says: "ok", "slow:<k>" (port k's excitation runs until killed, with a grandchild in its
# process group, both pids written to pids.txt), "crash" (30 numbered lines to stderr, exit 1), "noprobes" (exit 0
# without probe files). Every start appends the excited port to FAKE_OEMS_LOG.
FAKE = r'''#!{python}
import os, re, subprocess, sys, time
xml = open(sys.argv[1]).read()
excite = int(re.search(r'Name="port_excite_(\d+)"', xml).group(1)) if "port_excite_" in xml else -1
ports = sorted({{int(k) for k in re.findall(r'Name="port_ut_(\d+)"', xml)}})
steps = int(re.search(r'NumberOfTimesteps="(\d+)"', xml).group(1))
mode = os.environ.get("FAKE_OEMS", "ok")
with open(os.environ["FAKE_OEMS_LOG"], "a") as fh:
    fh.write(f"{{excite}}\n")
print(" ----------------------------------------------------------------------")
print(" | openEMS 64bit -- version v0.37.0")
print("FDTD timestep is: 5e-14 s; Nyquist rate: 11104 timesteps @1.00005e+09 Hz")
print(f"Max. number of timesteps: {{steps}} ( --> 3.2 * Excitation signal length)", flush=True)
if mode == "crash":
    for k in range(1, 31):
        print(f"stderr line {{k}}", file=sys.stderr)
    sys.exit(1)
print("Running FDTD engine... this may take a while... grab a cup of coffee?!?", flush=True)
if mode == f"slow:{{excite}}":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with open("pids.txt", "w") as fh:
        fh.write(f"{{os.getpid()}} {{child.pid}}\n")
    for k in range(600):
        print(f"[@{{k}}s] Timestep:        {{k * 10}} || Speed:   50.0 MC/s (1.0e-03 s/TS) || Energy: ~1.00e-15 (- 3.00dB)",
              flush=True)
        time.sleep(0.1)
print(f"[@       4s] Timestep:          {{steps // 2}} || Speed:   55.5 MC/s (1.0e-03 s/TS) || Energy: ~1.00e-20 (-20.00dB)",
      flush=True)
if mode != "noprobes":
    n = 200
    for p in ports:
        for kind, off in (("ut", 0.0), ("it", 0.5)):
            with open(f"port_{{kind}}_{{p}}", "w") as fh:
                fh.write(f"% time-domain {{kind}}\n% t/s\tx\n")
                for s in range(n):
                    t = (s * 20 + off) * 5e-14
                    x = (1.0 + p + 10 * excite) * 0.97 ** s
                    fh.write(f"{{t!r}}\t{{x!r}}\n")
print(f"RunFDTD: end-criteria of -50dB reached after {{steps // 2}} timesteps (-50.02dB)")
print(f"Time for {{steps // 2}} iterations with 1000.00 cells : 0.5 sec")
print("Speed: 47.25 MCells/s ")
'''


@pytest.fixture
def fake(tmp_path, monkeypatch):
    path = tmp_path / "bin" / "openEMS"
    path.parent.mkdir()
    path.write_text(FAKE.format(python=sys.executable))
    path.chmod(0o755)
    log = tmp_path / "starts.log"
    log.write_text("")
    monkeypatch.setenv("FAKE_OEMS_LOG", str(log))
    monkeypatch.setenv("FAKE_OEMS", "ok")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "xdg"))
    return OpenEms(path=path, version="v0.37.0"), log


def _starts(log: Path) -> list[int]:
    return [int(v) for v in log.read_text().split()]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # a zombie (killed, not yet reaped by its parent) is dead
        return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
    except OSError:
        return True


def test_estimate_scales_with_cells_and_steps():
    """seconds = runs x (cells x steps / MC/s + setup), steps the simulated time 5 / f_lo over openEMS's time step:
    twice the cells, twice the time; half f_lo (or half the time step), twice the steps and about twice the time;
    three runs, three times; twice the speed, half the stepping time."""
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    dt = 5e-14
    base = estimate(mesh, F_TOP, 1, 50.0, dt=dt, f_lo=20e6)
    assert base.cells == mesh.cells and base.runs == 1 and base.mcells_per_s == 50.0
    assert base.steps == steps_for(20e6, dt) == math.ceil(5 / 20e6 / dt)
    assert base.seconds > mesh.cells * base.steps / 50e6
    double = FwMesh(np.concatenate([mesh.x, mesh.x[-1] + np.cumsum(np.diff(mesh.x))]), mesh.y, mesh.z)
    assert double.cells == mesh.cells * (2 * len(mesh.x) - 1) // len(mesh.x)
    e2 = estimate(double, F_TOP, 1, 50.0, dt=dt, f_lo=20e6)
    assert e2.seconds / base.seconds == pytest.approx(double.cells / mesh.cells, rel=1e-9)
    e3 = estimate(mesh, F_TOP, 1, 50.0, dt=dt, f_lo=10e6)
    assert e3.steps == 2 * base.steps and e3.seconds / base.seconds == pytest.approx(2, rel=1e-3)
    assert estimate(mesh, F_TOP, 1, 50.0, dt=dt / 2, f_lo=20e6).steps == 2 * base.steps
    assert estimate(mesh, F_TOP, 3, 50.0, dt=dt, f_lo=20e6).seconds == pytest.approx(3 * base.seconds)
    fast = estimate(mesh, F_TOP, 1, 100.0, dt=dt, f_lo=20e6)
    setup = base.seconds - mesh.cells * base.steps / 50e6
    assert fast.seconds == pytest.approx(setup + mesh.cells * base.steps / 100e6)


def test_timestep_is_openems_rule():
    """timestep() is openEMS's own (CalcTimestep_Var3, 'Rennings_2', on the dielectrics' quarter-cell averaged eps):
    on a vacuum mesh of uniform cubes of side h it is the 3-D CFL step h / (c sqrt 3), and a dielectric never
    shortens it."""
    from emsolver.constants import C0
    from emsolver.pdn.fullwave.geometry import FwModel

    h = 0.1e-3
    lines = np.arange(12) * h
    empty = FwModel([], [], [], [], [], None, [])
    assert timestep(empty, FwMesh(lines, lines, lines), f_top=F_TOP) == pytest.approx(h / (C0 * math.sqrt(3)),
                                                                                    rel=1e-6)
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    vac = timestep(FwModel([], [], [], [], [], None, []), mesh, f_top=F_TOP)
    assert timestep(m, mesh, f_top=F_TOP) >= vac


def test_progress_and_run_record(fake, tmp_path):
    """run_excitation passes openEMS's progress (time step, the run's bound, speed, energy) to the callback, writes
    run.json (time step, steps run, how it ended) beside the probe files, and read_run gives every port's signals
    by name."""
    exe, _log = fake
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    work = tmp_path / "w"
    work.mkdir()
    from emsolver.pdn.fullwave.csx import write_xml

    write_xml(work / "sim.xml", m, mesh, 1, 0.5, F_TOP, max_steps=4000)
    events = []
    out = run_excitation(exe, work / "sim.xml", work, 2, events.append, threading.Event())
    assert out == work
    steps = [e for e in events if "step" in e]
    assert steps and steps[-1]["step"] == 2000 and steps[-1]["steps"] == 4000
    assert steps[-1]["energy_db"] == pytest.approx(-20.0) and steps[-1]["mcells_per_s"] == pytest.approx(55.5)
    run = read_run(work, [name for name, _, _ in m.ports], 1)
    assert run.names == ("C1", "U1", "U2") and run.excite_name == "U1"
    assert run.dt == 5e-14 and run.steps == 2000 and run.ended == "end_db"
    assert run.u.shape == run.i.shape == (3, 200) and run.t.shape == (200,)


def test_crash_reports_stderr_tail(fake, tmp_path, monkeypatch):
    """openEMS exiting non-zero is a FullwaveError holding the last 20 lines of its error output; exiting 0 without
    its probe files is one too."""
    exe, _ = fake
    work = tmp_path / "w"
    work.mkdir()
    m, _ = _model(_board())
    from emsolver.pdn.fullwave.csx import write_xml

    write_xml(work / "sim.xml", m, build_mesh(m, F_TOP), 0, 0.5, F_TOP, max_steps=100)
    monkeypatch.setenv("FAKE_OEMS", "crash")
    with pytest.raises(FullwaveError) as err:
        run_excitation(exe, work / "sim.xml", work, 1, lambda e: None, threading.Event())
    text = str(err.value)
    assert "exit code 1" in text
    assert all(f"stderr line {k}\n" in text + "\n" for k in range(11, 31))
    assert "stderr line 10\n" not in text + "\n"
    monkeypatch.setenv("FAKE_OEMS", "noprobes")
    with pytest.raises(FullwaveError, match="port_ut_0"):
        run_excitation(exe, work / "sim.xml", work, 1, lambda e: None, threading.Event())


def test_cancel_keeps_finished_runs(fake, tmp_path, monkeypatch):
    """A full check (3 excitations) cancelled during run 2: openEMS's whole process group (a grandchild too) is gone
    within 2 s, the error is "cancelled", run 1 is in the cache and run 2 is not. Run again, it resumes: run 1 is not
    repeated."""
    exe, log = fake
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    s = FwSettings(r_t=0.5, f_top=F_TOP, f_lo=F_TOP / 100)
    cache = FwCache()
    key = FwCache.key(m, mesh, s.r_t, s.f_top, f_lo=s.f_lo, debye=s.debye, end_db=s.end_db, version=exe.version)
    monkeypatch.setenv("FAKE_OEMS", "slow:1")
    cancel = threading.Event()
    cancelled_at = []

    def progress(e):
        if e.get("run") == 2 and "step" in e and not cancel.is_set():  # run 2 is stepping
            cancelled_at.append(time.monotonic())
            cancel.set()

    t0 = time.monotonic()
    with pytest.raises(FullwaveError) as err:
        run_excitations(exe, m, mesh, s, [0, 1, 2], cache=cache, threads=1, progress=progress, cancel=cancel,
                        workroot=tmp_path / "runs")
    assert str(err.value) == "cancelled"
    pids = [int(v) for v in next((tmp_path / "runs").rglob("pids.txt")).read_text().split()]
    assert time.monotonic() - t0 < 30
    deadline = cancelled_at[0] + 2.0
    while any(_alive(p) for p in pids) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not any(_alive(p) for p in pids), "openEMS or its child outlived the cancel by 2 s"
    assert cache.get(key, 0) is not None and cache.get(key, 1) is None and cache.get(key, 2) is None
    assert _starts(log) == [0, 1]

    monkeypatch.setenv("FAKE_OEMS", "ok")
    runs = run_excitations(exe, m, mesh, s, [0, 1, 2], cache=cache, threads=1, progress=lambda e: None,
                           cancel=threading.Event(), workroot=tmp_path / "runs")
    assert _starts(log) == [0, 1, 1, 2]
    assert [r.excite_name for r in runs] == ["C1", "U1", "U2"]
    assert all(r.names == ("C1", "U1", "U2") for r in runs)


def test_calibrate_cached(fake):
    """calibrate runs a short block once per (executable, threads, Debye load) and reads openEMS's own speed; a second
    call is served from the cache (memory and disk)."""
    exe, log = fake
    assert calibrate(exe, 2) == pytest.approx(47.25)
    n = len(_starts(log))
    assert calibrate(exe, 2) == pytest.approx(47.25)
    assert len(_starts(log)) == n
    assert calibrate(exe, 2, debye_share=0.2, poles=7) == pytest.approx(47.25)
    assert len(_starts(log)) == n + 1
    assert calibrate(exe, 2, debye_share=0.2, poles=7, block=(40, 30, 20)) == pytest.approx(47.25)
    assert len(_starts(log)) == n + 2


def test_calibration_block_like_the_run(tmp_path):
    """The calibration block is shaped like the run's mesh (its z lines, its x and y lines scaled down to about
    CALIBRATION_MAX_CELLS) and has the run's MUR walls (openEMS's MUR update costs as much as a third of a small run)
    and its share of Debye cells."""
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    nx, ny, nz = calibration_block(mesh)
    assert nz == len(mesh.z)
    assert nx * ny * nz <= CALIBRATION_MAX_CELLS * 1.05 or (nx, ny) == (len(mesh.x), len(mesh.y))
    assert nx / ny == pytest.approx(len(mesh.x) / len(mesh.y), rel=0.1)
    big = FwMesh(np.linspace(0, 0.1, 400), np.linspace(0, 0.05, 200), np.linspace(0, 0.01, 50))
    bx, by, bz = calibration_block(big)
    assert bz == 50 and bx * by * bz == pytest.approx(CALIBRATION_MAX_CELLS, rel=0.05) and bx / by == pytest.approx(2, rel=0.05)
    path = tmp_path / "cal.xml"
    _calibration_xml(path, (40, 30, 20), 0.25, 3)
    root = ET.parse(path).getroot()
    bc = root.find("FDTD/BoundaryCond").attrib
    assert set(bc.values()) == {"MUR"} and len(bc) == 6
    grid = root.find("ContinuousStructure/RectilinearGrid")
    assert [len(grid.find(t).text.split(",")) for t in ("XLines", "YLines", "ZLines")] == [40, 30, 20]
    deb = root.find("ContinuousStructure/Properties/DebyeMaterial")
    assert len([k for k in deb.find("Property").attrib if k.startswith("EpsilonDelta_")]) == 3
    z_top = float(deb.find("Primitives/Box/P2").get("Z"))
    assert z_top == pytest.approx((5 - 1) * 0.1)  # 0.25 x 20 lines


def test_estimate_for_the_check(fake, monkeypatch):
    """estimate_for: the check's runs at openEMS's time step for its XML and the calibrated speed of a block like it."""
    exe, _log = fake
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    s = FwSettings(r_t=0.5, f_top=F_TOP, f_lo=F_TOP / 20)
    seen = []
    monkeypatch.setattr("emsolver.pdn.fullwave.runner.calibrate",
                        lambda exe, threads, **kw: seen.append((threads, kw)) or 47.25)
    e = estimate_for(exe, 3, m, mesh, s, runs=2)
    dt = timestep(m, mesh, f_top=s.f_top, f_lo=s.f_lo, debye=s.debye)
    assert e == estimate(mesh, F_TOP, 2, 47.25, dt=dt, f_lo=s.f_lo)
    share, poles = debye_load(m, mesh, s.f_top, s.f_lo, s.debye)
    assert seen == [(3, {"debye_share": share, "poles": poles, "block": calibration_block(mesh)})]


def test_debye_load():
    """The share of cells openEMS gives the Debye update (its single-threaded extension) and the pole count, for
    each variant: every dielectric's cells, or the cavities' only."""
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    share_all, poles = debye_load(m, mesh, F_TOP, F_TOP / 100, "all")
    share_cav, poles_cav = debye_load(m, mesh, F_TOP, F_TOP / 100, "cavity")
    assert 0 < share_cav < share_all < 1 and poles == poles_cav >= 4


# ---- the real executable ----------------------------------------------------------------------------------------

def _real():
    found = locate_openems()
    if found is None:
        pytest.skip("no openEMS: set EMSOLVER_OPENEMS or put openEMS on PATH (tools/openems/build.sh)")
    return found


@pytest.mark.openems
@pytest.mark.parametrize("debye", ["all", "cavity"])
def test_timestep_matches_openems(tmp_path, debye):
    """timestep() equals the time step openEMS prints for the XML write_xml writes (it decides the steps of the
    estimate): run with --no-simulation (set-up only)."""
    exe = _real()
    m, _ = _model(_board())
    mesh = build_mesh(m, 3e9)
    from emsolver.pdn.fullwave.csx import write_xml

    write_xml(tmp_path / "sim.xml", m, mesh, 0, 0.5, 3e9, f_lo=3e7, debye=debye)
    run = subprocess.run([str(exe.path.resolve()), "sim.xml", "--no-simulation"], cwd=tmp_path, capture_output=True,
                         text=True, errors="replace", timeout=300, stdin=subprocess.DEVNULL, check=False)
    got = re.search(r"FDTD timestep is:\s*(\S+)", run.stdout)  # 6 digits
    assert got, run.stdout[-3000:]
    assert timestep(m, mesh, f_top=3e9, f_lo=3e7, debye=debye) == pytest.approx(float(got.group(1)), rel=2e-5)


@pytest.mark.openems
def test_openems_one_port_through_the_runner(tmp_path, monkeypatch):
    """The real openEMS through run_excitations: the run is cached under its key, the port's signals come back by
    name, Z = U / I has the one-port case's physics (capacitive at 2 GHz, inductive at 4.5 GHz), and the run's
    record says how it ended."""
    exe = _real()
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "xdg"))
    m, mesh = _one_port_case(tmp_path)
    s = FwSettings(r_t=1.0, f_top=5e9, f_lo=1e9, end_db=-20.0)
    events = []
    (run,) = run_excitations(exe, m, mesh, s, [0], cache=FwCache(), threads=4, progress=events.append,
                             cancel=threading.Event(), workroot=tmp_path / "runs")
    assert run.names == ("U1",) and run.excite_name == "U1"
    assert run.ended in ("end_db", "max_steps") and run.steps <= steps_for(s.f_lo, run.dt)
    assert run.dt == pytest.approx(timestep(m, mesh, f_top=s.f_top, f_lo=s.f_lo, debye=s.debye), rel=2e-5)
    uf, if_ = run.freq(np.array([2e9, 4.5e9]))
    z = uf[:, 0] / if_[:, 0]
    assert z[0].imag < 0 and z[1].imag > 0, z
    assert any("step" in e for e in events)
    key = FwCache.key(m, mesh, s.r_t, s.f_top, f_lo=s.f_lo, debye=s.debye, end_db=s.end_db, version=exe.version)
    again = FwCache().get(key, 0)
    assert again is not None and np.array_equal(again.u, run.u)
