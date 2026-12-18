"""Decap mounting inductance from geometry (spec 6.4): the closed-form loop model moves the right way.

Boards are built as model objects (validation/cases.py) and go through mount_geometry, so these tests cover the
geometry -> inductance chain. Stackup: F.Cu | depth | In1.Cu (GND plane) | 0.1 mm | In2.Cu (VDD plane) | 1.0 mm |
B.Cu, copper 35 um. Decap C1 on F.Cu at the origin: pad 1 (VDD) at x = -pitch/2, pad 2 (GND) at x = +pitch/2.
"""

import copy
import dataclasses
import json
import math

import numpy as np
import pytest
from cases import board_with
from emsolver.constants import MU0
from emsolver.model import CopperLayer, Dielectric, Footprint, Pad, Stackup, Track, Via, Zone
from emsolver.pdn import mounting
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


# ---- fix round 1: fail-closed validation, coincident targets, inconsistent PadMount, via spacing -----------------


def _validated_with(monkeypatch, doc_or_exc):
    """mount_l_validated() with load_cases() returning `doc_or_exc` (or raising it), cache cleared around."""

    def fake():
        if isinstance(doc_or_exc, BaseException):
            raise doc_or_exc
        return doc_or_exc

    monkeypatch.setattr(mounting, "load_cases", fake)
    mounting.mount_l_validated.cache_clear()
    try:
        return mounting.mount_l_validated()
    finally:
        monkeypatch.undo()
        mounting.mount_l_validated.cache_clear()


def _doc():
    return copy.deepcopy(mounting.load_cases())


def _case(doc, name):
    return next(c for c in doc["cases"] if c["geometry"]["name"] == name)


def test_validated_missing_file(monkeypatch):
    monkeypatch.setattr(mounting, "CASES_FILE", "no_such_mount_l_cases.json")
    mounting.mount_l_validated.cache_clear()
    try:
        ok, why = mounting.mount_l_validated()
    finally:
        monkeypatch.undo()
        mounting.mount_l_validated.cache_clear()
    assert not ok and "unreadable" in why


def test_validated_corrupt_json(monkeypatch):
    ok, why = _validated_with(monkeypatch, json.JSONDecodeError("Expecting value", '{"cases": [', 11))
    assert not ok and "unreadable" in why


@pytest.mark.parametrize("bad", [float("nan"), 0.0, -2.6e-10, float("inf"), "x", None])
def test_validated_bad_reference(monkeypatch, bad):
    doc = _doc()
    _case(doc, "short_escape")["reference_h"] = bad
    ok, why = _validated_with(monkeypatch, doc)
    assert not ok
    assert why.startswith("case short_escape: "), why


def test_validated_zero_escape_width(monkeypatch):
    doc = _doc()
    _case(doc, "long_escape")["geometry"]["escape_w_mm"] = 0.0
    ok, why = _validated_with(monkeypatch, doc)
    assert not ok
    assert why.startswith("case long_escape: "), why


@pytest.mark.parametrize("tol", [5, 0.21, "0.2x", None])
def test_validated_rejects_loose_or_bad_tolerance(monkeypatch, tol):
    doc = _doc()
    for c in doc["cases"]:
        c["reference_h"] *= 1.5  # every case now ~ -30 %: only a loosened tolerance would pass it
    doc["tolerance"] = tol
    ok, why = _validated_with(monkeypatch, doc)
    assert not ok, why


def test_validated_tolerance_is_hard_coded(monkeypatch):
    """A JSON tolerance tighter than 0.20 is fine; the check still uses 0.20 (TOL in code)."""
    doc = _doc()
    doc["tolerance"] = 0.20
    assert _validated_with(monkeypatch, doc)[0]
    assert mounting.TOL == 0.20


def test_validated_single_case(monkeypatch):
    doc = _doc()
    doc["cases"] = [_case(doc, "short_escape")]
    ok, why = _validated_with(monkeypatch, doc)
    assert not ok
    assert "via_in_pad" in why and "long_escape" in why, why


@pytest.mark.parametrize("cases", [[], None, "x"])
def test_validated_no_cases(monkeypatch, cases):
    doc = _doc()
    doc["cases"] = cases
    assert not _validated_with(monkeypatch, doc)[0]


def test_validated_unexpected_error_is_caught(monkeypatch):
    def boom(g, body):
        raise np.linalg.LinAlgError("Singular matrix")

    monkeypatch.setattr(mounting, "mount_inductance", boom)
    mounting.mount_l_validated.cache_clear()
    try:
        ok, why = mounting.mount_l_validated()
    finally:
        monkeypatch.undo()
        mounting.mount_l_validated.cache_clear()
    assert not ok and why.startswith("case "), why
    assert "LinAlgError" in why


def test_via_stacked_on_via_in_pad_does_not_crash():
    """Two same-net vias at the same spot (a via stacked on a via-in-pad): one branch, same L as one via."""
    one = _l(_mount())
    g = _mount(extra_vias=[("VDD", -0.5, 0.0), ("GND", 0.5, 0.0)])
    assert len(g.rail.vias) == 2 and len(g.ret.vias) == 2
    two = _l(g)
    assert math.isfinite(two.total_h) and two.total_h > 0
    assert two.total_h == pytest.approx(one.total_h, rel=1e-9)


def test_via_on_plated_hole_does_not_crash():
    """A via on a same-net plated hole (same centre, same barrel): merged into one branch, finite L."""
    g = _mount()
    rail = dataclasses.replace(g.rail, holes=("J1.1",), escapes_m=(*g.rail.escapes_m, 0.0),
                               targets_m=(*g.rail.targets_m, g.rail.targets_m[0]))
    m = _l(dataclasses.replace(g, rail=rail))
    assert math.isfinite(m.total_h) and m.total_h == pytest.approx(_l(g).total_h, rel=1e-9)


def test_coincident_targets_keep_shortest_escape():
    """Same-net targets within one barrel radius merge into one branch with the shortest escape."""
    g = _mount(escape_mm=1.0)
    t, e = g.rail.targets_m[0], g.rail.escapes_m[0]
    rail = dataclasses.replace(g.rail, vias=(*g.rail.vias, 99), escapes_m=(e, e + 3e-3),
                               targets_m=(t, (t[0], t[1] + 0.5 * t[2], t[2])))
    assert _l(dataclasses.replace(g, rail=rail)).total_h == pytest.approx(_l(g).total_h, rel=1e-9)


def test_pad_with_vias_but_no_targets_is_rejected():
    """targets_m must be parallel to escapes_m: a PadMount with vias but no targets is not 'on the plane layer'."""
    g = _mount(escape_mm=0.5)
    bad = dataclasses.replace(g, rail=dataclasses.replace(g.rail, targets_m=()))
    with pytest.raises(ValueError, match="targets_m"):
        _l(bad)


def test_wider_via_spacing_raises_l():
    """Only the via positions move (escapes, pads, depth unchanged): rail and return vias further apart -> more L."""
    g = _mount(escape_mm=1.0)
    base = _l(g)

    def shifted(p, dx):
        return dataclasses.replace(p, targets_m=tuple((x + dx, y, r) for x, y, r in p.targets_m))

    wide = _l(dataclasses.replace(g, rail=shifted(g.rail, -0.5e-3), ret=shifted(g.ret, 0.5e-3)))
    assert wide.via_h > base.via_h
    assert wide.total_h > base.total_h
    assert wide.surface_h == pytest.approx(base.surface_h, rel=0.05)
