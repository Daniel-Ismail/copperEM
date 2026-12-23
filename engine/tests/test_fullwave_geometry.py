"""Full-wave geometry (spec §6.2): the rail and reference copper only, the stack, and the §4.2 pad ports with their
PEC straps, in the 2D model's port order.

Boards from validation/cases.py: plane_pair_board, GND In1 / VDD In2 0.2 mm apart on a 4-layer stack, every pin a
0.5 mm square pad with a through via in it (0.4 mm via pad, 0.2 mm drill). z is up, 0 at the bottom face of B.Cu.
"""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path

import pytest
from cases import plane_pair_board
from emsolver.constants import MU0, PLATING_DEFAULT_M
from emsolver.model import Pad, Track, Via, Zone
from emsolver.pdn.fullwave import FullwaveError
from emsolver.pdn.fullwave.geometry import (
    MIN_SPACE_M,
    STRAP_GAP_M,
    STRAP_HOLE_M,
    FwModel,
    antipad_half,
    build_fw_model,
    via_side,
)
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.ports import ANTIPAD_FALLBACK_M, find_ports
from emsolver.project import RailSpec
from shapely.geometry import LineString, Point, box

MM = 1e-3
T_CU = 35e-6
R_BARREL = 0.1 * MM + PLATING_DEFAULT_M


def _decap(ref, x, y, layer="F.Cu"):  # 0402-like: VDD pad left, GND pad right, 1 mm apart
    return {"ref": ref, "kind": "decap", "at": (x * MM, y * MM), "pkg": "C_0402", "value": "100n", "layer": layer,
            "pins": [(-0.5 * MM, 0.0, "VDD", True), (0.5 * MM, 0.0, "GND", True)]}


def _ic(ref, x, y):  # 2 x 2 pins at 1 mm pitch, VDD on one diagonal and GND on the other: no line separates them
    pins = [(-0.5 * MM, -0.5 * MM, "VDD", True), (0.5 * MM, -0.5 * MM, "GND", True),
            (-0.5 * MM, 0.5 * MM, "GND", True), (0.5 * MM, 0.5 * MM, "VDD", True)]
    return {"ref": ref, "kind": "load", "at": (x * MM, y * MM), "pkg": "QFN", "pins": pins}


def _vrm(ref, x, y):  # GND pad below the VDD pad: separated along y
    return {"ref": ref, "kind": "vrm", "at": (x * MM, y * MM), "pkg": "SOT",
            "pins": [(0.0, -0.5 * MM, "VDD", True), (0.0, 0.5 * MM, "GND", True)]}


SPEC = RailSpec("VDD", 1.0, "U2", [("U1", 2.0)], port_ref="U1")
A, B, D = 20 * MM, 16 * MM, 0.2 * MM


def _board(c1_layer="F.Cu"):
    return plane_pair_board(a=A, b=B, d=D, parts=[_decap("C1", 5, 8, c1_layer), _ic("U1", 14, 8), _vrm("U2", 3, 3)])


def _model(board, region=None, spec=SPEC, decaps=("C1",)) -> tuple[FwModel, list]:
    cavities, _ = find_cavities(board, spec.net, spec.ref_net)
    ports, _, _ = find_ports(board, spec, cavities, list(decaps))
    return build_fw_model(board, spec, ports, region=region), ports


def _faces(board):
    """(bottom, top) z of every copper layer, z up from the bottom face of the bottom layer."""
    st = board.stackup
    total = sum(c.thickness for c in st.copper) + sum(d.thickness for d in st.dielectrics)
    return {c.name: (total - st.z_top(c.name) - c.thickness, total - st.z_top(c.name)) for c in st.copper}


def _metal(m, layer):
    got = [g for name, g, _, _ in m.metals if name == layer]
    assert len(got) == 1, f"one metal entry per layer, {layer}: {len(got)}"
    return got[0]


def test_only_rail_and_ref_copper():
    base = _board()
    sig = [Track("F.Cu", "SIG", (1 * MM, 14 * MM), (19 * MM, 14 * MM), 0.3 * MM)]
    sig_fill = Zone("SIG", "B.Cu", [[(2 * MM, 12 * MM), (8 * MM, 12 * MM), (8 * MM, 15 * MM), (2 * MM, 15 * MM)]])
    sig_via = Via("SIG", (10 * MM, 14 * MM), 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu"))
    # R9 is not a port: its GND pad is reference copper but not a port component's (spec §6.2: left out)
    r9 = [Pad("R9", "1", "SIG", ("F.Cu",), "rect", (16 * MM, 2 * MM), (0.5 * MM, 0.5 * MM), 0.0),
          Pad("R9", "2", "GND", ("F.Cu",), "rect", (17 * MM, 2 * MM), (0.5 * MM, 0.5 * MM), 0.0)]
    board = replace(base, tracks=[*base.tracks, *sig], zones=[*base.zones, sig_fill], vias=[*base.vias, sig_via],
                    pads=[*base.pads, *r9], nets=[*base.nets, "SIG"])
    m, _ = _model(board)

    assert {name for name, *_ in m.metals} == {"F.Cu", "In1.Cu", "In2.Cu"}  # no B.Cu: its only copper is SIG
    top = _metal(m, "F.Cu")
    sig_poly = LineString([(1 * MM, 14 * MM), (19 * MM, 14 * MM)]).buffer(0.15 * MM)
    assert top.intersection(sig_poly).area == 0
    assert not top.covers(Point(16 * MM, 2 * MM)) and not top.covers(Point(17 * MM, 2 * MM))
    # the port pads are there: C1's VDD and GND pads
    assert top.covers(Point(4.5 * MM, 8 * MM)) and top.covers(Point(5.5 * MM, 8 * MM))
    for layer in ("In1.Cu", "In2.Cu"):  # the planes, less the antipads of the other net's vias
        g = _metal(m, layer)
        n_other = 4  # each plane is crossed by 4 vias of the other net (C1 1, U1 2, U2 1)
        hole = (2 * antipad_half(via_side(R_BARREL))) ** 2
        assert g.area == pytest.approx(A * B - n_other * hole, rel=1e-6)
    assert all(not (math.isclose(x, 10 * MM) and math.isclose(y, 14 * MM)) for x, y, *_ in m.vias)
    # every rail and reference via is there: C1 2, U1 4, U2 2, each a square of equal perimeter through the board
    faces = _faces(board)
    barrels = [v for v in m.vias if math.isclose(v[2], via_side(R_BARREL))]
    assert len(barrels) == 8
    assert all(v[3] == pytest.approx(faces["B.Cu"][0]) and v[4] == pytest.approx(faces["F.Cu"][1]) for v in barrels)
    assert via_side(R_BARREL) == pytest.approx(2 * math.pi * R_BARREL / 4)
    assert any("left out" in n for n in m.notes)


def test_dielectric_stack_and_z():
    board = _board()
    m, _ = _model(board)
    st, faces = board.stackup, _faces(board)
    assert len(m.dielectrics) == len(st.dielectrics)
    for k, (z0, z1, eps, tan_d) in enumerate(m.dielectrics):
        upper, lower = st.copper[k].name, st.copper[k + 1].name
        assert z0 == pytest.approx(faces[lower][1]) and z1 == pytest.approx(faces[upper][0])
        assert z1 - z0 == pytest.approx(st.dielectrics[k].thickness)
        assert (eps, tan_d) == (st.dielectrics[k].eps_r, st.dielectrics[k].loss_tangent)
    for name, _, z0, z1 in m.metals:
        assert (z0, z1) == pytest.approx(faces[name])
    assert m.outline.area == pytest.approx(A * B)


def test_ports_same_order_as_2d():
    board = _board()
    m, ports = _model(board)
    assert [name for name, _, _ in m.ports] == [p.name for p in ports] == ["C1", "U1", "U2"]
    assert [name for name, _, _ in m.straps] == ["C1.rail", "C1.ref", "U1.rail", "U1.ref", "U2.rail", "U2.ref"]
    axes = {name: axis for name, _, axis in m.ports}
    assert axes == {"C1": 0, "U1": 2, "U2": 1}


def test_floating_pad_port_left_out():
    """Task 19 carry: a port whose reference pads reach no reference plate in the full-wave copper (no via, no fill:
    the demo's U5) would be an open port, a near-singular column of V I^-1: it is left out of the full-wave ports
    (its pads stay as copper), with a note naming it and why. The same for a port whose rail pads reach no rail
    plate. The 2D model leaves such a part out too (no copper of it reaches a plate: the plane run's ruling R4.8);
    one it reaches through traces or pours is a path port, which refuses the check (the tests below), so the note no
    longer says the 2D model keeps it with a flat mounting L (Task 9)."""
    c2 = {**_decap("C2", 10, 4), "pins": [(-0.5 * MM, 0.0, "VDD", True), (0.5 * MM, 0.0, "GND", False)]}
    c3 = {**_decap("C3", 10, 12), "pins": [(-0.5 * MM, 0.0, "VDD", False), (0.5 * MM, 0.0, "GND", True)]}
    board = plane_pair_board(a=A, b=B, d=D, parts=[_decap("C1", 5, 8), _ic("U1", 14, 8), _vrm("U2", 3, 3), c2, c3])
    m, ports = _model(board, decaps=("C1", "C2", "C3"))
    assert {p.name for p in ports} >= {"C2", "C3"}
    assert [name for name, _, _ in m.ports] == ["C1", "U1", "U2"]
    assert not any(name.startswith(("C2.", "C3.")) for name, _, _ in m.straps)
    note2 = next(n for n in m.notes if n.startswith("C2:"))
    note3 = next(n for n in m.notes if n.startswith("C3:"))
    assert "GND pads reach no GND plate" in note2 and "open port" in note2 and "left out" in note2
    assert "VDD pads reach no VDD plate" in note3
    for note in (note2, note3):
        assert "flat mounting L" not in note and "the 2D model leaves it out too" in note
    top = _metal(m, "F.Cu")
    pad = next(q for q in board.pads if q.ref == "C2" and q.net == "GND")
    assert top.covers(Point(pad.center))  # its copper stays



def _link(ref, x, y, layer="F.Cu"):  # a regulator's 0R link (the Kria K26's R161): a VDD pad with a via, a VIN pad
    return {"ref": ref, "kind": "vrm", "at": (x * MM, y * MM), "pkg": "R_0402", "value": "0R", "layer": layer,
            "pins": [(-0.5 * MM, 0.0, "VDD", True), (0.5 * MM, 0.0, "VIN", False)]}


def test_parts_with_no_ground_pad_refuse_the_check():
    """Task 9 (C): a port the full-wave model cannot draw refuses the whole check, with one user-facing reason that
    names every such part and says the sign-off uses the 2D result (not a port left out, which would compare the 2D
    model with a check that lacks it). A regulator fed through a 0R link (R5: a VDD pad and a VIN pad) has no ground
    pad, and neither has U3, a load with VDD pads only: neither has a full-wave port."""
    u3 = {"ref": "U3", "kind": "load", "at": (14 * MM, 12 * MM), "pkg": "SOT",
          "pins": [(-0.5 * MM, 0.0, "VDD", True), (0.5 * MM, 0.0, "VDD", True)]}
    board = plane_pair_board(a=A, b=B, d=D, parts=[_decap("C1", 5, 8), _ic("U1", 14, 8), _link("R5", 3, 3), u3])
    spec = RailSpec("VDD", 1.0, "R5", [("U1", 2.0), ("U3", 0.5)], port_ref="U1")
    cavities, _ = find_cavities(board, "VDD", "GND")
    ports, _, _ = find_ports(board, spec, cavities, ["C1"])
    assert {"R5", "U3"} <= {p.name for p in ports}
    with pytest.raises(FullwaveError) as e:
        build_fw_model(board, spec, ports)
    msg = str(e.value)
    assert "R5 and U3 have no ground pad (GND) on F.Cu" in msg, msg
    assert "the sign-off uses the 2D result" in msg and "traces or pours" not in msg, msg


def test_parts_reached_through_traces_or_pours_refuse_the_check():
    """Task 9 (C): a port the 2D model reaches through traces or pours (connection "path": its path islands, as the
    plane run gives it and pdn.fullwave passes it on) refuses the check, with one reason naming the parts and saying
    the sign-off uses the 2D result: the full-wave model draws the two nets' fills, their vias and the ports' pads and
    escapes, not a path's traces and pours. A part with no ground pad is named under that reason alone."""
    board = plane_pair_board(a=A, b=B, d=D, parts=[_decap("C1", 5, 8), _decap("C2", 10, 4), _ic("U1", 14, 8),
                                                   _link("R5", 3, 3)])
    spec = replace(SPEC, source_ref="R5")
    cavities, _ = find_cavities(board, "VDD", "GND")
    ports, _, _ = find_ports(board, spec, cavities, ["C1", "C2"])
    with pytest.raises(FullwaveError) as e:
        build_fw_model(board, spec, [replace(p, connection="path") if p.name in ("C1", "C2", "R5") else p
                                     for p in ports])
    msg = str(e.value)
    assert "C1 and C2 reach the planes through traces or pours" in msg, msg
    assert "R5 has no ground pad (GND) on F.Cu" in msg and msg.count("R5") == 1, msg
    assert "the sign-off uses the 2D result" in msg, msg
    _, ports = _model(_board())  # drawn as it is
    with pytest.raises(FullwaveError, match=r"^no full-wave check of VDD: C1 reaches the planes through traces or "
                                            r"pours, .*; the sign-off uses the 2D result$"):
        build_fw_model(_board(), SPEC, [replace(p, connection="path") if p.name == "C1" else p for p in ports])


def test_a_region_that_leaves_the_refused_parts_out_runs():
    """A port not wholly inside the region gets no full-wave port, so it refuses nothing: a region that leaves out
    every part the model cannot draw (C1, reached through traces or pours, and R5, with no ground pad) builds the
    check on the ports it holds, noting the others; a region that holds one of them is refused, naming it alone."""
    board = plane_pair_board(a=A, b=B, d=D, parts=[_decap("C1", 5, 8), _decap("C2", 10, 4), _ic("U1", 14, 8),
                                                   _link("R5", 3, 3)])
    spec = replace(SPEC, source_ref="R5")
    cavities, _ = find_cavities(board, "VDD", "GND")
    ports, _, _ = find_ports(board, spec, cavities, ["C1", "C2"])
    ports = [replace(p, connection="path") if p.name == "C1" else p for p in ports]
    m = build_fw_model(board, spec, ports, region=(8 * MM, 0.0, A, B))  # C2 and U1 inside, C1 and R5 out
    assert sorted(name for name, _, _ in m.ports) == ["C2", "U1"]
    assert all(any(n.startswith(f"{ref} is not wholly inside the region") for n in m.notes) for ref in ("C1", "R5"))
    with pytest.raises(FullwaveError) as e:
        build_fw_model(board, spec, ports, region=(0.0, 6 * MM, A, B))  # C1 inside, R5 out
    msg = str(e.value)
    assert msg.startswith("no full-wave check of VDD: C1 reaches the planes through traces or pours"), msg
    assert "R5" not in msg, msg
    with pytest.raises(FullwaveError, match="R5 has no ground pad"):
        build_fw_model(board, spec, ports, region=(0.0, 0.0, 8 * MM, B))  # C1 and R5 inside


def test_two_pad_port_spans_the_gap_between_the_pads():
    """C1: VDD pad [4.25, 4.75] mm, GND pad [5.25, 5.75] mm in x, both [7.75, 8.25] mm in y. The port runs from the
    reference strap (start) to the rail strap (stop) across the gap, on the pads' top face; the straps are the pads."""
    board = _board()
    m, _ = _model(board)
    top = _faces(board)["F.Cu"][1]
    (x0, y0, z0, x1, y1, z1), axis = next((b, a) for name, b, a in m.ports if name == "C1")
    assert axis == 0
    assert (x0, x1) == pytest.approx((5.25 * MM, 4.75 * MM))
    assert (y0, y1) == pytest.approx((7.75 * MM, 8.25 * MM))
    assert z0 == z1 == pytest.approx(top)
    straps = {name: (g, z) for name, g, z in m.straps}
    rail, z_rail = straps["C1.rail"]
    ref, z_ref = straps["C1.ref"]
    assert z_rail == z_ref == pytest.approx(top)
    assert rail.symmetric_difference(box(4.25 * MM, 7.75 * MM, 4.75 * MM, 8.25 * MM)).area < 1e-15
    assert ref.symmetric_difference(box(5.25 * MM, 7.75 * MM, 5.75 * MM, 8.25 * MM)).area < 1e-15


def test_bottom_mounted_port_on_the_bottom_face():
    board = _board(c1_layer="B.Cu")
    m, _ = _model(board)
    bottom = _faces(board)["B.Cu"][0]
    (_, _, z0, _, _, z1), axis = next((b, a) for name, b, a in m.ports if name == "C1")
    assert axis == 0 and z0 == z1 == pytest.approx(bottom)
    assert {name for name, *_ in m.metals} == {"F.Cu", "In1.Cu", "In2.Cu", "B.Cu"}


def test_interleaved_pads_get_stacked_straps():
    """U1 is a multi-pin part, and its VDD and GND pads sit on crossing diagonals: no strap in the pad plane could
    tie one net without touching the other anyway. The rail strap is a sheet STRAP_GAP_M above the pads with a hole
    around each GND post, the reference strap a sheet twice as high, and the port runs between them (z) above a VDD
    post."""
    board = _board()
    m, _ = _model(board)
    top = _faces(board)["F.Cu"][1]
    g = STRAP_GAP_M
    straps = {name: (geom, z) for name, geom, z in m.straps}
    rail, z_rail = straps["U1.rail"]
    ref, z_ref = straps["U1.ref"]
    assert z_rail == pytest.approx(top + g) and z_ref == pytest.approx(top + 2 * g)
    vdd = [(13.5 * MM, 7.5 * MM), (14.5 * MM, 8.5 * MM)]
    gnd = [(14.5 * MM, 7.5 * MM), (13.5 * MM, 8.5 * MM)]
    for x, y in vdd:
        assert rail.covers(Point(x, y)) and ref.covers(Point(x, y))
    for x, y in gnd:  # the GND posts pass the rail strap in a hole STRAP_HOLE_M wider than the post
        assert not rail.covers(Point(x, y))
        assert rail.distance(box(x - 0.25 * MM, y - 0.25 * MM, x + 0.25 * MM, y + 0.25 * MM)) == pytest.approx(
            STRAP_HOLE_M)
        assert ref.covers(Point(x, y))
    posts = [v for v in m.vias if v[3] >= top - 1e-12]
    assert sorted((round(x / MM, 3), round(y / MM, 3), round(z1 - z0, 9)) for x, y, _, z0, z1 in posts if
                  13 * MM < x < 15 * MM) == sorted([*((round(x / MM, 3), round(y / MM, 3), round(g, 9)) for x, y in vdd),
                                                    *((round(x / MM, 3), round(y / MM, 3), round(2 * g, 9))
                                                      for x, y in gnd)])
    (x0, y0, z0, x1, y1, z1), axis = next((b, a) for name, b, a in m.ports if name == "U1")
    assert axis == 2
    assert z0 == pytest.approx(top + 2 * g) and z1 == pytest.approx(top + g)  # from the reference to the rail strap
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    assert min(math.hypot(cx - x, cy - y) for x, y in vdd) < 1e-9  # above a VDD post, clear of every GND post
    assert any("U1" in n and "strap" in n for n in m.notes)


def test_antipads_around_other_net_vias():
    """A through via never touches the other net's plane: each plane has a square hole (half-width barrel radius +
    ANTIPAD_FALLBACK_M) around the other net's vias, and keeps its own net's vias."""
    board = _board()
    m, _ = _model(board)
    planes = {"In1.Cu": ("GND", _metal(m, "In1.Cu")), "In2.Cu": ("VDD", _metal(m, "In2.Cu"))}
    s = via_side(R_BARREL)
    assert antipad_half(s) == pytest.approx(R_BARREL + ANTIPAD_FALLBACK_M)
    for v in board.vias:
        sq = box(v.center[0] - s / 2, v.center[1] - s / 2, v.center[0] + s / 2, v.center[1] + s / 2)
        for net, plane in planes.values():
            if v.net == net:
                assert plane.covers(sq)
            else:
                assert plane.distance(sq) == pytest.approx(antipad_half(s) - s / 2)


def test_region_crop():
    board = _board()
    region = (0.0, 0.0, 10 * MM, B)
    m, _ = _model(board, region=region)
    assert m.region == region
    assert [name for name, _, _ in m.ports] == ["C1", "U2"]  # U1 at x = 14 mm is outside
    assert any("U1" in n and "region" in n for n in m.notes)
    assert {name.split(".")[0] for name, _, _ in m.straps} == {"C1", "U2"}
    clip = box(*region)
    for _, g, _, _ in m.metals:
        assert clip.buffer(1e-12).covers(g)
    assert _metal(m, "In1.Cu").area == pytest.approx(10 * MM * B - 2 * (2 * antipad_half(via_side(R_BARREL))) ** 2,
                                                     rel=1e-6)
    assert all(x <= 10 * MM for x, *_ in m.vias)
    assert m.outline.symmetric_difference(clip.intersection(box(0, 0, A, B))).area < 1e-15
    assert len(m.dielectrics) == len(board.stackup.dielectrics)


def test_region_without_copper_raises():
    board = _board()
    with pytest.raises(FullwaveError, match="region"):
        _model(board, region=(30 * MM, 30 * MM, 40 * MM, 40 * MM))


def _side_by_side(ref, x, y):  # 3 VDD pads in a column 1 mm left of 3 GND pads: x separates the nets
    pins = [(dx * MM, dy * MM, net, True) for dx, net in ((-1.0, "VDD"), (1.0, "GND")) for dy in (-1.0, 0.0, 1.0)]
    return {"ref": ref, "kind": "load", "at": (x * MM, y * MM), "pkg": "SOIC", "pins": pins}


def test_separable_multi_pin_part_gets_stacked_straps():
    """A multi-pin part has no body term in the 2D branches (branch.py: pin to pin is its package, a short): its
    full-wave port is on stacked straps with a post on every pad, so each pad keeps its escapes, even when one axis
    separates its VDD pads from its GND pads. A two-pad part on the same board keeps its pad-plane port across the
    gap (its body, which the 2D branches count). One note per stacked-strap part names its residual strap loop."""
    board = plane_pair_board(a=A, b=B, d=D, parts=[_decap("C1", 5, 8), _side_by_side("U1", 14, 8), _vrm("U2", 3, 3)])
    m, _ = _model(board)
    top = _faces(board)["F.Cu"][1]
    axes = {name: axis for name, _, axis in m.ports}
    assert axes == {"C1": 0, "U1": 2, "U2": 1}  # U2 is a two-pad part too (VDD above GND: y)
    straps = {name: (geom, z) for name, geom, z in m.straps}
    rail, z_rail = straps["U1.rail"]
    ref, z_ref = straps["U1.ref"]
    assert z_rail == pytest.approx(top + STRAP_GAP_M) and z_ref == pytest.approx(top + 2 * STRAP_GAP_M)
    vdd = [(13 * MM, (8 + dy) * MM) for dy in (-1, 0, 1)]
    gnd = [(15 * MM, (8 + dy) * MM) for dy in (-1, 0, 1)]
    for x, y in vdd:
        assert rail.covers(Point(x, y)) and ref.covers(Point(x, y))
    for x, y in gnd:
        assert not rail.covers(Point(x, y)) and ref.covers(Point(x, y))
    assert len(rail.geoms) == 1 and len(ref.geoms) == 1
    posts = sorted((round(x / MM, 3), round(y / MM, 3), round((z1 - z0) / STRAP_GAP_M, 6))
                   for x, y, _, z0, z1 in m.vias if z0 >= top - 1e-12 and 12 * MM < x < 16 * MM)
    assert posts == sorted([*((round(x / MM, 3), round(y / MM, 3), 1.0) for x, y in vdd),
                            *((round(x / MM, 3), round(y / MM, 3), 2.0) for x, y in gnd)])
    (x0, y0, z0, x1, y1, z1), _ = next((b, a) for name, b, a in m.ports if name == "U1")
    assert (z0, z1) == pytest.approx((top + 2 * STRAP_GAP_M, top + STRAP_GAP_M))
    assert ((x0 + x1) / 2, (y0 + y1) / 2) == pytest.approx((13 * MM, 8 * MM))  # above the VDD pad nearest the centre
    stacked = [n for n in m.notes if "stacked straps" in n]
    assert len(stacked) == 1 and stacked[0].startswith("U1: a multi-pin part (3 VDD, 3 GND pads)")
    assert "residual loop" in stacked[0] and "pH" in stacked[0]


def _bga(pitch, pad_d, n=4):
    """An n x n checkerboard of round pads (diameter pad_d, each with a 0.1 mm drill via) at `pitch`, VDD where the
    row and column indices add up even: no axis separates the nets, and every VDD post is ringed by GND holes."""
    pins = [((i - (n - 1) / 2) * pitch, (j - (n - 1) / 2) * pitch, "VDD" if (i + j) % 2 == 0 else "GND", False)
            for j in range(n) for i in range(n)]
    part = {"ref": "U9", "kind": "load", "at": (10 * MM, 8 * MM), "pkg": "BGA", "pins": pins}
    board = plane_pair_board(a=A, b=B, d=D, parts=[part])
    pads = [replace(q, shape="circle", size=(pad_d, pad_d)) for q in board.pads]
    vias = [Via(q.net, q.center, 0.8 * pad_d, 0.1 * MM, ("F.Cu", "B.Cu")) for q in pads]
    return replace(board, pads=pads, vias=vias)


BGA_SPEC = RailSpec("VDD", 1.0, "", [("U9", 1.0)], port_ref="U9")


def test_bga_strap_cut_at_mesh_resolution_raises():
    """0.4 mm pitch, 0.25 mm balls: each post is the 0.177 mm square inscribed in its pad, and the rail strap's holes
    around the GND posts (0.177 mm + 2 STRAP_HOLE_M wide) leave necks of 0.4 - 0.377 = 0.023 mm between them: less
    than 2 x min_space (merging lines closer than min_space can move each edge of a neck in by up to half of it), so at
    the mesh's resolution the strap falls into 8 pieces, one per VDD post, and ties nothing. A clear error naming the
    part, not a port that measures the strap. With a finer mesh (min_space 10 um) the necks hold; a 0.5 mm pitch BGA
    with 0.3 mm balls has 0.088 mm necks and passes at the default."""
    board = _bga(0.4 * MM, 0.25 * MM)
    with pytest.raises(FullwaveError, match=r"U9: its VDD strap .* 8 pieces.*region without U9 or a finer mesh"):
        _model(board, spec=BGA_SPEC, decaps=())
    cavities, _ = find_cavities(board, "VDD", "GND")
    ports, _, _ = find_ports(board, BGA_SPEC, cavities, [])
    fine = build_fw_model(board, BGA_SPEC, ports, min_space=10e-6)
    assert [(name, axis) for name, _, axis in fine.ports] == [("U9", 2)]
    rail = next(g for name, g, _ in fine.straps if name == "U9.rail")
    assert len(rail.geoms) == 1  # one sheet: the 23 um necks are cut at 2 x 20 um only
    assert all(rail.covers(Point(q.center)) == (q.net == "VDD") for q in board.pads)
    m, _ = _model(_bga(0.5 * MM, 0.3 * MM), spec=BGA_SPEC, decaps=())
    assert [(name, axis) for name, _, axis in m.ports] == [("U9", 2)]
    assert MIN_SPACE_M == 20e-6


def test_demo_multi_pin_parts_get_stacked_straps():
    """The demo's sign-off load U1 (a 3 x 3 field of +0V85_CORE balls with two GND balls in the column beside it:
    x separates the nets) and the VRM U3 (rail, GND and switch-node pads) are multi-pin parts: each gets stacked straps
    with a post on every rail and GND pad, not a pad-plane port across a gap that would bypass their escapes; the
    two-pad decaps keep their pad-plane ports. U5 (two rail pads and one GND pad, on B.Cu) is left out: its GND pad
    reaches no GND plate (Task 19: an open port)."""
    from emsolver.io.kicad import load_kicad_pcb
    from emsolver.project import load_project

    root = Path(__file__).resolve().parents[2]
    p = load_project(root / "examples" / "demo" / "demo.project.toml")
    board = load_kicad_pcb(p.board_path)
    spec = p.rails[0]
    decaps = sorted({q.ref for q in board.pads if q.ref.startswith("C")})
    m, _ = _model(board, spec=spec, decaps=decaps)
    axes = {name: axis for name, _, axis in m.ports}
    assert {name for name in axes if name.startswith("C")} and all(axes[n] in (0, 1) for n in axes if n[0] == "C")
    assert (axes["U1"], axes["U3"]) == (2, 2) and "U5" not in axes
    assert len([n for n in m.notes if n.startswith("U5: its GND pads reach no GND plate")]) == 1
    faces = _faces(board)
    top, bottom = faces["F.Cu"][1], faces["B.Cu"][0]
    straps = {name: (geom, z) for name, geom, z in m.straps}
    assert straps["U1.rail"][1] == pytest.approx(top + STRAP_GAP_M)
    assert straps["U1.ref"][1] == pytest.approx(top + 2 * STRAP_GAP_M)
    assert not any(name.startswith("U5.") for name in straps) and bottom < top
    u1 = [q for q in board.pads if q.ref == "U1" and q.net in (spec.net, spec.ref_net)]
    assert len(u1) == 11
    for q in u1:  # a post on every pad: 9 rail posts to the rail sheet, 2 GND posts through its holes to the GND sheet
        z_end = top + (STRAP_GAP_M if q.net == spec.net else 2 * STRAP_GAP_M)
        assert any(math.isclose(x, q.center[0]) and math.isclose(y, q.center[1]) and z0 == pytest.approx(top)
                   and z1 == pytest.approx(z_end) for x, y, _, z0, z1 in m.vias), q.number
        assert straps["U1.rail"][0].covers(Point(q.center)) == (q.net == spec.net)
    (x0, y0, z0, x1, y1, z1), _ = next((b, a) for name, b, a in m.ports if name == "U1")
    # above ball C3: the rail balls nearest a GND ball (C1 and C3, 1 mm from D1 and D3; the tie goes to the lower y)
    assert ((x0 + x1) / 2, (y0 + y1) / 2) == pytest.approx((73 * MM, 13 * MM))
    # the straps' loop: from pad level up to the GND sheet (2 STRAP_GAP_M) across the gap between the port's post and
    # the nearest GND post (1 mm pitch less a 0.5 mm ball's inscribed square), per the footprint's narrower side
    post = 0.5 * MM / math.sqrt(2)
    assert m.strap_l["U1"] == pytest.approx(MU0 * 2 * STRAP_GAP_M * (1 * MM - post) / (2 * MM + post))
    # U3: 2.4 mm posts 3.2 mm apart: MU0 x 100 um x 0.8 mm / 2.4 mm = 41.9 pH, what the full-wave's straps add
    # (Fine 152.0 pH less FastHenry's 110.1 pH with ideal pad ties; Task 20a's FastHenry arbitration); it was 83.8
    assert m.strap_l["U3"] == pytest.approx(41.9e-12, rel=2e-3)
    assert set(m.strap_l) == {"U1", "U3"}
    assert (z0, z1) == pytest.approx((top + 2 * STRAP_GAP_M, top + STRAP_GAP_M))
    for name in ("U1", "U3"):
        assert len([n for n in m.notes if n.startswith(f"{name}: a multi-pin part")]) == 1


# The stacked straps' own loop as measured (Task 20a, pH): the full-wave's port on each demo part's isolated footprint
# (its production model and mesh, the loop closed in the near plane In1 at both nets' vias) less FastHenry's loop of
# the same copper between ideal pad ties. U3: Task 20a's FastHenry arbitration (Fine 152.0 less 110.1). U1: follow-up
# R20.8 (Fine 205.6 less 168.2). A mesh denser than Fine over the footprint reads U3 44.0, U1 38.9; Fast's straps
# read more (U3 51.8, U1 55.2): the rule is Fine's.
STRAP_LOOP_MEASURED = {"U3": 41.9e-12, "U1": 37.4e-12}


def test_strap_l_is_the_measured_strap_loop_on_both_demo_parts():
    """R20.8 item 3: strap_l = mu0 2 g e / w takes w as the footprint's narrower side. U3 cannot test that choice (its
    post is as wide as its footprint, 2.4 mm); U1 can (0.354 mm posts in a 2.354 mm footprint, 6.6x): w the port
    post's side would give 229 pH, the footprint's 34.5 pH, and the full-wave's straps add 37.4 pH on U1 (Fine, against
    FastHenry with ideal pad ties). The rule is within 10 % of the measured loop on both parts."""
    from emsolver.io.kicad import load_kicad_pcb
    from emsolver.project import load_project

    root = Path(__file__).resolve().parents[2]
    p = load_project(root / "examples" / "demo" / "demo.project.toml")
    board = load_kicad_pcb(p.board_path)
    decaps = sorted({q.ref for q in board.pads if q.ref.startswith("C")})
    m, _ = _model(board, spec=p.rails[0], decaps=decaps)
    for part, measured in STRAP_LOOP_MEASURED.items():
        assert m.strap_l[part] == pytest.approx(measured, rel=0.10), part


def _row(ref, x, y):  # three VDD pads in a row and a GND pad at its end, 1 mm pitch (x separates the nets)
    pins = [(dx * MM, 0.0, "VDD", True) for dx in (-1.5, -0.5, 0.5)] + [(1.5 * MM, 0.0, "GND", True)]
    return {"ref": ref, "kind": "load", "at": (x * MM, y * MM), "pkg": "SOT", "pins": pins}


def test_stacked_port_nearest_reference_post_and_strap_l():
    """R17.2: the stacked straps add a loop of their own between the port and the reference posts. The port sits
    above the rail post nearest a reference post (here the third VDD pad, 1 mm from the GND pad; the rail pads'
    centroid is the second), which shortens that loop, and FwModel.strap_l holds its estimate per stacked-strap port,
    mu0 2 g e / w (2 g the reference sheet's height over the pads, e the gap between the port's post and the nearest
    reference post, w the footprint's narrower side: the loop the full-wave's straps add, Task 20a's FastHenry
    arbitration), the value its note prints. A two-pad part has no straps' loop: no entry."""
    board = plane_pair_board(a=A, b=B, d=D, parts=[_decap("C1", 5, 8), _row("U1", 14, 8)])
    board = replace(board, pads=[replace(q, size=(0.4 * MM, 0.4 * MM)) if q.ref == "U1" else q for q in board.pads])
    m, ports = _model(board)
    assert next(p.xy for p in ports if p.name == "U1") == pytest.approx((13.5 * MM, 8 * MM))  # the rail centroid
    (x0, y0, _, x1, y1, _), axis = next((b, a) for name, b, a in m.ports if name == "U1")
    assert axis == 2
    assert ((x0 + x1) / 2, (y0 + y1) / 2) == pytest.approx((14.5 * MM, 8 * MM))
    assert set(m.strap_l) == {"U1"}
    expect = MU0 * 2 * STRAP_GAP_M * 0.6 * MM / (0.4 * MM)  # 1 mm pitch less the 0.4 mm posts, in a 0.4 mm row
    assert m.strap_l["U1"] == pytest.approx(expect, rel=1e-9)
    note = next(n for n in m.notes if n.startswith("U1: a multi-pin part"))
    assert "0.60 mm from its post to the nearest GND post" in note and f"roughly {expect * 1e12:.0f} pH" in note


def test_model_records_min_space_and_cavities():
    """FwModel records the min_space its stacked straps were checked at (build_mesh meshes at it), and the z spans of
    the rail/reference cavities (between the facing plate faces: the dielectrics the 2D model's cavities have)."""
    board = _board()
    m, _ = _model(board)
    assert m.min_space == MIN_SPACE_M
    faces = _faces(board)
    assert m.cavities == [pytest.approx((faces["In2.Cu"][1], faces["In1.Cu"][0]))]
    cavities, _ = find_cavities(board, SPEC.net, SPEC.ref_net)
    ports, _, _ = find_ports(board, SPEC, cavities, ["C1"])
    assert build_fw_model(board, SPEC, ports, min_space=10e-6).min_space == 10e-6
