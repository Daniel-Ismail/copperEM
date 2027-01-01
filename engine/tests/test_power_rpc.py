"""tree.detect, tree.check, tree.run and tree.result, and a tree rail's DC job in dc.result, report.export and the CLI."""
import base64
import json

import pytest
from cases import board_with  # noqa: F401
from test_rpc import InProc
from tree_board import tree_board

from emsolver.dc.loading import copper_limit_a
from emsolver.jsonrpc import RpcError
from emsolver.power import TreeError

MM = 1e-3
TREE = {"supply": {"ref": "J1", "net": "VIN", "voltage": 5.0}, "ground": "GND",
        "converters": [{"ref": "U1", "kind": "buck", "in_net": "VIN", "out_net": "VA", "voltage": 1.8, "eff_min": 0.85,
                        "eff_max": 0.95, "confirmed": True},
                       {"ref": "U2", "kind": "ldo", "in_net": "VIN", "out_net": "VB", "voltage": 3.3, "confirmed": True}],
        "links": [], "ignored": []}
RAILS = [{"net": "VA", "voltage": 1.8, "source": {"ref": "U1"}, "budget_pct": 3.0, "sinks": [{"ref": "U5", "current_a": 2.0}]},
         {"net": "VB", "voltage": 3.3, "source": {"ref": "U2"}, "budget_pct": 3.0, "sinks": [{"ref": "U6", "current_a": 0.5}]},
         {"net": "VIN", "voltage": 5.0, "source": {"ref": "J1"}, "budget_pct": 3.0, "sinks": [{"ref": "U1", "current_a": 1.0}]}]


def board():
    return tree_board({"VIN": [("J1", 0), ("U1", 20 * MM), ("U2", 30 * MM)], "VA": [("U1", 20 * MM), ("U5", 35 * MM)],
                       "VB": [("U2", 30 * MM), ("U6", 45 * MM)]},
                      [("J1", 0), ("U1", 20 * MM), ("U2", 30 * MM), ("U5", 35 * MM), ("U6", 45 * MM)])


@pytest.fixture(scope="module")
def ran():
    with InProc() as srv:
        srv.boards["x"] = board()
        job = srv.m_tree_run({"board_id": "x", "tree": TREE, "rails": RAILS})["job_id"]
        yield srv, {**srv.m_tree_result({"job_id": job}), "job": job}


def test_every_rail_of_the_tree_has_its_result(ran):
    srv, r = ran
    assert set(r["rails"]) == set(r["dc_job_ids"]) == {"VA", "VB", "VIN"}  # three, one more than KEEP_RESULTS
    assert {c["ref"]: round(c["i_out"], 3) for c in r["converters"]} == {"U1": 2.0, "U2": 0.5}
    for net, job in r["dc_job_ids"].items():
        d = srv.m_dc_result({"job_id": job})
        assert d["tree"] == r["rails"][net] and d["passed"] is d["tree"]["passed"]
        assert d["budget_mode"] == "rail+return" and d["return"]["net"] == "GND"
        assert d["load_total_v"] == {x["ref"]: x["total_v"] for x in d["tree"]["loads"]}
    vin = {x["ref"]: x for x in r["rails"]["VIN"]["loads"]}
    assert vin["U1"]["calculated"] and vin["U2"]["calculated"]  # U2 was not typed as a load of VIN at all


def test_current_map_of_the_tree_holds_every_net_and_one_ground(ran):
    srv, r = ran
    assert [x["layer"] for x in r["layers"]] == ["F.Cu", "B.Cu"]
    top = srv.m_dc_layer_map({"job_id": r["job"], "layer": "F.Cu"})
    assert top["max"] == pytest.approx(r["layers"][0]["max_share"], rel=1e-5)
    # VA carries 2 A in 2 mm of 35 um outer copper, VIN less: the map's highest is VA's own
    va = srv.m_dc_layer_map({"job_id": r["dc_job_ids"]["VA"], "layer": "F.Cu"})
    assert top["max"] == pytest.approx(va["max"], rel=1e-5) 
    assert va["max"] == pytest.approx(2.0 / float(copper_limit_a(2 * MM, 35e-6, True)), rel=0.05)
    rise = srv.m_dc_layer_map({"job_id": r["job"], "layer": "B.Cu", "kind": "rise"})
    assert rise["nx"] * rise["ny"] * 4 == len(base64.b64decode(rise["values"])) and rise["max"] > 0
    with pytest.raises(RpcError, match="no copper"):
        srv.m_dc_layer_map({"job_id": r["job"], "layer": "F.Cu", "kind": "rise"})


def test_a_net_with_no_rail_is_judged_too():
    hot = [{**RAILS[0], "sinks": [{"ref": "U5", "current_a": 12.0}]}]
    with InProc() as srv:
        srv.boards["x"] = board()
        r = srv.m_tree_result({"job_id": srv.m_tree_run({"board_id": "x", "tree": TREE, "rails": hot})["job_id"]})
        va = srv.m_dc_result({"job_id": r["dc_job_ids"]["VA"]})
    assert "VIN" not in r["rails"]
    assert {(f["rule"], f["net"]) for f in r["findings"]} == {("COPPER-CURRENT", "VIN")}  # 12 A * 1.8 V / 0.85 / 5 V = 5.1 A in 2 mm, rated 3.95 A
    assert ("COPPER-CURRENT", "VA") in {(f["rule"], f["net"]) for f in va["findings"]}


def test_failures_name_the_worst_case():
    with InProc() as srv:
        srv.boards["x"] = board()
        tight = [{**r, "budget_pct": 0.3} for r in RAILS[:2]]
        r = srv.m_tree_result({"job_id": srv.m_tree_run({"board_id": "x", "tree": TREE, "rails": tight})["job_id"]})
        d = srv.m_dc_result({"job_id": r["dc_job_ids"]["VA"]})
    f = next(f for f in d["findings"] if f["rule"] == "DC-DROP")
    assert d["passed"] is False and f["severity"] == "fail" and f["parts"] == ["U5"]
    assert "worst load combination" in f["why"] and "in the supply copper" in f["why"]


def test_a_new_run_replaces_the_rails_of_the_last(ran):
    srv, r = ran
    again = srv.m_tree_result({"job_id": srv.m_tree_run({"board_id": "x", "tree": TREE, "rails": RAILS})["job_id"]})
    assert again["rails"] == r["rails"]
    with pytest.raises(RpcError, match="no longer available"):
        srv.m_dc_result({"job_id": r["dc_job_ids"]["VA"]})
    r["dc_job_ids"].update(again["dc_job_ids"])


def test_a_tree_rail_is_never_added_to_the_combined_ground_again(ran):
    srv, r = ran
    c = srv.m_dc_gnd_combined({"board_id": "x", "job_ids": list(r["dc_job_ids"].values())})
    assert c["included"] == [] and all("already carries" in s["reason"] for s in c["skipped"])


def test_check_names_what_is_left():
    with InProc() as srv:
        srv.boards["x"] = board()
        bare = {**TREE, "converters": [{k: v for k, v in TREE["converters"][0].items() if k != "eff_min"},
                                       TREE["converters"][1]]}
        got = srv.m_tree_check({"board_id": "x", "tree": bare, "rails": RAILS[:1]})
        assert got["error"] is None and got["missing"] == ["U1 (VA): efficiency"]
        assert got["idle"] == [{"ref": "U2", "net": "VB"}]
        with pytest.raises(TreeError, match="values are missing"):
            srv.m_tree_run({"board_id": "x", "tree": bare, "rails": RAILS})
        twice = {**TREE, "converters": [*TREE["converters"], {**TREE["converters"][1], "ref": "U1"}]}
        assert "fed by U2 and by U1" in srv.m_tree_check({"board_id": "x", "tree": twice, "rails": RAILS})["error"]


def test_cli_and_report_of_a_tree_project(tmp_path, capsys):
    """The demo's core rail as a tree of its supply alone: the tree's worst case is the total the report signs."""
    import shutil
    from pathlib import Path

    from emsolver.cli import main
    from emsolver.project import load_project, project_to_dict, save_project

    demo = Path(__file__).resolve().parents[2] / "examples" / "demo"
    shutil.copy(demo / "demo.kicad_pcb", tmp_path / "demo.kicad_pcb")
    rail = {**project_to_dict(load_project(demo / "demo.project.toml"))["rails"][0],
            "sinks": [{"ref": "U1", "current_a": 12.0}]}
    tree = {"supply": {"ref": "U3", "net": "+0V85_CORE", "voltage": 0.85}, "ground": "GND"}
    save_project(tmp_path / "p.toml", "demo.kicad_pcb", [rail], {}, None, tree)
    assert main(["run", str(tmp_path / "p.toml"), "-o", str(tmp_path / "out")]) == 1  # the core rail is over its budget
    assert "power tree: worst case" in capsys.readouterr().out
    html = (tmp_path / "out" / "report-_0V85_CORE.html").read_text(encoding="utf-8")
    assert "Solved in the power tree" in html and "worst-case total drop" in html and "Budget mode" not in html
    assert '"tree"' in (tmp_path / "out" / "manifest.json").read_text(encoding="utf-8")


def test_a_supply_that_collapses_with_thin_copper_still_answers():
    """Nominal copper carries it, 10 % thinner copper does not: a warning, not an answer that is no JSON."""
    b = tree_board({"VIN": [("J1", 0), ("U1", 40 * MM)], "VOUT": [("U1", 40 * MM), ("U2", 42 * MM)]},
                   [("J1", 0), ("U1", 40 * MM), ("U2", 42 * MM)], w_gnd=20 * MM)
    tree = {"supply": {"ref": "J1", "net": "VIN", "voltage": 5.0}, "ground": "GND", "ignored": ["U99"], "links": [], "converters": [
        {"ref": "U1", "kind": "buck", "in_net": "VIN", "out_net": "VOUT", "voltage": 1.0, "eff_min": 0.8, "eff_max": 0.8, "confirmed": True}]}
    rails = [{"net": "VOUT", "voltage": 1.0, "source": {"ref": "U1"}, "budget_pct": 90.0, "sinks": [{"ref": "U2", "current_a": 440.0}]}]
    with InProc() as srv:
        srv.boards["x"] = b
        r = srv.m_tree_result({"job_id": srv.m_tree_run({"board_id": "x", "tree": tree, "rails": rails})["job_id"]})
        d = srv.m_dc_result({"job_id": r["dc_job_ids"]["VOUT"]})
    json.dumps([r, d], allow_nan=False)
    assert d["band_v"][1] is None and d["tree"]["loads"][0]["thin_copper_v"] is None
    assert any(f["rule"] == "DC-BAND" for f in d["findings"]) and d["tree"]["ignored"] == ["U99"]


def test_check_gives_fingerprints_and_names_what_changed():
    with InProc() as srv:
        srv.boards["x"] = board()
        ask = lambda t: srv.m_tree_check({"board_id": "x", "tree": t, "rails": RAILS[:2]})  # noqa: E731
        prints = ask(TREE)["fingerprints"]
        assert set(prints) == {"U1|VA", "U2|VB"}
        kept = [{**c, "fingerprint": prints[f"{c['ref']}|{c['out_net']}"]} for c in TREE["converters"]]
        assert ask({**TREE, "converters": kept})["changed"] == []
        assert ask({**TREE, "converters": [{**kept[0], "fingerprint": "0"}, kept[1]]})["changed"] == [{"ref": "U1", "net": "VA"}]


def test_fixes_of_a_tree_are_solved_one_by_one_and_all_together():
    hot = [{**RAILS[0], "sinks": [{"ref": "U5", "current_a": 6.0}]}]
    with InProc() as srv:
        srv.boards["x"] = board()
        job = srv.m_tree_run({"board_id": "x", "tree": TREE, "rails": hot})["job_id"]
        r = srv.m_tree_result({"job_id": job})
        with pytest.raises(RpcError, match="give the tree's job"):
            srv.m_fix_start({"job_id": r["dc_job_ids"]["VA"]})
        x = srv.m_fix_result({"job_id": srv.m_fix_start({"job_id": job})["job_id"]})
    assert [f["id"] for f in x["fixes"]] == [f"FIX-{k}" for k in range(1, len(x["fixes"]) + 1)]
    f = next(f for f in x["fixes"] if f["net"] == "VA")
    assert (f["kind"], f["fits"]) == ("copper", True)
    assert f["share_after"] < f["share_before"] and f["drop_after_v"] < f["drop_before_v"]
    assert f["copper"][0]["layer"] == "F.Cu" and "Widen the copper on F.Cu" in f["text"]
    t = x["together"]
    load, = [q for q in t["loads"] if (q["net"], q["ref"]) == ("VA", "U5")]
    assert load["before_v"] == r["rails"]["VA"]["loads"][0]["total_v"] and load["after_v"] < load["before_v"]
    assert t["over_after"] < t["over_before"]
