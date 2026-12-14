import math
from pathlib import Path

import pytest
from cases import board_with

from emsolver.geometry import copper, net_layers, pad_polygon
from emsolver.io.kicad import load_kicad_pcb
from emsolver.model import Arc, Pad, Track, Via, Zone

DEMO_B = load_kicad_pcb(Path(__file__).resolve().parents[2] / "examples" / "demo" / "demo.kicad_pcb")
W = 0.2e-3


def test_track_area():  # single 10 mm x 0.2 mm track, round caps
    b1 = board_with(tracks=[Track("F.Cu", "N", (0, 0), (10e-3, 0), W)])
    assert copper(b1, "F.Cu", "N").area == pytest.approx(10e-3 * W + math.pi * (W / 2) ** 2, rel=1e-3)


def test_overlap_not_double_counted():  # two collinear overlapping tracks
    single = board_with(tracks=[Track("F.Cu", "N", (0, 0), (10e-3, 0), W)])
    b2 = board_with(tracks=[Track("F.Cu", "N", (0, 0), (6e-3, 0), W), Track("F.Cu", "N", (4e-3, 0), (10e-3, 0), W)])
    assert copper(b2, "F.Cu", "N").area == pytest.approx(copper(single, "F.Cu", "N").area, rel=1e-3)


def test_other_net_and_layer_excluded():
    b = board_with(tracks=[Track("F.Cu", "N", (0, 0), (1e-3, 0), W), Track("F.Cu", "M", (0, 1e-3), (1e-3, 1e-3), W),
                           Track("B.Cu", "N", (0, 2e-3), (1e-3, 2e-3), W)])
    assert copper(b, "F.Cu", "N").area == pytest.approx(1e-3 * W + math.pi * (W / 2) ** 2, rel=1e-3)


def _pad(shape, w, h, angle=0.0, rr=0.0, center=(0.0, 0.0)):
    return Pad("U1", "1", "N", ("F.Cu",), shape, center, (w, h), angle, rr)


def test_roundrect_and_rotated_pad():
    w, h, ratio = 1.0e-3, 0.5e-3, 0.25
    r = ratio * min(w, h)
    assert pad_polygon(_pad("roundrect", w, h, rr=ratio)).area == pytest.approx(w * h - (4 - math.pi) * r * r, rel=1e-3)
    half = (w * math.cos(math.pi / 4) + h * math.sin(math.pi / 4)) / 2
    rot45 = _pad("rect", w, h, angle=45, center=(1e-3, 2e-3))
    assert pad_polygon(rot45).bounds == pytest.approx((1e-3 - half, 2e-3 - half, 1e-3 + half, 2e-3 + half), abs=1e-9)


def test_rotation_direction_matches_kicad():
    # KiCad: +90 deg turns a pad whose long side is along x so its long side is along y.
    p = pad_polygon(_pad("rect", 2e-3, 0.5e-3, angle=90))
    minx, miny, maxx, maxy = p.bounds
    assert (maxx - minx, maxy - miny) == pytest.approx((0.5e-3, 2e-3), abs=1e-12)


def test_oval_and_circle():
    assert pad_polygon(_pad("circle", 1e-3, 1e-3)).area == pytest.approx(math.pi * 0.25e-6, rel=2e-3)
    oval = pad_polygon(_pad("oval", 2e-3, 1e-3))
    assert oval.area == pytest.approx(1e-3 * 1e-3 + math.pi * 0.25e-6, rel=2e-3)


def test_arc_track_area():
    r = 2e-3
    s, m, e = (r, 0.0), (r * math.cos(math.pi / 4), r * math.sin(math.pi / 4)), (0.0, r)
    b = board_with(arcs=[Arc("F.Cu", "N", s, m, e, W)])
    quarter_ring = (math.pi / 4) * ((r + W / 2) ** 2 - (r - W / 2) ** 2)
    assert copper(b, "F.Cu", "N").area == pytest.approx(quarter_ring + math.pi * (W / 2) ** 2, rel=2e-3)


def test_fractured_zone_fill_is_valid():
    # Square with a hole encoded KiCad-style as a notch joined by a zero-width slit.
    ring = [(0, 0), (4e-3, 0), (4e-3, 4e-3), (2e-3, 4e-3), (2e-3, 3e-3), (3e-3, 3e-3), (3e-3, 1e-3), (1e-3, 1e-3),
            (1e-3, 3e-3), (2e-3, 3e-3), (2e-3, 4e-3), (0, 4e-3)]
    b = board_with(zones=[Zone("N", "F.Cu", [ring])])
    g = copper(b, "F.Cu", "N")
    assert g.is_valid and g.area == pytest.approx(16e-6 - 4e-6, rel=1e-9)


def test_via_disc_only_where_net_has_copper():
    b = board_with(tracks=[Track("F.Cu", "N", (0, 0), (1e-3, 0), W)], vias=[Via("N", (1e-3, 0), 0.6e-3, 0.3e-3, ("F.Cu", "B.Cu"))])
    track_only = copper(board_with(tracks=[Track("F.Cu", "N", (0, 0), (1e-3, 0), W)]), "F.Cu", "N").area
    assert copper(b, "F.Cu", "N").area > track_only + 0.5 * math.pi * (0.3e-3) ** 2
    assert copper(b, "B.Cu", "N").is_empty
    assert net_layers(b, "N") == ["F.Cu"]


def test_demo_plane_layers():
    assert net_layers(DEMO_B, "+0V85_CORE") == ["F.Cu", "In2.Cu", "B.Cu"]
    assert net_layers(DEMO_B, "GND") == ["F.Cu", "In1.Cu", "B.Cu"]


def _scan_base_copper(board, layer, net):
    """The per-call scan of every shape (the original implementation): the reference the index must reproduce."""
    from shapely.geometry import LineString, MultiPolygon, Point, Polygon
    from shapely.ops import unary_union

    from emsolver.arcs import arc_points
    from emsolver.geometry import QUAD_SEGS, pad_polygon
    parts = []
    for t in board.tracks:
        if t.layer == layer and t.net == net:
            line = LineString([t.start, t.end]) if t.start != t.end else Point(t.start)
            parts.append(line.buffer(t.width / 2, quad_segs=QUAD_SEGS))
    for a in board.arcs:
        if a.layer == layer and a.net == net:
            parts.append(LineString(arc_points(a.start, a.mid, a.end)).buffer(a.width / 2, quad_segs=QUAD_SEGS))
    for p in board.pads:
        if p.net == net and layer in p.layers:
            parts.append(pad_polygon(p))
    for z in board.zones:
        if z.net == net and z.layer == layer:
            for ring in z.filled:
                poly = Polygon(ring)
                parts.append(poly if poly.is_valid else poly.buffer(0))
    return unary_union(parts) if parts else MultiPolygon()


def test_copper_from_the_shape_index_is_bit_identical_to_a_full_scan(demo_board):
    """copper() groups shapes by (layer, net) once per board; the union of each net's parts (same parts, same order)
    must be the same geometry, to the bit, as the scan over every shape it replaces."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "validation"))
    from cases import large_8layer_board

    from emsolver.geometry import _base_copper, copper, layer_copper
    for board in (demo_board, large_8layer_board(n_nets=60, n_tracks=1500, n_vias=300)):
        for c in board.stackup.copper:
            whole = layer_copper(board, c.name)  # board.geometry's vectorised path
            for net in board.nets:
                ref = _scan_base_copper(board, c.name, net)
                assert _base_copper(board, c.name, net).wkb == ref.wkb, (c.name, net)
                cu = copper(board, c.name, net, ref)
                assert copper(board, c.name, net).wkb == cu.wkb, (c.name, net)
                assert (whole[net].wkb if net in whole else None) == (None if cu.is_empty else cu.wkb), (c.name, net)
            assert list(whole) == [n for n in board.nets if n in whole]  # board order
