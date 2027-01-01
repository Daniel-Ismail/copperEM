"""The full-wave check over RPC (docs/rpc.md, spec §6.7, §7.3): pdn.fullwave.locate / estimate / run / cancel /
result, the progress notifications, one check at a time, the hard time limit, and pdn.result / report.export with a
fw_job_id. A fake executable stands in for openEMS (test_fullwave_runner.FAKE); the engine runs in this process on
test_fullwave_geometry's 20 x 16 mm plane pair (C1 a decap, U1 the load, U2 the VRM)."""

from __future__ import annotations

import io
import json
import os
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from emsolver import rpc
from emsolver.jsonrpc import INVALID_PARAMS, RpcError
from emsolver.pdn.fullwave import FullwaveError, runner
from emsolver.pdn.fullwave.presets import PRESET_NAMES
from emsolver.pdn.plane.validated import fullwave_validated
from fake_exe import alive, make_exe
from test_fullwave_controls import FakeClock
from cases import trace_fed_vrm_board
from test_fullwave_geometry import _board
from test_fullwave_runner import _starts, make_fake, probe_at
from test_plane_run import C7

RAIL = {"net": "VDD", "ref_net": "GND", "voltage": 1.0, "source": {"ref": "U2"},
        "sinks": [{"ref": "U1", "current_a": 2.0}], "port": {"ref": "U1"}}
MCPS = 1000.0  # the probed speed (fixture `speed`): every preset's check of this board fits the default limit
ROW_KEYS = {"preset", "validated", "cells", "steps", "runs", "cached_runs", "seconds", "fits", "capped", "f_lo_hz",
            "limit_s", "note"}
ESTIMATE_KEYS = {"job_id", "mode", "time_limit_s", "f_top_hz", "default", "why", "presets", "cells", "steps", "runs", "seconds",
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
    """runner.probe_run at a set speed, MC/s, openEMS's own time step (probe_at; test_cancel_while_timing_openems
    has the fake's own probe)."""
    s = {"mcps": MCPS}
    monkeypatch.setattr(runner, "probe_run", probe_at(lambda: s["mcps"]))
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


def _finest_validated(refused=()) -> str | None:
    """The default when every preset's check fits (runner.default_preset): the finest preset fullwave_validated
    passes, `refused` left out; None when none does."""
    ok = [p for p in PRESET_NAMES if p not in refused and fullwave_validated(p)[0]]
    return ok[-1] if ok else None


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
        assert srv.m_pdn_fullwave_locate({}) == {"found": False, "path": None, "version": None, "builtin": False, "builtin_available": False}
        got = srv.m_pdn_fullwave_locate({"path": str(exe.path)})
        assert got == {"found": True, "path": str(exe.path), "version": "v0.37.0", "builtin": False, "builtin_available": False} and not settings.exists()
        assert srv.m_pdn_fullwave_locate({}) == got  # the path given is this engine's from now on
        assert srv.m_pdn_fullwave_locate({"path": str(exe.path), "remember": True}) == got
        assert json.loads(settings.read_text())["openems_path"] == str(exe.path)
        notopenems = make_exe(tmp_path / "notopenems", "print('hello')\n")
        bad = srv.m_pdn_fullwave_locate({"path": str(notopenems), "remember": True})
        assert bad == {"found": False, "path": None, "version": None, "builtin": False, "builtin_available": False}
        assert json.loads(settings.read_text())["openems_path"] == str(exe.path)  # not overwritten
        for params in ({"path": 3}, {"remember": "yes"}, {"path": ""}, {"reset": 1}, {"reset": True, "path": str(exe.path)},
                       {"reset": True, "remember": True}):
            assert _err(srv.m_pdn_fullwave_locate, params).code == INVALID_PARAMS
    with Engine() as srv:  # a new engine: the remembered path
        assert srv.m_pdn_fullwave_locate({}) == got
        # back to the built-in one, which an engine run from source does not have
        assert not srv.m_pdn_fullwave_locate({"reset": True})["found"]
        assert "openems_path" not in json.loads(settings.read_text())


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
        want = _finest_validated()
        assert e["default"] == want and (want is None or e["why"].startswith(want))
        if want is not None:
            top = e["presets"][PRESET_NAMES.index(want)]
            assert {k: e[k] for k in ("cells", "steps", "runs", "seconds", "f_lo_hz", "cached_runs")} == {
                k: top[k] for k in ("cells", "steps", "runs", "seconds", "f_lo_hz", "cached_runs")}
        fine = e["presets"][2]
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
        assert tight["time_limit_s"] == limit and tight["default"] == _finest_validated(("standard", "fine"))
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
        assert ref["default"] == _finest_validated(("fast",))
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
    speed["mcps"] = 0.05  # over the limit on every preset, with a band left to compare on Fast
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


@pytest.mark.parametrize("mode", ["quick", "full"])
def test_a_limit_that_leaves_nothing_to_compare_is_refused_before_the_runs(fake, speed, mode):
    """A check so slow that its limit stops it with no band left to compare ran out the whole limit and then failed as
    "diverged". It is refused before any run, naming the limit it needs (the row's limit_s), and fits within that."""
    speed["mcps"] = 1e-4
    with Engine() as srv:
        job = _pdn(srv)
        e = srv.m_pdn_fullwave_estimate({"job_id": job, "mode": mode})
        row = e["presets"][0]
        assert not row["fits"] and (row["f_lo_hz"] is None or row["f_lo_hz"] >= e["f_top_hz"])
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": mode, "preset": "fast"})["fw_job_id"]
        err = _err(srv.m_pdn_fullwave_result, {"fw_job_id": fw})
        assert err.code == rpc.FULLWAVE_ERROR
        assert "time limit of 45 min is too short" in err.message and f"about {row['limit_s'] / 60:.0f} min" in err.message
        more = srv.m_pdn_fullwave_estimate({"job_id": job, "mode": mode, "time_limit_s": row["limit_s"]})
        assert more["presets"][0]["fits"]
        less = srv.m_pdn_fullwave_estimate({"job_id": job, "mode": mode, "time_limit_s": 0.9 * row["limit_s"]})
        assert not less["presets"][0]["fits"]  # not padded out of proportion either


# ---- pdn.fullwave.run / result / cancel ------------------------------------------------------------------------

def test_run_progress_and_result(fake, speed):
    """pdn.fullwave.run (no preset: the estimate's default) returns {fw_job_id} at once; the check sends
    pdn.fullwave.progress (its preset, the run and its steps, an ETA) and pdn.fullwave.result waits for it: the
    full-wave Z on its band [f_lo, top] (the fake's 1 ohm at the load), the comparison with the 2D model, the
    sign-off curve with its source per frequency (a quick check: the 2D model's), the preset's validation, the time
    limit and whether a run was capped. Kept: fetched again, the same."""
    want = _finest_validated()
    preset = want or "fine"  # none validated: no default, the preset given
    with Engine() as srv:
        job = _pdn(srv)
        assert srv.m_pdn_fullwave_estimate({"job_id": job, "mode": "quick"})["default"] == want
        started = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", **({} if want else {"preset": preset})})
        assert set(started) == {"fw_job_id"}
        fw = started["fw_job_id"]
        r = _wire(srv.m_pdn_fullwave_result({"fw_job_id": fw}))
        assert set(r) == RESULT_KEYS and r["fw_job_id"] == fw and r["job_id"] == job
        assert r["mode"] == "quick" and r["preset"] == preset and r["time_limit_s"] == runner.TIME_LIMIT_S
        assert r["capped"] is False and r["rung_down"] is True and r["runs"] == 1 and r["ports"] == ["C1", "U1", "U2"]
        assert r["validated"] == list(fullwave_validated(preset)) and r["used"] is False  # quick: never signs off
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
    assert {p["fw_job_id"] for p in prog} == {fw} and {p["preset"] for p in prog} == {preset}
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
    check is already running", and so is an estimate (its probe would time openEMS against the running check);
    once the first has ended (here: cancelled), the next is accepted."""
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
        assert time.monotonic() - t0 < 10 and not alive(oems) and not alive(child)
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


def test_cancel_while_timing_openems(fake, tmp_path, monkeypatch):
    """The estimate's probe (openEMS timing the run's own XML, its set-up and about 20 s of stepping uncached) is
    cancellable through the check's cancel: its openEMS killed at once and the job's error "cancelled". The estimate,
    which times openEMS in its request, is bounded: past rpc.ESTIMATE_LIMIT_S its openEMS is killed and the error says
    so."""
    monkeypatch.setenv("FAKE_OEMS", "hang")  # openEMS on the run's XML prints no progress line: hangs for 60 s
    pids = tmp_path / "pids.txt"
    with Engine() as srv:
        job = _pdn(srv)
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})["fw_job_id"]
        pid = int(_wait_for(pids).split()[0])
        t0 = time.monotonic()
        assert srv.m_pdn_fullwave_cancel({"fw_job_id": fw}) == {"cancelled": True}
        err = _err(srv.m_pdn_fullwave_result, {"fw_job_id": fw})
        assert err.code == rpc.FULLWAVE_CANCELLED and err.message == "cancelled"
        assert time.monotonic() - t0 < 10 and not alive(pid)
        pids.unlink()
        monkeypatch.setattr(rpc, "ESTIMATE_LIMIT_S", 1.0)
        t0 = time.monotonic()
        err = _err(srv.m_pdn_fullwave_estimate, {"job_id": job, "mode": "quick"})
        assert err.code == rpc.FULLWAVE_ERROR and "longer than" in err.message
        assert time.monotonic() - t0 < 10 and not alive(int(pids.read_text().split()[0]))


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
        html = Path(out["path"]).read_text(encoding="utf-8")
        assert "the worse of the two models from f_lo up" in html and "full-wave " in html
        out = srv.m_report_export({"board_id": "fw", "rail": RAIL, "dc_job_id": dc, "pdn_job_id": job,
                                   "path": str(tmp_path / "without.html")})
        assert "the worse of the two models" not in Path(out["path"]).read_text(encoding="utf-8")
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


# ---- shutdown, cancel never queued, the limit from pdn.fullwave.run (Task 20b fix round 1) ----------------------

def _line(rid: int, method: str, **params) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})


def _reply(srv, rid: int, timeout: float = 10.0) -> dict | None:
    """The response with id `rid` the server wrote, waited for up to `timeout` s; None when there is none by then."""
    t0 = time.monotonic()
    while True:
        for line in srv.out.getvalue().splitlines():
            msg = json.loads(line)
            if msg.get("id") == rid:
                return msg
        if time.monotonic() - t0 > timeout:
            return None
        time.sleep(0.02)


def _slow_kept(srv, monkeypatch, delay: float = 0.5) -> None:
    """srv's PDN job lookup takes `delay` s: a pdn.fullwave.run or estimate request is still in the request pool when
    close() starts (the review's race: it waits for its PDN job and probes openEMS first)."""
    kept = srv._pdn_kept

    def slow(params):
        time.sleep(delay)
        return kept(params)

    monkeypatch.setattr(srv, "_pdn_kept", slow)


def _dead(pids: Path) -> bool:
    return not pids.exists() or not any(alive(int(p)) for p in pids.read_text().split())


def test_close_stops_every_check(fake, speed, tmp_path, monkeypatch):
    """close() (serve() at the end of its input) stops every full-wave check and estimate within seconds, its openEMS
    killed (no process outlives the engine): a check whose openEMS runs, and a pdn.fullwave.run or estimate still in
    the request pool when close() starts, which is refused once the engine is closing (FULLWAVE_CANCELLED, "the
    engine is shutting down") instead of starting a check close() would then wait for (the fake hangs 60 s)."""
    monkeypatch.setenv("FAKE_OEMS", "slow:1")  # U1's run hangs until killed
    pids = tmp_path / "pids.txt"
    # a check whose openEMS runs
    srv = rpc.Server(io.StringIO())
    srv.boards["fw"] = _board()
    fw = srv.m_pdn_fullwave_run({"job_id": _pdn(srv), "mode": "quick", "preset": "fast"})["fw_job_id"]
    oems, child = (int(x) for x in _wait_for(pids).split())
    t0 = time.monotonic()
    srv.close()
    assert time.monotonic() - t0 < 10 and not alive(oems) and not alive(child)
    assert _err(srv.m_pdn_fullwave_result, {"fw_job_id": fw}).code == rpc.FULLWAVE_CANCELLED
    # a run request in flight when close() starts
    pids.unlink()
    srv = rpc.Server(io.StringIO())
    srv.boards["fw"] = _board()
    job = _pdn(srv)
    _slow_kept(srv, monkeypatch)
    srv.submit(_line(1, "pdn.fullwave.run", job_id=job, mode="quick", preset="fast"))
    t0 = time.monotonic()
    srv.close()
    assert time.monotonic() - t0 < 10 and _dead(pids)
    r = _reply(srv, 1, 0.0)
    assert r["error"]["code"] == rpc.FULLWAVE_CANCELLED and "shutting down" in r["error"]["message"]
    assert not srv.fw_cancels and srv.fw_active is None
    # an estimate in flight when close() starts (its probe would hang)
    monkeypatch.undo()  # the real probe (on the fake, which hangs in it)
    (tmp_path / "again").mkdir()
    exe, _log = make_fake(tmp_path / "again", monkeypatch)
    monkeypatch.setenv("EMSOLVER_OPENEMS", str(exe.path))
    monkeypatch.setenv("FAKE_OEMS", "hang")
    pids = tmp_path / "again" / "pids.txt"
    srv = rpc.Server(io.StringIO())
    srv.boards["fw"] = _board()
    job = _pdn(srv)
    _slow_kept(srv, monkeypatch)
    srv.submit(_line(2, "pdn.fullwave.estimate", job_id=job, mode="quick"))
    t0 = time.monotonic()
    srv.close()
    assert time.monotonic() - t0 < 10 and _dead(pids)
    r = _reply(srv, 2, 0.0)
    assert r["error"]["code"] == rpc.FULLWAVE_CANCELLED and "shutting down" in r["error"]["message"]


def test_cancel_never_waits_behind_full_wave_waits(fake, speed, tmp_path, monkeypatch):
    """pdn.fullwave.cancel is answered on the reader's thread, never queued behind the request workers: with every
    worker waiting for the check (pdn.fullwave.result, pdn.result with its fw_job_id: up to the time limit), a cancel
    still stops it at once, and the waits then end with FULLWAVE_CANCELLED."""
    monkeypatch.setenv("FAKE_OEMS", "slow:1")  # U1's run hangs until killed
    pids = tmp_path / "pids.txt"
    with Engine() as srv:
        job = _pdn(srv)
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})["fw_job_id"]
        oems, _child = (int(x) for x in _wait_for(pids).split())
        waits = [_line(1, "pdn.fullwave.result", fw_job_id=fw), _line(2, "pdn.fullwave.result", fw_job_id=fw),
                 _line(3, "pdn.fullwave.result", fw_job_id=fw), _line(4, "pdn.result", job_id=job, fw_job_id=fw)]
        for line in waits:  # the pool's four workers, all waiting
            srv.submit(line)
        time.sleep(0.3)
        t0 = time.monotonic()
        srv.submit(_line(5, "pdn.fullwave.cancel", fw_job_id=fw))
        r = _reply(srv, 5, 5.0)
        assert r is not None and r["result"] == {"cancelled": True} and time.monotonic() - t0 < 5
        for rid in (1, 2, 3, 4):
            assert _reply(srv, rid)["error"]["code"] == rpc.FULLWAVE_CANCELLED
        assert not alive(oems)


def test_time_limit_counts_from_run(fake, speed, monkeypatch):
    """The check's time limit runs from pdn.fullwave.run (docs/rpc.md), the wait for openEMS included: a check that
    waits behind an estimate holding openEMS (fw_lock) for 400 of its 600 s is still back within 600 s of the call,
    its runs capped to what is left."""
    clock = FakeClock()
    monkeypatch.setattr(runner, "_clock", clock)
    monkeypatch.setattr(runner, "ABORT_GRACE_S", 30.0)
    monkeypatch.setattr(runner, "POST_S", 20.0)
    monkeypatch.setenv("FAKE_OEMS", "live:0.999:0.01")  # never rings down
    with Engine() as srv:
        job = _pdn(srv)
        srv.fw_lock.acquire()  # an estimate's probe holds openEMS
        t0 = clock.now()
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast", "time_limit_s": 600})
        time.sleep(0.3)
        clock.t += 400.0
        srv.fw_lock.release()
        r = _wire(srv.m_pdn_fullwave_result(fw))
        assert clock.now() - t0 <= 600.0
    assert r["capped"] is True and r["time_limit_s"] == 600.0


def test_cancel_dropped_when_the_check_cannot_start(fake, speed, monkeypatch):
    """A check the engine cannot start (its worker pool shut down) leaves nothing behind: no active check, no kept
    job, no cancel event (close() would set it for nothing), and the error says the engine is shutting down."""
    with Engine() as srv:
        job = _pdn(srv)

        def shut(*a, **k):
            raise RuntimeError("cannot schedule new futures after shutdown")

        monkeypatch.setattr(srv.fw_pool, "submit", shut)
        err = _err(srv.m_pdn_fullwave_run, {"job_id": job, "mode": "quick", "preset": "fast"})
        assert err.code == rpc.FULLWAVE_CANCELLED and "shutting down" in err.message
        assert srv.fw_active is None and not srv.fw_jobs and not srv.fw_cancels


# ---- currency against the openEMS found now; the estimate without the 2D curve (Task 20b fix round 1) ------------

def test_currency_needs_the_openems_found_now(fake, speed, monkeypatch):
    """A check is current for another PDN job only while the openEMS this engine checks with now (pdn.fullwave.locate's)
    is the one it ran on: after an upgrade the check is stale there (not used), a result applied before included,
    once the lookup's reuse window (rpc.FW_VERSION_TTL_S: test_currency_lookup_reused) has passed; the check's own
    PDN job keeps the result the check computed."""
    monkeypatch.setattr(rpc, "FW_VERSION_TTL_S", 0.2)
    with Engine() as srv:
        job = _pdn(srv)
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "full", "preset": "fast"})["fw_job_id"]
        srv.m_pdn_fullwave_result({"fw_job_id": fw})
        other = _pdn(srv, "fw", {**RAIL, "port": {"ref": "C1"}})
        w = srv.m_pdn_result({"job_id": other, "fw_job_id": fw})["fullwave"]
        assert w["stale"] is False and w["used"] is True
        exe = srv._openems()
        monkeypatch.setattr(srv, "_openems", lambda: rpc.OpenEms(exe.path, "v0.38.0"))
        time.sleep(0.25)
        w = srv.m_pdn_result({"job_id": other, "fw_job_id": fw})["fullwave"]
        assert w["stale"] is True and w["used"] is False
        own = srv.m_pdn_result({"job_id": job, "fw_job_id": fw})["fullwave"]
        assert own["stale"] is False and own["used"] is True


def test_estimate_says_when_it_takes_the_bound(fake, speed):
    """Without the job's 2D curve at the full-wave ports (here: the plane model's cache emptied), the estimate cannot
    predict the ring-down and takes each run's bound (runner.run_bound): every row says so (note), and so does why."""
    with Engine() as srv:
        job = _pdn(srv)
        e = _wire(srv.m_pdn_fullwave_estimate({"job_id": job, "mode": "quick"}))
        assert all(r["note"] is None for r in e["presets"])
        assert "bound" not in e["why"]
        rpc.plane_run.clear_cache()
        b = _wire(srv.m_pdn_fullwave_estimate({"job_id": job, "mode": "quick"}))
        for r, r0 in zip(b["presets"], e["presets"]):
            assert set(r) == ROW_KEYS and "bound" in r["note"] and "2D" in r["note"]
            assert r["steps"] > r0["steps"]
        assert "bound" in b["why"]


def test_estimate_says_when_it_waited_for_openems(fake, speed, monkeypatch):
    """The estimate's 300 s bound (rpc.ESTIMATE_LIMIT_S) running out while it waits for openEMS (another estimate
    holds it) says so, not that timing openEMS and its set-ups took too long."""
    monkeypatch.setattr(rpc, "ESTIMATE_LIMIT_S", 0.5)
    with Engine() as srv:
        job = _pdn(srv)
        srv.fw_lock.acquire()  # another estimate's probe holds openEMS
        try:
            err = _err(srv.m_pdn_fullwave_estimate, {"job_id": job, "mode": "quick"})
        finally:
            srv.fw_lock.release()
        assert err.code == rpc.FULLWAVE_ERROR and "waited 0.5 s for openEMS" in err.message
        assert "longer than" not in err.message and not srv.fw_cancels


# ---- region_mm, another rail net, eviction, the quick check's finding (Task 20b fix round 1, Minor 7) -----------

def test_region_without_the_signoff_port(fake, speed):
    """region_mm that leaves the sign-off load (U1, at x = 14 mm) out: every preset's estimate is refused (no
    default), and a check started anyway fails with FULLWAVE_ERROR naming the load and region_mm; pdn.result with its
    fw_job_id returns the same error."""
    with Engine() as srv:
        job = _pdn(srv)
        region = [0, 0, 10, 16]  # C1 (5, 8) and U2 (3, 3) inside
        e = srv.m_pdn_fullwave_estimate({"job_id": job, "mode": "quick", "region_mm": region})
        assert e["default"] is None and [set(r) for r in e["presets"]] == [{"preset", "refused"}] * 3
        assert all("U1" in r["refused"] and "region_mm" in r["refused"] for r in e["presets"])
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast", "region_mm": region})
        err = _err(srv.m_pdn_fullwave_result, fw)
        assert err.code == rpc.FULLWAVE_ERROR and "U1" in err.message and "region_mm" in err.message
        again = _err(srv.m_pdn_result, {"job_id": job, **fw})
        assert (again.code, again.message) == (err.code, err.message)



def test_parts_the_full_wave_model_cannot_draw_refuse_the_check(fake, speed):
    """Task 9 (C): a rail whose 2D port model holds parts the full-wave model cannot draw is refused over RPC, with
    the reason naming them and saying the sign-off uses the 2D result. On the end-to-end board
    (cases.trace_fed_vrm_board, its decaps given a value so pdn.start finds them) the VRM R1 is a 0R link (no ground
    pad) and C7 reaches the planes through 0.3 mm traces: both are path ports of the 2D run. Every preset's estimate
    row is refused with that text (no default), a check started anyway fails with FULLWAVE_ERROR and the same text,
    and pdn.result with its fw_job_id returns the same error. The app's full-wave panel shows a refused row's text as
    the engine gives it (FullwavePanel.test.tsx, "a refused preset shows why")."""
    board = trace_fed_vrm_board(parts=[C7])
    board = replace(board, footprints=[replace(f, value="100n") if f.ref.startswith("C") else f
                                       for f in board.footprints])
    rail = {**RAIL, "source": {"ref": "R1"}}
    why = ("no full-wave check of VDD: R1 has no ground pad (GND) on F.Cu: no full-wave port for it; C7 reaches the "
           "planes through traces or pours, which the full-wave model does not draw; the sign-off uses the 2D result")
    with Engine() as srv:
        srv.boards["e2e"] = board
        job = _pdn(srv, "e2e", rail)
        rows = {p["name"]: p["connection"] for p in srv.m_pdn_result({"job_id": job})["ports"]}
        assert rows["R1"] == rows["C7"] == "path" and rows["C1"] == "vias"
        e = srv.m_pdn_fullwave_estimate({"job_id": job, "mode": "quick"})
        assert e["default"] is None and e["presets"] == [{"preset": p, "refused": why} for p in PRESET_NAMES]
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})
        err = _err(srv.m_pdn_fullwave_result, fw)
        assert (err.code, err.message) == (rpc.FULLWAVE_ERROR, why)
        again = _err(srv.m_pdn_result, {"job_id": job, **fw})
        assert (again.code, again.message) == (err.code, err.message)


def test_check_of_another_rail_net(fake, speed):
    """pdn.result with the fw_job_id of a check of another rail (net, reference net) is -32602 naming both."""
    with Engine() as srv:
        job = _pdn(srv)
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})
        srv.m_pdn_fullwave_result(fw)
        other = _pdn(srv, "fw", {**RAIL, "net": "GND", "ref_net": "VDD"})
        err = _err(srv.m_pdn_result, {"job_id": other, **fw})
        assert err.code == INVALID_PARAMS and "VDD over GND" in err.message and "GND over VDD" in err.message


def test_finished_checks_kept(fake, speed):
    """The engine keeps rpc.KEEP_FW finished checks: past them the least recently finished or fetched one is evicted,
    its fw_job_id then RESULT_GONE (1004) to pdn.fullwave.result, pdn.fullwave.cancel and pdn.result; a fetch keeps
    a check."""
    assert rpc.KEEP_FW == 2
    with Engine() as srv:
        job = _pdn(srv)
        ids = []
        for _ in range(3):
            fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})["fw_job_id"]
            srv.m_pdn_fullwave_result({"fw_job_id": fw})
            ids.append(fw)
            if len(ids) == 2:
                srv.m_pdn_fullwave_result({"fw_job_id": ids[0]})  # fetched: the second is now the oldest
        gone = ids[1]
        for fn, params in ((srv.m_pdn_fullwave_result, {"fw_job_id": gone}),
                           (srv.m_pdn_fullwave_cancel, {"fw_job_id": gone}),
                           (srv.m_pdn_result, {"job_id": job, "fw_job_id": gone})):
            err = _err(fn, params)
            assert err.code == rpc.RESULT_GONE and gone in err.message
        for kept in (ids[0], ids[2]):
            assert srv.m_pdn_fullwave_result({"fw_job_id": kept})["fw_job_id"] == kept


def test_quick_check_warns_through_pdn_result(fake, speed):
    """A quick check that disagrees with the 2D model (the fake's 1 ohm everywhere) is a WARN finding
    (PDN-FULLWAVE) on pdn.result with its fw_job_id, telling to run the full check; the sign-off curve stays the 2D
    model's (not used); without the fw_job_id there is none."""
    with Engine() as srv:
        job = _pdn(srv)
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})
        assert srv.m_pdn_fullwave_result(fw)["comparison"]["passed"] is False
        p = _wire(srv.m_pdn_result({"job_id": job, **fw}))
        assert p["fullwave"]["used"] is False and p["fullwave"]["stale"] is False
        warn = [f for f in p["findings"] if f["rule"] == "PDN-FULLWAVE"]
        assert len(warn) == 1 and warn[0]["severity"] == "warn" and warn[0]["fix"].startswith("Run the full check")
        assert "quick check" in warn[0]["why"]
        assert p["fullwave"]["source"] is None  # the 2D curve signs off
        plain = srv.m_pdn_result({"job_id": job})
        assert not [f for f in plain["findings"] if f["rule"] == "PDN-FULLWAVE"]


# ---- the reader's exception, seconds from the run call (Task 20b fix round 2) ----------------------------------

def test_serve_closes_when_its_reader_fails(fake, speed, tmp_path, monkeypatch):
    """serve() closes the engine however its input ends: an exception while it reads a line (here a line that is not
    UTF-8) still cancels the running check, its openEMS group killed, before the exception leaves serve()."""
    monkeypatch.setenv("FAKE_OEMS", "slow:1")  # U1's run hangs until killed
    pids = tmp_path / "pids.txt"

    class WithBoard(rpc.Server):
        def __init__(self, out):
            super().__init__(out)
            self.boards["fw"] = _board()

    monkeypatch.setattr(rpc, "Server", WithBoard)
    out = io.StringIO()

    def replied(rid: int) -> dict:
        t0 = time.monotonic()
        while time.monotonic() - t0 < 20:
            for msg in map(json.loads, out.getvalue().splitlines()):
                if msg.get("id") == rid:
                    assert "error" not in msg, msg
                    return msg["result"]
            time.sleep(0.02)
        raise AssertionError(f"no reply {rid}")

    def stdin():
        yield _line(1, "pdn.start", board_id="fw", rail=RAIL) + "\n"
        job = replied(1)["job_id"]
        yield _line(2, "pdn.result", job_id=job) + "\n"
        replied(2)
        yield _line(3, "pdn.fullwave.run", job_id=job, mode="quick", preset="fast") + "\n"
        replied(3)
        _wait_for(pids)  # openEMS runs
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    t0 = time.monotonic()
    with pytest.raises(UnicodeDecodeError):
        rpc.serve(stdin(), out)
    oems, child = (int(x) for x in pids.read_text().split())
    assert time.monotonic() - t0 < 30 and not alive(oems) and not alive(child)


def test_seconds_count_from_run(fake, speed, monkeypatch):
    """The result's seconds is the check's wall time from the pdn.fullwave.run call, as its time limit (docs/rpc.md):
    the 300 s it waited for openEMS (an estimate holding it) count."""
    clock = FakeClock(step=0.001)
    monkeypatch.setattr(runner, "_clock", clock)
    with Engine() as srv:
        job = _pdn(srv)
        srv.fw_lock.acquire()  # an estimate's probe holds openEMS
        t0 = clock.now()
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})
        time.sleep(0.3)
        clock.t += 300.0
        srv.fw_lock.release()
        r = _wire(srv.m_pdn_fullwave_result(fw))
        assert 300.0 <= r["seconds"] <= clock.now() - t0


# ---- the check keeps its PDN job's plane model; the openEMS lookup reused (Task 20b fix round 2) ---------------

def _builds(monkeypatch) -> list[str]:
    """The keys of the plane models built (plane.run._build) from now on, in order."""
    pr, built = rpc.plane_run, []
    build = pr._build

    def counted(board, spec, refs, f_top, key, report):
        built.append(key)
        return build(board, spec, refs, f_top, key, report)

    monkeypatch.setattr(pr, "_build", counted)
    return built


def _during_runs(monkeypatch, built: list[str], then) -> list[int]:
    """runner.run_excitations doing `then` first (while the check is active, before its runs); the list gets the
    number of plane models built by then (`built`, _builds') at each call."""
    run, at = runner.run_excitations, []

    def busy(*a, **k):
        then()
        at.append(len(built))
        return run(*a, **k)

    monkeypatch.setattr(runner, "run_excitations", busy)
    return at


def test_check_keeps_its_pdn_jobs_plane_model(fake, speed, monkeypatch):
    """An active check keeps its PDN job's plane model cached until it finishes: four other PDN runs while it runs
    (plane.run.CACHE_SIZE entries) do not evict it, so its finishing (the rail run again with the check) evaluates
    it instead of building it again (34 s on the 8-layer board, past FINISH_S: docs/rpc.md). Once the check has
    finished, other runs evict it as before (least recently used first)."""
    pr = rpc.plane_run
    pr.clear_cache()  # nothing cached by earlier tests
    built = _builds(monkeypatch)
    with Engine() as srv:
        others = [f"o{i}" for i in range(pr.CACHE_SIZE)]  # the same copper, each its own plane model (its digest)
        for i, bid in enumerate(others):
            srv.boards[bid] = replace(_board(), sha256=f"another board {i}")
        kept = []

        def four_runs():
            for bid in others:
                _pdn(srv, bid)
            kept.append(key in pr._CACHE)

        at = _during_runs(monkeypatch, built, four_runs)
        job = _pdn(srv)
        key = srv._pdn_kept({"job_id": job})[1].result.z_board_key
        assert built == [key]
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})
        srv.m_pdn_fullwave_result(fw)
        assert kept == [True]  # four other runs while the check ran: still cached
        assert built.count(key) == 1 and len(built) == at[0]  # the finishing built nothing
        for bid in others:  # the check has finished: no longer kept
            _pdn(srv, bid)
        assert key not in pr._CACHE


def test_check_builds_an_evicted_plane_model_first(fake, speed, monkeypatch):
    """A check whose PDN job's plane model was evicted before it started (e.g. by plane maps of other rails) builds
    it again at its start, before its runs (in their share of the time limit), not in its finishing: by its runs the
    model is cached, and nothing is built after them."""
    pr = rpc.plane_run
    pr.clear_cache()  # nothing cached by earlier tests
    built = _builds(monkeypatch)
    with Engine() as srv:
        job = _pdn(srv)
        key = srv._pdn_kept({"job_id": job})[1].result.z_board_key
        pr.clear_cache()
        cached = []
        at = _during_runs(monkeypatch, built, lambda: cached.append(key in pr._CACHE))
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})
        assert srv.m_pdn_fullwave_result(fw)["comparison"] is not None
        assert cached == [True] and built.count(key) == 2 and len(built) == at[0]


def _rebuild_held(monkeypatch, then) -> list[str]:
    """plane.run._build doing `then` before its second build (a check's warm-up rebuild of an evicted model): the
    phases that build then reports, in order."""
    pr, calls, phases = rpc.plane_run, [], []
    build = pr._build

    def held(board, spec, refs, f_top, key, report):
        calls.append(key)
        if len(calls) < 2:
            return build(board, spec, refs, f_top, key, report)
        then()

        def seen(ev):
            phases.append(ev["phase"])
            report(ev)

        return build(board, spec, refs, f_top, key, seen)

    monkeypatch.setattr(pr, "_build", held)
    return phases


def test_cancel_stops_the_warm_up_rebuild(fake, speed, monkeypatch):
    """A check cancelled while it builds its PDN job's evicted plane model again (M20b.10) stops that build at its
    next phase (mesh, modes, sweep: the build checks the check's cancel there), not when it has ended: no model is
    cached half-built and no run starts; the error is "cancelled"."""
    import threading

    pr = rpc.plane_run
    pr.clear_cache()
    building, go = threading.Event(), threading.Event()
    starts = []
    monkeypatch.setattr(runner, "run_excitations", lambda *a, **k: starts.append(1))

    def wait():
        building.set()
        assert go.wait(20)

    phases = _rebuild_held(monkeypatch, wait)
    with Engine() as srv:
        job = _pdn(srv)
        key = srv._pdn_kept({"job_id": job})[1].result.z_board_key
        pr.clear_cache()
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})["fw_job_id"]
        assert building.wait(20)
        assert srv.m_pdn_fullwave_cancel({"fw_job_id": fw}) == {"cancelled": True}
        go.set()
        err = _err(srv.m_pdn_fullwave_result, {"fw_job_id": fw})
        assert err.code == rpc.FULLWAVE_CANCELLED and err.message == "cancelled"
        assert phases == ["mesh"] and key not in pr._CACHE and not starts


def test_time_limit_stops_the_warm_up_rebuild(fake, speed, monkeypatch):
    """A warm-up rebuild that uses up the runs' share of the time limit (the limit less FINISH_S) stops at its next
    phase with an error naming the time limit, instead of running on past it (M20b.10)."""
    pr = rpc.plane_run
    pr.clear_cache()
    clock = {"t": 1000.0}
    monkeypatch.setattr(runner, "_clock", lambda: clock["t"])
    starts = []
    monkeypatch.setattr(runner, "run_excitations", lambda *a, **k: starts.append(1))
    phases = _rebuild_held(monkeypatch, lambda: clock.update(t=clock["t"] + 600.0 - rpc.FINISH_S + 1.0))
    with Engine() as srv:
        job = _pdn(srv)
        pr.clear_cache()
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast", "time_limit_s": 600})
        err = _err(srv.m_pdn_fullwave_result, fw)
        assert err.code == rpc.FULLWAVE_ERROR and "time limit of 600 s" in err.message, err.message
        assert "plane model" in err.message and phases == ["mesh"] and not starts


def test_cancel_within_the_warm_up_refinement_leaves_the_model_whole(fake, speed, monkeypatch):
    """A check cancelled while its warm-up rebuild makes the extra convergence refinement (spec §5.6: after the
    rebuilt plane model is cached) stops at the refinement's next report ("cancelled"), and the next run of the rail
    refines and gives its result: the cached model is not left half-built (final re-review I-1: every later run of
    the rail raised AttributeError until the model was evicted)."""
    import threading

    pr = rpc.plane_run
    pr.clear_cache()
    real_h = pr.auto_h_of  # the pair (2, 1 mm), then the refinement to the 0.625 mm via floor
    monkeypatch.setattr(pr, "auto_h_of", lambda *a: replace(real_h(*a), h=2e-3))
    monkeypatch.setattr(pr, "_convergence", lambda *a, **k: (0.5, 0.0))  # every pair misses: each run refines
    starts = []
    monkeypatch.setattr(runner, "run_excitations", lambda *a, **k: starts.append(1))
    refining, go, calls = threading.Event(), threading.Event(), []
    finer = pr._finer

    def held(plane, f_top, report):  # the warm-up's refinement (the PDN job's run made the first) waits for `go`
        calls.append(plane.key)
        if len(calls) == 2:
            refining.set()
            assert go.wait(20)
        return finer(plane, f_top, report)

    monkeypatch.setattr(pr, "_finer", held)
    with Engine() as srv:
        job = _pdn(srv)
        key = srv._pdn_kept({"job_id": job})[1].result.z_board_key
        pr.clear_cache()
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "quick", "preset": "fast"})["fw_job_id"]
        assert refining.wait(20) and key in pr._CACHE  # the model cached again, its refinement under way
        assert srv.m_pdn_fullwave_cancel({"fw_job_id": fw}) == {"cancelled": True}
        go.set()
        err = _err(srv.m_pdn_fullwave_result, {"fw_job_id": fw})
        assert err.code == rpc.FULLWAVE_CANCELLED and err.message == "cancelled" and not starts
        again = srv.m_pdn_run({"board_id": "fw", "rail": RAIL})
        assert calls == [key] * 3 and again["quality"]["h2_mm"] == pytest.approx(0.625)
        assert any(w["text"].startswith("plane model not converged: from h = 1 mm to 0.625 mm")
                   for w in again["warnings"])


def test_time_limit_floor(fake, speed):
    """A time limit must leave the runs at least FW_RUNS_MIN_S after FINISH_S (M20b.10): below that minimum both
    the estimate and the run are refused (-32602 naming it); at it, the estimate takes it."""
    least = rpc.FINISH_S + rpc.FW_RUNS_MIN_S
    assert rpc.FW_RUNS_MIN_S >= runner.tail_s()  # a run stopped at its deadline still gets its tail
    with Engine() as srv:
        job = _pdn(srv)
        for method in (srv.m_pdn_fullwave_estimate, srv.m_pdn_fullwave_run):
            for low in (1.0, rpc.FINISH_S, least - 0.5):
                err = _err(method, {"job_id": job, "mode": "quick", "preset": "fast", "time_limit_s": low})
                assert err.code == INVALID_PARAMS and f"at least {least:g} s" in err.message, (method, low)
        assert srv.m_pdn_fullwave_estimate({"job_id": job, "mode": "quick", "time_limit_s": least})[
            "time_limit_s"] == least


def _counting_openems(tmp_path, monkeypatch) -> Path:
    """The fake openEMS behind a wrapper that counts its probes (a start without arguments: locate_openems's) in
    the returned file; found through EMSOLVER_OPENEMS."""
    exe = Path(os.environ["EMSOLVER_OPENEMS"])
    probes = tmp_path / "probes.log"
    probes.write_text("")
    (tmp_path / "counting").mkdir()
    wrapper = make_exe(tmp_path / "counting" / "openEMS", f"""import os, subprocess, sys
if len(sys.argv) == 1:
    fd = os.open({str(probes)!r}, os.O_WRONLY | os.O_APPEND)
    os.write(fd, b"probe\\n")
    os.close(fd)
sys.exit(subprocess.run([{str(exe)!r}, *sys.argv[1:]]).returncode)
""")
    monkeypatch.setenv("EMSOLVER_OPENEMS", str(wrapper))
    return probes


def _probes(path: Path) -> int:
    return len(path.read_text().split())


def test_currency_lookup_reused(fake, speed, tmp_path, monkeypatch):
    """pdn.result / report.export with the fw_job_id of a check on another PDN job judge its currency against the
    openEMS found now (_fw_version), looked up (a process spawned: locate_openems's probe) at most once per
    rpc.FW_VERSION_TTL_S: a memo hit within it spawns nothing; after it the openEMS is looked up again."""
    probes = _counting_openems(tmp_path, monkeypatch)
    monkeypatch.setattr(rpc, "FW_VERSION_TTL_S", 1.0)
    with Engine() as srv:
        job = _pdn(srv)
        fw = srv.m_pdn_fullwave_run({"job_id": job, "mode": "full", "preset": "fast"})["fw_job_id"]
        srv.m_pdn_fullwave_result({"fw_job_id": fw})
        other = _pdn(srv, "fw", {**RAIL, "port": {"ref": "C1"}})
        assert srv.m_pdn_result({"job_id": other, "fw_job_id": fw})["fullwave"]["stale"] is False
        n = _probes(probes)
        for _ in range(5):  # memo hits
            assert srv.m_pdn_result({"job_id": other, "fw_job_id": fw})["fullwave"]["stale"] is False
        assert _probes(probes) == n
        time.sleep(1.1)
        assert srv.m_pdn_result({"job_id": other, "fw_job_id": fw})["fullwave"]["stale"] is False
        assert _probes(probes) == n + 1
