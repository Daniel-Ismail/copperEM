"""PDN models against closed-form answers (see README.md)."""

import math

import numpy as np
import pytest

from emsolver.constants import C0, EPS0
from emsolver.pdn import CavityPlane, Decap, plane_capacitance, z_cavity, z_decap


def test_decap_series_resonance_exact():
    d = Decap("c", 1, 1e-6, 0.005, 0.7e-9, 1.0, "user", True)
    f0 = 1 / (2 * math.pi * math.sqrt(1e-6 * 0.7e-9))
    assert abs(z_decap(d, np.array([f0]))[0]) == pytest.approx(0.005, rel=1e-9)


def test_parallel_plate_capacitance():
    p = CavityPlane(0.05, 0.05, 100e-6, 4.5, 0.02, (0.01, 0.01), 2e-3)
    assert plane_capacitance(p) == pytest.approx(EPS0 * 4.5 * 0.05 * 0.05 / 100e-6, rel=1e-2)


@pytest.mark.parametrize("a,eps", [(0.093, 4.2), (0.05, 3.6)])
def test_first_cavity_mode(a, eps):
    p = CavityPlane(a, 0.6 * a, 75e-6, eps, 0.02, (0.2 * a, 0.3 * 0.6 * a), 2e-3)
    f10 = C0 / (2 * a * math.sqrt(eps))
    f = np.linspace(0.7 * f10, 1.3 * f10, 6001)
    assert f[np.argmax(np.abs(z_cavity(p, f)))] == pytest.approx(f10, rel=2e-2)


def _direct_modal_sum(p: CavityPlane, f: np.ndarray, m_max: int, n_max: int, chunk: int = 200_000) -> np.ndarray:
    """Brute-force reference: the cavity formula of pdn/cavity.py summed term by term over
    (m, n) <= (m_max, n_max), with no acceleration (kept independent of the engine's summation)."""
    from emsolver.constants import MU0, RHO_CU_20

    w = 2 * np.pi * f
    delta_s = np.minimum(np.sqrt(RHO_CU_20 / (np.pi * f * MU0)), p.t_cu)
    k2 = w**2 * MU0 * EPS0 * p.eps_r * (1 - 1j * (p.tan_d + delta_s / p.d))
    m, n = np.meshgrid(np.arange(m_max + 1), np.arange(n_max + 1), indexing="ij")
    m, n = m.ravel()[1:], n.ravel()[1:]  # drop (0, 0)
    s = np.zeros(len(f), complex)
    for i in range(0, len(m), chunk):
        mm, nn = m[i:i + chunk], n[i:i + chunk]
        chi = np.where(mm > 0, 2.0, 1.0) * np.where(nn > 0, 2.0, 1.0)
        N = (np.cos(mm * np.pi * p.port[0] / p.a) * np.cos(nn * np.pi * p.port[1] / p.b)
             * np.sinc(mm * p.port_w / (2 * p.a)) * np.sinc(nn * p.port_w / (2 * p.b)))
        kmn2 = (mm * np.pi / p.a) ** 2 + (nn * np.pi / p.b) ** 2
        s += ((chi * N * N)[:, None] / (kmn2[:, None] - k2[None, :])).sum(axis=0)
    return 1j * w * MU0 * p.d / (p.a * p.b) * s


@pytest.mark.parametrize("port_w", [1e-3, 4e-3, 10e-3])
def test_cavity_modal_sum_converged(port_w):  # tolerance 1 % vs 10x more modes per axis
    from dataclasses import replace
    from pathlib import Path

    from emsolver.io.kicad import load_kicad_pcb
    from emsolver.pdn.cavity import mode_counts
    from emsolver.pdn.run import find_plane

    board = load_kicad_pcb(Path(__file__).resolve().parents[1] / "examples" / "demo" / "demo.kicad_pcb")
    p = replace(find_plane(board, "+0V85_CORE", "GND", "U1")[0], port_w=port_w)
    f = np.array([10e6, 100e6])
    m_max, n_max = mode_counts(p)
    ref = _direct_modal_sum(p, f, 10 * m_max, 10 * n_max)
    assert np.abs(z_cavity(p, f)) == pytest.approx(np.abs(ref), rel=1e-2)


def test_high_q_anti_resonance_is_found():  # single decap + plane: analytic peak within 1 % in f and |Z|
    from cases import _rect_ring, board_with, two_layer_stackup

    from emsolver.model import Pad, Zone
    from emsolver.pdn import Vrm, run_pdn

    a, d, eps = 100e-3, 50e-6, 4.5
    board = board_with(pads=[Pad("U1", "1", "N", ("F.Cu",), "rect", (a / 2, a / 2), (1e-3, 1e-3), 0.0)],
                       zones=[Zone("N", "F.Cu", [_rect_ring(0, 0, a, a)]), Zone("GND", "B.Cu", [_rect_ring(0, 0, a, a)])],
                       stackup=two_layer_stackup(gap=d, eps_r=eps))
    cp, cd, esr = EPS0 * eps * a * a / d, 1e-6, 7e-3  # plane ~8 nF, Q ~ 50
    f_ar = 10 ** (5 + 219.5 / 80)  # 55 MHz, midway (in log f) between two points of the 80/decade grid
    esl = 1 / ((2 * math.pi * f_ar) ** 2 * (cd * cp / (cd + cp)))  # ESL in series with C_d and C_p resonates at f_ar
    x_p = 1 / (2 * math.pi * f_ar * cp)
    z_peak = x_p * math.hypot(esr, x_p) / esr  # |Z_Cp || Z_decap| at f_ar (exact there; the max is O(1/Q^2) away)
    r = run_pdn(board, "N", "GND", "U1", [Decap("C1", 1, cd, esr, esl, 1.0, "user", True)], Vrm(1.0, 1e-3, "user"),
                1.0, 0.01, 0.01 / (0.8 * z_peak), 1e8)  # Z_target = 0.8 x the peak
    k = int(np.argmax(r.z))
    assert r.f[k] == pytest.approx(f_ar, rel=1e-2) and r.z[k] == pytest.approx(z_peak, rel=1e-2)
    assert r.markers["M1"] is not None
    assert r.markers["M1"][0] == pytest.approx(f_ar, rel=1e-2) and r.markers["M1"][1] == pytest.approx(z_peak, rel=1e-2)
    assert np.all(np.diff(r.f) > 0) and len(r.f) == len(r.z) == len(r.z_lo) == len(r.z_hi)
    assert np.isin(np.logspace(5, 9, 321), r.f).all()  # refinement adds points, it does not move the grid
