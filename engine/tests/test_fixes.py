"""Fix suggestions: where the new copper goes, what it must keep clear of, and that its effect is solved, not guessed."""
import math

import pytest
from shapely.geometry import Point, Polygon

from cases import board_with, two_layer_stackup

from emsolver.dc.network import Rail, Terminal
from emsolver.dc.run import run_dc
from emsolver.fixes import CLEARANCE, Solved, count_over, suggest, together, with_fixes
from emsolver.geometry import net_copper
from emsolver.model import Pad, Track, Via, Zone

T = 35e-6
MM = 1e-3
BOTH = ("F.Cu", "B.Cu")


def rect(x0, y0, x1, y1):
    return [(x0 * MM, y0 * MM), (x1 * MM, y0 * MM), (x1 * MM, y1 * MM), (x0 * MM, y1 * MM)]


def pad(ref, x, y, layer, w=1.0, net="V"):
    return Pad(ref, "1", net, (layer,), "rect", (x * MM, y * MM), (0.4 * MM, w * MM), 0.0)


def via(x, y, net="V"):
    return Via(net, (x * MM, y * MM), 0.6 * MM, 0.3 * MM, BOTH)


def solve(board, amps, net="V"):
    rail = Rail(net, Terminal("J1", voltage=5.0), [Terminal("U1", current=amps)])
    return Solved(net, rail, run_dc(board, rail).solution)


def one_via(extra_zones=(), extra=(), tracks=()):
    """J1 on the front, U1 on the back, 10 mm pours on both sides joined by one via in the middle."""
    zones = [Zone("V", "F.Cu", [rect(0, -5, 11, 5)]), Zone("V", "B.Cu", [rect(9, -5, 20, 5)]), *extra_zones]
    return board_with(pads=[pad("J1", 0.5, 0, "F.Cu", 9), pad("U1", 19.5, 0, "B.Cu", 9)], vias=[via(10, 0), *extra],
                      zones=zones, tracks=tracks, stackup=two_layer_stackup(T, T))


def neck(extra_zones=(), tracks=()):
    """Two 8 mm pours joined by a 0.8 mm neck, 3 mm long."""
    zones = [Zone("V", "F.Cu", [rect(-0.1, -4, 8, 4), rect(7.9, -0.4, 11.1, 0.4), rect(11, -4, 19.1, 4)]), *extra_zones]
    return board_with(pads=[pad("J1", 0, 0, "F.Cu", 8), pad("U1", 19, 0, "F.Cu", 8)], zones=zones, tracks=tracks,
                      stackup=two_layer_stackup(T, T))


def gap(v, w):
    return math.dist(v.center, w.center) - (v.diameter + w.diameter) / 2


def test_an_overloaded_via_gets_neighbours_and_the_effect_is_what_a_run_on_the_changed_board_says():
    b = one_via()
    s = solve(b, 4.0)
    fixes, left = suggest(b, [s], "GND")
    f = fixes[0]
    assert (f.kind, f.layers, left) == ("vias", BOTH, 0)
    assert f.share_before > 1 >= f.share_after and f.drop_after < f.drop_before
    every = [*b.vias, *f.vias]
    assert all(gap(v, w) >= CLEARANCE - 1e-9 for i, v in enumerate(every) for w in every[:i])
    changed = with_fixes(b, [f])
    assert solve(changed, 4.0).sol.max_drop == pytest.approx(f.drop_after, rel=1e-3)
    assert count_over(changed, solve(changed, 4.0).sol) == 0
    assert len(b.vias) == 1  # the board itself is not touched


def test_a_new_via_keeps_clear_of_other_nets_and_passes_through_their_pours():
    tracks = [Track("B.Cu", "SIG", (10.0 * MM, -5 * MM), (10.0 * MM, -0.9 * MM), 0.2 * MM)]
    b = one_via(extra=[via(11, 0, "GND")], tracks=tracks)
    f = suggest(b, [solve(b, 4.0)], "GND")[0][0]
    track = Polygon(rect(9.9, -5, 10.1, -0.9))
    assert f.vias
    for v in f.vias:
        assert gap(v, b.vias[1]) >= CLEARANCE - 1e-9
        assert Point(v.center).distance(track) >= v.diameter / 2 + CLEARANCE - 1e-6


@pytest.mark.parametrize("net", ["SIG", "GND"])
def test_a_new_via_keeps_clear_of_a_teardrop(net):
    """A teardrop is the end of a trace: no refill cuts it back around a new via, so the two would be shorted."""
    free = suggest(one_via(), [solve(one_via(), 4.0)], "GND")[0][0].vias[0].center
    x, y = (c / MM for c in free)
    tear = Zone(net, "B.Cu", [rect(x - 0.2, y - 0.2, x + 0.2, y + 0.2)], teardrops=frozenset({0}))
    b = one_via(extra_zones=[tear])
    f = suggest(b, [solve(b, 4.0)], "GND")[0][0]
    assert f.vias
    assert all(Point(v.center).distance(Polygon(tear.filled[0])) >= v.diameter / 2 + CLEARANCE - 1e-6 for v in f.vias)


def test_a_via_with_no_copper_beside_it_gets_a_strip_of_it():
    # on the front only a 0.6 mm track reaches the via
    b = board_with(pads=[pad("J1", 0.5, 0, "F.Cu", 0.6), pad("U1", 19.5, 0, "B.Cu", 9)], vias=[via(10, 0)],
                   tracks=[Track("F.Cu", "V", (0.5 * MM, 0.0), (10 * MM, 0.0), 0.6 * MM)],
                   zones=[Zone("V", "B.Cu", [rect(9, -5, 20, 5)])], stackup=two_layer_stackup(T, T))
    f = next(x for x in suggest(b, [solve(b, 2.5)], "GND")[0] if x.kind == "vias")
    assert f.copper and f.share_after < f.share_before
    for cu in net_copper(with_fixes(b, [f]), "V").values():
        assert len(cu.geoms) == 1  # joined to what was there, not an island
        assert all(cu.contains(Point(v.center).buffer(0.29 * MM)) for v in f.vias)


def test_a_neck_gets_the_width_its_current_needs():
    b = neck()
    f = suggest(b, [solve(b, 3.0)], "GND")[0][0]
    assert (f.kind, f.layers, f.partial) == ("copper", ("F.Cu",), False)
    assert f.width[0] == pytest.approx(0.8 * MM, rel=0.12)
    assert f.share_before > 1 >= f.share_after and f.drop_after < f.drop_before


def test_only_the_ground_pour_gives_way_to_new_copper():
    def beside(net):
        pour = Zone(net, "F.Cu", [rect(8.3, 0.6, 10.7, 4), rect(8.3, -4, 10.7, -0.6)])
        b = neck([pour])
        return suggest(b, [solve(b, 3.0)], "GND")[0][0], pour
    ground, _ = beside("GND")
    assert ground.fits and ground.takes_from == ("GND",)
    other, pour = beside("SW")
    assert other.takes_from == ()
    for g in other.copper.values():
        assert all(g.distance(Polygon(r)) >= CLEARANCE - 1e-6 for r in pour.filled)
    assert not other.fits or other.share_after >= ground.share_after


def test_no_room_is_said_and_nothing_is_calculated():
    walls = [Track("F.Cu", "SIG", (7 * MM, y * MM), (12 * MM, y * MM), 0.2 * MM) for y in (0.72, -0.72)]
    zones = [Zone("V", "F.Cu", [rect(-0.1, -0.4, 19.1, 0.4)])]
    b = board_with(pads=[pad("J1", 0, 0, "F.Cu", 0.8), pad("U1", 19, 0, "F.Cu", 0.8)], zones=zones, stackup=two_layer_stackup(T, T),
                   tracks=[Track("F.Cu", "SIG", (-1 * MM, y * MM), (20 * MM, y * MM), 0.2 * MM) for y in (0.72, -0.72)] + walls)
    f = suggest(b, [solve(b, 3.0)], "GND")[0][0]
    assert not f.fits and f.drop_after is None and not f.copper


def test_nothing_over_a_limit_nothing_to_suggest():
    b = neck()
    assert suggest(b, [solve(b, 0.5)], "GND") == ([], 0)


def test_fixes_taken_together_never_put_two_holes_in_one_place():
    b = one_via()
    f = suggest(b, [solve(b, 4.0)], "GND")[0][0]
    a, c = together([f, f])
    assert len(a.vias) == len(f.vias) and c.vias == []
