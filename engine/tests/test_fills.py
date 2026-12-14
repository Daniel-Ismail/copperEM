import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "validation"))

from emsolver.fills import fill_notes  # noqa: E402
from emsolver.io.kicad import load_kicad_pcb  # noqa: E402
from emsolver.notes import UNVALIDATED, note_dict  # noqa: E402

DEMO = ROOT / "examples" / "demo-kicad10" / "demo.kicad_pcb"


def _with_segment(tmp_path, x0, y0, x1, y1, net="GND", layer="In2.Cu", width=0.5):
    text = DEMO.read_text()
    seg = (f'\t(segment (start {x0} {y0}) (end {x1} {y1}) (width {width}) (layer "{layer}") (net "{net}") '
           f'(uuid "00000000-0000-0000-0000-000000000001"))\n')
    i = text.rstrip().rfind(")")
    p = tmp_path / "stale.kicad_pcb"
    p.write_text(text[:i] + seg + text[i:])
    return load_kicad_pcb(p)


def _codes(board, code):
    return [w for w in board.warnings if getattr(w, "code", "") == code]


def test_fresh_demo_has_no_stale_fill():
    b = load_kicad_pcb(DEMO)
    assert fill_notes(b) == []
    assert not _codes(b, "ZONE-STALE")


def test_track_through_a_fill_is_stale(tmp_path):
    b = _with_segment(tmp_path, 20, 20, 25, 20)
    stale = _codes(b, "ZONE-STALE")
    assert len(stale) == 1
    n = stale[0]
    assert n.severity == UNVALIDATED and n.net == "+0V85_CORE" and n.layer == "In2.Cu"
    assert "zone +0V85_CORE/In2.Cu overlaps GND copper by 2.70 mm²" in n
    assert "refill zones in KiCad (B) and save before solving" in n
    assert 20 <= n.at_mm[0] <= 25 and abs(n.at_mm[1] - 20) < 0.3
    assert note_dict(n)["code"] == "ZONE-STALE" and "at_mm" not in note_dict(n)


def test_touching_within_tolerance_is_not_stale(tmp_path):
    # a 0.5 mm track reaching 0.005 mm into the fill edge (x = 3): about 0.0025 mm², under tol 0.01
    b = _with_segment(tmp_path, 2.755, 20, 2.755, 20.5, width=0.5)
    assert not _codes(b, "ZONE-STALE")
    assert fill_notes(b, tol_mm2=0.0001)


def test_unfilled_zone_note_has_code():
    b = load_kicad_pcb(DEMO)
    un = _codes(b, "ZONE-UNFILLED")
    assert len(un) == 1 and un[0].net == "GND" and un[0].layer == "B.Cu" and un[0].at_mm is None
    assert note_dict(un[0])["code"] == "ZONE-UNFILLED"


@pytest.mark.perf
def test_fill_check_is_fast():
    import time

    from cases import realistic_4layer_board

    b, _ = realistic_4layer_board()
    fill_notes(b)  # shapes cached on the board by the first call would hide the cost: time a cold board
    b, _ = realistic_4layer_board()
    t = time.perf_counter()
    fill_notes(b)
    dt = time.perf_counter() - t
    print(f"fill check on the perf board: {dt:.2f} s")
    assert dt < 1.0
