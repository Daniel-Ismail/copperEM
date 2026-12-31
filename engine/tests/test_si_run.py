"""Impedance, delay, broken planes and plane changes on small boards worked out by hand."""

import math
from dataclasses import replace

import pytest
from emsolver.constants import C0
from emsolver.model import SolderMask
from emsolver.si.run import run_si
from emsolver.si.spec import SiError, SiSpec, si_from_dict
from si_boards import FULL, MM, board, four, pad, planes, track, via, zone


def spec(**kw) -> SiSpec:
    return si_from_dict(kw)


def single(*nets, ohm=50, tol=10, **kw):
    return {"label": "t", "kind": "single", "ohm": ohm, "tol_pct": tol, "nets": list(nets), **kw}


def diff(*pairs, ohm=100, tol=10, **kw):
    return {"label": "t", "kind": "diff", "ohm": ohm, "tol_pct": tol, "pairs": [list(p) for p in pairs], **kw}


def straight(**kw):
    return board([pad("U1", 0, 0), pad("U2", 20, 0)], [track(0, 0, 20, 0)], **kw)


def test_a_straight_trace_has_one_impedance_and_its_delay():
    r = run_si(straight(), spec(targets=[single("A")]))
    s = r.signals[0]
    free = [p for p in s.pieces if not p.in_pad]
    assert len(r.sections) == 1
    assert len({p.z_single for p in free}) == 1 and 45 < free[0].z_single < 65
    assert sum(p.length for p in s.pieces) == pytest.approx(20 * MM)
    line = r.line(free[0])
    t = s.travel("", "")
    assert t.delay == pytest.approx(20 * MM * math.sqrt(line.eps_eff) / C0, rel=1e-9)
    assert t.path.length == pytest.approx(20 * MM) and not s.breaks and not s.changes and not s.unreached


def test_pieces_inside_the_nets_own_pads_have_no_impedance():
    s = run_si(straight(), spec(targets=[single("A")])).signals[0]
    assert sum(p.length for p in s.pieces if p.in_pad) == pytest.approx(0.4 * MM, abs=0.26 * MM)
    assert all(p.z_single is None and p.delay > 0 for p in s.pieces if p.in_pad)


def test_a_pair_is_solved_together():
    b = board([pad("U1", 0, 0), pad("U1", 0, 0.3, "B", number="2"), pad("U2", 20, 0), pad("U2", 20, 0.3, "B", number="2")],
              [track(0, 0, 20, 0), track(0, 0.3, 20, 0.3, "B")])
    r = run_si(b, spec(targets=[diff(("A", "B"))]))
    a, c = ([p for p in r.signal(n).pieces if p.coupled] for n in "AB")
    assert len(r.sections) == 1  # one half is the other's mirror image
    assert a[0].z_diff == pytest.approx(c[0].z_diff) and a[0].z_diff < 2 * a[0].z_single
    assert r.signal("A").travels[0].delay == pytest.approx(r.signal("B").travels[0].delay, rel=1e-9)


def test_a_pair_far_apart_counts_twice_its_single_impedance():
    b = board([pad("U1", 0, 0), pad("U1", 0, 5, "B", number="2"), pad("U2", 20, 0), pad("U2", 20, 5, "B", number="2")],
              [track(0, 0, 20, 0), track(0, 5, 20, 5, "B")])
    p = next(p for p in run_si(b, spec(targets=[diff(("A", "B"))])).signals[0].pieces if not p.in_pad)
    assert not p.coupled and p.z_diff == pytest.approx(2 * p.z_single)


def split(a, b, net="GND"):
    return [zone(net, "In1.Cu", (-10, -20, a, 20), (b, -20, 40, 20)), zone("GND", "In2.Cu", FULL)]


def test_a_slot_across_the_trace_is_a_break():
    s = run_si(straight(zones=split(9, 11.4)), spec(targets=[single("A")])).signals[0]
    (b,) = s.breaks
    assert b.net == "A" and b.layer == "F.Cu" and b.at == (pytest.approx(10.2 * MM, abs=1e-6), 0)
    assert b.length == pytest.approx(2.4 * MM, abs=1e-6)


def test_a_narrow_slot_is_found_whatever_the_sample_step():
    """0.1 mm wide, less than one sample; square to the trace, so there is no copper beside it either."""
    (b,) = run_si(straight(zones=split(10.03, 10.13)), spec(targets=[single("A")])).signals[0].breaks
    assert b.length == pytest.approx(0.1 * MM, abs=1e-6)


def test_a_hole_the_trace_grazes_is_not_a_break():
    """0.4 mm wide antipad-like hole centred 0.05 mm off the trace: copper 0.15 mm beyond the trace edge on one side."""
    zones = [zone("GND", "In1.Cu", (-10, -20, 40, -0.15), (-10, 0.25, 40, 20), (-10, -0.15, 9.8, 0.25), (10.2, -0.15, 40, 0.25)),
             zone("GND", "In2.Cu", FULL)]
    assert not run_si(straight(zones=zones), spec(targets=[single("A")])).signals[0].breaks


def test_a_trace_that_never_had_a_near_plane_is_judged_against_its_own():
    """Only In2 has copper: it is that trace's normal reference, and no break."""
    assert not run_si(straight(zones=planes(("In2.Cu",))), spec(targets=[single("A")])).signals[0].breaks


def test_no_plane_at_all_is_one_long_break():
    b = straight(zones=[zone("GND", "In1.Cu", (0, 10, 5, 12))])
    s = run_si(b, spec(targets=[single("A")])).signals[0]
    (br,) = s.breaks
    assert br.length > 18 * MM


def through(extra=(), zones=None):
    return board([pad("U1", 0, 0), pad("U2", 20, 0, layers=("B.Cu",))],
                 [track(0, 0, 10, 0), track(10, 0, 20, 0, layer="B.Cu")], vias=[via(10, 0), *extra], zones=zones)


def test_a_layer_change_needs_a_ground_via_near_it():
    t = spec(targets=[single("A")])
    (c,) = run_si(through(), t).signals[0].changes
    assert c.at == (10 * MM, 0) and (c.before.layer, c.after.layer) == ("In1.Cu", "In2.Cu")
    assert "no GND via" in c.why
    assert run_si(through([via(13, 0, "GND")]), t).signals[0].changes  # 3 mm away: too far
    assert not run_si(through([via(11, 0, "GND")]), t).signals[0].changes


def test_a_change_to_another_nets_plane_always_warns():
    zones = [zone("GND", "In1.Cu", FULL), zone("+3V3", "In2.Cu", FULL)]
    (c,) = run_si(through([via(11, 0, "GND")], zones), spec(targets=[single("A")])).signals[0].changes
    assert "GND to +3V3" in c.why


def test_a_via_adds_its_barrel_delay():
    s = run_si(through(), spec(targets=[single("A")])).signals[0]
    t = s.travel("", "")
    barrel = four().z_center("F.Cu", "B.Cu")
    assert t.via_length == pytest.approx(barrel)
    assert t.delay == pytest.approx(sum(p.delay for p in s.pieces) + barrel * math.sqrt(4.2) / C0)


def test_package_length_and_delay_count():
    base = run_si(straight(), spec(targets=[single("A")]))
    v = base.layer_delay["F.Cu"]
    b = board([pad("U1", 0, 0, die_length=5 * MM), pad("U2", 20, 0, die_delay=30e-12)], [track(0, 0, 20, 0)])
    t = run_si(b, spec(targets=[single("A")])).signals[0].travel("", "")
    assert t.package == pytest.approx(5 * MM * v + 30e-12)
    assert t.delay == pytest.approx(base.signals[0].travel("", "").delay + t.package)


def test_a_group_with_named_ends_takes_those_pins():
    b = board([pad("U1", 0, 0), pad("U2", 20, 0), pad("R1", 8, 0), pad("U1", 0, 5, "B", number="2"), pad("U2", 20, 5, "B", number="2")],
              [track(0, 0, 20, 0), track(0, 5, 20, 5, "B")])
    r = run_si(b, spec(groups=[{"name": "g", "limit": 1, "unit": "mm", "nets": ["A", "B"], "start": "U1", "end": "R1"}]))
    assert r.signal("A").travel("U1", "R1").path.length == pytest.approx(8 * MM)
    assert r.signal("B").travel("U1", "R1") is None


def test_a_series_part_joins_two_nets():
    b = board([pad("U1", 0, 0), pad("R1", 9.5, 0), pad("R1", 10.5, 0, "B", number="2"), pad("U2", 20, 0, "B")],
              [track(0, 0, 9.5, 0), track(10.5, 0, 20, 0, "B")])
    r = run_si(b, spec(targets=[single("A")], series=["R1"]))
    assert r.signals[0].nets == ("A", "B")
    t = r.signals[0].travel("", "")
    assert {t.path.start.ref, t.path.end.ref} == {"U1", "U2"} and t.path.length == pytest.approx(19 * MM, abs=1.1 * MM)


def test_a_pin_without_a_track_is_named():
    b = board([pad("U1", 0, 0), pad("U2", 20, 0), pad("U3", 30, 5)], [track(0, 0, 20, 0)])
    assert run_si(b, spec(targets=[single("A")])).signals[0].unreached == [("U3.1", "is not joined by a track")]


def test_a_trace_beside_another_signal_and_beside_itself():
    b = board([pad("U1", 0, 0), pad("U2", 20, 0)],
              [track(0, 0, 20, 0), track(5, 0.25, 9, 0.25, "X"), track(20, 0, 20, 0.35), track(20, 0.35, 12, 0.35)])
    ps = run_si(b, spec(targets=[single("A")])).signals[0].pieces
    near = [p for p in ps if p.beside]
    assert {p.beside[0] for p in near} == {"X"} and near[0].beside[1] == pytest.approx(0.1 * MM)
    assert sum(p.length for p in near) == pytest.approx(4 * MM, abs=0.3 * MM)
    assert sum(p.length for p in ps if p.folded) == pytest.approx(16 * MM, abs=1 * MM)


def test_ordinary_fab_variation_of_a_microstrip():
    """h +-10 % moves a 50 ohm microstrip about 6 %, w +-10 % about 4 %, eps +-5 % about 2 %: 6 to 9 % together."""
    assert 0.05 < run_si(straight(), spec(targets=[single("A")])).spread["A", "F.Cu"] < 0.09


def test_wrong_names_say_what_to_do():
    for kw, text in (({"targets": [single("Q")]}, "net Q is not on the board"), ({"targets": [single("GND")]}, "ground or supply"),
                     ({}, "no impedance target"), ({"targets": [single("A")], "series": ["U1"]}, "series part U1"),
                     ({"groups": [{"name": "g", "limit": 1, "unit": "ps", "nets": ["A", "GND"], "start": "U9"}]}, "part U9")):
        with pytest.raises(SiError, match=text):
            run_si(straight(), spec(**kw))


def test_an_assumed_mask_constant_is_said():
    mask = SolderMask(10e-6, 3.3, True)
    st = replace(four(), mask_top=mask, mask_bottom=mask)
    t = spec(targets=[single("A")])
    assert any("mask" in w and "3.3 assumed" in w for w in run_si(straight(stackup=st), t).warnings)
    t = spec(targets=[single("A")], mask_eps_r=3.8)
    assert not any("assumed" in w for w in run_si(straight(stackup=st), t).warnings)


def test_a_reference_at_the_edge_of_the_window_does_not_stop_the_run():
    """Only a pour on the trace's own layer, just inside the window: thinner dielectrics shrink the window past it."""
    for gap in (0.45, 0.5, 0.55, 0.6, 0.65):
        b = straight(zones=[zone("GND", "F.Cu", (-10, 0.075 + gap, 40, 5)), zone("GND", "In1.Cu", (-10, -20, 9, 20))])
        run_si(b, spec(targets=[single("A")]))
