import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "validation"))  # synthetic board builders live in validation/cases.py

import pytest


@pytest.fixture(scope="session")
def _demo_run():
    from emsolver.io.kicad import load_kicad_pcb
    from emsolver.pipeline import run_rail
    from emsolver.project import load_project

    p = load_project(ROOT / "examples" / "demo" / "demo.project.toml")
    board = load_kicad_pcb(p.board_path)
    spec = p.rails[0]
    dc, pdn = run_rail(board, spec)
    return board, spec, dc, pdn


@pytest.fixture(scope="session")
def demo_board(_demo_run):
    return _demo_run[0]


@pytest.fixture(scope="session")
def demo_spec(_demo_run):
    return _demo_run[1]


@pytest.fixture(scope="session")
def demo_dc(_demo_run):
    return _demo_run[2]


@pytest.fixture(scope="session")
def demo_pdn(_demo_run):
    return _demo_run[3]


@pytest.fixture(scope="session")
def demo_plane(demo_pdn):
    return demo_pdn.plane
