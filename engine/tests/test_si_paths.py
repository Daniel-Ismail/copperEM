"""Paths worked out by hand on small boards."""

import math

import pytest
from cases import board_with, two_layer_stackup
from emsolver.model import Arc, Footprint, Pad, Track, Via
from emsolver.si.paths import net_graph

MM = 1e-3


def pad(ref, x, y, net="A", layers=("F.Cu",), size=0.6, number="1", **kw):
    return Pad(ref, number, net, layers, "rect", (x * MM, y * MM), (size * MM, size * MM), 0.0, **kw)


def track(x0, y0, x1, y1, net="A", layer="F.Cu", w=0.2):
    return Track(layer, net, (x0 * MM, y0 * MM), (x1 * MM, y1 * MM), w * MM)


def via(x, y, net="A"):
    return Via(net, (x * MM, y * MM), 0.6 * MM, 0.3 * MM, ("F.Cu", "B.Cu"))


def path(board, a, b, nets=("A",), series=()):
    g = net_graph(board, list(nets), tuple(series))
    at = {p.ref: i for i, p in enumerate(g.pads)}
    return g.path(at[a], at[b], board.stackup)


def test_two_tracks_and_a_corner():
    p = path(board_with(pads=[pad("U1", 0, 0), pad("U2", 10, 5)], tracks=[track(0, 0, 10, 0), track(10, 0, 10, 5)]), "U1", "U2")
    assert p.length == pytest.approx(15 * MM)
    assert not p.stubs


def test_steps_run_from_start_to_end_whatever_way_the_tracks_were_drawn():
    p = path(board_with(pads=[pad("U1", 0, 0), pad("U2", 10, 5)], tracks=[track(10, 5, 10, 0), track(0, 0, 10, 0)]), "U1", "U2")
    pts = [q for s in p.steps for q in s.pts]
    assert pts[0] == (0, 0) and pts[-1] == (10 * MM, 5 * MM)
    assert all(math.dist(a.pts[-1], b.pts[0]) < 1e-9 for a, b in zip(p.steps, p.steps[1:]))


def test_an_arc():
    r = 5
    arc = Arc("F.Cu", "A", (0, 0), (r * (1 - math.cos(math.pi / 4)) * MM, r * math.sin(math.pi / 4) * MM), (r * MM, r * MM), 0.2 * MM)
    p = path(board_with(pads=[pad("U1", 0, 0), pad("U2", 5, 5)], arcs=[arc]), "U1", "U2")
    assert p.length == pytest.approx(math.pi / 2 * r * MM, rel=1e-4)


def test_a_via_adds_its_barrel():
    b = board_with(pads=[pad("U1", 0, 0), pad("U2", 10, 0, layers=("B.Cu",))], vias=[via(5, 0)],
                   tracks=[track(0, 0, 5, 0), track(5, 0, 10, 0, layer="B.Cu")])
    p = path(b, "U1", "U2")
    assert p.length == pytest.approx(10 * MM + b.stackup.z_center("F.Cu", "B.Cu"))
    assert [s.kind for s in p.steps if s.kind != "pad"] == ["track", "via", "track"]
    assert not p.stubs


def test_a_via_that_goes_on_past_the_signal_is_a_stub():
    from emsolver.model import CopperLayer, Dielectric, Stackup

    st = Stackup([CopperLayer(n, i, 35e-6) for i, n in enumerate(("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"))],
                 [Dielectric(t * MM, 4.3, 0.02) for t in (0.2, 1.0, 0.2)])
    b = board_with(pads=[pad("U1", 0, 0), pad("U2", 10, 0)], vias=[via(3, 0), via(7, 0)], stackup=st,
                   tracks=[track(0, 0, 3, 0), track(3, 0, 7, 0, layer="In1.Cu"), track(7, 0, 10, 0)])
    p = path(b, "U1", "U2")
    assert p.length == pytest.approx(10 * MM + 2 * st.z_center("F.Cu", "In1.Cu"))
    assert [s.length for s in p.stubs] == pytest.approx([st.z_center("In1.Cu", "B.Cu")] * 2)


def test_a_branch_is_a_stub_and_not_length():
    """T joint in the middle of a track (KiCad leaves that track whole)."""
    b = board_with(pads=[pad("U1", 0, 0), pad("U2", 10, 0), pad("R1", 4, 3)], tracks=[track(0, 0, 10, 0), track(4, 0, 4, 3)])
    p = path(b, "U1", "U2")
    assert p.length == pytest.approx(10 * MM)
    assert [(s.length, s.end) for s in p.stubs] == [(pytest.approx(3 * MM), "R1.1")]
    assert path(b, "U1", "R1").length == pytest.approx(7 * MM)


def test_a_track_that_ends_on_the_copper_of_another_but_not_on_its_line():
    b = board_with(pads=[pad("U1", 0, 0), pad("U2", 4, 5)], tracks=[track(0, 0, 10, 0), track(4, 0.08, 4, 5)])
    assert path(b, "U1", "U2").length == pytest.approx(9 * MM)


def test_a_track_end_off_the_centre_of_pad_and_via():
    b = board_with(pads=[pad("U1", 0, 0), pad("U2", 10, 0.2, layers=("B.Cu",))], vias=[via(5, 0.1)],
                   tracks=[track(0.2, 0, 5, 0), track(5, 0, 10, 0, layer="B.Cu")])
    p = path(b, "U1", "U2")
    assert p.length == pytest.approx((0.2 + 4.8 + 0.1 + 0.1 + 5 + 0.2) * MM + b.stackup.z_center("F.Cu", "B.Cu"))


def test_a_loop_takes_the_short_way():
    b = board_with(pads=[pad("U1", 0, 0), pad("U2", 10, 0)],
                   tracks=[track(0, 0, 10, 0), track(0, 0, 0, 5), track(0, 5, 10, 5), track(10, 5, 10, 0)])
    assert path(b, "U1", "U2").length == pytest.approx(10 * MM)


def test_through_a_series_part():
    b = board_with(pads=[pad("U1", 0, 0), pad("R1", 4, 0), pad("R1", 5, 0, net="B", number="2"), pad("U2", 10, 0, net="B")],
                   tracks=[track(0, 0, 4, 0), track(5, 0, 10, 0, net="B")])
    p = path(b, "U1", "U2", ("A", "B"), ("R1",))
    assert p.length == pytest.approx(9 * MM)
    assert [s.ref for s in p.steps if s.kind == "part"] == ["R1"]


def test_not_routed_is_none():
    b = board_with(pads=[pad("U1", 0, 0), pad("U2", 10, 0)], tracks=[track(0, 0, 4, 0)])
    assert path(b, "U1", "U2") is None


def test_a_through_hole_pad_starts_on_its_parts_side():
    both = ("F.Cu", "B.Cu")
    tr = [track(0, 0, 10, 0)]
    top = board_with(pads=[pad("J1", 0, 0, layers=both, drill=0.3e-3), pad("U2", 10, 0)], tracks=tr)
    assert path(top, "J1", "U2").length == pytest.approx(10 * MM)
    under = board_with(pads=[pad("J1", 0, 0, layers=both, drill=0.3e-3), pad("U2", 10, 0)], tracks=tr,
                       footprints=[Footprint("J1", "", "", "B.Cu", (0, 0), 0.0)])
    p = path(under, "J1", "U2")
    assert p.length == pytest.approx(10 * MM + two_layer_stackup().z_center(*both))
    assert not p.stubs


def test_a_pad_a_track_only_crosses():
    b = board_with(pads=[pad("U1", 0, 0), pad("R1", 5, 0.1), pad("U2", 10, 0)], tracks=[track(0, 0, 10, 0)])
    assert path(b, "U1", "R1").length == pytest.approx(5.1 * MM)
    assert path(b, "U1", "U2").length == pytest.approx(10 * MM)
