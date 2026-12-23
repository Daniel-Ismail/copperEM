from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from emsolver.constants import MU0, RHO_CU_20
from emsolver.io.kicad import load_kicad_pcb
from emsolver.pdn.cavity import CavityPlane, z_cavity
from emsolver.pdn.plane.physics import y_shunt, z_series, z_surface
from emsolver.pdn.run import find_plane

ROOT = Path(__file__).resolve().parents[2]
# the demo project's rail plane: +0V85_CORE over GND, port at U1
P_DEMO, _ = find_plane(load_kicad_pcb(ROOT / "examples" / "demo" / "demo.kicad_pcb"), "+0V85_CORE", "GND", "U1")
F = np.logspace(5, 9, 321)
Z_MAIN = np.load(ROOT / "engine" / "tests" / "data" / "cavity_main.npy")  # z_cavity(P_DEMO, F) from f7aa82b-era main


def test_zs_dc_limit():
    assert z_surface(np.array([0.0]), RHO_CU_20, 35e-6)[0] == pytest.approx(RHO_CU_20 / 35e-6, rel=1e-9)


def test_zs_dc_no_warnings():
    with np.errstate(all="raise"):
        z = z_surface(np.array([0.0, 1e3, 1e9]), RHO_CU_20, 35e-6)
    assert z[0].imag == 0.0 and z[0].real == RHO_CU_20 / 35e-6


def test_zs_skin_limit():
    f = np.array([1e9])
    d = np.sqrt(RHO_CU_20 / (np.pi * f * MU0))
    assert z_surface(f, RHO_CU_20, 35e-6)[0] == pytest.approx((RHO_CU_20 / d[0]) * (1 + 1j), rel=1e-6)


def test_series_shunt():
    f = np.array([1e6, 1e8])
    zs = np.array([1e-3 + 2e-3j, 3e-3 + 1e-3j])
    assert z_series(f, 1e-4, zs, zs) == pytest.approx(1j * 2 * np.pi * f * MU0 * 1e-4 + 2 * zs)
    y = y_shunt(f, 4.0, 0.02, 1e-4)
    assert y == pytest.approx(1j * 2 * np.pi * f * 8.8541878128e-12 * 4.0 * (1 - 0.02j) / 1e-4)


def test_cavity_default_unchanged():  # main's numbers for the demo plane, to the last few bits
    # not bit for bit: numpy picks its sin/cos/exp kernels by CPU (AVX-512 or not) and platform, which differ in the
    # last bits (CI's Linux runners differ from one another); any change to the model moves z far more than 1e-12
    np.testing.assert_allclose(z_cavity(P_DEMO, F), Z_MAIN, rtol=1e-12, atol=0)


def test_full_zs_shifts_first_resonance_down_by_about_delta_over_2d():
    p = CavityPlane(0.093, 0.034, 75e-6, 4.2, 0.0, (0.2 * 0.093, 0.3 * 0.034), 4e-3)
    f = np.linspace(700e6, 900e6, 20001)
    f0 = f[np.argmax(abs(z_cavity(p, f)))]
    f1 = f[np.argmax(abs(z_cavity(p, f, full_zs=True)))]
    delta = np.sqrt(RHO_CU_20 / (np.pi * f0 * MU0))
    assert (f0 - f1) / f0 == pytest.approx(delta / (2 * 75e-6), rel=0.25)


def test_full_zs_converges_and_is_finite_at_low_f():
    z = z_cavity(P_DEMO, F, full_zs=True)
    assert np.all(np.isfinite(z))
    assert z[0].real > abs(z[0].imag)  # at 100 kHz the plates' DC resistance dominates the spreading inductance
