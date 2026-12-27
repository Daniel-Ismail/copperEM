from dataclasses import replace

import pytest
from cases import strip_board, two_layer_via_board

from emsolver.constants import RHO_CU_20
from emsolver.dc.network import rho_at
from emsolver.dc.return_net import return_rail, run_return
from emsolver.project import RailSpec


def _spec(src, sinks, ref_net="N", **kw):
    return RailSpec(net="RAIL", voltage=1.0, source_ref=src, sinks=sinks, ref_net=ref_net, **kw)


def _rename(board, old, new):
    return replace(board, pads=[replace(p, ref=new) if p.ref == old else p for p in board.pads])


def test_strip_return_rise_matches_ir():
    b, _ = strip_board(L=50e-3, w=5e-3, t=35e-6)
    b = _rename(b, "J2", "U1")
    res, reason = run_return(b, _spec("J1", [("U1", 2.0)]))
    assert reason is None and res.net == "N"
    assert res.load_rise_v["U1"] == pytest.approx(2 * rho_at(20) * 50e-3 / (5e-3 * 35e-6), rel=0.01)
    assert res.pad_rise_v["U1.1"] == pytest.approx(res.load_rise_v["U1"])
    assert res.load_rise_v["U1"] >= 0


def test_return_via_currents_point_load_to_source():
    b, _ = two_layer_via_board(n_vias=1, drill=0.3e-3, h_between=1.5e-3)  # source J1 on F.Cu, load U1 on B.Cu
    res, reason = run_return(b, _spec("J1", [("U1", 1.0)]))
    assert reason is None
    segs = [v for v in res.dc.solution.vias if v.connected]
    assert segs and all(v.from_layer == "F.Cu" and v.to_layer == "B.Cu" for v in segs)
    # physical return flows B.Cu (load) -> F.Cu (source): negative along from_layer -> to_layer
    assert all(v.current < 0 for v in segs)
    assert sum(v.current for v in segs) == pytest.approx(-1.0, rel=1e-6)
    assert res.dc.solution.via_currents.sum() == pytest.approx(-1.0, rel=1e-6)


def test_missing_reference_pad_names_part():
    b, _ = strip_board(L=20e-3, w=1e-3, t=35e-6)
    spec = _spec("J1", [("J2", 1.0)], ref_net="GND")
    rail, why = return_rail(b, spec)
    assert rail is None and "J1" in why and "'GND'" in why
    res, reason = run_return(b, spec)
    assert res is None and "J1" in reason and "GND" in reason
    b2 = _rename(b, "J2", "U1")
    res, reason = run_return(b2, _spec("J1", [("U1", 1.0), ("U7", 1.0)]))
    assert res is None and "U7" in reason


def test_return_converges_like_rail(demo_board, demo_spec):
    # The demo's only rail is +0V85_CORE; U5's GND pad 3 is on an unfilled zone (see next test), so solve U1 alone.
    res, reason = run_return(demo_board, replace(demo_spec, sinks=[("U1", 9.0)]))
    assert reason is None
    assert res.dc.converged
    assert res.net == demo_spec.ref_net
    assert set(res.load_rise_v) == {"U1"}
    assert res.load_rise_v["U1"] > 0


def test_unconnected_reference_copper_is_a_reason_not_a_crash(demo_board, demo_spec):
    res, reason = run_return(demo_board, demo_spec)
    assert res is None and "U5" in reason and "GND" in reason


def test_return_warnings_are_worded_for_the_return(demo_board, demo_spec):
    from emsolver.dc.return_net import _relabel
    from emsolver.notes import CAUTION, UNVALIDATED, Note, severity_of
    res, _ = run_return(demo_board, replace(demo_spec, sinks=[("U1", 9.0)]))
    assert res.dc.warnings and all(str(w).startswith("GND return: ") for w in res.dc.warnings)
    w = _relabel(Note("mesh not converged: max drop changed 3.0 %", UNVALIDATED, "X"), "GND")
    assert w == "GND return: mesh not converged: max GND rise changed 3.0 %"
    assert severity_of(w) == UNVALIDATED and w.net == "X"
    assert severity_of(_relabel(Note("islands", CAUTION), "AGND")) == CAUTION


# ---- return source: a rail whose source has no pad on the reference net -----------------------------------------
L, W, T = 50e-3, 5e-3, 35e-6


def _buck_strip(regulator_at=L, load_at=L / 2):
    """Net N is one strip: the input connector J1 at x = 0, the regulator U9 and the load U1 where given. The rail's
    source is the inductor L1, on RAIL and SW only."""
    from emsolver.model import Pad
    b, _ = strip_board(L=L, w=W, t=T)
    strip = lambda ref, x: Pad(ref, "1", "N", ("F.Cu",), "rect", (x, W / 2), (0.1e-3, W), 0.0)  # noqa: E731
    far = lambda ref, n, net: Pad(ref, n, net, ("F.Cu",), "rect", (0.0, 20e-3), (1e-3, 1e-3), 0.0)  # noqa: E731
    pads = [strip("J1", 0.0), strip("U9", regulator_at), strip("U1", load_at), strip("C5", load_at * 1.1),
            far("L1", "1", "SW"), far("L1", "2", "RAIL")]
    return replace(b, pads=pads)


def _r(length):
    return rho_at(20) * (length - 0.1e-3) / (W * T)


def test_return_source_takes_the_place_of_a_source_without_a_ground_pad():
    b = _buck_strip()
    res, reason = run_return(b, _spec("L1", [("U1", 2.0)]))
    assert res is None and reason == ("L1 has no pad on net 'N': set the return source to the regulator that makes "
                                      "this supply")
    res, reason = run_return(b, _spec("L1", [("U1", 2.0)], return_ref="U9"))
    assert reason is None and res.source_ref == "U9"
    assert res.load_rise_v["U1"] == pytest.approx(2.0 * _r(L / 2), rel=0.01)


def test_a_source_with_a_ground_pad_can_still_be_given_another_return_source():
    b = _buck_strip()
    own, _ = run_return(b, _spec("J1", [("U1", 2.0)]))
    other, _ = run_return(b, _spec("J1", [("U1", 2.0)], return_ref="U9"))
    assert (own.source_ref, other.source_ref) == ("J1", "U9")


@pytest.mark.parametrize("regulator_at,load_at", [(L, L / 2), (L / 2, L), (L / 4, L / 2)])
@pytest.mark.parametrize("i_in", [0.3, 1.0, 1.9])
def test_the_whole_current_into_the_regulator_is_never_below_the_real_split(regulator_at, load_at, i_in):
    """A buck's regulator returns only I_out - I_in through its ground pads; I_in goes on to the input connector. The
    load's potential above the regulator's in that split is never above what run_return gives (module docstring)."""
    from emsolver.dc.network import Rail, Terminal, solve_dc_once
    b = _buck_strip(regulator_at, load_at)
    ours, _ = run_return(b, _spec("L1", [("U1", 2.0)], return_ref="U9"))
    split = solve_dc_once(b, Rail("N", Terminal("J1", voltage=0.0),
                                  [Terminal("U1", current=2.0), Terminal("U9", current=-(2.0 - i_in))], 20.0), ours.dc.h_used)
    real = split.pad_drops["U1.1"] - split.pad_drops["U9.1"]  # drops of the solve are rises of the return
    assert real <= ours.load_rise_v["U1"] * (1 + 1e-6)
    if load_at < regulator_at:  # hand value: I_in never passes the half of the strip between the load and U9
        assert real == pytest.approx((2.0 - i_in) * _r(L / 2), rel=0.02)


@pytest.mark.parametrize("ref,msg", [
    ("U99", "return source U99 not found on the board; did you mean U9"),
    ("L1", "return source L1 has no pad on net 'N' (its nets: RAIL, SW)"),
    ("C5", "return source C5 is a capacitor, which carries no direct current"),
    ("U1", "return source U1 is also a sink of this rail")])
def test_a_wrong_return_source_is_refused_by_name(ref, msg):
    from emsolver.dc.network import DcSetupError
    from emsolver.dc.return_net import check_return_source
    b, spec = _buck_strip(), _spec("L1", [("U1", 2.0)], return_ref=ref)
    with pytest.raises(DcSetupError) as e:
        check_return_source(b, spec)
    assert str(e.value).startswith(msg)
    res, reason = run_return(b, spec)
    assert res is None and reason.startswith(msg)
