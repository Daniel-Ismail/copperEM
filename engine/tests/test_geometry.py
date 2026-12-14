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
