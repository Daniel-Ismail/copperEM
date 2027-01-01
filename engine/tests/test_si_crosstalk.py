"""Which neighbours are found, and what a trace radiates (si/crosstalk.py, si/emission.py). Values: validation/test_si_crosstalk.py."""

import math
from dataclasses import replace

import pytest
from si_boards import board, pad, planes, track, zone

from emsolver.model import Zone
from emsolver.si.crosstalk import crosstalk
from emsolver.si.emission import LIMITS, antenna, emission, harmonics
from emsolver.si.run import read_copper, run_si
from emsolver.si.spec import SiError
from emsolver.si.trace import question

PADS = [pad("U1", 0, 0), pad("U2", 20, 0)]


def solve(b, net="A", skew=None):
    q = question(b, net, None)
    copper = []
    res = run_si(b, q.spec, copper=lambda refs: copper.append(read_copper(b, refs, q.spec)) or copper[0])
    nets = q.target.members()[0]
    return crosstalk(b, res, nets, *copper[0]), antenna(b, res, nets, copper[0][0], skew)


def near(tracks, net="A", **kw):
    return {x.nets: x for x in solve(board(PADS, tracks, **kw), net)[0].neighbours}


def test_the_nearer_neighbour_first_and_a_far_one_not_at_all():
    x, _ = solve(board(PADS, [track(0, 0, 20, 0), track(0, 0.3, 20, 0.3, net="B"), track(0, -0.5, 20, -0.5, net="C"),
                              track(0, 2, 20, 2, net="D")]))
    b, c = x.neighbours
    assert (b.nets, c.nets) == (("B",), ("C",)) and b.near > 2 * c.near > 0
    assert b.gap == pytest.approx(0.15e-3, abs=1e-6) and b.length == pytest.approx(19.5e-3, abs=0.3e-3) and b.layers == ["F.Cu"]
    assert not x.left_out and not x.rough


def test_a_slow_edge_couples_less_and_half_the_length_half_as_much():
    long = near([track(0, 0, 20, 0), track(0, 0.3, 20, 0.3, net="B")])["B",]
    half = near([track(0, 0, 20, 0), track(0, 0.3, 10, 0.3, net="B")])["B",]
    assert half.near == pytest.approx(long.near, rel=0.02) and half.length == pytest.approx(long.length / 2, rel=0.05)
    assert long.near_at(None) == long.near_at(1e-12) == long.near
    assert long.near_at(2 * long.full_rise) == pytest.approx(long.near / 2)
    assert half.near_at(1e-9) == pytest.approx(long.near_at(1e-9) / 2, rel=0.05)
    assert half.far_at(1e-9) == pytest.approx(long.far_at(1e-9) / 2, rel=0.05)


def test_grounded_copper_between_them_lowers_it():
    tracks = [track(0, 0, 20, 0), track(0, 0.6, 20, 0.6, net="B")]
    guard = zone("GND", "F.Cu", (-5, 0.175, 30, 0.425))
    assert near(tracks, zones=[*planes(), guard])["B",].near < 0.5 * near(tracks)["B",].near


def test_a_trace_on_the_next_layer_counts_only_without_a_plane_between():
    tracks = [track(0, 0, 20, 0), track(0, 0.05, 20, 0.05, net="B", layer="In1.Cu")]
    assert near(tracks, zones=planes(("In2.Cu",)))["B",].layers == ["In1.Cu"]
    tracks = [track(0, 0, 20, 0), track(0, 0, 20, 0, net="B", layer="In2.Cu")]
    assert not near(tracks, zones=planes(("In1.Cu",)))


def test_a_crossing_does_not_count_and_a_slanted_neighbour_does():
    assert not near([track(0, 0, 20, 0), track(10, -5, 10, 5, net="B", layer="In1.Cu")], zones=planes(("In2.Cu",)))
    slanted = near([track(0, 0, 20, 0), track(0, 0.3, 20, 2.3, net="B")])["B",]
    straight = near([track(0, 0, 20, 0), track(0, 0.3, 20, 0.3, net="B")])["B",]
    assert 0 < slanted.length < straight.length and slanted.near_area < straight.near_area / 2


def pair(y, name, gap=0.3):
    return [track(0, y, 20, y, net=name + "_P"), track(0, y + gap, 20, y + gap, net=name + "_N")]


PAIR_PADS = [pad(u, x, y, net=n, number=k) for u, x in (("U1", 0), ("U2", 20)) for y, n, k in ((0, "D_P", "1"), (0.3, "D_N", "2"))]


def test_pairs_cancel_part_of_it_on_both_sides():
    def worst(pads, tracks, net):
        return solve(board(pads, tracks), net)[0].neighbours
    b = track(0, 0.7, 20, 0.7, net="B")
    one, = worst(PAIR_PADS, [*pair(0, "D"), b], "D_P")
    # beside the far half, seen from either half alike
    other, = worst(PAIR_PADS, [*pair(0, "D"), b], "D_N")
    assert one.near == pytest.approx(other.near) and one.gap == pytest.approx(0.25e-3, abs=2e-6)
    alone, = worst(PADS, [track(0, 0.3, 20, 0.3), track(0, 0, 0, 0.3), b], "A")
    assert 0 < one.near < alone.near
    both, = worst(PAIR_PADS, [*pair(0, "D"), *pair(0.7, "E")], "D_P")
    assert both.nets == ("E_P", "E_N") and both.near < one.near


def test_over_a_hole_it_is_left_out_and_said():
    x, _ = solve(board(PADS, [track(0, 0, 20, 0), track(0, 0.3, 20, 0.3, net="B")],
                       zones=[zone("GND", "In1.Cu", (-10, -20, 9, 20), (11, -20, 40, 20))]))
    assert x.left_out == pytest.approx(2e-3, abs=1e-5) and x.neighbours[0].length == pytest.approx(17.5e-3, abs=0.3e-3)


# ---- emission ----------------------------------------------------------------------------------------------------------

SIDE = (-10, -20, 40, 20)


def with_hole(x0, y0, x1, y1):
    """A plane with one rectangular hole, as KiCad stores it: joined to the outline by a cut."""
    a, b, c, d = SIDE
    ring = [(a, b), (x0, b), (x0, y0), (x0, y1), (x1, y1), (x1, y0), (x0, y0), (x0, b), (c, b), (c, d), (a, d)]
    return Zone("GND", "In1.Cu", [[(x * 1e-3, y * 1e-3) for x, y in ring]])


def outlined(zones):
    b = board(PADS, [track(0, 0, 20, 0)], zones=zones)
    return replace(b, outline=[(x * 1e-3, y * 1e-3) for x, y in ((-10, -20), (40, -20), (40, 20), (-10, 20))])


def test_the_loop_is_length_times_height_and_a_plane_on_both_sides_shields_it():
    _, a = solve(board(PADS, [track(0, 0, 20, 0)]))
    assert a.exposed == pytest.approx(19.5e-3, abs=0.3e-3) and a.area == pytest.approx(a.exposed * 0.1e-3) and not a.shielded
    inner = [pad("U1", 0, 0, layers=("In1.Cu",)), pad("U2", 20, 0, layers=("In1.Cu",))]
    _, a = solve(board(inner, [track(0, 0, 20, 0, layer="In1.Cu")], zones=planes(("F.Cu", "In2.Cu"))))
    assert not a.exposed and a.shielded > 19e-3 and max(x.field for x in emission(a, 3.3, 1e-9, 1e8)) == -math.inf


def test_a_narrow_strip_of_ground_over_the_trace_is_no_shield():
    inner = [pad("U1", 0, 0, layers=("In1.Cu",)), pad("U2", 20, 0, layers=("In1.Cu",))]
    strip = zone("GND", "F.Cu", (-5, -0.1, 30, 0.1))
    _, a = solve(board(inner, [track(0, 0, 20, 0, layer="In1.Cu")], zones=[strip, *planes(("In2.Cu",))]))
    assert not a.shielded and a.exposed > 19e-3


def test_the_detour_is_the_shorter_way_around_the_hole():
    _, a = solve(outlined([with_hole(9, -3, 11, 7)]))
    d, = a.detours
    assert d.area == pytest.approx(2e-3 * 3e-3, rel=0.01) and a.closed
    _, whole = solve(outlined([zone("GND", "In1.Cu", SIDE)]))
    worst = lambda x: max(lv.over for lv in emission(x, 3.3, 1e-9, 25e6))  # noqa: E731
    assert worst(a) > worst(whole) + 3 and emission(a, 3.3, 1e-9, 25e6)[3].detour_share > 0.5


def test_a_plane_cut_in_two_gives_no_number():
    for z in ([zone("GND", "In1.Cu", (-10, -20, 9, 20), (11, -20, 40, 20))],
              [zone("GND", "In1.Cu", (-10, -20, 9, 20)), zone("+3V3", "In1.Cu", (11, -20, 40, 20))]):
        _, a = solve(outlined(z))
        assert not a.closed and a.detours[0].why and emission(a, 3.3, 1e-9, 1e8) == []


def test_a_pair_radiates_less_than_one_trace_and_more_with_skew():
    b = board(PAIR_PADS, pair(0, "D"))
    _, one = solve(board(PADS, [track(0, 0, 20, 0)]))
    (_, p), (_, late) = solve(b, "D_P"), solve(b, "D_P", 20e-12)
    top = lambda x: max(lv.field for lv in emission(x, 1.0, 1e-9, 1e8))  # noqa: E731
    assert p.pitch == pytest.approx(0.3e-3, rel=0.01) and top(p) < top(one) - 20 and top(p) + 6 < top(late) < top(one)


def test_the_limits_apply_at_the_harmonics():
    _, a = solve(board(PADS, [track(0, 0, 20, 0)]))
    got = {round(x.f / 1e6): x for x in emission(a, 3.3, 1e-9, 1e8)}
    assert min(got) == 100 and max(got) == 6000 and len(got) == 60
    assert [(got[f].limit, got[f].distance) for f in (200, 300, 1000, 1100, 3100)] == [(30, 10), (37, 10), (37, 10), (50, 3), (54, 3)]
    double = emission(a, 6.6, 1e-9, 1e8)[0]
    assert double.field - got[100].field == pytest.approx(20 * math.log10(2))
    assert max(x.field for x in emission(a, 3.3, 3e-9, 1e8) if x.f > 5e8) < max(x.field for x in got.values() if x.f > 5e8)


def test_many_harmonics_are_thinned_and_keep_the_steps_of_the_limit():
    m = harmonics(1e5)
    assert len(m) <= 410 and m[0] == 300 and m[-1] == 60000 and {2300, 10000, 30000} <= set(m.tolist())
    assert list(harmonics(5e9)) == [1] and len(harmonics(7e9)) == 0 and LIMITS[0][0] == 30e6


@pytest.mark.parametrize("v, why", [((0, 1e-9, 1e8), "voltage"), ((1, math.nan, 1e8), "rise time"), ((1, 1e-9, -1), "frequency"),
                                    ((1, 6e-9, 1e8), "half a period")])
def test_what_makes_no_sense_is_refused(v, why):
    _, a = solve(board(PADS, [track(0, 0, 20, 0)]))
    with pytest.raises(SiError, match=why):
        emission(a, *v)
