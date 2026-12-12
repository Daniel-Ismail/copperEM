from dataclasses import replace
from pathlib import Path

import pytest
from cases import annulus_board, strip_board

from emsolver.dc import DcSetupError, Rail, Terminal, run_dc
from emsolver.dc.run import auto_h
from emsolver.io.kicad import load_kicad_pcb

DEMO_B = load_kicad_pcb(Path(__file__).resolve().parents[2] / "examples" / "demo" / "demo.kicad_pcb")


def test_converges_and_reports_history():
    res = run_dc(*annulus_board(1e-3, 10e-3, 35e-6), h0=0.4e-3)
    assert res.converged and res.delta < 0.02 and len(res.history) >= 2
    assert res.history[-1][0] == res.h_used and res.solution.h == res.h_used


def test_temperature_scales_linearly():
    b, rail = strip_board(20e-3, 1e-3, 35e-6)
    r20 = run_dc(b, rail).solution.max_drop
    r45 = run_dc(b, replace(rail, temp_c=45)).solution.max_drop
    assert r45 / r20 == pytest.approx(1 + 0.00393 * 25, rel=1e-9)


def test_band_is_copper_thickness_pm10():
    res = run_dc(*strip_board(20e-3, 1e-3, 35e-6))
    assert res.band == pytest.approx((res.solution.max_drop / 1.1, res.solution.max_drop / 0.9), rel=1e-9)


def test_budget_pass_fail():
    b, rail = strip_board(20e-3, 1e-3, 35e-6)  # ~9.8 mV at 1 A
    assert run_dc(b, rail, budget_v=0.02).passed is True
    assert run_dc(b, rail, budget_v=0.005).passed is False
    assert run_dc(b, rail).passed is None


def test_bad_refdes_message():
    with pytest.raises(DcSetupError, match=r"U9.*not found.*did you mean.*U1"):
        run_dc(DEMO_B, Rail("+0V85_CORE", Terminal("U3", voltage=0.85), [Terminal("U9", current=1.0)]))


def test_ref_without_pad_on_net_message():
    with pytest.raises(DcSetupError, match=r"U1 has no pad on net 'SW_CORE'"):
        run_dc(DEMO_B, Rail("SW_CORE", Terminal("U3", voltage=0.85), [Terminal("U1", current=1.0)]))


def test_net_typo_message():
    with pytest.raises(DcSetupError, match=r"net '\+0V85_COR' not found.*\+0V85_CORE"):
        run_dc(DEMO_B, Rail("+0V85_COR", Terminal("U3", voltage=0.85), []))


def test_auto_h_scales_with_board():
    assert auto_h(DEMO_B, "+0V85_CORE") == pytest.approx(93e-3 / 300, rel=0.02)
    b, _ = strip_board(20e-3, 1e-3, 35e-6)
    assert auto_h(b, "N") == pytest.approx(20.1e-3 / 300, rel=0.01)
