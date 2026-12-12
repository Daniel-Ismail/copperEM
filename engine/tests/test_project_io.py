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
