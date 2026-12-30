"""The cross-section solver against closed forms (spec 2026-12-30-signal-integrity-design.md, "How it will be proved").

Tolerance 0.5 %: a tenth of the tightest impedance tolerance a fab sells (5 %). The first four references are exact
(conformal mapping, conductors without thickness; square coax). Hammerstad and Jensen's microstrip formula is itself a fit,
stated within 0.2 % for the impedance and 0.2 % for the effective dielectric constant.
"""

import math

import numpy as np
import pytest
from scipy.special import ellipk

from emsolver.constants import C0, EPS0, MU0
from emsolver.si.field import Coat, Rect, Section, solve_section

U = 1e-6
ETA = MU0 * C0
TOL = 0.005
FAR = 6000


def ratio(k):
    """K(k) / K'(k)."""
    return ellipk(k * k) / ellipk(1 - k * k)


def traces(widths, z, t, gap=0.0):
    x, out = -(sum(widths) + gap * (len(widths) - 1)) / 2, []
    for w in widths:
        out.append(Rect(x * U, (x + w) * U, z * U, (z + t) * U))
        x += w + gap
    return tuple(out)


def stripline(widths, b, eps, gap=0.0, t=0.0):
    planes = tuple(Rect(-FAR * U, FAR * U, z * U, z * U) for z in (0, b))
    return Section(traces(widths, (b - t) / 2, t, gap), planes, ((0, b * U, eps),), (-FAR * U, FAR * U), (0, b * U))


def microstrip(widths, h, eps, t=0.0, gap=0.0, **kw):
    return Section(traces(widths, -t, t, gap), (Rect(-2 * FAR * U, 2 * FAR * U, h * U, h * U),), ((0, h * U, eps),),
                   (-2 * FAR * U, 2 * FAR * U), (-2 * FAR * U, h * U), **kw)


@pytest.mark.parametrize("w", [50, 109, 200, 400])
def test_stripline(w):
    b, eps = 300, 4.3
    r = solve_section(stripline([w], b, eps))
    assert r.converged
    assert r.single().z0 == pytest.approx(ETA / 4 / math.sqrt(eps) / ratio(math.tanh(math.pi * w / 2 / b)), rel=TOL)


@pytest.mark.parametrize("w, gap", [(109, 146), (100, 100), (150, 75)])
def test_coupled_stripline(w, gap):
    b, eps = 300, 4.3
    odd = math.tanh(math.pi * w / 2 / b) / math.tanh(math.pi * (w + gap) / 2 / b)
    even = math.tanh(math.pi * w / 2 / b) * math.tanh(math.pi * (w + gap) / 2 / b)
    r = solve_section(stripline([w, w], b, eps, gap))
    assert r.differential().z0 == pytest.approx(2 * ETA / 4 / math.sqrt(eps) / ratio(odd), rel=TOL)
    c_even = r.c[0, 0] + r.c[0, 1]
    assert math.sqrt(eps) / C0 / c_even == pytest.approx(ETA / 4 / math.sqrt(eps) / ratio(even), rel=TOL)


def test_square_coax():
    """Inner square half as wide as the outer: C = 10.2341 eps0 (Riblet 1975, exact)."""
    walls = (Rect(-1e-4, 1e-4, 0, 0), Rect(-1e-4, 1e-4, 2e-4, 2e-4), Rect(-1e-4, -1e-4, 0, 2e-4), Rect(1e-4, 1e-4, 0, 2e-4))
    r = solve_section(Section((Rect(-5e-5, 5e-5, 5e-5, 1.5e-4),), walls, (), (-1e-4, 1e-4), (0, 2e-4)))
    assert r.c[0, 0] / EPS0 == pytest.approx(10.2341, rel=TOL)


@pytest.mark.parametrize("w", [60, 120, 240, 480])
def test_microstrip_hammerstad_jensen(w):
    h, eps = 120, 4.3
    u = w / h
    f = 6 + (2 * math.pi - 6) * math.exp(-((30.666 / u) ** 0.7528))
    z_air = ETA / 2 / math.pi * math.log(f / u + math.sqrt(1 + 4 / u / u))
    a = 1 + math.log((u**4 + (u / 52) ** 2) / (u**4 + 0.432)) / 49 + math.log(1 + (u / 18.1) ** 3) / 18.7
    b = 0.564 * ((eps - 0.9) / (eps + 3)) ** 0.053
    e = (eps + 1) / 2 + (eps - 1) / 2 * (1 + 10 / u) ** (-a * b)
    line = solve_section(microstrip([w], h, eps)).single()
    assert line.z0 == pytest.approx(z_air / math.sqrt(e), rel=TOL)
    assert line.eps_eff == pytest.approx(e, rel=TOL)


def test_delay_in_one_dielectric_is_that_of_the_dielectric():
    line = solve_section(stripline([109], 458, 4.1, t=18)).single()
    assert line.delay == pytest.approx(math.sqrt(4.1) / C0, rel=1e-9)


def test_thickness_and_mask_lower_the_impedance_and_etch_raises_it():
    flat, thick, masked, etched = (solve_section(s).single().z0 for s in (
        microstrip([182], 120, 4.3), microstrip([182], 120, 4.3, 35),
        microstrip([182], 120, 4.3, 35, coats=(Coat(0, 10 * U, 3.3, True),)),
        microstrip([182], 120, 4.3, 35, coats=(Coat(0, 10 * U, 3.3, True),), etch=18 * U)))
    assert masked < thick < flat
    assert masked < etched < thick


def test_the_coated_trace_agrees_with_a_four_times_finer_mesh(monkeypatch):
    from emsolver.si import field

    s = microstrip([109, 109], 120, 4.3, 35, 146, coats=(Coat(0, 10 * U, 3.3, True),), etch=10 * U)
    got = solve_section(s).differential().z0
    monkeypatch.setattr(field, "CELLS", 4 * field.CELLS)
    monkeypatch.setattr(field, "COAT_CELLS", 4 * field.COAT_CELLS)
    monkeypatch.setattr(field, "GROWTH", 1.2)
    assert got == pytest.approx(solve_section(s).differential().z0, rel=0.002)


def test_an_unequal_pair():
    """Balanced drive of an unequal pair, both halves alone far apart: the halves in series."""
    r = solve_section(stripline([100, 200], 300, 4.3, gap=3000))
    assert r.differential().z0 == pytest.approx(r.single(0).z0 + r.single(1).z0, rel=1e-3)
    assert np.allclose(r.c, r.c.T, rtol=1e-6)


def test_mirrored_and_turned_over_sections_agree():
    top = Section(traces([150], -35, 35), (Rect(-5e-3, 5e-3, 1e-4, 1e-4), Rect(2e-4, 5e-3, -35 * U, 0)), ((0, 1e-4, 4.0),),
                  (-5e-3, 5e-3), (-5e-3, 1e-4), (Coat(0, 1e-5, 3.3, True),), 1e-5, True)
    under = Section(traces([150], 0, 35), (Rect(-5e-3, 5e-3, -1e-4, -1e-4), Rect(-5e-3, -2e-4, 0, 35 * U)), ((-1e-4, 0, 4.0),),
                    (-5e-3, 5e-3), (-1e-4, 5e-3), (Coat(0, 1e-5, 3.3, False),), 1e-5, False)
    a, b = solve_section(top).single(), solve_section(under).single()
    assert a.z0 == pytest.approx(b.z0, rel=1e-3)
    assert a.eps_eff == pytest.approx(b.eps_eff, rel=1e-3)
