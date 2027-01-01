import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from golden import assert_same_numbers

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
        p = s.call("pdn.run", board_id=b["board_id"], rail={**RAIL, "plane_model": "cavity"})
        assert len(p["f"]) == len(p["z"]) == len(p["z_hi"]) > 321 and p["z_target"] == pytest.approx(0.0085)
        assert np.all(np.diff(p["f"]) > 0)  # 80/decade grid plus the points refined around each peak
        assert p["markers"]["M3"][0] == pytest.approx(786.5e6, rel=1e-3)  # the legacy model's first cavity mode
        geo = s.call("board.geometry", board_id=b["board_id"], layer="In2.Cu")
        assert "+0V85_CORE" in geo["nets"] and len(geo["vias"]) == 32


def test_bad_ref_net_and_port_are_setup_errors():
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        for method in ("pdn.run", "dc.run", "pdn.start"):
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
        for line in ("[1, 2]", '"dc.run"', "3", '{"jsonrpc": "2.0", "id": 7, "method": 5}',
                     '{"jsonrpc": "2.0", "id": 7, "method": []}', '{"jsonrpc": "2.0", "id": 7, "method": {}}'):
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


def test_board_geometry_keeps_teardrops_apart_from_pours():
    import dataclasses
    import io

    from emsolver import rpc
    from emsolver.io.kicad import load_kicad_pcb
    from emsolver.model import Zone

    b = load_kicad_pcb(str(DEMO))
    (plane,) = [z for z in b.zones if z.layer == "In1.Cu"]
    tear = Zone("SIG", "In1.Cu", [[(0, 0), (1e-3, 0), (0, 1e-3)]], teardrops=frozenset({0}))
    s = rpc.Server(io.StringIO())
    s.boards["t"] = dataclasses.replace(b, zones=[plane, tear])
    g = s.m_board_geometry({"board_id": "t", "layer": "In1.Cu"})
    assert [z["net"] for z in g["zones"]] == [plane.net]
    assert [(z["net"], len(z["rings"])) for z in g["teardrops"]] == [("SIG", 1)]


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
    # the plane model: |Z| is over the target from below 1 MHz up to f_max, one interval that PDN-FMAX reports alone
    assert {f["rule"] for f in p["findings"]} >= {"PDN-FMAX", "MODEL-UNCONFIRMED"}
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
    assert r == {"path": str(out), "verdict": "FAIL", "warn_findings": 14}  # 3 of them COPPER-CURRENT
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


def test_project_view3d_and_rail_switches_round_trip_over_rpc(tmp_path):
    import shutil
    shutil.copy(DEMO, tmp_path / "demo.kicad_pcb")
    v3 = {"rail": "+0V85_CORE", "z_scale": 3.0, "show": {"current": True}, "notes_dismissed": ["X"]}
    with Server() as s:
        r = s.call("project.open", path=str(ROOT / "examples/demo/demo.project.toml"))
        assert r["view3d"] is None and "gnd_in_budget" not in r["rails"][0]
        rails = [dict(r["rails"][0], gnd_in_budget=True, computed_mount_l=True)]
        s.call("project.save", path=str(tmp_path / "p.toml"), board="demo.kicad_pcb", rails=rails, overrides={},
               view3d=v3)
        r2 = s.call("project.open", path=str(tmp_path / "p.toml"))
        assert r2["view3d"] == v3 and r2["rails"] == rails
        assert s.call_err("project.save", path=str(tmp_path / "q.toml"), board="demo.kicad_pcb", rails=rails,
                          overrides={}, view3d={"z_scale": "x"})["code"] == -32602


# ---- GND return in the DC job (own return only; budget switch gnd_in_budget) -----------------------------
GOLDEN = ROOT / "engine" / "tests" / "data" / "demo_dc_switch_off.golden.json"
RAIL_U1 = {**RAIL, "sinks": [{"ref": "U1", "current_a": 9.0}]}  # U5's GND pad sits on an unfilled zone: U1 alone


class InProc:
    """The server in this process, so tests can monkeypatch it and load synthetic boards."""

    def __enter__(self):
        import io

        from emsolver import rpc
        self.srv = rpc.Server(io.StringIO())
        return self.srv

    def __exit__(self, *exc):
        self.srv.pool.shutdown(wait=True)
        self.srv.job_pool.shutdown(wait=True)
        self.srv.return_pool.shutdown(wait=True)


def _b64f(s):
    return np.frombuffer(base64.b64decode(s), dtype=np.float32)


def test_dc_result_has_return_block():
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        r = s.call("dc.result", job_id=s.call("dc.run", board_id=b["board_id"], rail=RAIL_U1)["job_id"])
        ret = r["return"]
        assert ret is not None and r["return_error"] is None
        assert set(ret) == {"net", "source_ref", "converged", "delta", "h_mm", "grid", "j_a_per_mm", "load_rise_v",
                            "pad_rise_v", "vias", "warnings"}
        assert ret["net"] == "GND" and ret["converged"] and ret["load_rise_v"]["U1"] > 0
        assert set(ret["grid"]) == set(r["grid"]) and len(ret["j_a_per_mm"]) == len(ret["grid"]["layers"])
        g = ret["grid"]
        assert _b64f(ret["j_a_per_mm"][0]).size == g["nx"] * g["ny"]
        assert len(ret["vias"]) > 0 and set(ret["vias"][0]) == set(r["vias"][0])
        assert all(v["net"] == "GND" and v["limit_a"] > 0 for v in ret["vias"])
        assert any(k.startswith("U1.") for k in ret["pad_rise_v"])
        # switch off: the budget is the rail's, as before
        assert r["budget_mode"] == "rail" and r["load_total_v"] is None
        assert r["passed"] is (r["max_drop_v"] <= r["budget_v"])
        phases = [n["params"].get("phase") for n in s.notes if n.get("method") == "dc.progress"]
        assert {"rail", "return"} == set(phases)  # the two solves run side by side; phase tells them apart
        assert all({"step", "steps", "h"} <= set(n["params"]) for n in s.notes if n.get("method") == "dc.progress")


def test_demo_full_rail_return_error_keeps_the_rail_result():
    """The demo's U5 GND pad is on an unfilled zone: a true board property, named, and the rail result is intact."""
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        r = s.call("dc.result", job_id=s.call("dc.run", board_id=b["board_id"], rail=RAIL)["job_id"])
    assert r["return"] is None and "U5" in r["return_error"] and "GND" in r["return_error"]
    assert r["max_drop_v"] > 0 and r["drop_mv"] and r["load_drops"]["U5"] > 0 and r["vias"]
    assert r["budget_mode"] == "rail" and r["passed"] is False  # rail drop alone, as before


def test_switch_off_keeps_todays_numbers(tmp_path):
    """Golden captured from the engine at main (615ba81, recaptured when main was merged into view3d) for
    examples/demo (see the fixture's _source). Its report fields (report.export's verdict and warn count) now come
    with the rail's PDN on the plane model (plane_model absent: "2d"): checked at plan Task 15, the same as on the
    legacy model (FAIL on the DC drop, 11 warn findings), so the golden did not change."""
    golden = json.loads(GOLDEN.read_text())
    with Server() as s:
        p = s.call("project.open", path=str(ROOT / "examples" / "demo" / "demo.project.toml"))
        rail = p["rails"][0]
        assert "gnd_in_budget" not in rail  # an old project: switch off
        bid = p["board"]["board_id"]
        job = s.call("dc.run", board_id=bid, rail=rail)["job_id"]
        r = s.call("dc.result", job_id=job)
        e = s.call("report.export", board_id=bid, rail=rail, dc_job_id=job, path=str(tmp_path / "r.html"),
                   overrides=p["overrides"])
    current = [f for f in r["findings"] if f["rule"] == "COPPER-CURRENT"]  # newer than the golden
    assert len(current) == 3
    r["findings"] = [f for f in r["findings"] if f not in current]
    for k in golden:
        if k.startswith("report_") or k.startswith("_"):
            continue
        assert_same_numbers(r[k], golden[k], k)
    assert e["verdict"] == golden["report_verdict"] and e["warn_findings"] == golden["report_warn_findings"] + len(current)
    assert r["budget_mode"] == "rail" and r["load_total_v"] is None


def _strips_server(srv, rail_r, return_r, **rail_kw):
    from cases import rail_and_return_strips
    srv.boards["x"] = rail_and_return_strips(rail_r, return_r)
    rail = {"net": "VDD", "ref_net": "GND", "voltage": 1.0, "budget_pct": 3.0, "temp_c": 20.0,
            "source": {"ref": "J1"}, "sinks": [{"ref": "U1", "current_a": 1.0}], **rail_kw}
    return srv.m_dc_result({"job_id": srv.m_dc_run({"board_id": "x", "rail": rail})["job_id"]})


def test_switch_on_budget_uses_total():
    """Rail drop 2.5 % + own GND rise 1 % against a 3 % budget: passes on the rail alone, fails with the return."""
    with InProc() as srv:
        off = _strips_server(srv, 0.025, 0.010)
        on = _strips_server(srv, 0.025, 0.010, gnd_in_budget=True)
    assert off["passed"] is True and off["budget_mode"] == "rail" and off["load_total_v"] is None
    assert not [f for f in off["findings"] if f["rule"] == "GND-RISE"]
    assert on["budget_mode"] == "rail+return" and on["return_error"] is None
    assert on["load_drops"]["U1"] == pytest.approx(0.025, rel=0.01)
    assert on["return"]["load_rise_v"]["U1"] == pytest.approx(0.010, rel=0.01)
    assert on["load_total_v"]["U1"] == pytest.approx(on["load_drops"]["U1"] + on["return"]["load_rise_v"]["U1"])
    assert on["passed"] is False
    rise = [f for f in on["findings"] if f["rule"] == "GND-RISE"]
    assert len(rise) == 1 and rise[0]["severity"] == "fail" and "U1" in rise[0]["title"]
    assert on["max_drop_v"] == off["max_drop_v"]  # the rail numbers themselves do not change


def test_switch_on_within_budget_passes_on_total():
    with InProc() as srv:
        on = _strips_server(srv, 0.015, 0.010, gnd_in_budget=True)
    assert on["passed"] is True and on["load_total_v"]["U1"] == pytest.approx(0.025, rel=0.01)
    assert not [f for f in on["findings"] if f["rule"] == "GND-RISE"]


def test_switch_on_band_warning_and_note_on_the_total():
    """Final review I1: rail 2.0 % + return 0.8 % against 3 %: passes at nominal copper, the copper-tolerance
    warning and caution note fire on the total (not on the rail drop alone, which has margin)."""
    with InProc() as srv:
        off = _strips_server(srv, 0.020, 0.008)
        on = _strips_server(srv, 0.020, 0.008, gnd_in_budget=True)
    assert on["passed"] is True
    assert not [f for f in off["findings"] if f["rule"] == "DC-BAND"]
    assert not any("tolerance band" in w["text"] for w in off["warnings"])
    band = [f for f in on["findings"] if f["rule"] == "DC-BAND"]
    assert len(band) == 1 and "GND rise" in band[0]["why"]
    note = [w for w in on["warnings"] if "tolerance band" in w["text"]]
    assert len(note) == 1 and note[0]["severity"] == "caution" and "GND rise" in note[0]["text"]


def test_switch_on_return_missing_is_not_evaluated():
    with InProc() as srv:
        from dataclasses import replace

        from cases import rail_and_return_strips
        b = rail_and_return_strips(0.015, 0.010)
        srv.boards["x"] = replace(b, pads=[p for p in b.pads if not (p.ref == "U1" and p.net == "GND")])
        rail = {"net": "VDD", "ref_net": "GND", "voltage": 1.0, "budget_pct": 3.0, "temp_c": 20.0,
                "source": {"ref": "J1"}, "sinks": [{"ref": "U1", "current_a": 1.0}], "gnd_in_budget": True}
        r = srv.m_dc_result({"job_id": srv.m_dc_run({"board_id": "x", "rail": rail})["job_id"]})
    assert r["return"] is None and "U1" in r["return_error"]
    assert r["passed"] is None and r["load_total_v"] is None and r["budget_mode"] == "rail+return"
    assert r["max_drop_v"] == pytest.approx(0.015, rel=0.01)  # rail result intact


def test_return_failure_keeps_rail_result(monkeypatch):
    from emsolver import rpc

    def boom(*a, **k):
        raise RuntimeError("return exploded")

    monkeypatch.setattr(rpc, "run_return", boom)
    with InProc() as srv:
        bid = srv.m_board_open({"path": str(DEMO)})["board_id"]
        r = srv.m_dc_result({"job_id": srv.m_dc_run({"board_id": bid, "rail": RAIL_U1})["job_id"]})
        on = srv.m_dc_result({"job_id": srv.m_dc_run({"board_id": bid, "rail": {**RAIL_U1, "gnd_in_budget": True}})
                              ["job_id"]})
    assert r["max_drop_v"] > 0 and r["drop_mv"] and r["load_drops"] and r["vias"] and r["findings"]
    assert r["return"] is None and "RuntimeError: return exploded" in r["return_error"]
    assert r["passed"] is (r["max_drop_v"] <= r["budget_v"])
    assert on["return"] is None and on["return_error"] and on["max_drop_v"] == r["max_drop_v"]
    assert on["passed"] is (False if on["max_drop_v"] > on["budget_v"] else None)


def test_report_export_rejects_a_dc_job_run_with_the_other_gnd_switch(tmp_path):
    with InProc() as srv:
        bid = srv.m_board_open({"path": str(DEMO)})["board_id"]
        job = srv.m_dc_run({"board_id": bid, "rail": RAIL_U1})["job_id"]
        srv.m_dc_result({"job_id": job})
        from emsolver.rpc import RpcError
        with pytest.raises(RpcError) as e:
            srv.m_report_export({"board_id": bid, "rail": {**RAIL_U1, "gnd_in_budget": True}, "dc_job_id": job,
                                 "path": str(tmp_path / "r.html")})
    assert e.value.code == -32602 and "gnd_in_budget" in e.value.message and not (tmp_path / "r.html").exists()


def test_return_vias_get_via_current_findings_marked_return():
    """VIA-CURRENT also runs on the return's vias (switch on), with "(return)" in the title."""
    with InProc() as srv:
        bid = srv.m_board_open({"path": str(DEMO)})["board_id"]
        r = srv.m_dc_result({"job_id": srv.m_dc_run({"board_id": bid, "rail": {**RAIL_U1, "gnd_in_budget": True}})
                             ["job_id"]})
    over = {v["name"] for v in r["return"]["vias"] if v["connected"] and abs(v["current_a"]) > v["limit_a"]}
    ret = [f for f in r["findings"] if f["rule"] == "VIA-CURRENT" and "(return)" in f["title"]]
    assert len(ret) == len(over) and all(f["net"] == "GND" for f in ret)


def _unconverged_return(monkeypatch):
    """rpc.run_return solving the real return, then marked not converged with its unvalidated warning."""
    from dataclasses import replace

    from emsolver import rpc
    from emsolver.notes import UNVALIDATED, Note
    real = rpc.run_return

    def run(board, spec, *a, **k):
        ret, err = real(board, spec, *a, **k)
        note = Note("GND return: mesh not converged: max GND rise changed 5.0 % at the last refinement", UNVALIDATED)
        return replace(ret, dc=replace(ret.dc, converged=False, delta=0.05, warnings=[note])), err
    monkeypatch.setattr(rpc, "run_return", run)


def test_switch_on_unconverged_return_shows_in_top_level_warnings(monkeypatch):
    """The app reads top-level converged/warnings: with the return in the budget, its unvalidated notes are there
    ("GND return: ..."); with the switch off the top level is the rail's alone."""
    _unconverged_return(monkeypatch)
    with InProc() as srv:
        bid = srv.m_board_open({"path": str(DEMO)})["board_id"]
        on = srv.m_dc_result({"job_id": srv.m_dc_run({"board_id": bid, "rail": {**RAIL_U1, "gnd_in_budget": True}})
                              ["job_id"]})
        off = srv.m_dc_result({"job_id": srv.m_dc_run({"board_id": bid, "rail": RAIL_U1})["job_id"]})
    assert on["budget_mode"] == "rail+return" and on["return"]["converged"] is False
    top = [w for w in on["warnings"] if w["text"].startswith("GND return: ")]
    assert [w["severity"] for w in top] == ["unvalidated"] and "not converged" in top[0]["text"]
    assert on["warnings"][:len(off["warnings"])] == off["warnings"]
    assert not any(w["text"].startswith("GND return") for w in off["warnings"])
    assert off["return"]["warnings"] == on["return"]["warnings"]


def test_return_limit_failure_stays_in_the_return_block(monkeypatch):
    """A via-limit failure on the return's vias is a return note: switch off, the rail's top level is untouched."""
    from emsolver import rpc
    real, calls = rpc.segment_limits_a, []

    def limits(b, names):
        calls.append(names)
        if len(calls) % 2 == 0:  # the job asks for the rail's limits first, then the return's
            raise ValueError("no stackup for return")
        return real(b, names)
    monkeypatch.setattr(rpc, "segment_limits_a", limits)
    with InProc() as srv:
        bid = srv.m_board_open({"path": str(DEMO)})["board_id"]
        r = srv.m_dc_result({"job_id": srv.m_dc_run({"board_id": bid, "rail": RAIL_U1})["job_id"]})
    assert not any("findings unavailable" in w["text"] for w in r["warnings"])
    assert any(w["text"] == "GND return: findings unavailable: ValueError: no stackup for return"
               for w in r["return"]["warnings"])
    assert all(v["limit_a"] is None for v in r["return"]["vias"]) and any(v["limit_a"] for v in r["vias"])


def test_rail_failure_stops_the_return_solve(monkeypatch):
    """If the rail solve raises, the job does not leave its return solve running orphaned: it is stopped (at its next
    progress step) and waited for before the error is reported."""
    import threading
    import time

    from emsolver import rpc
    started, stopped = threading.Event(), threading.Event()

    def slow_return(board, spec, h0, progress):
        started.set()
        try:
            for i in range(300):  # 3 s at most, so a missing abort fails the test instead of hanging it
                progress({"step": i, "steps": 300, "h": 1e-3})
                time.sleep(0.01)
            return None, "ran to the end"
        finally:
            stopped.set()

    def bad_rail(*a, **k):
        started.wait(5)
        raise RuntimeError("rail exploded")
    monkeypatch.setattr(rpc, "run_return", slow_return)
    monkeypatch.setattr(rpc, "run_dc", bad_rail)
    with InProc() as srv:
        bid = srv.m_board_open({"path": str(DEMO)})["board_id"]
        job = srv.m_dc_run({"board_id": bid, "rail": RAIL_U1})["job_id"]
        with pytest.raises(RuntimeError, match="rail exploded"):
            srv.m_dc_result({"job_id": job})
        assert stopped.is_set()
        t = time.perf_counter()
    assert time.perf_counter() - t < 1.0  # shutting the pools down did not wait for a still running return


def test_pdn_run_with_computed_mount_l_reports_mounts():
    with Server() as s:
        p = s.call("project.open", path=str(ROOT / "examples" / "demo" / "demo.project.toml"))
        rail = dict(p["rails"][0], computed_mount_l=True, plane_model="cavity")  # the switch is the legacy model's
        r = s.call("pdn.run", board_id=p["board"]["board_id"], rail=rail)
    assert r["mount_validated"][0] is True and "FastHenry" in r["mount_validated"][1]
    assert {m["ref"] for m in r["mounts"]} == {"C10", "C11", "C30", "C31", "C32", "C33"}
    m = r["mounts"][0]
    assert set(m) == {"ref", "group", "mount_h", "surface_h", "via_h", "dominant", "formula", "path_mm", "error",
                      "used_in_pdn"}
    assert m["used_in_pdn"] and m["error"] is None and set(m["path_mm"]) == {"rail", "ret"}
    for d in r["decaps"]:
        assert d["esl_body"] > 0 and len(d["mounts"]) == d["n"] and "esl" not in d["unconfirmed_fields"]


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



def test_gnd_rise_finding_carries_its_load_and_items():
    """Merge of main (PR #4): GND-RISE has the wire shape of main's findings: `parts` is the load, `items` present."""
    with InProc() as srv:
        on = _strips_server(srv, 0.025, 0.010, gnd_in_budget=True)
    rise = [f for f in on["findings"] if f["rule"] == "GND-RISE"]
    assert len(rise) == 1 and rise[0]["parts"] == ["U1"] and rise[0]["vias"] == [] and isinstance(rise[0]["items"], list)
    assert all({"parts", "vias", "items"} <= set(f) for f in on["findings"])


# ---- PDN jobs on the plane model (plan Task 15) ---------------------------------------------------------------------
RAIL_CAVITY = {**RAIL, "plane_model": "cavity"}  # the legacy lumped model (RAIL: the plane model, the default)
PDN_KEYS = {"f", "z", "z_lo", "z_hi", "z_target", "f_max", "markers", "unconfirmed", "warnings", "decaps", "mounts",
            "mount_validated", "share", "z_elem", "findings", "hold"}  # pdn.run before the plane model, and its hold
LEGACY_WHY = "or a fallback to the legacy model (see the job's warnings)"  # ends every legacy-model job's refusal
PLANE_KEYS = {"model", "ports", "effectiveness", "quality", "legacy_z", "other_loads", "plane_validated", "fullwave"}
DEMO_PORTS = ["C10", "C11", "C30", "C31", "C32", "C33", "U1", "U3"]  # Z_board's order: decaps, loads, the VRM


def _row_approx(want: dict, **tol) -> dict:
    """A row of the effectiveness table as pytest.approx takes it: the numbers within the tolerance, the rest (the
    part's ref, a None) by equality (pytest 9.2 refuses a string under a relative tolerance)."""
    return {k: v if v is None or isinstance(v, (str, bool)) else pytest.approx(v, **tol) for k, v in want.items()}


def _job(srv, rail=RAIL, board_id=None):
    """(job_id, pdn.result) of a PDN job on the demo board (opened when board_id is None)."""
    bid = board_id or srv.m_board_open({"path": str(DEMO)})["board_id"]
    job = srv.m_pdn_start({"board_id": bid, "rail": rail})["job_id"]
    return job, srv.m_pdn_result({"job_id": job})


def _kept_result(srv, job):
    """The engine's PdnResult of a kept PDN job (in-process tests only)."""
    return srv.pdn_jobs[job].result().result


def _rpc_error(fn, params):
    from emsolver.rpc import RpcError
    with pytest.raises(RpcError) as e:
        fn(params)
    return e.value


def test_pdn_start_result_progress():
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        job = s.call("pdn.start", board_id=b["board_id"], rail=RAIL)
        r = s.call("pdn.result", job_id=job["job_id"])
        again = s.call("pdn.result", job_id=job["job_id"])  # kept: fetched again
        err = s.call_err("pdn.start", board_id=b["board_id"], rail={**RAIL, "ref_net": "GDN"})
    assert set(job) == {"job_id"} and err["code"] == 1001  # a setup error comes back on the call itself
    assert set(r) == PDN_KEYS | PLANE_KEYS and r["model"] == "2d" and again == r
    prog = [n["params"] for n in s.notes if n.get("method") == "pdn.progress"]
    assert prog and all(set(p) == {"job_id", "phase", "step", "steps"} for p in prog)
    assert {p["job_id"] for p in prog} == {job["job_id"]}
    assert {p["phase"] for p in prog} == {"mesh", "modes", "sweep", "converge"}  # a cold engine: every phase
    assert all(isinstance(p["step"], int) and 0 <= p["step"] <= p["steps"] for p in prog)
    order = [p["phase"] for p in prog]
    assert order.index("mesh") < order.index("modes") < order.index("sweep") < order.index("converge")


def test_pdn_wire_ports_carry_the_connection(demo_board, demo_spec_2d, demo_pdn_2d):
    """pdn.result's ports[] (docs/rpc.md): every row's connection ("vias" | "on_plate" | "path"); a path port's
    path_mm, path_r_ohm, path_l_h, entries and shared_with (copper-path plan Task 6), the others none of them."""
    from dataclasses import replace

    from emsolver.rpc import _pdn_wire

    rows = [dict(p) for p in demo_pdn_2d.ports]
    rows[0] = {**rows[0], "connection": "path", "n_vias": 0, "path_mm": 20.47, "path_r_ohm": 0.02, "path_l_h": 5.3e-9,
               "entries": ["V0", "EIVDD.0.1"], "shared_with": ["C11"]}
    rows[1] = {**rows[1], "connection": "on_plate"}
    got = json.loads(json.dumps(_pdn_wire(demo_board, demo_spec_2d, replace(demo_pdn_2d, ports=rows), [], [])))
    path, plate, *rest = got["ports"]
    assert path == {"name": rows[0]["name"], "kind": "decap", "ref": rows[0]["ref"], "at_mm": rows[0]["xy_mm"],
                    "layer": rows[0]["layer"], "n_vias": 0, "connection": "path", "path_mm": 20.47,
                    "path_r_ohm": 0.02, "path_l_h": 5.3e-9, "entries": ["V0", "EIVDD.0.1"], "shared_with": ["C11"],
                    "relief": []}
    assert plate["connection"] == "on_plate" and "path_mm" not in plate
    assert all(p["connection"] == "vias" and "entries" not in p for p in rest)


def test_pdn_wire_carries_relief_and_the_reports_hold_reasons(demo_board, demo_spec_2d, demo_pdn_2d):
    """Ruling R10.3 (docs/rpc.md): every port of pdn.result's ports[] carries `relief` (its pads in the relief form,
    [] when none) and the rail carries `hold`, the report's own PDN hold reasons in its words
    (report.pdn_hold_reasons with the rail's validation status and the board's live flag): a port in the relief form
    is among them, so the app holds the rail as the report does."""
    from dataclasses import replace

    from emsolver.report import pdn_hold_reasons
    from emsolver.results import validation_status
    from emsolver.rpc import _pdn_wire

    clean = replace(demo_pdn_2d, unconfirmed=[], warnings=[])
    board = replace(demo_board, warnings=[])
    got = json.loads(json.dumps(_pdn_wire(board, demo_spec_2d, clean, [], [])))
    assert got["hold"] == [] and all(p["relief"] == [] for p in got["ports"])
    rows = [dict(p) for p in clean.ports]
    rows[0] = {**rows[0], "relief": ["1"]}
    held = replace(clean, ports=rows)
    got = json.loads(json.dumps(_pdn_wire(board, demo_spec_2d, held, [], [])))
    assert got["ports"][0]["relief"] == ["1"] and all(p["relief"] == [] for p in got["ports"][1:])
    status = validation_status({}, {demo_spec_2d.net: held}, board.warnings)
    assert got["hold"] == pdn_hold_reasons(held, status) and len(got["hold"]) == 2
    assert got["hold"][0].startswith(f"{rows[0]['ref']} reaches its plate through a thermal relief, a form the 2D "
                                     "model reads low against FastHenry (path_mixed_rail_spokes -31.4 %")
    assert got["hold"][1] == status
    live = json.loads(json.dumps(_pdn_wire(replace(board, live=True), demo_spec_2d, clean, [], [])))
    assert live["hold"] == ["solved live from KiCad (board not saved)"]


def test_pdn_wire_carries_plate_pads_and_their_hold_reason(demo_board, demo_spec_2d, demo_pdn_2d):
    """docs/rpc.md: a port in the plate-pad form (paths.find_plate_pads) carries `plate_pads` on pdn.result's ports[]
    (its pads lying on their plate; present only where set, as in the PdnResult row, so a
    result with none is as before) and `hold` holds the report's reason for it, in its words."""
    from dataclasses import replace

    from emsolver.pdn.plane.paths import plate_pad_miss
    from emsolver.report import pdn_hold_reasons
    from emsolver.results import validation_status
    from emsolver.rpc import _pdn_wire

    clean = replace(demo_pdn_2d, unconfirmed=[], warnings=[])
    board = replace(demo_board, warnings=[])
    got = json.loads(json.dumps(_pdn_wire(board, demo_spec_2d, clean, [], [])))
    assert got["hold"] == [] and all("plate_pads" not in p for p in got["ports"])
    rows = [dict(p) for p in clean.ports]
    rows[0] = {**rows[0], "plate_pads": ["1", "3"]}
    held = replace(clean, ports=rows)
    got = json.loads(json.dumps(_pdn_wire(board, demo_spec_2d, held, [], [])))
    assert got["ports"][0]["plate_pads"] == ["1", "3"] and all("plate_pads" not in p for p in got["ports"][1:])
    status = validation_status({}, {demo_spec_2d.net: held}, board.warnings)
    words = (f"{rows[0]['ref']} has a pad on its plate, a form the 2D model reads low against "
             f"FastHenry ({plate_pad_miss()})")
    assert got["hold"] == pdn_hold_reasons(held, status) == [words, status]


def test_pdn_wire_carries_the_local_correction(demo_board, demo_spec_2d, demo_pdn_2d):
    """docs/rpc.md: a port of the local correction set carries `local_h` (H) and `local` ("corrected" or
    "not corrected: <reason>") on pdn.result's ports[] (present only where set, as in the PdnResult row); a corrected
    port's plate_pads stay, and `hold` holds nothing for it."""
    from dataclasses import replace

    from emsolver.rpc import _pdn_wire

    clean = replace(demo_pdn_2d, unconfirmed=[], warnings=[])
    board = replace(demo_board, warnings=[])
    got = json.loads(json.dumps(_pdn_wire(board, demo_spec_2d, clean, [], [])))
    assert all("local" not in p and "local_h" not in p for p in got["ports"])
    rows = [dict(p) for p in clean.ports]
    rows[0] = {**rows[0], "plate_pads": ["1"], "local": "corrected", "local_h": -1.5e-11}
    rows[1] = {**rows[1], "local": "not corrected: the local solve did not converge", "local_h": 0.0}
    got = json.loads(json.dumps(_pdn_wire(board, demo_spec_2d, replace(clean, ports=rows), [], [])))
    assert {k: got["ports"][0][k] for k in ("plate_pads", "local", "local_h")} == {
        "plate_pads": ["1"], "local": "corrected", "local_h": -1.5e-11}
    assert (got["ports"][1]["local"], got["ports"][1]["local_h"]) == (
        "not corrected: the local solve did not converge", 0.0)
    assert all("local" not in p for p in got["ports"][2:]) and got["hold"] == []


def test_pdn_run_compat_fields():
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))
        r = s.call("pdn.run", board_id=b["board_id"], rail=RAIL)
        c = s.call("pdn.run", board_id=b["board_id"], rail=RAIL_CAVITY)
        res = s.call("pdn.result", job_id=s.call("pdn.start", board_id=b["board_id"], rail=RAIL)["job_id"])
    assert set(r) == set(c) == set(res) == PDN_KEYS | PLANE_KEYS  # pdn.run = pdn.start + pdn.result
    for k in ("f", "z", "z_lo", "z_hi", "legacy_z"):
        assert r[k] == pytest.approx(res[k], rel=1e-12, abs=0), k
    assert r["markers"] == res["markers"] and r["effectiveness"] == res["effectiveness"]
    n = len(r["f"])
    assert r["model"] == "2d" and len(r["z"]) == len(r["z_lo"]) == len(r["z_hi"]) == len(r["legacy_z"]) == n
    assert r["fullwave"] is None and r["plane_validated"][0] is True and r["plane_validated"][1]
    assert [p["name"] for p in r["ports"]] == DEMO_PORTS
    keys = {"name", "kind", "ref", "at_mm", "layer", "n_vias", "connection", "relief"}
    assert all(set(p) == keys for p in r["ports"])
    assert all(p["relief"] == [] for p in r["ports"]) and all(isinstance(x["hold"], list) for x in (r, c, res))
    assert all(p["connection"] == "vias" for p in r["ports"])  # the demo's ports reach the planes through vias
    assert [p["kind"] for p in r["ports"]] == ["decap"] * 6 + ["load", "vrm"]
    assert all(len(p["at_mm"]) == 2 and p["n_vias"] >= 1 for p in r["ports"])
    q = r["quality"]
    assert set(q) == {"h_mm", "h2_mm", "delta", "peak_shift", "converged", "modes", "guard_err", "solve_s", "unknowns"}
    assert q["converged"] is True and q["h_mm"] == pytest.approx(2.0) and q["h2_mm"] == pytest.approx(1.0)
    assert q["modes"] > 0 and q["unknowns"] > 3000 and 0 <= q["guard_err"] <= 5e-3 and q["solve_s"] > 0
    assert [e["ref"] for e in r["effectiveness"]] == DEMO_PORTS[:6]
    assert all(set(e) == {"ref", "dist_mm", "l_eff_h", "share", "dz_removed_ohm"} for e in r["effectiveness"])
    assert r["other_loads"] == {}  # U5 has no via into the cavity, nor GND copper to a GND plate: left out, noted
    assert any(w["text"].startswith("U5 (load): its GND copper outside the plates") for w in r["warnings"])
    assert r["mount_validated"][0] is True and len(r["mounts"]) == 6 and not any(m["used_in_pdn"] for m in r["mounts"])
    assert {f["rule"] for f in r["findings"]} >= {"PDN-FMAX", "MODEL-UNCONFIRMED"}
    # share and z_elem: the plane model's elements (VRM, groups, Plane C), aligned with f
    names = ["VRM", *[d["name"] for d in r["decaps"]], "Plane C"]
    assert list(r["share"]) == list(r["z_elem"]) == names
    assert all(len(r["share"][k]) == len(r["z_elem"][k]) == n for k in names)
    f = np.array(r["f"])
    for d in r["decaps"]:  # a group alone: its n parts in parallel, each with the body ESL the plane model attaches
        w = 2 * np.pi * f
        one = d["esr"] + 1j * w * d["esl_body"] + 1 / (1j * w * d["c"] * d["derate"])
        assert r["z_elem"][d["name"]] == pytest.approx(np.abs(one / d["n"]), rel=1e-12)
    assert r["share"]["VRM"][0] == pytest.approx(1.0, abs=0.05)  # 100 kHz: the VRM carries the load current
    # the legacy model: its numbers as before, and the plane-model fields empty
    assert c["model"] == "cavity" and c["ports"] == [] and c["effectiveness"] == [] and c["quality"] is None
    assert c["legacy_z"] is None and c["other_loads"] == {} and c["plane_validated"] is None and c["fullwave"] is None
    assert c["markers"]["M3"][0] == pytest.approx(786.5e6, rel=1e-3)
    assert list(c["share"]) == list(c["z_elem"]) == names
    # legacy_z is the legacy model's |Z| on the plane model's frequencies
    both, i, j = np.intersect1d(r["f"], c["f"], return_indices=True)
    assert len(both) > 300 and np.array(r["legacy_z"])[i] == pytest.approx(np.array(c["z"])[j], rel=1e-12)


def test_pdn_effectiveness_cursor(monkeypatch):
    import time

    from emsolver import rpc
    from emsolver.pdn.plane import run as pr
    from emsolver.pdn.plane.network import effectiveness, z_elements

    def independent(result, f_cursor):  # network.effectiveness on the run's own port matrix at f_cursor and its band
        curve = pr.curve_for(result, "U1")
        band = result.f[result.f <= result.f_max]
        f3 = np.unique([1e6, f_cursor, *band])
        return effectiveness(curve.zb(f3, 1.0), z_elements(f3, curve.ports, curve.decaps, curve.vrm), f3, curve.load,
                             curve.ports, f_cursor, np.isin(f3, band))

    with InProc() as srv:
        bid = srv.m_board_open({"path": str(DEMO)})["board_id"]
        job, r = _job(srv, board_id=bid)
        result = _kept_result(srv, job)
        cursor = r["markers"]["M1"][0]  # the run's own cursor: the run's own rows
        same = srv.m_pdn_effectiveness({"job_id": job, "f_hz": cursor})
        assert same["f_hz"] == cursor and same["note"] is None
        for a, b in zip(same["effectiveness"], r["effectiveness"], strict=True):
            assert a == _row_approx(b, rel=1e-12)
        t = time.perf_counter()
        at = srv.m_pdn_effectiveness({"job_id": job, "f_hz": 20e6})
        dt = time.perf_counter() - t
        assert dt <= 0.5, f"pdn.effectiveness took {dt:.3f} s"
        assert at["f_hz"] == 20e6 and at["note"] is None
        want = independent(result, 20e6)
        assert [x["ref"] for x in at["effectiveness"]] == [x["ref"] for x in want] == DEMO_PORTS[:6]
        for a, w in zip(at["effectiveness"], want):
            assert a == _row_approx(w, rel=1e-9)
        for a, b in zip(at["effectiveness"], r["effectiveness"]):  # the cursor moves the share only
            assert (a["dist_mm"], a["l_eff_h"], a["dz_removed_ohm"]) == pytest.approx(
                (b["dist_mm"], b["l_eff_h"], b["dz_removed_ohm"]), rel=1e-12)
        assert any(abs(a["share"] / b["share"] - 1) > 0.01 for a, b in zip(at["effectiveness"], r["effectiveness"]))
        # a run swept with direct solves (grid_only): no plane solve, the nearest frequency of its sweep, said so
        real = pr.curve_for

        def grid_only(res, port):
            c = real(res, port)
            if c is not None:
                c.grid_only = True
            return c

        monkeypatch.setattr(rpc, "curve_for", grid_only)
        snap = srv.m_pdn_effectiveness({"job_id": job, "f_hz": 20e6})
        k = int(np.argmin(np.abs(np.log(result.f / 20e6))))
        assert snap["f_hz"] == result.f[k] != 20e6 and "nearest" in snap["note"]
        off = result.f[k] / 20e6 - 1  # which frequency, and how far from the one asked for
        assert f"rows are at {result.f[k]:.6g} Hz, the nearest of them to the 2e+07 Hz asked for" in snap["note"]
        assert f"({abs(off) * 100:.2g} % {'above' if off > 0 else 'below'} it; no plane solve)" in snap["note"]
        assert "of its" not in snap["note"]  # every frequency of the run held: nothing more to say
        for a, w in zip(snap["effectiveness"], independent(result, float(result.f[k]))):
            assert a == _row_approx(w, rel=1e-9)
        monkeypatch.setattr(rpc, "curve_for", real)
        # above the 2D sweep's top (the cursor on an applied full check's longer sweep): the rows at the top, said so
        top = float(result.f[-1])
        up = srv.m_pdn_effectiveness({"job_id": job, "f_hz": 2e9})
        assert up["f_hz"] == top and f"its top, {top:.6g} Hz" in up["note"] and "2e+09 Hz asked for" in up["note"]
        for a, w in zip(up["effectiveness"], independent(result, top)):
            assert a == _row_approx(w, rel=1e-9)
        for bad in ({"f_hz": 0}, {"f_hz": -1e6}, {"f_hz": "1e6"}, {"f_hz": True}, {"f_hz": 1e4}, {}):
            assert _rpc_error(srv.m_pdn_effectiveness, {"job_id": job, **bad}).code == -32602, bad
        low = _rpc_error(srv.m_pdn_effectiveness, {"job_id": job, "f_hz": 1e4}).message  # only below the start
        assert low == (f"parameter 'f_hz' must not lie below the run's sweep, which starts at {result.f[0]:g} Hz "
                       "(above its top, the rows are at the top)"), low
        legacy, _ = _job(srv, RAIL_CAVITY, bid)
        e = _rpc_error(srv.m_pdn_effectiveness, {"job_id": legacy, "f_hz": 20e6})
        assert e.code == -32602 and e.message.endswith(LEGACY_WHY), e.message
        for method in (srv.m_pdn_fullwave_estimate, srv.m_pdn_fullwave_run):  # refused before openEMS is looked for
            e = _rpc_error(method, {"job_id": legacy, "mode": "quick"})
            assert e.code == -32602 and e.message.endswith(LEGACY_WHY), e.message
        pr.clear_cache()  # the job is kept, its plane model no longer cached
        e = _rpc_error(srv.m_pdn_effectiveness, {"job_id": job, "f_hz": 20e6})
        assert e.code == 1004 and "no longer cached" in e.message


def test_pdn_touchstone_written(tmp_path):
    from emsolver.pdn.plane import run as pr
    from emsolver.pdn.plane.network import z_elements, z_in
    from emsolver.pdn.plane.touchstone import read_touchstone

    with InProc() as srv:
        bid = srv.m_board_open({"path": str(DEMO)})["board_id"]
        job, r = _job(srv, board_id=bid)
        result = _kept_result(srv, job)
        p = len(r["ports"])
        out = srv.m_pdn_touchstone({"job_id": job, "path": str(tmp_path / "sub" / "demo")})
        assert out == {"path": str(tmp_path / "sub" / f"demo.s{p}p"), "ports": r["ports"]}
        renamed = srv.m_pdn_touchstone({"job_id": job, "path": str(tmp_path / "x.s2p")})["path"]
        assert renamed == str(tmp_path / f"x.s{p}p") and not list(tmp_path.rglob("*.tmp*"))
        text = Path(out["path"]).read_text(encoding="utf-8")
        lines = [ln.split() for ln in text.splitlines() if ln.startswith("! port ")]
        assert [ln[2:4] for ln in lines] == [[str(i), q["name"]] for i, q in enumerate(r["ports"], 1)]  # Z_board order
        for ln, q in zip(lines, r["ports"]):
            assert ln[4] == q["kind"] and ln[7] == q["layer"]
            assert [float(ln[5]), float(ln[6])] == pytest.approx(q["at_mm"], abs=1e-4)
        assert "# Hz Z RI R 1" in text.splitlines()
        f, zb, names = read_touchstone(Path(out["path"]))  # 15 significant digits (spec §5.5)
        assert names == [q["name"] for q in r["ports"]] and np.allclose(f, result.f, rtol=1e-14, atol=0)
        curve = pr.curve_for(result, "U1")
        assert np.allclose(zb, curve.zb(result.f, 1.0), rtol=1e-13, atol=0)
        # the file is the run's matrix in the run's port order: the run's elements attached to it give its Z_in (to the
        # file's digits, less what attaching milliohm elements to a matrix of hundreds of ohms cancels at 100 kHz)
        zin = z_in(zb, z_elements(f, curve.ports, curve.decaps, curve.vrm), names.index("U1"))
        assert np.allclose(zin, result.z_complex, rtol=1e-8, atol=0)
        legacy, _ = _job(srv, RAIL_CAVITY, bid)
        e = _rpc_error(srv.m_pdn_touchstone, {"job_id": legacy, "path": str(tmp_path / "l")})
        assert e.code == -32602 and e.message.endswith(LEGACY_WHY), e.message
        blocker = tmp_path / "file"
        blocker.write_text("x")
        e = _rpc_error(srv.m_pdn_touchstone, {"job_id": job, "path": str(blocker / "t")})
        assert e.code == 1002 and str(blocker) in e.message
        assert _rpc_error(srv.m_pdn_touchstone, {"job_id": job}).code == -32602
        pr.clear_cache()
        e = _rpc_error(srv.m_pdn_touchstone, {"job_id": job, "path": str(tmp_path / "gone")})
        assert e.code == 1004 and "no longer cached" in e.message and not list(tmp_path.glob("gone*"))


def test_planemap_maps_per_cavity():
    from cases import six_layer_gnd_vdd_gnd

    mm = 1e-3

    def two_pin(ref, x, y):  # VDD pad left, GND pad right, a via in each
        return {"ref": ref, "kind": "decap", "at": (x * mm, y * mm), "pkg": "Capacitor_SMD:C_0402_1005Metric",
                "value": "100n", "pins": [(-0.5 * mm, 0.0, "VDD", True), (0.5 * mm, 0.0, "GND", True)]}

    vrm = {"ref": "U5", "kind": "vrm", "at": (8 * mm, 8 * mm), "pkg": "QFN",
           "pins": [(-mm, -0.5 * mm, "VDD", True), (-mm, 0.5 * mm, "VDD", True), (mm, -0.5 * mm, "GND", True),
                    (mm, 0.5 * mm, "GND", True)]}
    board = six_layer_gnd_vdd_gnd(stitch=[(x * mm, y * mm) for x in (5, 25, 45) for y in (5, 35)],
                                  parts=[{**two_pin("U1", 20, 20), "kind": "load"}, two_pin("C1", 35, 25), vrm])
    rail = {"net": "VDD", "ref_net": "GND", "voltage": 1.0, "source": {"ref": "U5"},
            "sinks": [{"ref": "U1", "current_a": 1.0}], "port": {"ref": "U1"}}
    top = ("x0_mm", "y0_mm", "h_mm", "nx", "ny", "z_ohm", "port_mm", "z_port_ohm")
    with InProc() as srv:
        srv.boards["six"] = board
        for model, cavities in (("2d", ["In1.Cu/In2.Cu", "In2.Cu/In3.Cu"]), ("cavity", ["In1.Cu/In2.Cu"])):
            r = srv.m_pdn_run({"board_id": "six", "rail": {**rail, "plane_model": model}})
            k = int(np.argmin(np.abs(np.log(np.array(r["f"]) / 50e6))))  # a frequency of the run's curve
            m = srv.m_pdn_planemap({"board_id": "six", "rail": {**rail, "plane_model": model}, "f_hz": r["f"][k]})
            assert set(m) == {"f_hz", *top, "maps"} and [x["cavity"] for x in m["maps"]] == cavities, model
            for x in m["maps"]:
                assert set(x) == {*top, "cavity", "ports_mm"}
                assert _b64f(x["z_ohm"]).size == x["nx"] * x["ny"]
                assert all(set(p) == {"name", "at_mm"} and len(p["at_mm"]) == 2 for p in x["ports_mm"])
            assert all(m[key] == m["maps"][0][key] for key in top)  # the old fields: the first cavity's map
            # the map and the curve come from the same model: |V| at the port is the run's |Z| there
            assert m["z_port_ohm"] == pytest.approx(r["z"][k], rel=1e-6), model
        names = {p["name"] for x in m["maps"] for p in x["ports_mm"]}
        assert names == {"U1"}  # the legacy map: its one port
        m2 = srv.m_pdn_planemap({"board_id": "six", "rail": rail, "f_hz": 50e6})
        on = [{p["name"] for p in x["ports_mm"]} for x in m2["maps"]]
        assert len(on) == 2 and set().union(*on) == {"U1", "C1", "U5"}  # each port on the cavity its current enters


def test_pdn_job_evicted_1004(monkeypatch, tmp_path):
    from emsolver import rpc
    from emsolver.dc.run import run_dc

    monkeypatch.setattr(rpc, "run_dc", lambda b, rail, **kw: run_dc(b, rail, h0=1e-3, **kw))  # coarse: fast
    with InProc() as srv:
        bid = srv.m_board_open({"path": str(DEMO)})["board_id"]
        dc = srv.m_dc_run({"board_id": bid, "rail": RAIL})["job_id"]
        srv.m_dc_result({"job_id": dc})
        jobs = [_job(srv, board_id=bid)[0] for _ in range(3)]
        for method in (srv.m_pdn_result, srv.m_pdn_effectiveness, srv.m_pdn_touchstone):
            e = _rpc_error(method, {"job_id": jobs[0], "f_hz": 20e6, "path": str(tmp_path / "t")})
            assert e.code == 1004 and "no longer available; run again" in e.message, method
        assert srv.m_pdn_result({"job_id": jobs[1]})["model"] == "2d"  # touched: now the most recent
        jobs.append(_job(srv, board_id=bid)[0])
        assert _rpc_error(srv.m_pdn_result, {"job_id": jobs[2]}).code == 1004  # least recently used
        assert srv.m_pdn_result({"job_id": jobs[1]}) and len(srv.pdn_jobs) == 2
        srv.m_pdn_run({"board_id": bid, "rail": RAIL})  # pdn.run's job is not kept: it evicts nothing
        assert set(srv.pdn_jobs) == {jobs[1], jobs[3]}
        assert srv.m_dc_result({"job_id": dc})["max_drop_v"] > 0  # DC and PDN jobs are kept apart
        assert _rpc_error(srv.m_pdn_result, {"job_id": dc}).code == -32602
        assert _rpc_error(srv.m_dc_result, {"job_id": jobs[3]}).code == -32602
        assert _rpc_error(srv.m_pdn_result, {"job_id": "nope"}).code == -32602


def test_report_export_runs_the_rails_plane_model(tmp_path):
    """report.export solves the PDN as pdn.run does: the plane model by default, the legacy one for "cavity"."""
    with InProc() as srv:
        bid = srv.m_board_open({"path": str(DEMO)})["board_id"]
        for rail, section in ((RAIL, True), (RAIL_CAVITY, False)):
            job = srv.m_dc_run({"board_id": bid, "rail": rail})["job_id"]
            srv.m_dc_result({"job_id": job})
            out = tmp_path / f"{rail.get('plane_model', '2d')}.html"
            srv.m_report_export({"board_id": bid, "rail": rail, "dc_job_id": job, "path": str(out)})
            assert ("Plane model" in out.read_text(encoding="utf-8")) is section
        assert not srv.pdn_jobs  # the report's PDN run is not kept as a job


def _no_pdn_solve(monkeypatch):
    """Any PDN solve from here on fails the test (the plane model's and the legacy model's, as pipeline calls them)."""
    from emsolver import pipeline

    def solve(*a, **kw):
        raise AssertionError("the PDN was solved again")
    monkeypatch.setattr(pipeline, "run_pdn_plane", solve)
    monkeypatch.setattr(pipeline, "run_pdn", solve)


def test_report_export_reuses_the_kept_pdn_job(monkeypatch, tmp_path):
    """Spec §5.7 (ruling R15.1): report.export with pdn_job_id writes the kept PDN job's result, solving nothing: the
    report is the one rendered from the job's own result (its solve time included), and the job counts as fetched."""
    import re

    from emsolver import rpc
    from emsolver.dc.run import run_dc
    from emsolver.project import rail_spec_from_dict
    from emsolver.report import render_report

    monkeypatch.setattr(rpc, "run_dc", lambda b, rail, **kw: run_dc(b, rail, h0=1e-3, **kw))  # coarse: fast
    stamp = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
    with InProc() as srv:
        bid = srv.m_board_open({"path": str(DEMO)})["board_id"]
        dc = srv.m_dc_run({"board_id": bid, "rail": RAIL})["job_id"]
        srv.m_dc_result({"job_id": dc})
        job, _ = _job(srv, board_id=bid)
        other, _ = _job(srv, board_id=bid)  # now the most recently fetched
        result, dc_job = _kept_result(srv, job), srv.jobs[dc].result()
        _no_pdn_solve(monkeypatch)
        out = tmp_path / "r.html"
        got = srv.m_report_export({"board_id": bid, "rail": RAIL, "dc_job_id": dc, "pdn_job_id": job,
                                   "path": str(out)})
        assert list(srv.pdn_jobs) == [other, job]  # report.export fetched it
        want = render_report(srv.boards[bid], "demo", rail_spec_from_dict(RAIL), dc_job.dc, result, "T", None,
                             ret=dc_job.ret, return_error=dc_job.return_error)
    html = out.read_text(encoding="utf-8")
    assert got["path"] == str(out) and got["verdict"] == "FAIL"
    assert stamp.sub("T", html) == want
    assert "<h2>Plane model</h2>" in html and f"solve time {result.quality.solve_s:.1f} s" in html


def test_report_export_pdn_job_evicted_unknown_or_of_another_rail(monkeypatch, tmp_path):
    from emsolver import rpc
    from emsolver.dc.run import run_dc

    monkeypatch.setattr(rpc, "run_dc", lambda b, rail, **kw: run_dc(b, rail, h0=1e-3, **kw))  # coarse: fast
    out = tmp_path / "r.html"
    with InProc() as srv:
        bid = srv.m_board_open({"path": str(DEMO)})["board_id"]
        other_path = tmp_path / "other.kicad_pcb"  # board_id is the content hash: change one byte
        other_path.write_bytes(Path(DEMO).read_bytes() + b"\n")
        bid2 = srv.m_board_open({"path": str(other_path)})["board_id"]

        def dc_job(board, rail):
            job = srv.m_dc_run({"board_id": board, "rail": rail})["job_id"]
            srv.m_dc_result({"job_id": job})
            return job

        def export(**kw):
            return _rpc_error(srv.m_report_export, {"board_id": bid, "rail": RAIL, "path": str(out), **kw})
        dc = dc_job(bid, RAIL)
        jobs = [_job(srv, board_id=bid)[0] for _ in range(3)]  # the first is evicted
        _no_pdn_solve(monkeypatch)
        e = export(dc_job_id=dc, pdn_job_id=jobs[0])
        assert e.code == 1004 and f"job {jobs[0]!r}: result no longer available" in e.message
        e = export(dc_job_id=dc, pdn_job_id="nope")
        assert e.code == -32602 and "'nope'" in e.message
        assert export(dc_job_id=dc, pdn_job_id=7).code == -32602
        e = export(rail={**RAIL, "budget_pct": 5.0}, dc_job_id=dc, pdn_job_id=jobs[1])  # the DC job's check first
        assert e.code == -32602 and "dc_job_id" in e.message and "budget_pct" in e.message
        cavity = dc_job(bid, RAIL_CAVITY)  # the DC job of the rail passed, the PDN job of another
        e = export(rail=RAIL_CAVITY, dc_job_id=cavity, pdn_job_id=jobs[1])
        assert e.code == -32602 and f"pdn_job_id {jobs[1]!r}" in e.message and "plane_model differ" in e.message
        other = dc_job(bid2, RAIL)  # another board's DC job, the PDN job of this one
        e = export(board_id=bid2, dc_job_id=other, pdn_job_id=jobs[2])
        assert e.code == -32602 and f"pdn_job_id {jobs[2]!r} was solved on board {bid!r}, not {bid2!r}" in e.message
        assert set(srv.pdn_jobs) == {jobs[1], jobs[2]}  # a rejected job stays kept
    assert not out.exists()


# ---- a run swept with direct solves whose Z_board memo overflowed (plane.run.ZB_MEMO_BYTES) -----------------------
SMALL_RAIL = {"net": "VDD", "ref_net": "GND", "voltage": 1.0, "source": {"ref": "U5"},
              "sinks": [{"ref": "U1", "current_a": 1.0}], "port": {"ref": "U1"}}


def _small_plane_pair():
    """30 x 20 mm plane pair, 0.2 mm apart: a 3 x 3-pin load U1, two 0402 decaps, a VRM U5 (4 ports), a via in every
    pad (test_plane_run's board)."""
    from cases import plane_pair_board

    mm = 1e-3

    def decap(ref, x, y):
        return {"ref": ref, "kind": "decap", "at": (x * mm, y * mm), "pkg": "Capacitor_SMD:C_0402_1005Metric",
                "value": "100n", "pins": [(-0.5 * mm, 0.0, "VDD", True), (0.5 * mm, 0.0, "GND", True)]}
    load = {"ref": "U1", "kind": "load", "at": (15 * mm, 10 * mm), "pkg": "BGA",
            "pins": [((i - 1) * mm, (j - 1) * mm, "VDD" if (i + j) % 2 == 0 else "GND", True)
                     for i in range(3) for j in range(3)]}
    vrm = {"ref": "U5", "kind": "vrm", "at": (26 * mm, 5 * mm), "pkg": "QFN",
           "pins": [(-mm, -0.5 * mm, "VDD", True), (-mm, 0.5 * mm, "VDD", True), (mm, -0.5 * mm, "GND", True),
                    (mm, 0.5 * mm, "GND", True)]}
    return plane_pair_board(a=30 * mm, b=20 * mm, d=0.2e-3, parts=[load, decap("C1", 19, 10), decap("C2", 8, 15), vrm])


def _direct_swept_job(srv, monkeypatch, entries):
    """(job_id, PdnResult, curve, held) of a PDN job on _small_plane_pair swept with direct solves (its modal model
    reported not passive, so its curve is grid_only) on a 33-point grid and its peaks, with the Z_board memo limited
    to `entries` 4 x 4 matrices (ZB_MEMO_BYTES): past them nothing evaluated is kept. held: where the curve has
    Z_board on the run's frequencies."""
    import dataclasses

    from emsolver import pipeline
    from emsolver.pdn.plane import run as pr

    real_build, real_run = pr.build_modal, pipeline.run_pdn_plane
    monkeypatch.setattr(pr, "build_modal", lambda sys, f_top, tol, *, dl: dataclasses.replace(
        real_build(sys, f_top, tol, dl=dl), ok=False))
    monkeypatch.setattr(pipeline, "run_pdn_plane", lambda *a, **kw: real_run(*a, f=np.logspace(5, 9, 33), **kw))
    monkeypatch.setattr(pr, "ZB_MEMO_BYTES", entries * 4 * 4 * 16)
    pr.clear_cache()  # a new cache entry: its memo fills from empty
    srv.boards["small"] = _small_plane_pair()
    job = srv.m_pdn_start({"board_id": "small", "rail": SMALL_RAIL})["job_id"]
    srv.m_pdn_result({"job_id": job})
    r = _kept_result(srv, job)
    curve = pr.curve_for(r, "U1")
    assert r.quality.modes == 0 and curve is not None and curve.grid_only
    return job, r, curve, curve.at_hand(r.f)


@pytest.fixture
def cold_plane_cache():
    from emsolver.pdn.plane import run as pr

    yield
    pr.clear_cache()  # no entry built with a patched memo limit outlives the test


def test_partly_held_direct_sweep_touchstone_refused_effectiveness_said(monkeypatch, tmp_path, cold_plane_cache):
    """Past the memo's limit a direct sweep keeps Z_board at only some of its frequencies: pdn.touchstone writes no
    file on a subset of them, and says so; pdn.effectiveness gives its rows at the nearest frequency it holds and the
    note says which and how far it is from the one asked for."""
    from emsolver.pdn.plane.network import effectiveness, z_elements

    with InProc() as srv:
        # 440 entries: fewer than this case evaluates (since Task 20d fix round 1's via-in-pad term moved its peaks,
        # 430 do not hold M1 and 460 hold them all)
        job, r, curve, held = _direct_swept_job(srv, monkeypatch, 440)
        n, m = int(held.sum()), len(r.f)
        m1 = r.markers["M1"][0]
        assert 0 < n < m and curve.at_hand(np.array([1e6, m1])).all()  # this case: 1 MHz and M1 held, not all
        e = _rpc_error(srv.m_pdn_touchstone, {"job_id": job, "path": str(tmp_path / "t")})
        assert e.code == -32602 and "swept with direct solves" in e.message
        assert f"only {n} of its {m} frequencies are held" in e.message and "run again" not in e.message
        assert not list(tmp_path.iterdir())
        # the frequency asked for: the one not held farthest from any that is
        have = r.f[held]
        gap = [np.min(np.abs(np.log(have / x))) for x in r.f[~held]]
        ask = float(r.f[~held][int(np.argmax(gap))])
        got = srv.m_pdn_effectiveness({"job_id": job, "f_hz": ask})
        f_at = float(have[np.argmin(np.abs(np.log(have / ask)))])
        off = f_at / ask - 1
        assert got["f_hz"] == f_at != ask
        assert f"{f_at:.6g} Hz, the nearest of them to the {ask:.6g} Hz asked for" in got["note"]
        assert f"{abs(off) * 100:.2g} % {'above' if off > 0 else 'below'} it" in got["note"]
        assert f"{n} of its {m}" in got["note"]
        f3 = np.unique([1e6, f_at])
        want = effectiveness(curve.zb(f3, 1.0), z_elements(f3, curve.ports, curve.decaps, curve.vrm), f3, curve.load,
                             curve.ports, f_at, None)
        for a, w, own in zip(got["effectiveness"], want, r.effectiveness, strict=True):  # dz_removed_ohm: the job's
            assert a == _row_approx(dict(w, dz_removed_ohm=own["dz_removed_ohm"]), rel=1e-12)
            assert own["dz_removed_ohm"] is not None


def test_direct_sweep_without_1mhz_or_m1_refuses_effectiveness_and_touchstone(monkeypatch, tmp_path,
                                                                                cold_plane_cache):
    """A memo so small that neither 1 MHz (l_eff_h) nor M1, nor f_max, is held: the job still has its curve (checked
    at the run's frequencies it holds), pdn.effectiveness and pdn.touchstone refuse, saying why, and do not advise a
    run again (it would hold the same frequencies). dz_removed_ohm is the run's own (its band), so it needs no
    frequency here: the refusal names 1 MHz only."""
    with InProc() as srv:
        job, r, curve, held = _direct_swept_job(srv, monkeypatch, 40)
        n, m = int(held.sum()), len(r.f)
        m1 = r.markers["M1"][0]
        assert 0 < n < m and not curve.at_hand(np.array([1e6, m1, r.f_max])).any()  # this case
        for ask in (float(r.f[held][0]), 20e6):
            e = _rpc_error(srv.m_pdn_effectiveness, {"job_id": job, "f_hz": ask})
            assert e.code == -32602 and f"only {n} of its {m} frequencies are held" in e.message
            assert "1 MHz" in e.message and "M1" not in e.message and "run again" not in e.message
        e = _rpc_error(srv.m_pdn_touchstone, {"job_id": job, "path": str(tmp_path / "t")})
        assert e.code == -32602 and f"only {n} of its {m} frequencies are held" in e.message
    assert not list(tmp_path.iterdir())


def test_capacitor_help_of_a_kept_impedance_run():
    with Server() as s:
        b = s.call("board.open", path=str(DEMO))["board_id"]
        job = s.call("pdn.start", board_id=b, rail=RAIL)["job_id"]
        x = s.call("cap.result", job_id=s.call("cap.start", job_id=job)["job_id"])
        assert any(n["method"] == "fix.progress" for n in s.notes)
        s.call("pdn.planemap", board_id=b, rail=RAIL, f_hz=1e7)  # the shown result is still at hand
        assert s.call("pdn.effectiveness", job_id=job, f_hz=1e7)["effectiveness"]
        old = s.call("pdn.start", board_id=b, rail={**RAIL, "plane_model": "cavity"})["job_id"]
        assert "plane model" in s.call_err("cap.start", job_id=old)["message"]
    loops = [c["loop_h"] for c in x["caps"]]
    assert loops == sorted(loops, reverse=True)
    assert [f["id"] for f in x["fixes"]] == [f"CAP-{k}" for k in range(1, len(x["fixes"]) + 1)]
    f = x["fixes"][0]
    assert f["after_ohm"] < f["before_ohm"] == x["worst_ohm"]
    assert f["ref"] in f["text"] and len(f["copper"]) == len(f["vias"]) + (2 if f["kind"] == "move" else 0)
    assert x["together"]["after_ohm"] < f["after_ohm"]
