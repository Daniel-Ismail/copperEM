"""Cross-sections cut out of small boards whose copper is known."""

from dataclasses import replace

import numpy as np
import pytest
from cases import board_with, two_layer_stackup
from emsolver.model import Dielectric
from emsolver.si.cuts import Cutter, is_ground, reference_nets
from emsolver.si.field import solve_section
from si_boards import FULL, MM, board, four, planes, track, zone

W = 0.15 * MM


def cut(b, layer="F.Cu", at=(10, 0), partner=None, refs=("GND",), normal=(0, 1), **kw):
    c = Cutter(b, list(refs), **kw)
    i = b.stackup.index(layer)
    across = [lay[0] for lay in c.cuts(i, np.array([at]) * MM, np.array([normal], float))]
    return c, i, across, c.section(i, across, W, partner)


def z0(sec):
    return solve_section(sec[0]).single(sec[1]).z0


def test_ground_names():
    assert all(map(is_ground, ("GND", "AGND", "GNDA", "/power/PGND", "VSS", "GND_ISO", "0V")))
    assert not any(map(is_ground, ("LEGEND", "SGNDET1", "SIG", "10V", "+3V3")))


def test_reference_nets_are_ground_supplies_and_planes_but_not_a_switch_node():
    b = board([], [track(0, 0, 20, 0)], zones=[*planes(("In1.Cu",)), zone("+3V3", "In2.Cu", FULL), zone("SW1", "B.Cu", FULL)])
    assert set(reference_nets(b, {"SW1": "switching"})) == {"GND", "+3V3"}


def test_a_supply_trace_with_teardrops_is_no_reference_plane():
    b = board([], [track(0, 0, 20, 0), track(0, 2, 20, 2, net="+3V3")],
              zones=[*planes(("In1.Cu",)), replace(zone("+3V3", "F.Cu", FULL), teardrops=frozenset({0}))])
    assert set(reference_nets(b)) == {"GND"}


def test_a_solid_plane_ends_the_section():
    _, _, _, (s, own) = cut(board([], [track(0, 0, 20, 0)]))
    assert own == 0 and len(s.signals) == 1
    assert s.z[1] == pytest.approx(0.135 * MM)  # the top face of In1
    assert len(s.refs) == 1 and s.slabs == ((pytest.approx(35e-6), pytest.approx(0.135 * MM), 4.2),)


def test_an_inner_trace_between_planes_is_a_stripline():
    zones = [zone("GND", "F.Cu", FULL), zone("GND", "In2.Cu", FULL)]
    b = board([], [track(0, 0, 20, 0, layer="In1.Cu")], zones=zones, stackup=four(gaps=(0.2, 0.2, 0.2)))
    c, i, across, (s, _) = cut(b, "In1.Cu")
    assert [(r.layer, r.distance) for r in c.refs_at(i, across)] == [
        ("F.Cu", pytest.approx(0.2 * MM)), ("In2.Cu", pytest.approx(0.2 * MM))]
    assert s.z == (pytest.approx(35e-6), pytest.approx(0.47 * MM)) and not s.coats
    assert solve_section(s).single(0).eps_eff == pytest.approx(4.2, rel=1e-6)  # all of it one dielectric


def test_a_slot_under_the_trace_falls_through_to_the_next_plane():
    slot = [zone("GND", "In1.Cu", (-10, -20, 40, -0.5), (-10, 0.5, 40, 20)), zone("GND", "In2.Cu", FULL)]
    whole, slotted = board([], [track(0, 0, 20, 0)]), board([], [track(0, 0, 20, 0)], zones=slot)
    c, i, across, s = cut(slotted)
    assert [r.layer for r in c.refs_at(i, across)] == ["In2.Cu"]
    assert z0(s) > 1.5 * z0(cut(whole)[3])


def test_a_far_slot_hardly_matters():
    slot = [zone("GND", "In1.Cu", (-10, -20, 40, 1.0), (-10, 2.0, 40, 20)), zone("GND", "In2.Cu", FULL)]
    whole, slotted = board([], [track(0, 0, 20, 0)]), board([], [track(0, 0, 20, 0)], zones=slot)
    assert z0(cut(slotted)[3]) == pytest.approx(z0(cut(whole)[3]), rel=2e-3)


def test_a_ground_pour_beside_the_trace_lowers_its_impedance():
    pour = [*planes(), zone("GND", "F.Cu", (-10, 0.175, 40, 5), (-10, -5, 40, -0.175))]  # 0.1 mm to each edge
    s = cut(board([], [track(0, 0, 20, 0)], zones=pour))[3]
    edges = sorted(r.x0 for r in s[0].refs if r.z0 == 0 and r.x0 > 0)
    assert edges[0] == pytest.approx(0.175 * MM, abs=3e-6)
    assert z0(s) < 0.97 * z0(cut(board([], [track(0, 0, 20, 0)]))[3])


def test_mirrored_cuts_are_one_section():
    a = [*planes(), zone("GND", "F.Cu", (-10, 0.2, 40, 5))]
    b = [*planes(), zone("GND", "F.Cu", (-10, -5, 40, -0.2))]
    s, t = cut(board([], [track(0, 0, 20, 0)], zones=a))[3], cut(board([], [track(0, 0, 20, 0)], zones=b))[3]
    assert s[0] == t[0] and hash(s[0]) == hash(t[0])


def test_each_half_of_an_unequal_pair_finds_itself():
    """0.15 mm trace with a 0.3 mm partner above or below it: `own` is the narrow, higher-impedance one in both."""
    for off in (0.4 * MM, -0.4 * MM):
        s, own = cut(board([], [track(0, 0, 20, 0)]), partner=(off, 0.3 * MM))[3]
        assert s.signals[own].x1 - s.signals[own].x0 == pytest.approx(W)


def test_the_bottom_layer_reads_like_the_top_one():
    st = four(mask=True)
    top = cut(board([], [track(0, 0, 20, 0)], stackup=st))[3]
    bottom = cut(board([], [track(0, 0, 20, 0, layer="B.Cu")], stackup=st), "B.Cu")[3]
    assert len(top[0].coats) == len(bottom[0].coats) == 1
    assert z0(bottom) == pytest.approx(z0(top), rel=1e-3)


def test_mask_lowers_the_impedance_and_its_constant_can_be_set():
    bare = z0(cut(board([], [track(0, 0, 20, 0)]))[3])
    b = board([], [track(0, 0, 20, 0)], stackup=four(mask=True))
    coated, heavy = z0(cut(b)[3]), z0(cut(b, mask_eps=5.0)[3])
    assert heavy < coated < bare and coated > 0.95 * bare


def test_inner_copper_sits_in_the_prepreg():
    st = four()
    st.dielectrics[0] = Dielectric(0.1 * MM, 3.8, 0.02, kind="prepreg")
    s = cut(board([], [track(0, 0, 20, 0, layer="In1.Cu")], zones=[zone("GND", "In2.Cu", FULL)], stackup=st), "In1.Cu")[3][0]
    beside = next(e for a, b, e in s.slabs if a == pytest.approx(0.135 * MM) and b == pytest.approx(0.17 * MM))
    assert beside == 3.8


def test_two_layers_without_a_plane_have_nothing_to_solve():
    b = board_with(tracks=[track(0, 0, 20, 0)], nets=["A", "GND"], stackup=two_layer_stackup())
    c, i, across, (s, _) = cut(b)
    assert c.refs_at(i, across) == [] and s.refs == ()
