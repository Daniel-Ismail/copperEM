from dataclasses import replace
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


@pytest.mark.parametrize("plane_model", [
    "cavity",
    pytest.param("2d", marks=pytest.mark.xfail(strict=True, reason=(
        "branch.port_branches depends on the board's via order: the VRM U3's branch inductance is 190 pH in one file "
        "and 162 pH in the other (same vias, listed in another order), so |Z| at 1 MHz differs by 0.4 % "
        "(task-12-report)"))),
])
def test_demo_kicad10_solves_like_the_synthetic_demo(plane_model):
    results = []
    for d in (ROOT / "examples" / "demo", K10):
        p = load_project(d / "demo.project.toml")
        dc, pdn = run_rail(load_kicad_pcb(p.board_path), replace(p.rails[0], plane_model=plane_model))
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


def test_strip_zone_fill_drops_one_zones_fill_only(tmp_path):
    from board_text import IN1_GND_ZONE, strip_zone_fill

    text = CMTS.read_text()
    out = strip_zone_fill(text, IN1_GND_ZONE)
    assert out != text and out.count("(filled_polygon") < text.count("(filled_polygon")
    p = tmp_path / "stripped.kicad_pcb"
    p.write_text(out)
    b0, b1 = load_kicad_pcb(CMTS), load_kicad_pcb(p)  # still parses
    layers = lambda b: {(z.net, z.layer) for z in b.zones}
    assert layers(b0) - layers(b1) == {("GND", "In1.Cu")}  # that zone has no fill now
    assert layers(b1) <= layers(b0) and ("+0V85_CORE", "In2.Cu") in layers(b1)  # the others keep theirs
    assert {len(z.filled) for z in b1.zones if (z.net, z.layer) == ("+0V85_CORE", "In2.Cu")} == \
        {len(z.filled) for z in b0.zones if (z.net, z.layer) == ("+0V85_CORE", "In2.Cu")}
    new = [w for w in b1.warnings if getattr(w, "code", "") == "ZONE-UNFILLED"]
    old = [w for w in b0.warnings if getattr(w, "code", "") == "ZONE-UNFILLED"]
    assert [(w.net, w.layer) for w in new if (w.net, w.layer) not in {(o.net, o.layer) for o in old}] == [("GND", "In1.Cu")]
    assert strip_zone_fill(out, IN1_GND_ZONE) == out  # idempotent
    with pytest.raises(ValueError):
        strip_zone_fill(text, "00000000-0000-0000-0000-000000000000")
