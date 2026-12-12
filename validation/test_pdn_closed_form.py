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
