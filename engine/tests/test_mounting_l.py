"""Decap mounting inductance from geometry (spec 6.4): the closed-form loop model moves the right way.

Boards are built as model objects (validation/cases.py) and go through mount_geometry, so these tests cover the
geometry -> inductance chain. Stackup: F.Cu | depth | In1.Cu (GND plane) | 0.1 mm | In2.Cu (VDD plane) | 1.0 mm |
B.Cu, copper 35 um. Decap C1 on F.Cu at the origin: pad 1 (VDD) at x = -pitch/2, pad 2 (GND) at x = +pitch/2.
"""

import math

import pytest
from cases import board_with
from emsolver.constants import MU0
from emsolver.model import CopperLayer, Dielectric, Footprint, Pad, Stackup, Track, Via, Zone
from emsolver.pdn.mounting import MountL, mount_geometry, mount_inductance, mount_l_validated, pad_pitch_m

MM = 1e-3
T = 35e-6
PLANES = ("In2.Cu", "In1.Cu")


def _stackup(depth_mm=0.2, cavity_mm=0.1):
    return Stackup([CopperLayer("F.Cu", 0, T), CopperLayer("In1.Cu", 1, T), CopperLayer("In2.Cu", 2, T),
                    CopperLayer("B.Cu", 3, T)],
                   [Dielectric(depth_mm * MM, 4.2, 0.02), Dielectric(cavity_mm * MM, 4.5, 0.02),
                    Dielectric(1.0 * MM, 4.2, 0.02)])


def _ring(x0, y0, x1, y1):
    return [(x0 * MM, y0 * MM), (x1 * MM, y0 * MM), (x1 * MM, y1 * MM), (x0 * MM, y1 * MM)]


def _via(net, x, y):
    return Via(net, (x * MM, y * MM), 0.45 * MM, 0.2 * MM, ("F.Cu", "B.Cu"))


def _mount(escape_mm=0.0, depth_mm=0.2, cavity_mm=0.1, direction=(1, 0), extra_vias=(), pitch_mm=1.0,
           pad_w_mm=0.5, pad_len_mm=0.6):
    """C1 with each pad escaping `escape_mm` from its outer edge along `direction` (rail pad mirrored in x) to one
    via (0: via-in-pad at the pad centre). extra_vias: more (net, x, y) vias."""
    h = pitch_mm / 2
    pads = [Pad("C1", "1", "VDD", ("F.Cu",), "rect", (-h * MM, 0.0), (pad_len_mm * MM, pad_w_mm * MM), 0.0),
            Pad("C1", "2", "GND", ("F.Cu",), "rect", (h * MM, 0.0), (pad_len_mm * MM, pad_w_mm * MM), 0.0)]
    fp = Footprint("C1", "100n", "Capacitor_SMD:C_0402_1005Metric", "F.Cu", (0.0, 0.0), 0.0)
    tracks, vias = [], []
    for net, sx in (("VDD", -1), ("GND", 1)):
        c = (sx * h, 0.0)
        if escape_mm == 0:
            vias.append(_via(net, *c))
            continue
        dx, dy = direction[0] * sx, direction[1]
        edge = pad_len_mm / 2 if dx else pad_w_mm / 2  # pad centre -> pad edge along the escape
        end = (c[0] + dx * (edge + escape_mm), c[1] + dy * (edge + escape_mm))
        tracks.append(Track("F.Cu", net, (c[0] * MM, c[1] * MM), (end[0] * MM, end[1] * MM), 0.25 * MM))
        vias.append(_via(net, *end))
    vias += [_via(*v) for v in extra_vias]
    zones = [Zone("VDD", "In2.Cu", [_ring(-20, -20, 20, 20)]), Zone("GND", "In1.Cu", [_ring(-20, -20, 20, 20)])]
    b = board_with(pads=pads, footprints=[fp], tracks=tracks, vias=vias, zones=zones,
                   stackup=_stackup(depth_mm, cavity_mm))
    g, why = mount_geometry(b, "C1", "VDD", "GND", PLANES)
    assert why is None, why
    return g


def _l(g) -> MountL:
    return mount_inductance(g, pad_pitch_m(g))


def test_parts_add_up_and_formula_cites_sources():
    m = _l(_mount(escape_mm=0.5))
    assert m.total_h == pytest.approx(m.surface_h + m.via_h)
    assert 50e-12 < m.surface_h and 50e-12 < m.via_h
    assert "Hammerstad" in m.formula and "Novak" in m.formula and "Swaminathan" in m.formula


def test_monotonic_escape():
    ls = [_l(_mount(escape_mm=e)).total_h for e in (0.5, 1.0, 2.0, 4.0)]
    assert ls == sorted(ls) and len(set(ls)) == 4


def test_monotonic_depth():
    ls = [_l(_mount(escape_mm=0.5, depth_mm=d)).total_h for d in (0.1, 0.2, 0.4)]
    assert ls == sorted(ls) and len(set(ls)) == 3


def test_monotonic_via_pitch():
    """Same escape length; outward escapes put the rail and return vias further apart than sideways ones."""
    side = _l(_mount(escape_mm=1.0, direction=(0, 1)))
    out = _l(_mount(escape_mm=1.0, direction=(1, 0)))
    assert out.total_h > side.total_h
    assert out.via_h > side.via_h


def test_more_vias_lower_l():
    one = _l(_mount())
    g2 = _mount(extra_vias=[("VDD", -0.5, 0.3), ("GND", 0.5, 0.3)])
    assert len(g2.rail.vias) == 2 and len(g2.ret.vias) == 2
    two = _l(g2)
    assert two.total_h < one.total_h
    assert two.via_h < one.via_h


def test_via_in_pad_less_than_escape():
    assert _l(_mount()).total_h < _l(_mount(escape_mm=0.3)).total_h


def test_dominant_named():
    assert _l(_mount(escape_mm=5.0)).dominant == "escape length"
    assert _l(_mount(depth_mm=0.1, cavity_mm=1.0)).dominant == "via count"
    # a long, narrow part over a deep plane: the loop under the body dominates
    assert _l(_mount(depth_mm=0.5, cavity_mm=0.05, pitch_mm=6.0, pad_w_mm=0.3)).dominant == "depth"


def test_via_pair_formula_single_pair():
    """Via-in-pad, the only via term: (mu0 h / pi) ln(s / r), h = pair_h_m, r = drill / 2 + plating."""
    g = _mount()
    m = _l(g)
    r = 0.1 * MM + 25e-6
    assert m.via_h == pytest.approx(MU0 / math.pi * g.pair_h_m * math.log(1.0 * MM / r), rel=1e-9)


def test_mounted_on_plane_layer_uses_pair_height():
    """depth_m == 0 (part on the plane layer): the surface loop height is pair_h_m, and L stays finite > 0."""
    st = Stackup([CopperLayer("F.Cu", 0, T), CopperLayer("B.Cu", 1, T)], [Dielectric(1.5 * MM, 4.5, 0.02)])
    pads = [Pad("C1", "1", "VDD", ("F.Cu",), "rect", (-0.5 * MM, 0.0), (0.6 * MM, 0.5 * MM), 0.0),
            Pad("C1", "2", "GND", ("F.Cu",), "rect", (0.5 * MM, 0.0), (0.6 * MM, 0.5 * MM), 0.0)]
    fp = Footprint("C1", "100n", "Capacitor_SMD:C_0402_1005Metric", "F.Cu", (0.0, 0.0), 0.0)
    zones = [Zone("GND", "F.Cu", [_ring(0.2, -10, 10, 10)]), Zone("VDD", "B.Cu", [_ring(-10, -10, 10, 10)])]
    b = board_with(pads=pads, footprints=[fp], vias=[_via("VDD", -1.3, 0)],
                   tracks=[Track("F.Cu", "VDD", (-0.5 * MM, 0.0), (-1.3 * MM, 0.0), 0.25 * MM)], zones=zones,
                   stackup=st)
    g, why = mount_geometry(b, "C1", "VDD", "GND", ("B.Cu", "F.Cu"))
    assert why is None and g.depth_m == 0
    m = _l(g)
    assert 0 < m.surface_h and 0 < m.via_h and math.isfinite(m.total_h)


def test_validated_message_names_the_failing_case(monkeypatch):
    from emsolver.pdn import mounting

    doc = mounting.load_cases()
    doc["cases"][1]["reference_h"] *= 0.5
    monkeypatch.setattr(mounting, "load_cases", lambda: doc)
    mounting.mount_l_validated.cache_clear()
    try:
        ok, why = mounting.mount_l_validated()
    finally:
        monkeypatch.undo()
        mounting.mount_l_validated.cache_clear()
    assert not ok
    assert why.startswith(f"case {doc['cases'][1]['geometry']['name']}: model ")
    assert " pH vs reference " in why and why.endswith("%)")
    assert mount_l_validated()[0]
