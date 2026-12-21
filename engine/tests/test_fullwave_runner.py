"""openEMS as a child process (spec §6.1, §6.4): calibration, openEMS's own time step, estimate, progress, cancel,
crash, a work directory per run, the records refused by the cache, and the per-excitation loop with its cache. A fake
executable stands in for openEMS here; the openems-marked tests run the real one (EMSOLVER_OPENEMS)."""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest
from emsolver.constants import C0
from emsolver.pdn.fullwave import FullwaveError, runner
from emsolver.pdn.fullwave.cache import FwCache
from emsolver.pdn.fullwave.csx import MAX_STEPS, write_xml
from emsolver.pdn.fullwave.locate import OpenEms, cache_dir, locate_openems
from emsolver.pdn.fullwave.mesh import FwMesh, build_mesh
from emsolver.pdn.fullwave.post import read_run
from emsolver.pdn.fullwave.runner import (
    CALIBRATION_MAX_CELLS,
    CALIBRATION_MAX_SLOPES,
    CALIBRATION_SLOPES,
    CALIBRATION_STEPS,
    FAILED_FILE,
    SETUP_S_PER_CELL,
    SETUPS_PER_RUN,
    FwSettings,
    _calibration_xml,
    _set_max_steps,
    _write_run_xml,
    calibrate,
    calibration_block,
    cfl_dt,
    debye_load,
    estimate_check,
    openems_dt,
    run_excitation,
    run_excitations,
    steps_for,
)
from fake_exe import alive, make_exe
from test_fullwave_csx import _one_port_case
from test_fullwave_geometry import _board, _model

F_TOP = 1e9

# A stand-in for openEMS: prints what openEMS prints (the lines the runner reads), writes every port's probe files
# (a sample every 20 steps up to the step it reports, min(NumberOfTimesteps // 2, 2000)), and behaves as FAKE_OEMS
# says: "ok"; "slow:<k>" (port k's excitation runs until killed, with a grandchild in its process group, both pids
# written to FAKE_OEMS_PIDS); "crash" (30 numbered lines to stderr, exit 1); "noprobes" (exit 0 without probe files);
# "nodt" (prints no time step); "pause" (sleeps 1 s before writing its probes, every value scaled by its pid);
# "truncated" (probes for the first half of the run only); "nan" (one NaN sample); "grow" (signals that grow); "ring"
# (signals that keep their amplitude: a high-Q board stopped by its max_steps); "live:<ratio>:<pause>" (probes written
# as it runs, a sample every 20 steps and <pause> s, values decaying by <ratio> a sample, until NumberOfTimesteps or an
# ABORT file in its directory, as openEMS; a progress line every 200 steps, its s/TS the next of FAKE_OEMS_PACES
# "<s>,<s>,..." (cyclic; default 1.0e-03)); "deaf:<ratio>:<pause>" (the same, but it never looks for ABORT);
# "diag:<ratio>" (every step up to NumberOfTimesteps at once, a sample every 20 steps: the excited port's u and i both
# ratio^s, every other port's i 1e-3 ratio^s into a 0.5 ohm termination, so a quick check's Z at the excited port is
# 1 ohm and a full check's Z = V I^-1 about 1 ohm on the diagonal and 1e-3 off it; ended at its max. timesteps);
# "calhang" (a calibration block hangs, its pid in FAKE_OEMS_PIDS). With --no-simulation it only prints the step
# (FAKE_OEMS_DT, default 5e-14) and exits 1, as openEMS does. Every start appends the excited port to FAKE_OEMS_LOG
# (set-ups to FAKE_OEMS_SETUP_LOG), with FAKE_OEMS_ARGV_LOG its arguments after the XML, and, with FAKE_OEMS_XML_DIR,
# saves the XML it was given there. A calibration block (no ports) prints only its timing, as openEMS's "Time for N
# iterations with C cells : T sec" and "Speed: ... MCells/s": T a start-up inside the timed loop plus N C at a speed,
# FAKE_OEMS_CAL "<start-up s>:<MC/s>,<MC/s>,..." (default "0.2:47.25"), the k-th calibration start taking the k-th
# speed (cyclic); with FAKE_OEMS_STEPS_LOG each calibration start appends its NumberOfTimesteps there. Without
# arguments it prints openEMS's banner (locate_openems's probe).
FAKE = r'''import os, re, shutil, subprocess, sys, time
if len(sys.argv) < 2:  # locate_openems's probe: the banner, then exit 255, as openEMS without arguments
    print(" ----------------------------------------------------------------------")
    print(" | openEMS 64bit -- version v0.37.0")
    sys.exit(255)
xml = open(sys.argv[1], encoding="utf-8").read()
excite = int(re.search(r'Name="port_excite_(\d+)"', xml).group(1)) if "port_excite_" in xml else -1
ports = sorted({{int(k) for k in re.findall(r'Name="port_ut_(\d+)"', xml)}})
steps = int(re.search(r'NumberOfTimesteps="(\d+)"', xml).group(1))
mode = os.environ.get("FAKE_OEMS", "ok")
dt = float(os.environ.get("FAKE_OEMS_DT", "5e-14"))
setup = "--no-simulation" in sys.argv
def append(path, line):  # a whole line, under a lock file: Windows emulates O_APPEND (seek, then write), so two
    lock, t0 = path + ".lock", time.monotonic()  # fakes appending at once could write at the same offset, one line lost
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except FileExistsError:
            if time.monotonic() - t0 > 10:  # a fake killed while holding it: go on without
                break
            time.sleep(0.001)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
        try:
            os.write(fd, line.encode())
        finally:
            os.close(fd)
    finally:
        try:
            os.unlink(lock)
        except OSError:
            pass
append(os.environ["FAKE_OEMS_SETUP_LOG" if setup else "FAKE_OEMS_LOG"], f"{{excite}}\n")
if os.environ.get("FAKE_OEMS_ARGV_LOG"):
    append(os.environ["FAKE_OEMS_ARGV_LOG"], " ".join(sys.argv[2:]) + "\n")
if os.environ.get("FAKE_OEMS_XML_DIR"):
    name = f"{{'setup' if setup else 'run'}}_{{excite}}.xml"
    shutil.copy(sys.argv[1], os.path.join(os.environ["FAKE_OEMS_XML_DIR"], name))
print(" ----------------------------------------------------------------------")
print(" | openEMS 64bit -- version v0.37.0")
if mode == "nodt":
    for k in range(1, 4):
        print(f"setup error {{k}}", file=sys.stderr)
    sys.exit(1)
if setup and mode.startswith("setuphang"):  # a set-up that takes 30 s before it prints its time step
    time.sleep(30)
print(f"FDTD timestep is: {{dt!r}} s; Nyquist rate: 11104 timesteps @1.00005e+09 Hz")
print(f"Max. number of timesteps: {{steps}} ( --> 3.2 * Excitation signal length)", flush=True)
if setup:
    sys.exit(1)
if mode == "crash":
    for k in range(1, 31):
        print(f"stderr line {{k}}", file=sys.stderr)
    sys.exit(1)
print("Running FDTD engine... this may take a while... grab a cup of coffee?!?", flush=True)
if excite == -1 and not ports:  # calibrate()'s block: timed as FAKE_OEMS_CAL says (see the comment above FAKE)
    if os.environ.get("FAKE_OEMS_STEPS_LOG"):
        append(os.environ["FAKE_OEMS_STEPS_LOG"], f"{{steps}}\n")
    if mode == "calhang":
        with open(os.environ["FAKE_OEMS_PIDS"], "w") as fh:
            fh.write(f"{{os.getpid()}}\n")
        time.sleep(60)
    cells = 1
    for text in re.findall(r"<[XYZ]Lines>([^<]*)<", xml):
        cells *= len(text.split(","))
    startup, speeds = os.environ.get("FAKE_OEMS_CAL", "0.2:47.25").split(":")
    speeds = [float(v) for v in speeds.split(",")]
    k = open(os.environ["FAKE_OEMS_LOG"]).read().split().count("-1") - 1
    t = float(startup) + steps * cells / (speeds[k % len(speeds)] * 1e6)
    print(f"Time for {{steps}} iterations with {{cells}} cells : {{t:.6f}} sec")
    print(f"Speed: {{steps * cells / t / 1e6:.3f}} MCells/s ")
    sys.exit(0)
if mode == f"slow:{{excite}}":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with open(os.environ["FAKE_OEMS_PIDS"], "w") as fh:
        fh.write(f"{{os.getpid()}} {{child.pid}}\n")
    for k in range(600):
        print(f"[@{{k}}s] Timestep:        {{k * 10}} || Speed:   50.0 MC/s (1.0e-03 s/TS) || Energy: ~1.00e-15 (- 3.00dB)",
              flush=True)
        time.sleep(0.1)
if mode.startswith(("live:", "deaf:")):
    # a run that writes its probes as it goes (a sample every 20 steps, flushed, `pause` s apart, each value
    # (1 + p + 10 excite) ratio^s), stopping at an ABORT file in its directory as openEMS does ("deaf": never)
    _, ratio, pause = mode.split(":")
    ratio, pause = float(ratio), float(pause)
    paces = os.environ.get("FAKE_OEMS_PACES", "1.0e-03").split(",")
    files = {{(p, kind): open(f"port_{{kind}}_{{p}}", "w") for p in ports for kind in ("ut", "it")}}
    for fh in files.values():
        fh.write("% time-domain\n% t/s\tx\n")
    aborted, last = False, 0
    for s in range(steps // 20 + 1):
        if mode.startswith("live:") and os.path.exists("ABORT"):
            aborted = True
            break
        for (p, kind), fh in files.items():
            fh.write(f"{{(s * 20 + (0.5 if kind == 'it' else 0.0)) * dt!r}}\t"
                     f"{{(1.0 + p + 10 * excite) * ratio ** s!r}}\n")
            fh.flush()
        last = s * 20
        if s % 10 == 0:
            pace = paces[(s // 10) % len(paces)]
            print(f"[@       4s] Timestep: {{last:12d}} || Speed:   55.5 MC/s ({{pace}} s/TS) "
                  "|| Energy: ~1.00e-20 (-20.00dB)", flush=True)
        time.sleep(pause)
    for fh in files.values():
        fh.close()
    if aborted:
        print('openEMS::CheckAbortCond(): Found file "ABORT", aborting simulation gracefully...', file=sys.stderr)
        print("RunFDTD: Warning: Max. number of timesteps was reached before the end-criteria of -50dB was reached... ",
              file=sys.stderr)
    print(f"Time for {{last}} iterations with 1000.00 cells : 0.5 sec")
    print("Speed: 47.25 MCells/s ")
    sys.exit(0)
if mode.startswith("diag:"):
    ratio = float(mode.split(":")[1])
    print(f"[@       4s] Timestep: {{steps:12d}} || Speed:   55.5 MC/s (1.0e-03 s/TS) || Energy: ~1.00e-20 (-20.00dB)",
          flush=True)
    for p in ports:
        for kind, off in (("ut", 0.0), ("it", 0.5)):
            with open(f"port_{{kind}}_{{p}}", "w") as fh:
                fh.write(f"% time-domain {{kind}}\n% t/s\tx\n")
                k = 1.0 if p == excite else (1e-3 if kind == "it" else -0.5e-3)
                fh.write("".join(f"{{(s * 20 + off) * dt!r}}\t{{k * ratio ** s!r}}\n" for s in range(steps // 20 + 1)))
    print("RunFDTD: Warning: Max. number of timesteps was reached before the end-criteria of -50dB was reached... ",
          file=sys.stderr)
    print(f"Time for {{steps}} iterations with 1000.00 cells : 0.5 sec")
    print("Speed: 47.25 MCells/s ")
    sys.exit(0)
run = min(steps // 2, 2000)
print(f"[@       4s] Timestep:          {{run}} || Speed:   55.5 MC/s (1.0e-03 s/TS) || Energy: ~1.00e-20 (-20.00dB)",
      flush=True)
if mode == "pause":
    time.sleep(1.0)
if mode != "noprobes":
    n = run // 20 + 1
    tag = os.getpid() if mode == "pause" else 1
    for p in ports:
        for kind, off in (("ut", 0.0), ("it", 0.5)):
            with open(f"port_{{kind}}_{{p}}", "w") as fh:
                fh.write(f"% time-domain {{kind}}\n% t/s\tx\n")
                for s in range(n // 2 if mode == "truncated" else n):
                    t = (s * 20 + off) * dt
                    x = tag * (1.0 + p + 10 * excite) * {{"grow": 1.03, "ring": 1.0}}.get(mode, 0.95) ** s
                    if mode == "nan" and p == 0 and kind == "ut" and s == n // 2:
                        x = float("nan")
                    fh.write(f"{{t!r}}\t{{x!r}}\n")
print(f"RunFDTD: end-criteria of -50dB reached after {{run}} timesteps (-50.02dB)")
print(f"Time for {{run}} iterations with 1000.00 cells : 0.5 sec")
print("Speed: 47.25 MCells/s ")
'''


@pytest.fixture
def fake(tmp_path, monkeypatch):
    return make_fake(tmp_path, monkeypatch)


def make_fake(tmp_path, monkeypatch):
    """The fake openEMS (FAKE) in tmp_path, its logs and environment: (OpenEms, the starts log)."""
    (tmp_path / "bin").mkdir()
    path = make_exe(tmp_path / "bin" / "openEMS", FAKE.format())  # openEMS.exe on Windows
    log = tmp_path / "starts.log"
    log.write_text("")
    (tmp_path / "setups.log").write_text("")
    monkeypatch.setenv("FAKE_OEMS_LOG", str(log))
    monkeypatch.setenv("FAKE_OEMS_SETUP_LOG", str(tmp_path / "setups.log"))
    monkeypatch.setenv("FAKE_OEMS_PIDS", str(tmp_path / "pids.txt"))
    monkeypatch.setenv("FAKE_OEMS", "ok")
    monkeypatch.delenv("FAKE_OEMS_DT", raising=False)
    monkeypatch.delenv("FAKE_OEMS_XML_DIR", raising=False)
    monkeypatch.delenv("FAKE_OEMS_ARGV_LOG", raising=False)
    monkeypatch.delenv("FAKE_OEMS_PACES", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "xdg"))
    return OpenEms(path=path, version="v0.37.0"), log


def _starts(log: Path) -> list[int]:
    return [int(v) for v in log.read_text().split()]


def _setups(log: Path) -> list[int]:
    return _starts(log.parent / "setups.log")


def _run_dirs(root: Path) -> list[Path]:
    return sorted(root.rglob("exc_*")) if root.exists() else []


def test_estimate_scales_with_cells_and_steps(fake, monkeypatch):
    """estimate_check's seconds = runs x (cells x steps / MC/s + set-ups), steps (without a prediction) the simulated
    time 5 / f_lo over openEMS's time step, two openEMS set-ups per run (one for its time step, one to run): twice the
    cells, twice the time; half f_lo (or half the time step), twice the steps and about twice the time; a full check
    of n ports, n times; twice the speed, half the stepping time."""
    exe, _log = fake
    speed = {"mcps": 50.0}
    monkeypatch.setattr("emsolver.pdn.fullwave.runner.calibrate", lambda *a, **k: speed["mcps"])
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    dt = 5e-14
    s = FwSettings(r_t=0.5, f_top=F_TOP, f_lo=20e6)

    def est(mesh=mesh, s=s, mode="quick"):
        return estimate_check(exe, 1, m, mesh, s, mode, time_limit_s=None)

    fine = runner.SPEED_FACTOR["fine"]  # the model is Fine's: its calibrated speed corrected (Task 20b)
    base = est()
    assert base.cells == mesh.cells and base.runs == 1 and base.mcells_per_s == 50.0 * fine and base.dt == dt
    assert base.steps == steps_for(20e6, dt) == math.ceil(5 / 20e6 / dt)
    setup = base.seconds - mesh.cells * base.steps / (50e6 * fine)
    assert setup == pytest.approx(SETUPS_PER_RUN * SETUP_S_PER_CELL * mesh.cells) and SETUPS_PER_RUN == 2
    double = FwMesh(np.concatenate([mesh.x, mesh.x[-1] + np.cumsum(np.diff(mesh.x))]), mesh.y, mesh.z)
    assert double.cells == mesh.cells * (2 * len(mesh.x) - 1) // len(mesh.x)
    assert est(double).seconds / base.seconds == pytest.approx(double.cells / mesh.cells, rel=1e-9)
    e3 = est(s=FwSettings(r_t=0.5, f_top=F_TOP, f_lo=10e6))
    assert e3.steps == 2 * base.steps and e3.seconds / base.seconds == pytest.approx(2, rel=1e-3)
    with monkeypatch.context() as mp:
        mp.setattr("emsolver.pdn.fullwave.runner.openems_dt", lambda *a, **k: dt / 2)
        assert est().steps == 2 * base.steps
    full = est(mode="full")
    assert full.runs == len(m.ports) and full.seconds == pytest.approx(len(m.ports) * base.seconds)
    speed["mcps"] = 100.0
    assert est().seconds == pytest.approx(setup + mesh.cells * base.steps / (100e6 * fine))


def test_cfl_dt_is_a_rough_figure():
    """cfl_dt is the plain 3-D CFL bound of the smallest cell on each axis, in vacuum: h / (c sqrt 3) on uniform cubes
    of side h, and only the smallest cells count on a graded mesh. (openEMS's own step comes from openEMS:
    openems_dt.)"""
    h = 0.1e-3
    lines = np.arange(12) * h
    assert cfl_dt(FwMesh(lines, lines, lines)) == pytest.approx(h / (C0 * math.sqrt(3)), rel=1e-12)
    graded = FwMesh(np.r_[0.0, 0.2e-3, 0.25e-3, 1e-3], lines, np.r_[0.0, 0.03e-3, 0.5e-3])
    want = 1 / (C0 * math.sqrt(1 / 0.05e-3**2 + 1 / h**2 + 1 / 0.03e-3**2))
    assert cfl_dt(graded) == pytest.approx(want, rel=1e-9)
    with pytest.raises(FullwaveError, match="two lines"):
        cfl_dt(FwMesh(lines, lines, lines[:1]))


def test_openems_dt_asks_openems_and_caches(fake, tmp_path, monkeypatch):
    """openems_dt runs openEMS on the XML with --no-simulation (set-up only) and reads the step it prints, once per
    executable and XML content: a second call, or one after the memory cache is gone (from timestep.json beside the
    calibration), runs nothing; another XML runs openEMS again. No step printed: a FullwaveError with its output."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS_DT", "4.25e-14")
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    xml = tmp_path / "a" / "sim.xml"
    xml.parent.mkdir()
    write_xml(xml, m, mesh, 1, 0.5, F_TOP)
    assert openems_dt(exe, xml) == 4.25e-14
    assert _setups(_log) == [1]
    assert openems_dt(exe, xml, threads=4) == 4.25e-14
    monkeypatch.setattr(runner, "_DT_CACHE", {})
    assert openems_dt(exe, xml) == 4.25e-14
    assert _setups(_log) == [1]
    assert (cache_dir() / "fullwave" / "timestep.json").is_file()
    other = tmp_path / "b" / "sim.xml"
    other.parent.mkdir()
    write_xml(other, m, mesh, 1, 0.25, F_TOP)
    assert openems_dt(exe, other) == 4.25e-14
    assert _setups(_log) == [1, 1]
    monkeypatch.setenv("FAKE_OEMS", "nodt")
    write_xml(other, m, mesh, 2, 0.25, F_TOP)
    with pytest.raises(FullwaveError, match="printed no time step") as err:
        openems_dt(exe, other)
    assert "setup error 3" in str(err.value)


def test_max_steps_from_openems_step(fake, tmp_path, monkeypatch):
    """run_excitations writes the XML, asks openEMS for its step on it (set-up only), and then changes only
    NumberOfTimesteps, to steps_for(f_lo, openEMS's step). A second run of the same XML needs no set-up."""
    exe, log = fake
    monkeypatch.setenv("FAKE_OEMS_DT", "4e-14")
    seen = tmp_path / "seen"
    seen.mkdir()
    monkeypatch.setenv("FAKE_OEMS_XML_DIR", str(seen))
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    s = FwSettings(r_t=0.5, f_top=F_TOP, f_lo=F_TOP / 100)
    events = []
    (run,) = run_excitations(exe, m, mesh, s, [1], cache=FwCache(), threads=1, progress=events.append,
                             cancel=threading.Event(), workroot=tmp_path / "runs")
    assert _setups(log) == [1] and _starts(log) == [1]
    assert run.dt == 4e-14
    assert [e["steps"] for e in events if "step" in e] == [steps_for(s.f_lo, 4e-14)]
    setup, ran = (seen / "setup_1.xml").read_text(), (seen / "run_1.xml").read_text()
    steps = re.compile(r'NumberOfTimesteps="(\d+)"')
    assert steps.findall(setup) == [str(MAX_STEPS)] and steps.findall(ran) == [str(steps_for(s.f_lo, 4e-14))]
    assert steps.sub("", setup) == steps.sub("", ran)
    run_excitations(exe, m, mesh, s, [1], cache=FwCache(tmp_path / "other-cache"), threads=1,
                    progress=lambda e: None, cancel=threading.Event(), workroot=tmp_path / "runs")
    assert _setups(log) == [1] and _starts(log) == [1, 1]


def test_progress_and_run_record(fake, tmp_path):
    """run_excitation passes openEMS's progress (time step, the run's bound, speed, energy) to the callback, writes
    run.json (time step, steps run, how it ended) beside the probe files, and read_run gives every port's signals
    by name."""
    exe, _log = fake
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    work = tmp_path / "w"
    work.mkdir()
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
    assert run.u.shape == run.i.shape == (3, 101) and run.t.shape == (101,)


def test_crash_reports_stderr_tail(fake, tmp_path, monkeypatch):
    """openEMS exiting non-zero is a FullwaveError holding the last 20 lines of its error output; exiting 0 without
    its probe files is one too."""
    exe, _ = fake
    work = tmp_path / "w"
    work.mkdir()
    m, _ = _model(_board())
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
    within 2 s, the error is "cancelled", run 1 is in the cache and run 2 is not, and no work directory is left. Run
    again, it resumes: run 1 is not repeated."""
    exe, log = fake
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    s = FwSettings(r_t=0.5, f_top=F_TOP, f_lo=F_TOP / 100)
    cache = FwCache()
    key = FwCache.key(m, mesh, s.r_t, s.f_top, f_lo=s.f_lo, debye=s.debye, end_db=s.end_db, version=exe.version,
                      stop_db=s.stop_db)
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
    pids = [int(v) for v in (tmp_path / "pids.txt").read_text().split()]
    assert time.monotonic() - t0 < 30
    deadline = cancelled_at[0] + 2.0
    while any(alive(p) for p in pids) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not any(alive(p) for p in pids), "openEMS or its child outlived the cancel by 2 s"
    assert cache.get(key, 0) is not None and cache.get(key, 1) is None and cache.get(key, 2) is None
    assert _starts(log) == [0, 1]
    assert _run_dirs(tmp_path / "runs") == []

    monkeypatch.setenv("FAKE_OEMS", "ok")
    runs = run_excitations(exe, m, mesh, s, [0, 1, 2], cache=cache, threads=1, progress=lambda e: None,
                           cancel=threading.Event(), workroot=tmp_path / "runs")
    assert _starts(log) == [0, 1, 1, 2]
    assert [r.excite_name for r in runs] == ["C1", "U1", "U2"]
    assert all(r.names == ("C1", "U1", "U2") for r in runs)
    assert _run_dirs(tmp_path / "runs") == []


def test_concurrent_runs_of_one_excitation(fake, tmp_path, monkeypatch):
    """Two runs of the same excitation of the same check at the same time (the RPC's two job threads: a quick and a full
    check both excite the sign-off port) each run in a work directory of their own: both finish, each with its own
    openEMS's data (every value scaled by that process's pid, on every port), and the cache holds one of the two
    complete records. Neither leaves a directory behind."""
    exe, log = fake
    monkeypatch.setenv("FAKE_OEMS", "pause")
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    s = FwSettings(r_t=0.5, f_top=F_TOP, f_lo=F_TOP / 100)
    key = FwCache.key(m, mesh, s.r_t, s.f_top, f_lo=s.f_lo, debye=s.debye, end_db=s.end_db, version=exe.version,
                      stop_db=s.stop_db)
    barrier = threading.Barrier(2)
    results: dict[int, object] = {}

    def job(n: int) -> None:
        barrier.wait()
        try:
            results[n] = run_excitations(exe, m, mesh, s, [1], cache=FwCache(), threads=1, progress=lambda e: None,
                                         cancel=threading.Event(), workroot=tmp_path / "runs")[0]
        except BaseException as e:  # noqa: BLE001 - the assertion below shows it
            results[n] = e

    threads = [threading.Thread(target=job, args=(n,)) for n in (0, 1)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert all(not isinstance(r, BaseException) for r in results.values()), results
    assert _starts(log) == [1, 1]
    tags = []
    for run in results.values():
        scale = 1.0 + np.arange(3) + 10 * 1  # the fake's value at t = 0 per port, before its pid
        tag = run.u[:, 0] / scale
        assert np.allclose(tag, tag[0], rtol=1e-12) and tag[0] > 1, tag  # one openEMS's data on every port
        # the currents too (read_port moves them half a step, onto the voltage's times: the same on every port)
        assert np.allclose(run.i / scale[:, None], run.i[:1] / scale[0], rtol=1e-12)
        assert np.allclose(run.i[:, 0] / scale, tag[0], rtol=0.05)
        assert run.t[-1] == pytest.approx(run.steps * run.dt) and run.u.shape == (3, 101)
        tags.append(tag[0])
    assert tags[0] != tags[1]
    cached = FwCache().get(key, 1)
    assert cached is not None
    assert any(np.array_equal(cached.u, r.u) and np.array_equal(cached.i, r.i) and np.array_equal(cached.t, r.t)
               for r in results.values())
    assert _run_dirs(tmp_path / "runs") == []


@pytest.mark.parametrize(("mode", "why"), [("truncated", "truncated record"), ("nan", "diverged"),
                                           ("grow", "diverged")])
def test_bad_record_not_cached(fake, tmp_path, monkeypatch, mode, why):
    """A run whose probes stop short of the run's end, hold a NaN, or grow is a FullwaveError
    and is not cached; its work directory is kept for diagnosis (named in the error, the error in FAILED) until the
    excitation runs again."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS", mode)
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    s = FwSettings(r_t=0.5, f_top=F_TOP, f_lo=F_TOP / 100)
    key = FwCache.key(m, mesh, s.r_t, s.f_top, f_lo=s.f_lo, debye=s.debye, end_db=s.end_db, version=exe.version,
                      stop_db=s.stop_db)
    cache = FwCache()
    with pytest.raises(FullwaveError, match=re.escape(why)) as err:
        run_excitations(exe, m, mesh, s, [2], cache=cache, threads=1, progress=lambda e: None,
                        cancel=threading.Event(), workroot=tmp_path / "runs")
    assert cache.get(key, 2) is None and not cache.path(key, 2).exists()
    (kept,) = _run_dirs(tmp_path / "runs")
    assert str(kept) in str(err.value)
    assert (kept / "sim.xml").is_file() and (kept / "port_ut_0").is_file()
    assert why in (kept / FAILED_FILE).read_text()
    monkeypatch.setenv("FAKE_OEMS", "ok")
    (run,) = run_excitations(exe, m, mesh, s, [2], cache=cache, threads=1, progress=lambda e: None,
                             cancel=threading.Event(), workroot=tmp_path / "runs")
    assert cache.get(key, 2) is not None and run.excite_name == "U2"
    assert _run_dirs(tmp_path / "runs") == []


def test_run_not_rung_down_is_cached_with_its_flag(fake, tmp_path, monkeypatch):
    """Task 19 carry (PRIORITY): a run that ends on its max_steps still ringing (a high-Q board, a short t_end) after
    what can be hours of stepping is not refused: it is cached with rung_down False and comes back so (the comparison
    turns it into a warning; it is valid above f_lo, spec §6.5), and a second call takes it from the cache."""
    exe, log = fake
    monkeypatch.setenv("FAKE_OEMS", "ring")
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    s = FwSettings(r_t=0.5, f_top=F_TOP, f_lo=F_TOP / 100)
    key = FwCache.key(m, mesh, s.r_t, s.f_top, f_lo=s.f_lo, debye=s.debye, end_db=s.end_db, version=exe.version,
                      stop_db=s.stop_db)
    cache = FwCache()
    (run,) = run_excitations(exe, m, mesh, s, [1], cache=cache, threads=1, progress=lambda e: None,
                             cancel=threading.Event(), workroot=tmp_path / "runs")
    assert run.rung_down is False and cache.get(key, 1).rung_down is False
    assert _run_dirs(tmp_path / "runs") == []
    n = len(_starts(log))
    (again,) = run_excitations(exe, m, mesh, s, [1], cache=cache, threads=1, progress=lambda e: None,
                               cancel=threading.Event(), workroot=tmp_path / "runs")
    assert again.rung_down is False and len(_starts(log)) == n


def test_calibrate_cached(fake):
    """calibrate times a short block once per (executable, threads, Debye load, block); a second call is served from
    the cache (memory and disk)."""
    exe, log = fake
    assert calibrate(exe, 2) == pytest.approx(47.25)
    n = len(_starts(log))
    assert n == 2 * CALIBRATION_SLOPES  # its slopes agree: the fewest timings
    assert calibrate(exe, 2) == pytest.approx(47.25)
    assert len(_starts(log)) == n
    assert calibrate(exe, 2, debye_share=0.2, poles=7) == pytest.approx(47.25)
    assert len(_starts(log)) == 2 * n
    assert calibrate(exe, 2, debye_share=0.2, poles=7, block=(40, 30, 20)) == pytest.approx(47.25, rel=1e-4)
    assert len(_starts(log)) == 3 * n


def test_calibration_is_the_slope_between_two_step_counts(fake, tmp_path, monkeypatch):
    """Task 20a follow-up R20.8, item 1: calibrate's speed is a slope: it times the block at two step counts
    (CALIBRATION_STEPS) and takes the cells x steps between them over the time between them, so a start-up inside
    openEMS's timed loop cancels: here 0.5 s of start-up, at 80 MC/s, with the end-of-run speed reading under 40.
    (On the demo's Fast block the start-up was small: its 200-step end-of-run speeds, 63-71 MC/s, and its slopes,
    65-70, agreed within their scatter; the 1.3x bias was the block's Debye layout, test_calibration_block_like_the_run
    and test_calibration_is_the_demo_runs_own_speed.)"""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS_CAL", "0.5:80")
    monkeypatch.setenv("FAKE_OEMS_STEPS_LOG", str(tmp_path / "steps.log"))
    assert calibrate(exe, 4, block=(40, 30, 20)) == pytest.approx(80.0, rel=1e-3)
    steps = [int(v) for v in (tmp_path / "steps.log").read_text().split()]
    n1, n2 = CALIBRATION_STEPS
    assert n2 > n1 and steps == [n1, n2] * CALIBRATION_SLOPES and CALIBRATION_SLOPES >= 3


def test_calibration_ignores_the_single_timings_cached_before(fake):
    """A speed cached by the single end-of-run timing of Task 20a fix round 2 (the demo's Fast block at 59.7 MC/s,
    1.3x slow) is not taken for the slope calibration's: the cache key names the method (CALIBRATION_STEPS)."""
    exe, log = fake
    old_key = f"{runner._exe_id(exe)}|2|0.00|0|40x30x20"  # Task 20a fix round 2's key: no method in it
    runner._cal_file().parent.mkdir(parents=True, exist_ok=True)
    runner._cal_file().write_text(f'{{"{old_key}": 12.0}}', encoding="utf-8")
    runner._CAL.clear()
    assert calibrate(exe, 2, block=(40, 30, 20)) == pytest.approx(47.25, rel=1e-4)
    assert len(_starts(log)) == 2 * CALIBRATION_SLOPES


def test_calibration_median_and_no_outlier_cached(fake, monkeypatch):
    """The calibration is the median of at least CALIBRATION_SLOPES slopes (R20.8, item 1: one slow timing, 59.7
    MC/s, was cached and the demo's Fast estimate read 38.6 min against a 29.1 min run). It is cached only when
    CALIBRATION_SLOPES of them agree within CALIBRATION_AGREE of their median, after at most CALIBRATION_MAX_SLOPES;
    scattered ones give their median for this estimate, uncached (the next one times the block again)."""
    exe, log = fake
    # each pair of starts (the two step counts) at one speed: 80, a slow 40, 80, 80
    monkeypatch.setenv("FAKE_OEMS_CAL", "0.3:80,80,40,40,80,80,80,80")
    assert calibrate(exe, 4, block=(40, 30, 20)) == pytest.approx(80.0, rel=1e-3)
    n = len(_starts(log))
    assert n == 8  # the slow pair is not one of three that agree: a fourth pair
    assert calibrate(exe, 4, block=(40, 30, 20)) == pytest.approx(80.0, rel=1e-3) and len(_starts(log)) == n
    log.write_text("")
    monkeypatch.setenv("FAKE_OEMS_CAL", "0.3:60,60,80,80,100,100,70,70,120,120")
    assert calibrate(exe, 4, block=(41, 30, 20)) == pytest.approx(80.0, rel=1e-3)  # the median of five
    assert len(_starts(log)) == 2 * CALIBRATION_MAX_SLOPES == 10
    log.write_text("")
    calibrate(exe, 4, block=(41, 30, 20))
    assert len(_starts(log)) == 10  # not cached: timed again


def test_calibration_is_cancellable_and_bounded(fake, tmp_path, monkeypatch):
    """The calibration's openEMS runs as every other openEMS of a check does (_run_child, its own process group): a
    cancel kills it at once (FullwaveError "cancelled", as a run's), and one still timing its block after
    CALIBRATION_TIMEOUT_S is killed with an error that says so (not "failed to start"). Nothing is cached."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS", "calhang")
    pids = tmp_path / "pids.txt"
    removed: list = []
    real_remove = runner._remove_tree
    monkeypatch.setattr(runner, "_remove_tree", lambda p: (removed.append(p), real_remove(p)))
    cancel = threading.Event()
    got: list = []
    th = threading.Thread(target=lambda: got.append(_raises(lambda: calibrate(exe, 2, block=(40, 30, 20),
                                                                              cancel=cancel))))
    th.start()
    t0 = time.monotonic()
    while not (pids.exists() and pids.read_text().strip()):
        assert time.monotonic() - t0 < 20
        time.sleep(0.02)
    pid = int(pids.read_text().split()[0])
    cancel.set()
    th.join(10)
    assert not th.is_alive() and isinstance(got[0], FullwaveError) and str(got[0]) == runner.CANCELLED
    assert not alive(pid)
    assert removed and not Path(removed[0]).exists() and Path(removed[0]).name.startswith("copperem-cal-")
    pids.unlink()
    monkeypatch.setattr(runner, "CALIBRATION_TIMEOUT_S", 0.5)
    t0 = time.monotonic()
    with pytest.raises(FullwaveError, match=r"calibration.*longer than 0.5 s"):
        calibrate(exe, 2, block=(40, 30, 20))
    assert time.monotonic() - t0 < 10 and not alive(int(pids.read_text().split()[0]))
    assert runner._recall(runner._CAL, runner._cal_file(), runner._cal_key(exe, 2, 0.0, 0, (40, 30, 20), ())) is None


def _raises(fn):
    try:
        fn()
    except Exception as e:  # noqa: BLE001 - the test looks at what was raised
        return e
    return None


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
    _calibration_xml(path, (40, 30, 20), 0.1, 3, slabs=(2, 3))
    root = ET.parse(path).getroot()
    bc = root.find("FDTD/BoundaryCond").attrib
    assert set(bc.values()) == {"MUR"} and len(bc) == 6
    grid = root.find("ContinuousStructure/RectilinearGrid")
    lines = [np.array([float(v) for v in grid.find(t).text.split(",")]) for t in ("XLines", "YLines", "ZLines")]
    assert [len(v) for v in lines] == [40, 30, 20]
    deb = root.find("ContinuousStructure/Properties/DebyeMaterial")
    assert len([k for k in deb.find("Property").attrib if k.startswith("EpsilonDelta_")]) == 3
    # R20.8 item 1: the run's Debye cells are its cavities' dielectrics, slabs between PEC plates, so openEMS's
    # Debye update (single-threaded) has their z edges only; a Debye layer of whole z lines with every edge Debye
    # (and 22 % more cells, rounded up to whole lines) timed the demo's Fast block at 69 MC/s against 95 for its run
    # (the plates and the exact share: 97). So each slab of the run is in the block, its z lines and the run's share
    # of Debye nodes, bounded by PEC sheets.
    boxes = deb.findall("Primitives/Box")
    plates = root.findall("ContinuousStructure/Properties/Metal/Primitives/Box")
    assert len(boxes) == 2 and len(plates) == 4
    x, y, z = lines
    inside = np.zeros((40, 30, 20), dtype=bool)
    spans = []
    for b in boxes:
        lo, hi = ([float(b.find(k).get(a)) for a in "XYZ"] for k in ("P1", "P2"))
        inside |= ((x[:, None, None] >= lo[0] - 1e-9) & (x[:, None, None] <= hi[0] + 1e-9)
                   & (y[None, :, None] >= lo[1] - 1e-9) & (y[None, :, None] <= hi[1] + 1e-9)
                   & (z[None, None, :] >= lo[2] - 1e-9) & (z[None, None, :] <= hi[2] + 1e-9))
        spans.append(int(np.count_nonzero((z >= lo[2] - 1e-9) & (z <= hi[2] + 1e-9))))
        faces = sorted(float(q.find(k).get("Z")) for q in plates for k in ("P1",))
        assert any(abs(f - lo[2]) < 1e-9 for f in faces) and any(abs(f - hi[2]) < 1e-9 for f in faces)
    assert spans == [2, 3]  # the slabs' z lines, bottom to top
    assert np.count_nonzero(inside) / inside.size == pytest.approx(0.1, rel=0.1)  # the run's share of Debye nodes
    assert all(float(q.find("P1").get("Z")) == float(q.find("P2").get("Z")) for q in plates)  # sheets
    assert 0 < min(z[inside.any(axis=(0, 1))]) and max(z[inside.any(axis=(0, 1))]) < z[-1]  # off the MUR walls


def test_estimate_takes_openems_dt_and_the_calibration(fake, tmp_path, monkeypatch):
    """estimate_check: the check's runs at openEMS's own time step for the XML of the excitation (set-up only) and the
    calibrated speed of a block like it; the run of that excitation then reuses the step (no second set-up)."""
    exe, log = fake
    monkeypatch.setenv("FAKE_OEMS_DT", "4.5e-14")
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    s = FwSettings(r_t=0.5, f_top=F_TOP, f_lo=F_TOP / 20)
    seen = []
    monkeypatch.setattr("emsolver.pdn.fullwave.runner.calibrate",
                        lambda exe, threads, **kw: seen.append((threads, kw)) or 47.25)
    e = estimate_check(exe, 3, m, mesh, s, "quick", load=1, time_limit_s=None)
    mcps = 47.25 * runner.SPEED_FACTOR[m.preset]  # the calibrated speed, corrected for the preset (Task 20b)
    assert e.dt == 4.5e-14 and e.mcells_per_s == mcps and e.steps == steps_for(s.f_lo, 4.5e-14)
    setup = SETUPS_PER_RUN * SETUP_S_PER_CELL * mesh.cells
    assert e.seconds == pytest.approx(mesh.cells * e.steps / (mcps * 1e6) + setup)
    share, poles, slabs = debye_load(m, mesh, s.f_top, s.f_lo, s.debye)
    assert seen == [(3, {"debye_share": share, "poles": poles, "slabs": slabs, "block": calibration_block(mesh),
                         "cancel": None})]
    assert _setups(log) == [1]
    run_excitations(exe, m, mesh, s, [1], cache=FwCache(), threads=1, progress=lambda e: None,
                    cancel=threading.Event(), workroot=tmp_path / "runs")
    assert _setups(log) == [1] and _starts(log) == [1]


def test_debye_load():
    """The share of cells openEMS gives the Debye update (its single-threaded extension), the pole count and the z
    lines of each Debye slab (bottom to top), for each variant: every dielectric's cells, or the cavities' only."""
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    share_all, poles, slabs_all = debye_load(m, mesh, F_TOP, F_TOP / 100, "all")
    share_cav, poles_cav, slabs_cav = debye_load(m, mesh, F_TOP, F_TOP / 100, "cavity")
    assert 0 < share_cav < share_all < 1 and poles == poles_cav >= 4
    (lo, hi), = m.cavities
    z = np.asarray(mesh.z)
    assert slabs_cav == (int(np.count_nonzero((z >= lo - 1e-9) & (z <= hi + 1e-9))),) and slabs_cav[0] >= 2
    assert len(slabs_all) > 1 and slabs_cav[0] in slabs_all


# ---- the real executable ----------------------------------------------------------------------------------------

def _real():
    found = locate_openems()
    if found is None:
        pytest.skip("no openEMS: set EMSOLVER_OPENEMS or put openEMS on PATH (tools/openems/build.sh)")
    return found


@pytest.mark.openems
@pytest.mark.parametrize("debye", ["all", "cavity"])
def test_openems_dt_is_openems_own(tmp_path, monkeypatch, debye):
    """openems_dt is the step openEMS prints for the XML write_xml writes (run here with --no-simulation directly),
    and that step does not depend on NumberOfTimesteps, the one attribute the runner rewrites after asking. cfl_dt
    is a rough figure: on this mesh within 2x of it, and not longer."""
    exe = _real()
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "xdg"))
    m, _ = _model(_board())
    mesh = build_mesh(m, 3e9)
    write_xml(tmp_path / "sim.xml", m, mesh, 0, 0.5, 3e9, f_lo=3e7, debye=debye)
    run = subprocess.run([str(exe.path.resolve()), "sim.xml", "--no-simulation"], cwd=tmp_path, capture_output=True,
                         text=True, errors="replace", timeout=300, stdin=subprocess.DEVNULL, check=False)
    got = re.search(r"FDTD timestep is:\s*(\S+)", run.stdout)
    assert got, run.stdout[-3000:]
    dt = openems_dt(exe, tmp_path / "sim.xml", threads=4)
    assert dt == float(got.group(1))
    short = tmp_path / "short" / "sim.xml"
    short.parent.mkdir()
    short.write_bytes((tmp_path / "sim.xml").read_bytes())
    _set_max_steps(short, 10)
    assert short.read_bytes() != (tmp_path / "sim.xml").read_bytes()
    assert openems_dt(exe, short, threads=4) == dt
    assert 0.5 * dt < cfl_dt(mesh) <= dt * (1 + 1e-5)


@pytest.mark.openems
def test_openems_one_port_through_the_runner(tmp_path, monkeypatch):
    """The real openEMS through run_excitations: the run is cached under its key, the port's signals come back by
    name, Z = U / I has the one-port case's physics (capacitive at 2 GHz, inductive at 4.5 GHz), the run's record says
    how it ended, the run took the step openEMS gave for its XML before NumberOfTimesteps was set, and its work
    directory is gone."""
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
    _write_run_xml(tmp_path / "again.xml", m, mesh, s, 0)  # the same bytes: openems_dt's cache, no new set-up
    assert run.dt == openems_dt(exe, tmp_path / "again.xml")
    assert run.t[-1] == pytest.approx(run.steps * run.dt, abs=run.t[1] - run.t[0])
    uf, if_ = run.freq(np.array([2e9, 4.5e9]))
    z = uf[:, 0] / if_[:, 0]
    assert z[0].imag < 0 and z[1].imag > 0, z
    assert any("step" in e for e in events)
    key = FwCache.key(m, mesh, s.r_t, s.f_top, f_lo=s.f_lo, debye=s.debye, end_db=s.end_db, version=exe.version,
                      stop_db=s.stop_db)
    again = FwCache().get(key, 0)
    assert again is not None and np.array_equal(again.u, run.u)
    assert _run_dirs(tmp_path / "runs") == []


@pytest.mark.openems
def test_calibration_is_the_demo_runs_own_speed(tmp_path, monkeypatch, demo_board, demo_spec_2d, demo_pdn_2d):
    """Task 20a follow-up R20.8, item 1: the speed the estimate takes (_speed_and_dt: calibrate() on the run-like
    block) is the demo's Fast quick check's own, within 15 %: its run XML timed here the same way (the slope between
    two step counts). The block with the run's Debye share as one layer on its bottom wall, without the plates, read
    69 MC/s against the run's 95 (0.73x: the demo's Fast estimate 38.6 min against a 29.1 min run); the run-like block
    reads 97-98 against 97 (4 threads, nothing else running)."""
    import statistics

    from emsolver.pdn.fullwave.geometry import build_fw_model
    from emsolver.pdn.plane.cavities import find_cavities
    from emsolver.pdn.plane.ports import find_ports

    exe = _real()
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "xdg"))
    board, spec = demo_board, demo_spec_2d
    names = {q["name"] for q in demo_pdn_2d.ports}
    cav, _ = find_cavities(board, spec.net, spec.ref_net)
    ports, _, _ = find_ports(board, spec, cav, sorted({q.ref for q in board.pads if q.ref.startswith("C")}))
    m = build_fw_model(board, spec, [q for q in ports if q.name in names], preset="fast")
    mesh = build_mesh(m, 1e9)
    s = FwSettings(r_t=runner.default_r_t(m), f_top=1e9, f_lo=1e7)
    load = [n for n, _, _ in m.ports].index(spec.port_ref)
    mcps, _ = runner._speed_and_dt(exe, 4, m, mesh, s, load)
    for n in (300, 1500):
        runner._write_run_xml(tmp_path / f"run_{n}.xml", m, mesh, s, load)
        runner._set_max_steps(tmp_path / f"run_{n}.xml", n)
    slopes = []
    for _ in range(2):
        (n1, cells, t1), (n2, _, t2) = (runner._timed(exe, 4, str(tmp_path), f"run_{n}.xml") for n in (300, 1500))
        slopes.append(cells * (n2 - n1) / (t2 - t1) / 1e6)
    assert mcps == pytest.approx(statistics.median(slopes), rel=0.15), (mcps, slopes)


def test_run_directory_removal_retries_while_files_are_held(tmp_path, monkeypatch):
    """A killed openEMS can still hold its probe files for a moment (Windows refuses to delete an open file): the work
    directory is removed once they are let go, tried again for up to REMOVE_WAIT_S, not left behind."""
    d = tmp_path / "exc_0.1"
    d.mkdir()
    (d / "port_ut_0").write_text("x")
    real, calls = shutil.rmtree, []

    def held(path, ignore_errors=False, **kw):  # the first two tries fail, as ignore_errors=True leaves them
        calls.append(path)
        if len(calls) > 2:
            real(path, ignore_errors=ignore_errors, **kw)

    monkeypatch.setattr(runner.shutil, "rmtree", held)
    monkeypatch.setattr(runner, "REMOVE_WAIT_S", 5.0)
    monkeypatch.setattr(runner.sys, "platform", "win32")
    runner._remove_tree(d)
    assert len(calls) == 3 and not d.exists()
    d.mkdir()  # held for good: given up after REMOVE_WAIT_S, no exception
    monkeypatch.setattr(runner, "REMOVE_WAIT_S", 0.3)
    monkeypatch.setattr(runner.shutil, "rmtree", lambda *a, **k: None)
    runner._remove_tree(d)
    assert d.exists()


def test_remove_tree_tries_once_off_windows(tmp_path, monkeypatch):
    """Where nothing holds a killed program's files (not Windows) a directory that cannot be removed costs one try, not
    REMOVE_WAIT_S."""
    d = tmp_path / "exc_0.1"
    d.mkdir()
    calls = []
    monkeypatch.setattr(runner.sys, "platform", "linux")
    monkeypatch.setattr(runner.shutil, "rmtree", lambda *a, **k: calls.append(a))
    t0 = time.monotonic()
    runner._remove_tree(d)
    assert len(calls) == 1 and time.monotonic() - t0 < 0.5
