from __future__ import annotations

import pytest
from cases import plane_pair_board, rail_only_board, six_layer_gnd_vdd_gnd, split_gnd_board

from emsolver.pdn.plane.cavities import find_cavities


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
