import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "examples" / "demo" / "demo.kicad_pcb"
RAIL = {"net": "+0V85_CORE", "voltage": 0.85, "source": {"ref": "U3"},
        "sinks": [{"ref": "U1", "current_a": 9.0}, {"ref": "U5", "current_a": 2.5}], "budget_pct": 3.0,
        "load_step_a": 3.0, "vrm": {"r_ohm": 0.5e-3, "l_h": 0.8e-9}}


class Server:
    def __enter__(self):
        self.p = subprocess.Popen([sys.executable, "-m", "emsolver", "serve"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True, bufsize=1)
        self.n = 0
        self.notes = []
        return self

    def __exit__(self, *exc):
        self.p.stdin.close()
        self.p.wait(timeout=30)

    def _req(self, method, params):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n")
        self.p.stdin.flush()
        while True:
            msg = json.loads(self.p.stdout.readline())
            if msg.get("id") == self.n:
                return msg
            self.notes.append(msg)

    def call(self, method, **params):
        msg = self._req(method, params)
        assert "error" not in msg, msg
        return msg["result"]

    def call_err(self, method, **params):
        msg = self._req(method, params)
        assert "error" in msg, msg
        return msg["error"]


def test_open_and_classify():
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        assert "+0V85_CORE" in b["nets"] and b["layers"] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
        assert {"text": "zone GND/B.Cu has no fill: refill zones in KiCad (B) and save before solving",
                "severity": "unvalidated", "net": "GND", "code": "ZONE-UNFILLED"} in b["warnings"]
        cls = {c["net"]: c["cls"] for c in s.call("nets.classify", board_id=b["board_id"])}
        assert cls["+0V85_CORE"] == "power" and cls["SW_CORE"] == "switching"


def test_setup_error_code():
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        err = s.call_err("dc.run", board_id=b["board_id"], rail={"net": "+0V85_COR"})
        assert err["code"] == 1001 and "did you mean" in err["message"]


def test_file_error_and_unknown_method():
    with Server() as s:
        assert s.call_err("board.open", path=str(ROOT / "nope.kicad_pcb"))["code"] == 1002
        assert s.call_err("board.fly")["code"] == -32601
        assert s.call_err("board.open")["code"] == -32602
        assert s.call("engine.version")["version"]


def test_dc_job_with_progress_and_maps():
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        job = s.call("dc.run", board_id=b["board_id"], rail=RAIL)["job_id"]
        r = s.call("dc.result", job_id=job)
        assert r["converged"] and r["max_drop_v"] == pytest.approx(r["load_drops"]["U1"])
        g = r["grid"]
        drop = np.frombuffer(base64.b64decode(r["drop_mv"][g["layers"].index("In2.Cu")]), dtype=np.float32)
        assert drop.size == g["nx"] * g["ny"] and np.nanmax(drop) <= r["max_drop_v"] * 1e3 * 1.0001
        assert any(n.get("method") == "dc.progress" for n in s.notes)


def test_pdn_run_and_geometry():
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        p = s.call("pdn.run", board_id=b["board_id"], rail=RAIL)
        assert len(p["f"]) == len(p["z"]) == len(p["z_hi"]) > 321 and p["z_target"] == pytest.approx(0.0085)
        assert np.all(np.diff(p["f"]) > 0)  # 80/decade grid plus the points refined around each peak
        assert p["markers"]["M3"][0] == pytest.approx(786.5e6, rel=1e-3)
        geo = s.call("board.geometry", board_id=b["board_id"], layer="In2.Cu")
        assert "+0V85_CORE" in geo["nets"] and len(geo["vias"]) == 32


def test_bad_ref_net_and_port_are_setup_errors():
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        for method in ("pdn.run", "dc.run"):
            err = s.call_err(method, board_id=b["board_id"], rail={**RAIL, "ref_net": "GDN"})
            assert err["code"] == 1001 and "did you mean GND" in err["message"]
        err = s.call_err("pdn.run", board_id=b["board_id"], rail={**RAIL, "port": {"ref": "U11"}})
        assert err["code"] == 1001 and "port U11 not found" in err["message"]


def test_dc_result_via_currents():
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        r = s.call("dc.result", job_id=s.call("dc.run", board_id=b["board_id"], rail=RAIL)["job_id"])
        assert r["vias"] and set(r["vias"][0]) == {"name", "at_mm", "net", "from_layer", "to_layer", "current_a",
                                                   "connected", "limit_a", "uuid"}
        assert r["via_current_max_a"] == pytest.approx(max(abs(v["current_a"]) for v in r["vias"] if v["connected"]))


def test_findings_failure_keeps_the_dc_result(monkeypatch):
    import io

    from emsolver import rpc
    from emsolver.dc.run import run_dc

    def boom(*a, **k):
        raise ValueError("kaboom")

    monkeypatch.setattr(rpc, "run_dc", lambda b, rail, **kw: run_dc(b, rail, h0=1e-3, **kw))
    monkeypatch.setattr(rpc, "dc_findings", boom)
    srv = rpc.Server(io.StringIO())
    try:
        bid = srv.m_board_open({"path": str(DEMO)})["board_id"]
        r = srv.m_dc_result({"job_id": srv.m_dc_run({"board_id": bid, "rail": RAIL})["job_id"]})
        assert r["max_drop_v"] > 0 and r["drop_mv"] and r["load_drops"] and r["vias"]
        assert r["findings"] == []
        assert {"text": "findings unavailable: ValueError: kaboom", "severity": "unvalidated"} in r["warnings"]
        assert all(v["limit_a"] is not None for v in r["vias"])
        monkeypatch.setattr(rpc, "segment_limits_a", boom)
        r = srv.m_dc_result({"job_id": srv.m_dc_run({"board_id": bid, "rail": RAIL})["job_id"]})
        assert r["max_drop_v"] > 0 and r["vias"] and all(v["limit_a"] is None for v in r["vias"])
        assert {"text": "findings unavailable: ValueError: kaboom", "severity": "unvalidated"} in r["warnings"]
    finally:
        srv.pool.shutdown(wait=True)
        srv.job_pool.shutdown(wait=True)


def test_pdn_findings_failure_keeps_the_pdn_result(monkeypatch):
    import io

    from emsolver import rpc

    def boom(*a, **k):
        raise RuntimeError("nope")

    monkeypatch.setattr(rpc, "pdn_findings", boom)
    srv = rpc.Server(io.StringIO())
    try:
        bid = srv.m_board_open({"path": str(DEMO)})["board_id"]
        r = srv.m_pdn_run({"board_id": bid, "rail": RAIL})
        assert r["z"] and r["findings"] == []
        assert {"text": "findings unavailable: RuntimeError: nope", "severity": "unvalidated"} in r["warnings"]
    finally:
        srv.pool.shutdown(wait=True)
        srv.job_pool.shutdown(wait=True)


def test_only_the_two_most_recent_dc_results_are_kept(monkeypatch):
    import io

    from emsolver import rpc
    from emsolver.dc.run import run_dc

    monkeypatch.setattr(rpc, "run_dc", lambda b, rail, **kw: run_dc(b, rail, h0=1e-3, **kw))  # coarse: fast
    srv = rpc.Server(io.StringIO())
    try:
        bid = srv.m_board_open({"path": str(DEMO)})["board_id"]
        jobs = []
        for _ in range(3):
            jobs.append(srv.m_dc_run({"board_id": bid, "rail": RAIL})["job_id"])
            assert srv.m_dc_result({"job_id": jobs[-1]})["max_drop_v"] > 0
        with pytest.raises(rpc.RpcError) as e:
            srv.m_dc_result({"job_id": jobs[0]})
        assert e.value.code == 1004 and "no longer available; run again" in e.value.message
        assert srv.m_dc_result({"job_id": jobs[1]})["max_drop_v"] > 0  # touched: now the most recent
        jobs.append(srv.m_dc_run({"board_id": bid, "rail": RAIL})["job_id"])
        srv.m_dc_result({"job_id": jobs[3]})
        with pytest.raises(rpc.RpcError) as e:
            srv.m_dc_result({"job_id": jobs[2]})  # least recently used of the completed ones
        assert e.value.code == 1004
        assert srv.m_dc_result({"job_id": jobs[1]})
        with pytest.raises(rpc.RpcError) as e:
            srv.m_dc_result({"job_id": "nope"})
        assert e.value.code == -32602
        assert len(srv.jobs) == 2
    finally:
        srv.pool.shutdown(wait=True)
        srv.job_pool.shutdown(wait=True)


def test_non_object_message_is_an_invalid_request():
    with Server() as s:
        for line in ("[1, 2]", '"dc.run"', "3", '{"jsonrpc": "2.0", "id": 7, "method": 5}'):
            s.p.stdin.write(line + "\n")
            s.p.stdin.flush()
            msg = json.loads(s.p.stdout.readline())
            assert msg["error"]["code"] == -32600 and msg["id"] == (7 if "method" in line else None)
        assert s.call("engine.version")["version"]  # still serving


def test_json_encoding_converts_numpy_and_refuses_anything_else(monkeypatch):
    import io

    from emsolver import rpc

    out = io.StringIO()
    srv = rpc.Server(out)
    try:
        srv.send({"f": np.float64(1.5), "i": np.int64(2), "b": np.bool_(True), "a": np.arange(3), "m": np.eye(2)})
        assert json.loads(out.getvalue()) == {"f": 1.5, "i": 2, "b": True, "a": [0, 1, 2], "m": [[1, 0], [0, 1]]}
        with pytest.raises(TypeError, match="not JSON serializable"):
            srv.send({"x": object()})
        monkeypatch.setattr(rpc.Server, "m_engine_version", lambda self, params: {"version": object()})
        out.truncate(0), out.seek(0)
        srv._handle({"jsonrpc": "2.0", "id": 1, "method": "engine.version"})
        msg = json.loads(out.getvalue())
        assert msg["id"] == 1 and msg["error"]["code"] == -32603  # not a result with "version": null
    finally:
        srv.pool.shutdown(wait=True)
        srv.job_pool.shutdown(wait=True)


def test_board_open_lists_footprints_with_pad_bbox():
    with Server() as s:
        r = s.call("board.open", path=str(DEMO))
        u1 = next(f for f in r["footprints"] if f["ref"] == "U1")
        g = s.call("board.geometry", board_id=r["board_id"], layer="F.Cu")
        pts = [p for pad in g["pads"] if pad["ref"] == "U1" for p in pad["poly"]]
        x0, y0, x1, y1 = u1["bbox_mm"]
        assert pts and all(x0 < x < x1 and y0 < y < y1 for x, y in pts)
        assert {"ref", "value", "lib_id", "layer", "at_mm", "angle_deg", "bbox_mm"} <= u1.keys()


def test_board_geometry_has_pads_zones_and_arcs():
    with Server() as s:
        bid = s.call("board.open", path=str(DEMO))["board_id"]
        g2 = s.call("board.geometry", board_id=bid, layer="In2.Cu")
        assert [z["net"] for z in g2["zones"]] == ["+0V85_CORE"] and len(g2["zones"][0]["rings"]) >= 1
        all_arcs = [a for L in ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")
                    for a in s.call("board.geometry", board_id=bid, layer=L)["arcs"]]
        assert len(all_arcs) == 1 and len(all_arcs[0]["points"]) >= 3 and all_arcs[0]["width"] > 0
        assert all(p["net"] is not None and len(p["poly"]) >= 4 for p in g2["pads"])


def test_custom_pad_with_disjoint_parts_is_one_pads_entry_per_part():
    import dataclasses
    import io

    import emsolver.rpc as rpc
    from emsolver.io.kicad import load_kicad_pcb
    from emsolver.model import Pad

    def square(x0):  # a 0.5 mm square in the pad's own frame, metres
        return ((x0, 0.0), (x0 + 0.5e-3, 0.0), (x0 + 0.5e-3, 0.5e-3), (x0, 0.5e-3))

    # Two disjoint parts: custom = polygons, each polygon = (exterior, *holes), each ring = points.
    pad = Pad(ref="J9", number="7", net="+0V85_CORE", layers=("F.Cu",), shape="custom",
              center=(0.0, 0.0), size=(1.5e-3, 0.5e-3), angle_deg=0.0,
              custom=((square(0.0),), (square(1.0e-3),)))
    b = dataclasses.replace(load_kicad_pcb(str(DEMO)), pads=[pad])
    s = rpc.Server(io.StringIO())
    s.boards["t"] = b
    g = s.m_board_geometry({"board_id": "t", "layer": "F.Cu"})

    parts = [p for p in g["pads"] if p["ref"] == "J9"]
    assert len(parts) == 2
    assert all(p["number"] == "7" and p["net"] == "+0V85_CORE" for p in parts)
    assert [min(x for x, _ in p["poly"]) for p in parts] == pytest.approx([0.0, 1.0])
    assert all(len(p["poly"]) == 4 for p in parts)


def test_project_open_returns_board_and_rails():
    with Server() as s:
        r = s.call("project.open", path=str(ROOT / "examples/demo/demo.project.toml"))
        assert r["board_path"].endswith(".kicad_pcb")
        assert r["board"]["layers"] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
        assert r["rails"][0]["net"] == "+0V85_CORE" and r["rails"][0]["sinks"][0] == {"ref": "U1", "current_a": 9.0}
        assert s.call_err("project.open", path="/nope.toml")["code"] == 1002


def test_project_save_round_trips_over_rpc(tmp_path):
    import shutil
    shutil.copy(DEMO, tmp_path / "demo.kicad_pcb")
    with Server() as s:
        r = s.call("project.open", path=str(ROOT / "examples/demo/demo.project.toml"))
        out = s.call("project.save", path=str(tmp_path / "p.toml"), board="demo.kicad_pcb", rails=r["rails"],
                     overrides={"SW_CORE": "switching"})
        assert len(out["sha256"]) == 64
        r2 = s.call("project.open", path=str(tmp_path / "p.toml"))
        assert r2["rails"] == r["rails"] and r2["overrides"] == {"SW_CORE": "switching"}
        assert s.call_err("project.save", path=str(tmp_path / "q.toml"), board="demo.kicad_pcb",
                          rails=[{"net": "N", "voltage": -1}], overrides={})["code"] == -32602


def test_project_save_writes_the_board_relative_to_the_project_file_and_survives_a_move(tmp_path):
    """The app passes the absolute board path it opened; the file must hold a path relative to itself, with forward
    slashes, so the project can be moved, committed and shared between Windows and Linux."""
    import shutil
    work = tmp_path / "work"
    (work / "boards").mkdir(parents=True)
    shutil.copy(DEMO, work / "boards" / "demo.kicad_pcb")
    with Server() as s:
        for name, board in (("abs.toml", str((work / "boards" / "demo.kicad_pcb").resolve())),
                            ("rel.toml", "boards/demo.kicad_pcb")):
            s.call("project.save", path=str(work / name), board=board, rails=[RAIL], overrides={})
            assert 'board = "boards/demo.kicad_pcb"' in (work / name).read_text(encoding="utf-8"), name
        (work / "sub").mkdir()
        s.call("project.save", path=str(work / "sub" / "up.toml"), board=str(work / "boards" / "demo.kicad_pcb"),
               rails=[RAIL], overrides={})
        assert 'board = "../boards/demo.kicad_pcb"' in (work / "sub" / "up.toml").read_text(encoding="utf-8")
        moved = tmp_path / "moved"
        shutil.move(work, moved)
        for name in ("abs.toml", "rel.toml", "sub/up.toml"):
            r = s.call("project.open", path=str(moved / name))
            assert r["board_path"] == str((moved / "boards" / "demo.kicad_pcb").resolve()), name
            assert r["rails"][0]["net"] == RAIL["net"]


def test_board_close_drops_the_board_and_calls_on_it_say_so(tmp_path):
    """A re-open (file changed on disk, or another project opened) closes the board it replaced once the new one is
    loaded: the engine drops that parse, and a call on the old id gets an error that says it was closed."""
    changed = tmp_path / "demo.kicad_pcb"
    changed.write_bytes(DEMO.read_bytes() + b"\n")  # new content, new board_id
    with Server() as s:
        old = s.call("board.open", path=str(DEMO))["board_id"]
        new = s.call("board.open", path=str(changed))["board_id"]
        assert new != old and s.call("board.close", board_id=old) == {"closed": True}
        assert s.call("nets.classify", board_id=new)
        err = s.call_err("board.geometry", board_id=old, layer="F.Cu")
        assert err["code"] == -32602 and "closed" in err["message"] and old in err["message"]
        assert "unknown board_id" in s.call_err("nets.classify", board_id="nope")["message"]
        assert s.call("board.close", board_id=old) == {"closed": False}  # already closed: nothing to do
        assert s.call("board.close", board_id="nope") == {"closed": False}
        # opening the same content again gives the id back, open
        p = s.call("project.open", path=str(ROOT / "examples/demo/demo.project.toml"))
        assert p["board"]["board_id"] == old and s.call("nets.classify", board_id=old)
        assert s.call_err("board.close")["code"] == -32602


def test_engine_keeps_one_parse_when_each_reopen_closes_the_last(tmp_path):
    """Every disk change re-opens the board; closing the replaced one keeps one Board in the engine, not one per change."""
    import io
    from emsolver.rpc import Server as InProcess
    s = InProcess(io.StringIO())
    bid = s.m_board_open({"path": str(DEMO)})["board_id"]
    for k in range(3):
        f = tmp_path / f"v{k}.kicad_pcb"
        f.write_bytes(DEMO.read_bytes() + b"\n" * (k + 1))
        new = s.m_board_open({"path": str(f)})["board_id"]
        s.m_board_close({"board_id": bid})
        bid = new
    assert list(s.boards) == [bid]


FINDING_KEYS = {"id", "severity", "rule", "title", "why", "fix", "net", "layer", "at_mm", "f_hz", "value", "limit",
                "parts", "vias", "items"}


def test_results_carry_findings_and_via_limits():
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        r = s.call("dc.result", job_id=s.call("dc.run", board_id=b["board_id"], rail=RAIL)["job_id"])
        p = s.call("pdn.run", board_id=b["board_id"], rail=RAIL)
    assert r["findings"] and p["findings"]
    for f in r["findings"] + p["findings"]:
        assert set(f) == FINDING_KEYS and f["why"] and f["fix"] and f["severity"] in ("fail", "warn", "info")
    assert r["findings"][0]["rule"] == "DC-DROP" and r["findings"][0]["at_mm"] and len(r["findings"][0]["at_mm"]) == 2
    assert {f["rule"] for f in p["findings"]} >= {"PDN-TARGET", "PDN-FMAX", "MODEL-UNCONFIRMED"}
    assert all(v["limit_a"] == pytest.approx(1.795, abs=0.01) for v in r["vias"])  # 0.3 mm drills, 25 um plating


def test_pdn_run_has_share_and_element_impedance_per_element():
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        p = s.call("pdn.run", board_id=b["board_id"], rail=RAIL)
    names = ["VRM", *[d["name"] for d in p["decaps"]], "Plane C"]
    assert list(p["share"]) == list(p["z_elem"]) == names
    assert all(len(p["share"][k]) == len(p["z_elem"][k]) == len(p["f"]) for k in names)
    i = int(np.argmin(np.abs(np.log(np.array(p["f"]) / 1e5))))  # 100 kHz: the VRM carries most
    assert max(names, key=lambda k: p["share"][k][i]) == "VRM"
    assert all(z > 0 for k in names for z in p["z_elem"][k])


def test_pdn_planemap_returns_the_map_and_names_a_missing_plane_pair():
    with Server() as s:
        bid = s.call("board.open", path=str(DEMO))["board_id"]
        p = s.call("pdn.run", board_id=bid, rail=RAIL)
        m = s.call("pdn.planemap", board_id=bid, rail=RAIL, f_hz=2e7)
        z = np.frombuffer(base64.b64decode(m["z_ohm"]), dtype=np.float32)
        assert z.size == m["nx"] * m["ny"] and m["f_hz"] == 2e7 and len(m["port_mm"]) == 2
        assert {"x0_mm", "y0_mm", "h_mm"} <= m.keys() and np.isnan(z).any()
        assert m["z_port_ohm"] == pytest.approx(np.interp(2e7, p["f"], p["z"]), rel=0.02)
        assert s.call("pdn.planemap", board_id=bid, rail=RAIL, f_hz=2e7, n=48)["nx"] == 48
        dq = {"net": "DDR_DQ0", "voltage": 1.2, "source": {"ref": "U1"}, "sinks": [{"ref": "U1", "current_a": 0.1}],
              "port": {"ref": "U1"}}
        err = s.call_err("pdn.planemap", board_id=bid, rail=dq, f_hz=2e7)
        assert err == {"code": 1001, "message": "no plane pair for DDR_DQ0/GND"}
        err = s.call_err("pdn.planemap", board_id=bid, rail={**RAIL, "ref_net": "SW_CORE"}, f_hz=2e7)
        assert err == {"code": 1001, "message": "no plane pair for +0V85_CORE/SW_CORE"}
        for bad in ({"f_hz": 0}, {"f_hz": -1e6}, {"f_hz": "1e6"}, {"f_hz": True}, {"f_hz": 1e6, "n": 0},
                    {"f_hz": 1e6, "n": 2.5}, {"f_hz": 1e6, "n": 5000}):
            assert s.call_err("pdn.planemap", board_id=bid, rail=RAIL, **bad)["code"] == -32602, bad


def test_report_export_writes_the_report(tmp_path):
    out = tmp_path / "r.html"
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        job = s.call("dc.run", board_id=b["board_id"], rail=RAIL)["job_id"]
        s.call("dc.result", job_id=job)
        r = s.call("report.export", board_id=b["board_id"], rail=RAIL, dc_job_id=job, path=str(out))
    assert r == {"path": str(out), "verdict": "FAIL", "warn_findings": 11}
    assert "FAIL" in out.read_text(encoding="utf-8")


def test_report_export_with_an_evicted_dc_result_is_1004(tmp_path):
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        jobs = [s.call("dc.run", board_id=b["board_id"], rail=RAIL)["job_id"] for _ in range(3)]
        for j in jobs:
            s.call("dc.result", job_id=j)
        err = s.call_err("report.export", board_id=b["board_id"], rail=RAIL, dc_job_id=jobs[0],
                         path=str(tmp_path / "r.html"))
    assert err["code"] == 1004 and not (tmp_path / "r.html").exists()


def test_report_export_rejects_a_dc_job_of_another_rail(tmp_path):
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        job = s.call("dc.run", board_id=b["board_id"], rail=RAIL)["job_id"]
        s.call("dc.result", job_id=job)
        err = s.call_err("report.export", board_id=b["board_id"], rail={**RAIL, "budget_pct": 5.0}, dc_job_id=job,
                         path=str(tmp_path / "r.html"))
    assert err["code"] == -32602 and "budget_pct" in err["message"] and not (tmp_path / "r.html").exists()


def test_report_export_rejects_a_dc_job_of_another_board(tmp_path):
    with Server() as s:
        b1 = s.call("board.open", path=str(DEMO))
        other = tmp_path / "other.kicad_pcb"  # board_id is the content hash: change one byte
        other.write_bytes(Path(DEMO).read_bytes() + b"\n")
        b2 = s.call("board.open", path=str(other))
        job = s.call("dc.run", board_id=b1["board_id"], rail=RAIL)["job_id"]
        s.call("dc.result", job_id=job)
        err = s.call_err("report.export", board_id=b2["board_id"], rail=RAIL, dc_job_id=job, path=str(tmp_path / "r.html"))
    assert b1["board_id"] != b2["board_id"] and err["code"] == -32602 and "board" in err["message"]


def test_report_export_creates_directories_and_maps_file_errors(tmp_path):
    # The message must quote the path as the user typed it. On POSIX a backslash in the name exercises the same
    # escaping a Windows path meets (a repr() would double it); on Windows the separators already do.
    blocker = tmp_path / ("file" if os.sep == "\\" else "fi\\le")
    blocker.write_text("x")
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        job = s.call("dc.run", board_id=b["board_id"], rail=RAIL)["job_id"]
        s.call("dc.result", job_id=job)
        out = tmp_path / "new" / "sub" / "r.html"
        r = s.call("report.export", board_id=b["board_id"], rail=RAIL, dc_job_id=job, path=str(out))
        err = s.call_err("report.export", board_id=b["board_id"], rail=RAIL, dc_job_id=job, path=str(blocker / "r.html"))
    assert r["path"] == str(out) and out.is_file() and not list(out.parent.glob("*.tmp"))
    assert err["code"] == 1002 and str(blocker / "r.html") in err["message"]


def test_report_export_checks_the_rail_class_against_the_supplied_overrides(tmp_path):
    """R65: report.export takes the project's class overrides; without one for the rail net the class is unconfirmed."""
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        job = s.call("dc.run", board_id=b["board_id"], rail=RAIL)["job_id"]
        s.call("dc.result", job_id=job)
        a, c = tmp_path / "a.html", tmp_path / "c.html"
        r = s.call("report.export", board_id=b["board_id"], rail=RAIL, dc_job_id=job, path=str(a))
        s.call("report.export", board_id=b["board_id"], rail=RAIL, dc_job_id=job, path=str(c),
               overrides={"+0V85_CORE": "power"})
        bad = s.call_err("report.export", board_id=b["board_id"], rail=RAIL, dc_job_id=job, path=str(c), overrides=[1])
    assert r["verdict"] == "FAIL" and r["warn_findings"] >= 0
    assert "classified automatically" in a.read_text(encoding="utf-8")
    assert "confirmed by the user" in c.read_text(encoding="utf-8")
    assert bad["code"] == -32602


def test_geometry_and_dc_result_carry_uuids():
    from emsolver.io.kicad import load_kicad_pcb
    k10 = ROOT / "examples" / "demo-kicad10" / "demo.kicad_pcb"
    m = load_kicad_pcb(k10)
    with Server() as s:
        b = s.call("board.open", path=str(k10))
        assert {f["uuid"] for f in b["footprints"]} == {f.uuid for f in m.footprints}
        g = s.call("board.geometry", board_id=b["board_id"], layer="F.Cu")
        assert g["tracks"] and g["pads"]
        assert {t["uuid"] for t in g["tracks"]} <= {t.uuid for t in m.tracks if t.layer == "F.Cu"}
        assert {v["uuid"] for v in g["vias"]} == {v.uuid for v in m.vias}
        assert {p["uuid"] for p in g["pads"]} <= {p.uuid for p in m.pads} and all(p["uuid"] for p in g["pads"])
        assert all("uuid" in a for a in g["arcs"])
        r = s.call("dc.result", job_id=s.call("dc.run", board_id=b["board_id"], rail=RAIL)["job_id"])
        via_uuids = {v.uuid for v in m.vias}
        pad_uuids = {p.uuid for p in m.pads}
        for v in r["vias"]:
            assert len(v["uuid"]) == 36
            if v["name"].startswith("via "):
                assert v["uuid"] == m.vias[int(v["name"][4:])].uuid
            else:
                assert v["uuid"] in pad_uuids and v["uuid"] not in via_uuids
        assert any(v["name"].startswith("via ") for v in r["vias"])


def test_live_board_id_differs_from_file_id(tmp_path):
    import io
    import zstandard
    from emsolver.rpc import Server as InProcess
    s = InProcess(io.StringIO())
    f = s.m_board_open({"path": str(DEMO)})
    snap = tmp_path / "abcd.kicad_pcb.zst"
    snap.write_bytes(zstandard.ZstdCompressor().compress(DEMO.read_bytes()))
    lv = s.m_board_open({"path": str(snap), "live": True})
    assert f["live"] is False and lv["live"] is True and f["sha256"] == lv["sha256"] and len(f["sha256"]) == 64
    assert f["board_id"] == f["sha256"][:12]  # unchanged for file boards
    assert lv["board_id"] == "live-" + lv["sha256"][:12] != f["board_id"]
    assert s.boards[lv["board_id"]].live and not s.boards[f["board_id"]].live
    plain_live = s.m_board_open({"path": str(DEMO), "live": True})
    assert plain_live["board_id"] == lv["board_id"]


def test_board_open_live_must_be_boolean_and_corrupt_zst_is_a_file_error(tmp_path):
    bad = tmp_path / "bad.kicad_pcb.zst"
    bad.write_bytes(b"junk")
    with Server() as s:
        assert s.call_err("board.open", path=str(DEMO), live="yes")["code"] == -32602
        assert s.call_err("board.open", path=str(DEMO), live=1)["code"] == -32602
        assert s.call_err("board.open", path=str(bad))["code"] == 1002


def test_rpc_findings_carry_uuid_items():
    from emsolver.io.kicad import load_kicad_pcb
    k10 = ROOT / "examples" / "demo-kicad10" / "demo.kicad_pcb"
    m = load_kicad_pcb(k10)
    known = {x.uuid for x in [*m.footprints, *m.vias, *m.pads]}
    fps = {f.ref: f.uuid for f in m.footprints}
    with Server() as s:
        b = s.call("board.open", path=str(k10))
        r = s.call("dc.result", job_id=s.call("dc.run", board_id=b["board_id"], rail=RAIL)["job_id"])
        p = s.call("pdn.run", board_id=b["board_id"], rail=RAIL)
    for f in r["findings"] + p["findings"]:
        assert isinstance(f["parts"], list) and isinstance(f["vias"], list)
        assert len(set(f["items"])) == len(f["items"]) and set(f["items"]) <= known
        assert f["items"][:len(f["parts"])] == [fps[x] for x in f["parts"]]
    drop = [f for f in r["findings"] if f["rule"] == "DC-DROP"][0]
    assert drop["parts"] and drop["vias"] and len(drop["items"]) >= len(drop["parts"]) + 1
    zone = [f for f in r["findings"] if f["rule"] == "ZONE-FILL"]
    assert all(f["items"] == [] for f in zone)


def test_with_items_resolves_pad_barrels_and_skips_missing_uuids():
    from emsolver import rpc
    from emsolver.findings import Finding
    from emsolver.model import Footprint, Pad
    from cases import board_with
    pads = [Pad("U1", "5", "GND", ("F.Cu", "B.Cu"), "circle", (0, 0), (1e-3, 1e-3), 0.0, drill=0.3e-3, uuid="p1"),
            Pad("U1", "5", "GND", ("F.Cu", "B.Cu"), "circle", (1e-3, 0), (1e-3, 1e-3), 0.0, drill=0.3e-3, uuid="p2"),
            Pad("U1", "5", "GND", ("F.Cu",), "rect", (2e-3, 0), (1e-3, 1e-3), 0.0, uuid="p3"),
            Pad("U1", "6", "GND", ("F.Cu", "B.Cu"), "circle", (3e-3, 0), (1e-3, 1e-3), 0.0, drill=0.3e-3, uuid="p4")]
    fps = [Footprint("U1", "X", "L:X", "F.Cu", (0, 0), 0.0, uuid="f1"),
           Footprint("U2", "X", "L:X", "F.Cu", (0, 0), 0.0)]
    b = board_with(pads=pads, footprints=fps)
    f = Finding("", "warn", "DC-DROP", "t", "w", "f", None, None, None, None, "", "",
                parts=("U1", "U2", "U9"), vias=("pad U1.5", "pad U1.5", "pad U7.1"))
    assert rpc._with_items(b, f)["items"] == ["f1", "p1", "p2"]


def test_compare_stackup_rpc():
    layers = [{"name": n, "type": "copper", "thickness_mm": t, "parts": []}
              for n, t in (("F.Cu", 0.035), ("In1.Cu", 0.0175), ("In2.Cu", 0.0175), ("B.Cu", 0.035))]
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        got = s.call("board.compare_stackup", board_id=b["board_id"], stackup=layers)
        assert got["same"] is False and got["differences"]
        assert s.call("board.compare_stackup", board_id=b["board_id"], stackup=layers[:2])["differences"][0].startswith(
            "copper layers differ")
        for bad in (None, "x", [3], [{"name": "F.Cu"}], {"layers": []}):
            e = s.call_err("board.compare_stackup", board_id=b["board_id"], stackup=bad)
            assert e["code"] == -32602 and e["message"]
        assert s.call_err("board.compare_stackup", board_id=b["board_id"])["code"] == -32602


def _stale_k10(tmp_path):
    """The KiCad 10 demo with a GND track through the +0V85_CORE fill on In2.Cu (a stale fill of the rail net); the
    demo's own GND zone on B.Cu has no fill (ZONE-UNFILLED on the reference net)."""
    text = (ROOT / "examples" / "demo-kicad10" / "demo.kicad_pcb").read_text()
    seg = ('\t(segment (start 20 20) (end 25 20) (width 0.5) (layer "In2.Cu") (net "GND") '
           '(uuid "00000000-0000-0000-0000-000000000001"))\n')
    i = text.rstrip().rfind(")")
    p = tmp_path / "stale.kicad_pcb"
    p.write_text(text[:i] + seg + text[i:])
    return p


def test_dc_and_pdn_results_carry_the_rails_board_notes_and_not_other_nets(tmp_path):
    """C1: a stale or missing fill of the rail net or its ref_net (or an unvalidated note with no net) is in the
    dc.result and pdn.run warnings with its code, net, layer and at_mm, as the report counts it; other nets' notes
    and notes below unvalidated are not."""
    import io
    from emsolver.notes import CAUTION, UNVALIDATED, Note
    from emsolver.rpc import Server as InProcess
    s = InProcess(io.StringIO())
    bid = s.m_board_open({"path": str(_stale_k10(tmp_path))})["board_id"]
    s.boards[bid].warnings.extend([
        Note("zone DDR_DQ0/F.Cu overlaps GND copper by 1.00 mm²", UNVALIDATED, "DDR_DQ0", "ZONE-STALE", "F.Cu", (1.0, 2.0)),
        Note("a board-wide input note", UNVALIDATED), Note("copper islands ignored", CAUTION)])
    rail = {**RAIL, "ref_net": "GND"}
    dc = s.m_dc_result({"job_id": s.m_dc_run({"board_id": bid, "rail": rail})["job_id"]})
    pdn = s.m_pdn_run({"board_id": bid, "rail": rail})
    for ws in (dc["warnings"], pdn["warnings"]):
        stale = [w for w in ws if w.get("code") == "ZONE-STALE"]
        assert len(stale) == 1, ws
        assert stale[0]["net"] == "+0V85_CORE" and stale[0]["layer"] == "In2.Cu" and stale[0]["severity"] == "unvalidated"
        assert 20 <= stale[0]["at_mm"][0] <= 25 and abs(stale[0]["at_mm"][1] - 20) < 0.3
        assert stale[0]["text"].startswith("zone +0V85_CORE/In2.Cu overlaps GND copper")
        assert [w for w in ws if w.get("code") == "ZONE-UNFILLED"] == [
            {"text": "zone GND/B.Cu has no fill: refill zones in KiCad (B) and save before solving",
             "severity": "unvalidated", "net": "GND", "code": "ZONE-UNFILLED", "layer": "B.Cu"}]
        assert {"text": "a board-wide input note", "severity": "unvalidated"} in ws
        assert not any("DDR_DQ0" in w["text"] or w["text"] == "copper islands ignored" for w in ws)


def test_a_zst_board_is_always_live_whatever_the_flag_and_the_call(tmp_path):
    """M2: snapshots are the only .zst boards this tool makes, so every .kicad_pcb.zst opens live (never signed off)."""
    import io
    import zstandard
    from emsolver.rpc import Server as InProcess
    snap = tmp_path / "abcd.kicad_pcb.zst"
    snap.write_bytes(zstandard.ZstdCompressor().compress(DEMO.read_bytes()))
    upper = tmp_path / "EFGH.KICAD_PCB.ZST"
    upper.write_bytes(snap.read_bytes())
    s = InProcess(io.StringIO())
    for params in ({"path": str(snap)}, {"path": str(snap), "live": False}, {"path": str(upper)}):
        b = s.m_board_open(params)
        assert b["live"] is True and b["board_id"] == "live-" + b["sha256"][:12], params
        assert s.boards[b["board_id"]].live
    proj = tmp_path / "snap.project.toml"
    proj.write_text('version = 1\nboard = "abcd.kicad_pcb.zst"\n')
    pj = s.m_project_open({"path": str(proj)})
    assert pj["board"]["live"] is True and pj["board"]["board_id"].startswith("live-")
    assert s.boards[pj["board"]["board_id"]].live
    assert s.m_board_open({"path": str(DEMO)})["live"] is False  # a plain file stays a file board

