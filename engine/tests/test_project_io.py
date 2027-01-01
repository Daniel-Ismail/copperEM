import os
import shutil
from pathlib import Path

import pytest

from emsolver.project import ProjectError, load_project, project_to_dict, save_project

ROOT = Path(__file__).resolve().parents[2]
DEMO_PROJECT = ROOT / "examples" / "demo" / "demo.project.toml"
DEMO_BOARD = ROOT / "examples" / "demo" / "demo.kicad_pcb"


def test_demo_project_round_trips(tmp_path):
    p = load_project(DEMO_PROJECT)
    d = project_to_dict(p)
    shutil.copy(DEMO_BOARD, tmp_path / "demo.kicad_pcb")
    save_project(tmp_path / "x.toml", d["board"], d["rails"], d["overrides"])
    q = load_project(tmp_path / "x.toml")
    assert [r.settings() for r in q.rails] == [r.settings() for r in p.rails]
    assert q.overrides == p.overrides


def test_save_rejects_bad_rail_and_keeps_file(tmp_path):
    f = tmp_path / "x.toml"
    f.write_text("keep")
    with pytest.raises(ProjectError):
        save_project(f, "demo.kicad_pcb", [{"net": "N", "voltage": -1}], {})
    assert f.read_text() == "keep"
    assert not (tmp_path / "x.toml.tmp").exists()


def test_special_net_names_survive(tmp_path):
    shutil.copy(DEMO_BOARD, tmp_path / "demo.kicad_pcb")
    rail = {**project_to_dict(load_project(DEMO_PROJECT))["rails"][0], "net": '/CPU/+0V85 "core"'}
    save_project(tmp_path / "x.toml", "demo.kicad_pcb", [rail], {"Net-(U1-Pad3)": "analog"})
    q = load_project(tmp_path / "x.toml")
    assert q.rails[0].net == '/CPU/+0V85 "core"' and q.overrides == {"Net-(U1-Pad3)": "analog"}


def test_board_path_falls_back_to_absolute_when_relpath_fails(tmp_path, monkeypatch):
    # Windows raises ValueError from relpath when the board and the project are on different drives.
    def other_drive(*args, **kwargs):
        raise ValueError("path is on mount 'D:', start on mount 'C:'")

    monkeypatch.setattr(os.path, "relpath", other_drive)
    board = DEMO_BOARD.resolve()
    d = project_to_dict(load_project(DEMO_PROJECT))
    assert d["board"] == board.as_posix()
    shutil.copy(DEMO_BOARD, tmp_path / "demo.kicad_pcb")
    save_project(tmp_path / "x.toml", d["board"], d["rails"], d["overrides"])
    assert load_project(tmp_path / "x.toml").board_path == board


def _save_demo(tmp_path, name, rails=None, view3d=None):
    shutil.copy(DEMO_BOARD, tmp_path / "demo.kicad_pcb")
    d = project_to_dict(load_project(DEMO_PROJECT))
    kw = {} if view3d is None else {"view3d": view3d}
    save_project(tmp_path / name, d["board"], rails if rails is not None else d["rails"], d["overrides"], **kw)
    return d


def test_old_project_switches_default_off():
    p = load_project(DEMO_PROJECT)
    assert p.view3d == {}
    for r in p.rails:
        assert r.gnd_in_budget is False and r.computed_mount_l is None  # not set: off (R12.9 tells it from set off)
        s = r.settings()
        assert s["gnd_in_budget"] is False and s["computed_mount_l"] is False


def test_switches_round_trip(tmp_path):
    d = project_to_dict(load_project(DEMO_PROJECT))
    rails = [dict(r, gnd_in_budget=True, computed_mount_l=True) for r in d["rails"]]
    _save_demo(tmp_path, "x.toml", rails)
    assert "\"gnd_in_budget\" = true" in (tmp_path / "x.toml").read_text()
    q = load_project(tmp_path / "x.toml")
    assert all(r.gnd_in_budget and r.computed_mount_l for r in q.rails)
    assert all(r["gnd_in_budget"] and r["computed_mount_l"] for r in project_to_dict(q)["rails"])


def test_switch_must_be_bool(tmp_path):
    d = project_to_dict(load_project(DEMO_PROJECT))
    rails = [dict(d["rails"][0], gnd_in_budget="yes")]
    with pytest.raises(ProjectError, match=r"gnd_in_budget"):
        _save_demo(tmp_path, "x.toml", rails)


VIEW3D = {"rail": "VDD_CORE", "region_mm": [1.0, 2.0, 30.0, 40.5], "z_scale": 4.0,
          "show": {"current": True, "return": False, "loops": True}, "return_mode": "all", "peeled": ["F.Cu", "In1.Cu"]}


def test_view3d_round_trip(tmp_path):
    _save_demo(tmp_path, "x.toml", view3d=VIEW3D)
    q = load_project(tmp_path / "x.toml")
    assert q.view3d == VIEW3D
    assert project_to_dict(q)["view3d"] == VIEW3D
    v = {k: x for k, x in VIEW3D.items() if k != "region_mm"}
    _save_demo(tmp_path, "y.toml", view3d=v)
    assert load_project(tmp_path / "y.toml").view3d == v


def test_view3d_unknown_keys_preserved(tmp_path):
    v = dict(VIEW3D, notes_dismissed=["VDD", "3V3"], future={"a": 1, "b": "x"}, flag=True, n=2.5)
    _save_demo(tmp_path, "x.toml", view3d=v)
    assert load_project(tmp_path / "x.toml").view3d == v


@pytest.mark.parametrize("key,val", [("z_scale", "x"), ("rail", 3), ("region_mm", [1, 2, 3]), ("return_mode", "both"),
                                     ("peeled", "F.Cu"), ("show", {"current": 1})])
def test_view3d_bad_types_rejected(tmp_path, key, val):
    with pytest.raises(ProjectError, match=rf"view3d\.{key}"):
        _save_demo(tmp_path, "x.toml", view3d=dict(VIEW3D, **{key: val}))
    assert not (tmp_path / "x.toml").exists()


def test_old_project_saves_byte_identical(tmp_path):
    _save_demo(tmp_path, "a.toml")
    text = (tmp_path / "a.toml").read_text()
    assert "gnd_in_budget" not in text and "computed_mount_l" not in text and "view3d" not in text
    p = load_project(tmp_path / "a.toml")
    d = project_to_dict(p)
    save_project(tmp_path / "b.toml", d["board"], d["rails"], d["overrides"], view3d=d["view3d"])
    assert (tmp_path / "b.toml").read_bytes() == (tmp_path / "a.toml").read_bytes()


def _with_body_esl(d, value):
    rail = d["rails"][0]
    return [dict(rail, decap=[dict(o, esl_body_h=value) for o in rail["decap"]])]


def test_esl_body_override_round_trips(tmp_path):
    d = project_to_dict(load_project(DEMO_PROJECT))
    _save_demo(tmp_path, "x.toml", _with_body_esl(d, 3.5e-10))
    q = load_project(tmp_path / "x.toml")
    assert q.rails[0].decap_overrides[0]["esl_body_h"] == 3.5e-10
    assert project_to_dict(q)["rails"][0]["decap"][0]["esl_body_h"] == 3.5e-10


@pytest.mark.parametrize("val", [0.0, -1e-10, float("nan"), float("inf"), "0.3n", True])
def test_esl_body_override_must_be_positive_finite(tmp_path, val):
    d = project_to_dict(load_project(DEMO_PROJECT))
    with pytest.raises(ProjectError, match=r"C10 group 22uF 0603.*esl_body_h"):
        _save_demo(tmp_path, "x.toml", _with_body_esl(d, val))
    assert not (tmp_path / "x.toml").exists()


# ---- [pdn] local_two_pad: the decap correction's project switch (design 2026-12-23-plate-field-solve §10) -----------

def _demo_with(tmp_path, name, text):
    shutil.copy(DEMO_BOARD, tmp_path / "demo.kicad_pcb")
    (tmp_path / name).write_text(text)
    return tmp_path / name


def test_pdn_local_two_pad(tmp_path):
    """[pdn] local_two_pad (a bool, default true) is a project setting: load_project gives it to every rail
    (RailSpec.local_two_pad), settings() and the RPC shape carry it only when off, save_project writes the [pdn] table
    after [classify.overrides] when any rail is off and none otherwise (a default project saves as before). A [[rail]]
    holding the key, an unknown [pdn] key and a non-bool value are refused (exact messages)."""
    from emsolver.project import rail_spec_from_dict

    demo = DEMO_PROJECT.read_text()
    p = load_project(DEMO_PROJECT)
    assert p.rails and all(r.local_two_pad is True and "local_two_pad" not in r.settings() for r in p.rails)
    assert all("local_two_pad" not in r for r in project_to_dict(p)["rails"])
    d = _save_demo(tmp_path, "a.toml")
    text = (tmp_path / "a.toml").read_text()
    assert "[pdn]" not in text and "local_two_pad" not in text
    # off: every rail, in settings() and the RPC shape
    off = load_project(_demo_with(tmp_path, "off.toml", demo + "\n[pdn]\nlocal_two_pad = false\n"))
    assert all(r.local_two_pad is False and r.settings()["local_two_pad"] is False for r in off.rails)
    rails = project_to_dict(off)["rails"]
    assert all(r["local_two_pad"] is False for r in rails)
    on = load_project(_demo_with(tmp_path, "on.toml", demo + "\n[pdn]\nlocal_two_pad = true\n"))
    assert [r.settings() for r in on.rails] == [r.settings() for r in p.rails]
    # saved: [pdn] after [classify.overrides], before the rails; no [[rail]] holds the key
    save_project(tmp_path / "b.toml", d["board"], rails, d["overrides"])
    text = (tmp_path / "b.toml").read_text()
    head, _, tail = text.partition("\n[[rail]]\n")
    assert head.endswith("\n[pdn]\nlocal_two_pad = false\n") and "[classify.overrides]" in head
    assert "local_two_pad" not in tail
    assert all(r.local_two_pad is False for r in load_project(tmp_path / "b.toml").rails)
    one = [dict(d["rails"][0], local_two_pad=False), *d["rails"][1:]]
    save_project(tmp_path / "c.toml", d["board"], one, d["overrides"])
    assert "\n[pdn]\nlocal_two_pad = false\n" in (tmp_path / "c.toml").read_text()
    # the RPC shape: a bool
    assert rail_spec_from_dict(dict(d["rails"][0], local_two_pad=False)).local_two_pad is False
    assert rail_spec_from_dict(d["rails"][0]).local_two_pad is True
    net = p.rails[0].net
    with pytest.raises(ProjectError) as e:
        rail_spec_from_dict(dict(d["rails"][0], local_two_pad="no"))
    assert str(e.value) == f"rail 1 ({net}): 'local_two_pad' must be true or false, got 'no'"
    # refusals
    in_rail = demo.replace('port = { ref = "U1" }\n', 'port = { ref = "U1" }\nlocal_two_pad = false\n', 1)
    assert in_rail != demo
    for text, why in [
            (in_rail, f"rail 1 ({net}): 'local_two_pad' is a project setting: put it in the [pdn] table"),
            (demo + "\n[pdn]\nlocal_two_pads = false\n", "[pdn]: unknown setting 'local_two_pads'"),
            (demo + '\n[pdn]\nlocal_two_pad = "no"\n', "[pdn]: 'local_two_pad' must be true or false, got 'no'"),
            (demo + "\n[pdn]\nlocal_two_pad = 0\n", "[pdn]: 'local_two_pad' must be true or false, got 0")]:
        with pytest.raises(ProjectError) as e:
            load_project(_demo_with(tmp_path, "bad.toml", text))
        assert str(e.value) == why


def test_local_two_pad_round_trips_through_the_rpc(tmp_path, monkeypatch):
    """Review Focus 5: a project with [pdn] local_two_pad = false, opened and saved through the RPC with its rails
    passed back as project.open returned them: project.open's rails carry local_two_pad false, project.save writes
    [pdn], reopened every rail is off, and pdn.run on such a rail reads its two-pad decap (C1 on its plate,
    test_plane_run._plate_pad_rail) as today: no `local` on its row and the gate-off run's Z, where the same rail with
    the switch on is corrected (the gate held open, a fake field solve)."""
    import dataclasses
    import functools
    import io

    from emsolver import rpc
    from emsolver.pdn.plane import run as pr
    from emsolver.pdn.plane.local import correct, peec
    from test_plane_run import _plate_pad_rail

    board = _plate_pad_rail(third=False)
    fps = [dataclasses.replace(f, value="100n", lib_id="Capacitor_SMD:C_0402_1005Metric") if f.ref == "C1" else f
           for f in board.footprints]
    board = dataclasses.replace(board, footprints=fps, sha256="1" * 64)
    real = rpc.load_kicad_pcb
    monkeypatch.setattr(rpc, "load_kicad_pcb", lambda path: board if path.endswith("plate.kicad_pcb") else real(path))
    (tmp_path / "plate.kicad_pcb").write_text("")
    rail = ('[[rail]]\nnet = "VDD"\nref_net = "GND"\nvoltage = 1.0\nload_step_a = 0.1\nsource = { ref = "U5" }\n'
            'sinks = [ { ref = "U1", current_a = 1.0 } ]\nport = { ref = "U1" }')
    (tmp_path / "p.toml").write_text(f'version = 1\nboard = "plate.kicad_pcb"\n\n{rail}\n\n'
                                     '[pdn]\nlocal_two_pad = false\n')

    def gate(value):
        correct.clear_cache()
        pr.clear_cache()
        monkeypatch.setattr(correct, "local_validated", functools.cache(lambda kind: value))

    monkeypatch.setattr(correct, "load_local_cases", lambda: {
        "schema": 1, "version": "test", "rows": [],
        "envelope": {k: {"layers": [1, 64], "d_m": [0.0, 1.0]} for k in correct.KINDS}})
    monkeypatch.setattr(peec, "field_l", lambda wboard, wspec, g=None, *a, **k: 168e-12)
    srv = rpc.Server(io.StringIO())
    try:
        got = srv.m_project_open({"path": str(tmp_path / "p.toml")})
        assert [r["local_two_pad"] for r in got["rails"]] == [False]
        srv.m_project_save({"path": str(tmp_path / "q.toml"), "board": got["board_path"], "rails": got["rails"],
                            "overrides": got["overrides"]})
        assert "\n[pdn]\nlocal_two_pad = false\n" in (tmp_path / "q.toml").read_text()
        again = srv.m_project_open({"path": str(tmp_path / "q.toml")})
        assert [r["local_two_pad"] for r in again["rails"]] == [False]
        bid, (off,) = again["board"]["board_id"], again["rails"]
        gate((True, ""))
        switched = srv.m_pdn_run({"board_id": bid, "rail": off})
        assert {p["ref"] for p in switched["ports"]} == {"C1", "U1", "U5"}
        assert all("local" not in p and "local_h" not in p for p in switched["ports"])
        gate((False, "x"))
        shut = srv.m_pdn_run({"board_id": bid, "rail": off})
        assert switched["z"] == shut["z"] and switched["z_lo"] == shut["z_lo"] and switched["z_hi"] == shut["z_hi"]
        gate((True, ""))
        on = srv.m_pdn_run({"board_id": bid, "rail": {k: v for k, v in off.items() if k != "local_two_pad"}})
        assert {p["ref"]: p["local"] for p in on["ports"]} == {"C1": "corrected", "U1": "corrected", "U5": "corrected"}
        assert on["z"] != shut["z"]
    finally:
        correct.clear_cache()
        pr.clear_cache()
        for pool in (srv.pool, srv.job_pool, srv.return_pool):
            pool.shutdown(wait=True)


def test_return_source_round_trips_and_is_written_only_when_given(tmp_path):
    rail = {"net": "+3V3", "voltage": 3.3, "source": {"ref": "L1"}, "sinks": [{"ref": "U2", "current_a": 1.0}]}
    save_project(tmp_path / "a.toml", "x.kicad_pcb", [rail, dict(rail, return_source={"ref": "U1"})], {})
    a, b = load_project(tmp_path / "a.toml").rails
    assert (a.return_ref, b.return_ref) == ("", "U1")
    assert "return_source" not in a.settings() and b.settings()["return_source"] == "U1"
    assert (tmp_path / "a.toml").read_text().count("return_source") == 1
    assert project_to_dict(load_project(tmp_path / "a.toml"))["rails"][1]["return_source"] == {"ref": "U1"}
    with pytest.raises(ProjectError, match="return_source"):
        save_project(tmp_path / "b.toml", "x.kicad_pcb", [dict(rail, return_source="U1")], {})


TREE = {"supply": {"ref": "J1", "net": "VIN", "voltage": 12.0}, "ground": "GND",
        "converters": [{"ref": "U1", "kind": "buck", "in_net": "VIN", "out_net": "VOUT", "voltage": 3.3, "eff_min": 0.85,
                        "eff_max": 0.95, "out_ref": "L1", "sense_ref": "R1", "confirmed": True}],
        "links": [{"ref": "R2", "from_net": "VOUT", "to_net": "+3V3", "r_ohm": 0.05, "kind": "link", "confirmed": False},
                  {"ref": "R3", "from_net": "VOUT", "to_net": "+3V3A", "kind": "link", "confirmed": False}],
        "ignored": ["U9"]}
RAIL = {"net": "+3V3", "voltage": 3.3, "source": {"ref": "R2"},
        "sinks": [{"ref": "U2", "current_a": 1.0, "min_a": 0.2}, {"ref": "U3", "current_a": 0.5}]}


def test_power_tree_round_trips_in_version_2(tmp_path):
    f = tmp_path / "x.toml"
    save_project(f, "b.kicad_pcb", [RAIL], {}, None, TREE)
    assert f.read_text().startswith("version = 2\n")
    p = load_project(f)
    assert project_to_dict(p)["tree"] == TREE  # a value not given yet (R3's resistance) stays not given
    assert p.rails[0].sink_min == {"U2": 0.2}
    assert project_to_dict(p)["rails"][0]["sinks"] == RAIL["sinks"]


def test_a_project_without_a_tree_stays_version_1(tmp_path):
    f = tmp_path / "x.toml"
    save_project(f, "b.kicad_pcb", [{**RAIL, "sinks": [{"ref": "U2", "current_a": 1.0}]}], {})
    assert f.read_text().startswith("version = 1\n") and "tree" not in f.read_text() and "min_a" not in f.read_text()
    p = load_project(f)
    assert p.tree is None and "tree" not in project_to_dict(p) and "sink_min" not in p.rails[0].settings()


@pytest.mark.parametrize("change, says", [
    ({"converters": [{**TREE["converters"][0], "kind": "flyback"}]}, r"converter 1 \(U1\): 'kind' must be one of"),
    ({"converters": [{**TREE["converters"][0], "eff_min": 95}]}, "'eff_min' must be a number between 0.01 and 1"),
    ({"converters": [{**TREE["converters"][0], "eff_max": 0.5}]}, "'eff_min' is above 'eff_max'"),
    ({"links": [{**TREE["links"][0], "r_ohm": -1}]}, r"link 1 \(R2\): 'r_ohm'"),
    ({"feed": 1}, "unknown setting 'feed'")])
def test_bad_tree_is_refused_by_name_and_keeps_the_file(tmp_path, change, says):
    f = tmp_path / "x.toml"
    f.write_text("keep")
    with pytest.raises(ProjectError, match=says):
        save_project(f, "b.kicad_pcb", [RAIL], {}, None, {**TREE, **change})
    assert f.read_text() == "keep"


def test_min_current_above_the_current_is_refused(tmp_path):
    with pytest.raises(ProjectError, match="sink U2: 'min_a' must be between 0 and 'current_a'"):
        save_project(tmp_path / "x.toml", "b", [{**RAIL, "sinks": [{"ref": "U2", "current_a": 1.0, "min_a": 2.0}]}], {})


def test_a_tree_in_a_version_1_file_is_refused(tmp_path):
    f = tmp_path / "x.toml"
    save_project(f, "b.kicad_pcb", [RAIL], {}, None, TREE)
    f.write_text(f.read_text().replace("version = 2", "version = 1"))
    with pytest.raises(ProjectError, match="must have version = 2"):
        load_project(f)


# ---- load currents nobody has confirmed, and jumpers ---------------------------------------------------------------------
def _assumed_rail():
    r = project_to_dict(load_project(DEMO_PROJECT))["rails"][0]
    return {**r, "sinks": [{**k, "assumed": "100 mA a pin"} if i == 0 else k for i, k in enumerate(r["sinks"])]}


def test_an_assumed_current_is_kept_and_needs_an_engine_that_knows_it(tmp_path):
    rail, f = _assumed_rail(), tmp_path / "a.toml"
    save_project(f, "demo.kicad_pcb", [rail], {}, jumpers={"JP2": "bridged"})
    assert f.read_text().startswith("version = 4")
    d = project_to_dict(load_project(f))
    assert d["rails"][0]["sinks"] == rail["sinks"] and d["jumpers"] == {"JP2": "bridged"}
    f.write_text(f.read_text().replace("version = 4", "version = 1", 1))
    with pytest.raises(ProjectError, match="must have version = 4"):
        load_project(f)


def test_jumpers_alone_leave_the_version_and_are_checked(tmp_path):
    rail, f = project_to_dict(load_project(DEMO_PROJECT))["rails"][0], tmp_path / "a.toml"
    save_project(f, "demo.kicad_pcb", [rail], {}, jumpers={"JP2": "open"})
    assert f.read_text().startswith("version = 1") and load_project(f).jumpers == {"JP2": "open"}
    with pytest.raises(ProjectError, match="JP2"):
        save_project(f, "demo.kicad_pcb", [rail], {}, jumpers={"JP2": "shut"})


def test_an_assumed_current_holds_the_rail_from_sign_off():
    from emsolver.io.kicad import load_kicad_pcb
    from emsolver.pipeline import run_rail
    from emsolver.project import rail_spec_from_dict
    from emsolver.report import assess

    board = load_kicad_pcb(load_project(DEMO_PROJECT).board_path)
    spec = rail_spec_from_dict({k: v for k, v in _assumed_rail().items() if k != "load_step_a"})
    dc, pdn = run_rail(board, spec)
    ref = spec.sinks[0][0]
    for r in (dc, pdn):  # the default load step is half of the loads, so Z_target rests on them too
        assert any(f"not confirmed: {ref}" in w for w in r.warnings)
    _, status, word, _ = assess(board, spec, dc, pdn, {spec.net: "power"})
    assert word != "PASS" and "load currents of" in status
