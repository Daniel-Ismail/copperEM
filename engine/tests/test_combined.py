import io
from dataclasses import replace

import numpy as np
import pytest
from cases import board_with, strip_board

from emsolver.dc.combined import combine_returns
from emsolver.dc.return_net import run_return
from emsolver.findings import dc_findings, gnd_combined_findings, pdn_findings
from emsolver.model import Pad
from emsolver.project import RailSpec
from emsolver.report import verdict, verdict_label

L, W, T = 50e-3, 5e-3, 35e-6


def _board():
    """One GND strip (net N): source J1 at x = 0, loads U1 at L/2 and U2 at L (full-width contacts)."""
    b, _ = strip_board(L=L, w=W, t=T)
    pads = [p for p in b.pads if p.ref == "J1"] + [
        Pad("U1", "1", "N", ("F.Cu",), "rect", (L / 2, W / 2), (0.1e-3, W), 0.0),
        Pad("U2", "1", "N", ("F.Cu",), "rect", (L, W / 2), (0.1e-3, W), 0.0)]
    return replace(b, pads=pads)


def _spec(sinks, net="RAIL"):
    return RailSpec(net=net, voltage=1.0, source_ref="J1", sinks=sinks, ref_net="N")


def _returns(h_a=None, h_b=None):
    b = _board()
    ra, why = run_return(b, _spec([("U1", 1.0)]), h_a)
    assert why is None
    rb, why = run_return(b, _spec([("U2", 2.0)], "OTHER"), h_b)
    assert why is None
    return b, ra, rb


def test_superposition_equals_joint_solve():
    b, ra, rb = _returns()
    joint, why = run_return(b, _spec([("U1", 1.0), ("U2", 2.0)]))
    assert why is None
    c = combine_returns({"A": ra, "B": rb}, b)
    assert c.included == ["A", "B"]
    for ref in ("U1", "U2"):
        assert c.load_rise_v[ref] == pytest.approx(joint.load_rise_v[ref], rel=0.01)
    # U2 sees its own 2 A through the whole strip plus A's 1 A through the first half
    assert c.load_rise_v["U2"] > ra.load_rise_v["U1"]


def test_superposition_across_different_grids():
    b, ra, rb = _returns(h_a=0.5e-3, h_b=0.25e-3)
    assert ra.dc.solution.h != rb.dc.solution.h
    joint, _ = run_return(b, _spec([("U1", 1.0), ("U2", 2.0)]))
    c = combine_returns({"A": ra, "B": rb}, b)
    for ref in ("U1", "U2"):
        assert c.load_rise_v[ref] == pytest.approx(joint.load_rise_v[ref], rel=0.01)


def test_finest_grid_wins():
    b, ra, rb = _returns(h_a=0.5e-3, h_b=0.25e-3)
    fine = min(ra.dc.solution.h, rb.dc.solution.h)
    c = combine_returns({"A": ra, "B": rb}, b)
    assert c.grid.h == pytest.approx(fine)
    assert [g.layer for g in c.grids] == [g.layer for g in rb.dc.solution.grids]
    assert all(j.shape == (c.grid.ny, c.grid.nx) for j in c.j)
    # J in the strip away from the contacts: 3 A (A + B) in the first half, 2 A in the second, per width
    j = c.j[0]
    mid_row = c.grid.ny // 2
    assert j[mid_row, int(c.grid.nx * 0.25)] == pytest.approx(3.0 / W, rel=0.03)
    assert j[mid_row, int(c.grid.nx * 0.75)] == pytest.approx(2.0 / W, rel=0.03)


def test_combine_rejects_different_nets_and_nothing():
    b, ra, rb = _returns()
    with pytest.raises(ValueError):
        combine_returns({}, b)
    with pytest.raises(ValueError):
        combine_returns({"A": ra, "B": replace(rb, net="OTHER_GND")}, b)


def test_gnd_combined_finding_over_half_the_budget():
    b, ra, rb = _returns()
    c = combine_returns({"A": ra, "B": rb}, b)
    rise = c.load_rise_v["U2"]
    rails = [{"rail": "B", "budget_v": rise * 1.5, "loads": ["U2"]}]  # rise is 67 % of the budget
    f = gnd_combined_findings(b, "N", rails, c.load_rise_v)
    assert [x.rule for x in f] == ["GND-RISE-COMBINED"] and f[0].severity == "warn"
    assert f[0].why and f[0].fix and f[0].at_mm is not None
    assert gnd_combined_findings(b, "N", [{**rails[0], "budget_v": rise * 2.5}], c.load_rise_v) == []


def test_combined_never_in_verdict(demo_board, demo_spec, demo_dc, demo_pdn):
    from emsolver.findings import Finding
    pdn = replace(demo_pdn, z=np.full_like(demo_pdn.z, 1e-4), z_lo=np.full_like(demo_pdn.z, 1e-4),
                  z_hi=np.full_like(demo_pdn.z, 1e-4), markers={"M1": None, "M2": (demo_pdn.f_max, 1e-4), "M3": None},
                  unconfirmed=[], decaps=[replace(d, confirmed=True, unconfirmed_fields=()) for d in demo_pdn.decaps])
    dc = replace(demo_dc, passed=True)
    base = verdict([], dc, pdn, "validated", class_confirmed=True)
    assert base[0] == "PASS"
    for sev in ("warn", "fail"):
        f = Finding("GND-001", sev, "GND-RISE-COMBINED", "t", "w", "f", "GND", None, None, None, "9 mV", "4 mV")
        assert verdict([f], dc, pdn, "validated", class_confirmed=True) == base
        assert verdict_label(base[0], [f]) == "PASS"


def _server():
    from emsolver import rpc
    return rpc.Server(io.StringIO())


def test_rpc_skipped_rail_named(monkeypatch, tmp_path):
    from test_rpc import DEMO, RAIL

    from emsolver import rpc
    from emsolver.dc.run import run_dc

    monkeypatch.setattr(rpc, "run_dc", lambda b, rail, **kw: run_dc(b, rail, h0=1e-3, **kw))
    srv = _server()
    bid = srv.m_board_open({"path": str(DEMO)})["board_id"]
    other = tmp_path / "other.kicad_pcb"
    other.write_bytes(DEMO.read_bytes() + b"\n")
    bid2 = srv.m_board_open({"path": str(other)})["board_id"]
    one = {**RAIL, "sinks": [{"ref": "U1", "current_a": 9.0}]}
    good = srv.m_dc_run({"board_id": bid, "rail": one})["job_id"]
    own = srv.m_dc_result({"job_id": good})["return"]  # results are kept for two jobs only: fetch before the next
    foreign = srv.m_dc_run({"board_id": bid2, "rail": one})["job_id"]
    srv.m_dc_result({"job_id": foreign})
    out = srv.m_dc_gnd_combined({"board_id": bid, "job_ids": [good, foreign]})
    assert out["included"] == ["+0V85_CORE"]
    assert [s["reason"] for s in out["skipped"]] == ["the job belongs to another board"]
    assert out["load_rise_v"]["U1"] == pytest.approx(own["load_rise_v"]["U1"], rel=0.02)  # one rail: its own return
    assert out["grid"]["layers"] and len(out["j_a_per_mm"]) == len(out["grid"]["layers"])
    # U5's GND pad is on an unfilled zone: the return cannot be solved, the rail can
    no_ret = srv.m_dc_run({"board_id": bid, "rail": RAIL})["job_id"]
    assert srv.m_dc_result({"job_id": no_ret})["return"] is None
    empty = srv.m_dc_gnd_combined({"board_id": bid, "job_ids": [no_ret, foreign]})
    assert empty["included"] == [] and empty["grid"] is None and empty["findings"] == []
    assert [s["rail"] for s in empty["skipped"]] == ["+0V85_CORE", "+0V85_CORE"]
    assert "no GND return" in empty["skipped"][0]["reason"] and "U5" in empty["skipped"][0]["reason"]
    with pytest.raises(rpc.RpcError):
        srv.m_dc_gnd_combined({"board_id": bid, "job_ids": ["nope"]})
