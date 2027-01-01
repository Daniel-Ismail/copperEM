from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest
from cases import plane_pair_board, rail_only_board, six_layer_gnd_vdd_gnd, split_gnd_board
from shapely.geometry import Point

from emsolver.model import Zone
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.run import find_plane_zone, plane_layers


def test_four_layer_one_cavity():  # GND In1, VDD In2, 0.2 mm between
    cs, _ = find_cavities(plane_pair_board(a=0.05, b=0.04, d=0.2e-3), "VDD", "GND")
    assert len(cs) == 1 and cs[0].area == pytest.approx(0.05 * 0.04, rel=1e-9) and cs[0].d == pytest.approx(0.2e-3)
    assert (cs[0].upper, cs[0].lower, cs[0].rail_layer, cs[0].ref_layer) == ("In1.Cu", "In2.Cu", "In2.Cu", "In1.Cu")
    assert cs[0].eps_r == pytest.approx(4.3) and cs[0].tan_d == pytest.approx(0.02) and cs[0].between_copper == ()


def test_six_layer_two_cavities_share_rail_plate():  # GND In1, VDD In2, GND In3
    cs, _ = find_cavities(six_layer_gnd_vdd_gnd(), "VDD", "GND")
    assert {(c.upper, c.lower) for c in cs} == {("In1.Cu", "In2.Cu"), ("In2.Cu", "In3.Cu")}
    assert [c.index for c in cs] == [0, 1]


def test_islands_and_partial_overlap():  # GND split under VDD: two islands, 60 % overlap
    cs, notes = find_cavities(split_gnd_board(), "VDD", "GND")
    assert len(cs[0].poly.geoms) == 2 and any("40 %" in n for n in notes)


def test_shared_plate_note():
    _, notes = find_cavities(six_layer_gnd_vdd_gnd(), "VDD", "GND")
    assert any("shared by two cavities" in n for n in notes)


def test_no_reference_plane():
    cs, notes = find_cavities(rail_only_board(), "VDD", "GND")
    assert cs == [] and any("no plane pair" in n for n in notes)


def test_between_copper_noted_and_dielectric_averaged():
    b = plane_pair_board(a=0.05, b=0.04, d=0.6e-3, layers=6, rail_layer="In3.Cu", ref_layer="In1.Cu")
    cs, notes = find_cavities(b, "VDD", "GND")
    assert cs[0].between_copper == ("In2.Cu",) and any("In2.Cu" in n and "between" in n for n in notes)
    assert cs[0].d == pytest.approx(0.6e-3)


def test_holes_reduce_area():
    hole = [(0.01, 0.01), (0.02, 0.01), (0.02, 0.02), (0.01, 0.02)]
    cs, _ = find_cavities(plane_pair_board(a=0.05, b=0.04, d=0.2e-3, holes=[hole]), "VDD", "GND")
    assert cs[0].area == pytest.approx(0.05 * 0.04 - 1e-4, rel=1e-9)


def test_fractured_fill_keeps_its_holes():
    # KiCad stores a fill's holes fractured into its outline: a slit 0.1 um wide from the edge to each antipad. The
    # cavity must see the antipad as a hole (the mesh fills holes back around attached vias), not as a notch.
    a, b, r, cx = 20e-3, 10e-3, 0.5e-3, 10e-3
    ring = [(0.0, 0.0), (cx - 0.05e-6, 0.0), (cx - 0.05e-6, b / 2 - r)]
    ring += [(cx + r * math.sin(t), b / 2 - r * math.cos(t)) for t in np.linspace(0, -2 * math.pi, 65)[1:-1]]
    ring += [(cx + 0.05e-6, b / 2 - r), (cx + 0.05e-6, 0.0), (a, 0.0), (a, b), (0.0, b)]
    board = plane_pair_board(a=a, b=b, d=0.2e-3)
    board = dataclasses.replace(board, zones=[board.zones[0], Zone("GND", "In1.Cu", [ring])])
    (cav,), _ = find_cavities(board, "VDD", "GND")
    (part,) = cav.poly.geoms
    assert len(part.interiors) == 1 and Point(cx, b / 2).distance(part.exterior) > 2 * r
    assert cav.area == pytest.approx(a * b - math.pi * r * r, rel=1e-4)


def _square(x, y, h):
    return [(x - h, y - h), (x + h, y - h), (x + h, y + h), (x - h, y + h)]


def test_teardrop_is_no_reference_plane():
    # a GND teardrop on In2, between the rail on In3 and the real GND plane on In1, must not stand in for that plane
    b = plane_pair_board(a=0.05, b=0.04, d=0.6e-3, layers=6, rail_layer="In3.Cu", ref_layer="In1.Cu")
    tear = Zone("GND", "In2.Cu", [_square(0.02, 0.02, 0.5e-3)], teardrops=frozenset({0}))
    (cav,), _ = find_cavities(dataclasses.replace(b, zones=[*b.zones, tear]), "VDD", "GND")
    assert (cav.ref_layer, cav.rail_layer) == ("In1.Cu", "In3.Cu")
    assert cav.area == pytest.approx(0.05 * 0.04)
    assert plane_layers(dataclasses.replace(b, zones=[*b.zones, tear]), "VDD", "GND") == ("In3.Cu", "In1.Cu")


def test_rail_of_teardrops_alone_has_no_plane():
    b = plane_pair_board(a=0.05, b=0.04, d=0.2e-3)
    gnd = [z for z in b.zones if z.net == "GND"]
    far = Zone("VDD", "In2.Cu", [_square(0.005, 0.005, 0.5e-3), _square(0.045, 0.035, 0.5e-3)], teardrops=frozenset({0, 1}))
    b = dataclasses.replace(b, zones=[*gnd, far])
    assert find_plane_zone(b, "VDD") is None and plane_layers(b, "VDD", "GND") is None
    cs, notes = find_cavities(b, "VDD", "GND")
    assert cs == [] and any("no plane pair" in n for n in notes)


def test_teardrop_joined_to_a_pour_stays_part_of_it():
    b = plane_pair_board(a=0.05, b=0.04, d=0.2e-3)
    small = _square(0.02, 0.02, 2e-3)
    zones = [z for z in b.zones if z.net == "GND"]
    zones.append(Zone("VDD", "In2.Cu", [small, _square(0.022, 0.02, 0.5e-3), _square(0.04, 0.02, 0.5e-3)],
                      teardrops=frozenset({1, 2})))
    (cav,), _ = find_cavities(dataclasses.replace(b, zones=zones), "VDD", "GND")
    assert cav.area == pytest.approx(16e-6 + 0.5e-6, rel=1e-6)  # the far one is left out
