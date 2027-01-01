"""Decap mounting geometry (spec 6.4): pads, escape path, vias reaching the plane pair, depths.

Boards are built directly as model objects (as the other engine tests do via validation/cases.py).
Stackup: F.Cu | 0.2 mm | In1.Cu (GND plane) | 1.0 mm | In2.Cu (VDD plane) | 0.1 mm | B.Cu, copper 35 um.
Decap C1 is an 0402-like part on F.Cu at the origin: pad 1 (VDD) at x = -0.5 mm, pad 2 (GND) at x = +0.5 mm,
pads 0.6 mm (along the part) x 0.5 mm.
"""

import pytest
from cases import board_with
from emsolver.model import (
    Arc,
    CopperLayer,
    Dielectric,
    Footprint,
    Pad,
    Stackup,
    Track,
    Via,
    Zone,
)
from emsolver.pdn.mounting import mount_geometry, z_mid_mm
from emsolver.pdn.run import find_plane, plane_layers

MM = 1e-3
T = 35e-6
PLANES = ("In2.Cu", "In1.Cu")


def _stackup():
    return Stackup([CopperLayer("F.Cu", 0, T), CopperLayer("In1.Cu", 1, T), CopperLayer("In2.Cu", 2, T),
                    CopperLayer("B.Cu", 3, T)],
                   [Dielectric(0.2 * MM, 4.2, 0.02), Dielectric(1.0 * MM, 4.5, 0.02), Dielectric(0.1 * MM, 4.2, 0.02)])


def _ring(x0, y0, x1, y1):
    return [(x0 * MM, y0 * MM), (x1 * MM, y0 * MM), (x1 * MM, y1 * MM), (x0 * MM, y1 * MM)]


PLANE_ZONES = [Zone("VDD", "In2.Cu", [_ring(-20, -20, 20, 20)]), Zone("GND", "In1.Cu", [_ring(-20, -20, 20, 20)])]


def _decap(ref="C1", x=0.0, y=0.0, layer="F.Cu"):
    pads = [Pad(ref, "1", "VDD", (layer,), "rect", ((x - 0.5) * MM, y * MM), (0.6 * MM, 0.5 * MM), 0.0),
            Pad(ref, "2", "GND", (layer,), "rect", ((x + 0.5) * MM, y * MM), (0.6 * MM, 0.5 * MM), 0.0)]
    return pads, Footprint(ref, "100n", "Capacitor_SMD:C_0402_1005Metric", layer, (x * MM, y * MM), 0.0)


def _via(net, x, y, span=("F.Cu", "B.Cu")):
    return Via(net, (x * MM, y * MM), 0.45 * MM, 0.2 * MM, span)


def _track(net, a, b, w=0.3, layer="F.Cu"):
    return Track(layer, net, (a[0] * MM, a[1] * MM), (b[0] * MM, b[1] * MM), w * MM)


def _flat(path):
    return [c for p in path for c in p]


def _board(pads, fps, tracks=(), vias=(), zones=()):
    return board_with(pads=pads, footprints=fps, tracks=tracks, vias=vias, zones=[*PLANE_ZONES, *zones],
                      stackup=_stackup())


def _basic(**kw):
    """C1 with a 1.0 mm VDD track from pad 1's centre (-x) to a via, and a GND via in pad 2."""
    pads, fp = _decap()
    tracks = [_track("VDD", (-0.5, 0), (-1.5, 0))]
    vias = [_via("VDD", -1.5, 0), _via("GND", 0.5, 0)]
    return _board(pads, [fp], tracks, vias, **kw)


def test_plane_layers_agrees_with_find_plane(demo_board, demo_spec, demo_plane):
    layers = plane_layers(demo_board, demo_spec.net, demo_spec.ref_net)
    assert layers is not None and layers[0] != layers[1]
    st = demo_board.stackup
    assert st.z_between(*layers) == pytest.approx(demo_plane.d)
    b = _basic()
    assert plane_layers(b, "VDD", "GND") == PLANES
    assert find_plane(b, "VDD", "GND", "C1")[0] is not None
    assert plane_layers(b, "VDD", "NOPE") is None and plane_layers(b, "NOPE", "GND") is None


def test_via_in_pad_zero_escape():
    g, why = mount_geometry(_basic(), "C1", "VDD", "GND", PLANES)
    assert why is None
    assert g.ref == "C1" and g.side_layer == "F.Cu" and g.plane_layers == PLANES
    assert g.ret.pad == "C1.2" and g.ret.net == "GND"
    assert g.ret.escape_m == 0.0
    assert g.ret.vias == (1,) and g.ret.holes == ()
    assert g.ret.escape_width_m == pytest.approx(0.5 * MM)  # pad width across the part's axis
    # path: pad centre (= via centre) -> down to the reference plane (In1.Cu)
    st = _stackup()
    assert _flat(g.ret.path_mm) == pytest.approx([0.5, 0.0, z_mid_mm(st, "F.Cu"), 0.5, 0.0, z_mid_mm(st, "In1.Cu")])


def test_short_escape_length():
    g, why = mount_geometry(_basic(), "C1", "VDD", "GND", PLANES)
    assert why is None
    pad_half_len = 0.3 * MM
    assert g.rail.pad == "C1.1" and g.rail.net == "VDD"
    assert g.rail.escape_m == pytest.approx(1.0e-3 - pad_half_len, abs=1e-5)
    assert g.rail.escape_width_m == pytest.approx(0.3 * MM)
    assert g.rail.vias == (0,)
    st = _stackup()
    zf, zp = z_mid_mm(st, "F.Cu"), z_mid_mm(st, "In2.Cu")
    assert _flat(g.rail.path_mm) == pytest.approx([-0.5, 0, zf, -1.5, 0, zf, -1.5, 0, zp])
    assert g.depth_m == pytest.approx(st.z_between("F.Cu", "In1.Cu"))  # nearer plane: GND on In1
    assert g.pair_h_m == pytest.approx(st.z_between("F.Cu", "In2.Cu"))


def test_bottom_side_decap_uses_bottom_depth():
    pads, fp = _decap(layer="B.Cu")
    b = _board(pads, [fp], [_track("VDD", (-0.5, 0), (-1.5, 0), layer="B.Cu")],
               [_via("VDD", -1.5, 0), _via("GND", 0.5, 0)])
    g, why = mount_geometry(b, "C1", "VDD", "GND", PLANES)
    assert why is None and g.side_layer == "B.Cu"
    st = _stackup()
    assert g.depth_m == pytest.approx(st.z_between("B.Cu", "In2.Cu"))  # 0.1 mm, not the top's 0.2 mm
    assert g.depth_m == pytest.approx(0.1 * MM)
    assert g.pair_h_m == pytest.approx(st.z_between("B.Cu", "In1.Cu"))
    assert g.rail.escape_m == pytest.approx(0.7 * MM, abs=1e-5)
    assert g.ret.path_mm[0][2] == pytest.approx(z_mid_mm(st, "B.Cu"))


def test_far_via_not_locally_connected():
    pads, fp = _decap()
    tracks = [_track("VDD", (-0.5, 0), (-6.5, 0)), _track("VDD", (-6.5, 0), (-6.5, -5.3))]  # 5.7 + 5.3 = 11 mm
    b = _board(pads, [fp], tracks, [_via("VDD", -6.5, -5.3), _via("GND", 0.5, 0)])
    g, why = mount_geometry(b, "C1", "VDD", "GND", PLANES)
    assert g is None
    assert why == "not locally connected: no via to In2.Cu within 10 mm of C1.1"
    # the same route at 9 mm is found, along both segments
    tracks = [_track("VDD", (-0.5, 0), (-6.5, 0)), _track("VDD", (-6.5, 0), (-6.5, -3.3))]
    b = _board(pads, [fp], tracks, [_via("VDD", -6.5, -3.3), _via("GND", 0.5, 0)])
    g, why = mount_geometry(b, "C1", "VDD", "GND", PLANES)
    assert why is None and g.rail.escape_m == pytest.approx(9.0 * MM, abs=1e-5)
    assert len(g.rail.path_mm) == 4


def test_via_not_reaching_plane_is_skipped():
    pads, fp = _decap()
    # a blind F.Cu-In1.Cu VDD via in the pad does not reach the VDD plane on In2.Cu; the through via does
    vias = [_via("VDD", -0.5, 0, ("F.Cu", "In1.Cu")), _via("VDD", -1.5, 0), _via("GND", 0.5, 0)]
    b = _board(pads, [fp], [_track("VDD", (-0.5, 0), (-1.5, 0))], vias)
    g, why = mount_geometry(b, "C1", "VDD", "GND", PLANES)
    assert why is None and g.rail.vias == (1,) and g.rail.escape_m == pytest.approx(0.7 * MM, abs=1e-5)


def test_shared_via_both_decaps():
    p1, f1 = _decap("C1", x=0.0)
    p2, f2 = _decap("C2", x=0.0, y=2.0)
    tracks = [_track("VDD", (-0.5, 0), (-1.5, 1.0)), _track("VDD", (-0.5, 2.0), (-1.5, 1.0))]
    vias = [_via("VDD", -1.5, 1.0), _via("GND", 0.5, 0), _via("GND", 0.5, 2.0)]
    b = _board([*p1, *p2], [f1, f2], tracks, vias)
    g1, w1 = mount_geometry(b, "C1", "VDD", "GND", PLANES)
    g2, w2 = mount_geometry(b, "C2", "VDD", "GND", PLANES)
    assert w1 is None and w2 is None
    assert g1.rail.vias == (0,) and g2.rail.vias == (0,)
    assert g1.rail.escape_m == pytest.approx(g2.rail.escape_m) and g1.rail.escape_m > 0
    assert g1.ret.vias == (1,) and g2.ret.vias == (2,)


def test_no_plane_pair_reason():
    assert mount_geometry(_basic(), "C1", "VDD", "GND", None) == (None, "no plane pair for this rail")


def test_not_a_decap_reason():
    b = _basic()
    g, why = mount_geometry(b, "C9", "VDD", "GND", PLANES)
    assert g is None and "C9" in why and "not a 2-pad part" in why
    g, why = mount_geometry(b, "C1", "VDD", "AGND", PLANES)
    assert g is None and "C1" in why and "VDD" in why and "AGND" in why


def test_two_vias_per_pad_listed():
    pads, fp = _decap()
    # pad 1: one track forking to two vias at equal distance; pad 2: two vias in the pad
    tracks = [_track("VDD", (-0.5, 0), (-1.2, 0)), _track("VDD", (-1.2, 0), (-1.2, -0.6)),
              _track("VDD", (-1.2, 0), (-1.2, 0.6))]
    vias = [_via("VDD", -1.2, -0.6), _via("VDD", -1.2, 0.6), _via("GND", 0.4, 0), _via("GND", 0.6, 0)]
    b = _board(pads, [fp], tracks, vias)
    g, why = mount_geometry(b, "C1", "VDD", "GND", PLANES)
    assert why is None
    assert g.rail.vias == (0, 1)
    assert g.rail.escape_m == pytest.approx((0.4 + 0.6) * MM, abs=1e-5)
    assert g.rail.escapes_m == pytest.approx(((0.4 + 0.6) * MM,) * 2, abs=1e-5)
    assert g.ret.vias == (2, 3) and g.ret.escape_m == 0.0 and g.ret.escapes_m == (0.0, 0.0)


def test_pour_connected_via():
    pads, fp = _decap()
    # GND pour on F.Cu touching pad 2, with a GND via 2.5 mm from the part centre; a second GND pour polygon
    # (not touching the pad) holds a nearer via that must not count.
    pour = Zone("GND", "F.Cu", [_ring(0.2, -1.0, 4.0, 1.0), _ring(0.2, 1.5, 1.2, 2.5)])
    vias = [_via("VDD", -0.5, 0), _via("GND", 2.5, 0), _via("GND", 0.7, 2.0)]
    b = _board(pads, [fp], (), vias, zones=[pour])
    g, why = mount_geometry(b, "C1", "VDD", "GND", PLANES)
    assert why is None
    assert g.ret.vias == (1,)
    assert g.ret.escape_m == pytest.approx((2.5 - 0.8) * MM, abs=1e-6)  # pad edge at x = 0.8 mm
    assert g.ret.escape_width_m == pytest.approx(0.5 * MM)  # pad width across the +x direction
    st = _stackup()
    assert _flat(g.ret.path_mm) == pytest.approx(_flat(((0.5, 0, z_mid_mm(st, "F.Cu")), (2.5, 0, z_mid_mm(st, "F.Cu")),
                                                        (2.5, 0, z_mid_mm(st, "In1.Cu")))))
    # the 10 mm cut applies to pour vias too
    far = Zone("GND", "F.Cu", [_ring(0.2, -1.0, 12.0, 1.0)])
    b = _board(pads, [fp], (), [_via("VDD", -0.5, 0), _via("GND", 11.5, 0)], zones=[far])
    g, why = mount_geometry(b, "C1", "VDD", "GND", PLANES)
    assert g is None and why == "not locally connected: no via to In1.Cu within 10 mm of C1.2"


def test_teardrop_is_not_a_pour():
    """A via inside a teardrop is reached along its track, with the track's width, not across a pour."""
    pads, fp = _decap()
    vias = [_via("VDD", -0.5, 0), _via("GND", 1.6, 0.2)]
    tear = Zone("GND", "F.Cu", [_ring(0.6, -0.25, 1.6, 0.25)], teardrops=frozenset({0}))
    g, why = mount_geometry(_board(pads, [fp], [_track("GND", (0.5, 0), (1.2, 0), 0.2), _track("GND", (1.2, 0), (1.6, 0.2), 0.2)],
                                   vias, zones=[tear]),
                            "C1", "VDD", "GND", PLANES)
    assert why is None and g.ret.vias == (1,)
    assert g.ret.escape_width_m == pytest.approx(0.2 * MM)


def test_plated_pad_counts_as_via():
    pads, fp = _decap()
    tht = Pad("J1", "3", "VDD", ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"), "circle", (-1.5 * MM, 0.0), (1.0 * MM, 1.0 * MM),
              0.0, drill=0.6 * MM)
    b = _board([*pads, tht], [fp], [_track("VDD", (-0.5, 0), (-1.5, 0))], [_via("GND", 0.5, 0)])
    g, why = mount_geometry(b, "C1", "VDD", "GND", PLANES)
    assert why is None
    assert g.rail.vias == () and g.rail.holes == ("J1.3",)
    assert g.rail.escape_m == pytest.approx(0.7 * MM, abs=1e-5)
    assert g.rail.escapes_m == pytest.approx((0.7 * MM,), abs=1e-5)


def test_multipart_custom_pad():
    """A custom pad of two disjoint copper islands is a MultiPolygon: no crash, width over all its parts."""
    pads, fp = _decap()
    parts = (((( -0.3 * MM, -0.25 * MM), (-0.05 * MM, -0.25 * MM), (-0.05 * MM, 0.25 * MM), (-0.3 * MM, 0.25 * MM)),),
             (((0.05 * MM, -0.25 * MM), (0.3 * MM, -0.25 * MM), (0.3 * MM, 0.25 * MM), (0.05 * MM, 0.25 * MM)),))
    gnd = Pad("C1", "2", "GND", ("F.Cu",), "custom", (0.5 * MM, 0.0), (0.6 * MM, 0.5 * MM), 0.0, custom=parts)
    b = _board([pads[0], gnd], [fp], [_track("VDD", (-0.5, 0), (-1.5, 0))], [_via("VDD", -1.5, 0), _via("GND", 0.7, 0)])
    g, why = mount_geometry(b, "C1", "VDD", "GND", PLANES)
    assert why is None
    assert g.ret.vias == (1,) and g.ret.escape_m == 0.0
    assert g.ret.escape_width_m == pytest.approx(0.5 * MM)


def test_via_overlapping_pad_edge_reached_directly():
    """A via whose disk overlaps the pad but whose centre is outside it: reached with no track (KiCad connects it);
    escape = pad edge to via centre."""
    pads, fp = _decap()
    b = _board(pads, [fp], [_track("VDD", (-0.5, 0), (-1.5, 0))], [_via("VDD", -1.5, 0), _via("GND", 0.95, 0)])
    g, why = mount_geometry(b, "C1", "VDD", "GND", PLANES)
    assert why is None
    assert g.ret.vias == (1,)
    assert g.ret.escape_m == pytest.approx(0.15 * MM, abs=1e-9)  # pad edge at 0.8 mm, via centre at 0.95 mm
    assert g.ret.path_mm[0][:2] == pytest.approx((0.5, 0.0)) and g.ret.path_mm[1][:2] == pytest.approx((0.95, 0.0))


def test_t_junction_branch_connected():
    """A track pad -> (-3, 0) (no via at its end) and a branch from (-2, 0), mid-segment, to a via."""
    pads, fp = _decap()
    tracks = [_track("VDD", (-0.5, 0), (-3, 0)), _track("VDD", (-2, 0), (-2, -1.5), w=0.25)]
    b = _board(pads, [fp], tracks, [_via("VDD", -2, -1.5), _via("GND", 0.5, 0)])
    g, why = mount_geometry(b, "C1", "VDD", "GND", PLANES)
    assert why is None
    assert g.rail.vias == (0,)
    assert g.rail.escape_m == pytest.approx((1.2 + 1.5) * MM, abs=1e-6)  # pad edge -0.8 -> -2, then the branch
    assert g.rail.escape_width_m == pytest.approx(0.25 * MM)
    assert [p[:2] for p in g.rail.path_mm[:-1]] == [pytest.approx(p) for p in ((-0.5, 0), (-2, 0), (-2, -1.5))]
    # the branch's end lands inside the main track's copper, 0.1 mm off its centreline (width 0.3 mm)
    tracks = [_track("VDD", (-0.5, 0), (-3, 0)), _track("VDD", (-2, 0.1), (-2, -1.5), w=0.25)]
    b = _board(pads, [fp], tracks, [_via("VDD", -2, -1.5), _via("GND", 0.5, 0)])
    g, why = mount_geometry(b, "C1", "VDD", "GND", PLANES)
    assert why is None and g.rail.vias == (0,)
    assert g.rail.escape_m == pytest.approx((1.2 + 1.6) * MM, abs=1e-6)


def test_via_grouping_within_one_via_diameter():
    """Targets are grouped only within one via diameter (0.45 mm) of the nearest, each with its own escape."""
    pads, fp = _decap()
    pour = Zone("GND", "F.Cu", [_ring(0.2, -1.0, 4.0, 1.0)])
    # GND: in pad (0), 0.3 mm (1.1 mm: in), 0.6 mm (1.4 mm: out)
    vias = [_via("VDD", -0.5, 0), _via("GND", 1.4, 0), _via("GND", 0.5, 0), _via("GND", 1.1, 0)]
    b = _board(pads, [fp], (), vias, zones=[pour])
    g, why = mount_geometry(b, "C1", "VDD", "GND", PLANES)
    assert why is None
    assert g.ret.vias == (2, 3)  # nearest first
    assert g.ret.escapes_m == pytest.approx((0.0, 0.3 * MM), abs=1e-9)
    assert g.ret.escape_m == 0.0


def test_at_most_four_targets_per_pad():
    pads, fp = _decap()
    vias = [_via("VDD", -0.5, 0)] + [_via("GND", x, 0) for x in (0.3, 0.4, 0.5, 0.6, 0.7)]
    g, why = mount_geometry(_board(pads, [fp], (), vias), "C1", "VDD", "GND", PLANES)
    assert why is None
    assert g.ret.vias == (1, 2, 3, 4) and g.ret.escapes_m == (0.0,) * 4


def test_ties_prefer_via_then_hole():
    """A via and a plated hole at the same escape: the via is the nearest (path), the hole is listed after it."""
    pads, fp = _decap()
    hole = Pad("J1", "3", "VDD", ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"), "circle", (-1.2 * MM, 0.6 * MM),
               (0.45 * MM, 0.45 * MM), 0.0, drill=0.2 * MM)
    tracks = [_track("VDD", (-0.5, 0), (-1.2, 0)), _track("VDD", (-1.2, 0), (-1.2, 0.6)),
              _track("VDD", (-1.2, 0), (-1.2, -0.6))]
    b = _board([hole, *pads], [fp], tracks, [_via("VDD", -1.2, -0.6), _via("GND", 0.5, 0)])
    g, why = mount_geometry(b, "C1", "VDD", "GND", PLANES)
    assert why is None
    assert g.rail.vias == (0,) and g.rail.holes == ("J1.3",)
    assert g.rail.escapes_m == pytest.approx((1.0 * MM, 1.0 * MM), abs=1e-5)
    assert g.rail.path_mm[-2][:2] == pytest.approx((-1.2, -0.6))


def test_pad_on_plane_layer_depth_zero():
    """2-layer board, VDD plane on F.Cu where the decap sits: depth_m == 0 means "mounted on a plane layer"."""
    st = Stackup([CopperLayer("F.Cu", 0, T), CopperLayer("B.Cu", 1, T)], [Dielectric(1.5 * MM, 4.5, 0.02)])
    pads, fp = _decap()
    zones = [Zone("VDD", "F.Cu", [_ring(-20, -20, 20, 20)]), Zone("GND", "B.Cu", [_ring(-20, -20, 20, 20)])]
    b = board_with(pads=pads, footprints=[fp], vias=[_via("GND", 0.5, 0)], zones=zones, stackup=st)
    g, why = mount_geometry(b, "C1", "VDD", "GND", ("F.Cu", "B.Cu"))
    assert why is None
    assert g.depth_m == 0.0 and g.pair_h_m == pytest.approx(1.5 * MM)
    assert g.rail.escape_m == 0.0 and g.rail.vias == () and g.rail.escapes_m == ()
    assert g.ret.vias == (0,) and g.ret.escapes_m == (0.0,)


def test_pad_on_plane_layer_invalid_fill_repaired():
    """A self-intersecting (bow-tie) fill ring is repaired before the pad-touches-fill test."""
    st = Stackup([CopperLayer("F.Cu", 0, T), CopperLayer("B.Cu", 1, T)], [Dielectric(1.5 * MM, 4.5, 0.02)])
    pads, fp = _decap()
    bowtie = [(-3 * MM, -3 * MM), (3 * MM, 3 * MM), (3 * MM, -3 * MM), (-3 * MM, 3 * MM)]  # crosses at the origin
    zones = [Zone("VDD", "F.Cu", [[(-1 * MM, -1 * MM), (0, -1 * MM), (0, 1 * MM), (-1 * MM, 1 * MM)], bowtie]),
             Zone("GND", "B.Cu", [_ring(-20, -20, 20, 20)])]
    b = board_with(pads=pads, footprints=[fp], vias=[_via("GND", 0.5, 0)], zones=zones, stackup=st)
    g, why = mount_geometry(b, "C1", "VDD", "GND", ("F.Cu", "B.Cu"))
    assert why is None and g.rail.escape_m == 0.0


def test_stackup_z_top_z_mid():
    st = _stackup()
    assert st.z_top("F.Cu") == 0.0
    assert st.z_top("In1.Cu") == pytest.approx(T + 0.2 * MM)
    assert st.z_top("B.Cu") == pytest.approx(3 * T + 1.3 * MM)
    assert st.z_mid("In2.Cu") == pytest.approx(st.z_top("In2.Cu") + T / 2)
    for a, b in (("F.Cu", "B.Cu"), ("In1.Cu", "In2.Cu"), ("F.Cu", "In1.Cu")):
        assert st.z_mid(b) - st.z_mid(a) == pytest.approx(st.z_center(a, b))
    assert z_mid_mm(st, "In1.Cu") == pytest.approx(st.z_mid("In1.Cu") * 1e3)


def test_arc_route():
    """A quarter-circle arc (radius 1 mm) from pad 1's edge to a via: escape = the arc length."""
    pads, fp = _decap()
    s = 0.5 ** 0.5
    arc = Arc("F.Cu", "VDD", (-0.8 * MM, 0.0), ((-0.8 - s) * MM, (-1 + s) * MM), (-1.8 * MM, -1.0 * MM), 0.3 * MM)
    b = board_with(pads=pads, footprints=[fp], arcs=[arc], vias=[_via("VDD", -1.8, -1.0), _via("GND", 0.5, 0)],
                   zones=PLANE_ZONES, stackup=_stackup())
    g, why = mount_geometry(b, "C1", "VDD", "GND", PLANES)
    assert why is None and g.rail.vias == (0,)
    assert g.rail.escape_m == pytest.approx(0.5 * 3.141592653589793 * MM, rel=1e-3)
    assert len(g.rail.path_mm) > 4  # the arc is discretised in the view path


def test_tht_decap_own_plated_pad_is_the_hole():
    layers = ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")
    pads = [Pad("C1", "1", "VDD", layers, "circle", (-1.25 * MM, 0.0), (1.6 * MM, 1.6 * MM), 0.0, drill=0.8 * MM),
            Pad("C1", "2", "GND", layers, "circle", (1.25 * MM, 0.0), (1.6 * MM, 1.6 * MM), 0.0, drill=0.8 * MM)]
    fp = Footprint("C1", "10u", "Capacitor_THT:C_Disc", "F.Cu", (0.0, 0.0), 0.0)
    g, why = mount_geometry(_board(pads, [fp]), "C1", "VDD", "GND", PLANES)
    assert why is None
    assert g.rail.holes == ("C1.1",) and g.rail.vias == () and g.rail.escape_m == 0.0 and g.rail.escapes_m == (0.0,)
    assert g.ret.holes == ("C1.2",) and g.ret.escape_m == 0.0


def _out_of_pad(x_mm: float, track: bool = True):
    """C1 with its GND via in pad 2 and its VDD via (0.45 mm pad, r 0.225 mm) at x_mm left of pad 1 (pad edge at
    -0.8 mm), on a 0.25 mm track from the pad edge when `track`."""
    pads, fp = _decap()
    tracks = [_track("VDD", (-0.8, 0), (x_mm, 0), w=0.25)] if track else []
    return _board(pads, [fp], tracks, [_via("VDD", x_mm, 0), _via("GND", 0.5, 0)])


def test_plane_model_escape_width_hands_over_at_the_tangency():
    """Final review I2 (M20d.15): a via whose pad overlaps the part's pad is reached directly; the plane model's
    search (group_max None) takes as its escape width the neck where the via's pad crosses the pad's edge, the chord
    2 sqrt(r_pad^2 - e^2), widened by a track that runs the same way and capped at the pad's width across: the track's
    width when the via's pad is tangent to the pad, as just beyond it. The legacy search keeps the pad's width."""
    from emsolver.pdn.mounting import GROUP_MAX, _pad_mount

    def widths(x_mm, track=True):
        b = _out_of_pad(x_mm, track)
        pad, other = (next(p for p in b.pads if p.number == n) for n in ("1", "2"))
        plane, legacy = (_pad_mount(b, pad, other, "F.Cu", "In2.Cu", group_max=g)[0] for g in (None, GROUP_MAX))
        assert plane.escape_m == legacy.escape_m and plane.path_mm == legacy.path_mm
        return plane.escape_width_m, legacy.escape_width_m

    r = 0.225
    for e in (0.05, 0.1, 0.15, 0.2):
        plane, legacy = widths(-0.8 - e)
        assert legacy == pytest.approx(0.5 * MM)  # the pad's width across the path: unchanged
        assert plane == pytest.approx(min(0.5, max(0.25, 2 * (r * r - e * e) ** 0.5)) * MM, rel=1e-6), e
    tangent, _ = widths(-0.8 - r)
    beyond, _ = widths(-0.8 - r - 0.05)
    assert tangent == pytest.approx(0.25 * MM, rel=1e-6) and beyond == pytest.approx(0.25 * MM, rel=1e-6)
    plane, legacy = widths(-0.8 - 0.1, track=False)  # no track: the chord alone
    assert plane == pytest.approx(2 * (r * r - 0.01) ** 0.5 * MM, rel=1e-6) and legacy == pytest.approx(0.5 * MM)
