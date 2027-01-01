"""The sign-off rules on small boards."""

import math
from dataclasses import replace

import pytest
from emsolver.si.judge import judge, reflection
from emsolver.si.run import run_si
from emsolver.si.spec import si_from_dict
from si_boards import FULL, MM, board, four, pad, track, via, zone


def check(b, **kw):
    r = run_si(b, si_from_dict(kw))
    return r, judge(b, r)


def single(*nets, ohm=50.0, tol=10.0, confirmed=True, **kw):
    return {"label": "T", "kind": "single", "ohm": ohm, "tol_pct": tol, "nets": list(nets), "confirmed": confirmed, **kw}


def straight(**kw):
    return board([pad("U1", 0, 0), pad("U2", 20, 0)], [track(0, 0, 20, 0)], **kw)


def z_of(b):
    return next(p.z_single for p in run_si(b, si_from_dict({"targets": [single("A")]})).signals[0].pieces if not p.in_pad)


def rules(v):
    return [f.rule for f in v.findings]


def test_pass_warn_and_fail_by_where_the_value_lies():
    z = z_of(straight())
    for ohm, tol, status in ((z, 15, "pass"), (z * 1.07, 10, "warn"), (z * 1.2, 10, "fail"), (z / 1.2, 10, "fail")):
        c = check(straight(), targets=[single("A", ohm=ohm, tol=tol)])[1].checks[0]
        assert c.status == status and c.z_mean == pytest.approx(z)


def test_a_fail_names_the_direction_and_the_value():
    z = z_of(straight())
    f = check(straight(), targets=[single("A", ohm=z / 1.2)])[1].findings[0]
    assert f.id == "SI-001" and f.severity == "fail" and f.fix.startswith("Widen") and f"{z:.1f}" in f.why
    assert check(straight(), targets=[single("A", ohm=z * 1.2)])[1].findings[0].fix.startswith("Narrow")


def test_nothing_is_signed_off_that_cannot_be_trusted():
    z = z_of(straight())
    ok = {"targets": [single("A", ohm=z, tol=15)]}
    assert check(straight(), **ok)[1].signed
    live = replace(straight(), live=True)
    for b, kw, text in ((live, ok, "running KiCad"), (straight(stackup=replace(four(), assumed=True)), ok, "no stackup"),
                        (straight(), {"targets": [single("A", ohm=z, tol=15, confirmed=False)]}, "not confirmed")):
        v = check(b, **kw)[1]
        assert v.checks[0].passed and v.checks[0].status == "held" and not v.signed
        assert text in " ".join(v.checks[0].held)


def test_an_unsettled_mesh_holds():
    b = straight()
    r = run_si(b, si_from_dict({"targets": [single("A", ohm=z_of(b), tol=15)]}))
    r.solved[0] = replace(r.solved[0], converged=False)
    assert judge(b, r).checks[0].status == "held"


def slotted():
    return straight(zones=[zone("GND", "In1.Cu", (-10, -20, 9, 20), (11, -20, 40, 20)), zone("GND", "In2.Cu", FULL)])


def test_a_broken_plane_holds_until_it_is_accepted_there():
    t = [single("A", ohm=z_of(straight()), tol=15)]
    v = check(slotted(), targets=t)[1]
    assert v.checks[0].status == "held" and "SI-PLANE" in rules(v)
    place = {"net": "A", "layer": "F.Cu", "x_mm": 10.0, "y_mm": 0.0, "length_mm": 2.0, "reason": "slow"}
    v = check(slotted(), targets=t, accepted=[place])[1]
    assert v.signed and [r for _, r in v.accepted] == ["slow"] and "SI-PLANE" not in rules(v)
    v = check(slotted(), targets=t, accepted=[{**place, "x_mm": 12.0}])[1]
    assert v.checks[0].status == "held" and len(v.unused) == 1


def test_an_unrouted_pin_is_never_a_pass():
    z = z_of(straight())
    b = board([pad("U1", 0, 0), pad("U2", 20, 0), pad("U3", 30, 5)], [track(0, 0, 20, 0)])
    v = check(b, targets=[single("A", ohm=z, tol=15)])[1]
    assert v.checks[0].status == "held" and "U3.1" in " ".join(v.checks[0].held)
    v = check(board([pad("U1", 0, 0), pad("U2", 20, 0)], []), targets=[single("A")])[1]
    assert v.checks[0].passed is None and v.checks[0].status == "held"


def necked(length, w):
    """A 0.15 mm trace that narrows to w for this length."""
    a, b = 10 - length / 2, 10 + length / 2
    return board([pad("U1", 0, 0), pad("U2", 20, 0)], [track(0, 0, a, 0), track(a, 0, b, 0, w=w), track(b, 0, 20, 0)])


def test_a_short_neck_passes_only_with_a_rise_time():
    z = z_of(straight())
    t = {"ohm": z, "tol": 8.0}
    b = necked(1.0, 0.1)
    no = check(b, targets=[single("A", **t)])[1].checks[0]
    assert no.status == "fail" and no.out[0].length == pytest.approx(1 * MM, abs=1e-6)
    slow = check(b, targets=[single("A", **t, rise_ps=500.0)])[1]
    assert slow.checks[0].passed and slow.findings[0].rule == "SI-IMPEDANCE" and slow.findings[0].severity == "info"
    n = slow.checks[0]
    assert n.rho == pytest.approx(reflection(n.out[0].z, z, 6.0e-12, 500e-12), rel=0.1)
    assert check(b, targets=[single("A", **t, rise_ps=20.0)])[1].checks[0].status == "fail"


def test_reflection_never_exceeds_an_endless_step():
    assert reflection(60, 50, 1.0, 1e-12) == pytest.approx(10 / 110)
    assert reflection(60, 50, 1e-12, 100e-12) == pytest.approx(0.005 * (1.2 - 1 / 1.2))
    assert reflection(50, 50, 1.0, 1e-12) == 0


def two(la, lb, **kw):
    """Two nets from U1 to U2, B with a detour that makes it lb long."""
    d = (lb - la) / 2
    return board([pad("U1", 0, 0), pad("U1", 0, 5, "B", number="2"), pad("U2", la, 0), pad("U2", la, 5, "B", number="2")],
                 [track(0, 0, la, 0), track(0, 5, 0, 5 + d, "B"), track(0, 5 + d, la, 5 + d, "B"), track(la, 5 + d, la, 5, "B")], **kw)


def group(**kw):
    return {"name": "G", "limit": 1.0, "unit": "mm", "nets": ["A", "B"], "confirmed": True, **kw}


def test_matching_in_millimetres():
    v = check(two(20, 20.8), groups=[group()])[1]
    assert v.checks[0].status == "pass" and v.checks[0].spread == pytest.approx(0.8 * MM)
    v = check(two(20, 22), groups=[group()])[1]
    assert v.checks[0].status == "fail" and "at least 1.00 mm" in v.findings[0].fix
    assert [r.off for r in v.checks[0].rows] == pytest.approx([-1 * MM, 1 * MM])


def test_matching_in_time_and_against_a_reference():
    r, v = check(two(20, 22), groups=[group(unit="ps", limit=13.0, reference="A")])
    c = v.checks[0]
    assert c.spread == pytest.approx(2 * MM * r.layer_delay["F.Cu"], rel=0.02) and c.status == "pass"
    assert c.rows[0].off == 0
    assert check(two(20, 22), groups=[group(unit="ps", limit=10.0, reference="A")])[1].checks[0].status == "fail"


def test_a_group_member_without_a_path_holds_the_group():
    b = board([pad("U1", 0, 0), pad("U1", 0, 5, "B", number="2"), pad("U2", 20, 0), pad("U2", 20, 5, "B", number="2")],
              [track(0, 0, 20, 0)])
    c = check(b, groups=[group(start="U1", end="U2")])[1].checks[0]
    assert c.status == "held" and "B has no path" in " ".join(c.held)


def pair(extra=0.0):
    """A 0.15 / 0.15 pair; B with a detour of 2 x extra in the middle."""
    pads = [pad("U1", 0, 0, size=0.1), pad("U1", 0, 0.3, "B", number="2", size=0.1), pad("U2", 20, 0, size=0.1),
            pad("U2", 20, 0.3, "B", number="2", size=0.1)]
    e = 0.3 + extra
    b = [track(0, 0.3, 20, 0.3, "B")] if not extra else [
        track(0, 0.3, 9, 0.3, "B"), track(9, 0.3, 9, e, "B"), track(9, e, 11, e, "B"), track(11, e, 11, 0.3, "B"),
        track(11, 0.3, 20, 0.3, "B")]
    return board(pads, [track(0, 0, 20, 0), *b])


def test_skew_inside_a_pair():
    t = {"label": "T", "kind": "diff", "ohm": 90.0, "tol_pct": 40.0, "pairs": [["A", "B"]], "confirmed": True}
    r, v = check(pair(), targets=[{**t, "skew_ps": 1.0}])
    assert v.checks[0].skew == pytest.approx(0, abs=1e-16) and v.checks[0].skew_passed
    r, v = check(pair(0.5), targets=[{**t, "skew_ps": 5.0}])
    c = v.checks[0]
    assert c.skew == pytest.approx(1 * MM * r.layer_delay["F.Cu"], rel=0.08) and c.passed is False
    assert "Lengthen A" in v.findings[0].fix
    c = check(pair(0.5), targets=[t])[1].checks[0]
    assert c.skew_passed is None and c.passed  # shown, not checked


def test_a_change_of_plane_and_a_supply_plane_are_named():
    b = board([pad("U1", 0, 0), pad("U2", 20, 0, layers=("B.Cu",))], [track(0, 0, 10, 0), track(10, 0, 20, 0, layer="B.Cu")],
              vias=[via(10, 0)], zones=[zone("GND", "In1.Cu", FULL), zone("+3V3", "In2.Cu", FULL)])
    v = check(b, targets=[single("A", ohm=z_of(b), tol=15)])[1]
    assert {"SI-PLANE-CHANGE", "SI-POWER-REF"} <= set(rules(v))
    assert v.checks[0].status == "pass"


def test_folds_neighbours_and_stubs_are_named():
    b = board([pad("U1", 0, 0), pad("U2", 12, 0.35), pad("R1", 4, -3)],
              [track(0, 0, 20, 0), track(20, 0, 20, 0.35), track(20, 0.35, 12, 0.35), track(4, 0, 4, -3), track(1, 0.25, 3, 0.25, "X")])
    v = check(b, targets=[single("A", ohm=z_of(straight()), tol=30)])[1]
    assert {"SI-FOLD", "SI-NEIGHBOUR", "SI-STUB"} <= set(rules(v))


def test_no_plane_is_not_an_impedance_that_looks_fine():
    b = straight(zones=[zone("GND", "In1.Cu", (0, 10, 5, 12))])
    c = check(b, targets=[single("A", ohm=100.0, tol=90)])[1].checks[0]
    assert c.status == "held" and "broken" in " ".join(c.held)
    assert math.isfinite(c.length)


