from pathlib import Path

import pytest
from emsolver.io.kicad import load_kicad_pcb
from emsolver.pipeline import run_rail
from emsolver.project import load_project

ROOT = Path(__file__).resolve().parents[2]
K10 = ROOT / "examples" / "demo-kicad10"
CMTS = ROOT / "engine" / "tests" / "data" / "kicad10_cmts.kicad_pcb"


def test_demo_kicad10_is_kicad_written():
    text = (K10 / "demo.kicad_pcb").read_text()
    assert text.startswith("(kicad_pcb")
    assert '(generator "pcbnew")' in text
    assert "(version 2026" in text
    assert "future_token" not in text
    assert text.count('(uuid "') >= 100


def test_demo_kicad10_solves_like_the_synthetic_demo():
    results = []
    for d in (ROOT / "examples" / "demo", K10):
        p = load_project(d / "demo.project.toml")
        dc, pdn = run_rail(load_kicad_pcb(p.board_path), p.rails[0])
        results.append((dc.solution.max_drop, float(pdn.z[abs(pdn.f - 1e6).argmin()])))
        assert abs(pdn.f - 1e6).min() / 1e6 < 1e-6  # the sweep hits 1 MHz exactly
    (d0, z0), (d1, z1) = results
    assert d1 == pytest.approx(d0, rel=1e-6)
    assert z1 == pytest.approx(z0, rel=1e-6)


def test_cmts_board_has_user_comments_layer():
    assert '"User.Comments"' in CMTS.read_text()


@pytest.mark.kicad
def test_rig_opens_demo(kicad_rig):
    from kipy import KiCad

    kc = KiCad(socket_path=kicad_rig.socket, timeout_ms=10000)
    assert kc.get_version().major == 10
    assert kc.get_board().name == "demo.kicad_pcb"
