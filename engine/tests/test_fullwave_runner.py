"""openEMS as a child process (spec §6.1, §6.4): the speed probe, openEMS's own time step, estimate, progress, cancel,
crash, a work directory per run, the records refused by the cache, and the per-excitation loop with its cache. A fake
executable stands in for openEMS here; the openems-marked tests run the real one (EMSOLVER_OPENEMS)."""

from __future__ import annotations

import hashlib
import math
import re
import shutil
import subprocess
import threading
import time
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
    FAILED_FILE,
    SETUP_S_PER_CELL,
    SETUPS_PER_RUN,
    FwSettings,
    _set_max_steps,
    _write_run_xml,
    cfl_dt,
    estimate_check,
    openems_dt,
    probe_run,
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
# "<s>,<s>,..." (cyclic; default 1.0e-03) and its MC/s the next of FAKE_OEMS_SPEEDS "<MC/s>,<MC/s>,..." (cyclic;
# default 55.5), each line's pid appended to FAKE_OEMS_PROGRESS_LOG when that is set); "deaf:<ratio>:<pause>" (the
# same, but it never looks for ABORT); "diag:<ratio>" (every step up to NumberOfTimesteps at once, a sample every 20
# steps: the excited port's u and i both ratio^s, every other port's i 1e-3 ratio^s into a 0.5 ohm termination, so a
# quick check's Z at the excited port is 1 ohm and a full check's Z = V I^-1 about 1 ohm on the diagonal and 1e-3 off
# it; ended at its max. timesteps); "hang" (a run, not a set-up, prints its time step and no progress line and hangs
# for 60 s, its pid in FAKE_OEMS_PIDS: runner.probe_run timing it never gets a reading). With --no-simulation it only
# prints the step (FAKE_OEMS_DT, default 5e-14) and exits 1, as openEMS does. Every start appends the excited port to
# FAKE_OEMS_LOG (set-ups to FAKE_OEMS_SETUP_LOG), with FAKE_OEMS_ARGV_LOG its arguments after the XML, and, with
# FAKE_OEMS_XML_DIR, saves the XML it was given there. Without arguments it prints openEMS's banner (locate_openems's
# probe).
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
if mode == "hang":  # a run that never reports progress (runner.probe_run's timeout and cancel)
    with open(os.environ["FAKE_OEMS_PIDS"], "w") as fh:
        fh.write(f"{{os.getpid()}}\n")
    time.sleep(60)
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
    speeds = os.environ.get("FAKE_OEMS_SPEEDS", "55.5").split(",")
    printed = os.environ.get("FAKE_OEMS_PROGRESS_LOG")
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
            pace, speed = paces[(s // 10) % len(paces)], speeds[(s // 10) % len(speeds)]
            print(f"[@       4s] Timestep: {{last:12d}} || Speed: {{speed:>6}} MC/s ({{pace}} s/TS) "
                  "|| Energy: ~1.00e-20 (-20.00dB)", flush=True)
            if printed:
                append(printed, f"{{os.getpid()}}\n")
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
    monkeypatch.delenv("FAKE_OEMS_SPEEDS", raising=False)
    monkeypatch.delenv("FAKE_OEMS_PROGRESS_LOG", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "xdg"))
    return OpenEms(path=path, version="v0.37.0"), log


def probe_at(mcps):
    """A stand-in for runner.probe_run at a set speed (MC/s: a number, or a function of no arguments giving it) with
    openEMS's own time step (runner.openems_dt: one set-up of the XML, cached for its run), for the tests whose fake
    openEMS cannot be timed (it steps at no speed of its own)."""

    def probe(exe, threads, xml, cancel=None):
        speed = mcps() if callable(mcps) else mcps
        return float(speed), runner.openems_dt(exe, xml, threads=threads, cancel=cancel)

    return probe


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
    monkeypatch.setattr(runner, "probe_run", probe_at(lambda: speed["mcps"]))
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    dt = 5e-14
    s = FwSettings(r_t=0.5, f_top=F_TOP, f_lo=20e6)

    def est(mesh=mesh, s=s, mode="quick"):
        return estimate_check(exe, 1, m, mesh, s, mode, time_limit_s=None)

    base = est()
    assert base.cells == mesh.cells and base.runs == 1 and base.mcells_per_s == 50.0 and base.dt == dt
    assert base.steps == steps_for(20e6, dt) == math.ceil(5 / 20e6 / dt)
    setup = base.seconds - mesh.cells * base.steps / 50e6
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
    assert est().seconds == pytest.approx(setup + mesh.cells * base.steps / 100e6)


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
    executable and XML content: a second call, or one after the memory cache is gone (from timestep.json), runs
    nothing; another XML runs openEMS again. No step printed: a FullwaveError with its output."""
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


def test_a_run_stopped_inside_its_pulse_is_not_called_diverged():
    """The demo board's Fine check within 45 min reaches 1.8 ns of its 5.8 ns pulse: still rising, it was reported as a
    diverged openEMS run. It is the time limit's doing and says so. A run that grew with no time limit to blame, or
    that holds a NaN, still reads diverged."""
    def run(ended="time_cap", nan=False):
        t = np.linspace(0.0, 1.8e-9, 400)
        u = np.exp(-((t - 2.9e-9) / 0.97e-9) ** 2)[None]
        if nan:
            u[0, -1] = np.nan
        return runner.FwRun(("U1",), 0, t, u, u, t[1], 400, ended)

    with pytest.raises(FullwaveError, match="the time limit stopped the run .*U1.* before its 5.8 ns pulse"):
        runner._checked(run(), 1e9)
    for bad in (run(ended="max_steps"), run(nan=True)):
        with pytest.raises(FullwaveError, match="diverged"):
            runner._checked(bad, 1e9)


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


def test_cached_run_without_its_fit_edge_takes_the_checks(fake, tmp_path, monkeypatch):
    """CI fix 3 (R-CI.4): a run cached before FwRun.f_fit was stored (its record has none) is served with f_fit =
    s.f_lo, the Debye fit's band edge its cache key was made with (FwCache.key(f_lo=s.f_lo)), so its f_lo is a fresh
    run's: here a run to its bound whose 5 / t_end is just under s.f_lo, floored at it (it read 299,998,741 Hz served
    from such a record, 3e8 fresh). The estimate counts it at the same f_lo."""
    exe, log = fake
    monkeypatch.setenv("FAKE_OEMS", "diag:0.9")  # every step to NumberOfTimesteps: ended on its bound
    monkeypatch.setenv("FAKE_OEMS_DT", "1e-11")
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    s = FwSettings(r_t=0.5, f_top=F_TOP, f_lo=3e8, stop_db=None)
    kw = {"threads": 1, "cancel": threading.Event(), "workroot": tmp_path / "runs", "time_limit_s": None}
    (fresh,) = run_excitations(exe, m, mesh, s, [1], cache=FwCache(tmp_path / "new"), progress=lambda e: None, **kw)
    assert fresh.ended == "max_steps" and fresh.f_fit == s.f_lo and 5 / fresh.t_end < s.f_lo
    assert fresh.f_lo == s.f_lo
    old = FwCache(tmp_path / "old")
    key = FwCache.key(m, mesh, s.r_t, s.f_top, f_lo=s.f_lo, debye=s.debye, end_db=s.end_db, version=exe.version,
                      stop_db=s.stop_db)
    old.put(key, 1, fresh.u, fresh.i, t=fresh.t, names=fresh.names, dt=fresh.dt, steps=fresh.steps,
            ended=fresh.ended, rung_down=fresh.rung_down)  # as the records cached before f_fit was stored
    assert old.get(key, 1).f_fit is None and old.get(key, 1).f_lo < s.f_lo
    n = len(_starts(log))
    events: list = []
    (served,) = run_excitations(exe, m, mesh, s, [1], cache=old, progress=events.append, **kw)
    assert len(_starts(log)) == n and [e.get("cached") for e in events] == [True]
    assert served.f_fit == s.f_lo and served.f_lo == fresh.f_lo == s.f_lo
    monkeypatch.setattr(runner, "probe_run", probe_at(1000.0))
    e = estimate_check(exe, 1, m, mesh, s, "quick", load=1, cache=old, time_limit_s=None)
    assert e.cached_runs == 1 and e.f_lo == s.f_lo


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


# ---- the speed probe: openEMS timed on the run's own XML -------------------------------------------------------

def _probe_xml(tmp_path: Path, name: str, r_t: float = 0.5) -> Path:
    """A run's XML as the estimate probes it (_write_run_xml: NumberOfTimesteps csx.MAX_STEPS), in a directory of its
    own (`name`); r_t makes its bytes another XML's."""
    m, _ = _model(_board())
    xml = tmp_path / name / "sim.xml"
    xml.parent.mkdir()
    _write_run_xml(xml, m, build_mesh(m, F_TOP), FwSettings(r_t=r_t, f_top=F_TOP, f_lo=F_TOP / 100), 1)
    return xml


def _printed(path: Path) -> list[int]:
    """The pid of each progress line the fake printed (FAKE_OEMS_PROGRESS_LOG), in order."""
    return [int(v) for v in path.read_text().split()] if path.exists() else []


def _probe_cached(exe: OpenEms, threads: int, xml: Path) -> tuple[float | None, float | None]:
    """(the speed, the time step) probe_run's and openems_dt's caches hold for `xml` (memory, else their files)."""
    digest = hashlib.sha256(xml.read_bytes()).hexdigest()
    return (runner._recall(runner._SPEED_CACHE, runner._speed_file(), runner._probe_key(exe, threads, digest)),
            runner._recall(runner._DT_CACHE, runner._dt_file(), f"{runner._exe_id(exe)}|{digest}"))


def test_probe_times_the_run_xml(fake, tmp_path, monkeypatch):
    """probe_run runs openEMS on the run's own XML (stepping, not set-up only) in the XML's directory with the threads
    given, and reads the speed of its progress lines (openEMS prints one once more than 4 s have passed since the
    last: the run's own speed over that interval, its set-up excluded). The first is dropped (its interval starts at
    the stepping loop's start); once PROBE_READINGS of the kept readings agree within PROBE_AGREE of their median,
    openEMS is killed (it would have stepped on for csx.MAX_STEPS) and that median is the speed. The time step is the
    one the same run's set-up printed, put into openems_dt's cache, so the run's openems_dt needs no set-up. Both
    cached (memory and speed.json beside timestep.json), a second probe starts no openEMS; other threads, another
    key."""
    exe, log = fake
    assert (runner.PROBE_READINGS, runner.PROBE_AGREE, runner.PROBE_MAX_READINGS) == (3, 0.10, 6)
    monkeypatch.setenv("FAKE_OEMS", "live:0.999:0.001")
    monkeypatch.setenv("FAKE_OEMS_DT", "4.25e-14")
    monkeypatch.setenv("FAKE_OEMS_SPEEDS", "500,80,84,77,10")
    monkeypatch.setenv("FAKE_OEMS_PROGRESS_LOG", str(tmp_path / "progress.log"))
    monkeypatch.setenv("FAKE_OEMS_ARGV_LOG", str(tmp_path / "argv.log"))
    xml = _probe_xml(tmp_path, "a")
    assert probe_run(exe, 3, xml) == (80.0, 4.25e-14)  # 500 dropped; 80, 84, 77 within 10 % of 80
    printed = _printed(tmp_path / "progress.log")
    assert len(set(printed)) == 1 and 4 <= len(printed) < 40, printed  # killed: MAX_STEPS / 200 lines otherwise
    assert not alive(printed[0])
    assert _starts(log) == [1] and _setups(log) == []
    assert (tmp_path / "argv.log").read_text().split() == ["--numThreads=3"]
    assert (xml.parent / "port_ut_0").is_file()  # it ran in the XML's directory
    assert _probe_cached(exe, 3, xml) == (80.0, 4.25e-14)
    assert openems_dt(exe, xml, threads=3) == 4.25e-14 and _setups(log) == []  # the run's time step: no set-up
    assert probe_run(exe, 3, xml) == (80.0, 4.25e-14) and _starts(log) == [1]
    monkeypatch.setattr(runner, "_SPEED_CACHE", {})
    monkeypatch.setattr(runner, "_DT_CACHE", {})
    assert probe_run(exe, 3, xml) == (80.0, 4.25e-14) and _starts(log) == [1] and _setups(log) == []
    assert (cache_dir() / "fullwave" / "speed.json").is_file()
    assert probe_run(exe, 2, xml) == (80.0, 4.25e-14) and _starts(log) == [1, 1]


def test_probe_times_a_copy_whose_probes_sample_often(fake, tmp_path, monkeypatch):
    """openEMS looks at the clock only between its processing steps (its probes' samples, every Nyquist / 4 steps:
    9 s of the demo's Fast run, 20 s of Standard's, about 245 s of Fine's), so a progress line comes once 4 s have
    passed only if those steps are short. probe_run times a copy of the run's XML that differs only in its FDTD
    element's OverSampling (PROBE_OVERSAMPLING, replacing one already there): the same mesh, materials, walls and
    time step, its probes sampled every few steps. The copy is written beside the XML and removed after the probe;
    the caches are keyed by the run's XML, not the copy."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS", "live:0.999:0.001")
    seen = tmp_path / "seen"
    seen.mkdir()
    monkeypatch.setenv("FAKE_OEMS_XML_DIR", str(seen))
    assert runner.PROBE_OVERSAMPLING >= 1024
    xml = _probe_xml(tmp_path, "a")
    probe_run(exe, 2, xml)
    timed = (seen / "run_1.xml").read_bytes()
    assert timed == xml.read_bytes().replace(b"<FDTD ", b'<FDTD OverSampling="%d" ' % runner.PROBE_OVERSAMPLING, 1)
    assert sorted(f.name for f in xml.parent.glob("*.xml")) == ["sim.xml"]  # the copy removed
    assert _probe_cached(exe, 2, xml) == (55.5, 5e-14)
    other = _probe_xml(tmp_path, "b", r_t=0.25)
    other.write_bytes(other.read_bytes().replace(b"<FDTD ", b'<FDTD OverSampling="2" ', 1))
    probe_run(exe, 2, other)
    timed = (seen / "run_1.xml").read_bytes()
    assert timed.count(b"OverSampling=") == 1 and b'OverSampling="%d"' % runner.PROBE_OVERSAMPLING in timed


def test_probe_scattered_readings_give_their_median_uncached(fake, tmp_path, monkeypatch):
    """Readings that do not agree: openEMS is killed after PROBE_MAX_READINGS kept readings, their median is the
    speed for this estimate only, not cached (one disturbed timing is never kept): the next probe times openEMS
    again. The time step is openEMS's all the same: cached."""
    exe, log = fake
    monkeypatch.setenv("FAKE_OEMS", "live:0.999:0.001")
    monkeypatch.setenv("FAKE_OEMS_SPEEDS", "500,60,80,100,70,120,90,10")
    monkeypatch.setenv("FAKE_OEMS_PROGRESS_LOG", str(tmp_path / "progress.log"))
    xml = _probe_xml(tmp_path, "a")
    assert probe_run(exe, 2, xml) == (85.0, 5e-14)  # the median of 60, 80, 100, 70, 120, 90: no three agree
    printed = _printed(tmp_path / "progress.log")
    assert 7 <= len(printed) < 40 and not alive(printed[0]), printed
    assert _probe_cached(exe, 2, xml) == (None, 5e-14)
    assert probe_run(exe, 2, xml) == (85.0, 5e-14) and _starts(log) == [1, 1]


@pytest.mark.parametrize(("mode", "steps", "want"), [
    ("ok", None, 2000 * 1000 / 0.5 / 1e6),  # one progress line (dropped): the end-of-run line's 2000 steps in 0.5 s
    ("live:0.9:0", 300, 300 * 1000 / 0.5 / 1e6),  # two lines, one kept: the end-of-run line's
    ("live:0.9:0", 500, 65.0),  # three lines, two kept (60, 70): their median
])
def test_probe_of_a_run_that_ends_by_itself(fake, tmp_path, monkeypatch, mode, steps, want):
    """A run that ends by itself before PROBE_READINGS readings agree (a tiny mesh, its end criterion; here the
    fake): with fewer than 2 kept readings its speed is openEMS's end-of-run line, "Time for N iterations with C
    cells : T sec", C N / T (its start-up inside: such a run is short); with 2 or more their median. Neither is
    cached."""
    exe, log = fake
    monkeypatch.setenv("FAKE_OEMS", mode)
    monkeypatch.setenv("FAKE_OEMS_SPEEDS", "500,60,70")
    xml = _probe_xml(tmp_path, "a")
    if steps is not None:
        _set_max_steps(xml, steps)
    assert probe_run(exe, 1, xml) == (pytest.approx(want, rel=1e-12), 5e-14)
    assert _probe_cached(exe, 1, xml) == (None, 5e-14)
    probe_run(exe, 1, xml)
    assert _starts(log) == [1, 1]


def test_probe_cancel_and_timeout(fake, tmp_path, monkeypatch):
    """The probe's openEMS runs as every other openEMS of a check (_run_child, its own process group): a cancel kills
    it at once (FullwaveError "cancelled"), and one still running PROBE_TIMEOUT_S after its start (wall clock) is
    killed with an error that says so. Nothing is cached, neither the speed nor the time step."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS", "hang")  # prints its time step, then no progress line: hangs
    pids = tmp_path / "pids.txt"
    xml = _probe_xml(tmp_path, "a")
    cancel = threading.Event()
    got: list = []
    th = threading.Thread(target=lambda: got.append(_raises(lambda: probe_run(exe, 2, xml, cancel))))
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
    assert _probe_cached(exe, 2, xml) == (None, None)
    pids.unlink()
    monkeypatch.setattr(runner, "PROBE_TIMEOUT_S", 0.5)
    t0 = time.monotonic()
    with pytest.raises(FullwaveError, match=r"sim\.xml.*still running after 0\.5 s: killed"):
        probe_run(exe, 2, xml)
    assert time.monotonic() - t0 < 10 and not alive(int(pids.read_text().split()[0]))
    assert _probe_cached(exe, 2, xml) == (None, None)


def _raises(fn):
    try:
        fn()
    except Exception as e:  # noqa: BLE001 - the test looks at what was raised
        return e
    return None


def test_probe_without_a_time_step_or_a_speed(fake, tmp_path, monkeypatch):
    """No time step printed: a FullwaveError with openEMS's output, as openems_dt's. openEMS failing (no speed, a
    non-zero exit): one naming the XML, with the exit code and the tail of its error output. Nothing cached."""
    exe, _log = fake
    xml = _probe_xml(tmp_path, "a")
    monkeypatch.setenv("FAKE_OEMS", "nodt")
    with pytest.raises(FullwaveError, match="printed no time step") as err:
        probe_run(exe, 1, xml)
    assert "setup error 3" in str(err.value)
    monkeypatch.setenv("FAKE_OEMS", "crash")
    with pytest.raises(FullwaveError, match=r"sim\.xml.*exit code 1") as err:
        probe_run(exe, 1, xml)
    assert "stderr line 30" in str(err.value) and "stderr line 10\n" not in str(err.value) + "\n"
    assert _probe_cached(exe, 1, xml) == (None, None)


def test_estimate_takes_the_probe_of_its_run_xml(fake, tmp_path, monkeypatch):
    """estimate_check's speed and time step are probe_run's on the XML of the excitation's run (_write_run_xml: the
    bytes the run's openems_dt hashes), in a directory of its own removed after it (_remove_tree), with the check's
    threads; the speed is taken as probed (no per-preset factor). The run of that excitation then needs no set-up for
    its time step."""
    exe, log = fake
    monkeypatch.setenv("FAKE_OEMS", "live:0.999:0.001")
    monkeypatch.setenv("FAKE_OEMS_DT", "4.5e-14")
    monkeypatch.setenv("FAKE_OEMS_SPEEDS", "500,47.25,47.25,47.25")
    monkeypatch.setenv("FAKE_OEMS_ARGV_LOG", str(tmp_path / "argv.log"))
    seen = tmp_path / "seen"
    seen.mkdir()
    monkeypatch.setenv("FAKE_OEMS_XML_DIR", str(seen))
    removed: list = []
    real_remove = runner._remove_tree
    monkeypatch.setattr(runner, "_remove_tree", lambda p: (removed.append(p), real_remove(p)))
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    s = FwSettings(r_t=0.5, f_top=F_TOP, f_lo=F_TOP / 20)
    e = estimate_check(exe, 3, m, mesh, s, "quick", load=1, time_limit_s=None)
    assert e.dt == 4.5e-14 and e.mcells_per_s == 47.25 and e.steps == steps_for(s.f_lo, 4.5e-14)
    setup = SETUPS_PER_RUN * SETUP_S_PER_CELL * mesh.cells
    assert e.seconds == pytest.approx(mesh.cells * e.steps / 47.25e6 + setup)
    _write_run_xml(tmp_path / "want.xml", m, mesh, s, 1)  # the run's XML, timed with its probes sampled more often
    want = (tmp_path / "want.xml").read_bytes()
    assert (seen / "run_1.xml").read_bytes() == want.replace(b"<FDTD ", b'<FDTD OverSampling="%d" '
                                                              % runner.PROBE_OVERSAMPLING, 1)
    assert _starts(log) == [1] and _setups(log) == []
    assert (tmp_path / "argv.log").read_text().split() == ["--numThreads=3"]
    assert len(removed) == 1 and Path(removed[0]).name.startswith("copperem-probe-") and not Path(removed[0]).exists()
    monkeypatch.setenv("FAKE_OEMS", "ok")
    run_excitations(exe, m, mesh, s, [1], cache=FwCache(), threads=1, progress=lambda e: None,
                    cancel=threading.Event(), workroot=tmp_path / "runs")
    assert _setups(log) == [] and _starts(log) == [1, 1]


def test_the_block_calibration_is_gone():
    """The estimate's speed is the run's own (probe_run): the block calibration and the per-preset factor that
    corrected its bias are gone (CI fix 3, R-CI.3)."""
    for name in ("calibrate", "calibration_block", "debye_load", "SPEED_FACTOR", "CALIBRATION_TIMEOUT_S", "_timed",
                 "_calibration_xml", "_cal_key", "_CAL", "_cal_file"):
        assert not hasattr(runner, name), name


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


def _timed(exe: OpenEms, threads: int, xml: Path) -> tuple[int, float, float]:
    """(steps, cells, s): openEMS's own timing of its stepping loop on `xml` (its end-of-run line "Time for N
    iterations with C cells : T sec"), openEMS run in the XML's directory; an independent timing of a run XML for
    test_probe_is_the_demo_runs_own_speed."""
    run = subprocess.run([str(Path(exe.path).resolve()), xml.name, f"--numThreads={int(threads)}"], cwd=xml.parent,
                         capture_output=True, text=True, errors="replace", timeout=600, stdin=subprocess.DEVNULL,
                         check=False)
    got = next((mm for line in run.stdout.splitlines() if (mm := runner._TIMED.match(line.strip()))), None)
    assert run.returncode == 0 and got is not None, run.stdout[-3000:] + run.stderr[-3000:]
    return int(got.group(1)), float(got.group(2)), float(got.group(3))


@pytest.mark.openems
def test_probe_is_the_demo_runs_own_speed(tmp_path, monkeypatch, demo_board, demo_spec_2d, demo_pdn_2d):
    """CI fix 3 (R-CI.3): the speed the estimate takes (_speed_and_dt: probe_run on the run's own XML, its probes
    sampled more often) is the demo's Fast quick check's own, within 15 %: the same run XML, as it is, timed
    independently here by the slope between 300 and 1500 steps (cells x steps between them over the time between
    them, openEMS's start-up cancelling; the median of two slopes). The block calibration it replaces read 1.00x the
    run's speed locally and 1.35x on GitHub's CPU. The probe's time step is the run XML's own (openEMS's set-up of
    the XML as it is, the cache emptied first)."""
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
    mcps, dt = runner._speed_and_dt(exe, 4, m, mesh, s, load)
    for n in (300, 1500):
        (tmp_path / f"run_{n}").mkdir()
        runner._write_run_xml(tmp_path / f"run_{n}" / "sim.xml", m, mesh, s, load)
        runner._set_max_steps(tmp_path / f"run_{n}" / "sim.xml", n)
    monkeypatch.setattr(runner, "_DT_CACHE", {})
    runner._dt_file().unlink()
    assert openems_dt(exe, tmp_path / "run_300" / "sim.xml") == dt
    slopes = []
    for _ in range(2):
        (n1, cells, t1), (n2, _, t2) = (_timed(exe, 4, tmp_path / f"run_{n}" / "sim.xml") for n in (300, 1500))
        slopes.append(cells * (n2 - n1) / (t2 - t1) / 1e6)
    print(f"probe {mcps:.1f} MC/s, slopes {slopes}")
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
