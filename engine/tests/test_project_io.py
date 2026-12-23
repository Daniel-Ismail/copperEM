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
