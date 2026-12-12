import hashlib
import json
from pathlib import Path

import pytest

from emsolver.cli import main
from emsolver.project import ProjectError, load_project

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "examples" / "demo" / "demo.kicad_pcb"
DEMO_PROJECT = ROOT / "examples" / "demo" / "demo.project.toml"
BAD_REFDES_PROJECT = Path(__file__).parent / "data" / "bad_refdes.project.toml"


def test_load_project():
    p = load_project(DEMO_PROJECT)
    assert p.board_path == DEMO and len(p.rails) == 1
    r = p.rails[0]
    assert r.net == "+0V85_CORE" and r.sinks == [("U1", 9.0), ("U5", 2.5)] and r.temp_c == 45.0
    assert r.vrm == (0.5e-3, 0.8e-9, "user") and r.decap_overrides[0]["name"] == "C10 group 22uF 0603"


def test_project_errors_name_the_field(tmp_path):
    f = tmp_path / "p.toml"
    f.write_text('version = 1\nboard = "x.kicad_pcb"\n[[rail]]\nnet = "A"\n')
    with pytest.raises(ProjectError, match=r"rail 1 \(A\): missing 'voltage'"):
        load_project(f)
    f.write_text('version = 2\nboard = "x.kicad_pcb"\n')
    with pytest.raises(ProjectError, match="version 2"):
        load_project(f)


def test_run_demo(tmp_path):
    rc = main(["run", str(DEMO_PROJECT), "-o", str(tmp_path)])
    m = json.loads((tmp_path / "manifest.json").read_text())
    assert rc in (0, 1)
    rail = m["rails"]["+0V85_CORE"]
    assert rail["dc"]["converged"] is True and rail["dc"]["max_drop_v"] > 0
    assert m["input_sha256"] == hashlib.sha256(DEMO.read_bytes()).hexdigest()
    assert "C30 group 100nF 0201" in rail["pdn"]["unconfirmed"]
    assert "C10 group 22uF 0603" not in rail["pdn"]["unconfirmed"]
    assert m["validation_status"].startswith("unvalidated:")  # unconfirmed decap models
    assert (tmp_path / "results.npz").exists()


def test_manifest_deterministic(tmp_path):
    main(["run", str(DEMO_PROJECT), "-o", str(tmp_path / "a")])
    main(["run", str(DEMO_PROJECT), "-o", str(tmp_path / "b")])
    assert (tmp_path / "a" / "manifest.json").read_bytes() == (tmp_path / "b" / "manifest.json").read_bytes()


def test_setup_error_exit_code(tmp_path, capsys):
    assert main(["run", str(BAD_REFDES_PROJECT), "-o", str(tmp_path)]) == 2
    assert "U9 not found" in capsys.readouterr().err


def test_classify_command(capsys):
    assert main(["classify", str(DEMO)]) == 0
    out = capsys.readouterr().out
    assert "SW_CORE" in out and "switching" in out
