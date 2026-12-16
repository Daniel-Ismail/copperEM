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
