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
from emsolver.pdn.fullwave.post import FwRun, f_lo_rule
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
    quick = fw_result(runs[1:2], key="k" * 64, mode="quick", f=f, r_t=0.5, f_top=2e9, strap_l={"U1": 2e-11},
                      preset="fine")
    u, i = runs[1].freq(f)
    assert quick.mode == "quick" and quick.names == names and quick.excite == 1 and quick.zb is None
    assert np.allclose(quick.z_term, u / i[:, [1]])
    uu, ii = runs[1].freq(np.array([3e8]))
    assert np.allclose(quick.at(np.array([3e8])), uu / ii[:, [1]])
    assert quick.f_lo == pytest.approx(runs[1].f_lo) and quick.f_top == 2e9 and quick.strap_l == {"U1": 2e-11}
    loads = quick.loads(np.array([3e8]))  # the terminations the run had, as its probes see them: -U_o / I_o
    assert np.isnan(loads[0, 1]) and np.allclose(loads[0, [0, 2]], -uu[0, [0, 2]] / ii[0, [0, 2]])
    full = fw_result(runs, key="k" * 64, mode="full", f=f, r_t=0.5, f_top=2e9, strap_l={}, preset="fine")
    assert full.z_term is None and np.allclose(full.zb, R3[None])
    assert full.rung_down and not full.stale
    with pytest.raises(FullwaveError, match="quick"):
        fw_result(runs, key="k" * 64, mode="quick", f=f, r_t=0.5, f_top=2e9, strap_l={}, preset="fine")


def test_fw_result_carries_the_preset_and_the_time_cap():
    """fw_result records the mesh preset the runs were made on (fullwave_validated is per preset, spec §6.7) and
    whether a run was stopped by the time limit: such a result counts only above the f_lo its simulated time reached
    (§6.5, the time-capped rule), its f_lo the latest of the runs', and a note says so."""
    from dataclasses import replace

    names = ("C1", "U1", "U2")
    runs = _runs(R3, names, [0, 1, 2])
    f = np.array([1e8, 1e9])
    plain = fw_result(runs, key="k" * 64, mode="full", f=f, r_t=0.5, f_top=2e9, strap_l={}, preset="fine")
    assert plain.preset == "fine" and not plain.capped
    capped = [replace(runs[0], ended="time_cap", steps=20_000, f_fit=20e6, budget_s=900.0), *runs[1:]]
    res = fw_result(capped, key="k" * 64, mode="full", f=f, r_t=0.5, f_top=2e9, strap_l={}, preset="fast")
    assert res.preset == "fast" and res.capped
    assert res.f_lo == max(r.f_lo for r in capped) == capped[0].f_lo == f_lo_rule(capped[0].t_end, "time_cap", 20e6)
    assert any("time limit" in n and "C1" in n for n in res.notes)


# ---- compare (synthetic) ----------------------------------------------------------------------------------------

def _tank(f: np.ndarray, f0: float, scale: float = 1.0, q: float = 30.0) -> np.ndarray:
    """(F, 1, 1): a parallel RLC (Q q at f0, 30 by default) with a series 0.2 ohm: one resonance."""
    w, w0 = 2 * np.pi * f, 2 * np.pi * f0
    lp = 1e-9
    c = 1 / (w0**2 * lp)
    zp = 1 / (1 / (1j * w * lp) + 1j * w * c + 1 / (q * w0 * lp))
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


@pytest.mark.parametrize("where", [0.98, 1.01, 1.02, 1.03])
def test_compare_masks_a_resonance_just_past_the_band_top(where):
    """Rule 3: the peaks and dips that set the off-peak mask are searched for on the data past the band's top where
    it exists (here both models to 3 GHz, the band's top 1 GHz): a resonance 1-3 % past the top is masked like one
    inside. One tank in both models at the same frequency, the 2D model's Q 20 and the full-wave's Q 200 (lossless
    copper, PEC): their heights differ, their levels 5 % off the peak by about 1 dB. Unmasked, the skirt of the
    resonance 1 % past the top read 2.16 dB at 979.6 MHz (review of Task 19), a false disagreement."""
    f0 = 1e9 * where

    def two_d(f):
        return _tank(f, f0, q=20.0)

    c = compare(_fw_full(lambda f: _tank(f, f0, q=200.0)), two_d, 0.5, 0, 1e9 / 3)
    assert c.band == (F_LO, pytest.approx(1e9))
    assert c.passed and c.max_db <= 1.2, c
    if where > 1:  # past the top: its pair is not judged here (its 2D and full-wave peaks both lie past it)
        assert c.peaks == []


def test_compare_judges_a_shift_whose_2d_partner_lies_just_past_the_top():
    """A full-wave resonance inside the band whose 2D partner lies just past the band's top is judged: here the 2D
    tank at 1.02 GHz (the band's top 1 GHz) and the full-wave's at 0.98 GHz, 3.9 % down."""
    def two_d(f):
        return _tank(f, 1.02e9)

    c = compare(_fw_full(lambda f: _tank(f, 0.98e9)), two_d, 0.5, 0, 1e9 / 3)
    ((f2, fw_, rel),) = c.peaks
    assert f2 == pytest.approx(1.02e9, rel=2e-3) and fw_ == pytest.approx(0.98e9, rel=2e-3)
    assert rel == pytest.approx(0.98 / 1.02 - 1, abs=2e-3) and not c.passed


def test_compare_starts_at_f_lo():
    """The comparison never evaluates the full-wave below f_lo (spec §6.5: not trusted there), even when its runs
    could be (evaluate); rule 3 covers the low end: |Z| within MATCH above f_lo is left out (a resonance just below
    f_lo, unseen, may pair with one above it), so the |Z| judged runs from f_lo (1 + MATCH) (Comparison.judged).
    Here the full-wave reads 6 dB high below 1.12 f_lo only: not judged (the step's own dip masks 5 % around it, the
    rest is rule 3's); below 1.4 f_lo: judged from 1.15 f_lo."""
    f_lo = 100e6

    def checked(f):
        assert np.all(np.asarray(f) >= f_lo * (1 - 1e-12)), f"evaluated below f_lo: {np.min(f):.6g} Hz"
        return np.asarray(f)

    def two_d(f):
        return _tank(np.asarray(f), 400e6)

    def fw_z(below):
        return lambda f: _tank(checked(f), 400e6) * np.where(checked(f) < below, 2.0, 1.0)[:, None, None]

    c = compare(_fw_full(fw_z(1.12 * f_lo), f_lo=f_lo), two_d, 0.5, 0, 1e9)
    assert c.band == (f_lo, 3e9) and c.passed and c.max_db < 1e-9, c
    assert c.judged[0] == pytest.approx(f_lo * 1.15) and c.judged[1] == pytest.approx(3e9 / 1.15)
    loud = compare(_fw_full(fw_z(1.4 * f_lo), f_lo=f_lo), two_d, 0.5, 0, 1e9)
    assert not loud.passed and loud.max_db == pytest.approx(6.02, abs=0.05) and loud.at_hz >= 1.15 * f_lo


def test_compare_with_an_empty_band_is_not_compared():
    """f_lo at or above min(f_top, 3 f_max): nothing to compare. The verdict says so (compared False, passed False,
    a reason naming the band), never "agree"."""
    c = compare(_fw_full(lambda f: _tank(f, 400e6), f_lo=500e6), lambda f: _tank(f, 400e6), 0.5, 0, 100e6)
    assert c.compared is False and c.passed is False and "band" in c.reason and "300 MHz" in c.reason, c
    ok = compare(_fw_full(lambda f: _tank(f, 400e6)), lambda f: _tank(f, 400e6), 0.5, 0, 1e9)
    assert ok.compared is True and ok.reason == "" and ok.passed


@pytest.mark.parametrize("f_lo, f_max", [(300e6, 1.05 * 300e6 / 3), (300e6, 1.1 * 300e6 / 3),
                                          (299.9987e6, 100e6)])
def test_compare_with_a_band_rule_3_trims_to_nothing_is_not_compared(f_lo, f_max):
    """Re-review N1: |Z| is judged from f_lo (1 + MATCH) (rule 3), so a band [f_lo, hi] with hi at most that leaves
    nothing to judge; with no resonance in it either, nothing was compared: not compared (compared False, passed
    False, the reason), never "agree" with 0 dB. Here the full-wave reads 6 dB above the 2D model everywhere: f_max
    1.05 f_lo / 3 and 1.1 f_lo / 3 (bands of 5 % and 10 %), and the tests' f_lo target of 300 MHz with f_max 100 MHz
    and a measured f_lo of 299.9987 MHz (a 1.3 kHz band)."""
    def two_d(f):
        return _tank(f, 2e9)

    c = compare(_fw_full(lambda f: _tank(f, 2e9) * 2.0, f_lo=f_lo), two_d, 0.5, 0, f_max)
    assert c.band == (f_lo, pytest.approx(3 * f_max)) and c.band[1] > c.band[0]
    assert c.compared is False and c.passed is False and c.peaks == [], c
    assert "nothing to compare" in c.reason and "1.15 f_lo" in c.reason, c.reason
    wider = compare(_fw_full(lambda f: _tank(f, 2e9) * 2.0, f_lo=f_lo), two_d, 0.5, 0, 1.2 * f_lo / 3)
    assert wider.compared and not wider.passed and wider.max_db == pytest.approx(6.02, abs=0.05)  # 345-360 MHz judged


def test_compare_with_every_judged_frequency_masked_is_not_compared():
    """The same for a band whose judged range (345-360 MHz: f_lo 300 MHz, f_max 120 MHz) the mask covers whole: a dip
    at 340 MHz (a series resonance below the tank) and the tank's peak just past the top at 370 MHz, no resonance in
    the band; the full-wave 6 dB above the 2D model. Nothing was judged: not compared, never "agree" at 0 dB."""
    def z(f):
        f = np.asarray(f, dtype=float)
        x = np.imag(_tank(np.array([340e6]), 370e6)[0, 0, 0])  # the tank's reactance at 340 MHz ...
        return _tank(f, 370e6) + (x * 340e6 / (1j * f))[:, None, None]  # ... cancelled there by a series C

    c = compare(_fw_full(lambda f: z(f) * 2.0, f_lo=300e6), z, 0.5, 0, 120e6)
    assert c.judged == (pytest.approx(345e6), pytest.approx(360e6)) and c.peaks == []
    assert c.compared is False and c.passed is False and "within 5 % of a peak or dip" in c.reason, c


def test_compare_on_the_peaks_alone_when_rule_3_leaves_no_level():
    """A band rule 3 trims to nothing for |Z| (f_lo 300 MHz, the band's top 330 MHz) with a resonance pair in it (the
    2D at 320 MHz, the full-wave 2 % up) is compared on that pair alone: compared, judged an empty range at 1.15 f_lo
    (never inverted), and the report says |Z| was not judged."""
    from emsolver.report import _judged

    c = compare(_fw_full(lambda f: _tank(f, 320e6 * 1.02), f_lo=300e6), lambda f: _tank(f, 320e6), 0.5, 0, 110e6)
    ((f2, _, rel),) = c.peaks
    assert c.compared and c.passed and f2 == pytest.approx(320e6, rel=5e-3) and rel == pytest.approx(0.02, abs=5e-3)
    assert c.judged == (pytest.approx(345e6), pytest.approx(345e6)), c.judged
    text = _judged({"band": list(c.band), "judged": list(c.judged)})
    assert "|Z| not judged" in text and "–" not in text, text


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


def test_causes_name_fringing_only_where_it_explains_the_sign():
    """Edge fringing adds plate capacitance the 2D model has not, so it moves the full-wave's resonances DOWN: it is
    named for a full-wave resonance below its 2D partner and for an off-peak |Z| difference, never as the cause of a
    full-wave resonance ABOVE its 2D partner (Task 19 case 7 L: +4.3 %, where fringing was named first). The other
    causes keep §6.6's order."""
    def two_d(f):
        return _tank(f, 400e6)

    facts = BoardFacts(fringing=0.047, plane_mm=(20.0, 20.0))
    up = compare(_fw_full(lambda f: _tank(f, 400e6 * 1.05)), two_d, 0.5, 0, 1e9, facts=facts)
    down = compare(_fw_full(lambda f: _tank(f, 400e6 / 1.05)), two_d, 0.5, 0, 1e9, facts=facts)
    loud = compare(_fw_full(lambda f: _tank(f, 400e6, 2.0)), two_d, 0.5, 0, 1e9, facts=facts)
    assert not up.passed and up.peaks[0][2] > 0.03 and not down.passed and down.peaks[0][2] < -0.03
    assert [c.split(" (")[0] for c in up.causes] == ["mounting closed forms", "conductor loss", "mesh"]
    assert down.causes[0].startswith("edge fringing") and loud.causes[0].startswith("edge fringing")


def test_board_facts():
    """board_facts: the fringing share of the plane capacitance by Hammerstad's edge extension (the one fringing
    model, the same as case 6's: hammerstad_dl) on the smallest cavity, a copper layer between the plates (a signal
    layer inside the pair), and a rail plate that does not cover its reference (or the reverse): plate-edge
    coupling."""
    from cases import plane_pair_board
    from emsolver.pdn.fullwave.compare import hammerstad_dl

    small = board_facts(plane_pair_board(a=20 * MM, b=20 * MM, d=0.2 * MM), "VDD", "GND")
    dl = hammerstad_dl(20 * MM, 0.2 * MM, 4.3)
    assert dl == pytest.approx(0.0935e-3, rel=2e-3)  # case 6's 0.0935 mm per edge
    assert small.fringing == pytest.approx((1 + 2 * dl / (20 * MM)) ** 2 - 1, rel=1e-6)
    assert small.fringing == pytest.approx(0.0188, abs=2e-4)  # case 6: the full-wave plane C 1.8 % high
    assert small.plane_mm == pytest.approx((20.0, 20.0)) and small.signal_inside == () and small.edge_coupling == ()
    inside = board_facts(plane_pair_board(a=50 * MM, b=40 * MM, d=0.2 * MM, layers=6, rail_layer="In3.Cu",
                                          ref_layer="In1.Cu"), "VDD", "GND")
    assert inside.signal_inside == ("In2.Cu between In1.Cu and In3.Cu",) and inside.fringing < small.fringing


def test_causes_name_dielectric_dispersion():
    """Task 20d item 4: the full-wave's dielectric is a Debye fit (csx.debye_fit: eps' = eps_r only at the middle of
    its band), the 2D model's eps_r is constant (spec §4.1: the 2D dielectric model is not changed). A lossy board
    names that dispersion among the causes, after the plate-edge coupling and before the mounting closed forms, with
    its size, (2 / pi) tan_d ln 10 per decade (2.9 % at tan_d 0.02: the fit's own eps' 1.4 % above eps_r at case 7's
    375 MHz, a factor 2.9 below its band's middle); a lossless one does not."""
    from emsolver.pdn.fullwave.csx import debye_eps, debye_fit

    def two_d(f):
        return _tank(f, 400e6)

    def fw(f):
        return _tank(f, 400e6, 2.0)

    lossy = compare(_fw_full(fw), two_d, 0.5, 0, 1e9, facts=BoardFacts(tan_d=0.02)).causes
    assert [c.split(" (")[0] for c in lossy] == ["dielectric dispersion", "mounting closed forms", "conductor loss",
                                                 "mesh"]
    assert "2.9 %" in lossy[0] and "tan_d 0.02" in lossy[0]
    lossless = compare(_fw_full(fw), two_d, 0.5, 0, 1e9, facts=BoardFacts(tan_d=0.0)).causes
    assert [c.split(" (")[0] for c in lossless] == ["mounting closed forms", "conductor loss", "mesh"]
    eps_inf, poles = debye_fit(4.3, 0.02, 3e8, 4e9)  # case 7's band: the size named is the fit's own
    rise = float(debye_eps(eps_inf, poles, math.sqrt(3e8 * 4e9) / 10)[0].real) / 4.3 - 1  # a decade below the middle
    assert rise == pytest.approx(2 / math.pi * 0.02 * math.log(10), rel=0.15)


def test_causes_fringing_when_the_2d_model_has_it():
    """With the fringing switch on (cavities.FRINGING) the 2D model grows each cavity by Hammerstad's extension
    (BoardFacts.fringing_2d, m): the cause still names fringing for a full-wave resonance below its 2D partner, and
    says the 2D model has the extension; with the switch off it says the 2D model has none."""
    def two_d(f):
        return _tank(f, 400e6)

    down = _fw_full(lambda f: _tank(f, 400e6 / 1.05))
    with_it = compare(down, two_d, 0.5, 0, 1e9, facts=BoardFacts(fringing=0.047, plane_mm=(20.0, 20.0),
                                                                fringing_2d=0.0935e-3)).causes[0]
    without = compare(down, two_d, 0.5, 0, 1e9, facts=BoardFacts(fringing=0.047, plane_mm=(20.0, 20.0))).causes[0]
    assert with_it.startswith("edge fringing") and "0.0935 mm" in with_it and "has none" not in with_it
    assert without.startswith("edge fringing") and "has none" in without


def test_board_facts_dielectric_and_the_2d_fringing(monkeypatch):
    """board_facts carries the cavities' largest loss tangent (dielectric dispersion) and the fringing extension the
    2D model applies to the smallest cavity (find_cavities: Hammerstad's at the switch's default, 0 with it off)."""
    from cases import plane_pair_board
    from emsolver.pdn.plane import cavities

    board = plane_pair_board(a=20 * MM, b=20 * MM, d=0.2 * MM, tan_d=0.02)
    on = board_facts(board, "VDD", "GND")
    assert on.tan_d == pytest.approx(0.02) and on.fringing_2d == pytest.approx(0.0935e-3, rel=2e-3)
    monkeypatch.setattr(cavities, "FRINGING", False)
    off = board_facts(board, "VDD", "GND")
    assert off.fringing_2d == 0.0 and off.fringing == pytest.approx(on.fringing)


def test_board_facts_plane_from_its_outer_outline():
    """The equivalent rectangle (and its fringing share) is the plane's outer outline's: antipad rings are not plane
    edge (the demo board's 19 antipads made its 93 x 34 mm cavity a 157 x 19 mm rectangle, fringing named first).
    Here a 30 x 20 mm pair with 24 antipad-like 0.8 mm holes reads as the hole-free 30 x 20 mm pair."""
    from cases import plane_pair_board

    holes = [[(x * MM, y * MM), ((x + 0.8) * MM, y * MM), ((x + 0.8) * MM, (y + 0.8) * MM), (x * MM, (y + 0.8) * MM)]
             for x in (4, 9, 14, 19, 24, 27) for y in (3, 8, 13, 16)]
    plain = board_facts(plane_pair_board(a=30 * MM, b=20 * MM, d=0.2 * MM), "VDD", "GND")
    holed = board_facts(plane_pair_board(a=30 * MM, b=20 * MM, d=0.2 * MM, holes=holes), "VDD", "GND")
    assert plain.plane_mm == pytest.approx((30.0, 20.0))
    assert holed.plane_mm == pytest.approx((30.0, 20.0), rel=1e-6) and holed.fringing == pytest.approx(plain.fringing)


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
    monkeypatch.setattr(pr, "fullwave_validated", lambda preset="fine": (False, "no full-wave validation record"))
    fw = replace(_scaled_full(curve, lambda f: np.full(f.shape, 1.1)), rung_down=False,
                 notes=("U1: its record ends 6.0 dB below its peak (not rung down)",))
    r = _rerun(board, fw)
    unval = [w for w in r.warnings if severity_of(w) == UNVALIDATED and "full-wave" in w]
    assert unval and "no full-wave validation record" in unval[0]
    ring = [w for w in r.warnings if severity_of(w) == CAUTION and "rung down" in w]
    assert ring and r.fullwave["rung_down"] is False and r.fullwave["validated"] == [False,
                                                                                    "no full-wave validation record"]
    monkeypatch.setattr(pr, "fullwave_validated", lambda preset="fine": (True, "ok"))
    assert not [w for w in _rerun(board, fw).warnings if severity_of(w) == UNVALIDATED and "full-wave" in w]


def test_fullwave_validated_per_preset_at_run_level(strip2d, monkeypatch):
    """The UNVALIDATED note follows the result's own mesh preset (fullwave_validated(fw.preset)): a Fast result is
    labelled while Fast is not validated, even with Fine validated; a time-capped result gets a CAUTION note with
    its f_lo."""
    from dataclasses import replace

    from emsolver.notes import CAUTION, UNVALIDATED, severity_of

    board, _base, curve = strip2d
    asked = []

    def gate(preset="fine"):
        asked.append(preset)
        return preset == "fine", "ok" if preset == "fine" else f"{preset} mesh preset: not recorded"

    monkeypatch.setattr(pr, "fullwave_validated", gate)
    fw = _scaled_full(curve, lambda f: np.full(f.shape, 1.1))
    r = _rerun(board, replace(fw, preset="fast"))
    unval = [w for w in r.warnings if severity_of(w) == UNVALIDATED and "full-wave" in w]
    assert asked[-1] == "fast" and unval and "fast mesh preset" in unval[0]
    assert r.fullwave["preset"] == "fast" and r.fullwave["validated"][0] is False
    r = _rerun(board, replace(fw, capped=True, notes=("U1: stopped by the time limit at 3 ns",)))
    assert asked[-1] == "fine" and not [w for w in r.warnings if severity_of(w) == UNVALIDATED and "full-wave" in w]
    capped = [w for w in r.warnings if severity_of(w) == CAUTION and "time limit" in w]
    assert capped and r.fullwave["capped"] is True


def test_not_rung_down_caution_kept_when_another_run_was_capped(strip2d, monkeypatch):
    """A full check where one run was stopped by the time limit and another ran to its max_steps without ringing down:
    both CAUTION notes (Task 20a's review, Minor 5: the capped run's note hid the other run's "not rung down")."""
    from dataclasses import replace

    from emsolver.notes import CAUTION, severity_of

    board, _base, curve = strip2d
    monkeypatch.setattr(pr, "fullwave_validated", lambda preset="fine": (True, "ok"))
    fw = replace(_scaled_full(curve, lambda f: np.full(f.shape, 1.1)), capped=True, rung_down=False,
                 notes=("U1: stopped by the time limit at 3 ns",
                        ("C1: its record ends 6.0 dB below its peak (not rung down: stopped by its max_steps); "
                         "trusted above f_lo")))
    warns = [w for w in _rerun(board, fw).warnings if severity_of(w) == CAUTION]
    assert [w for w in warns if "time limit" in w and "U1" in w]
    assert [w for w in warns if "not rung down" in w and "C1" in w]


# ---- PDN-FULLWAVE's headline: the actual disagreement ------------------------------------------------------------

# The 7_lshape record (validation case 7) as committed at f98c019: its |Z| off the peaks passes (1.40 dB at 530 MHz,
# limit 2 dB); its resonance at 2.07 GHz is 4.3 % up (limit 3 %): a disagreement on that resonance only.
LSHAPE_F98C019 = {
    "peaks": [[561936788.0271883, 572189424.3142872, 0.0182451772255261],
              [2073154516.845752, 2162669775.5933294, 0.04317828604679819],
              [2940464554.4419336, 3013794556.2751493, 0.024938236960701188]],
    "max_db": 1.399163665912134, "at_hz": 529739915.8699335, "passed": False, "band": [299999772.3373728, 3e9],
    "worst": "Z_in at U1", "peak_tol": 0.03, "db_tol": 2.0,
    "causes": ["mounting closed forms (the 2D ports' via, escape and pad inductances are closed forms, about +/-50 %)",
               "conductor loss (the full-wave copper is lossless, PEC: its peaks are higher and sharper)",
               "mesh (the 2D plane mesh and the full-wave FDTD mesh: refine either and compare again)"]}


def _fw_finding(comparison: dict, mode: str = "full"):
    from types import SimpleNamespace

    from emsolver.findings import _fullwave_finding

    r = SimpleNamespace(fullwave={"mode": mode, "stale": False, "f_lo": 3e8, "comparison": comparison})
    out = _fullwave_finding(STRIP_SPEC, r)
    assert len(out) == 1
    return out[0][1]


def test_fullwave_warn_headlines_the_failing_resonance():
    """Spec §6.6: the finding gives the frequency and size of the ACTUAL disagreement. On the 7_lshape record (only
    the resonance at 2.07 GHz fails) the title, value, limit and f_hz are that resonance's (2D frequency, its +4.3 %,
    the 3 % limit), not the passing off-peak 1.4 dB at 530 MHz; the text still gives both."""
    w = _fw_finding(LSHAPE_F98C019)
    assert "2.07 GHz" in w.title and "530 MHz" not in w.title, w.title
    assert w.value == "+4.3 %" and w.limit == "3 %" and w.f_hz == pytest.approx(2073154516.845752)
    assert "2.16 GHz" in w.why and "1.4 dB" in w.why and "530 MHz" in w.why and "within" in w.why


def test_fullwave_warn_headlines_the_larger_violation_and_states_both():
    """When the resonance and |Z| rules both fail, the headline is the larger violation relative to its limit, and the
    text states both: here |Z| 3.5 dB (1.75 x its 2 dB) against the resonance's +4.3 % (1.44 x its 3 %)."""
    both = {**LSHAPE_F98C019, "max_db": 3.5}
    w = _fw_finding(both)
    assert "530 MHz" in w.title and w.value == "3.5 dB" and w.limit == "2 dB" and w.f_hz == pytest.approx(529739915.87)
    assert "+4.3 %" in w.why and "2.07 GHz" in w.why and "3.5 dB" in w.why
    peak = _fw_finding({**LSHAPE_F98C019, "max_db": 2.5})  # 1.25 x against 1.44 x: the resonance leads
    assert "2.07 GHz" in peak.title and peak.value == "+4.3 %" and "2.5 dB" in peak.why
    lone = _fw_finding({**LSHAPE_F98C019, "peaks": [[None, 2.5e9, None]], "max_db": 2.5})  # no partner: it leads
    assert "2.50 GHz" in lone.title and lone.f_hz == pytest.approx(2.5e9) and "2.5 dB" in lone.why


# ---- the run level: a full-wave that cannot be compared ----------------------------------------------------------

def test_fullwave_error_is_a_caution_not_an_abort(strip2d, monkeypatch):
    """A FullwaveError from the full-wave result (z_full_runs' cond check at a frequency the comparison or the peak
    refinement asks for: an open port) does not abort the 2D sign-off: the run finishes on the 2D curve with a
    CAUTION "full-wave not compared: <reason>". Raised in the sign-off part, after a comparison: the 2D curve signs
    off, CAUTION "full-wave not used", the comparison kept."""
    from emsolver.notes import CAUTION, severity_of
    from emsolver.pdn.fullwave import compare as fc

    board, base, curve = strip2d
    good = _scaled_full(curve, lambda f: np.full(f.shape, 1.0))

    def bad(f):
        if np.any(np.asarray(f) > 1e8):
            raise FullwaveError("the full check's port currents are singular at 120 MHz: port C3 carries next to no "
                                "current in any run, an open port")
        return good.evaluate(f)

    r = _rerun(board, replace(good, evaluate=bad))
    assert np.array_equal(r.f, base.f) and np.array_equal(r.z, base.z) and r.markers == base.markers
    assert r.fullwave["comparison"] is None and r.fullwave["used"] is False
    (w,) = [w for w in r.warnings if severity_of(w) == CAUTION and "full-wave not compared" in w]
    assert "port C3" in w
    calls = {"n": 0}
    real = fc.compare

    def compare_then_fail(*a, **k):  # the comparison passes; the sign-off's own evaluations raise
        out = real(replace(a[0], evaluate=good.evaluate), *a[1:], **k)
        calls["n"] += 1
        return out

    monkeypatch.setattr(pr, "compare", compare_then_fail)
    r2 = _rerun(board, replace(good, evaluate=bad))
    assert calls["n"] == 1 and r2.fullwave["comparison"] is not None and r2.fullwave["used"] is False
    assert np.array_equal(r2.z, base.z)
    assert [w for w in r2.warnings if severity_of(w) == CAUTION and "full-wave not used" in w and "port C3" in w]


def test_fullwave_empty_band_is_not_compared_at_run_level(strip2d):
    """f_lo above 3 f_max (the strip's f_max 50 MHz: band top 150 MHz; f_lo 200 MHz): not compared. No PDN-FULLWAVE
    disagreement, a CAUTION saying why, and the report says "not compared", never "agree"."""
    from emsolver.notes import CAUTION, severity_of
    from emsolver.report import _fullwave as report_fullwave

    board, _base, curve = strip2d
    r = _rerun(board, _scaled_full(curve, lambda f: np.full(f.shape, 1.0), f_lo=200e6))
    c = r.fullwave["comparison"]
    assert c["compared"] is False and c["passed"] is False and "band" in c["reason"]
    assert not [x for x in pdn_findings(STRIP_SPEC, r) if x.rule == "PDN-FULLWAVE"]
    assert [w for w in r.warnings if severity_of(w) == CAUTION and "full-wave not compared" in w]
    html = report_fullwave(r)
    assert "not compared" in html and "agree" not in html.replace("disagree", "")


def test_sweep_extension_reuses_the_runs_plane_model(strip2d):
    """The sweep's extension past its top (test_sweep_extended_with_fullwave) is evaluated on the run's own plane model
    (Task 20b fix round 1, Minor 3): the same cache entry and mesh h (no re-mesh for the higher top, no new entry
    that could evict the run's own from the CACHE_SIZE-entry cache: pdn.effectiveness and pdn.touchstone of the run
    still find it, curve_for gives its curve), its Z_board evaluated at the extra frequencies. The extension's values
    are the field model's own: Z_board there equals the run's curve's."""
    board, _base, curve = strip2d
    fw = replace(_scaled_full(curve, lambda f: np.full(f.shape, 1.0)), f_top=2e9)
    base = pr.run_pdn_plane(board, STRIP_SPEC, STRIP_DECAPS, STRIP_VRM, 0.05, 400e6)
    keys = list(pr._CACHE)
    r = pr.run_pdn_plane(board, STRIP_SPEC, STRIP_DECAPS, STRIP_VRM, 0.05, 400e6, fullwave=fw)
    assert list(pr._CACHE) == keys and r.z_board_key == base.z_board_key
    assert (r.quality.h, r.quality.h2, r.quality.unknowns) == (base.quality.h, base.quality.h2, base.quality.unknowns)
    assert r.f.max() > 1.3e9 and r.fullwave["comparison"]["compared"]
    again = pr.curve_for(base, "U1")
    assert again is not None
    ext = r.f[r.f > 1e9 * (1 + 1e-9)]
    assert np.allclose(np.abs(r.z_complex[r.f > 1e9 * (1 + 1e-9)]),
                       np.abs(again(ext, 1.0, 1.0, 1.0)), rtol=1e-9)


def test_sweep_extended_with_fullwave(strip2d):
    """With a full-wave result attached, the 2D sweep reaches (1 + MATCH) min(f_top, 3 f_max) (Task 19 review R19.3):
    the comparison's rule 3 then judges the whole band [f_lo, min(f_top, 3 f_max)] (its top 15 % masked when the 2D
    side stops at the band's top). Here f_max 400 MHz: the band's top 1.2 GHz, past the default sweep's 1 GHz; the
    sweep is extended to 1.38 GHz (80 per decade, as the default) and the comparison judged up to 1.2 GHz. Without a
    full-wave result, or with a stale one, the sweep is the default."""
    board, _base, curve = strip2d
    fw = replace(_scaled_full(curve, lambda f: np.full(f.shape, 1.0)), f_top=2e9)
    base = pr.run_pdn_plane(board, STRIP_SPEC, STRIP_DECAPS, STRIP_VRM, 0.05, 400e6)
    r = pr.run_pdn_plane(board, STRIP_SPEC, STRIP_DECAPS, STRIP_VRM, 0.05, 400e6, fullwave=fw)
    stale = pr.run_pdn_plane(board, STRIP_SPEC, STRIP_DECAPS, STRIP_VRM, 0.05, 400e6, fullwave=replace(fw, stale=True))
    top = (1 + 0.15) * min(2e9, 3 * 400e6)
    assert base.f.max() == pytest.approx(1e9) and stale.f.max() == pytest.approx(1e9)
    assert r.f.max() == pytest.approx(top, rel=1e-12)
    ext = r.f[r.f > 1e9 * (1 + 1e-9)]
    assert len(ext) >= math.floor(80 * math.log10(top / 1e9)) - 1
    c = r.fullwave["comparison"]
    assert c["compared"] and c["band"][1] == pytest.approx(1.2e9) and c["judged"][1] == pytest.approx(1.2e9)
    cs = stale.fullwave
    assert cs["stale"] and cs["comparison"] is None
