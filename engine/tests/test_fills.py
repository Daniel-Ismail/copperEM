import sys
from pathlib import Path

import pytest
from shapely.errors import GEOSException

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "validation"))

from emsolver import fills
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


def _with_segments(tmp_path, segs):
    """The demo with extra KiCad segments: segs = [(x0, y0, x1, y1, net, layer), ...]."""
    text = DEMO.read_text()
    body = "".join(
        f'\t(segment (start {x0} {y0}) (end {x1} {y1}) (width 0.5) (layer "{layer}") (net "{net}") '
        f'(uuid "00000000-0000-0000-0000-00000000000{k}"))\n'
        for k, (x0, y0, x1, y1, net, layer) in enumerate(segs, 1))
    i = text.rstrip().rfind(")")
    p = tmp_path / "stale2.kicad_pcb"
    p.write_text(text[:i] + body + text[i:])
    return load_kicad_pcb(p)


def test_fill_check_failure_on_one_zone_degrades_to_a_note(tmp_path, monkeypatch):
    # GND fill on In1.Cu is crossed by a +0V85_CORE track; +0V85_CORE fill on In2.Cu by a GND track
    b = _with_segments(tmp_path, [(20, 20, 25, 20, "GND", "In2.Cu"), (20, 30, 25, 30, "+0V85_CORE", "In1.Cu")])
    real = fills._zone_note

    def broken(zone_net, layer, *args, **kwargs):
        if (zone_net, layer) == ("+0V85_CORE", "In2.Cu"):
            raise GEOSException("TopologyException: side location conflict at 1.0 2.0")
        return real(zone_net, layer, *args, **kwargs)

    monkeypatch.setattr(fills, "_zone_note", broken)
    notes = fill_notes(b)

    failed = [n for n in notes if n.code == "ZONE-STALE" and n.severity == UNVALIDATED and n.net == "+0V85_CORE"]
    assert len(failed) == 1
    n = failed[0]
    assert n.layer == "In2.Cu" and n.at_mm is None
    assert n.startswith("zone fill check failed for +0V85_CORE/In2.Cu: GEOSException: TopologyException")
    assert "\n" not in n and len(n) <= 200
    # the other zone is still checked and reported as stale
    others = [m for m in notes if m.net == "GND" and m.layer == "In1.Cu"]
    assert len(others) == 1 and others[0].code == "ZONE-STALE"
    assert others[0].startswith("zone GND/In1.Cu overlaps +0V85_CORE copper")


def test_fill_check_failure_on_one_layer_keeps_the_other_layers(tmp_path, monkeypatch):
    # GND fill on In1.Cu is crossed by a +0V85_CORE track; +0V85_CORE fill on In2.Cu by a GND track
    b = _with_segments(tmp_path, [(20, 20, 25, 20, "GND", "In2.Cu"), (20, 30, 25, 30, "+0V85_CORE", "In1.Cu")])
    real = fills._other_copper

    def broken(board, layer):
        if layer == "In2.Cu":
            raise GEOSException("TopologyException: degenerate ring at 1.0 2.0")
        return real(board, layer)

    monkeypatch.setattr(fills, "_other_copper", broken)
    notes = fill_notes(b)

    # the failed layer gives one unvalidated note per zone net on it (here only +0V85_CORE)
    failed = [n for n in notes if n.code == "ZONE-STALE" and n.severity == UNVALIDATED and n.layer == "In2.Cu"]
    assert len(failed) == 1
    n = failed[0]
    assert n.net == "+0V85_CORE" and n.at_mm is None
    assert n.startswith("zone fill check failed for +0V85_CORE/In2.Cu: GEOSException: TopologyException")
    assert "\n" not in n and len(n) <= 200
    # the other layer is still checked and reported as stale
    others = [m for m in notes if m.net == "GND" and m.layer == "In1.Cu"]
    assert len(others) == 1 and others[0].code == "ZONE-STALE"
    assert others[0].startswith("zone GND/In1.Cu overlaps +0V85_CORE copper")
    assert len(notes) == 2


def test_failure_note_keeps_the_exception_type():
    long_msg = GEOSException("degenerate ring " * 100)
    n = fills._failure_note(" for +0V85_CORE/In2.Cu", long_msg, "+0V85_CORE", "In2.Cu")
    assert len(n) <= 200
    assert "GEOSException: " in n
    assert n.startswith("zone fill check failed for +0V85_CORE/In2.Cu: GEOSException: degenerate ring")


def test_board_still_loads_when_the_fill_check_fails(monkeypatch):
    def broken(*args, **kwargs):
        raise GEOSException("TopologyException: found non-noded intersection")

    monkeypatch.setattr(fills, "_shapes", broken)
    b = load_kicad_pcb(DEMO)
    msgs = [w for w in b.warnings if w.startswith("zone fill check failed")]
    assert len(msgs) == 1
    assert msgs[0] == "zone fill check failed: GEOSException: TopologyException: found non-noded intersection"
    assert msgs[0].code == "ZONE-STALE" and msgs[0].severity == UNVALIDATED and not msgs[0].net
