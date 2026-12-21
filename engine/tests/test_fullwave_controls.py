"""Run-time controls of the full-wave check (spec §6.7): the ring-down stop (a run ends once its port signals are
RINGDOWN_STOP_DB below their peak, openEMS stopped through its ABORT file), the f_lo rule on the record obtained
(§6.5), the wall-clock time limit of a check (each run's share of what is left; a run reaching it is stopped the same
way and counts only above its f_lo), the 2D model's prediction of the ring-down, and the estimate per preset with the
default preset. A fake executable stands in for openEMS (test_fullwave_runner.FAKE)."""

from __future__ import annotations

import json
import math
import threading
import time
from dataclasses import replace

import numpy as np
import pytest
from emsolver.pdn.fullwave import FullwaveError, runner
from emsolver.pdn.fullwave.cache import FwCache
from emsolver.pdn.fullwave.geometry import build_fw_model
from emsolver.pdn.fullwave.mesh import build_mesh
from emsolver.pdn.fullwave.post import (
    F_LO_PER_T,
    F_LO_PER_T_CAP,
    F_LO_PER_T_RINGDOWN,
    RINGDOWN_STOP_DB,
    RINGDOWN_WINDOW,
    RUN_FILE,
    FwRun,
    f_lo_rule,
    read_run,
    ringdown_at,
)
from emsolver.pdn.fullwave.presets import PRESET_NAMES
from emsolver.pdn.fullwave.runner import (
    TIME_LIMIT_S,
    CheckEstimate,
    FwSettings,
    default_preset,
    estimate_check,
    predict_ringdown,
    run_excitations,
    steps_for,
)
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.ports import find_ports
from test_fullwave_geometry import SPEC, _board, _model
from test_fullwave_runner import _run_dirs, _starts, make_fake

F_TOP = 1e9
MCPS = 1000.0  # test_estimate_check_per_preset's calibrated speed: three runs well within TIME_LIMIT_S


@pytest.fixture
def fake(tmp_path, monkeypatch):
    return make_fake(tmp_path, monkeypatch)


# ---- the ring-down stop on records ---------------------------------------------------------------------------------

def _record(t, u, i=None):
    u = np.atleast_2d(u)
    return t, u, u if i is None else np.atleast_2d(i)


def test_ringdown_at_a_decaying_ring():
    """A ring decaying at 10 dB/ns (every port, u and i alike): RINGDOWN_STOP_DB down at 5 ns. The stop holds once
    the last RINGDOWN_WINDOW of the record (by time) is that far below the peak so far: at 5 / (1 - window) ns,
    within a sample."""
    h = 1e-12
    t = np.arange(0, 20e-9, h)
    env = 10 ** (-10 * t / 1e-9 / 20)
    u = np.stack([env * np.cos(2 * np.pi * 3e9 * t), 0.5 * env * np.sin(2 * np.pi * 3e9 * t)])
    got = ringdown_at(*_record(t, u))
    t50 = RINGDOWN_STOP_DB / 10 * 1e-9
    assert got == pytest.approx(t50 / (1 - RINGDOWN_WINDOW), abs=5e-12 + 1e-12 / (1 - RINGDOWN_WINDOW))
    assert ringdown_at(*_record(t[t < 4.5e-9], u[:, t < 4.5e-9])) is None  # not yet


def test_ringdown_needs_every_signal_down():
    """The voltages down but a current not (the port cell's displacement current rings longer, Task 18): no stop
    until the currents are down too; a ring that keeps its amplitude never stops; a record that is all zero never
    stops (no peak)."""
    t = np.arange(0, 10e-9, 2e-12)
    fast = np.exp(-t / 0.2e-9) * np.cos(2 * np.pi * 2e9 * t)
    slow = np.exp(-t / 1.0e-9) * np.cos(2 * np.pi * 2e9 * t)
    assert ringdown_at(t, fast[None], slow[None]) == pytest.approx(ringdown_at(t, slow[None], slow[None]), rel=1e-3)
    assert ringdown_at(t, fast[None], fast[None]) < ringdown_at(t, fast[None], slow[None])
    steady = np.cos(2 * np.pi * 0.3e9 * t)
    assert ringdown_at(t, steady[None], steady[None]) is None
    zero = np.zeros_like(t)
    assert ringdown_at(t, zero[None], zero[None]) is None


def test_ringdown_not_fooled_by_a_slow_zero_crossing():
    """A slow ring at -20 dB still under way (period 10 ns) passes through zero: the window (RINGDOWN_WINDOW of the
    elapsed time) around that crossing is not below -50 dB, so no stop there."""
    t = np.arange(0, 12e-9, 2e-12)
    pulse = np.exp(-(((t - 1e-9) / 0.2e-9) ** 2))
    slow = 0.1 * np.sin(2 * np.pi * 0.1e9 * (t - 10e-9)) * (t > 1.5e-9)  # crosses zero at 10 ns
    assert ringdown_at(t, (pulse + slow)[None], (pulse + slow)[None]) is None


# ---- the f_lo rule -------------------------------------------------------------------------------------------------

def test_f_lo_rule_by_how_the_record_ended():
    """§6.5 on the record obtained: a run to its bound or its end criterion, F_LO_PER_T / t_end (as before); a
    rung-down record (stopped on the ring-down), F_LO_PER_T_RINGDOWN / t_end, a lower f_lo; a time-capped one,
    F_LO_PER_T_CAP / t_end, conservative. Never below the Debye fit's band (f_fit), when known."""
    t_end = 10e-9
    assert F_LO_PER_T_RINGDOWN < F_LO_PER_T <= F_LO_PER_T_CAP
    assert f_lo_rule(t_end, "max_steps") == f_lo_rule(t_end, "end_db") == F_LO_PER_T / t_end
    assert f_lo_rule(t_end, "ringdown") == F_LO_PER_T_RINGDOWN / t_end
    assert f_lo_rule(t_end, "time_cap") == F_LO_PER_T_CAP / t_end
    assert f_lo_rule(t_end, "ringdown", f_fit=500e6) == 500e6
    assert f_lo_rule(t_end, "ringdown", f_fit=1e6) == F_LO_PER_T_RINGDOWN / t_end
    run = FwRun(("A",), 0, np.arange(3) * 1e-12, np.ones((1, 3)), np.ones((1, 3)), 1e-12, 10_000, "ringdown",
                f_fit=30e6)
    assert run.f_lo == f_lo_rule(10e-9, "ringdown", 30e6)
    with pytest.raises(ValueError, match="unknown"):
        f_lo_rule(t_end, "stopped")


# ---- the runner: ring-down stop, time limit, abort ------------------------------------------------------------------

@pytest.fixture
def quick(monkeypatch):
    """Poll the probe files often (the tests' runs last a second or two), and a set-up estimate to match (the fake
    sets up at once)."""
    monkeypatch.setattr(runner, "WATCH_S", 0.05)
    monkeypatch.setattr(runner, "ABORT_GRACE_S", 1.0)
    monkeypatch.setattr(runner, "SETUP_S_PER_CELL", 1e-7)


def _settings(**kw):
    return FwSettings(r_t=0.5, f_top=F_TOP, f_lo=20e6, **kw)


def test_run_stops_on_ringdown(fake, tmp_path, monkeypatch, quick):
    """The runner watches the probe files while openEMS runs and, once every port's u and i are RINGDOWN_STOP_DB
    below their peak (ringdown_at), creates openEMS's ABORT file in the run's directory: openEMS stops gracefully,
    with every probe whole. The run ends "ringdown", well before its bound, its record reads back whole (read_run),
    and its f_lo follows the ring-down rule above the Debye fit's band."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS", "live:0.8:0.002")  # -1.94 dB a sample: -50 dB after 26 samples (520 steps)
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    s = _settings()
    t0 = time.monotonic()
    runs = run_excitations(exe, m, mesh, s, [0], cache=FwCache(tmp_path / "c"), threads=1, progress=lambda _: None,
                           cancel=threading.Event(), workroot=tmp_path / "w")
    assert time.monotonic() - t0 < 20
    run = runs[0]
    bound = steps_for(s.f_lo, 5e-14)
    assert run.ended == "ringdown" and 520 <= run.steps < bound // 10
    assert run.f_fit == s.f_lo and run.f_lo == f_lo_rule(run.t_end, "ringdown", s.f_lo)
    # the record is cut where the stop first held (the same on every machine, whenever the runner noticed it)
    assert ringdown_at(run.t, run.u, run.i) == run.t[-1] and run.steps == round(run.t[-1] / run.dt)
    t50 = math.log(10 ** (-RINGDOWN_STOP_DB / 20)) / math.log(0.8) * 20 * 5e-14  # -50 dB, 20 steps a sample
    assert run.t[-1] == pytest.approx(t50 / (1 - RINGDOWN_WINDOW), abs=2 * 20 * 5e-14)
    assert _run_dirs(tmp_path / "w") == []  # cached, its directory removed


class FakeClock:
    """runner._clock for the time-limit tests: a fake time that moves `step` s at every reading. The runner reads it
    at every poll of a run (about every 50 ms) and at every progress line, so a limit of minutes passes in about a
    second of real time whatever the machine's speed, and the bounds below hold exactly in fake time (Task 20a's
    review, Minor 10: real 1.5-4 s budgets with +-0.3-1 s tolerances could flake on CI)."""

    def __init__(self, step: float = 5.0, start: float = 1000.0):
        self.t, self.step = start, step
        self._lock = threading.Lock()

    def __call__(self) -> float:
        with self._lock:
            self.t += self.step
            return self.t

    def now(self) -> float:
        """The fake time, without moving it."""
        with self._lock:
            return self.t


@pytest.fixture
def clock(monkeypatch):
    """The fake clock, with the tail of a stopped run in its time: a reading is 5 fake s and about 50 ms of real
    time, so openEMS's grace to stop on ABORT and the post-processing reserve are scaled with it (ABORT_GRACE_S 30
    fake s, six polls; POST_S 20 fake s)."""
    c = FakeClock()
    monkeypatch.setattr(runner, "_clock", c)
    monkeypatch.setattr(runner, "ABORT_GRACE_S", 30.0)
    monkeypatch.setattr(runner, "POST_S", 20.0)
    return c


def test_run_stopped_by_its_share_of_the_time_limit(fake, tmp_path, monkeypatch, quick, clock):
    """A check with a time limit: each run gets the time left over the runs left (its share). A run that has not rung
    down when its share is up is stopped the same way (ABORT); it ends "time_cap", counts only above the
    conservative f_lo of its simulated time (F_LO_PER_T_CAP / t_end), records its share, and the whole check is back
    within its limit (the tail of each run, runner.tail_s(), is kept inside its share)."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS", "live:0.999:0.01")  # barely decays: only the time limit stops it
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    names = [n for n, _, _ in m.ports]
    limit = 600.0
    t0 = clock.now()
    runs = run_excitations(exe, m, mesh, _settings(), [0, 1], cache=FwCache(tmp_path / "c"), threads=1,
                           progress=lambda _: None, cancel=threading.Event(), workroot=tmp_path / "w",
                           time_limit_s=limit, started=t0)
    assert clock.now() - t0 <= limit
    assert [r.ended for r in runs] == ["time_cap", "time_cap"] and len(names) >= 2
    assert runs[0].budget_s == pytest.approx((limit - clock.step) / 2)  # one reading of the clock before it
    assert runs[1].budget_s < limit - runs[0].budget_s + runner.tail_s()  # what was left, the first run's tail too
    assert runs[1].budget_s > limit - runs[0].budget_s - 2 * clock.step
    for r in runs:
        assert r.f_lo == f_lo_rule(r.t_end, "time_cap", 20e6) and r.f_lo > 20e6


def test_the_time_limit_is_hard_when_openems_ignores_abort(fake, tmp_path, monkeypatch, quick, clock):
    """The owner's limit is a hard bound on the whole check (ruling R20.2: "can't be more than that"): a run's
    deadline is its share less the tail (runner.tail_s(): the kill grace ABORT_GRACE_S, the wait for the killed
    group, the record's read and cache), so even an openEMS that ignores its ABORT file, killed ABORT_GRACE_S after
    it, leaves the check by its limit, with the error that says so."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS", "deaf:0.999:0.01")
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    limit = 300.0
    t0 = clock.now()
    with pytest.raises(FullwaveError, match="did not stop"):
        run_excitations(exe, m, mesh, _settings(), [0], cache=FwCache(tmp_path / "c"), threads=1,
                        progress=lambda _: None, cancel=threading.Event(), workroot=tmp_path / "w",
                        time_limit_s=limit, started=t0)
    assert clock.now() - t0 <= limit


def test_the_time_step_set_up_is_inside_the_time_limit(fake, tmp_path, monkeypatch, quick, clock):
    """openEMS's set-up for a run's time step (openems_dt, one openEMS set-up per uncached XML: every excitation after
    the first in a full check) counts against the run's share too (Task 20a re-review 1, Minor 2: it ran before the
    deadline existed): a set-up still going at the run's deadline is killed and the check fails within its limit,
    saying so, instead of overrunning it by that set-up."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS", "setuphang")
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    limit = 300.0
    t0, wall = clock.now(), time.monotonic()
    with pytest.raises(FullwaveError, match=r"time step.*deadline.*time limit"):
        run_excitations(exe, m, mesh, _settings(), [0], cache=FwCache(tmp_path / "c"), threads=1,
                        progress=lambda _: None, cancel=threading.Event(), workroot=tmp_path / "w",
                        time_limit_s=limit, started=t0)
    assert clock.now() - t0 <= limit and time.monotonic() - wall < 20


def test_a_check_has_the_time_limit_by_default(fake, tmp_path, monkeypatch, quick, clock):
    """No check runs past its limit (spec §6.7): run_excitations without a time_limit_s has TIME_LIMIT_S (45 min),
    each run's share in its record and its progress; only an explicit None runs without one (the validation cases,
    whose records are of the mesh, not of the time)."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS", "live:0.8:0.002")
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    kw = {"threads": 1, "cancel": threading.Event(), "workroot": tmp_path / "w"}
    events = []
    (run,) = run_excitations(exe, m, mesh, _settings(), [0], cache=FwCache(tmp_path / "a"), progress=events.append,
                             **kw)
    assert run.budget_s == pytest.approx(TIME_LIMIT_S - clock.step)
    assert [e["budget_s"] for e in events if "step" in e] and all(
        e["budget_s"] == run.budget_s for e in events if "step" in e)
    (free,) = run_excitations(exe, m, mesh, _settings(), [0], cache=FwCache(tmp_path / "b"), progress=lambda _: None,
                              time_limit_s=None, **kw)
    assert free.budget_s is None and free.ended == "ringdown"


def test_eta_within_the_time_limit(fake, tmp_path, monkeypatch, quick, clock):
    """A run's progress counts its time to go (eta_s) to its bound, which a ring-down or time-limited run never
    reaches: under a time limit it is at most the time left before the limit."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS", "live:0.999:0.01")
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    events = []
    t0 = clock.now()
    run_excitations(exe, m, mesh, _settings(), [0], cache=FwCache(tmp_path / "c"), threads=1, progress=events.append,
                    cancel=threading.Event(), workroot=tmp_path / "w", time_limit_s=200.0, started=t0)
    etas = [e["eta_s"] for e in events if e.get("eta_s") is not None]
    assert etas and max(etas) <= 200.0 - clock.step


def test_time_capped_runs_reused_only_within_their_share(fake, tmp_path, monkeypatch, quick, clock):
    """A time-capped record is cached with its share: a later check reuses it if its own share is no larger (it
    could do no better), and runs it again with a larger limit or none."""
    exe, log = fake
    monkeypatch.setenv("FAKE_OEMS", "live:0.999:0.01")
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    cache = FwCache(tmp_path / "c")
    kw = {"cache": cache, "threads": 1, "progress": lambda _: None, "cancel": threading.Event(),
          "workroot": tmp_path / "w"}
    first = run_excitations(exe, m, mesh, _settings(), [0], time_limit_s=150.0, **kw)[0]
    assert first.ended == "time_cap" and len(_starts(log)) == 1
    again = run_excitations(exe, m, mesh, _settings(), [0], time_limit_s=150.0, **kw)[0]
    assert len(_starts(log)) == 1 and again.steps == first.steps
    longer = run_excitations(exe, m, mesh, _settings(), [0], time_limit_s=300.0, **kw)[0]
    assert len(_starts(log)) == 2 and longer.budget_s > first.budget_s


def test_no_time_left_for_a_run(fake, tmp_path, monkeypatch, quick, clock):
    """No check runs past its limit: when the time left cannot hold a run's set-up and its tail (runner.tail_s()),
    the check stops before starting it with a FullwaveError naming the time limit; the runs finished before stay in
    the cache."""
    exe, log = fake
    monkeypatch.setenv("FAKE_OEMS", "live:0.999:0.01")
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    limit = 2 * runner.tail_s() + 40.0
    with pytest.raises(FullwaveError, match="time limit"):  # 2 runs, each share under its tail
        run_excitations(exe, m, mesh, _settings(), [0, 1], cache=FwCache(tmp_path / "c"), threads=1,
                        progress=lambda _: None, cancel=threading.Event(), workroot=tmp_path / "w",
                        time_limit_s=limit, started=clock.now() - 60.0)
    assert _starts(log) == []


def test_run_record_says_why_it_stopped(fake, tmp_path, monkeypatch, quick):
    """run.json records how the run ended (openEMS's own "max. number of timesteps" warning after an abort is not
    taken for it) and the share it had."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS", "live:0.8:0.002")
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    work = tmp_path / "run"
    work.mkdir()
    runner._write_run_xml(work / "sim.xml", m, mesh, _settings(), 0)
    runner._set_max_steps(work / "sim.xml", 20_000)
    runner.run_excitation(exe, work / "sim.xml", work, 1, lambda _: None, threading.Event(),
                          stop_db=RINGDOWN_STOP_DB, ports=len(m.ports), deadline=time.monotonic() + 30, budget_s=30.0)
    info = json.loads((work / RUN_FILE).read_text())
    assert info["ended"] == "ringdown" and info["budget_s"] == 30.0 and (work / runner.ABORT_FILE).exists()
    run = read_run(work, [n for n, _, _ in m.ports], 0)
    assert run.ended == "ringdown" and run.budget_s == 30.0


def test_stop_settings_in_the_cache_key():
    """A run with the ring-down stop is another record than one to its bound: the stop is in the key; a run without it
    (stop_db None, the recorded validation runs) keeps the key it had."""
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    plain = FwCache.key(m, mesh, 0.5, F_TOP, f_lo=20e6)
    assert FwCache.key(m, mesh, 0.5, F_TOP, f_lo=20e6, stop_db=None) == plain
    assert FwCache.key(m, mesh, 0.5, F_TOP, f_lo=20e6, stop_db=RINGDOWN_STOP_DB) != plain


# ---- the ring-down predicted from the 2D model, the estimate, the default preset ------------------------------------

def test_predict_ringdown_of_a_series_rlc():
    """The 2D model's port ring-down: the check's pulse through R_t into Z_board with every other port in R_t, the
    port voltages and currents by inverse FFT, judged by the runner's own stop (post.ringdown_at: RINGDOWN_STOP_DB
    below the peak over the last RINGDOWN_WINDOW of the time elapsed), so the estimate's steps need no allowance for
    the window. One port, Z a series L C: with R_t the loop is a series RLC (alpha = R_t / 2L): the envelope falls
    8.69 alpha dB/s after the pulse, so the stop holds about at the pulse plus 50 dB at that rate, over 1 - window
    (within 20 %: the ring starts below the pulse's peak), and each 10 dB more takes 10 dB at that rate over
    1 - window (within 4 %; without the window it took 7.8 % less)."""
    l_, c_, r_t = 2e-9, 2e-9, 0.05
    alpha = r_t / (2 * l_)

    def zb(f):
        w = 2 * np.pi * np.asarray(f)
        return (1j * w * l_ + 1 / (1j * w * c_))[:, None, None]

    got = predict_ringdown(zb, 0, r_t, F_TOP)
    rate = 20 * math.log10(math.e) * alpha
    want = runner.pulse_length(F_TOP) + RINGDOWN_STOP_DB / rate
    assert got == pytest.approx(want / (1 - RINGDOWN_WINDOW), rel=0.2)
    more = predict_ringdown(zb, 0, r_t, F_TOP, db=RINGDOWN_STOP_DB + 10)
    assert more - got == pytest.approx(10 / rate / (1 - RINGDOWN_WINDOW), rel=0.04)


def _rlc(l_: float, c_: float):
    """zb of P uncoupled ports, each a series L C (a board resonance seen from its port)."""
    def zb(f, p=2):
        w = 2 * np.pi * np.asarray(f, dtype=float)
        z = np.zeros((len(w), p, p), dtype=complex)
        z[:, np.arange(p), np.arange(p)] = (1j * w * l_ + 1 / (1j * w * c_))[:, None]
        return z
    return zb


def test_estimate_check_per_preset(fake, tmp_path, monkeypatch, clock):
    """estimate_check: cells, openEMS's dt, steps per run to the predicted ring-down (predict_ringdown of the 2D
    model's zb, the runner's own stop), runs, cached runs, wall time (the calibration's speed, set-ups included,
    cached runs free), whether it fits the time limit, and the f_lo reachable within it: the ring-down rule when the
    runs fit, else the time-capped rule at each run's share. Without a prediction, the conservative bound (the run's
    max_steps, F_LO_PER_T / f_fit)."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS_DT", "1e-13")
    monkeypatch.setattr(runner, "calibrate", lambda *a, **k: MCPS)
    m, _ = _model(_board())
    m.strap_l = {}  # U1's stacked straps' loop: test_estimate_predicts_with_the_full_wave_ports_strap_loop
    mesh = build_mesh(m, F_TOP)
    p = len(m.ports)
    s = _settings()
    zb = _rlc(5e-9, 2e-9)
    cache = FwCache(tmp_path / "c")
    roomy = 3 * TIME_LIMIT_S  # Fine at the fake's speed: 3 runs of about 26 min, 33 with the margin
    e = estimate_check(exe, 1, m, mesh, s, "full", cache=cache, zb=lambda f: zb(f, p), time_limit_s=roomy)
    assert isinstance(e, CheckEstimate) and e.preset == "fine" and e.cells == mesh.cells and e.dt == 1e-13
    t_rd = runner.RINGDOWN_FACTOR["fine"] * predict_ringdown(lambda f: zb(f, p), 0, s.r_t, s.f_top)  # the factor
    assert e.ringdown_s == pytest.approx(t_rd) and t_rd > 20e-9
    assert e.steps == math.ceil(t_rd / 1e-13 - 1e-9) and e.runs == p and e.cached_runs == 0
    mcps = MCPS * runner.SPEED_FACTOR["fine"]  # the model is Fine's: its calibrated speed corrected (Task 20b)
    per_run = mesh.cells * e.steps / (mcps * 1e6) + runner.SETUPS_PER_RUN * runner.SETUP_S_PER_CELL * mesh.cells
    assert e.seconds == pytest.approx(e.runs * per_run, rel=1e-9)
    t_2d = predict_ringdown(lambda f: zb(f, p), 0, s.r_t, s.f_top)  # f_lo: the prediction without the factor
    assert e.fits and not e.capped
    assert e.f_lo == pytest.approx(f_lo_rule(math.ceil(t_2d / 1e-13 - 1e-9) * 1e-13, "ringdown", s.f_lo))
    # one excitation cached: it costs nothing
    key = FwCache.key(m, mesh, s.r_t, s.f_top, f_lo=s.f_lo, end_db=s.end_db, debye=s.debye, version=exe.version,
                      stop_db=s.stop_db)
    cache.put(key, 1, np.ones((p, 4)), np.ones((p, 4)), t=np.arange(4) * 1e-12, names=tuple(n for n, _, _ in m.ports),
              dt=1e-13, steps=30, ended="ringdown")
    e2 = estimate_check(exe, 1, m, mesh, s, "full", cache=cache, zb=lambda f: zb(f, p))
    assert e2.cached_runs == 1 and e2.seconds == pytest.approx((e.runs - 1) * per_run, rel=1e-9)
    # a limit the runs do not fit: capped, the f_lo of each run's share of the limit less its tail
    limit = e.seconds / 4
    e3 = estimate_check(exe, 1, m, mesh, s, "full", cache=FwCache(tmp_path / "c3"), zb=lambda f: zb(f, p),
                        time_limit_s=limit)
    assert not e3.fits and e3.capped and e3.seconds == pytest.approx(e.seconds)
    share = (limit - clock.step) / e3.runs - runner.tail_s()  # the estimate's own set-up took one clock reading
    steps_cap = (share - runner.SETUPS_PER_RUN * runner.SETUP_S_PER_CELL * mesh.cells) * mcps * 1e6 / mesh.cells
    assert e3.f_lo == pytest.approx(f_lo_rule(steps_cap * 1e-13, "time_cap", s.f_lo), rel=1e-6)
    # quick: one run; no prediction: the bound
    e4 = estimate_check(exe, 1, m, mesh, s, "quick", load=0, cache=FwCache(tmp_path / "c4"))
    assert e4.runs == 1 and e4.steps == steps_for(s.f_lo, 1e-13) and e4.ringdown_s is None


def test_estimate_predicts_with_the_full_wave_ports_strap_loop(fake, tmp_path, monkeypatch):
    """The full-wave's stacked-strap ports have a residual loop of their own (FwModel.strap_l), which compare adds to
    the 2D ports; the ring-down is predicted with it too: zb + j w strap_l on each such port. On the demo board the
    2D model without it predicted the ring-down 12 % early (20.7 ns against 23.5 ns measured on Fast); with it
    24.0 ns (Task 20a fix 1). A longer loop through R_t rings longer (alpha = R_t / 2L)."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS_DT", "1e-13")
    monkeypatch.setattr(runner, "calibrate", lambda *a, **k: MCPS)
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    p = len(m.ports)
    names = [n for n, _, _ in m.ports]
    m.strap_l = {names[0]: 2e-9}
    zb = _rlc(2e-9, 2e-9)
    s = _settings()
    e = estimate_check(exe, 1, m, mesh, s, "quick", load=0, zb=lambda f: zb(f, p), cache=FwCache(tmp_path / "c"))

    def with_loop(f):
        z = zb(f, p)
        z[:, 0, 0] += 2j * np.pi * np.asarray(f) * 2e-9
        return z

    k = runner.RINGDOWN_FACTOR[m.preset]  # test_ringdown_factor_never_short
    assert e.ringdown_s == pytest.approx(k * predict_ringdown(with_loop, 0, s.r_t, s.f_top))
    assert e.ringdown_s > 1.5 * k * predict_ringdown(lambda f: zb(f, p), 0, s.r_t, s.f_top)


def test_fits_keeps_a_margin(fake, tmp_path, monkeypatch, clock):
    """fits (and so default_preset) keeps runner.FIT_MARGIN over the estimate (the calibration scatters +-15 %
    between sessions, the predicted ring-down a few %; Task 20a's review, Important 3: an over-optimistic "fits"
    ends in a time-capped run whose f_lo is 5x higher): each run, FIT_MARGIN x its estimate, within its share of the
    limit less its tail (runner.tail_s()). A run that would fit only without the margin keeps its f_lo (it is
    expected to finish); one that would not is capped, its f_lo the time-capped rule on the steps its share holds,
    counting the time already spent since `started` (the 2D run, the models, the estimate itself)."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS_DT", "1e-13")
    monkeypatch.setattr(runner, "calibrate", lambda *a, **k: MCPS)
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    s = _settings()

    def est(limit, **kw):
        return estimate_check(exe, 1, m, mesh, s, "quick", load=0, time_limit_s=limit, **kw)

    base = est(None)
    assert base.fits and runner.FIT_MARGIN >= 1.2
    tight = est(base.seconds * 1.1 + runner.tail_s())  # it would fit without the margin
    assert not tight.fits and tight.capped and tight.f_lo == base.f_lo
    assert est(base.seconds * runner.FIT_MARGIN + runner.tail_s() + clock.step + 1.0).fits  # its set-up: a reading
    setup = runner.SETUPS_PER_RUN * runner.SETUP_S_PER_CELL * mesh.cells

    def capped_f_lo(left):
        mcps = MCPS * runner.SPEED_FACTOR["fine"]  # the model is Fine's (Task 20b's correction)
        return f_lo_rule((left - runner.tail_s() - setup) * mcps * 1e6 / mesh.cells * 1e-13, "time_cap", s.f_lo)

    short = base.seconds / 2 + runner.tail_s()
    e = est(short)
    assert not e.fits and e.f_lo == pytest.approx(capped_f_lo(short - clock.step), rel=1e-9)
    assert e.f_lo > 1.5 * base.f_lo
    # 100 s already spent (and the one reading of the clock the estimate takes): less left, a higher f_lo
    spent = est(short, started=clock.now() - 100.0)
    assert spent.f_lo == pytest.approx(capped_f_lo(short - 100.0 - clock.step), rel=1e-9) and spent.f_lo > e.f_lo


def test_estimate_counts_its_own_set_up(fake, tmp_path, monkeypatch, clock):
    """estimate_check's own set-up (the calibration and openEMS's time step, up to about 20 s uncached on Fine) is
    time the check has spent: what is left of the limit is read after it (Task 20a re-review 1, Minor 3: it was read
    before, so an estimate made with started None counted none of it)."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS_DT", "1e-13")

    def slow_calibration(*a, **k):
        clock.t += 200.0  # the calibration takes 200 s
        return MCPS

    monkeypatch.setattr(runner, "calibrate", slow_calibration)
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    s = _settings()
    base = estimate_check(exe, 1, m, mesh, s, "quick", load=0, time_limit_s=None)
    limit = base.seconds * runner.FIT_MARGIN + runner.tail_s() + 100.0  # fits only if the 200 s are not counted
    e = estimate_check(exe, 1, m, mesh, s, "quick", load=0, time_limit_s=limit)
    assert not e.fits


def test_one_estimate_api():
    """One estimate API, the one the RPC's pdn.fullwave.estimate uses (task-20-brief.md): estimate_check, per preset.
    The Task 18 estimate() and estimate_for() are gone (Task 20a's review, Important 4: estimate_check repeated their
    set-up and seconds formula, and estimate_for had no caller)."""
    assert not hasattr(runner, "estimate_for") and not hasattr(runner, "estimate") and not hasattr(runner, "Estimate")
    # the RPC's {cells, steps, runs, seconds, f_lo_hz, cached_runs} and the preset choice's fits
    fields = set(CheckEstimate.__dataclass_fields__)
    assert {"cells", "steps", "runs", "seconds", "f_lo", "cached_runs", "fits", "preset"} <= fields


def _est(preset, seconds, limit=TIME_LIMIT_S):
    return CheckEstimate(preset, 1, 1e-13, 1, 1, 0, seconds, 1e8, seconds <= limit, 1e-9, seconds > limit, 100.0)


def test_default_preset_finest_validated_that_fits():
    """Spec §6.7: the default preset is the finest validated one that fits the time limit; default_preset gives
    (preset, why). When none fits, none is preselected (spec §6.7 as amended under R20.7; Task 20a re-review 2,
    Minor 2: it returned the quickest): (None, why), the why giving each validated preset's over-limit estimate."""
    ok = {"fast": True, "standard": True, "fine": True}

    def validated(name):
        return ok[name], "stub"

    ests = {"fast": _est("fast", 600), "standard": _est("standard", 1500), "fine": _est("fine", 20000)}
    assert default_preset(ests, validated)[0] == "standard"
    ok["standard"] = False
    assert default_preset(ests, validated)[0] == "fast"
    ests["fine"] = _est("fine", 2000)
    assert default_preset(ests, validated)[0] == "fine"
    over = {k: replace(v, seconds=s, fits=False, capped=True)
            for (k, v), s in zip(ests.items(), (2316.0, 4218.0, 31500.0))}
    ok.update(fast=True, standard=True, fine=True)
    name, why = default_preset(over, validated)
    assert name is None
    assert "none is preselected" in why and "fast 38.6 min" in why and "standard 70.3 min" in why
    assert "fine 525.0 min" in why


def test_default_preset_never_a_refused_or_unvalidated_one():
    """A preset whose model or mesh was refused (build_fw_model or build_mesh raised FullwaveError: check_shorts'
    "pick a finer preset") has no estimate, only its reason (a str in place of its CheckEstimate), and is never the
    default (Task 20a re-review 1, Minor 5: default_preset fell back on Fast even then); nor is an unvalidated one.
    When none fits, or none is left, (None, why): the why names each preset's over-limit estimate or reason, each
    labelled with its preset (a Fine validation reason has no prefix of its own: Task 20a re-review 2, nit)."""
    ok = {"fast": True, "standard": True, "fine": True}

    def validated(name):
        return ok[name], ("case 6: failed (stub)" if name == "fine" else f"{name} mesh preset: stub")

    shorted = "the fast mesh shorts VDD to GND: ... pick a finer preset"
    over = {"fast": shorted, "standard": _est("standard", 4000), "fine": _est("fine", 30000)}
    name, why = default_preset(over, validated)
    assert name is None and "standard 66.7 min" in why and "fine 500.0 min" in why and f"fast: {shorted}" in why
    fits = dict(over, standard=_est("standard", 1500))
    assert default_preset(fits, validated)[0] == "standard"
    ok["standard"] = False
    name, why = default_preset(fits, validated)
    assert name is None and "fine 500.0 min" in why and "standard mesh preset: stub" in why
    ok["fine"] = False
    name, why = default_preset(over, validated)
    assert name is None and shorted in why and "standard mesh preset: stub" in why
    assert "fine: case 6: failed (stub)" in why
    ok.update(fast=False, standard=True, fine=True)
    ests = {"fast": _est("fast", 600), "standard": _est("standard", 1500), "fine": _est("fine", 30000)}
    assert default_preset(ests, validated)[0] == "standard"  # no unvalidated Fast, even when it fits
    name, why = default_preset(dict(ests, standard=_est("standard", 4000)), validated)
    assert name is None and "fast mesh preset: stub" in why  # nor when nothing else fits
    name, why = default_preset({"standard": "refused", "fine": "refused too"}, validated)
    assert name is None and "fast: no estimate" in why


# ---- the progress ETA and the per-preset speed correction (Task 20b) ----------------------------------------------

def test_eta_excludes_cached_runs(fake, tmp_path, monkeypatch, quick):
    """A run's eta_s counts the runs still to make after it, not those the cache serves, and their openEMS set-ups
    (_setup_s each): in a full check of three ports, the third cached, the first run's ETA is its own steps to go
    plus one more run (its steps and set-ups), the last run's its own steps only. Each run to make first reports its
    set-up ("phase": "setup", before openEMS steps). Given the check's estimate (runner.CheckEstimate), a run is
    counted to the estimate's steps (its predicted ring-down) in place of its bound, and the set-up report has an
    ETA too: the runs to make, set-ups included, at the estimate's speed."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS", "live:0.8:0.002")  # rings down in about 30 samples (600 steps)
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    names = [n for n, _, _ in m.ports]
    setup = runner._setup_s(mesh)
    kw = {"threads": 1, "cancel": threading.Event(), "workroot": tmp_path / "w", "time_limit_s": None}
    cache = FwCache(tmp_path / "c")
    run_excitations(exe, m, mesh, _settings(), [2], cache=cache, progress=lambda _: None, **kw)  # port 2 cached
    events = []
    run_excitations(exe, m, mesh, _settings(), [0, 2, 1], cache=cache, progress=events.append, **kw)
    first = [e for e in events if e.get("run") == 1 and "step" in e]
    last = [e for e in events if e.get("run") == 3 and "step" in e]
    assert first and last
    for e in first:  # one run to make after it (port 1), not two
        assert e["eta_s"] == pytest.approx(e["s_per_step"] * ((e["steps"] - e["step"]) + e["steps"]) + setup)
    for e in last:
        assert e["eta_s"] == pytest.approx(e["s_per_step"] * (e["steps"] - e["step"]))
    assert [e for e in events if e.get("run") == 2] == [{"run": 2, "runs": 3, "excite": names[2], "cached": True}]
    setups = [e for e in events if e.get("phase") == "setup"]
    assert [(e["run"], e["excite"]) for e in setups] == [(1, names[0]), (3, names[1])]
    assert all(e["eta_s"] is None and "step" not in e for e in setups)  # no estimate: no pace before openEMS's
    # with the estimate: its steps (here 1000 a run) and speed
    est = runner.CheckEstimate("fine", mesh.cells, 5e-14, 1000, 3, 0, 0.0, 20e6, True, None, False, 50.0)
    events = []
    run_excitations(exe, m, mesh, _settings(), [0, 1], cache=FwCache(tmp_path / "c2"), progress=events.append,
                    estimate=est, **kw)
    per_run = setup + 1000 * mesh.cells / 50e6
    setups = [e for e in events if e.get("phase") == "setup"]
    assert [e["eta_s"] for e in setups] == pytest.approx([2 * per_run, per_run])
    run1 = [e for e in events if e.get("run") == 1 and "step" in e]
    assert [e for e in run1 if e["step"] <= 1000]
    for e in run1:  # past the estimate's 1000 steps (a slow ABORT, as on Windows) the end is unknown: None
        want = e["s_per_step"] * (1000 - e["step"] + 1000) + setup if e["step"] <= 1000 else None
        assert e["eta_s"] == (None if want is None else pytest.approx(want))


def test_eta_smooths_openems_pace(fake, tmp_path, monkeypatch):
    """openEMS's progress lines give its pace over the last few seconds, which jumps from one line to the next (the
    demo's Fast run read 94 to 136 steps/s on consecutive lines, its ETA 967 to 1372 s 20 s apart). A run's eta_s
    takes the pace smoothed over the run so far (runner.PACE_SMOOTH: an exponential average of the readings, the
    first reading as is)."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS", "live:0.97:0.001")
    monkeypatch.setenv("FAKE_OEMS_PACES", "1.0e-03,3.0e-03")
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    kw = {"threads": 1, "cancel": threading.Event(), "workroot": tmp_path / "w", "time_limit_s": None}
    events = []
    run_excitations(exe, m, mesh, _settings(), [0], cache=FwCache(tmp_path / "c"), progress=events.append, **kw)
    ran = [e for e in events if "step" in e]
    assert len(ran) >= 3 and {e["s_per_step"] for e in ran} == {1e-3, 3e-3}
    pace = None
    for e in ran:
        pace = e["s_per_step"] if pace is None else pace + runner.PACE_SMOOTH * (e["s_per_step"] - pace)
        assert e["eta_s"] == pytest.approx(pace * (e["steps"] - e["step"]))
    assert 0 < runner.PACE_SMOOTH < 1


def test_eta_unknown_past_the_estimate(fake, tmp_path, monkeypatch):
    """A run still going past the estimate's steps (its predicted ring-down: the demo's Fast run rang down 13 % past
    it in Task 20a) has no ETA (null) rather than 0: it runs on until it rings down, its bound or its share of the
    time limit, none of them known ahead."""
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS", "live:0.97:0.001")  # rings down 50 dB after about 3800 steps
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    kw = {"threads": 1, "cancel": threading.Event(), "workroot": tmp_path / "w", "time_limit_s": None}
    est = runner.CheckEstimate("fast", mesh.cells, 5e-14, 300, 1, 0, 0.0, 20e6, True, None, False, 50.0)
    events = []
    run_excitations(exe, m, mesh, _settings(), [0], cache=FwCache(tmp_path / "c"), progress=events.append,
                    estimate=est, **kw)
    ran = [e for e in events if "step" in e]
    assert [e["step"] for e in ran][:4] == [0, 200, 400, 600]
    assert all(e["eta_s"] is not None for e in ran if e["step"] <= 300)
    assert all(e["eta_s"] is None for e in ran if e["step"] > 300)


# Task 20a's measured speeds on the demo board, 4 threads (task-20a-report.md, item R20.8.1 "After the fix" and the
# run of that round): calibrate() of each preset's block, MC/s, and the preset's own run XML timed the same way
# (Fine's also as is, 52.3, and in its run-like block study, 57.0; Fast's also its full run's average, 92.2).
CAL_VS_RUN = {"fast": ((97.2, 98.1, 94.85), (97.7, 96.8, 92.2)),
              "standard": ((87.9, 85.5, 82.53), (104.6, 96.9, 100.8)),
              "fine": ((71.7, 70.8, 71.85), (53.9, 60.2, 57.0, 52.3))}


def test_fine_estimate_corrected_never_optimistic(fake, tmp_path, monkeypatch):
    """calibrate() reads Fine's run speed 1.24-1.37x high (its block is faster than Fine's run, unexplained: Task
    20a concern 1), so Fine's estimate read about 20 % short and its "fits" could be optimistic. estimate_check takes
    each preset's calibrated speed times runner.SPEED_FACTOR[preset]: Fine's makes its estimate at least the run's
    time on every measured pairing (never short), and so "fits" (FIT_MARGIN over it) never optimistic on any
    preset; Fast and Standard keep their calibrated speed (Fast's 24.3-min demo estimate against 25.3 measured is
    not made worse; Standard's errs long already)."""
    for name, (cal, run) in CAL_VS_RUN.items():
        k = runner.SPEED_FACTOR[name]
        assert max(cal) * k / min(run) <= runner.FIT_MARGIN, name  # "fits" never optimistic on any pairing
    assert max(CAL_VS_RUN["fine"][0]) * runner.SPEED_FACTOR["fine"] <= min(CAL_VS_RUN["fine"][1])  # never short
    assert runner.SPEED_FACTOR["fast"] == 1.0 and runner.SPEED_FACTOR["standard"] == 1.0
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS_DT", "1e-13")
    monkeypatch.setattr(runner, "calibrate", lambda *a, **k: 100.0)
    s = _settings()
    for preset in ("fast", "fine"):
        cavities, _ = find_cavities(_board(), "VDD", "GND")
        m = build_fw_model(_board(), SPEC, find_ports(_board(), SPEC, cavities, ["C1"])[0], preset=preset)
        mesh = build_mesh(m, F_TOP)
        e = estimate_check(exe, 1, m, mesh, s, "quick", load=0, time_limit_s=None)
        mcps = 100.0 * runner.SPEED_FACTOR[preset]
        assert e.mcells_per_s == pytest.approx(mcps)
        assert e.seconds == pytest.approx(mesh.cells * e.steps / (mcps * 1e6) + runner._setup_s(mesh))


# Task 20b fix round 1 (R20.13): predict_ringdown's steps against the cached full-wave records' (post.ringdown_at on
# each record: where the runner's stop holds), (predicted, actual) steps per run, the 2D model at 1ce1dc2 (after
# Tasks 20c/20d) with the full-wave ports' strap loop, as estimate_check takes it; no openEMS run
# (/tmp/t20b_fix1/rd_records.py). The demo's U1 quick check; cases 7 and 6, every excitation (case 6's "2D" side is
# its analytic reference). Fine's records of cases 6 and 7 ran to their bound: their ring-down read off the record.
RINGDOWN_VS_RUN = {
    "fast": {"demo U1": (168_872, 196_032), "7_lshape C1": (45_330, 34_768), "7_lshape U1": (44_190, 34_768),
             "7_slot C1": (31_200, 23_716), "7_slot U1": (31_200, 23_716), "6 P1": (7_826, 6_305),
             "6 P2": (7_130, 6_305)},
    "standard": {"demo U1": (196_051, 228_706), "7_lshape C1": (78_242, 63_112), "7_lshape U1": (76_273, 63_112),
                 "7_slot C1": (66_180, 52_208), "7_slot U1": (66_180, 52_208), "6 P1": (11_365, 9_118),
                 "6 P2": (10_355, 9_118)},
    "fine": {"7_lshape C1": (157_679, 124_285), "7_lshape U1": (153_712, 124_285), "7_slot C1": (104_612, 81_921),
             "7_slot U1": (104_612, 81_921), "6 P1": (29_171, 23_328), "6 P2": (26_578, 23_328)},
}


def test_ringdown_factor_never_short(fake, monkeypatch):
    """The 2D model's predicted ring-down was 14 % short on the demo (Task 20b's real run: 168,872 steps against
    196,032; Standard's record the same, 0.857) since Tasks 20c/20d lowered the 2D ports' loop inductance, and 13-32 %
    long on cases 6 and 7: the error follows the board (within 3 % from preset to preset on each), not the preset.
    estimate_check takes each run's predicted ring-down times runner.RINGDOWN_FACTOR[preset], 1.2 on every preset
    (ruling R20.14: a round margin over the worst record's 1.1666): no record's run is longer than its estimate's
    steps, on any preset. The factor is for the time (steps, seconds, fits) only: f_lo is the prediction's without it
    (Task 20b re-review 1, Minor 1: the factored ring-down promised an f_lo up to 1.54x below what the runs reach),
    the higher one, so never optimistic."""
    worst = max(act / pred for recs in RINGDOWN_VS_RUN.values() for pred, act in recs.values())
    assert worst == pytest.approx(228_706 / 196_051)
    for preset in PRESET_NAMES:
        k = runner.RINGDOWN_FACTOR[preset]
        assert k == 1.2 and worst < k, preset
        for name, (pred, act) in RINGDOWN_VS_RUN.get(preset, {}).items():
            assert k * pred >= act, (preset, name)
    exe, _log = fake
    monkeypatch.setenv("FAKE_OEMS_DT", "1e-13")
    monkeypatch.setattr(runner, "calibrate", lambda *a, **k: MCPS)
    s = FwSettings(r_t=0.5, f_top=F_TOP, f_lo=1e6)  # its floor below the ring-down rule's f_lo
    zb = _rlc(5e-9, 2e-9)
    cavities, _ = find_cavities(_board(), "VDD", "GND")
    for preset in PRESET_NAMES:
        m = build_fw_model(_board(), SPEC, find_ports(_board(), SPEC, cavities, ["C1"])[0], preset=preset)
        m.strap_l = {}
        mesh = build_mesh(m, F_TOP)
        p = len(m.ports)
        e = estimate_check(exe, 1, m, mesh, s, "quick", load=0, zb=lambda f, p=p: zb(f, p), time_limit_s=None)
        t_2d = predict_ringdown(lambda f, p=p: zb(f, p), 0, s.r_t, s.f_top)
        t_rd = runner.RINGDOWN_FACTOR[preset] * t_2d
        assert e.ringdown_s == pytest.approx(t_rd)
        assert e.steps == math.ceil(t_rd / 1e-13 - 1e-9) < steps_for(s.f_lo, 1e-13)
        assert e.f_lo == pytest.approx(f_lo_rule(math.ceil(t_2d / 1e-13 - 1e-9) * 1e-13, "ringdown", s.f_lo))
        assert e.f_lo > 1.1 * f_lo_rule(e.steps * 1e-13, "ringdown", s.f_lo)  # not the factored ring-down's
