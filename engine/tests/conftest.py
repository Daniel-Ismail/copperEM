import os
import sys
from pathlib import Path

# BLAS threads capped before numpy loads, as the engine process caps them (cli.py; pdn/plane/threads.py): the plane
# model's small dense solves only contend for the cores with more (on busy cores the validation gate's case 4 took
# 100-176 s with 4 threads, against about 1 s).
for _var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_var, "1")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "validation"))  # synthetic board builders live in validation/cases.py

import dataclasses
import importlib.util

import pytest
from board_text import IN1_GND_ZONE, strip_zone_fill


@pytest.fixture(scope="session")
def _demo_run():
    from emsolver.io.kicad import load_kicad_pcb
    from emsolver.pipeline import run_rail
    from emsolver.project import load_project

    p = load_project(ROOT / "examples" / "demo" / "demo.project.toml")
    board = load_kicad_pcb(p.board_path)
    # the legacy PDN model: the findings and report tests that use these fixtures are written for it (the plan's
    # Task 14 moves them to the plane model, keeping these with plane_model = "cavity")
    spec = dataclasses.replace(p.rails[0], plane_model="cavity")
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


@pytest.fixture(scope="session")
def demo_spec_2d(demo_spec):
    """The demo rail on the plane model (its project's default)."""
    return dataclasses.replace(demo_spec, plane_model="2d")


@pytest.fixture(scope="session")
def demo_pdn_2d(demo_board, demo_spec_2d):
    from emsolver.pipeline import run_pdn_rail

    r = run_pdn_rail(demo_board, demo_spec_2d)
    assert r.model == "2d"
    return r


def pytest_collection_modifyitems(config, items):
    if os.environ.get("EMSOLVER_KICAD_RIG") == "1":
        return
    skip = pytest.mark.skip(reason="needs the real KiCad rig (set EMSOLVER_KICAD_RIG=1)")
    for item in items:
        if "kicad" in item.keywords:
            item.add_marker(skip)


# Screenshots and (masked) KiCad logs of the rig runs, for debugging a CI run: never a file that holds KiCad's token.
RIG_ARTIFACTS = Path(os.environ.get("KICAD_RIG_ARTIFACTS") or ROOT / "app" / "test-results" / "kicad-rig")


@pytest.fixture(scope="session")
def rig_artifacts() -> Path:
    return RIG_ARTIFACTS


def _rig_module():
    if "kicad_rig_mod" not in sys.modules:
        spec = importlib.util.spec_from_file_location("kicad_rig_mod", ROOT / "tools" / "kicad-rig" / "rig.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["kicad_rig_mod"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["kicad_rig_mod"]


@pytest.fixture(scope="session")
def kicad_rig(tmp_path_factory):
    """KiCad 10 pcbnew in Docker with the demo KiCad-10 board open (tools/kicad-rig/rig.py)."""
    work = tmp_path_factory.mktemp("rigboard")
    board = work / "demo.kicad_pcb"
    board.write_bytes((ROOT / "examples" / "demo-kicad10" / "demo.kicad_pcb").read_bytes())
    with _rig_module().KicadRig(board) as rig:
        yield rig
        rig.dump(RIG_ARTIFACTS, "kicad-rig")


@pytest.fixture(scope="session")
def kicad_rig_cmts(tmp_path_factory):
    """A second KiCad 10 with the same board but User.Comments enabled (tests/data/kicad10_cmts.kicad_pcb), and the
    In1.Cu GND zone's stored fill stripped (a zone with a GND via of its own inside; `test_refill_runs` refills it)."""
    work = tmp_path_factory.mktemp("rigboard_cmts")
    board = work / "demo.kicad_pcb"
    text = (ROOT / "engine" / "tests" / "data" / "kicad10_cmts.kicad_pcb").read_text(encoding="utf-8")
    board.write_text(strip_zone_fill(text, IN1_GND_ZONE), encoding="utf-8")
    with _rig_module().KicadRig(board) as rig:
        yield rig
        rig.dump(RIG_ARTIFACTS, "kicad-rig-cmts")


@pytest.fixture(scope="session")
def kria_rig(tmp_path_factory):
    """KiCad 10 with the Kria K26 devboard (examples/kria-k26) and its .kicad_pro (net classes) open, from a scratch copy
    (KiCad may write to it). Used by test_kria_kicad.py."""
    import shutil

    kria = ROOT / "examples" / "kria-k26"
    spec = importlib.util.spec_from_file_location("kria_unpack_conftest", kria / "unpack.py")
    unpack = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(unpack)
    work = tmp_path_factory.mktemp("rigboard_kria")
    shutil.copyfile(unpack.ensure_board(), work / "kria-k26-devboard.kicad_pcb")
    shutil.copyfile(kria / "kria-k26-devboard.kicad_pro", work / "kria-k26-devboard.kicad_pro")
    with _rig_module().KicadRig(work / "kria-k26-devboard.kicad_pcb") as rig:
        yield rig
        rig.dump(RIG_ARTIFACTS, "kicad-rig-kria")
