"""Full-wave geometry (spec §6.2): the rail and reference copper only, the stack, and the §4.2 pad ports with their
PEC straps, in the 2D model's port order.

Boards from validation/cases.py: plane_pair_board, GND In1 / VDD In2 0.2 mm apart on a 4-layer stack, every pin a
0.5 mm square pad with a through via in it (0.4 mm via pad, 0.2 mm drill). z is up, 0 at the bottom face of B.Cu.
"""

from __future__ import annotations

import math
from dataclasses import replace

import pytest
from cases import plane_pair_board
from shapely.geometry import LineString, Point, box

from emsolver.constants import PLATING_DEFAULT_M
from emsolver.model import Pad, Track, Via, Zone
from emsolver.pdn.fullwave import FullwaveError
from emsolver.pdn.fullwave.geometry import STRAP_GAP_M, STRAP_HOLE_M, FwModel, antipad_half, build_fw_model, via_side
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.ports import ANTIPAD_FALLBACK_M, find_ports
from emsolver.project import RailSpec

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
    """U1's VDD and GND pads sit on crossing diagonals: no strap in the pad plane can tie one net without touching the
    other. The rail strap is a sheet STRAP_GAP_M above the pads with a hole around each GND post, the reference strap
    a sheet twice as high, and the port runs between them (z) above a VDD post."""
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
