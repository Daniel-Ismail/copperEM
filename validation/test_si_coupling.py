"""Crosstalk coefficients and the radiated field against references that do not use the code under test.

Two alike lines between two planes have exact even and odd impedances (conformal mapping): near end (Ze - Zo) / (Ze + Zo) / 2,
far end 0. Over one plane the far end follows from the two modes' delays. The field is compared with the sum of the fields of
short current elements, and for a short trace with the textbook loop formula.
"""

import math

import numpy as np
import pytest
from emsolver.constants import C0, MU0
from emsolver.si.crosstalk import couplings
from emsolver.si.emission import loop_field, trace_field
from emsolver.si.field import Rect, Section, solve_section
from test_si_field import U, microstrip, ratio, stripline


@pytest.mark.parametrize("w, gap", [(109, 146), (100, 100), (100, 300), (150, 75)])
def test_near_end_between_planes(w, gap):
    b = 300
    zo = 1 / ratio(math.tanh(math.pi * w / 2 / b) / math.tanh(math.pi * (w + gap) / 2 / b))
    ze = 1 / ratio(math.tanh(math.pi * w / 2 / b) * math.tanh(math.pi * (w + gap) / 2 / b))
    near, far = couplings(solve_section(stripline([w, w], b, 4.3, gap), 1), 0, 1)
    assert near == pytest.approx((ze - zo) / (ze + zo) / 2, rel=0.02)
    assert abs(far) < 0.01 * near * math.sqrt(4.3) / C0  # exactly 0 in one dielectric


@pytest.mark.parametrize("gap", [150, 300, 600])
def test_far_end_over_one_plane(gap):
    s = solve_section(microstrip([150, 150], 100, 4.2, 35, gap), 1)
    ind, c = s.inductance(), s.c
    even, odd = (math.sqrt((ind[0, 0] + k * ind[0, 1]) * (c[0, 0] + k * c[0, 1])) for k in (1, -1))
    near, far = couplings(s, 0, 1)
    assert far == pytest.approx(-(even - odd) / 2, rel=0.03)
    fine = couplings(solve_section(microstrip([150, 150], 100, 4.2, 35, gap), 2), 0, 1)
    assert (near, far) == pytest.approx(fine, rel=0.02)


def test_a_quiet_trace_between_two_others_does_not_shield_them():
    """Its ends are matched, so it carries almost no current: only grounded copper shields."""
    apart = couplings(solve_section(microstrip([150, 150], 100, 4.2, 35, 450), 1), 0, 1)[0]
    between = couplings(solve_section(microstrip([150, 150, 150], 100, 4.2, 35, 150), 1), 0, 2)[0]
    assert between == pytest.approx(apart, rel=0.05)


def elements(f, length, h, eps, n, r):
    """The far field of a matched trace over a plane, element by element: the current along it, the currents down at its ends,
    the polarisation current in the dielectric, and the image of each. Largest over the directions, V/m per ampere."""
    k, beta = 2 * math.pi * f / C0, 2 * math.pi * f / C0 * n
    xs = (np.arange(400) + 0.5) * length / 400
    dx, i = length / 400, np.exp(-1j * beta * xs)
    best = 0.0
    for th in np.linspace(0, math.pi / 2, 31):
        for ph in np.linspace(0, math.pi, 37):
            ux, uz = math.sin(th) * math.cos(ph), math.cos(th)
            go = lambda x, z: np.exp(1j * k * (x * ux + z * uz))  # noqa: E731
            nx = np.sum(i * (go(xs, h) - go(xs, -h))) * dx
            nz = h * (go(0, h / 2) + go(0, -h / 2)) - h * np.exp(-1j * beta * length) * (go(length, h / 2) + go(length, -h / 2))
            nz -= np.sum(1j * beta * i * (1 - 1 / eps) * h * (go(xs, h / 2) + go(xs, -h / 2))) * dx
            et = nx * math.cos(th) * math.cos(ph) - nz * math.sin(th)
            best = max(best, math.hypot(abs(et), abs(nx * math.sin(ph))))
    return MU0 * 2 * math.pi * f / (4 * math.pi * r) * best


@pytest.mark.parametrize("f, length", [(50e6, 0.03), (500e6, 0.05), (1e9, 0.1), (3e9, 0.03)])
def test_the_field_of_a_trace_is_that_of_its_currents(f, length):
    h, eps = 2e-4, 3.2
    n = math.sqrt(eps)
    got, want = trace_field(np.array([f]), length, length * h, n, 3.0)[0], elements(f, length, h, eps, n, 3.0)
    assert want * 0.98 < got < want * 1.6  # the envelope reads high between two lobes, never low


def test_a_small_loop_is_the_textbook_formula():
    """E = 1.316e-14 f^2 A I / r in free space (Paul, Ott); the site's ground doubles it."""
    f = np.array([100e6])
    assert loop_field(f, 1e-4, 3.0)[0] == pytest.approx(1.316e-14 * 1e16 * 1e-4 / 3, rel=0.01)
    # over a plane the image doubles it, and the currents across the height add up to as much again
    got = trace_field(f, 0.01, 1e-4 * 0.01, 1.7, 3.0)[0] / (1.316e-14 * 1e16 * 1e-6 / 3)
    assert got == pytest.approx(2 * (1 + 1 / 1.7), rel=0.02)


def test_the_neighbour_on_another_layer():
    """One trace over another between two planes, turned upside down: the same coupling both ways."""
    planes = (Rect(-5e-3, 5e-3, 0, 0), Rect(-5e-3, 5e-3, 6e-4, 6e-4))
    a, b = Rect(-75 * U, 75 * U, 2e-4, 2.18e-4), Rect(-75 * U, 75 * U, 3.82e-4, 4e-4)
    s = solve_section(Section((a, b), planes, ((0, 6e-4, 4.2),), (-5e-3, 5e-3), (0, 6e-4)), 1)
    near, far = couplings(s, 0, 1)
    assert near == pytest.approx(couplings(s, 1, 0)[0], rel=1e-3) and 0.05 < near < 0.25
    assert abs(far) < 0.01 * near * math.sqrt(4.2) / C0
