"""The partial-inductance kernels of the local field solve and their FFT operator (pdn/plane/local/peec.py; design
2026-12-23-plate-field-solve §6 and the unit checks of §8.1: partial inductances to 1e-6 relative).

The references are independent of the closed forms under test: Gauss-Legendre integrals of the Neumann kernel 1/R
(along the filaments, or over both cross-sections of filament_mutual). The grid is the solver's: g = 0.05 mm cells,
35 um copper split as FastHenry's nhinc=3 rh=2 (t/4, t/2, t/4). Units: m and H.
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from emsolver.constants import MU0
from emsolver.pdn.plane.local import peec
from scipy.special import roots_legendre

MM = 1e-3
G = 0.05 * MM  # grid pitch
T_CU = 35e-6  # 1 oz copper
D_CAV = 0.1 * MM  # the second layer's distance below the first (the matvec grids)


def _approx(expected, rel):
    """pytest.approx on relative error alone: its default absolute tolerance, 1e-12, is the size of these partial
    inductances (H) and of these lengths (m), and would pass anything."""
    return pytest.approx(expected, rel=rel, abs=0.0)


def _two_layers() -> tuple[np.ndarray, np.ndarray]:
    """Filament planes of two copper layers: the top one on z in [0, t], the other D_CAV below it."""
    offs, thick = peec.filament_split(T_CU)
    fil_z = np.concatenate([T_CU / 2 + offs, -D_CAV - T_CU / 2 + offs])
    return fil_z, np.concatenate([thick, thick])


# --------------------------------------------------------------------------------------------------------------------
# References


def _line_reference(l: float, dx: float, rho: float, n: int = 200) -> float:
    """mu0/4pi times the double line integral of 1/R over two parallel filaments of length l (axial offset dx, distance
    rho): the integral over x2 - x1 = u of its overlap weight l - |u - dx| (a triangle on [dx - l, dx + l]), by
    Gauss-Legendre on each piece between the weight's kink and u = 0, where 1/R peaks."""
    x, w = roots_legendre(n)
    cuts = sorted({dx - l, dx, dx + l} | ({0.0} if dx - l < 0.0 < dx + l else set()))
    total = 0.0
    for a, b in itertools.pairwise(cuts):
        u = (a + b) / 2 + (b - a) / 2 * x
        total += float(np.sum((b - a) / 2 * w * (l - np.abs(u - dx)) / np.hypot(u, rho)))
    return MU0 / (4 * math.pi) * total


def _overlap(u: np.ndarray, c: float, s1: float, s2: float) -> np.ndarray:
    """The length of the set of y1 in [-s1/2, s1/2] with y1 + u in c + [-s2/2, s2/2]: the weight of the difference
    variable u = y2 - y1 when two intervals are integrated over (a trapezoid)."""
    return np.maximum(0.0, np.minimum(s1 / 2, c + s2 / 2 - u) - np.maximum(-s1 / 2, c - s2 / 2 - u))


def _cuts(c: float, s1: float, s2: float) -> list[float]:
    """The overlap weight's kinks, and 0 if it lies inside (where filament_mutual may be singular)."""
    pts = {c - (s1 + s2) / 2, c - abs(s1 - s2) / 2, c + abs(s1 - s2) / 2, c + (s1 + s2) / 2}
    if min(pts) < 0.0 < max(pts):
        pts.add(0.0)
    return sorted(pts)


def _xs_reference(l, w1, t1, w2, t2, dx, dy, dz, n: int) -> float:
    """Partial mutual inductance of two parallel bars by quadrature over both cross-sections of filament_mutual:
    (1 / (w1 t1 w2 t2)) times the integral over y1, z1, y2, z2 of filament_mutual(l, dx, |(y2 - y1, z2 - z1)|),
    written in the difference variables (Y, Z) with their overlap weights.

    The (Y, Z) plane is cut at the weights' kinks and at 0, so each cell's integrand is smooth but at a corner on the
    origin, where filaments touch or overlap and filament_mutual has its kink or log singularity. Such a cell is split
    into two triangles with their apex on the origin and each is mapped to the unit square (Duffy: Y = a u, Z = b u v
    and Y = a u v, Z = b u, Jacobian |a b| u), with u graded as s^3 toward the apex, so Gauss-Legendre converges there
    too. The test checks the convergence (n against 1.5 n)."""
    x, wq = roots_legendre(n)
    s, ws = (x + 1) / 2, wq / 2
    u, wu = s**3, ws * 3 * s**2
    yc, zc = _cuts(dy, w1, w2), _cuts(dz, t1, t2)
    total = 0.0
    for y0, y1 in itertools.pairwise(yc):
        for z0, z1 in itertools.pairwise(zc):
            if 0.0 in (y0, y1) and 0.0 in (z0, z1):
                ay = y1 if y0 == 0.0 else y0
                az = z1 if z0 == 0.0 else z0
                uu, vv = np.meshgrid(u, s, indexing="ij")
                wt = np.outer(wu, ws) * abs(ay * az) * uu
                for yy, zz in ((ay * uu, az * uu * vv), (ay * uu * vv, az * uu)):
                    m = peec.filament_mutual(l, dx, np.hypot(yy, zz))
                    total += float(np.sum(wt * _overlap(yy, dy, w1, w2) * _overlap(zz, dz, t1, t2) * m))
            else:
                yy = (y0 + y1) / 2 + (y1 - y0) / 2 * x
                zz = (z0 + z1) / 2 + (z1 - z0) / 2 * x
                wy = (y1 - y0) / 2 * wq * _overlap(yy, dy, w1, w2)
                wz = (z1 - z0) / 2 * wq * _overlap(zz, dz, t1, t2)
                m = peec.filament_mutual(l, dx, np.hypot(yy[:, None], zz[None, :]))
                total += float(np.sum(np.outer(wy, wz) * m))
    return total / (w1 * t1 * w2 * t2)


# --------------------------------------------------------------------------------------------------------------------
# Constants and the filament split


def test_sigma_is_the_decks():
    assert peec.SIGMA_CU == 5.8e7  # the decks' SIGMA_PER_MM, 5.8e4 S/mm


def test_filament_split_is_fasthenrys():
    offs, thick = peec.filament_split(T_CU)
    assert thick == _approx([T_CU / 4, T_CU / 2, T_CU / 4], rel=1e-15)
    assert offs == _approx([-3 * T_CU / 8, 0.0, 3 * T_CU / 8], rel=1e-15)
    assert thick.sum() == _approx(T_CU, rel=1e-15)
    # the three planes tile the copper face to face
    assert offs - thick / 2 == _approx([-T_CU / 2, -T_CU / 4, T_CU / 4], rel=1e-15)
    assert offs + thick / 2 == _approx([-T_CU / 4, T_CU / 4, T_CU / 2], rel=1e-15)


# --------------------------------------------------------------------------------------------------------------------
# Filaments (Grover)


@pytest.mark.parametrize(
    "l, dx, rho",
    [(1 * MM, 0.0, 0.1 * MM), (1 * MM, 0.5 * MM, 0.1 * MM), (1 * MM, 2 * MM, 0.1 * MM), (G, 3 * G, 2 * G),
     (G, 0.0, 40 * G), (G, 2 * G, 0.0), (G, 41 * G, 0.0), (G, 400 * G, 3 * G), (G, 0.0, 565 * G),
     (G, 565 * G, 0.0), (G, 300 * G, 400 * G)])
def test_filament_mutual_is_the_neumann_integral(l, dx, rho):
    assert peec.filament_mutual(l, dx, rho) == _approx(_line_reference(l, dx, rho), rel=1e-12)
    assert peec.filament_mutual(l, -dx, rho) == peec.filament_mutual(l, dx, rho)


def test_filament_mutual_collinear_limits():
    # touching end to end: mu0/4pi 2 l ln 2 (Grover); overlapping on one line: infinite
    assert peec.filament_mutual(G, G, 0.0) == _approx(MU0 / (4 * math.pi) * 2 * G * math.log(2), rel=1e-14)
    assert peec.filament_mutual(G, 0.5 * G, 0.0) == math.inf
    # continuous at rho -> 0 when they do not overlap
    assert peec.filament_mutual(G, 2 * G, 1e-9 * G) == _approx(peec.filament_mutual(G, 2 * G, 0.0), rel=1e-12)
    # vectorised: one value per (dx, rho)
    rho = np.array([0.0, G, 10 * G])
    out = peec.filament_mutual(G, 2 * G, rho)
    assert out.shape == (3,)
    assert out == _approx([peec.filament_mutual(G, 2 * G, r) for r in rho], rel=1e-15)


# --------------------------------------------------------------------------------------------------------------------
# Bars (Hoer and Love)


@pytest.mark.parametrize("dx", [0.0, 0.5 * MM, 2 * MM])
def test_bar_mutual_filament_limit(dx):
    l, a, rho = 1 * MM, 1e-4 * MM, 0.1 * MM
    m = peec.bar_mutual(l, a, a, a, a, dx, rho, 0.0)
    assert m == _approx(peec.filament_mutual(l, dx, rho), rel=1e-6)


@pytest.mark.parametrize(
    "t1, t2, kx, ky, dz",
    [(T_CU / 4, T_CU / 4, 1, 0, 0.0), (T_CU / 4, T_CU / 4, 0, 1, 0.0), (T_CU / 4, T_CU / 4, 3, 2, 0.0),
     (T_CU / 4, T_CU / 4, 0, 0, 0.2 * MM), (T_CU / 4, T_CU / 4, 0, 0, 0.0), (T_CU / 4, T_CU / 2, 0, 0, 3 * T_CU / 8),
     (T_CU / 4, T_CU / 2, 1, 1, 3 * T_CU / 8), (T_CU / 4, T_CU / 4, 20, 20, 0.0), (T_CU / 4, T_CU / 4, 0, 40, 0.0),
     (T_CU / 4, T_CU / 4, 40, 0, 0.0)],
    ids=["1,0,0", "0,1,0", "3,2,0", "dz 0.2 mm", "self", "t/4 on t/2", "t/4 on t/2 at 1,1", "20,20,0", "0,40,0",
         "40,0,0"])
def test_bar_mutual_against_quadrature(t1, t2, kx, ky, dz):
    args = (G, G, t1, G, t2, kx * G, ky * G, dz)
    ref = _xs_reference(*args, n=48)
    assert _xs_reference(*args, n=32) == _approx(ref, rel=1e-10)  # the reference has converged past 1e-9
    assert peec.bar_mutual(*args) == _approx(ref, rel=1e-6)
    if (kx, ky, dz, t1) == (0, 0, 0.0, t2):
        assert peec.bar_self(G, G, t1) == _approx(ref, rel=1e-6)


@pytest.mark.parametrize(
    "l, w, t", [(G, G, T_CU / 4), (G, G, T_CU / 2), (G, G, T_CU), (1 * MM, 0.2 * MM, T_CU), (2 * MM, G, T_CU / 4)])
def test_bar_self_additivity(l, w, t):
    halves = 2 * peec.bar_self(l, w, t) + 2 * peec.bar_mutual(l, w, t, w, t, l, 0.0, 0.0)
    assert peec.bar_self(2 * l, w, t) == _approx(halves, rel=1e-10)


@pytest.mark.parametrize(
    "t1, t2, kx, ky, dz",
    [(T_CU / 4, T_CU / 4, 2, 0, 0.0), (T_CU / 4, T_CU / 4, 0, 2, 0.0), (T_CU / 4, T_CU / 4, 2, 2, 0.0),
     (T_CU / 4, T_CU / 4, 3, 0, 0.0), (T_CU / 2, T_CU / 2, 3, 3, 0.0), (T_CU / 4, T_CU / 2, 2, 3, 3 * T_CU / 8),
     (T_CU / 4, T_CU / 4, 0, 0, 0.1 * MM), (T_CU / 2, T_CU / 4, 1, 0, 0.08 * MM)])
def test_bar_mutual_closed_form_meets_the_cross_section_quadrature(t1, t2, kx, ky, dz):
    # bar_mutual takes Hoer and Love's closed form near and the cross-section quadrature of Grover's form once the bars
    # are QUAD_GAP sizes apart (where the closed form's 64-term sum cancels); about the switch both are exact
    args = (G, G, t1, G, t2, np.array(kx * G), np.array(ky * G), np.array(dz))
    assert peec._hoer_love(*args) == _approx(peec._xs_quadrature(*args), rel=1e-10)


def test_bar_mutual_is_even_and_reciprocal():
    t1, t2 = T_CU / 4, T_CU / 2
    m = peec.bar_mutual(G, G, t1, G, t2, 2 * G, 3 * G, 3 * T_CU / 8)
    assert peec.bar_mutual(G, G, t1, G, t2, -2 * G, -3 * G, -3 * T_CU / 8) == _approx(m, rel=1e-14)
    assert peec.bar_mutual(G, G, t2, G, t1, 2 * G, 3 * G, 3 * T_CU / 8) == _approx(m, rel=1e-14)
    out = peec.bar_mutual(G, G, t1, G, t2, np.array([2 * G, 0.0]), np.array([3 * G, 0.0]), 3 * T_CU / 8)
    assert out.shape == (2,)
    assert out[0] == _approx(m, rel=1e-14)


# --------------------------------------------------------------------------------------------------------------------
# K_NEAR


def _ring_miss(k: int) -> float:
    """The worst relative miss of filament_mutual against bar_mutual over the offsets k cells away (Chebyshev: one of
    |kx|, |ky| is k) and every pair of the filament planes of 35 um copper, g = 0.05 mm bars."""
    offs, thick = peec.filament_split(T_CU)
    j = np.arange(k + 1)
    kx = np.concatenate([j, np.full(k + 1, k)])
    ky = np.concatenate([np.full(k + 1, k), j])
    worst = 0.0
    for a in range(3):
        for b in range(3):
            dz = offs[b] - offs[a]
            bm = peec.bar_mutual(G, G, thick[a], G, thick[b], kx * G, ky * G, dz)
            fm = peec.filament_mutual(G, kx * G, np.hypot(ky * G, dz))
            worst = max(worst, float(np.max(np.abs(fm / bm - 1))))
    return worst


def test_k_near_switch():
    assert peec.K_NEAR == 41  # measured: 1.026e-4 at 40 cells, 9.76e-5 at 41 (side by side, the t/4 planes)
    assert _ring_miss(peec.K_NEAR) <= 1e-4
    assert _ring_miss(peec.K_NEAR - 1) > 1e-4
    # and from it on
    for k in (peec.K_NEAR + 1, peec.K_NEAR + 4, 2 * peec.K_NEAR, 400):
        assert _ring_miss(k) <= 1e-4


# --------------------------------------------------------------------------------------------------------------------
# The kernel table


def test_kernel_table_entries():
    shape = nx, ny = (50, 45)
    fil_z, fil_t = _two_layers()
    table = peec.kernel_table(G, shape, fil_z, fil_t)
    assert table.shape == (6, 6, 2 * nx - 1, 2 * ny - 1)
    c = (nx - 1, ny - 1)
    for a in range(6):
        assert table[a, a, c[0], c[1]] == _approx(peec.bar_self(G, G, fil_t[a]), rel=1e-13)
    near = [(1, 0), (0, 1), (3, 2), (2, 3), (40, 0), (0, 40), (40, 40), (12, 40)]
    far = [(41, 0), (0, 41), (41, 3), (40, 44), (49, 44), (45, 12)]
    for a, b in [(0, 0), (0, 1), (1, 1), (0, 2), (2, 1), (0, 3), (4, 1), (5, 5)]:
        dz = fil_z[b] - fil_z[a]
        for kx, ky in near:
            want = peec.bar_mutual(G, G, fil_t[a], G, fil_t[b], kx * G, ky * G, dz)
            for sx, sy in [(1, 1), (-1, 1), (1, -1), (-1, -1)]:
                got = table[a, b, c[0] + sx * kx, c[1] + sy * ky]
                assert got == _approx(want, rel=1e-12), (a, b, kx, ky)
        for kx, ky in far:
            want = peec.filament_mutual(G, kx * G, math.hypot(ky * G, dz))
            for sx, sy in [(1, 1), (-1, 1), (1, -1), (-1, -1)]:
                got = table[a, b, c[0] + sx * kx, c[1] + sy * ky]
                assert got == _approx(want, rel=1e-12), (a, b, kx, ky)


def test_kernel_symmetry():
    shape = (50, 45)
    fil_z, fil_t = _two_layers()
    table = peec.kernel_table(G, shape, fil_z, fil_t)
    # table[a, b, +k] == table[b, a, -k]: the partial inductance matrix is symmetric
    assert np.array_equal(table, table.transpose(1, 0, 2, 3)[:, :, ::-1, ::-1])
    # and, x-bars on a uniform grid, even in each offset alone
    assert np.array_equal(table, table[:, :, ::-1, :])
    assert np.array_equal(table, table[:, :, :, ::-1])
    assert np.all(table > 0)


# --------------------------------------------------------------------------------------------------------------------
# The FFT operator


def _rel(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.linalg.norm(np.ravel(a - b)) / np.linalg.norm(np.ravel(b)))


def test_fft_matvec_equals_dense():
    rng = np.random.default_rng(3)
    shape = (20, 15)
    fil_z, fil_t = _two_layers()
    table = peec.kernel_table(G, shape, fil_z, fil_t)
    conv = peec.Convolver(table, shape)
    d = peec.dense(table, shape)
    assert d.shape == (6 * 300, 6 * 300)
    assert np.array_equal(d, d.T)
    # currents on a random copper pattern: some cells carry none
    i = rng.standard_normal((6, *shape)) * (rng.random((6, *shape)) < 0.7)
    out = conv.matvec(i)
    assert out.shape == i.shape
    assert _rel(out, (d @ i.ravel()).reshape(i.shape)) <= 1e-10
    # flat in, flat out; complex currents (the solve's)
    assert conv.matvec(i.ravel()).shape == (i.size,)
    ic = i + 1j * rng.standard_normal(i.shape)
    assert _rel(conv.matvec(ic.ravel()), d @ ic.ravel()) <= 1e-10


def test_fft_matvec_reaches_the_far_kernel():
    # a grid wider than K_NEAR, so the filament formula is in play: sampled outputs against the direct sum
    rng = np.random.default_rng(5)
    shape = nx, ny = (60, 50)
    fil_z, fil_t = _two_layers()
    table = peec.kernel_table(G, shape, fil_z, fil_t)
    i = rng.standard_normal((6, nx, ny))
    out = peec.Convolver(table, shape).matvec(i)
    got, want = [], []
    for a, px, py in [(0, 0, 0), (1, 59, 49), (2, 30, 0), (3, 0, 25), (4, 59, 0), (5, 17, 33), (0, 45, 40)]:
        win = table[a, :, nx - 1 - px:2 * nx - 1 - px, ny - 1 - py:2 * ny - 1 - py]
        want.append(float(np.sum(win * i)))
        got.append(out[a, px, py])
    assert _rel(np.array(got), np.array(want)) <= 1e-10


def test_convolver_on_a_general_table():
    # a table with neither symmetry: the operator's convention, y[a, p] = sum over b, q of table[a, b, q - p] i[b, q]
    rng = np.random.default_rng(7)
    shape = nx, ny = (7, 5)
    table = rng.standard_normal((2, 2, 2 * nx - 1, 2 * ny - 1))
    d = peec.dense(table, shape)
    p, q = (0, 2, 3), (1, 6, 0)  # (plane, x, y)
    assert d[p[0] * nx * ny + p[1] * ny + p[2], q[0] * nx * ny + q[1] * ny + q[2]] == (
        table[p[0], q[0], q[1] - p[1] + nx - 1, q[2] - p[2] + ny - 1])
    i = rng.standard_normal((2, nx, ny)) + 1j * rng.standard_normal((2, nx, ny))
    assert _rel(peec.Convolver(table, shape).matvec(i).ravel(), d @ i.ravel()) <= 1e-12


def test_convolver_refuses_a_table_of_another_grid():
    fil_z, fil_t = _two_layers()
    table = peec.kernel_table(G, (6, 5), fil_z, fil_t)
    with pytest.raises(ValueError):
        peec.Convolver(table, (5, 6))
