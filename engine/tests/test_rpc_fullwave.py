"""The full-wave check over RPC (docs/rpc.md, spec §6.7, §7.3): pdn.fullwave.locate / estimate / run / cancel /
result, the progress notifications, one check at a time, the hard time limit, and pdn.result / report.export with a
fw_job_id. A fake executable stands in for openEMS (test_fullwave_runner.FAKE); the engine runs in this process on
test_fullwave_geometry's 20 x 16 mm plane pair (C1 a decap, U1 the load, U2 the VRM)."""

from __future__ import annotations

import io
import json
import os
import time
from pathlib import Path

import numpy as np
import pytest
from emsolver import rpc
from emsolver.jsonrpc import INVALID_PARAMS, RpcError
from emsolver.pdn.fullwave import FullwaveError, runner
from emsolver.pdn.fullwave.presets import PRESET_NAMES
from emsolver.pdn.plane.validated import fullwave_validated
from test_fullwave_controls import FakeClock
from test_fullwave_geometry import _board
from test_fullwave_runner import _alive, _starts, make_fake

RAIL = {"net": "VDD", "ref_net": "GND", "voltage": 1.0, "source": {"ref": "U2"},
        "sinks": [{"ref": "U1", "current_a": 2.0}], "port": {"ref": "U1"}}
MCPS = 1000.0  # the calibrated speed (fixture `speed`): every preset's check of this board fits the default limit
ROW_KEYS = {"preset", "validated", "cells", "steps", "runs", "cached_runs", "seconds", "fits", "capped", "f_lo_hz"}
ESTIMATE_KEYS = {"job_id", "mode", "time_limit_s", "default", "why", "presets", "cells", "steps", "runs", "seconds",
                 "f_lo_hz", "cached_runs"}
RESULT_KEYS = {"fw_job_id", "job_id", "mode", "preset", "time_limit_s", "capped", "rung_down", "f_lo_hz", "f_top_hz",
               "ports", "runs", "cells", "r_t", "f", "z_fw", "comparison", "signoff", "validated", "used", "notes",
               "seconds"}
PROGRESS_KEYS = {"fw_job_id", "preset", "phase", "run", "runs", "excite", "step", "steps", "eta_s", "cached"}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """The fake openEMS, found through EMSOLVER_OPENEMS, every port's response 1 ohm on its own and almost nothing on
    the others (FAKE "diag": the full check's Z_board about the identity), at a 10 ps step (f_lo 10 MHz: 50,000 steps
    a run);
    the settings and the caches under tmp_path; the ring-down polled often (the runs last well under a second)."""
    exe, log = make_fake(tmp_path, monkeypatch)
    monkeypatch.setenv("EMSOLVER_OPENEMS", str(exe.path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "cfg"))
    monkeypatch.setenv("FAKE_OEMS", "diag:0.999")
    monkeypatch.setenv("FAKE_OEMS_DT", "1e-11")
    monkeypatch.setattr(runner, "WATCH_S", 0.05)
    monkeypatch.setattr(runner, "ABORT_GRACE_S", 1.0)
    monkeypatch.setattr(runner, "SETUP_S_PER_CELL", 1e-7)
    return exe, log


@pytest.fixture
def speed(monkeypatch):
    """calibrate() at a set speed, MC/s (test_cancel_during_calibration times the fake's own calibration)."""
    s = {"mcps": MCPS}
    monkeypatch.setattr(runner, "calibrate", lambda *a, **k: s["mcps"])
    return s


class Engine:
    """The server in this process with the plane pair open as board "fw"; closed (its checks cancelled, its pools
    shut down) on exit."""

    def __enter__(self) -> rpc.Server:
        self.srv = rpc.Server(io.StringIO())
        self.srv.boards["fw"] = _board()
        return self.srv

    def __exit__(self, *exc):
        self.srv.close()


def _pdn(srv, board_id="fw", rail=RAIL) -> str:
    job = srv.m_pdn_start({"board_id": board_id, "rail": rail})["job_id"]
    srv.m_pdn_result({"job_id": job})
    return job


def _sent(srv, method="pdn.fullwave.progress") -> list[dict]:
    """The notifications `method` the server wrote, in order."""
    out = []
    for line in srv.out.getvalue().splitlines():
        msg = json.loads(line)
        if msg.get("method") == method:
            out.append(msg["params"])
    return out


def _err(fn, params) -> RpcError:
    with pytest.raises(RpcError) as e:
        fn(params)
    return e.value


def _wire(x):
    """x as the transport sends it: JSON without NaN or infinity (the encoder refuses them)."""
    return json.loads(json.dumps(x, allow_nan=False, default=rpc._json_default))


def _wait_for(path: Path, timeout: float = 20.0) -> str:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if path.exists() and path.read_text().strip():
            return path.read_text()
        time.sleep(0.02)
    raise AssertionError(f"{path} not written within {timeout} s")


# ---- pdn.fullwave.locate ---------------------------------------------------------------------------------------

def test_locate_remember(fake, tmp_path, monkeypatch):
    """pdn.fullwave.locate finds openEMS as locate_openems does (explicit path > EMSOLVER_OPENEMS > the remembered
    setting > PATH) and, with remember, stores the path it found in the settings; a path given is the one this engine
    runs its checks with; a path that is no openEMS is not found and never remembered."""
    exe, _log = fake
    monkeypatch.delenv("EMSOLVER_OPENEMS")
    (tmp_path / "emptybin").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "emptybin"))
    settings = tmp_path / "cfg" / "copperem" / "settings.json"
    with Engine() as srv:
        assert srv.m_pdn_fullwave_locate({}) == {"found": False, "path": None, "version": None}
        got = srv.m_pdn_fullwave_locate({"path": str(exe.path)})
        assert got == {"found": True, "path": str(exe.path), "version": "v0.37.0"} and not settings.exists()
        assert srv.m_pdn_fullwave_locate({}) == got  # the path given is this engine's from now on
        assert srv.m_pdn_fullwave_locate({"path": str(exe.path), "remember": True}) == got
        assert json.loads(settings.read_text())["openems_path"] == str(exe.path)
        (tmp_path / "notopenems").write_text("#!/bin/sh\necho hello\n")
        (tmp_path / "notopenems").chmod(0o755)
        bad = srv.m_pdn_fullwave_locate({"path": str(tmp_path / "notopenems"), "remember": True})
        assert bad == {"found": False, "path": None, "version": None}
        assert json.loads(settings.read_text())["openems_path"] == str(exe.path)  # not overwritten
        for params in ({"path": 3}, {"remember": "yes"}, {"path": ""}):
            assert _err(srv.m_pdn_fullwave_locate, params).code == INVALID_PARAMS
    with Engine() as srv:  # a new engine: the remembered path
        assert srv.m_pdn_fullwave_locate({}) == got


# ---- pdn.fullwave.estimate ---------------------------------------------------------------------------------------

def test_estimate_lists_presets_and_default(fake, speed, monkeypatch):
    """pdn.fullwave.estimate: one row per preset, coarse to fine ({preset, validated, cells, steps, runs,
    cached_runs, seconds, fits, capped, f_lo_hz}: runner.estimate_check of that preset's model, validated
    fullwave_validated's), the time limit (runner.TIME_LIMIT_S unless given), the default preset with why
    (runner.default_preset: the finest validated one that fits), and the plan's fields at the top level: the
    default's. A tighter limit moves the default to a coarser preset; a preset whose model is refused is a row
    {preset, refused} and never the default."""
    with Engine() as srv:
        job = _pdn(srv)
        e = _wire(srv.m_pdn_fullwave_estimate({"job_id": job, "mode": "quick"}))
        assert set(e) == ESTIMATE_KEYS and e["job_id"] == job and e["mode"] == "quick"
        assert e["time_limit_s"] == runner.TIME_LIMIT_S == 2700.0
        assert [r["preset"] for r in e["presets"]] == list(PRESET_NAMES)
        for row in e["presets"]:
            assert set(row) == ROW_KEYS
            assert row["validated"] == list(fullwave_validated(row["preset"]))
            assert row["runs"] == 1 and row["cached_runs"] == 0 and row["fits"] and not row["capped"]
            assert row["seconds"] > 0 and row["steps"] > 0 and 10e6 <= row["f_lo_hz"] < 300e6
        cells = [r["cells"] for r in e["presets"]]
        assert cells == sorted(cells) and len(set(cells)) == 3
        assert e["default"] == "fine" and e["why"].startswith("fine")
        fine = e["presets"][2]
        assert {k: e[k] for k in ("cells", "steps", "runs", "seconds", "f_lo_hz", "cached_runs")} == {
            k: fine[k] for k in ("cells", "steps", "runs", "seconds", "f_lo_hz", "cached_runs")}
        full = srv.m_pdn_fullwave_estimate({"job_id": job, "mode": "full"})
        assert [r["runs"] for r in full["presets"]] == [3, 3, 3]
        # slow enough to tell the presets apart: a limit Fast fits with room and Standard does not
        speed["mcps"] = 0.01
        slow = srv.m_pdn_fullwave_estimate({"job_id": job, "mode": "quick"})
        fast_s, std_s = slow["presets"][0]["seconds"], slow["presets"][1]["seconds"]
        assert std_s > 1.5 * fast_s
        limit = 1.2 * runner.FIT_MARGIN * fast_s + rpc.FINISH_S + runner.tail_s() + 60.0
        assert limit < std_s
        tight = srv.m_pdn_fullwave_estimate({"job_id": job, "mode": "quick", "time_limit_s": limit})
        assert tight["time_limit_s"] == limit and tight["default"] == "fast"
        assert [r["fits"] for r in tight["presets"]] == [True, False, False]
        assert tight["presets"][2]["capped"] and tight["presets"][2]["f_lo_hz"] > fine["f_lo_hz"]
        # a preset whose model is refused
        real = rpc.build_fw_model

        def refuse_fast(board, spec, ports, region=None, *, preset="fine"):
            if preset == "fast":
                raise FullwaveError("a short at this mesh's resolution: pick a finer preset")
            return real(board, spec, ports, region, preset=preset)

        speed["mcps"] = MCPS
        monkeypatch.setattr(rpc, "build_fw_model", refuse_fast)
        ref = srv.m_pdn_fullwave_estimate({"job_id": job, "mode": "quick"})
        assert ref["presets"][0] == {"preset": "fast", "refused": "a short at this mesh's resolution: pick a finer "
                                                                  "preset"}
        assert ref["default"] == "fine"
        for params, word in (({"job_id": job, "mode": "half"}, "mode"),
                             ({"job_id": job, "mode": "quick", "time_limit_s": 0}, "time_limit_s"),
                             ({"job_id": job, "mode": "quick", "time_limit_s": "45 min"}, "time_limit_s"),
                             ({"job_id": job, "mode": "quick", "region_mm": [1, 2, 3]}, "region_mm"),
                             ({"job_id": "nope", "mode": "quick"}, "job_id")):
            err = _err(srv.m_pdn_fullwave_estimate, params)
            assert err.code == INVALID_PARAMS and word in err.message


def test_estimate_counts_cached_runs(fake, speed):
    """The estimate counts the runs already in the run cache (cached_runs, free: not in seconds): after a quick
    check on Fast, Fast's full check has one of its runs cached, the other presets none (their meshes differ)."""
    with Engine() as srv:
        job = _pdn(srv)
        before = srv.m_pdn_fullwave_estimate({"job_id": job, "mode": "full"})
        assert [r["cached_runs"] for r in before["presets"]] == [0, 0, 0]
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})["fw_job_id"]
        srv.m_pdn_fullwave_result({"fw_job_id": fw})
        after = srv.m_pdn_fullwave_estimate({"job_id": job, "mode": "full"})
        assert [r["cached_runs"] for r in after["presets"]] == [1, 0, 0]
        assert 0 < after["presets"][0]["seconds"] < before["presets"][0]["seconds"]
        assert [r["seconds"] for r in after["presets"][1:]] == [r["seconds"] for r in before["presets"][1:]]
        quick = srv.m_pdn_fullwave_estimate({"job_id": job, "mode": "quick"})
        assert quick["presets"][0]["cached_runs"] == 1 and quick["presets"][0]["seconds"] == 0.0


def test_estimate_default_null_requires_preset(fake, speed):
    """When no validated preset fits the limit, none is preselected (default null, why saying so, the top-level
    fields null): pdn.fullwave.run then needs a preset (-32602 naming why), and any preset may be run explicitly.
    pdn.fullwave.run without a preset and without an estimate of the same check is refused too."""
    speed["mcps"] = 1e-3
    with Engine() as srv:
        job = _pdn(srv)
        err = _err(srv.m_pdn_fullwave_run, {"job_id": job, "mode": "quick"})
        assert err.code == INVALID_PARAMS and "preset" in err.message and "pdn.fullwave.estimate" in err.message
        e = _wire(srv.m_pdn_fullwave_estimate({"job_id": job, "mode": "quick"}))
        assert e["default"] is None and "none is preselected" in e["why"]
        assert all(not r["fits"] and r["capped"] for r in e["presets"])
        assert all(e[k] is None for k in ("cells", "steps", "runs", "seconds", "f_lo_hz", "cached_runs"))
        err = _err(srv.m_pdn_fullwave_run, {"job_id": job, "mode": "quick"})
        assert err.code == INVALID_PARAMS and "preset" in err.message and "none is preselected" in err.message
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})["fw_job_id"]
        r = srv.m_pdn_fullwave_result({"fw_job_id": fw})
        assert r["preset"] == "fast" and r["mode"] == "quick"
        err = _err(srv.m_pdn_fullwave_run, {"job_id": job, "mode": "quick", "preset": "coarse"})
        assert err.code == INVALID_PARAMS and "preset" in err.message


# ---- pdn.fullwave.run / result / cancel ------------------------------------------------------------------------

def test_run_progress_and_result(fake, speed):
    """pdn.fullwave.run (no preset: the estimate's default) returns {fw_job_id} at once; the check sends
    pdn.fullwave.progress (its preset, the run and its steps, an ETA) and pdn.fullwave.result waits for it: the
    full-wave Z on its band [f_lo, top] (the fake's 1 ohm at the load), the comparison with the 2D model, the
    sign-off curve with its source per frequency (a quick check: the 2D model's), the preset's validation, the time
    limit and whether a run was capped. Kept: fetched again, the same."""
    with Engine() as srv:
        job = _pdn(srv)
        assert srv.m_pdn_fullwave_estimate({"job_id": job, "mode": "quick"})["default"] == "fine"
        started = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick"})
        assert set(started) == {"fw_job_id"}
        fw = started["fw_job_id"]
        r = _wire(srv.m_pdn_fullwave_result({"fw_job_id": fw}))
        assert set(r) == RESULT_KEYS and r["fw_job_id"] == fw and r["job_id"] == job
        assert r["mode"] == "quick" and r["preset"] == "fine" and r["time_limit_s"] == runner.TIME_LIMIT_S
        assert r["capped"] is False and r["rung_down"] is True and r["runs"] == 1 and r["ports"] == ["C1", "U1", "U2"]
        assert r["validated"] == list(fullwave_validated("fine")) and r["used"] is False  # quick: never signs off
        assert r["f_lo_hz"] == pytest.approx(10e6) and r["f_top_hz"] == 1e9 and r["cells"] > 0 and r["r_t"] > 0
        f, z = np.array(r["f"]), np.array(r["z_fw"])
        assert len(f) == len(z) > 10 and f.min() >= r["f_lo_hz"] and np.all(np.diff(f) > 0)
        assert np.allclose(z, 1.0, rtol=1e-3)
        c = r["comparison"]
        assert {"peaks", "max_db", "at_hz", "passed", "causes"} <= set(c) and c["passed"] is False
        s = r["signoff"]
        assert set(s) == {"f", "z", "z_lo", "z_hi", "source"}
        assert len(s["f"]) == len(s["z"]) == len(s["z_lo"]) == len(s["z_hi"]) == len(s["source"])
        assert set(s["source"]) == {"2d"}
        assert _wire(srv.m_pdn_fullwave_result({"fw_job_id": fw})) == r
    prog = _sent(srv)
    assert prog and all(set(p) == PROGRESS_KEYS for p in prog)
    assert {p["fw_job_id"] for p in prog} == {fw} and {p["preset"] for p in prog} == {"fine"}
    assert prog[0]["phase"] == "estimate" and "run" in {p["phase"] for p in prog}
    stepping = [p for p in prog if p["phase"] == "run" and p["step"] is not None and p["step"] > 0]
    assert stepping and all(p["run"] == 1 and p["runs"] == 1 and p["excite"] == "U1" for p in stepping)
    assert all(p["eta_s"] is None or 0 <= p["eta_s"] <= runner.TIME_LIMIT_S for p in prog)
    # before the runs: the estimate's wall time (set-ups included) as the first ETA
    assert any(p["phase"] == "estimate" and p["eta_s"] is not None and p["eta_s"] > 0 for p in prog)


def test_openems_runs_on_every_core(fake, speed, tmp_path, monkeypatch):
    """openEMS runs with every core this process may use (os.sched_getaffinity where there is one): runner.cores(),
    for the time step's set-up and the run alike."""
    monkeypatch.setenv("FAKE_OEMS_ARGV_LOG", str(tmp_path / "argv.log"))
    want = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()
    assert runner.cores() == want
    with Engine() as srv:
        job = _pdn(srv)
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})["fw_job_id"]
        srv.m_pdn_fullwave_result({"fw_job_id": fw})
    lines = (tmp_path / "argv.log").read_text().splitlines()
    assert lines and all(f"--numThreads={want}" in line.split() for line in lines)


def test_second_run_rejected(fake, speed, monkeypatch):
    """One full-wave check at a time per engine: a second pdn.fullwave.run while one runs is -32602 "a full-wave
    check is already running", and so is an estimate (its calibration would time openEMS against the running
    check); once the first has ended (here: cancelled), the next is accepted."""
    monkeypatch.setenv("FAKE_OEMS", "live:0.9999:0.05")  # steps on for minutes
    with Engine() as srv:
        job = _pdn(srv)
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})["fw_job_id"]
        err = _err(srv.m_pdn_fullwave_run, {"job_id": job, "mode": "quick", "preset": "fine"})
        assert err.code == INVALID_PARAMS and err.message.startswith("a full-wave check is already running")
        err = _err(srv.m_pdn_fullwave_estimate, {"job_id": job, "mode": "quick"})
        assert err.code == INVALID_PARAMS and err.message.startswith("a full-wave check is already running")
        assert srv.m_pdn_fullwave_cancel({"fw_job_id": fw}) == {"cancelled": True}
        assert _err(srv.m_pdn_fullwave_result, {"fw_job_id": fw}).code == rpc.FULLWAVE_CANCELLED
        monkeypatch.setenv("FAKE_OEMS", "diag:0.999")
        again = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})["fw_job_id"]
        assert srv.m_pdn_fullwave_result({"fw_job_id": again})["preset"] == "fast"


def test_cancel(fake, speed, tmp_path, monkeypatch):
    """pdn.fullwave.cancel stops a running check: openEMS's process group killed, the job's error "cancelled"
    (FULLWAVE_CANCELLED, not a failure), the runs finished before it kept in the cache and reused by the next check,
    which runs only the others. Cancelling a finished check returns {cancelled: false}; an unknown id is -32602."""
    _exe, log = fake
    monkeypatch.setenv("FAKE_OEMS", "slow:1")  # U1's run (port 1) hangs; C1's (port 0) finishes
    pids = tmp_path / "pids.txt"
    with Engine() as srv:
        job = _pdn(srv)
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "full", "preset": "fast"})["fw_job_id"]
        oems, child = (int(x) for x in _wait_for(pids).split())
        t0 = time.monotonic()
        assert srv.m_pdn_fullwave_cancel({"fw_job_id": fw}) == {"cancelled": True}
        err = _err(srv.m_pdn_fullwave_result, {"fw_job_id": fw})
        assert err.code == rpc.FULLWAVE_CANCELLED and err.message == "cancelled"
        assert time.monotonic() - t0 < 10 and not _alive(oems) and not _alive(child)
        assert _starts(log) == [0, 1]
        est = srv.m_pdn_fullwave_estimate({"job_id": job, "mode": "full"})
        assert est["presets"][0]["cached_runs"] == 1
        monkeypatch.setenv("FAKE_OEMS", "diag:0.999")
        fw2 = srv.m_pdn_fullwave_run({"job_id": job, "mode": "full", "preset": "fast"})["fw_job_id"]
        r = srv.m_pdn_fullwave_result({"fw_job_id": fw2})
        assert _starts(log) == [0, 1, 1, 2] and r["runs"] == 3
        assert srv.m_pdn_fullwave_cancel({"fw_job_id": fw2}) == {"cancelled": False}
        assert _err(srv.m_pdn_fullwave_cancel, {"fw_job_id": "nope"}).code == INVALID_PARAMS
        assert _err(srv.m_pdn_fullwave_result, {"fw_job_id": "nope"}).code == INVALID_PARAMS


def test_cancel_during_calibration(fake, tmp_path, monkeypatch):
    """The calibration (openEMS timing a block, up to a minute uncached) is cancellable through the check's cancel:
    the timing run killed at once and the job's error "cancelled". The estimate, which calibrates in its request, is
    bounded: past rpc.ESTIMATE_LIMIT_S its openEMS is killed and the error says so."""
    monkeypatch.setenv("FAKE_OEMS", "calhang")  # the calibration block hangs for 60 s
    pids = tmp_path / "pids.txt"
    with Engine() as srv:
        job = _pdn(srv)
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})["fw_job_id"]
        pid = int(_wait_for(pids).split()[0])
        t0 = time.monotonic()
        assert srv.m_pdn_fullwave_cancel({"fw_job_id": fw}) == {"cancelled": True}
        err = _err(srv.m_pdn_fullwave_result, {"fw_job_id": fw})
        assert err.code == rpc.FULLWAVE_CANCELLED and err.message == "cancelled"
        assert time.monotonic() - t0 < 10 and not _alive(pid)
        pids.unlink()
        monkeypatch.setattr(rpc, "ESTIMATE_LIMIT_S", 1.0)
        t0 = time.monotonic()
        err = _err(srv.m_pdn_fullwave_estimate, {"job_id": job, "mode": "quick"})
        assert err.code == rpc.FULLWAVE_ERROR and "longer than" in err.message
        assert time.monotonic() - t0 < 10 and not _alive(int(pids.read_text().split()[0]))


def test_run_hard_time_limit(fake, speed, monkeypatch):
    """The hard stop (spec §6.7): a check whose runs never ring down is back by its time limit (fake time: a
    reading of runner._clock moves 5 s), capped, its f_lo the one the simulated time reached (the time-capped rule,
    above the run's own f_lo), labelled in its notes."""
    clock = FakeClock()
    monkeypatch.setattr(runner, "_clock", clock)
    monkeypatch.setattr(runner, "ABORT_GRACE_S", 30.0)
    monkeypatch.setattr(runner, "POST_S", 20.0)
    monkeypatch.setenv("FAKE_OEMS", "live:0.999:0.01")
    with Engine() as srv:
        job = _pdn(srv)
        t0 = clock.now()
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast", "time_limit_s": 600})
        r = _wire(srv.m_pdn_fullwave_result(fw))
        assert clock.now() - t0 <= 600.0
    assert r["capped"] is True and r["time_limit_s"] == 600.0 and r["preset"] == "fast"
    assert r["f_lo_hz"] > 10e6 and any("time limit" in n for n in r["notes"])


def test_openems_missing_or_crashing_is_a_clear_error(fake, speed, tmp_path, monkeypatch):
    """openEMS not found: estimate and run say so (FULLWAVE_ERROR) on the call. openEMS crashing: the job's error is
    FULLWAVE_ERROR with openEMS's last lines, and the engine takes the next check (no stuck job)."""
    with Engine() as srv:
        job = _pdn(srv)
        monkeypatch.setenv("FAKE_OEMS", "crash")
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})["fw_job_id"]
        err = _err(srv.m_pdn_fullwave_result, {"fw_job_id": fw})
        assert err.code == rpc.FULLWAVE_ERROR and "openEMS failed" in err.message and "stderr line 30" in err.message
        monkeypatch.setenv("FAKE_OEMS", "diag:0.999")
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})["fw_job_id"]
        assert srv.m_pdn_fullwave_result({"fw_job_id": fw})["mode"] == "quick"
    monkeypatch.delenv("EMSOLVER_OPENEMS")
    (tmp_path / "emptybin").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "emptybin"))
    with Engine() as srv:
        job = _pdn(srv)
        for fn, params in ((srv.m_pdn_fullwave_estimate, {"job_id": job, "mode": "quick"}),
                           (srv.m_pdn_fullwave_run, {"job_id": job, "mode": "quick", "preset": "fast"})):
            err = _err(fn, params)
            assert err.code == rpc.FULLWAVE_ERROR and "openEMS not found" in err.message


# ---- pdn.result / report.export with a fw_job_id (spec §7.3) -----------------------------------------------------

def test_report_names_sources(fake, speed, tmp_path):
    """A current full check signs off with the 2D model (§7.3: the worse of the two from f_lo up): pdn.result with
    its fw_job_id carries it (fullwave: used, source per frequency, the fw_job_id), and report.export with it names
    which engine set each part of the sign-off curve. Without the fw_job_id, the 2D result as before. On a board
    that changed since the check ran, the check is stale and not used."""
    with Engine() as srv:
        job = _pdn(srv)
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "full", "preset": "fast"})["fw_job_id"]
        r = srv.m_pdn_fullwave_result({"fw_job_id": fw})
        assert r["used"] is True and "fullwave" in r["signoff"]["source"]
        plain = srv.m_pdn_result({"job_id": job})
        assert plain["fullwave"] is None
        p = _wire(srv.m_pdn_result({"job_id": job, "fw_job_id": fw}))
        w = p["fullwave"]
        assert w["fw_job_id"] == fw and w["used"] is True and w["stale"] is False and w["mode"] == "full"
        assert len(w["source"]) == len(p["f"]) and "fullwave" in w["source"] and w["source"][0] == "2d"
        assert p["f"] == r["signoff"]["f"] and p["z"] == pytest.approx(r["signoff"]["z"])
        above = np.array(p["f"]) >= w["f_lo"]
        assert np.all(np.array(p["z"])[above] >= 0.99)  # the fake's 1 ohm is the worse there
        dc = srv.m_dc_run({"board_id": "fw", "rail": RAIL})["job_id"]
        srv.m_dc_result({"job_id": dc})
        out = srv.m_report_export({"board_id": "fw", "rail": RAIL, "dc_job_id": dc, "pdn_job_id": job,
                                   "fw_job_id": fw, "path": str(tmp_path / "with.html")})
        html = Path(out["path"]).read_text()
        assert "the worse of the two models from f_lo up" in html and "full-wave " in html
        out = srv.m_report_export({"board_id": "fw", "rail": RAIL, "dc_job_id": dc, "pdn_job_id": job,
                                   "path": str(tmp_path / "without.html")})
        assert "the worse of the two models" not in Path(out["path"]).read_text()
        # the board changed (C1 on the other side): the check is stale there
        srv.boards["moved"] = _board(c1_layer="B.Cu")
        job2 = _pdn(srv, "moved")
        w2 = srv.m_pdn_result({"job_id": job2, "fw_job_id": fw})["fullwave"]
        assert w2["stale"] is True and w2["used"] is False
        # a full check holds every port: it signs off with another sign-off port of the same rail too
        job3 = _pdn(srv, "fw", {**RAIL, "port": {"ref": "C1"}})
        w3 = srv.m_pdn_result({"job_id": job3, "fw_job_id": fw})["fullwave"]
        assert w3["stale"] is False and w3["used"] is True
        assert _err(srv.m_pdn_result, {"job_id": job3, "fw_job_id": "nope"}).code == INVALID_PARAMS
