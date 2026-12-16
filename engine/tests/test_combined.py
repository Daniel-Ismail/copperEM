import io
from dataclasses import replace

import numpy as np
import pytest
from cases import board_with, strip_board

from emsolver.dc.combined import combine_returns
from emsolver.dc.return_net import run_return
from emsolver.findings import gnd_combined_findings
from emsolver.model import Pad, Zone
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


def test_different_sources_against_hand_values():
    """Rail A: source J1 at x = 0, 1 A load U1 at L/4. Rail B: source J2 at x = L, 2 A load U2 at 3L/4. Physically
    no current flows between L/4 and 3L/4, so each load's rise above its own source is that rail's alone:
    I * rho (L/4 - contact) / (W T). (Summing rises taken from different 0 V references would add the other rail's
    rise at this rail's source: 3.66 mV at both loads.) No joint solve: tying both sources would add a short."""
    from emsolver.dc.network import rho_at
    b, _ = strip_board(L=L, w=W, t=T)
    c0 = 0.1e-3
    b = replace(b, pads=list(b.pads) + [
        Pad("U1", "1", "N", ("F.Cu",), "rect", (L / 4, W / 2), (c0, W), 0.0),
        Pad("U2", "1", "N", ("F.Cu",), "rect", (3 * L / 4, W / 2), (c0, W), 0.0)])
    ra, why = run_return(b, _spec([("U1", 1.0)]))
    assert why is None
    rb, why = run_return(b, RailSpec(net="OTHER", voltage=1.0, source_ref="J2", sinks=[("U2", 2.0)], ref_net="N"))
    assert why is None
    r_q = rho_at(20.0) * (L / 4 - c0) / (W * T)
    c = combine_returns({"A": ra, "B": rb}, b)
    assert c.load_rise_v["U1"] == pytest.approx(1.0 * r_q, rel=0.02)
    assert c.load_rise_v["U2"] == pytest.approx(2.0 * r_q, rel=0.02)
    # the displayed map is referred to the first included rail's source
    assert c.ref_part == "J1"
    cx, _ = c.grid.centers()
    row = c.rise[0][c.grid.ny // 2]
    assert abs(row[np.argmin(abs(cx - 0.0))]) < 0.02 * r_q
    assert row[np.argmin(abs(cx - L / 2))] == pytest.approx(r_q, rel=0.02)  # flat between the loads
    assert row[np.argmin(abs(cx - L))] == pytest.approx(r_q - 2.0 * r_q, rel=0.03)  # J2 sits 2 r_q below U2


def test_single_rail_j_equals_the_solver_j():
    """One rail combined alone: J is the solve's own J, terminal-edge correction included (rtol 1e-6)."""
    b, ra, _ = _returns()
    c = combine_returns({"A": ra}, b)
    assert len(c.j) == len(ra.dc.solution.j)
    for mine, theirs in zip(c.j, ra.dc.solution.j):
        np.testing.assert_allclose(mine, theirs, rtol=1e-6, atol=0.0)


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
    skipped = [{"rail": "C", "reason": "result evicted: run DC again"}]
    f = gnd_combined_findings(b, "N", rails, c.load_rise_v, ["A", "B"], skipped)
    assert [x.rule for x in f] == ["GND-RISE-COMBINED"] and f[0].severity == "warn"
    assert f[0].why and f[0].fix and f[0].at_mm is not None
    # spec 6.2: the why names the rails that were added together and the ones left out
    assert "A, B" in f[0].why and "C" in f[0].why and "left out" in f[0].why
    assert "left out" not in gnd_combined_findings(b, "N", rails, c.load_rise_v, ["A", "B"], [])[0].why
    assert gnd_combined_findings(b, "N", [{**rails[0], "budget_v": rise * 2.5}], c.load_rise_v, ["A", "B"], []) == []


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
    own_vias = {(v["name"], v["from_layer"], v["to_layer"]): v["current_a"] for v in own["vias"]}
    assert own_vias and {(v["name"], v["from_layer"], v["to_layer"]): v["current_a"] for v in out["vias"]} == own_vias
    assert out["load_rise_v"]["U1"] == pytest.approx(own["load_rise_v"]["U1"], rel=0.02)  # one rail: its own return
    assert out["grid"]["layers"] and len(out["j_a_per_mm"]) == len(out["grid"]["layers"])
    # U5's GND pad is on an unfilled zone: the return cannot be solved, the rail can
    no_ret = srv.m_dc_run({"board_id": bid, "rail": RAIL})["job_id"]
    assert srv.m_dc_result({"job_id": no_ret})["return"] is None
    empty = srv.m_dc_gnd_combined({"board_id": bid, "job_ids": [no_ret, foreign]})
    assert empty["included"] == [] and empty["grid"] is None and empty["findings"] == []
    assert [s["rail"] for s in empty["skipped"]] == ["+0V85_CORE", "+0V85_CORE"]
    assert "no GND return" in empty["skipped"][0]["reason"] and "U5" in empty["skipped"][0]["reason"]
    unknown = srv.m_dc_gnd_combined({"board_id": bid, "job_ids": ["nope"]})
    assert unknown["included"] == [] and unknown["skipped"] == [{"rail": "nope", "reason": "unknown job id"}]


def _three_rail_board(L3=20e-3):
    """Rails V1, V2, V3 (strips at y = 0, 4, 8 mm, source J1 at x = 0, load Uk at x = L3) and one GND strip at
    y = 12 mm: J1's GND pad at x = 0, Uk's GND pads at x = k L3 / 3 (full-width contacts)."""
    from cases import _rect_ring, two_layer_stackup
    c0, wr, wg = 0.1e-3, 2e-3, 3e-3
    zones, pads = [], []
    for k in (1, 2, 3):
        y0 = (k - 1) * 4e-3
        zones.append(Zone(f"V{k}", "F.Cu", [_rect_ring(-c0 / 2, y0, L3 + c0 / 2, y0 + wr)]))
        pads += [Pad("J1", f"{k}", f"V{k}", ("F.Cu",), "rect", (0.0, y0 + wr / 2), (c0, wr), 0.0),
                 Pad(f"U{k}", "1", f"V{k}", ("F.Cu",), "rect", (L3, y0 + wr / 2), (c0, wr), 0.0),
                 Pad(f"U{k}", "2", "GND", ("F.Cu",), "rect", (k * L3 / 3, 12e-3 + wg / 2), (c0, wg), 0.0)]
    zones.append(Zone("GND", "F.Cu", [_rect_ring(-c0 / 2, 12e-3, L3 + c0 / 2, 12e-3 + wg)]))
    pads.append(Pad("J1", "G", "GND", ("F.Cu",), "rect", (0.0, 12e-3 + wg / 2), (c0, wg), 0.0))
    return board_with(pads=pads, zones=zones, stackup=two_layer_stackup(t_top=35e-6))


def _rail(k, cur=1.0):
    return {"net": f"V{k}", "ref_net": "GND", "voltage": 1.0, "budget_pct": 3.0, "temp_c": 20.0,
            "source": {"ref": "J1"}, "sinks": [{"ref": f"U{k}", "current_a": cur}]}


class _InProc:
    def __enter__(self):
        self.srv = _server()
        self.srv.boards["x"] = _three_rail_board()
        return self.srv

    def __exit__(self, *exc):
        for p in (self.srv.pool, self.srv.job_pool, self.srv.return_pool):
            p.shutdown(wait=True)


def _run(srv, rail):
    job = srv.m_dc_run({"board_id": "x", "rail": rail})["job_id"]
    srv.m_dc_result({"job_id": job})  # wait for it
    return job


def test_rpc_three_rails_combine():
    """More rails than KEEP_RESULTS: every rail's latest return is kept for the combine (no 1004)."""
    from emsolver import rpc
    with _InProc() as srv:
        jobs = [_run(srv, _rail(k)) for k in (1, 2, 3)]
        assert len([j for j in srv.jobs if j in jobs]) == rpc.KEEP_RESULTS < 3  # the first full result is gone
        out = srv.m_dc_gnd_combined({"board_id": "x", "job_ids": jobs})
    assert out["included"] == ["V1", "V2", "V3"] and out["skipped"] == []
    assert out["ref_part"] == "J1"
    # shared source J1 on one GND strip: 3 A through the first third, 2 A through the second, 1 A through the last
    assert out["load_rise_v"]["U3"] > out["load_rise_v"]["U2"] > out["load_rise_v"]["U1"] > 0
    assert out["load_rise_v"]["U2"] / out["load_rise_v"]["U1"] == pytest.approx(5 / 3, rel=0.03)
    assert len(out["rise_mv"]) == len(out["grid"]["layers"]) == len(out["j_a_per_mm"])


def test_rpc_evicted_failed_and_superseded_jobs_listed_in_skipped(monkeypatch):
    from emsolver import rpc
    real = rpc.run_dc

    def flaky(b, rail, **kw):
        if rail.net == "V3":
            raise RuntimeError("solver blew up")
        return real(b, rail, **kw)
    monkeypatch.setattr(rpc, "run_dc", flaky)
    with _InProc() as srv:
        old = _run(srv, _rail(1, 0.5))
        new = _run(srv, _rail(1))  # the latest job of V1 replaces the older one's kept return
        both = srv.m_dc_gnd_combined({"board_id": "x", "job_ids": [old, new]})
        assert both["included"] == ["V1"]  # the most recent job of a rail wins, whatever the order given
        assert both["skipped"] == [{"rail": "V1", "reason": "superseded by a more recent job of this rail"}]
        v2 = _run(srv, _rail(2))
        _run(srv, _rail(2))
        bad = srv.m_dc_run({"board_id": "x", "rail": _rail(3)})["job_id"]
        with pytest.raises(RuntimeError):
            srv.m_dc_result({"job_id": bad})
        assert old not in srv.jobs and v2 not in srv.jobs
        out = srv.m_dc_gnd_combined({"board_id": "x", "job_ids": [old, v2, new, bad]})
        assert out["included"] == ["V1"]
        assert out["skipped"][:2] == [{"rail": "V1", "reason": "result evicted: run DC again"},
                                      {"rail": "V2", "reason": "result evicted: run DC again"}]
        assert out["skipped"][2]["rail"] == "V3" and "solver blew up" in out["skipped"][2]["reason"]
        srv.m_board_close({"board_id": "x"})
        assert not srv.returns  # kept returns die with their board


def test_rpc_transient_run_keeps_results_and_returns():
    """dc.run transient: true (Compare): the result comes back once and takes neither a KEEP_RESULTS slot nor the
    rail's kept return; the two kept results and the return snapshot stay as they were."""
    with _InProc() as srv:
        j1 = _run(srv, _rail(1))
        j2 = _run(srv, _rail(2))
        snaps = dict(srv.returns)
        tmp = srv.m_dc_run({"board_id": "x", "rail": _rail(1, 0.5), "transient": True})["job_id"]
        res = srv.m_dc_result({"job_id": tmp})
        assert res["load_drops"]["U1"] > 0 and res["return"] is not None
        assert list(srv.jobs) == [j1, j2]  # both kept results still served
        assert srv.m_dc_result({"job_id": j1})["load_drops"]["U1"] == pytest.approx(2 * res["load_drops"]["U1"], rel=0.02)
        assert srv.returns == snaps and srv.returns[("x", "V1")].job_id == j1
        with pytest.raises(Exception) as e:  # served once
            srv.m_dc_result({"job_id": tmp})
        assert getattr(e.value, "code", None) == 1004
        out = srv.m_dc_gnd_combined({"board_id": "x", "job_ids": [j1, j2]})
        assert out["included"] == ["V1", "V2"] and out["skipped"] == []
        with pytest.raises(Exception) as bad:
            srv.m_dc_run({"board_id": "x", "rail": _rail(1), "transient": "yes"})
        assert getattr(bad.value, "code", None) == -32602


def test_compact_return_is_small_and_combines_like_the_full_one():
    """Final review I3: the kept snapshot stores node ids as int32 and v / jx / jy as float32; the combined rise and
    |J| from snapshots match the full results far below display precision."""
    from emsolver.dc.combined import compact
    b, ra, rb = _returns()
    ca, cb = compact(ra), compact(rb)
    s = ca.dc.solution
    assert s.node_index.dtype == np.int32 and s.v.dtype == np.float32
    assert all(a.dtype == np.float32 for a in [*s.jx, *s.jy])
    full = combine_returns({"A": ra, "B": rb}, b)
    small = combine_returns({"A": ca, "B": cb}, b)
    for ref, v in full.load_rise_v.items():
        assert small.load_rise_v[ref] == pytest.approx(v, rel=1e-5)
    for f, c in zip(full.j, small.j):
        assert np.allclose(c, f, rtol=1e-5, atol=1e-6 * f.max())
    for f, c in zip(full.rise, small.rise):
        assert np.allclose(c, f, rtol=1e-5, atol=1e-6 * np.nanmax(np.abs(f)), equal_nan=True)


def test_rpc_kept_returns_capped_per_board_lru(monkeypatch):
    """At most RETURN_SNAPS returns per board; the least recently used rail goes, and dc.gnd_combined names it
    "result evicted: run DC again"; combining a rail counts as a use."""
    from emsolver import rpc
    monkeypatch.setattr(rpc, "RETURN_SNAPS", 2)
    monkeypatch.setattr(rpc, "KEEP_RESULTS", 1)  # only the snapshots serve the older jobs
    with _InProc() as srv:
        j1, j2 = _run(srv, _rail(1)), _run(srv, _rail(2))
        assert srv.m_dc_gnd_combined({"board_id": "x", "job_ids": [j1]})["included"] == ["V1"]  # V1 used: V2 is LRU
        j3 = _run(srv, _rail(3))
        assert sorted(k[1] for k in srv.returns) == ["V1", "V3"]
        out = srv.m_dc_gnd_combined({"board_id": "x", "job_ids": [j1, j2, j3]})
    assert out["included"] == ["V1", "V3"]
    assert out["skipped"] == [{"rail": "V2", "reason": "result evicted: run DC again"}]


def test_rpc_never_fetched_transient_jobs_are_bounded(monkeypatch):
    from emsolver import rpc
    monkeypatch.setattr(rpc, "KEEP_TRANSIENT", 2)
    with _InProc() as srv:
        tmp = [srv.m_dc_run({"board_id": "x", "rail": _rail(1), "transient": True})["job_id"] for _ in range(3)]
        import time
        end = time.monotonic() + 60  # done callbacks run just after a job's result is set
        while list(srv.transient) != tmp[1:] and time.monotonic() < end:
            time.sleep(0.05)
        assert list(srv.transient) == tmp[1:]
        with pytest.raises(Exception) as e:
            srv.m_dc_result({"job_id": tmp[0]})
        assert getattr(e.value, "code", None) == 1004
        assert srv.m_dc_result({"job_id": tmp[2]})["load_drops"]["U1"] > 0


def test_combined_via_currents_add_per_segment():
    """Final review I5: via currents are linear like jx / jy: the combined return's via segments are the sum of the
    rails' (physical return direction); a segment missing from any included rail is left out (its sum is unknown)."""
    from emsolver.dc.combined import compact
    from emsolver.dc.network import ViaSegment
    b, ra, rb = _returns()

    def seg(name, cur, a="F.Cu", z="B.Cu", conn=True):
        return ViaSegment(name, 1e-3, 2e-3, "N", a, z, cur, conn)

    def with_vias(r, vias):
        return replace(r, dc=replace(r.dc, solution=replace(r.dc.solution, vias=vias)))
    ra = with_vias(ra, [seg("via 0", 0.5), seg("via 1", -0.25), seg("via 2", 0.0, conn=False), seg("via 9", 1.0)])
    rb = with_vias(rb, [seg("via 0", 1.5), seg("via 1", 1.0), seg("via 2", 0.0, conn=False)])
    assert compact(ra).dc.solution.vias == ra.dc.solution.vias  # kept in the snapshot
    c = combine_returns({"A": ra, "B": rb}, b)
    got = {(v.name, v.from_layer, v.to_layer): (v.current, v.connected) for v in c.vias}
    assert got == {("via 0", "F.Cu", "B.Cu"): (2.0, True), ("via 1", "F.Cu", "B.Cu"): (0.75, True),
                   ("via 2", "F.Cu", "B.Cu"): (0.0, False)}
