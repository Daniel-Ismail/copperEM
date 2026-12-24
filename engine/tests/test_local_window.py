"""The window problem of the local field solve (pdn/plane/local/window.py; design 2026-12-23-plate-field-solve §5) and
the set of ports it corrects (paths.local_ports, §7 and §10).

The boards are the FastHenry path decks (tools/fasthenry/make_cases.py) as validated.path_board builds them, or copies
of their geometry with one entry changed. Coordinates in mm below, metres in the boards.
"""

from __future__ import annotations

import copy
import json
import math
from dataclasses import replace

import pytest
from emsolver.constants import PLATING_DEFAULT_M
from emsolver.geometry import copper, pad_polygon
from emsolver.pdn import mounting
from emsolver.pdn.plane import paths
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.local import LOCAL_SOURCES, window
from emsolver.pdn.plane.ports import find_ports
from emsolver.pdn.plane.validated import _path_ports, path_board
from emsolver.project import RailSpec
from shapely.geometry import LineString, Point, Polygon, box

MM = 1e-3
NETS = ("VDD", "GND")
CASES = {c["geometry"]["name"]: c for c in mounting.load_cases()["path_cases"]}


def _case(name: str, **change) -> dict:
    """A copy of the path case `name` with entries of its geometry replaced."""
    case = copy.deepcopy(CASES[name])
    case["geometry"].update(change)
    return case


def _deck(case: dict):
    """(board, spec, cavities, ports, islands) of a path case as the plane run classifies its ports: _path_ports'
    (the case's ports, connection "path" on an island), then find_reliefs (Port.relief)."""
    board, spec, cavs, every, _, islands = _path_ports(case)
    ports, _ = paths.find_reliefs(board, spec, cavs, every[:len(case["geometry"]["ports"])], islands)
    return board, spec, cavs, ports, islands


def _window(case: dict, body: bool = True, **kw):
    """(board, cavities, window board, WindowSpec) of the case's first port."""
    board, spec, cavs, ports, islands = _deck(case)
    wboard, wspec = window.window_board(board, spec, cavs, ports[0], body, islands=islands, **kw)
    return board, cavs, wboard, wspec


P4 = CASES["path_plate_pad_p4"]
P4_GEO = P4["geometry"]


def _zero_ohm(other: str) -> dict:
    """p4's copper with C1 replaced by R1, a 0R link with no via: its pad 1 on the F.Cu VDD plate, its pad 2 of net
    `other` where C1's GND pad was (VDD: on the plate too, p4's holes left out; SW: in p4's hole there), its port
    across pad 1 and the In1 plate under it (the VRM's)."""
    return _case("path_plate_pad_p4", pads=[["R1", "1", "VDD", "F.Cu", -5, 0, 1.0, 1.0],
                                            ["R1", "2", other, "F.Cu", -1, 0, 1.0, 1.0]],
                 vias=[], ports=[["R1", ["pad", "R1", "1"], ["under", "In1.Cu"]]], roles={"vrm": "R1"},
                 holes=P4_GEO["holes"] if other == "SW" else [])


def test_constants_are_the_plans():
    assert (window.R_RET_M, window.MARGIN_MIN_M, window.MARGIN_PER_D) == (3e-3, 2e-3, 10.0)
    assert (window.RING_PITCH_M, window.RING_DRILL_M) == (0.5e-3, 0.3e-3)
    assert LOCAL_SOURCES == ("__init__.py", "window.py", "kernels.py", "krylov.py", "peec.py", "correct.py")


def test_window_of_the_p4_deck():
    """path_plate_pad_p4: C1's VDD pad lies on the F.Cu VDD plate 4 mm from its GND pad, whose two vias enter the In1
    GND plate. W is the box of both pads of the two-pad part (its GND vias lie in its GND pad) grown by
    max(2 mm, 10 d) = 2 mm (d = 0.2 mm, the F.Cu/In1 cavity its vias enter), inside the 20 x 10 mm outline."""
    board, _, wboard, w = _window(P4)
    assert w.port == "C1" and w.kind == "two_pad"
    assert w.bbox == pytest.approx((-7.5e-3, -2.5e-3, 1.5e-3, 2.5e-3), abs=1e-9)
    assert w.layers == ("F.Cu", "In1.Cu")
    assert (w.plus, w.minus) == (("C1:1",), ("C1:2",))
    assert w.body[0] == pytest.approx((-5e-3, 0.0)) and w.body[1] == pytest.approx((-1e-3, 0.0))
    assert w.body[2] == pytest.approx(1e-3)
    assert w.d_max == pytest.approx(0.2e-3) and w.margin == 2e-3 and w.r_ret == window.R_RET_M
    assert w.mount == "F.Cu"
    gnd = [v for v in board.vias if v.net == "GND"]
    assert len(gnd) == 2 and all(v in wboard.vias for v in gnd)
    assert [p.ref for p in wboard.pads] == ["C1", "C1"]
    assert wboard.outline == [(-7.5e-3, -2.5e-3), (1.5e-3, -2.5e-3), (1.5e-3, 2.5e-3), (-7.5e-3, 2.5e-3)]


def test_window_without_body_is_multi_pin():
    """The same two-pad part without its body (a validation deck's ideal-strap convention): the port is across its
    two pads, open-gap, as any other part's."""
    _, _, _, w = _window(P4, body=False)
    assert (w.kind, w.body, w.plus, w.minus) == ("multi_pin", None, ("C1:1",), ("C1:2",))


def test_window_refuses_what_it_cannot_draw():
    """A body needs a two-pad part; a port with no pad on its plate (not in local_ports) has no window."""
    third = _case("path_plate_pad_p4", pads=[*P4_GEO["pads"], ["C1", "3", "SW", "F.Cu", -5, 1.5, 1.0, 1.0]],
                  holes=[*P4_GEO["holes"], ["F.Cu", -5.62, 0.88, -4.38, 2.12]])
    with pytest.raises(ValueError, match="two-pad"):
        _window(third, body=True)
    board, spec, cavs, ports, islands = _deck(CASES["path_strip_w0.2_h0.1"])
    with pytest.raises(ValueError, match="on its plate"):
        window.window_board(board, spec, cavs, ports[0], False, islands=islands)


@pytest.mark.parametrize("other", ["SW", "VDD"])
def test_window_refuses_a_part_without_both_nets(other):
    """A port whose window holds no pad of spec.net or none of spec.ref_net has no window problem (ruling R1.2): the
    0R link of test_local_ports (_zero_ohm), its pad 1 on the F.Cu VDD plate and no GND pad. window_board and
    whole_board both refuse it, naming the part and the missing net."""
    board, spec, cavs, ports, islands = _deck(_zero_ohm(other))
    with pytest.raises(ValueError) as got:
        window.window_board(board, spec, cavs, ports[0], False, islands=islands)
    assert str(got.value) == "R1: the window holds no GND pad"
    with pytest.raises(ValueError) as got:
        window.whole_board(board, spec, cavs, ports[0], False, ())
    assert str(got.value) == "R1: the window holds no GND pad"


def _ring_rules(w) -> None:
    """Every short lies in its clipped cavity's poly, inset by its barrel radius from W's edge."""
    cav = {c.index: c for c in w.cavities}
    edge = box(*w.bbox).exterior
    for s in w.shorts:
        assert s.r == pytest.approx(window.RING_DRILL_M / 2 + PLATING_DEFAULT_M)
        assert cav[s.cavity].poly.contains(Point(s.xy))
        assert edge.distance(Point(s.xy)) == pytest.approx(s.r)


def test_window_ring():
    """The closure: a ring of shorts on the F.Cu/In1 cavity along W's edge, each inset by its radius, at most
    RING_PITCH_M from the next along the perimeter (round the corner from the last to the first). A 1 mm slot cut in
    the F.Cu plate across W's top edge at x = -3 mm leaves no plate pair there: no short's barrel meets it, and the
    ring goes on either side of it."""
    _, _, _, w = _window(P4)
    assert w.shorts and {s.cavity for s in w.shorts} == {0}
    _ring_rules(w)
    ring = list(w.shorts)
    for a, b in zip(ring, ring[1:] + ring[:1]):
        assert math.dist(a.xy, b.xy) <= window.RING_PITCH_M + 1e-12

    slot = ["F.Cu", -3.5, -3.5, -2.5, -1.5]
    _, _, _, cut = _window(_case("path_plate_pad_p4", holes=[*P4_GEO["holes"], slot]))
    assert cut.bbox == pytest.approx(w.bbox, abs=1e-9)
    _ring_rules(cut)
    hole = box(*(v * MM for v in slot[1:]))
    assert all(hole.distance(Point(s.xy)) >= s.r - 1e-12 for s in cut.shorts)
    top = [s.xy[0] for s in cut.shorts if s.xy[1] == pytest.approx(-2.5e-3 + s.r)]
    assert min(top) < -3.5e-3 and max(top) > -2.5e-3
    assert len(cut.shorts) < len(w.shorts)


def test_window_margin_follows_d():
    """The margin is max(MARGIN_MIN_M, MARGIN_PER_D d): path_plate_pad_p2's copper with the F.Cu/In1 gap at 0.4 mm
    has a 4 mm margin."""
    stack = {**CASES["path_plate_pad_p2"]["geometry"]["stack"], "gaps_mm": [0.4, 0.2, 0.2]}
    _, _, _, w = _window(_case("path_plate_pad_p2", stack=stack))
    assert w.d_max == pytest.approx(0.4e-3) and w.margin == pytest.approx(4e-3)
    assert w.bbox == pytest.approx((-7.5e-3, -4.5e-3, 3.5e-3, 4.5e-3), abs=1e-9)
    _, _, _, given = _window(_case("path_plate_pad_p2", stack=stack), margin=1e-3)
    assert given.margin == 1e-3 and given.bbox == pytest.approx((-4.5e-3, -1.5e-3, 0.5e-3, 1.5e-3), abs=1e-9)


def test_window_holds_the_islands():
    """path_mixed_rail_spokes: C1 (a relief port: its VDD pad reaches the F.Cu plate only through four spokes, on a
    VDD path island) reaches the planes through its island's plate-edge entries. W holds every entry, and the spokes
    are in its F.Cu copper; with a 0.1 mm margin the entries still set W (without the islands they would not)."""
    case = CASES["path_mixed_rail_spokes"]
    board, spec, cavs, ports, islands = _deck(case)
    c1 = ports[0]
    assert c1.relief == ("1",) and c1.connection == "path"
    mine = [isl for isl in islands if "C1" in isl.ports]
    assert [isl.net for isl in mine] == ["VDD"]
    entries = [Point(e.xy) for isl in mine for e in isl.entries]
    wboard, w = window.window_board(board, spec, cavs, c1, True, islands=islands)
    assert all(box(*w.bbox).covers(p) for p in entries)
    assert "C1:1" in w.plus
    fcu = copper(wboard, "F.Cu", "VDD")
    for _, _, x0, y0, x1, y1, width in case["geometry"]["tracks"]:
        spoke = LineString([(x0 * MM, y0 * MM), (x1 * MM, y1 * MM)]).buffer(width / 2 * MM)
        assert spoke.difference(fcu).area < 1e-15
    _, tight = window.window_board(board, spec, cavs, c1, True, islands=islands, margin=0.1e-3)
    assert all(box(*tight.bbox).covers(p) for p in entries)
    _, alone = window.window_board(board, spec, cavs, c1, True, margin=0.1e-3)
    assert not all(box(*alone.bbox).covers(p) for p in entries)


def test_window_reaches_the_plate_of_a_via_in_the_pad():
    """path_plate_pad_p4_via_in2: C1's VDD pad holds V2, a VDD via from F.Cu to the In2 VDD plate through a clearance
    of the In1 GND plate. V2 is a stitch, not a port node (the port's nodes are its GND vias, on the F.Cu/In1 cavity),
    yet the port's current enters In2 there (ruling R1.1): W's layers reach In2, the window holds the In2 VDD plate
    inside W, and V2 keeps its real span. p4, with no via in that pad, stays on F.Cu and In1."""
    case = CASES["path_plate_pad_p4_via_in2"]
    _, _, _, ports, _ = _deck(case)
    assert {n.cavity for n in ports[0].nodes} == {0}
    board, _, wboard, w = _window(case)
    assert w.layers == ("F.Cu", "In1.Cu", "In2.Cu")
    want = copper(board, "In2.Cu", "VDD").intersection(box(*w.bbox)).area
    assert want > 0 and copper(wboard, "In2.Cu", "VDD").area == pytest.approx(want, abs=1e-12)
    v2 = [v for v in board.vias if v.net == "VDD" and v.center == pytest.approx((-5e-3, 0.0))]
    assert len(v2) == 1 and v2[0].layers == ("F.Cu", "In2.Cu") and v2[0] in wboard.vias
    assert _window(P4)[3].layers == ("F.Cu", "In1.Cu")


def test_margin_counts_the_via_in_pad_cavity():
    """d_max counts every cavity the port's current enters (ruling R1.4), the cavities between the mounting layer and
    the plate a via in a family pad enters included: path_plate_pad_p4_via_in2's copper with the In1/In2 gap at
    0.4 mm. The port's nodes are on the F.Cu/In1 cavity (d 0.2 mm), but V2, in C1's VDD pad, crosses the In1/In2
    cavity to the In2 plate: d_max 0.4 mm and the margin 10 d = 4 mm round C1's pads."""
    geo = CASES["path_plate_pad_p4_via_in2"]["geometry"]
    case = _case("path_plate_pad_p4_via_in2", stack={**geo["stack"], "gaps_mm": [0.2, 0.4, 0.2]})
    _, _, _, ports, _ = _deck(case)
    assert {n.cavity for n in ports[0].nodes} == {0}
    _, cavs, _, w = _window(case)
    assert [c.d for c in cavs] == pytest.approx([0.2e-3, 0.4e-3])
    assert w.layers == ("F.Cu", "In1.Cu", "In2.Cu")
    assert w.d_max == pytest.approx(0.4e-3) and w.margin == pytest.approx(4e-3)
    assert w.bbox == pytest.approx((-9.5e-3, -4.5e-3, 3.5e-3, 4.5e-3), abs=1e-9)


def test_window_reaches_the_plate_of_a_plated_pad():
    """A family pad's own plated hole (a through-hole part's barrel) counts as a via in the pad, for layers and for
    d_max (ruling R1.4): path_plate_pad_p4_via_in2's copper without V2, C1's VDD pad a plated pad (drill 0.3 mm, on
    every copper layer, its In1 clearance grown to 0.2 mm round it) and the In1/In2 gap at 0.4 mm. Its barrel joins
    the F.Cu VDD plate to the In2 one, a stitch and no port node, so W's layers reach In2 and the margin is 4 mm."""
    geo = CASES["path_plate_pad_p4_via_in2"]["geometry"]
    case = _case("path_plate_pad_p4_via_in2", stack={**geo["stack"], "gaps_mm": [0.2, 0.4, 0.2]},
                 vias=[*geo["vias"][:2], geo["vias"][3]],  # V2, at (-5, 0), left out
                 holes=[geo["holes"][0], ["In1.Cu", -5.7, -0.7, -4.3, 0.7], geo["holes"][2]])
    board = path_board(case)
    every = tuple(c.name for c in board.stackup.copper)
    board = replace(board, pads=[replace(q, layers=every, drill=0.3e-3) if (q.ref, q.number) == ("C1", "1") else q
                                 for q in board.pads])
    spec = RailSpec("VDD", 1.0, "", [], port_ref="S0")
    cavs, _ = find_cavities(board, "VDD", "GND", fringing=False)
    ports, stitches, _ = find_ports(board, spec, cavs, ["C1"])
    assert [v.center for v in board.vias if v.net == "VDD"] == [pytest.approx((5e-3, 1e-3))]
    assert {n.cavity for n in ports[0].nodes} == {0} and "HC1.1" in {s.key for s in stitches}
    wboard, w = window.window_board(board, spec, cavs, ports[0], True)
    assert w.layers == ("F.Cu", "In1.Cu", "In2.Cu")
    assert w.d_max == pytest.approx(0.4e-3) and w.margin == pytest.approx(4e-3)
    assert [q.layers for q in wboard.pads if (q.ref, q.number) == ("C1", "1")] == [w.layers]


def test_out_of_layer_cavities_are_empty():
    """WindowSpec.cavities holds every run cavity at its position and with its index; one whose two plates are not
    both layers of W is empty, area 0 (ruling R1.5): path_plate_pad_p4's copper with a VDD plate on In2 that nothing
    of C1's reaches. W stays on F.Cu and In1, so the In1/In2 cavity (45 mm2 of it inside W) is empty there, and the
    F.Cu/In1 cavity keeps its poly clipped to W."""
    case = _case("path_plate_pad_p4", zones=[*P4_GEO["zones"], ["VDD", "In2.Cu", -10, -5, 10, 5]])
    _, cavs, _, w = _window(case)
    assert [(c.index, c.upper, c.lower) for c in cavs] == [(0, "F.Cu", "In1.Cu"), (1, "In1.Cu", "In2.Cu")]
    assert w.layers == ("F.Cu", "In1.Cu")
    assert [c.index for c in w.cavities] == [c.index for c in cavs]
    bx = box(*w.bbox)
    assert cavs[1].poly.intersection(bx).area > 0
    out = w.cavities[1]
    assert out.poly.is_empty and out.poly.geom_type == "MultiPolygon" and out.area == 0
    assert out.drilled_holes == frozenset()
    kept = w.cavities[0]
    assert not kept.poly.is_empty and bx.covers(kept.poly)
    assert kept.area == pytest.approx(cavs[0].poly.intersection(bx).area, abs=1e-15)
    for c, run in zip(w.cavities, cavs):
        assert (c.d, c.edge_m, c.upper, c.lower) == (run.d, run.edge_m, run.upper, run.lower)
    assert {s.cavity for s in w.shorts} == {0}


# p4's copper with copper of both nets across W's right edge (x = 1.5 mm): a VDD track on In1 in a channel of the GND
# plate, a GND via whose centre is in W and whose pad is not, one whose centre is outside and whose pad reaches in
# (each in a clearance of the F.Cu VDD plate), a pad of another part crossing the edge with its centre in W, and one
# with its centre outside crossing W's corner
EDGE = {
    "holes": [*P4_GEO["holes"], ["In1.Cu", 0.3, 1.6, 3.2, 2.4], ["F.Cu", 1.1, -1.3, 1.7, -0.7],
              ["F.Cu", 1.25, 0.7, 1.95, 1.3]],
    "tracks": [["VDD", "In1.Cu", 0.5, 2.0, 3.0, 2.0, 0.3]],
    "vias": [*P4_GEO["vias"], ["GND", 1.4, -1.0, 0.2, 0.4, "F.Cu", "In1.Cu"],
             ["GND", 1.6, 1.0, 0.2, 0.4, "F.Cu", "In1.Cu"]],
    "pads": [*P4_GEO["pads"], ["R9", "1", "VDD", "F.Cu", 1.4, 0.0, 0.6, 0.6],
             ["R9", "2", "VDD", "F.Cu", 1.7, -2.3, 0.6, 0.6]],
}


@pytest.mark.parametrize("case", [P4, CASES["path_plate_pad_p4_via_in2"], CASES["path_mixed_rail_spokes"],
                                  _case("path_plate_pad_p4", **EDGE)], ids=["p4", "p4_via_in2", "spokes", "edge"])
def test_window_clips_copper(case):
    """The window board's copper of each (layer, net) of W is the board's copper inside W, to 1e-12 m2, and it has
    none on other layers; its cavities are the run's, each clipped to W."""
    board, cavs, wboard, w = _window(case)
    bx = box(*w.bbox)
    for layer in (c.name for c in board.stackup.copper):
        for net in NETS:
            got = copper(wboard, layer, net)
            if layer in w.layers:
                assert got.area == pytest.approx(copper(board, layer, net).intersection(bx).area, abs=1e-12)
                assert got.difference(bx).area < 1e-15
            else:
                assert got.is_empty, (layer, net)
    assert [c.index for c in w.cavities] == [c.index for c in cavs]
    for c, run in zip(w.cavities, cavs):
        assert bx.covers(c.poly) and c.area == pytest.approx(run.poly.intersection(bx).area, abs=1e-15)
        assert (c.d, c.edge_m, c.upper, c.lower) == (run.d, run.edge_m, run.upper, run.lower)


def test_window_edge_copper():
    """At W's edge (EDGE): a via whose centre is in W keeps its barrel and span, one whose centre is outside has
    none; a pad whose centre is in W is kept (clipped), one whose centre is outside is copper only; a track across
    the edge is copper only."""
    board, _, wboard, w = _window(_case("path_plate_pad_p4", **EDGE))
    assert w.bbox == pytest.approx((-7.5e-3, -2.5e-3, 1.5e-3, 2.5e-3), abs=1e-9)
    inside = [v for v in wboard.vias if v.center == pytest.approx((1.4e-3, -1.0e-3))]
    assert len(inside) == 1 and (inside[0].drill, inside[0].layers) == (0.2e-3, ("F.Cu", "In1.Cu"))
    assert not [v for v in wboard.vias if v.center == pytest.approx((1.6e-3, 1.0e-3))]
    r9 = [p for p in wboard.pads if p.ref == "R9"]
    assert [p.number for p in r9] == ["1"] and r9[0].center == pytest.approx((1.4e-3, 0.0))
    want = next(pad_polygon(p) for p in board.pads if (p.ref, p.number) == ("R9", "1")).intersection(box(*w.bbox))
    assert pad_polygon(r9[0]).symmetric_difference(want).area < 1e-18
    assert wboard.tracks == [] and (w.plus, w.minus) == (("C1:1",), ("C1:2",))


def test_local_ports():
    """The correction set (paths.local_ports): find_plate_pads' rule without its two-pad exemption, relief pads
    counted, plus every relief port. A two-pad part is "two_pad" (and left out with two_pad=False unless it is a
    relief port), any other part "multi_pin"; a part with pads of one net alone and a part with no pad on its plate
    are not in the set."""
    p4 = _deck(P4)
    assert paths.local_ports(*p4[:4]) == {"C1": "two_pad"}
    assert paths.local_ports(*p4[:4], two_pad=False) == {}
    spokes = _deck(CASES["path_mixed_rail_spokes"])
    assert paths.local_ports(*spokes[:4], two_pad=False) == {"C1": "two_pad"}
    third = _deck(_case("path_plate_pad_p4", pads=[*P4_GEO["pads"], ["C1", "3", "SW", "F.Cu", -5, 1.5, 1.0, 1.0]],
                        holes=[*P4_GEO["holes"], ["F.Cu", -5.62, 0.88, -4.38, 2.12]]))
    assert paths.local_ports(*third[:4]) == paths.local_ports(*third[:4], two_pad=False) == {"C1": "multi_pin"}
    for other in ("SW", "VDD"):
        link = _deck(_zero_ohm(other))
        assert link[3][0].connection == "on_plate" and paths.local_ports(*link[:4]) == {}, other
    assert paths.local_ports(*_deck(CASES["path_strip_w0.2_h0.1"])[:4]) == {}


@pytest.mark.parametrize("name", ["path_plate_pad_p4", "path_plate_pad_p4_via_in2"])
def test_whole_board_is_the_deck(name):
    """A deck solved whole: its copper not clipped (every layer of it), bbox its outline's bounding box, its closure
    the deck's own shorts."""
    case = CASES[name]
    _, spec, cavs, ports, _ = _deck(case)
    deck = path_board(case)
    shorts = tuple(window.Short((x * MM, y * MM), next(c.index for c in cavs if {c.upper, c.lower} == {la, lb}),
                                drill / 2 * MM + PLATING_DEFAULT_M) for x, y, drill, la, lb in case["geometry"]["shorts"])
    wboard, w = window.whole_board(deck, spec, cavs, ports[0], True, shorts)
    for layer in (c.name for c in deck.stackup.copper):
        for net in NETS:
            assert copper(wboard, layer, net).equals(copper(deck, layer, net)), (layer, net)
    assert w.bbox == pytest.approx(Polygon(deck.outline).bounds, abs=1e-12)
    assert w.shorts == shorts and w.cavities == tuple(cavs) and w.body[2] == pytest.approx(1e-3)
    assert (w.plus, w.minus, w.kind) == (("C1:1",), ("C1:2",), "two_pad")
    assert w.layers == (("F.Cu", "In1.Cu") if name == "path_plate_pad_p4" else ("F.Cu", "In1.Cu", "In2.Cu"))
    assert w.mount == "F.Cu"


def test_window_json_round_trip():
    """The deck writer's input (schema 1, mm, the board's frame, z up from the bottom of F.Cu): it dumps as JSON, and
    each (layer, net)'s polygons read back hold the window board's copper area to 1e-9 mm2."""
    _, _, wboard, w = _window(_case("path_plate_pad_p4", **EDGE))
    got = json.loads(json.dumps(window.window_json(wboard, w, "local_p4", "path_plate_pad_p4's window")))
    assert (got["schema"], got["name"], got["what"], got["port"]) == (1, "local_p4", "path_plate_pad_p4's window",
                                                                      "C1")
    assert got["mount"] == "F.Cu" == w.mount
    assert got["layers"] == [{"name": "F.Cu", "z_mm": 0.0, "t_mm": pytest.approx(0.035)},
                             {"name": "In1.Cu", "z_mm": pytest.approx(-0.235), "t_mm": pytest.approx(0.035)}]
    held = {(c["layer"], c["net"]) for c in got["copper"]}
    assert held == {(layer, net) for layer in w.layers for net in NETS if not copper(wboard, layer, net).is_empty}
    for c in got["copper"]:
        area = sum(Polygon(p[0], p[1:]).area for p in c["polygons"])
        assert area == pytest.approx(copper(wboard, c["layer"], c["net"]).area / MM**2, abs=1e-9)
    assert (got["plus"], got["minus"]) == (["C1:1"], ["C1:2"])
    assert got["body"]["from"] == pytest.approx([-5.0, 0.0]) and got["body"]["to"] == pytest.approx([-1.0, 0.0])
    assert got["body"]["w"] == pytest.approx(1.0)
    assert len(got["shorts"]) == len(w.shorts)
    assert all((s["upper"], s["lower"], s["drill"]) == ("F.Cu", "In1.Cu", pytest.approx(0.3)) for s in got["shorts"])
    assert sorted((round(v["x"], 9), round(v["y"], 9)) for v in got["vias"]) == [(-1, -0.25), (-1, 0.25), (1.4, -1)]
    assert all((v["net"], v["drill"], v["from"], v["to"]) == ("GND", pytest.approx(0.2), "F.Cu", "In1.Cu")
               for v in got["vias"])
    assert [(p["key"], p["net"], p["layer"]) for p in got["pads"]] == [("C1:1", "VDD", "F.Cu"),
                                                                      ("C1:2", "GND", "F.Cu"),
                                                                      ("R9:1", "VDD", "F.Cu")]
    assert Polygon(got["pads"][0]["polygon"][0]).area == pytest.approx(1.0)


def test_window_json_clamps_spans_to_the_window():
    """A via's span past W's layers carries no current there: the window board keeps its real span, the JSON draws it
    within W's layers (path_plate_pad_p4 with its GND vias through to B.Cu)."""
    through = [[*v[:5], "F.Cu", "B.Cu"] for v in P4_GEO["vias"]]
    _, _, wboard, w = _window(_case("path_plate_pad_p4", vias=through))
    assert w.layers == ("F.Cu", "In1.Cu")
    assert [v.layers for v in wboard.vias] == [("F.Cu", "B.Cu")] * 2
    got = window.window_json(wboard, w, "local_p4_through", "")
    assert [(v["from"], v["to"]) for v in got["vias"]] == [("F.Cu", "In1.Cu")] * 2


def test_window_digest():
    """The cache key: one window built twice has one digest; a via moved by 1 um gives another; the port's name is
    not in it."""
    _, _, wb1, w1 = _window(P4)
    _, _, wb2, w2 = _window(P4)
    assert window.window_digest(wb1, w1) == window.window_digest(wb2, w2)
    v = wb1.vias[0]
    moved = replace(wb1, vias=[replace(v, center=(v.center[0] + 1e-6, v.center[1])), *wb1.vias[1:]])
    assert window.window_digest(moved, w1) != window.window_digest(wb1, w1)
    assert window.window_digest(wb1, replace(w1, port="C2")) == window.window_digest(wb1, w1)
    assert window.window_digest(wb1, replace(w1, margin=3e-3)) != window.window_digest(wb1, w1)
