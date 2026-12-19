"""2D against full-wave (spec §6.4, §6.6) and the sign-off curve (§7.3), without openEMS: the full-wave side is made
from known port matrices (synthetic time records for z_full_runs; for the run-level tests the 2D model's own Z_board,
changed where a disagreement is wanted).

Run level: the 60 x 6 mm strip of test_findings (U1 the sign-off load, C1-C5, the VRM U5), solved once; each test
passes a FwResult to run_pdn_plane, an element-only re-run on the cached plane model."""

from __future__ import annotations

import math
import re
from dataclasses import replace

import numpy as np
import pytest
from emsolver.findings import eng, pdn_findings
from emsolver.pdn.fullwave import FullwaveError
from emsolver.pdn.fullwave.compare import (
    DB_TOL,
    PEAK_TOL,
    BoardFacts,
    FwResult,
    board_facts,
    compare,
    fw_result,
    signoff_curve,
    signoff_source,
    z_full_runs,
)
from emsolver.pdn.fullwave.post import FwRun
from emsolver.pdn.plane import run as pr
from emsolver.pdn.plane.network import z_elements, z_in, z_terminated
from test_findings import STRIP_DECAPS, STRIP_SPEC, STRIP_VRM, _strip_board

MM = 1e-3
F_LO = 20e6


# ---- z_full_runs -------------------------------------------------------------------------------------------------

def _pulse(t, t0, tau):
    return -(t - t0) / tau**2 * np.exp(-0.5 * ((t - t0) / tau) ** 2)


def _runs(r: np.ndarray, names: tuple[str, ...], order: list[int], open_port: int | None = None) -> list[FwRun]:
    """One FwRun per excitation k (in `order`) of a resistive port matrix r (P, P): port currents i (P, N), each port's
    its own pulse shape, and u = r i. open_port: that port carries no current in any excitation (an open port)."""
    p = len(names)
    t = np.arange(4000) * 2e-12
    runs = []
    for k in order:
        i = np.array([(1.0 if q == k else -0.3 / (1 + q)) * _pulse(t, (0.2 + 0.05 * q + 0.02 * k) * 1e-9,
                                                                   (0.05 + 0.01 * q) * 1e-9) for q in range(p)])
        if open_port is not None:
            i[open_port] *= 1e-12
        runs.append(FwRun(names, k, t, r @ i, i, 1e-13, 80_000, "max_steps"))
    return runs


R3 = np.array([[2.0, 1.0, 0.5], [1.0, 3.0, 1.0], [0.5, 1.0, 4.0]])


def test_z_full_runs_stacks_the_runs_by_name():
    """z_full_runs stacks each run's port voltages and currents as the column of its excited port, by name in the
    model's port order (runs[0].names), whatever order the runs come in: Z = V I^-1 is the port matrix."""
    names = ("C1", "U1", "U2")
    f = np.array([1e8, 5e8, 1e9])
    for order in ([0, 1, 2], [2, 0, 1]):
        z = z_full_runs(_runs(R3, names, order), f)
        assert z.shape == (3, 3, 3)
        assert np.allclose(z, R3[None], rtol=1e-9, atol=1e-9)


def test_z_full_runs_names_an_open_port():
    """An open port (its current nil in every run: its column of I and its row) leaves I singular: z_full_runs raises
    FullwaveError naming that port instead of returning a near-singular V I^-1."""
    with pytest.raises(FullwaveError, match=r"\bU1\b.*open"):
        z_full_runs(_runs(R3, ("C1", "U1", "U2"), [0, 1, 2], open_port=1), np.array([1e8, 5e8]))


def test_z_full_runs_needs_one_run_per_port():
    names = ("C1", "U1", "U2")
    with pytest.raises(FullwaveError, match="U2"):
        z_full_runs(_runs(R3, names, [0, 1]), np.array([1e8]))
    with pytest.raises(FullwaveError, match="twice"):
        z_full_runs(_runs(R3, names, [0, 1, 1]), np.array([1e8]))


def test_fw_result_from_runs():
    """fw_result: the quick check's one run gives z_term = U / I at the excited port (its column: the terminated Z_in);
    the full check's runs give zb = z_full_runs; f_lo is the latest of the runs'; rung_down is every run's."""
    names = ("C1", "U1", "U2")
    runs = _runs(R3, names, [0, 1, 2])
    f = np.array([1e8, 1e9])
    quick = fw_result(runs[1:2], key="k" * 64, mode="quick", f=f, r_t=0.5, f_top=2e9, strap_l={"U1": 2e-11})
    u, i = runs[1].freq(f)
    assert quick.mode == "quick" and quick.names == names and quick.excite == 1 and quick.zb is None
    assert np.allclose(quick.z_term, u / i[:, [1]])
    uu, ii = runs[1].freq(np.array([3e8]))
    assert np.allclose(quick.at(np.array([3e8])), uu / ii[:, [1]])
    assert quick.f_lo == pytest.approx(runs[1].f_lo) and quick.f_top == 2e9 and quick.strap_l == {"U1": 2e-11}
    loads = quick.loads(np.array([3e8]))  # the terminations the run had, as its probes see them: -U_o / I_o
    assert np.isnan(loads[0, 1]) and np.allclose(loads[0, [0, 2]], -uu[0, [0, 2]] / ii[0, [0, 2]])
    full = fw_result(runs, key="k" * 64, mode="full", f=f, r_t=0.5, f_top=2e9, strap_l={})
    assert full.z_term is None and np.allclose(full.zb, R3[None])
    assert full.rung_down and not full.stale
    with pytest.raises(FullwaveError, match="quick"):
        fw_result(runs, key="k" * 64, mode="quick", f=f, r_t=0.5, f_top=2e9, strap_l={})


# ---- compare (synthetic) ----------------------------------------------------------------------------------------

def _tank(f: np.ndarray, f0: float, scale: float = 1.0) -> np.ndarray:
    """(F, 1, 1): a parallel RLC (Q 30 at f0) with a series 0.2 ohm: one resonance."""
    w, w0 = 2 * np.pi * f, 2 * np.pi * f0
    lp = 1e-9
    c = 1 / (w0**2 * lp)
    zp = 1 / (1 / (1j * w * lp) + 1j * w * c + 1 / (30 * w0 * lp))
    return (scale * (zp + 0.2))[:, None, None]


def _fw_full(zb_of, names=("U1",), f_lo=F_LO, f_top=3e9, strap_l=None, stale=False) -> FwResult:
    f = np.logspace(math.log10(f_lo), math.log10(f_top), 200)
    return FwResult("k" * 64, "full", f, f_lo, None, zb_of(f), stale, names=tuple(names), f_top=f_top, r_t=0.5,
                    strap_l=dict(strap_l or {}), evaluate=zb_of)


def test_compare_peak_frequencies_and_off_peak_db():
    """§6.6: a resonance moved by less than PEAK_TOL (3 %) and |Z| within DB_TOL (2 dB) off the resonances passes;
    the |Z| difference right at a moved peak is not counted (the off-peak mask), nor on its skirts (the full-wave axis
    aligned through the matched peaks: the 408 MHz tank aligned is 1.02 x the 400 MHz one where its parallel part
    dominates, up to 0.17 dB on top of the 1 dB). 4 % moves the peak: flagged, with the pair (f_2d, f_fw, rel diff);
    3 dB everywhere: flagged with its worst frequency off the resonances."""
    assert (PEAK_TOL, DB_TOL) == (0.03, 2.0)

    def two_d(f):
        return _tank(f, 400e6)

    ok = compare(_fw_full(lambda f: _tank(f, 400e6 * 1.02, 10 ** (1.0 / 20))), two_d, 0.5, 0, 1e9)
    assert ok.passed and 0.95 <= ok.max_db <= 1.0 + 20 * math.log10(1.02) + 0.05
    ((f2, ffw, rel),) = ok.peaks
    assert f2 == pytest.approx(400e6, rel=5e-3) and rel == pytest.approx(0.02, abs=5e-3) and ffw > f2
    moved = compare(_fw_full(lambda f: _tank(f, 400e6 * 1.04)), two_d, 0.5, 0, 1e9)
    assert not moved.passed and moved.peaks[0][2] == pytest.approx(0.04, abs=5e-3)
    loud = compare(_fw_full(lambda f: _tank(f, 400e6, 10 ** (3.0 / 20))), two_d, 0.5, 0, 1e9)
    assert not loud.passed and loud.max_db == pytest.approx(3.0, abs=0.05) and abs(loud.peaks[0][2]) < 5e-3
    assert F_LO <= loud.at_hz <= 3e9 and abs(loud.at_hz / 400e6 - 1) > 0.05
    assert loud.band == (F_LO, 3e9)


def test_compare_band_is_f_lo_to_three_f_max():
    """§6.6: only [f_lo, min(top, 3 f_max)] counts: a disagreement above 3 f_max (here a 6 dB step above 1.5 GHz with
    f_max 400 MHz) is outside the comparison."""
    def two_d(f):
        return _tank(f, 400e6)

    def fw(f):
        return _tank(f, 400e6) * np.where(f > 1.5e9, 2.0, 1.0)[:, None, None]

    inside = compare(_fw_full(fw), two_d, 0.5, 0, 1e9)
    assert not inside.passed and inside.max_db == pytest.approx(6.02, abs=0.05)
    outside = compare(_fw_full(fw), two_d, 0.5, 0, 400e6)
    assert outside.passed and outside.band == (F_LO, 1.2e9)


def test_compare_at_the_top_of_the_evaluable_range():
    """The search for a partner and the off-peak mask look past the band's top (MATCH, MASK); where the models stop at
    the band's top (here the full-wave's f_top, 1 GHz, below 3 f_max), a peak past it cannot be located: a peak
    within MATCH of that end with no partner is not judged (its partner may lie past it), and |Z| within MATCH of that
    end is left out (a peak past it may pair with one inside and align its skirts). Here the 2D resonance at 985 MHz
    has its full-wave partner 2.5 % up, at 1.0096 GHz, past the top: not a disagreement (unaligned, its skirts differ
    by 3 dB 5 % below it). A disagreement below that end still counts."""
    def two_d(f):
        return _tank(f, 985e6)

    edge = compare(_fw_full(lambda f: _tank(f, 985e6 * 1.025), f_top=1e9), two_d, 0.5, 0, 1e9)
    assert edge.band == (F_LO, 1e9)
    assert edge.passed and edge.peaks == [] and edge.max_db <= DB_TOL, edge
    loud = compare(_fw_full(lambda f: _tank(f, 985e6 * 1.025, 10 ** (3.0 / 20)), f_top=1e9), two_d, 0.5, 0, 1e9)
    assert not loud.passed and loud.max_db >= 2.95 and loud.at_hz <= 1e9 / 1.15
    inside = compare(_fw_full(lambda f: _tank(f, 985e6 * 1.025)), two_d, 0.5, 0, 1e9)  # f_top 3 GHz: found, judged
    ((_, _, rel),) = inside.peaks
    assert inside.passed and rel == pytest.approx(0.025, abs=5e-3)


def test_compare_adds_the_strap_loop_to_the_2d_port():
    """R17.2: the full-wave port of a stacked-strap part carries its straps' residual loop (FwModel.strap_l): the
    comparison adds j w strap_l to that 2D port's self term (apples to apples), so a full-wave result that differs by
    exactly that loop agrees; without the entry it would be flagged."""
    l_s = 0.3e-9

    def two_d(f):
        return _tank(f, 400e6)

    def fw(f):
        return _tank(f, 400e6) + (2j * np.pi * f * l_s)[:, None, None]

    assert compare(_fw_full(fw, strap_l={"U1": l_s}), two_d, 0.5, 0, 1e9).max_db < 1e-6
    assert not compare(_fw_full(fw), two_d, 0.5, 0, 1e9).passed


def _two_port(f):
    """(F, 2, 2): two tanks sharing a mutual term."""
    a, b = _tank(f, 400e6)[:, 0, 0], _tank(f, 700e6)[:, 0, 0]
    m = 0.3 * a
    return np.stack([np.stack([a, m], -1), np.stack([m, b + m], -1)], -2)


def test_compare_quick_with_the_same_terminations():
    """§6.4 quick check: the full-wave's terminated responses (Z_in at the excited load and the voltage per amp at
    every other port, each other port in R_t) against the 2D Z_board with the same R_t attached (network.z_terminated):
    equal when the boards are; another R_t on the 2D side is a disagreement."""
    f = np.logspace(math.log10(F_LO), math.log10(3e9), 300)

    def zt(ff, r_t=0.5):
        return z_terminated(_two_port(ff), r_t, 1)[1]

    fw = FwResult("k" * 64, "quick", f, F_LO, zt(f), None, False, names=("C1", "U1"), excite=1, f_top=3e9, r_t=0.5,
                  evaluate=zt)
    same = compare(fw, _two_port, 0.5, 1, 1e9)
    assert same.passed and same.max_db < 1e-9
    assert not compare(fw, _two_port, 0.05, 1, 1e9).passed
    with pytest.raises(ValueError, match="excited"):
        compare(fw, _two_port, 0.5, 0, 1e9)


def test_compare_quick_with_the_terminations_the_run_had():
    """The quick run's other ports end in openEMS's lumped R_t, which its probes do not see as R_t exactly (case 7:
    R_t (0.89 - 0.10j) at 3 GHz: the port's own cell): the 2D side is terminated in the loads the run had (FwResult
    .loads, -U_o / I_o), so equal boards compare equal; with R_t on the 2D side they would not."""
    f = np.logspace(math.log10(F_LO), math.log10(3e9), 300)

    def z_t(ff):  # the run's termination at C1: 0.5 ohm with 30 pF across it
        return 1 / (1 / 0.5 + 2j * np.pi * np.asarray(ff) * 30e-12)

    def zt(ff):
        zb = _two_port(ff)
        x = zb[:, 0, 1] / (zb[:, 0, 0] + z_t(ff))  # C1's current per amp into U1 (out of the board)
        return np.stack([z_t(ff) * x, zb[:, 1, 1] - zb[:, 1, 0] * x], -1)

    def loads(ff):
        return np.stack([z_t(ff), np.full(len(np.atleast_1d(ff)), np.nan)], -1)

    fw = FwResult("k" * 64, "quick", f, F_LO, zt(f), None, False, names=("C1", "U1"), excite=1, f_top=3e9, r_t=0.5,
                  evaluate=zt, loads=loads)
    same = compare(fw, _two_port, 0.5, 1, 1e9)
    assert same.passed and same.max_db < 1e-9
    ideal = compare(replace(fw, loads=None), _two_port, 0.5, 1, 1e9)
    assert ideal.max_db > 0.1


def test_causes_in_spec_order_and_only_those_that_apply():
    """§6.6: a disagreement names its likely causes in the spec's order (edge fringing on a small plane, a signal
    layer inside the pair, plate-edge coupling, mounting closed forms, conductor loss, mesh), and only those that
    apply to the board: no fringing on a large plane, no signal layer where the plates are adjacent. An agreement
    names none."""
    def two_d(f):
        return _tank(f, 400e6)

    def fw(f):
        return _tank(f, 400e6, 2.0)

    all_facts = BoardFacts(fringing=0.047, plane_mm=(20.0, 20.0), signal_inside=("In2.Cu between In1.Cu and In3.Cu",),
                           edge_coupling=("the VDD plate's edge inside the GND plate's",))
    got = compare(_fw_full(fw, strap_l={"U1": 3e-11}), two_d, 0.5, 0, 1e9, facts=all_facts).causes
    keys = ["edge fringing", "signal layer inside the pair", "plate-edge coupling", "mounting closed forms",
            "conductor loss", "mesh"]
    assert [next(i for i, k in enumerate(keys) if c.startswith(k)) for c in got] == list(range(6)), got
    assert "4.7 %" in got[0] and "20 x 20 mm" in got[0] and "In2.Cu" in got[1] and "30 pH" in got[3]
    few = compare(_fw_full(fw), two_d, 0.5, 0, 1e9, facts=BoardFacts(fringing=0.002, plane_mm=(80.0, 60.0))).causes
    assert [c.split(" (")[0] for c in few] == ["mounting closed forms", "conductor loss", "mesh"]
    assert compare(_fw_full(two_d), two_d, 0.5, 0, 1e9, facts=all_facts).causes == []


def test_board_facts():
    """board_facts: the fringing share of the plane capacitance by Palmer's parallel-plate formula on the smallest
    cavity, a copper layer between the plates (a signal layer inside the pair), and a rail plate that does not cover
    its reference (or the reverse): plate-edge coupling."""
    from cases import plane_pair_board

    small = board_facts(plane_pair_board(a=20 * MM, b=20 * MM, d=0.2 * MM), "VDD", "GND")
    a, d = 20.0, 0.2
    per = d / (math.pi * a) * (1 + math.log(2 * math.pi * a / d))
    assert small.fringing == pytest.approx((1 + per) ** 2 - 1, rel=1e-6)
    assert small.plane_mm == pytest.approx((20.0, 20.0)) and small.signal_inside == () and small.edge_coupling == ()
    inside = board_facts(plane_pair_board(a=50 * MM, b=40 * MM, d=0.2 * MM, layers=6, rail_layer="In3.Cu",
                                          ref_layer="In1.Cu"), "VDD", "GND")
    assert inside.signal_inside == ("In2.Cu between In1.Cu and In3.Cu",) and inside.fringing < small.fringing


# ---- the sign-off curve (unit) -----------------------------------------------------------------------------------

def test_signoff_curve_unit():
    """signoff_curve: the point-by-point maximum of 2D and full-wave |Z_in|, and of their bands, from f_lo up to where
    the full-wave has values (NaN beyond its top); the 2D curve below f_lo and above the top; no full-wave: the 2D
    curve unchanged. signoff_source names the engine that set each point."""
    f = np.array([1e6, 1e7, 2e7, 5e7, 1e8, 2e8])
    z2 = np.array([1.0, 1.0, 1.0, 1.0, 1.0, 1.0])
    lo2, hi2 = 0.9 * z2, 1.1 * z2
    fw = np.array([[9.0, 9.0, 0.5, 2.0, 1.05, np.nan], [8.0, 8.0, 0.4, 1.8, 0.95, np.nan],
                   [10.0, 10.0, 0.6, 2.2, 1.2, np.nan]])
    z, lo, hi = signoff_curve(f, z2, (lo2, hi2), fw, 2e7)
    assert z.tolist() == [1.0, 1.0, 1.0, 2.0, 1.05, 1.0]
    assert lo.tolist() == pytest.approx([0.9, 0.9, 0.9, 1.8, 0.95, 0.9])
    assert hi.tolist() == pytest.approx([1.1, 1.1, 1.1, 2.2, 1.2, 1.1])
    assert signoff_source(f, z2, fw, 2e7) == ["2d", "2d", "2d", "fullwave", "fullwave", "2d"]
    same = signoff_curve(f, z2, (lo2, hi2), None, 2e7)
    assert all(np.array_equal(a, b) for a, b in zip(same, (z2, lo2, hi2)))
    assert signoff_source(f, z2, None, 2e7) == ["2d"] * 6


# ---- run level: run_pdn_plane with a full-wave result -----------------------------------------------------------

@pytest.fixture(scope="module")
def strip2d():
    """The strip's 2D run, its curve (Z_board at the kept ports, any frequency) and its element-only re-run inputs."""
    pr.clear_cache()
    board = _strip_board()
    r = pr.run_pdn_plane(board, STRIP_SPEC, STRIP_DECAPS, STRIP_VRM, 0.05, 50e6)
    curve = pr.curve_for(r, "U1")
    assert curve is not None
    yield board, r, curve
    pr.clear_cache()


def _rerun(board, fw):
    return pr.run_pdn_plane(board, STRIP_SPEC, STRIP_DECAPS, STRIP_VRM, 0.05, 50e6, fullwave=fw)


def _scaled_full(curve, k_of, stale=False, f_lo=F_LO) -> FwResult:
    """A full check whose Z_board is the 2D one times k_of(f) at every entry."""
    names = tuple(p.name for p in curve.ports)

    def zb(f):
        return curve.zb(np.asarray(f, dtype=float), 1.0) * k_of(np.asarray(f, dtype=float))[:, None, None]

    f = np.logspace(math.log10(f_lo), 9, 120)
    return FwResult("f" * 64, "full", f, f_lo, None, zb(f), stale, names=names, f_top=1e9, r_t=0.5, evaluate=zb)


def _fw_zin(curve, r, fw, f):
    """The full-wave Z_in at the load with the run's elements (its decap groups as attached) on the full-wave ports."""
    return z_in(fw.at(f), z_elements(f, curve.ports, r.decaps, r.vrm), curve.load)


def test_signoff_worse_of_two_above_f_lo(strip2d):
    """§7.3 with a current full check: from f_lo up the sign-off curve is the point-by-point maximum of the 2D and
    full-wave |Z_in| (the full-wave Z_board here 1.6 x the 2D one from 30 MHz, so the full-wave is the worse there,
    and 0.8 x below, where the 2D is), and so is the band's upper edge; M1 and M2 are read on it; the full-wave
    peaks are refined into the grid; Z_complex stays the 2D model's."""
    board, _base, curve = strip2d
    fw = _scaled_full(curve, lambda f: np.where(f >= 30e6, 1.6, 0.8))
    r = _rerun(board, fw)
    above = r.f >= F_LO
    zfw = np.abs(_fw_zin(curve, r, fw, r.f[above]))
    z2d = np.abs(curve(r.f, 1.0, 1.0, 1.0))
    assert np.allclose(r.z[above], np.maximum(z2d[above], zfw), rtol=1e-9)
    assert (r.z[above] >= z2d[above] * (1 - 1e-12)).all() and (zfw > z2d[above] * 1.01).any()
    assert (r.z_hi[above] >= r.z[above] * (1 - 1e-12)).all()
    assert np.allclose(r.z_complex, curve(r.f, 1.0, 1.0, 1.0), rtol=1e-12)
    src = r.fullwave["source"]
    assert len(src) == len(r.f) and set(src[: int(np.argmax(above))]) == {"2d"} and "fullwave" in src
    i_max = int(np.flatnonzero(r.f == 50e6)[0])
    assert r.markers["M2"] == pytest.approx((50e6, r.z[i_max]))
    assert r.fullwave["used"] and r.fullwave["mode"] == "full" and not r.fullwave["stale"]
    assert r.fullwave["f_lo"] == F_LO and r.fullwave["comparison"]["passed"] is False


def test_signoff_2d_below_f_lo(strip2d):
    """Below f_lo the sign-off curve is the 2D one, to the bit, even where the full-wave would be worse (it is not
    trusted there, §6.5)."""
    board, base, curve = strip2d
    fw = _scaled_full(curve, lambda f: np.full(f.shape, 3.0))
    r = _rerun(board, fw)
    below, keep = r.f < F_LO, base.f < F_LO
    assert np.array_equal(r.f[below], base.f[keep]) and np.array_equal(r.z[below], base.z[keep])
    assert np.array_equal(r.z_hi[below], base.z_hi[keep]) and np.array_equal(r.z_lo[below], base.z_lo[keep])
    assert set(np.array(r.fullwave["source"])[below]) == {"2d"}


def test_quick_only_keeps_2d_and_warns(strip2d):
    """§7.3 with a current quick check only: the 2D curve signs off (curve, band and markers unchanged); a §6.6
    disagreement (here the full-wave's terminated responses 4 dB above the 2D model's with the same terminations)
    adds a WARN finding that says to run the full check."""
    board, base, curve = strip2d
    names = tuple(p.name for p in curve.ports)

    def zt(f):
        return z_terminated(curve.zb(np.asarray(f, dtype=float), 1.0), 0.5, curve.load)[1] * 10 ** (4 / 20)

    f = np.logspace(math.log10(F_LO), 9, 120)
    fw = FwResult("q" * 64, "quick", f, F_LO, zt(f), None, False, names=names, excite=curve.load, f_top=1e9, r_t=0.5,
                  evaluate=zt)
    r = _rerun(board, fw)
    assert np.array_equal(r.f, base.f) and np.array_equal(r.z, base.z) and np.array_equal(r.z_hi, base.z_hi)
    assert r.markers == base.markers
    assert r.fullwave["used"] is False and r.fullwave["mode"] == "quick" and r.fullwave["source"] is None
    cmp = r.fullwave["comparison"]
    assert cmp["passed"] is False and cmp["max_db"] == pytest.approx(4.0, abs=0.01)
    (warn,) = [x for x in pdn_findings(STRIP_SPEC, r) if x.rule == "PDN-FULLWAVE"]
    assert warn.severity == "warn" and "full check" in warn.fix
    assert not [x for x in pdn_findings(STRIP_SPEC, base) if x.rule == "PDN-FULLWAVE"]


def test_quick_run_level_uses_the_run_terminations(strip2d):
    """The run passes the quick run's own terminations (FwResult.loads) to the comparison: a full-wave quick check
    whose other ports ended in 0.25 ohm (not its r_t, 0.5) agrees with the same 2D board terminated the same way."""
    board, _, curve = strip2d
    names = tuple(p.name for p in curve.ports)

    def zt(f):
        return z_terminated(curve.zb(np.asarray(f, dtype=float), 1.0), 0.25, curve.load)[1]

    def loads(f):
        z = np.full((len(np.atleast_1d(f)), len(names)), 0.25, dtype=complex)
        z[:, curve.load] = np.nan
        return z

    f = np.logspace(math.log10(F_LO), 9, 120)
    fw = FwResult("q" * 64, "quick", f, F_LO, zt(f), None, False, names=names, excite=curve.load, f_top=1e9, r_t=0.5,
                  evaluate=zt, loads=loads)
    cmp = _rerun(board, fw).fullwave["comparison"]
    assert cmp["passed"] and cmp["max_db"] < 1e-6, cmp


def test_stale_ignored(strip2d):
    """§7.3: a stale full-wave result (its hash no longer the board's) never affects anything: curve, band, markers
    and findings are the 2D run's, and the result only records that it is stale."""
    board, base, curve = strip2d
    r = _rerun(board, _scaled_full(curve, lambda f: np.full(f.shape, 5.0), stale=True))
    assert np.array_equal(r.f, base.f) and np.array_equal(r.z, base.z) and np.array_equal(r.z_lo, base.z_lo)
    assert np.array_equal(r.z_hi, base.z_hi) and r.markers == base.markers
    assert r.fullwave["stale"] is True and r.fullwave["used"] is False and r.fullwave["comparison"] is None
    assert [x.rule for x in pdn_findings(STRIP_SPEC, r)] == [x.rule for x in pdn_findings(STRIP_SPEC, base)]


def test_disagreement_warn_finding(strip2d):
    """A §6.6 disagreement of a current full check is a WARN finding (PDN-FULLWAVE) whose text names the frequency,
    the size of the difference (dB) and the likely causes in §6.6's order, only those that apply to the strip (a 6 mm
    wide plane pair 0.5 mm apart: fringing; plates adjacent and equal: no signal layer, no plate-edge coupling)."""
    board, _base, curve = strip2d
    r = _rerun(board, _scaled_full(curve, lambda f: np.where(f >= 30e6, 1.6, 1.0)))
    cmp = r.fullwave["comparison"]
    (warn,) = [x for x in pdn_findings(STRIP_SPEC, r) if x.rule == "PDN-FULLWAVE"]
    assert warn.severity == "warn" and warn.id.startswith("PDN-") and warn.f_hz == cmp["at_hz"]
    assert eng(cmp["at_hz"], "Hz") in warn.why and f"{cmp['max_db']:.1f} dB" in warn.why
    assert warn.value == f"{cmp['max_db']:.1f} dB" and warn.limit == f"{DB_TOL:g} dB"
    order = ["edge fringing", "signal layer inside the pair", "plate-edge coupling", "mounting closed forms",
             "conductor loss", "mesh"]
    at = [warn.why.find(k) for k in order]
    named = [i for i in at if i >= 0]
    assert named == sorted(named) and at[0] >= 0 and at[4] >= 0 and at[5] >= 0
    assert at[1] < 0 and at[2] < 0
    assert re.search(r"worse of the two", warn.why + warn.fix)


def test_fullwave_ports_missing_from_the_2d_model_or_floating(strip2d):
    """The comparison runs on the ports both models have: a 2D port the full-wave model left out (a floating pad,
    a region crop) is open on both sides, and its element is not on the full-wave Z_in (noted)."""
    board, _base, curve = strip2d
    keep = [k for k, p in enumerate(curve.ports) if p.name != "C4"]
    names = tuple(curve.ports[k].name for k in keep)

    def zb(f):
        return curve.zb(np.asarray(f, dtype=float), 1.0)[:, keep][:, :, keep]

    f = np.logspace(math.log10(F_LO), 9, 120)
    fw = FwResult("m" * 64, "full", f, F_LO, None, zb(f), False, names=names, f_top=1e9, r_t=0.5, evaluate=zb)
    r = _rerun(board, fw)
    assert r.fullwave["comparison"]["max_db"] < 1e-6
    assert any("C4" in n and "not in the full-wave" in n for n in r.fullwave["notes"])


def test_fullwave_notes_unvalidated_and_not_rung_down(strip2d, monkeypatch):
    """A full check that sets the sign-off curve is "validated" only while case 6 passes (spec §8,
    fullwave_validated): otherwise an UNVALIDATED note. A run that ended without ringing down (rung_down False, Task
    19 carry) is used above f_lo with a CAUTION note saying so."""
    from dataclasses import replace

    from emsolver.notes import CAUTION, UNVALIDATED, severity_of

    board, _base, curve = strip2d
    monkeypatch.setattr(pr, "fullwave_validated", lambda: (False, "no full-wave validation record"))
    fw = replace(_scaled_full(curve, lambda f: np.full(f.shape, 1.1)), rung_down=False,
                 notes=("U1: its record ends 6.0 dB below its peak (not rung down)",))
    r = _rerun(board, fw)
    unval = [w for w in r.warnings if severity_of(w) == UNVALIDATED and "full-wave" in w]
    assert unval and "no full-wave validation record" in unval[0]
    ring = [w for w in r.warnings if severity_of(w) == CAUTION and "rung down" in w]
    assert ring and r.fullwave["rung_down"] is False and r.fullwave["validated"] == [False,
                                                                                    "no full-wave validation record"]
    monkeypatch.setattr(pr, "fullwave_validated", lambda: (True, "ok"))
    assert not [w for w in _rerun(board, fw).warnings if severity_of(w) == UNVALIDATED and "full-wave" in w]
