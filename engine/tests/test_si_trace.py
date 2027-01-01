"""One trace as clicked in KiCad (si/trace.py, si.trace)."""

from dataclasses import replace

import pytest
from si_boards import board, four, pad, track, zone
from test_rpc import InProc

from emsolver.jsonrpc import RpcError
from emsolver.si import run as si_run
from emsolver.si.spec import SiError

TARGET = {"label": "50 ohm", "kind": "single", "ohm": 55.0, "tol_pct": 20.0, "nets": ["A"], "confirmed": True}


def ask(srv, b=None, **params):
    if b is not None:
        srv.boards["x"] = b
    return srv.m_si_trace_result(srv.m_si_trace({"board_id": "x", **params}))


def two_widths():
    tracks = [replace(track(0, 0, 10, 0), uuid="thin"), replace(track(10, 0, 20, 0, w=0.3), uuid="wide")]
    return board([pad("U1", 0, 0), pad("U2", 20, 0)], tracks)


def split():
    return board([pad("U1", 0, 0), pad("U2", 20, 0)], [replace(track(0, 0, 20, 0), uuid="t")],
                 zones=[zone("GND", "In1.Cu", (-10, -20, 9, 20), (11, -20, 40, 20))])


def test_a_net_without_a_target_is_shown_and_never_judged():
    with InProc() as srv:
        r = ask(srv, two_widths(), net="A", item="wide")
    assert r["target"] is None and r["by"] == "" and r["kind"] == "single"
    assert not {f["rule"] for f in r["findings"]} & {"SI-IMPEDANCE", "SI-FAB"} and not any("confirmed" in h for h in r["held"])
    here = r["here"]
    assert here["layer"] == "F.Cu" and here["width_mm"] == 0.3 and here["length_mm"] == 10 and here["broken_mm"] == 0
    assert here["delay_ps"] == pytest.approx(r["path"]["delay_ps"] / 2, rel=0.05)
    # the wide half is the low end of the trace's range, the thin half the high end
    assert here["z_max"] < r["z_max"] and here["z_min"] == r["z_min"] < 45 < r["z_max"]
    assert r["path"]["from"] == "U1.1" and r["path"]["to"] == "U2.1" and r["path"]["length_mm"] == pytest.approx(20, abs=0.5)
    assert 5.5 < r["path"]["delay_ps"] / r["path"]["length_mm"] < 7
    assert [x["layer"] for x in r["layers"]] == ["F.Cu"] and r["layers"][0]["planes"] == ["GND on In1.Cu"]


def test_the_same_values_as_a_full_run_and_the_projects_target_judges():
    si = {"targets": [TARGET]}
    with InProc() as srv:
        r = ask(srv, two_widths(), net="A", si=si)
        full = srv.m_si_result(srv.m_si_run({"board_id": "x", "si": si}))["checks"][0]
    assert r["by"] == "target" and r["target"]["status"] == full["status"] == "fail" and r["target"]["inside"] is False
    assert (r["z_min"], r["z_max"]) == pytest.approx((full["z_min"], full["z_max"]), abs=0.01)
    assert "SI-IMPEDANCE" in {f["rule"] for f in r["findings"]}


def test_a_live_board_is_never_signed_off():
    b = board([pad("U1", 0, 0), pad("U2", 20, 0)], [track(0, 0, 20, 0)])
    with InProc() as srv:
        assert ask(srv, b, net="A", si={"targets": [TARGET]})["target"]["status"] in ("pass", "warn")
        srv.boards["x"] = replace(b, live=True)
        r = ask(srv, net="A", si={"targets": [TARGET]})
    assert r["target"]["status"] == "held" and r["target"]["inside"] is True


def test_a_broken_plane_is_found_without_any_target():
    with InProc() as srv:
        r = ask(srv, split(), net="A", item="t")
        b = r["breaks"][0]
        assert len(r["breaks"]) == 1 and b["at_mm"] == pytest.approx([10, 0], abs=0.1) and b["length_mm"] >= 2 and b["accepted"] is None
        assert r["here"]["broken_mm"] == pytest.approx(b["length_mm"], abs=0.01) and any(p[6] for p in r["drawing"])
        ok = [{"net": "A", "layer": "F.Cu", "x_mm": b["at_mm"][0], "y_mm": b["at_mm"][1], "length_mm": b["length_mm"], "reason": "slow"}]
        assert ask(srv, net="A", si={"targets": [], "accepted": ok})["breaks"][0]["accepted"] == "slow"


def test_a_pair_is_known_by_its_names_or_by_the_target():
    tracks = [track(0, y, 20, y, net=n) for y, n in ((0, "D_P"), (0.3, "D_N"))]
    pads = [pad(u, x, y, net=n, number=k) for u, x in (("U1", 0), ("U2", 20)) for y, n, k in ((0, "D_P", "1"), (0.3, "D_N", "2"))]
    with InProc() as srv:
        r = ask(srv, board(pads, tracks), net="D_N")
        assert r["kind"] == "diff" and r["by"] == "name" and r["nets"] == ["D_P", "D_N"] and 70 < r["z_min"] < 130
        assert r["skew_ps"] == pytest.approx(0, abs=0.01) and r["skew_limit_ps"] is None
        single = {**TARGET, "nets": ["D_N"]}
        assert ask(srv, net="D_N", si={"targets": [single]})["kind"] == "single"


@pytest.mark.parametrize("net, why", [("GND", "ground or supply"), ("Q", "not on the board"), ("B", "no track")])
def test_what_cannot_be_calculated_says_why(net, why):
    with InProc() as srv:
        srv.boards["x"] = board([pad("U1", 0, 0), pad("U2", 20, 0), pad("U3", 5, 5, net="B")], [track(0, 0, 20, 0)])
        with pytest.raises(SiError, match=why):
            srv.m_si_trace({"board_id": "x", "net": net})


def test_the_copper_is_read_once_and_a_new_click_replaces_the_old(monkeypatch):
    read = []
    real = si_run.Cutter
    monkeypatch.setattr(si_run, "Cutter", lambda *a: read.append(1) or real(*a))
    with InProc() as srv:
        first = ask(srv, two_widths(), net="A")
        assert ask(srv, net="A") == first and len(read) == 1
        ask(srv, net="A", si={"targets": [], "etch_um": 5.0})
        assert len(read) == 2
        old = srv.m_si_trace({"board_id": "x", "net": "A"})
        new = srv.m_si_trace({"board_id": "x", "net": "A"})
        assert srv.m_si_trace_result(new)["net"] == "A"
        with pytest.raises(RpcError, match="another trace"):
            srv.m_si_trace_result(old)
        srv.m_board_close({"board_id": "x"})
        assert srv.si_copper is None


def test_a_trace_over_no_plane_at_all():
    with InProc() as srv:
        r = ask(srv, board([pad("U1", 0, 0), pad("U2", 20, 0)], [track(0, 0, 20, 0)], zones=[], stackup=four()), net="A")
    assert r["z_min"] is None and r["breaks"]


def beside():
    return board([pad("U1", 0, 0), pad("U2", 20, 0)], [track(0, 0, 20, 0), track(0, 0.3, 20, 0.3, net="B")])


def test_crosstalk_and_emission_of_the_clicked_trace():
    with InProc() as srv:
        srv.boards["x"] = beside()
        job = srv.m_si_trace({"board_id": "x", "net": "A"})
        x = srv.m_si_crosstalk(job)
        n, = x["neighbours"]
        assert n["nets"] == ["B"] and 4 < n["near_pct"] < 8 and n["far_pct"] is None and n["gap_mm"] == pytest.approx(0.15, abs=1e-3)
        drawn = srv.m_si_trace_result(job)["drawing"]
        assert n["pieces"] and max(n["pieces"]) < len(drawn) and x["left_out_mm"] == x["crowded_mm"] == 0
        slow, = srv.m_si_crosstalk({**job, "rise_ps": 1000})["neighbours"]
        assert slow["near_pct"] < n["near_pct"] and slow["far_pct"] > 0
        bare = srv.m_si_emission(job)
        assert bare["estimate"] is None and bare["why_not"] is None and bare["loop_mm2"] == pytest.approx(1.95, abs=0.05)
        e = srv.m_si_emission({**job, "swing_v": 3.3, "rise_ps": 1000, "freq_mhz": 100})["estimate"]
        assert e["status"] == "close" and e["limit_dbuv"] == 30 and e["distance_m"] == 10 and -10 < e["over_db"] < 0
        assert srv.m_si_emission({**job, "swing_v": 33, "rise_ps": 1000, "freq_mhz": 100})["estimate"]["status"] == "over"
        assert srv.m_si_emission({**job, "swing_v": 3.3, "rise_ps": 10, "freq_mhz": 9000})["why_not"] == "no_harmonic"
        with pytest.raises(RpcError, match="swing_v"):
            srv.m_si_emission({**job, "swing_v": "3.3"})
        srv.m_board_close({"board_id": "x"})
        with pytest.raises(RpcError, match="closed"):
            srv.m_si_crosstalk(job)
        with pytest.raises(RpcError, match="unknown"):
            srv.m_si_emission({"job_id": "nope"})


def test_over_a_cut_plane_no_field_is_given():
    with InProc() as srv:
        srv.boards["x"] = split()
        job = srv.m_si_trace({"board_id": "x", "net": "A"})
        e = srv.m_si_emission({**job, "swing_v": 3.3, "rise_ps": 1000, "freq_mhz": 100})
        assert e["estimate"] is None and e["why_not"] == "cut" and e["breaks"][0]["loop_mm2"] is None and e["breaks"][0]["why"]
        assert srv.m_si_crosstalk(job)["left_out_mm"] == pytest.approx(2, abs=0.1)
