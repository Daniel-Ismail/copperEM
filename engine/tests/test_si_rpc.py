"""The signal integrity calls of the engine, and the command line."""

import json
from pathlib import Path

import pytest
from si_boards import board, pad, track
from test_rpc import InProc

from emsolver.cli import main
from emsolver.jsonrpc import RpcError
from emsolver.project import save_project
from emsolver.si.spec import SiError

DEMO = Path(__file__).resolve().parents[2] / "examples" / "demo" / "demo.kicad_pcb"
SI = {"targets": [{"label": "T", "kind": "single", "ohm": 55.0, "tol_pct": 20.0, "nets": ["A"], "confirmed": True}]}


def straight():
    return board([pad("U1", 0, 0), pad("U2", 20, 0)], [track(0, 0, 20, 0)])


def run(srv, si=SI, bid="x"):
    job = srv.m_si_run({"board_id": bid, "si": si})["job_id"]
    return job, srv.m_si_result({"job_id": job})


def test_result_and_report(tmp_path):
    with InProc() as srv:
        srv.boards["x"] = straight()
        job, r = run(srv)
        assert r["signed"] and r["checks"][0]["status"] == "pass"
        n = r["nets"][0]
        f = r["fields"]
        assert n["net"] == "A" and all(len(p) == len(f) for p in n["pieces"])
        free = next(p for p in n["pieces"] if not p[f.index("flags")] & 1)
        sec = r["sections"][free[f.index("section")]]
        assert sec["z0"][free[f.index("own")]] == free[f.index("z")] and sec["converged"]
        # L C = eps mu for the section, from the saved matrices alone
        assert sec["l_nh_m"][0][0] * 1e-9 / (sec["c_pf_m"][0][0] * 1e-12) == pytest.approx(sec["z0"][0] ** 2, rel=1e-3)
        json.dumps(r)
        out = srv.m_si_report({"job_id": job, "path": str(tmp_path / "s.html"), "data": True})
        page = (tmp_path / "s.html").read_text()
        assert out["verdict"] == "PASS" and "PASS" in page and "Impedance" in page
        assert json.loads(Path(out["data"]).read_text())["format"] == 1


def test_setup_errors_come_back_on_the_call():
    with InProc() as srv:
        srv.boards["x"] = straight()
        with pytest.raises(SiError, match="net Q"):
            srv.m_si_run({"board_id": "x", "si": {"targets": [{**SI["targets"][0], "nets": ["Q"]}]}})
        assert srv.classify_error(SiError("x"))[0] == 1001


def test_only_the_latest_run_is_kept_and_a_run_can_be_cancelled():
    with InProc() as srv:
        srv.boards["x"] = straight()
        old, _ = run(srv)
        good, _ = run(srv)
        with pytest.raises(RpcError, match="run again"):
            srv.m_si_result({"job_id": old})
        srv.job_pool.submit(lambda: __import__("time").sleep(0.3))
        srv.job_pool.submit(lambda: __import__("time").sleep(0.3))
        job = srv.m_si_run({"board_id": "x", "si": SI})["job_id"]  # waits behind the two
        assert srv.m_si_cancel({"job_id": job}) == {"cancelled": True}
        with pytest.raises(RpcError, match="cancelled"):
            srv.m_si_result({"job_id": job})
        assert srv.m_si_result({"job_id": good})["checks"]  # the result before it stays


def test_the_demo_board_suggests_its_pair_and_bus():
    with InProc() as srv:
        bid = srv.m_board_open({"path": str(DEMO)})["board_id"]
        s = srv.m_si_suggest({"board_id": bid})
    assert ["USB_D_P", "USB_D_N"] in s["pairs"]
    assert "GND" in s["references"] and "GND" not in s["signals"]


def test_a_project_with_signals_opens_and_saves(tmp_path):
    f = tmp_path / "p.toml"
    si = {"targets": [{"label": "USB", "kind": "diff", "ohm": 90.0, "tol_pct": 10.0, "pairs": [["USB_D_P", "USB_D_N"]]}]}
    with InProc() as srv:
        srv.m_project_save({"path": str(f), "board": str(DEMO), "rails": [], "si": si})
        assert srv.m_project_open({"path": str(f)})["si"]["targets"][0]["ohm"] == 90.0


def test_the_command_line_runs_a_project_with_signals_only(tmp_path, capsys):
    f = tmp_path / "p.toml"
    t = {"label": "USB", "kind": "diff", "ohm": 90.0, "tol_pct": 60.0, "pairs": [["USB_D_P", "USB_D_N"]], "confirmed": False}
    save_project(f, str(DEMO), [], {}, si={"targets": [t]})
    assert main(["run", str(f), "-o", str(tmp_path / "out")]) == 3
    got = capsys.readouterr()
    assert "USB_D_P / USB_D_N  SI" in got.out and "not confirmed" in got.out
    assert (tmp_path / "out" / "report-signals.html").exists() and (tmp_path / "out" / "signals.json").exists()
    save_project(f, str(DEMO), [], {}, si={"targets": [{**t, "ohm": 30.0, "tol_pct": 5.0}]})
    assert main(["run", str(f), "-o", str(tmp_path / "out")]) == 1
    save_project(f, str(DEMO), [], {}, si={"targets": [{**t, "pairs": [["NO_P", "NO_N"]]}]})
    assert main(["run", str(f), "-o", str(tmp_path / "out")]) == 2


def test_other_limits_reuse_the_calculation(monkeypatch):
    from emsolver import rpc

    calls = []
    solve = rpc.run_si
    monkeypatch.setattr(rpc, "run_si", lambda *a: calls.append(1) or solve(*a))
    with InProc() as srv:
        srv.boards["x"] = straight()
        run(srv)
        _, r = run(srv, {"targets": [{**SI["targets"][0], "ohm": 30.0, "tol_pct": 5.0}]})
        assert len(calls) == 1 and r["checks"][0]["status"] == "fail"
        run(srv, {**SI, "etch_um": 10.0})
        assert len(calls) == 2


def test_a_finding_carries_the_items_kicad_selects():
    with InProc() as srv:
        srv.boards["x"] = straight()
        _, r = run(srv, {"targets": [{**SI["targets"][0], "ohm": 20.0, "tol_pct": 5.0}]})
    assert r["findings"] and all(isinstance(f["items"], list) for f in r["findings"])
