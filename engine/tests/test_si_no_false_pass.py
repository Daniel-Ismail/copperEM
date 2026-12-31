"""Ordinary situations a signal check must never sign off: each of these did, in the first version of it."""
import math
from dataclasses import replace

import pytest

from emsolver.model import Arc, Pad, Zone
from emsolver.notes import UNVALIDATED, Note
from emsolver.si.judge import judge
from emsolver.si.run import run_si
from emsolver.si.spec import SiError, si_from_dict
from si_boards import FULL, MM, board, four, pad, planes, track, zone

ENDS = [pad("U1", 0, 0), pad("U2", 20, 0)]
LINE = [track(0, 0, 20, 0)]


def single(*nets, ohm=52, tol=20, **kw):
    return {"label": "t", "kind": "single", "ohm": ohm, "tol_pct": tol, "nets": list(nets), "confirmed": True, **kw}


def pair(*p, ohm=100, tol=10, **kw):
    return {"label": "d", "kind": "diff", "ohm": ohm, "tol_pct": tol, "pairs": [list(p)], "confirmed": True, **kw}


def group(limit=5, unit="mm", **kw):
    return {"name": "g", "limit": limit, "unit": unit, "confirmed": True, **kw}


def check(b, **spec):
    r = run_si(b, si_from_dict(spec))
    return r, judge(b, r)


def held(v, text, k=0):
    assert not v.signed
    assert text in "; ".join(v.checks[k].held), v.checks[k].held


def split(gap, deg, nets=("GND", "+3V3")):
    """A plane in two halves, `gap` mm apart, along a line at this angle through (10, 0)."""
    a = math.radians(deg)
    d, n = (math.cos(a), math.sin(a)), (math.sin(a), -math.cos(a))
    out = []
    for sign, net in zip((1, -1), nets):
        c = (10 + sign * n[0] * gap / 2, sign * n[1] * gap / 2)
        far = (c[0] + sign * n[0] * 30, c[1] + sign * n[1] * 30)
        ring = [(q[0] + s * d[0], q[1] + s * d[1]) for q, s in ((c, -40), (c, 40), (far, 40), (far, -40))]
        out.append(Zone(net, "In1.Cu", [[(x * MM, y * MM) for x, y in ring]]))
    return out


@pytest.mark.parametrize("nets", [("GND", "+3V3"), ("GND", "GND")])
@pytest.mark.parametrize("deg", [90, 60, 45, 30, 135])
@pytest.mark.parametrize("gap", [0.2, 0.5])
def test_a_split_plane_is_a_break_at_any_angle(gap, deg, nets):
    r, v = check(board(ENDS, LINE, zones=split(gap, deg, nets)), targets=[single("A", rise_ps=500)])
    b, = r.signals[0].breaks
    assert b.length == pytest.approx(gap * MM / math.sin(math.radians(deg)), abs=0.03 * MM)
    held(v, "broken in 1 place")


def test_a_hole_that_is_only_grazed_is_none():
    # copper goes past it on one side, 0.1 mm beside the trace
    ring = [(-10, -20), (9, -20), (9, 0.17), (11, 0.17), (11, -20), (40, -20), (40, 20), (-10, 20)]
    z = [Zone("GND", "In1.Cu", [[(x * MM, y * MM) for x, y in ring]])]
    assert check(board(ENDS, LINE, zones=z), targets=[single("A")])[0].signals[0].breaks == []


@pytest.mark.parametrize("size, void", [((1, 8), (0.4, 4.4)), ((1.5, 4.5), (-20, 2.7))])
def test_a_missing_plane_beside_a_long_pad_is_a_break(size, void):
    p = [Pad("J1", "1", "A", ("F.Cu",), "rect", (0, 0), (size[0] * MM, size[1] * MM), 0.0), pad("U2", 20, 0)]
    z = [zone("GND", "In1.Cu", *([(-30, -20, void[0], 20)] if void[0] > -20 else []), (void[1], -20, 40, 20))]
    r, v = check(board(p, LINE, zones=z), targets=[single("A")])
    b, = r.signals[0].breaks
    assert b.length == pytest.approx((void[1] - size[0] / 2 - 0.5) * MM, abs=0.26 * MM)
    held(v, "broken in 1 place")


@pytest.mark.parametrize("code", ["ZONE-STALE", "ZONE-UNFILLED"])
def test_a_plane_whose_fill_is_out_of_date_holds(code):
    b = replace(board(ENDS, LINE), warnings=[Note("zone GND/In1.Cu: refill it", UNVALIDATED, "GND", code, "In1.Cu")])
    held(check(b, targets=[single("A")])[1], "refill it")


def test_a_guessed_dielectric_constant_holds():
    st = four()
    st = replace(st, dielectrics=[replace(st.dielectrics[0], assumed=True), *st.dielectrics[1:]])
    held(check(board(ENDS, LINE, stackup=st), targets=[single("A")])[1], "between F.Cu and In1.Cu: 4.2 assumed")


def z_mean(b):
    return check(b, targets=[single("A")])[1].checks[0]


def test_a_pour_or_a_second_track_of_the_net_widens_the_trace():
    wide = z_mean(board(ENDS, [track(0, 0, 20, 0, w=1.0)])).z_min
    c = z_mean(board(ENDS, LINE, zones=[*planes(), zone("A", "F.Cu", (3, -0.5, 17, 0.5))]))
    assert c.z_min == pytest.approx(wide, rel=1e-3) and wide < 20 and c.status == "fail"
    c = z_mean(board(ENDS, LINE, zones=[*planes(), zone("A", "F.Cu", (3, -0.2, 17, 0.8))]))  # to one side
    assert c.z_min == pytest.approx(wide, rel=1e-3)
    two = z_mean(board(ENDS, [*LINE, track(0, 0.1, 20, 0.1)]))
    assert two.z_mean == pytest.approx(z_mean(board(ENDS, [track(0, 0, 20, 0, w=0.25)])).z_mean, rel=0.01)


def curved(net, r):
    return Arc("F.Cu", net, (-r * MM, 0), (0, r * MM), (r * MM, 0), 0.15 * MM)


def test_a_curved_pair_is_as_coupled_as_a_straight_one():
    p = [pad(u, x, y, n, size=0.1, number=n) for u, n, x, y in (("U1", "A", 0, 0), ("U1", "B", 0, 0.25), ("U2", "A", 20, 0),
                                                             ("U2", "B", 20, 0.25))]
    straight = check(board(p, [track(0, 0, 20, 0), track(0, 0.25, 20, 0.25, "B")]), targets=[pair("A", "B")])[1].checks[0]
    p = [pad(u, s * r, 0, n, size=0.1, number=n) for u, s in (("U1", -1), ("U2", 1)) for n, r in (("A", 5), ("B", 5.25))]
    r, v = check(replace(board(p, []), arcs=[curved("A", 5), curved("B", 5.25)]), targets=[pair("A", "B")])
    assert v.checks[0].z_mean == pytest.approx(straight.z_mean, rel=0.01) and v.checks[0].status == straight.status == "fail"
    assert len(r.sections) < 12  # the chords of an arc scatter by a micron: not a section each


def star(net, y, reached=True):
    """U1, a resistor half way, and the receiver U4, which the track reaches or not."""
    pads = [pad("U1", 0, y, net, number=net), pad("R1", 10, y, net, number=net), pad("U4", 20, y, net, number=net)]
    return pads, [track(0, y, 10, y, net), *([track(10, y, 20, y, net)] if reached else [])]


@pytest.mark.parametrize("first", [True, False])
def test_a_group_whose_receiver_is_not_reached_is_held(first):
    (p, t), (q, u) = star("A", 0, first), star("B", 5, False)
    b = board(p + q, t + u)
    held(check(b, groups=[group(15, nets=["A", "B"])])[1], "pin U4.B is not joined by a track")
    held(check(b, groups=[group(15, nets=["A", "B"], start="U1", end="U4")])[1], "B has no path of tracks from U1 to U4")
    assert check(b, groups=[group(15, nets=["A", "B"], start="U1", end="R1")])[1].signed


def test_a_grouped_pair_whose_halves_end_apart_is_held():
    p = [pad(u, x, y, n, number=n) for u, n, x, y in (
        ("U1", "A", 0, 0), ("U2", "A", 20, 0), ("U1", "B", 0, 1), ("U3", "B", 10, 1),
        ("U1", "C", 0, 5), ("U2", "C", 15, 5), ("U1", "D", 0, 6), ("U2", "D", 15, 6))]
    b = board(p, [track(0, 0, 20, 0), track(0, 1, 10, 1, "B"), track(0, 5, 15, 5, "C"), track(0, 6, 15, 6, "D")])
    held(check(b, groups=[group(1, pairs=[["A", "B"], ["C", "D"]])])[1], "the halves of A / B do not join the same two parts")


def test_an_accepted_break_that_grew_asks_again():
    def slot(x0, x1):
        return board(ENDS, LINE, zones=[zone("GND", "In1.Cu", (-10, -20, x0, 20), (x1, -20, 40, 20))])
    ok = [{"net": "A", "layer": "F.Cu", "x_mm": 10, "y_mm": 0, "length_mm": 0.6, "reason": "slow"}]
    assert not check(slot(9.7, 10.3), targets=[single("A", tol=90)], accepted=ok)[1].unused
    v = check(slot(2, 18), targets=[single("A", tol=90)], accepted=ok)[1]
    held(v, "broken in 1 place")
    assert not v.accepted


def test_another_signal_between_the_trace_and_its_plane_is_held():
    ends = [*ENDS, pad("U3", 0, 3, "X"), pad("U4", 20, 3, "X")]
    low = {"zones": planes(("In2.Cu",))}
    for b in (board(ends, [*LINE, track(0, 0, 20, 0, "X", "In1.Cu")], **low),
              board(ends, LINE, zones=[*low["zones"], zone("X", "In1.Cu", (2, -0.4, 18, 0.4))])):
        v = check(b, targets=[single("A", ohm=140, tol=30)])[1]
        held(v, "other signals run between the trace and its plane")
        assert "SI-OVERLAP" in {f.rule for f in v.findings}
    crossed = board(ends, [*LINE, track(10, -5, 10, 5, "X", "In1.Cu")], **low)
    assert "SI-OVERLAP" not in {f.rule for f in check(crossed, targets=[single("A", ohm=140, tol=30)])[1].findings}


def test_a_pair_one_over_the_other_is_held():
    p = [pad(u, x, 0, n, number=n, layers=(lay,)) for u, x in (("U1", 0), ("U2", 20)) for n, lay in (("A", "F.Cu"), ("B", "In1.Cu"))]
    b = board(p, [*LINE, track(0, 0, 20, 0, "B", "In1.Cu")], zones=planes(("In2.Cu",)))
    held(check(b, targets=[pair("A", "B", ohm=200, tol=60)])[1], "the two halves of the pair run over each other")


def test_an_etch_wider_than_the_trace_is_a_message():
    with pytest.raises(SiError, match="etch difference of 200 um"):
        check(board(ENDS, LINE, zones=[zone("GND", "In1.Cu", FULL)]), targets=[single("A")], etch_um=200)
