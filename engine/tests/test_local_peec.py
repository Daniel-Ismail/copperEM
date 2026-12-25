"""The partial-inductance kernels of the local field solve and their FFT operator (pdn/plane/local/peec.py; design
2026-12-23-plate-field-solve §6 and the unit checks of §8.1: partial inductances to 1e-6 relative).

The references are independent of the closed forms under test: Gauss-Legendre integrals of the Neumann kernel 1/R
(along the filaments, or over both cross-sections of filament_mutual). The grid is the solver's: g = 0.05 mm cells,
35 um copper split as FastHenry's nhinc=3 rh=2 (t/4, t/2, t/4). Units: m and H.
"""

from __future__ import annotations

import collections
import dataclasses
import itertools
import math

import numpy as np
import pytest
import scipy.sparse as sp
import shapely
from emsolver.constants import C0, MU0, PLATING_DEFAULT_M
from emsolver.model import (
    Board,
    CopperLayer,
    Dielectric,
    Pad,
    Stackup,
    Track,
    Via,
    Zone,
)
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.local import kernels, krylov, peec, window
from scipy.special import roots_legendre
from shapely import affinity
from shapely.geometry import Point, Polygon, box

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


def test_split_modules_are_importable_from_peec():
    """peec.py's kernels (kernels.py) and its preconditioners and GMRES solve (krylov.py) moved out of it (review I4)
    are the same objects under peec's names, and each module is in LOCAL_SOURCES (the gate's stamp)."""
    from emsolver.pdn.plane.local import LOCAL_SOURCES, kernels, krylov

    for name in ("filament_split", "filament_mutual", "bar_mutual", "bar_self", "kernel_table", "Convolver", "dense",
                 "K_NEAR", "QUAD_GAP", "LEN_SPLIT", "MEM_LIMIT", "_hoer_love", "_xs_quadrature"):
        assert getattr(peec, name) is getattr(kernels, name), name
    for name in ("NotConverged", "COARSE_K", "COARSE_ALPHA", "COARSE_MAX", "_Precond", "_TwoLevel"):
        assert getattr(peec, name) is getattr(krylov, name), name
    assert {"kernels.py", "krylov.py", "peec.py"} <= set(LOCAL_SOURCES)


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


# --------------------------------------------------------------------------------------------------------------------
# The solve (design §6, unit checks §8.1): boards built by hand, a window spec on each, field_l against closed forms


def _stack(*layers: tuple[str, float], gaps: tuple[float, ...] = ()) -> Stackup:
    """Copper layers (name, thickness m) in stack order, the dielectrics between them `gaps` thick (air)."""
    return Stackup([CopperLayer(n, k, t) for k, (n, t) in enumerate(layers)], [Dielectric(d, 1.0, 0.0) for d in gaps])


def _ring(g) -> list[tuple[float, float]]:
    return [(float(x), float(y)) for x, y in list(g.exterior.coords)[:-1]]


def _fill(net: str, layer: str, geom) -> Zone:
    """A zone of geom's polygons, each with holes cut along x = its first hole's centroid's x until no piece has one
    (a KiCad fill's rings have none)."""
    rings, todo = [], list(getattr(geom, "geoms", [geom]))
    while todo:
        p = todo.pop()
        if p.is_empty:
            continue
        if not p.interiors:
            rings.append(_ring(p))
            continue
        x0, y0, x1, y1 = p.bounds
        xm = Polygon(p.interiors[0]).centroid.x
        for half in (box(x0 - 1, y0 - 1, xm, y1 + 1), box(xm, y0 - 1, x1 + 1, y1 + 1)):
            cut = p.intersection(half)
            todo += [q for q in getattr(cut, "geoms", [cut]) if q.geom_type == "Polygon"]
    return Zone(net, layer, rings)


def _rect_pad(ref: str, number: str, net: str, layer: str, cx: float, cy: float, sx: float, sy: float) -> Pad:
    return Pad(ref, number, net, (layer,), "rect", (cx * MM, cy * MM), (sx * MM, sy * MM), 0.0)


def _board(stack: Stackup, bbox_mm, nets, zones=(), pads=(), vias=(), tracks=()) -> Board:
    x0, y0, x1, y1 = (v * MM for v in bbox_mm)
    return Board("<test>", "0" * 64, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], stack, list(nets), list(pads),
                 list(tracks), [], list(vias), list(zones), [], [])


def _spec(board: Board, plus, minus, layers, *, shorts=(), cavities=()) -> window.WindowSpec:
    """A window spec over the board's outline: the port across the pads plus and minus ("ref:number") on the first of
    layers, no body."""
    xs, ys = zip(*board.outline)
    return window.WindowSpec("P", "multi_pin", (min(xs), min(ys), max(xs), max(ys)), tuple(layers), tuple(plus),
                             tuple(minus), None, tuple(shorts), tuple(cavities), 0.0, 0.0, 0.0, layers[0])


def _grover_rectangle(a: float, b: float, w: float, t: float) -> float:
    """Grover's rectangle (Inductance Calculations, 1946, ch. 8): a closed a x b loop of a w x t bar, its sides
    straight conductors of GMD R = 0.2235 (w + t), as its partial inductances: L = 2 (L_a + L_b - M_a(b) - M_b(a)),
    the self term of a side of length l (mu0 / 2 pi) (l asinh(l / R) - sqrt(l^2 + R^2) + R), the mutual of two
    opposite sides D apart the same with D for R."""
    r = 0.2235 * (w + t)

    def part(l: float, d: float) -> float:
        return MU0 / (2 * math.pi) * (l * math.asinh(l / d) - math.hypot(l, d) + d)

    return 2 * (part(a, r) + part(b, r) - part(a, b) - part(b, a))


def test_rectangular_loop():
    """A 10 x 5 mm loop (centre line) of 0.2 mm x 35 um trace in air at 1 kHz, the port across a 0.1 mm gap in its
    long side: Grover's rectangle with GMD 0.2235 (w + t), within 2 %. The trace is a fill with square corners; each
    end at the gap is a 0.05 mm pad (one cell across the trace: the port's tie)."""
    w = 0.2
    outer, inner = box(-w / 2, -w / 2, 10 + w / 2, 5 + w / 2), box(w / 2, w / 2, 10 - w / 2, 5 - w / 2)
    loop = outer.difference(inner).difference(box(4.95, -1, 5.05, 1))
    loop = affinity.scale(loop, MM, MM, origin=(0, 0))
    board = _board(_stack(("F.Cu", T_CU)), (-0.5, -0.5, 10.5, 5.5), ["VDD"], [_fill("VDD", "F.Cu", loop)],
                   [_rect_pad("P1", "1", "VDD", "F.Cu", 4.925, 0, 0.05, w),
                    _rect_pad("P1", "2", "VDD", "F.Cu", 5.075, 0, 0.05, w)])
    spec = _spec(board, ["P1:1"], ["P1:2"], ["F.Cu"])
    got = peec.field_l(board, spec, peec.G_DEFAULT_M, f=1e3)
    want = _grover_rectangle(10 * MM, 5 * MM, w * MM, T_CU)
    assert got == _approx(want, rel=0.02)


def _hammerstad_jensen_l(w: float, h: float, t: float) -> float:
    """L' (H/m) of a microstrip w wide, t thick, h over its plane, in air: Hammerstad and Jensen's Z0 (E. Hammerstad
    and O. Jensen, "Accurate models for microstrip computer-aided design", IEEE MTT-S Int. Microwave Symp. Dig.,
    1980, pp. 407-409) at eps_r 1, u = w / h widened by the thickness correction du1 = (t / pi h) ln(1 + 4 e / (t / h
    coth^2 sqrt(6.517 u))), divided by c0: Z0 = (eta0 / 2 pi) ln(f(u1) / u1 + sqrt(1 + (2 / u1)^2)), f(u) = 6 + (2 pi
    - 6) exp(-(30.666 / u)^0.7528)."""
    u = w / h
    du = t / (math.pi * h) * math.log(1 + 4 * math.e / (t / h / math.tanh(math.sqrt(6.517 * u)) ** 2))
    u1 = u + du
    fu = 6 + (2 * math.pi - 6) * math.exp(-((30.666 / u1) ** 0.7528))
    eta0 = MU0 * C0
    z0 = eta0 / (2 * math.pi) * math.log(fu / u1 + math.sqrt(1 + (2 / u1) ** 2))
    return z0 / C0


def _microstrip(w: float, h: float, length: float):
    """A VDD trace w wide (mm) on F.Cu from x = 0 to x = length over a GND plane on In1, h below it (air), the plane
    10 h past the copper on every side. Its ends are 0.6 mm square lands: the far one shorted to the plane (a 0.3 mm
    drill short), the near one the port's plus pad, beside a 0.6 mm GND land 1 mm away whose 0.3 mm via enters the
    plane, the port's minus pad. The ends are the same for every length."""
    land = 0.6
    vdd = shapely.union_all([box(0, -w / 2, length, w / 2), box(-land / 2, -land / 2, land / 2, land / 2),
                             box(length - land / 2, -land / 2, length + land / 2, land / 2)])
    gnd_top = box(-1 - land / 2, -land / 2, -1 + land / 2, land / 2)
    m = 10 * h
    x0, y0, x1, y1 = -1 - land / 2 - m, -max(w, land) / 2 - m, length + land / 2 + m, max(w, land) / 2 + m
    scale = (lambda g: affinity.scale(g, MM, MM, origin=(0, 0)))
    board = _board(_stack(("F.Cu", T_CU), ("In1.Cu", T_CU), gaps=(h * MM,)), (x0, y0, x1, y1), ["VDD", "GND"],
                   [_fill("VDD", "F.Cu", scale(vdd)), _fill("GND", "F.Cu", scale(gnd_top)),
                    _fill("GND", "In1.Cu", scale(box(x0, y0, x1, y1)))],
                   [_rect_pad("C1", "1", "VDD", "F.Cu", 0, 0, land, land),
                    _rect_pad("C1", "2", "GND", "F.Cu", -1, 0, land, land)],
                   [Via("GND", (-1 * MM, 0.0), 0.6 * MM, 0.3 * MM, ("F.Cu", "In1.Cu"))])
    cavs, _ = find_cavities(board, "VDD", "GND", fringing=False)
    short = window.Short((length * MM, 0.0), cavs[0].index, 0.15 * MM + PLATING_DEFAULT_M)
    return board, _spec(board, ["C1:1"], ["C1:2"], ["F.Cu", "In1.Cu"], shorts=[short], cavities=cavs)


@pytest.mark.xfail(strict=True, reason="Ruling R4.3, a measured gap, the tolerance kept: at g = 0.05 mm with 35 um copper L' reads +10.1, +7.5, +6.1, +5.2 % over Hammerstad-Jensen (w/h 0.5, 1, 2, 5). The cause is the decks' discretisation, which this solve shares: their 3-filament thickness split (filament_split, nhinc=3 rh=2) puts t / 4 on the separation (+4.4 %), the grid across the width the rest (10 um copper +2.3 % at w/h 5; w/h 1 +4.4 % at g 0.05, +2.9 % at g 0.025). FastHenry's own pair decks, of the same split, read +17.8 and +21.7 % over the via pair's closed form (test_via_pair_in_a_plate_pair)")
@pytest.mark.parametrize("w_over_h", [0.5, 1, 2, 5])
def test_microstrip_over_a_plane(w_over_h):
    """L' of a microstrip h = 0.2 mm over a plane (_microstrip), w / h in {0.5, 1, 2, 5}: (L(20 mm) - L(10 mm)) / 10
    mm, the ends' share cancelled, against Hammerstad and Jensen's L' at eps_r 1 with their thickness correction,
    within 3 %."""
    h = 0.2
    l20, l10 = (peec.field_l(*_microstrip(w_over_h * h, h, length), peec.G_DEFAULT_M) for length in (20, 10))
    got = (l20 - l10) / (10 * MM)
    assert got == _approx(_hammerstad_jensen_l(w_over_h * h * MM, h * MM, T_CU), rel=0.03)


PAIR = {"via_drill_mm": 0.25, "plating_mm": 0.025, "antipad_mm": 0.8, "plane_t_mm": 0.035, "cavity_mm": 0.1}
ANTIPAD_GAP_MM = 0.05  # make_cases' pair cases: the antipad stops this far short of the return via's barrel


def _via_pair(s_over_r: float):
    """make_cases' pair case (PAIR_COMMON: 0.25 mm drill, 0.025 mm plating, 0.8 mm antipad, 35 um plates 0.1 mm
    apart) in 10 x 10 mm plates: the GND plate on F.Cu, the VDD plate on In1. The return barrel at (s / 2, 0) shorts
    them; the port via at (-s / 2, 0) runs from its VDD pad on F.Cu, in the GND plate's antipad (radius min(0.4, s -
    r - 0.05) mm, make_cases.pair_geometry), down to the VDD plate. The port: across that pad and a ring of the GND
    plate round the antipad, one cell wide (make_cases' ring contact)."""
    r = PAIR["via_drill_mm"] / 2 + PAIR["plating_mm"]
    s = s_over_r * r
    r_a = min(PAIR["antipad_mm"] / 2, s - r - ANTIPAD_GAP_MM)
    t, d = PAIR["plane_t_mm"] * MM, PAIR["cavity_mm"] * MM
    port = (-s / 2 * MM, 0.0)
    plate = box(-5 * MM, -5 * MM, 5 * MM, 5 * MM)
    hole = Point(port).buffer(r_a * MM, quad_segs=32)
    ring = Point(port).buffer((r_a + 0.05) * MM, quad_segs=32).difference(hole)
    rel = affinity.translate(ring, -port[0], -port[1])
    board = _board(_stack(("F.Cu", t), ("In1.Cu", t), gaps=(d,)), (-5, -5, 5, 5), ["VDD", "GND"],
                   [_fill("GND", "F.Cu", plate.difference(hole)), _fill("VDD", "In1.Cu", plate)],
                   [Pad("V1", "1", "VDD", ("F.Cu",), "circle", port, (2 * r * MM, 2 * r * MM), 0.0),
                    Pad("R1", "1", "GND", ("F.Cu",), "custom", port, (0.0, 0.0), 0.0,
                        custom=((tuple(rel.exterior.coords), tuple(rel.interiors[0].coords)),))],
                   [Via("VDD", port, 2 * r * MM, PAIR["via_drill_mm"] * MM, ("F.Cu", "In1.Cu"))])
    cavs, _ = find_cavities(board, "VDD", "GND", fringing=False)
    short = window.Short((s / 2 * MM, 0.0), cavs[0].index, r * MM)
    return board, _spec(board, ["V1:1"], ["R1:1"], ["F.Cu", "In1.Cu"], shorts=[short], cavities=cavs), s * MM, r * MM


@pytest.mark.xfail(strict=True, reason="Ruling R4.3, a measured gap, the tolerance kept: 35.39 and 69.82 pH (s/r 2.5, 5, g = 0.05 mm) against the closed form's 27.73 and 62.67 (+27.6, +11.4 %). The cause is the decks' discretisation, which this solve shares: the plates' 3-filament thickness split and the grid at the antipad and the ring contact, none of them in the closed form. FastHenry's own decks of this geometry (pair_2p5, pair_5) share them and read 33.75 and 73.80 pH, +21.7 and +17.8 % over it; test_via_pair_against_fasthenry holds this solve to them")
@pytest.mark.parametrize("s_over_r", [2.5, 5.0])
def test_via_pair_in_a_plate_pair(s_over_r):
    """A via pair across a plate pair (_via_pair) against the two-cylinder (mu0 d / pi) acosh(s / 2r), d the cavity,
    within 2 %."""
    board, spec, s, r = _via_pair(s_over_r)
    want = MU0 * PAIR["cavity_mm"] * MM / math.pi * math.acosh(s / (2 * r))
    assert peec.field_l(board, spec, peec.G_DEFAULT_M) == _approx(want, rel=0.02)


def _pair_reference(name: str) -> float:
    """FastHenry's recorded L (H) of make_cases' pair deck `name` (mount_l_cases.json "pair_cases"): its <name>_fine
    deck's (fh_scale 0.5) where that is recorded and moved FastHenry by more than 2 % against the deck's own, the
    deck's own otherwise (design §8.2: validation/deck_references.reference, the rule test_local_cases reads)."""
    from deck_references import reference
    from emsolver.pdn.mounting import load_cases

    return reference({c["geometry"]["name"]: c["reference_h"] for c in load_cases()["pair_cases"]}, name)[0]


def _recorded_pairs() -> set[str]:
    from emsolver.pdn.mounting import load_cases

    return {c["geometry"]["name"] for c in load_cases()["pair_cases"]}


def test_pair_reference_takes_fine_only_where_it_moved(monkeypatch):
    """The pair gate's reference follows design §8.2 (review I1): <name>_fine's value only where that deck is
    recorded and moved FastHenry by more than 2 % against the deck's own value, the deck's own otherwise."""
    from emsolver.pdn import mounting

    def doc(**refs):
        return {"pair_cases": [{"geometry": {"name": n}, "reference_h": v} for n, v in refs.items()]}

    for refs, want in (({"pair_5": 73.8e-12}, 73.8e-12), ({"pair_5": 73.8e-12, "pair_5_fine": 74.9e-12}, 73.8e-12),
                       ({"pair_5": 73.8e-12, "pair_5_fine": 72.4e-12}, 73.8e-12),
                       ({"pair_5": 73.8e-12, "pair_5_fine": 75.4e-12}, 75.4e-12),
                       ({"pair_5": 73.8e-12, "pair_5_fine": 72.2e-12}, 72.2e-12)):
        monkeypatch.setattr(mounting, "load_cases", lambda refs=refs: doc(**refs))
        assert _pair_reference("pair_5") == want, refs


# Ruling R4.3, a measured miss, the tolerance kept: pair_5 reads -5.39 % at g = 0.05 mm (69.82 against 73.80 pH) and
# -4.60 % at 0.025 mm (70.41 pH, 120 iterations, 114 s): the solve moves +0.84 % a halving of g. The deck's own
# convergence is pair_5_fine (make_cases.PENDING: pair_5 at a 0.025 mm mesh), which the test reads once it is recorded;
# the mark then comes off by itself. strict: it has to come off when the case passes.
PAIR_5_PENDING = pytest.mark.xfail("pair_5_fine" not in _recorded_pairs(), strict=True,
                                   reason="R4.3 pair_5: -5.39 % at g 0.05 mm, -4.60 % at 0.025 mm (5 % allowed); "
                                          "the deck's convergence awaits pair_5_fine")


@pytest.mark.parametrize("name, s_over_r", [("pair_2p5", 2.5), pytest.param("pair_5", 5.0, marks=PAIR_5_PENDING)])
def test_via_pair_against_fasthenry(name, s_over_r):
    """The via pair (_via_pair: make_cases' PAIR_COMMON geometry in 10 x 10 mm plates) against FastHenry's recorded
    pair decks of that geometry (pair_2p5, pair_5; their _fine deck where recorded), within 5 % (the field solver
    against the decks, design §8.2), at G_DEFAULT_M, the decks' mesh. Measured: pair_2p5 +4.87 % (35.39 against
    33.75 pH; -0.77 % at 0.025 mm, where the 0.175 mm antipad and the 0.05 mm gap to the return barrel are resolved:
    grid_pitch has no pitch for it, a feature below 2 G_MIN_M); pair_5 -5.39 % (PAIR_5_PENDING)."""
    board, spec, _, _ = _via_pair(s_over_r)
    got, want = peec.field_l(board, spec, peec.G_DEFAULT_M), _pair_reference(name)
    print(f"{name}: field {got * 1e12:.3f} pH, FastHenry {want * 1e12:.3f} pH ({(got / want - 1) * 100:+.2f} %)")
    assert got == _approx(want, rel=0.05)


def _relief(gap: float) -> tuple[Board, window.WindowSpec]:
    """A 1 mm VDD pad in a hole of the F.Cu VDD plate `gap` (mm) wider than it all round, joined to the plate by four
    0.3 mm spokes (path_mixed_rail_spokes' relief), over a GND plate on In1; a GND pad 2 mm away in a 0.12 mm
    clearance, its via into the In1 plate; a 0.3 mm short joins the plates 3 mm from the pad (the closure)."""
    plate = box(-4, -3, 4, 3).difference(box(-0.5 - gap, -0.5 - gap, 0.5 + gap, 0.5 + gap))
    plate = plate.difference(box(1.38, -0.62, 2.62, 0.62))
    reach = 0.5 + gap + 0.13
    spokes = [Track("F.Cu", "VDD", (x0 * MM, y0 * MM), (x1 * MM, y1 * MM), 0.3 * MM)
              for x0, y0, x1, y1 in ((-0.4, 0, -reach, 0), (0.4, 0, reach, 0), (0, -0.4, 0, -reach),
                                     (0, 0.4, 0, reach))]
    board = _board(_stack(("F.Cu", T_CU), ("In1.Cu", T_CU), gaps=(0.2 * MM,)), (-4, -3, 4, 3), ["VDD", "GND"],
                   [_fill("VDD", "F.Cu", affinity.scale(plate, MM, MM, origin=(0, 0))),
                    _fill("GND", "In1.Cu", box(-4 * MM, -3 * MM, 4 * MM, 3 * MM))],
                   [_rect_pad("C1", "1", "VDD", "F.Cu", 0, 0, 1, 1), _rect_pad("C1", "2", "GND", "F.Cu", 2, 0, 1, 1)],
                   [Via("GND", (2 * MM, 0.0), 0.4 * MM, 0.2 * MM, ("F.Cu", "In1.Cu"))], spokes)
    cavs, _ = find_cavities(board, "VDD", "GND", fringing=False)
    short = window.Short((-3 * MM, 0.0), cavs[0].index, 0.15 * MM + PLATING_DEFAULT_M)
    return board, _spec(board, ["C1:1"], ["C1:2"], ["F.Cu", "In1.Cu"], shorts=[short], cavities=cavs)


def _loop_board():
    """test_rectangular_loop's loop (its board and spec)."""
    w = 0.2
    outer, inner = box(-w / 2, -w / 2, 10 + w / 2, 5 + w / 2), box(w / 2, w / 2, 10 - w / 2, 5 - w / 2)
    loop = affinity.scale(outer.difference(inner).difference(box(4.95, -1, 5.05, 1)), MM, MM, origin=(0, 0))
    board = _board(_stack(("F.Cu", T_CU)), (-0.5, -0.5, 10.5, 5.5), ["VDD"], [_fill("VDD", "F.Cu", loop)],
                   [_rect_pad("P1", "1", "VDD", "F.Cu", 4.925, 0, 0.05, w),
                    _rect_pad("P1", "2", "VDD", "F.Cu", 5.075, 0, 0.05, w)])
    return board, _spec(board, ["P1:1"], ["P1:2"], ["F.Cu"])


def _p4_window():
    """The p4 deck's window (path_plate_pad_p4, C1's port, window_board with its body): test_perf's budget window."""
    from emsolver.pdn.mounting import load_cases
    from emsolver.pdn.plane import paths
    from emsolver.pdn.plane.validated import _path_ports

    case = next(c for c in load_cases()["path_cases"] if c["geometry"]["name"] == "path_plate_pad_p4")
    board, spec, cavs, every, _, islands = _path_ports(case)
    ports, _ = paths.find_reliefs(board, spec, cavs, every[:len(case["geometry"]["ports"])], islands)
    return window.window_board(board, spec, cavs, ports[0], True, islands=islands)


_AGREE = {
    "loop": (lambda: _loop_board(), 1e3),
    "microstrip": (lambda: _microstrip(0.2, 0.2, 10), peec.F_FASTHENRY),
    "via_pair": (lambda: _via_pair(2.5)[:2], peec.F_FASTHENRY),
    "relief": (lambda: _relief(0.12), peec.F_FASTHENRY),
    "p4": (_p4_window, peec.F_FASTHENRY),
}


@pytest.mark.parametrize("case", list(_AGREE))
def test_preconditioners_agree(case):
    """The two-level preconditioner (the default, PRECONDITIONER) and the near-field blocks alone (precond="near",
    the reference) solve one system: the same L within 10 RESID_TOL on the unit cases and the p4 window; on the p4
    window the two-level in fewer iterations (at 1 kHz the loop's near-field blocks, its resistance, take 2
    iterations alone and 3 with the correction)."""
    build, f = _AGREE[case]
    board, spec = build()
    assert peec.PRECONDITIONER == "two_level"
    near = peec.field_solve(board, spec, peec.G_DEFAULT_M, f, precond="near")
    two = peec.field_solve(board, spec, peec.G_DEFAULT_M, f)
    print(f"{case}: near {near.l * 1e12:.6f} pH in {near.iterations}, two-level {two.l * 1e12:.6f} pH in "
          f"{two.iterations} ({two.coarse} coarse functions)")
    assert (near.precond, two.precond) == ("near", "two_level")
    assert abs(two.l - near.l) <= 10 * peec.RESID_TOL * abs(near.l)
    assert case != "p4" or two.iterations < near.iterations


def test_preconditioner_is_checked():
    board, spec = _loop_board()
    with pytest.raises(ValueError, match="preconditioner"):
        peec.field_solve(board, spec, peec.G_DEFAULT_M, 1e3, precond="multigrid")


def test_two_level_preconditioner_is_divergence_free():
    """The coarse correction's branch currents (W y: stream-function hats, hole loops, pad loops) satisfy KCL, so the
    two-level preconditioner's do; its restriction is W's transpose on the cotree (the Galerkin pair of M W[cot] =
    W)."""
    board, spec = _relief(0.12)
    grid = peec._grid(board, spec, G)
    net = peec._network(board, spec, grid)
    sysm = peec._System(grid, net, 2 * math.pi * peec.F_FASTHENRY)
    pre = peec._TwoLevel(sysm, peec._Precond(sysm))
    assert pre.coarse > 0
    lp = sysm.loops
    nb = net.n_branches
    a = sp.csr_matrix((np.concatenate([np.ones(nb), -np.ones(nb)]),
                       (np.concatenate([net.tail, net.head]), np.concatenate([np.arange(nb)] * 2))),
                      shape=(net.n_nodes, nb))
    w = pre.w.toarray()
    assert np.abs(a @ w).max() <= 1e-12 * np.abs(w).max()
    m = np.column_stack([lp.currents(w[lp.cot, k]) for k in range(0, w.shape[1], max(1, w.shape[1] // 7))])
    assert np.abs(m - w[:, ::max(1, w.shape[1] // 7)]).max() <= 1e-12 * np.abs(w).max()
    rng = np.random.default_rng(1)
    xp = pre.apply(rng.standard_normal(lp.n) + 1j * rng.standard_normal(lp.n))
    # the apply runs FFT convolutions and the coarse solve: its round-off is larger than W's own products above
    # (Windows' maths library lands at about 1.3e4 machine epsilons here, Linux below 4.5e3)
    assert np.abs(a @ xp).max() <= 1e5 * np.finfo(float).eps * np.abs(xp).max()


def test_two_level_coarse_space_is_a_basis(monkeypatch):
    """The coarse correction is that of the coarse space, span W, whatever functions span it: the hats restricted to
    the copper can coincide (path_pad_over_own_pour at 0.05 mm: two hats on the one plaquette of a via disc's sliver
    past its pad carry the same three link currents), and the Galerkin A_c = W^T Z W of dependent functions is
    singular (its LU's pivots 1e-19 of the largest there; the solve's true residual 1e6 after 400 iterations). With
    every function given twice, the preconditioner is the same as with each once, its coarse space as large, and
    the solve converges to the same L."""
    board, spec = _relief(0.12)
    once = peec.field_solve(board, spec, G)
    grid = peec._grid(board, spec, G)
    net = peec._network(board, spec, grid)
    sysm = peec._System(grid, net, 2 * math.pi * peec.F_FASTHENRY)
    pre1 = peec._TwoLevel(sysm, peec._Precond(sysm, blocks=True))
    real = krylov._coarse_space

    def twice(s):
        cx, cy, lay, k = real(s)
        return sp.hstack([cx, cx], format="csc"), sp.hstack([cy, cy], format="csc"), np.concatenate([lay, lay]), k

    monkeypatch.setattr(krylov, "_coarse_space", twice)
    pre2 = peec._TwoLevel(sysm, peec._Precond(sysm, blocks=True))
    assert pre2.coarse == pre1.coarse > 0
    rng = np.random.default_rng(2)
    r = rng.standard_normal(sysm.loops.n) + 1j * rng.standard_normal(sysm.loops.n)
    x1, x2 = pre1.apply(r), pre2.apply(r)
    assert np.isfinite(x2).all()
    assert np.abs(x2 - x1).max() <= 1e-8 * np.abs(x1).max()
    two = peec.field_solve(board, spec, G)
    assert two.coarse == once.coarse
    assert abs(two.l - once.l) <= 10 * peec.RESID_TOL * abs(once.l)


def _big_plates(size_mm: float):
    """Two size_mm square plates 0.1 mm apart (VDD on F.Cu, GND on In1), a 0.4 mm pad pair at the centre, a short
    1 mm away: a window far past the memory limit at G_MIN_M."""
    h = size_mm / 2
    board = _board(_stack(("F.Cu", T_CU), ("In1.Cu", T_CU), gaps=(0.1 * MM,)), (-h, -h, h, h), ["VDD", "GND"],
                   [_fill("VDD", "F.Cu", box(-h * MM, -h * MM, h * MM, h * MM).difference(
                       box(0.6 * MM, -0.2 * MM, 1.2 * MM, 0.2 * MM))),
                    _fill("GND", "In1.Cu", box(-h * MM, -h * MM, h * MM, h * MM))],
                   [_rect_pad("C1", "1", "VDD", "F.Cu", 0, 0, 0.4, 0.4),
                    _rect_pad("C1", "2", "GND", "F.Cu", 0.9, 0, 0.2, 0.2)],
                   [Via("GND", (0.9 * MM, 0.0), 0.2 * MM, 0.1 * MM, ("F.Cu", "In1.Cu"))])
    cavs, _ = find_cavities(board, "VDD", "GND", fringing=False)
    short = window.Short((-1 * MM, 0.0), cavs[0].index, 0.15 * MM + PLATING_DEFAULT_M)
    return board, _spec(board, ["C1:1"], ["C1:2"], ["F.Cu", "In1.Cu"], shorts=[short], cavities=cavs)


def test_memory_limit_refuses_before_allocating():
    """R4.4: a window whose estimated peak memory passes MEM_LIMIT (6 GB) is refused with ValueError naming the
    estimate, before its grid is drawn (100 x 100 mm plates at G_MIN_M: 1.3e8 cells; traced memory stays under 50 MB);
    so is a kernel table, a dense operator or a Convolver of a grid that large."""
    import tracemalloc

    assert peec.MEM_LIMIT == 6e9
    board, spec = _big_plates(100.0)
    tracemalloc.start()
    try:
        with pytest.raises(ValueError, match=r"estimated peak memory [0-9.]+ GB.*6 GB"):
            peec.field_solve(board, spec, peec.G_MIN_M)
        with pytest.raises(ValueError, match="estimated peak memory"):
            peec.field_l(board, spec, peec.G_MIN_M)
        fz, ft = np.array([0.0, -0.1 * MM]), np.array([T_CU, T_CU])
        with pytest.raises(ValueError, match="estimated peak memory"):
            peec.kernel_table(G, (8000, 8000), fz, ft)
        big = np.broadcast_to(np.float64(1.0), (2, 2, 2 * 6000 - 1, 2 * 6000 - 1))
        with pytest.raises(ValueError, match="estimated peak memory"):
            peec.Convolver(big, (6000, 6000))
        with pytest.raises(ValueError, match="estimated peak memory"):
            peec.dense(np.broadcast_to(np.float64(1.0), (2, 2, 599, 599)), (300, 300))
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 50e6, peak


def test_memory_estimate_covers_the_solve():
    """The estimate (peak_bytes) bounds the solve's traced peak memory on the relief window, and is within 4 times
    of it (a useful bound, not a blanket refusal)."""
    import tracemalloc

    board, spec = _relief(0.12)
    est = peec.peak_bytes(board, spec, G)
    tracemalloc.start()
    try:
        peec.field_solve(board, spec, G)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    print(f"relief window: estimate {est / 1e6:.1f} MB, traced peak {peak / 1e6:.1f} MB")
    assert peak <= est <= 4 * peak


def test_grid_pitch():
    """The largest of G_STEPS at most half the smallest copper feature or gap (§6): 0.3 mm spokes in 0.12 mm gaps
    give 0.05 mm; a 0.04 mm gap 0.0125 mm (0.025 mm is more than half of it); a 0.02 mm gap none (below G_MIN_M)."""
    assert peec.G_STEPS == (0.05e-3, 0.025e-3, 0.0125e-3)
    assert (peec.G_DEFAULT_M, peec.G_MIN_M) == (0.05e-3, 0.0125e-3)
    assert peec.grid_pitch(*_relief(0.12)) == 0.05e-3
    assert peec.grid_pitch(*_relief(0.04)) == 0.0125e-3
    assert peec.grid_pitch(*_relief(0.02)) is None


# ---- the rasterisation (fix round 2, F1): the board's lattice, half-open ties, the drawn widths; the pitch is the
# feature rule alone (fix round 3, ruling R4.12)

def _track_window(width_mm: float, edges_mm: tuple[float, float], axis: str = "x", plate: bool = False,
                  bbox_mm=(-3.0, -1.5, 3.0, 1.5)):
    """A VDD track `width_mm` wide on F.Cu between two VDD pads at its ends (0.6 mm square, 2 mm either side of the
    middle), running along `axis`, its edges across at edges_mm (lo, lo + width); with plate, the track runs from
    the first pad into a 1 x 3 mm VDD fill (x 1.5..2.5 or y likewise) in place of the second pad."""
    lo, hi = edges_mm
    assert abs(hi - lo - width_mm) < 1e-12
    c = (lo + hi) / 2

    def xy(u: float, v: float) -> tuple[float, float]:
        return (u, v) if axis == "x" else (v, u)

    track = Track("F.Cu", "VDD", tuple(v * MM for v in xy(-2.0, c)), tuple(v * MM for v in xy(2.0, c)), width_mm * MM)
    pads = [Pad("P1", "1", "VDD", ("F.Cu",), "rect", tuple(v * MM for v in xy(-2.0, c)), (0.6 * MM, 0.6 * MM), 0.0)]
    zones = []
    if plate:
        x0, y0 = xy(1.5, c - 1.5)
        x1, y1 = xy(2.5, c + 1.5)
        zones.append(_fill("VDD", "F.Cu", box(x0 * MM, y0 * MM, x1 * MM, y1 * MM)))
        pads.append(Pad("P1", "2", "VDD", ("F.Cu",), "rect", tuple(v * MM for v in xy(2.2, c)), (0.4 * MM, 0.4 * MM),
                        0.0))
    else:
        pads.append(Pad("P1", "2", "VDD", ("F.Cu",), "rect", tuple(v * MM for v in xy(2.0, c)),
                        (0.6 * MM, 0.6 * MM), 0.0))
    if axis == "y":
        bbox_mm = (bbox_mm[1], bbox_mm[0], bbox_mm[3], bbox_mm[2])
    board = _board(_stack(("F.Cu", T_CU)), bbox_mm, ["VDD"], zones, pads, tracks=[track])
    return board, _spec(board, ["P1:1"], ["P1:2"], ["F.Cu"])


def _across(board, spec, g: float, axis: str = "x") -> int:
    """The track's drawn width in cells: the copper cells across it on the lattice line through its middle."""
    grid = peec._grid(board, spec, g)
    X, Y = grid.xy()
    if axis == "x":
        i = int(np.argmin(np.abs(X[:, 0])))
        return int(np.count_nonzero(grid.lab[0, i, :] >= 0))
    j = int(np.argmin(np.abs(Y[0, :])))
    return int(np.count_nonzero(grid.lab[0, :, j] >= 0))


def _half_open_count(lo: float, hi: float, g: float) -> int:
    """Cell centres (m + 1/2) g in [lo, hi) (mm, the pitch g mm): the half-open rule's count, by exact rationals."""
    from fractions import Fraction

    a, b, p = Fraction(str(lo)), Fraction(str(hi)), Fraction(str(g))
    return math.ceil(b / p - Fraction(1, 2)) - math.ceil(a / p - Fraction(1, 2))


def test_grid_cells_lie_on_the_board_lattice():
    """The grid's cells are the board's lattice of pitch g, [i g, (i + 1) g) in board coordinates, whatever W's
    bounding box: its first cell's corner a multiple of g, the cells covering the box. A 1 mm square on that lattice
    is drawn (1 mm / g)^2 cells at every pitch, its edges on cell boundaries."""
    sq = box(-0.5 * MM, -0.25 * MM, 0.5 * MM, 0.75 * MM)
    board = _board(_stack(("F.Cu", T_CU)), (-1.013, -0.987, 1.0071, 1.033), ["VDD"], [_fill("VDD", "F.Cu", sq)],
                   [_rect_pad("P1", "1", "VDD", "F.Cu", -0.3, 0, 0.2, 0.2),
                    _rect_pad("P1", "2", "VDD", "F.Cu", 0.3, 0, 0.2, 0.2)])
    spec = _spec(board, ["P1:1"], ["P1:2"], ["F.Cu"])
    x0, y0, x1, y1 = spec.bbox
    for g in (0.1 * MM, *peec.G_STEPS):
        grid = peec._grid(board, spec, g)
        for o in (grid.x0, grid.y0):
            assert abs(o / g - round(o / g)) < 1e-9, (g, o)
        assert grid.x0 <= x0 < grid.x0 + g and grid.y0 <= y0 < grid.y0 + g
        assert grid.x0 + (grid.nx - 1) * g < x1 <= grid.x0 + grid.nx * g
        assert grid.y0 + (grid.ny - 1) * g < y1 <= grid.y0 + grid.ny * g
        n = round(1 * MM / g)
        assert np.count_nonzero(grid.lab >= 0) == n * n, g
        assert peec.cells(board, spec, g) == n * n


def test_ties_are_half_open():
    """A cell centre on a copper edge is a tie, settled half-open: a fill [a, b) x [c, d) whose edges all lie on cell
    centres holds the centres x in [a, b), y in [c, d), (b - a) / g by (d - c) / g cells, not two fewer each way (the
    strict rule dropped both edge rows); the same at a board offset of 1e-15 m either way (an edge's rounding)."""
    g = peec.G_DEFAULT_M
    for eps in (0.0, 1e-15, -1e-15):
        rect = box(-0.125 * MM + eps, -0.375 * MM - eps, 0.125 * MM - eps, 0.375 * MM + eps)
        board = _board(_stack(("F.Cu", T_CU)), (-1, -1, 1, 1), ["VDD"], [_fill("VDD", "F.Cu", rect)],
                       [_rect_pad("P1", "1", "VDD", "F.Cu", 0, -0.2, 0.1, 0.1),
                        _rect_pad("P1", "2", "VDD", "F.Cu", 0, 0.2, 0.1, 0.1)])
        grid = peec._grid(board, _spec(board, ["P1:1"], ["P1:2"], ["F.Cu"]), g)
        ii, jj = np.nonzero(grid.lab[0] >= 0)
        assert (ii.max() - ii.min() + 1, jj.max() - jj.min() + 1) == (5, 15), eps
        assert ii.size == 75, eps
        X, _ = grid.xy()
        assert X[ii, jj].min() == pytest.approx(-0.125 * MM, abs=1e-12)  # the tie on the low edge is in
        assert X[ii, jj].max() == pytest.approx(0.075 * MM, abs=1e-12)  # the one on the high edge out


@pytest.mark.parametrize("g_mm", [0.1, 0.05, 0.025])
@pytest.mark.parametrize("width_mm", [0.25, 0.3, 0.5])
@pytest.mark.parametrize("axis", ["x", "y"])
@pytest.mark.parametrize("place", ["centred", "lattice"])
def test_tracks_are_drawn_at_their_width(g_mm, width_mm, axis, place):
    """Audit 1's widths (0.25, 0.3 and 0.5 mm tracks) at 0.1, 0.05 and 0.025 mm, along x and y, centred on a round
    coordinate (the audit's decks: the edges at +-w/2, on cell centres where w / g is odd) or with an edge on a lattice
    line. A width of n g is drawn n cells across wherever it lies; any other width the half-open count of its
    centres, floor or ceil of w / g and never a cell more (the strict rule drew 0.25 as 0.20 at 0.05 mm, 0.5 as 0.40
    at 0.1 mm)."""
    lo = -width_mm / 2 if place == "centred" else 0.0
    board, spec = _track_window(width_mm, (lo, lo + width_mm), axis)
    g = g_mm * MM
    n = _across(board, spec, g, axis)
    want = _half_open_count(lo, lo + width_mm, g_mm)
    assert n == want
    k = width_mm / g_mm
    if abs(k - round(k)) < 1e-9:
        assert n == round(k)
    else:
        assert n in (math.floor(k), math.ceil(k))


def _edges_across(board, spec, g: float, axis: str = "x") -> tuple[float, float]:
    """The track's drawn edges (m) across it on the lattice line through its middle: the low edge of its first copper
    cell there and the high edge of its last."""
    grid = peec._grid(board, spec, g)
    X, Y = grid.xy()
    if axis == "x":
        line, o = grid.lab[0, int(np.argmin(np.abs(X[:, 0]))), :] >= 0, grid.y0
    else:
        line, o = grid.lab[0, :, int(np.argmin(np.abs(Y[0, :])))] >= 0, grid.x0
    (k,) = np.nonzero(line)
    assert k.size and k[-1] - k[0] + 1 == k.size  # one run of cells
    return o + k[0] * g, o + (k[-1] + 1) * g


def test_grid_pitch_is_the_feature_rule_alone():
    """Ruling R4.12: grid_pitch is the rule of §6 alone, the largest of G_STEPS at most half the smallest copper
    feature or gap in W. A conductor drawn off its width does not refine it: a 0.26 mm track centred on a round
    coordinate is 6 cells at 0.05 mm (+15.4 %), a 0.275 mm one 5 or 6 (-9 or +9 %), with an edge on the lattice or
    not, alone or run into a plate, along x or y, and each takes 0.05 mm (each is wider than 2 g). The bound that
    remains off the lattice: each edge is drawn within g / 2 of its place (half-open: exactly g / 2 only where it
    lies on a cell centre), so a width within one cell, under g, at every pitch. What that costs is left to the
    offline convergence gate of §8.5 (dL moves at most 3 % of L_2D(W) from g to g / 2; Task 7)."""
    g0 = peec.G_DEFAULT_M
    tracks = [(0.26, -0.13), (0.26, 0.0), (0.275, -0.1375), (0.275, 0.0)]
    for w, lo in tracks:
        for axis in ("x", "y"):
            board, spec = _track_window(w, (lo, lo + w), axis)
            assert peec.grid_pitch(board, spec) == g0, (w, lo, axis)
            for g in peec.G_STEPS:
                a, b = _edges_across(board, spec, g, axis)
                assert abs(a - lo * MM) <= g / 2 * (1 + 1e-9) and abs(b - (lo + w) * MM) <= g / 2 * (1 + 1e-9)
                assert abs(b - a - w * MM) < g, (w, lo, axis, g)
    board, spec = _track_window(0.26, (-0.13, 0.13))
    a, b = _edges_across(board, spec, g0)
    assert b - a == pytest.approx(0.3 * MM, rel=1e-9)  # 6 cells: +15.4 %, kept
    for axis in ("x", "y"):
        board, spec = _track_window(0.26, (-0.13, 0.13), axis, plate=True)
        assert peec.grid_pitch(board, spec) == g0, axis
        a, b = _edges_across(board, spec, g0, axis)
        assert b - a == pytest.approx(0.3 * MM, rel=1e-9), axis


def _diagonal_width(board, spec, g: float, reach: float = 1.0 * MM) -> float:
    """The drawn width (m) of a track at 45 degrees through the origin: the mean of its copper cells on each lattice
    column x = (i + 1/2) g within `reach` of the origin (clear of its pads), times g, projected on its normal (over
    sqrt 2)."""
    grid = peec._grid(board, spec, g)
    X, _ = grid.xy()
    cols = np.flatnonzero(np.abs(X[:, 0]) <= reach)
    return float(np.mean([np.count_nonzero(grid.lab[0, i, :] >= 0) for i in cols])) * g / math.sqrt(2)


def test_a_track_at_45_degrees_is_drawn_within_the_diagonal_resolution():
    """A 0.3 mm track at 45 degrees: its drawn width (_diagonal_width: the cells across each lattice line, projected
    on its normal) is within the diagonal lattice's resolution, g / sqrt(2), of its width at each pitch (+6.07, +0.17
    and -2.77 % at 0.05, 0.025 and 0.0125 mm), and grid_pitch keeps 0.05 mm (ruling R4.12: the drawn width does not
    refine the pitch)."""
    w = 0.3
    track = Track("F.Cu", "VDD", (-1.5 * MM, -1.5 * MM), (1.5 * MM, 1.5 * MM), w * MM)
    pads = [_rect_pad("P1", "1", "VDD", "F.Cu", -1.5, -1.5, 0.6, 0.6), _rect_pad("P1", "2", "VDD", "F.Cu", 1.5, 1.5,
                                                                                0.6, 0.6)]
    board = _board(_stack(("F.Cu", T_CU)), (-2.5, -2.5, 2.5, 2.5), ["VDD"], [], pads, tracks=[track])
    spec = _spec(board, ["P1:1"], ["P1:2"], ["F.Cu"])
    errs = {}
    for g in peec.G_STEPS:
        drawn = _diagonal_width(board, spec, g)
        errs[g] = drawn / (w * MM) - 1
        assert abs(drawn - w * MM) <= g / math.sqrt(2) * (1 + 1e-9), (g, drawn)
    print({round(g * 1e3, 4): f"{e * 100:+.2f} %" for g, e in errs.items()})
    assert peec.grid_pitch(board, spec) == peec.G_DEFAULT_M


def _stub_window(exposed_mm: float, width_mm: float = 0.26, pieces: int = 1):
    """A VDD track width_mm wide, centred on y = 0 (drawn 6 cells at 0.05 mm, +15.4 %, for 0.26 mm), from the
    centre of one 0.6 mm square VDD pad to the centre of another, the pads exposed_mm apart edge to edge: the track's
    exposed run (the part no pad covers) exposed_mm long; drawn as `pieces` collinear tracks end to end."""
    s = exposed_mm / 2 + 0.3
    xs = np.linspace(-s, s, pieces + 1)
    tracks = [Track("F.Cu", "VDD", (a * MM, 0.0), (b * MM, 0.0), width_mm * MM) for a, b in itertools.pairwise(xs)]
    pads = [_rect_pad("P1", "1", "VDD", "F.Cu", -s, 0, 0.6, 0.6), _rect_pad("P1", "2", "VDD", "F.Cu", s, 0, 0.6, 0.6)]
    board = _board(_stack(("F.Cu", T_CU)), (-s - 1, -1, s + 1, 1), ["VDD"], [], pads, tracks=tracks)
    return board, _spec(board, ["P1:1"], ["P1:2"], ["F.Cu"])


def test_a_track_between_pads_keeps_the_pitch():
    """Ruling R4.12: a 0.26 mm track (drawn 6 cells at 0.05 mm, +15.4 %) between two pads keeps 0.05 mm, exposed
    0.2 mm (shorter than it is wide) or 0.4 mm, and drawn as one track or as 7 end to end (each 0.14 mm, shorter than
    wide); it is drawn 6 cells across its exposed middle in each."""
    g0 = peec.G_DEFAULT_M
    for exposed, pieces in ((0.2, 1), (0.4, 1), (0.4, 7)):
        board, spec = _stub_window(exposed, pieces=pieces)
        assert peec.grid_pitch(board, spec) == g0, (exposed, pieces)
        a, b = _edges_across(board, spec, g0)
        assert b - a == pytest.approx(0.3 * MM, rel=1e-9), (exposed, pieces)


def test_the_package_holds_no_width_measure():
    """Ruling R4.15: drawn_widths and its helpers (DrawnWidth, _conductors, _runs, _cross_sections), read by nothing
    but tests once grid_pitch dropped the width rule (R4.12), are not in the package frozen and hashed by Task 7; the
    tests measure a drawn width from the cells themselves (_across, _edges_across, _diagonal_width)."""
    for name in ("drawn_widths", "DrawnWidth", "_conductors", "_runs", "_cross_sections"):
        assert not hasattr(peec, name), name


_BODY_SHIFTS = ((0, 0), (7, 3), (-13, 11), (101, -37), (-240, 155), (1999, 1003))  # cells (i, j) a board moves by


def _body_window(n: int, on_centres: bool, turns: int, shift: tuple[int, int] = (0, 0)):
    """A two-pad decap with its body (§5), the body n cells of G long from pad centre to pad centre: C1:1 (VDD, 0.4
    mm square) on the F.Cu VDD plate, C1:2 (GND) in a 0.1 mm clearance of it with its via into the In1 GND plate, a
    short between the plates 1.8 mm past C1:2, the body 0.3 mm (6 cells) wide. The pad centres on lattice lines, or
    on cell centres (on_centres); the board turned `turns` quarter turns about C1:1 (the body along +x, +y, -x, -y)
    and moved by `shift` cells."""
    g, length = G / MM, n * G / MM
    o = g / 2 if on_centres else 0.0

    def at(x: float, y: float) -> tuple[float, float]:
        for _ in range(turns):
            x, y = -y, x
        return x + shift[0] * g + o, y + shift[1] * g + o

    def rect(x0: float, y0: float, x1: float, y1: float) -> tuple[float, float, float, float]:
        (a, b), (c, d) = at(x0, y0), at(x1, y1)
        return min(a, c), min(b, d), max(a, c), max(b, d)

    bb = rect(-1.5, -1.0, length + 2.5, 1.0)
    plate = box(*bb).difference(box(*rect(length - 0.3, -0.3, length + 0.3, 0.3)))
    (vx, vy), (gx, gy), (sx, sy) = at(0.0, 0.0), at(length, 0.0), at(length + 1.8, 0.0)
    board = _board(_stack(("F.Cu", T_CU), ("In1.Cu", T_CU), gaps=(0.2 * MM,)), bb, ["VDD", "GND"],
                   [_fill("VDD", "F.Cu", affinity.scale(plate, MM, MM, origin=(0, 0))),
                    _fill("GND", "In1.Cu", affinity.scale(box(*bb), MM, MM, origin=(0, 0)))],
                   [_rect_pad("C1", "1", "VDD", "F.Cu", vx, vy, 0.4, 0.4),
                    _rect_pad("C1", "2", "GND", "F.Cu", gx, gy, 0.4, 0.4)],
                   [Via("GND", (gx * MM, gy * MM), 0.3 * MM, 0.15 * MM, ("F.Cu", "In1.Cu"))])
    cavs, _ = find_cavities(board, "VDD", "GND", fringing=False)
    short = window.Short((sx * MM, sy * MM), cavs[0].index, 0.15 * MM + PLATING_DEFAULT_M)
    spec = dataclasses.replace(_spec(board, ["C1:1"], ["C1:2"], ["F.Cu", "In1.Cu"], shorts=[short], cavities=cavs),
                               kind="two_pad", body=((vx * MM, vy * MM), (gx * MM, gy * MM), 0.3 * MM))
    return board, spec


def _body_parts(board, spec, shift: tuple[int, int]) -> tuple[dict, dict, set]:
    """The body's parts at G as _network settles them, on the board's lattice less `shift` (cell (i, j) its cell (i
    + shift[0], j + shift[1])): ({cell: part}, {cell: its centre's distance along the body from its plus end, in
    cells} over all the body's cells, the body's links (i, j, "x" or "y") from a cell to the next). A part is "plus
    cut" or "minus cut" (the cells of the port's two nodes), "plus end" or "minus end" (the body's cells joined to
    C1:1's or C1:2's node on F.Cu)."""
    grid = peec._grid(board, spec, G)
    net = peec._network(board, spec, grid)
    nl, nx, ny = grid.lab.shape
    node = net.node.reshape(nl, nx, ny)
    i0, j0 = round(grid.x0 / G) - shift[0], round(grid.y0 / G) - shift[1]

    def pad_node(q: Pad) -> int:
        return int(node[0, math.floor((q.center[0] - grid.x0) / G), math.floor((q.center[1] - grid.y0) / G)])

    names = {int(net.tail[-1]): "plus cut", int(net.head[-1]): "minus cut",
             pad_node(board.pads[0]): "plus end", pad_node(board.pads[1]): "minus end"}
    (ax, ay), (bx, by), _ = spec.body
    ux, uy = (bx - ax) / math.hypot(bx - ax, by - ay), (by - ay) / math.hypot(bx - ax, by - ay)
    a = (ax / G - shift[0], ay / G - shift[1])
    parts, along = {}, {}
    for i, j in zip(*np.nonzero(grid.lab[-1] >= 0)):
        cell = (int(i) + i0, int(j) + j0)
        along[cell] = round((cell[0] + 0.5 - a[0]) * ux + (cell[1] + 0.5 - a[1]) * uy, 6)
        if int(node[-1, i, j]) in names:
            parts[cell] = names[int(node[-1, i, j])]
    links = {(int(i) + i0, int(j) + j0, d) for d, m in (("x", net.lx[-1]), ("y", net.ly[-1]))
             for i, j in zip(*np.nonzero(m))}
    return parts, along, links


@pytest.mark.parametrize("turns", [0, 1, 2, 3])
@pytest.mark.parametrize("on_centres", [False, True], ids=["ends_on_lines", "ends_on_centres"])
@pytest.mark.parametrize("n", [19, 20])
def test_the_body_cut_is_half_open_on_the_lattice(n, on_centres, turns):
    """Ruling R4.16: the body's cut and ends (_network) are settled half-open on the lattice. A body of an odd (19)
    or even (20) number of cells, its ends (the pad centres) on lattice lines or on cell centres, along +x, +y, -x or
    -y, moved by whole cells (_BODY_SHIFTS): each of its four parts is one column of its 6 cells across; the two cut
    columns adjacent, with no link between them, and the cut within g / 2 of the body's middle; the plus end its
    first column and the minus end its last; and every part and link is the same at every shift. (Before the ruling
    a centre on the middle, an odd body with its ends on lattice lines, or on an end, a body with its ends on cell
    centres, fell to either side by the rounding of its coordinates: a cut of 0, 1 or 2 columns, an empty end,
    ValueError.)"""
    seen = []
    for shift in _BODY_SHIFTS:
        parts, along, links = _body_parts(*_body_window(n, on_centres, turns, shift), shift)
        col: dict[str, set] = {}
        for cell, part in parts.items():
            col.setdefault(part, set()).add(along[cell])
        assert {p: len(c) for p, c in col.items()} == dict.fromkeys(
            ("plus end", "plus cut", "minus cut", "minus end"), 1), (shift, col)
        assert sorted(collections.Counter(parts.values()).values()) == [6, 6, 6, 6], shift
        (pe,), (pc,), (mc,), (me,) = (col[p] for p in ("plus end", "plus cut", "minus cut", "minus end"))
        assert (pe, me) == (min(along.values()), max(along.values())), (shift, pe, me)
        assert mc == pytest.approx(pc + 1) and abs((pc + mc) / 2 - n / 2) <= 0.5 + 1e-9, (shift, pc, mc)
        for i, j, d in links:
            ends = {parts.get((i, j)), parts.get((i + 1, j) if d == "x" else (i, j + 1))}
            assert ends != {"plus cut", "minus cut"}, (shift, i, j, d)
        seen.append((frozenset(parts.items()), frozenset(links)))
    assert len(set(seen)) == 1, (n, on_centres, turns)


@pytest.mark.parametrize("on_centres", [False, True], ids=["ends_on_lines", "ends_on_centres"])
@pytest.mark.parametrize("n", [19, 20])
def test_a_body_reads_one_l_wherever_it_lies(n, on_centres):
    """Ruling R4.16: the decap of _body_window, moved by whole cells, reads one L to round-off (field_l at G), odd and
    even bodies, their ends on lattice lines or on cell centres."""
    got = [peec.field_l(*_body_window(n, on_centres, 0, shift), G) for shift in _BODY_SHIFTS[:3]]
    print(n, on_centres, [f"{v * 1e12:.9f}" for v in got])
    assert max(got) - min(got) <= 1e-9 * abs(got[0]), got


def test_not_converged_raises(monkeypatch):
    """The iterative solve stops at its cap: past it without RESID_TOL, NotConverged."""
    monkeypatch.setattr(peec, "RESID_TOL", 1e-30)
    monkeypatch.setattr(peec, "MAX_ITER", 3)
    board, spec = _relief(0.12)
    with pytest.raises(peec.NotConverged):
        peec.field_l(board, spec, peec.G_DEFAULT_M)


def test_f_fasthenry_is_the_decks():
    from emsolver.pdn.plane import validated

    assert peec.F_FASTHENRY == validated.F_FASTHENRY == 1e8


def _tiny_grid(nx: int, ny: int) -> peec._Grid:
    """A two-layer grid (35 um and 18 um copper, 0.12 mm apart) with no copper: _GridField's input."""
    lab = np.full((2, nx, ny), -1, dtype=np.int8)
    return peec._Grid(G, 0.0, 0.0, nx, ny, ("A", "B"), np.array([T_CU, 18e-6]),
                      np.array([0.0, -(0.12 * MM + (T_CU + 18e-6) / 2)]), lab, ("VDD",), {}, None, 0.0)


def test_grid_field_is_the_kernel_tables():
    """The solve's FFT operator (_GridField: one spectrum per kind of plane pair, the bins' F x F products) is the
    dense operator of kernel_table for the x-bars and of kernel_table's y-bar recipe, kernel_table(g, (ny, nx), ...)
    .transpose(0, 1, 3, 2), for the y-bars, to round-off; and the recipe is the y-bars' bar_mutual (along y, across
    x)."""
    nx, ny = 7, 5
    grid = _tiny_grid(nx, ny)
    fz, ft = peec._planes(grid)
    field = peec._GridField(grid)
    rng = np.random.default_rng(3)
    i = rng.standard_normal((fz.size, nx, ny)) + 1j * rng.standard_normal((fz.size, nx, ny))
    tables = (peec.kernel_table(G, (nx, ny), fz, ft), peec.kernel_table(G, (ny, nx), fz, ft).transpose(0, 1, 3, 2))
    for d, table in enumerate(tables):
        want = (peec.dense(table, (nx, ny)) @ i.ravel()).reshape(i.shape)
        assert np.abs(field.apply(d, i) - want).max() <= 1e-12 * np.abs(want).max()
    ty = tables[1]
    for a, b, kx, ky in ((0, 4, 2, 3), (1, 1, 0, 1), (2, 5, 6, 0)):
        m = peec.bar_mutual(G, G, ft[a], G, ft[b], ky * G, kx * G, fz[b] - fz[a])
        assert ty[a, b, kx + nx - 1, ky + ny - 1] == _approx(m, rel=1e-12)


def test_loop_basis_and_preconditioner():
    """The tree-cotree basis (_Loops) on the loop board: M j satisfies KCL with j on the cotree, M^T is its transpose
    (w . M j = M^T w . j), and the preconditioner's branch currents satisfy KCL."""
    w = 0.2
    loop = box(-w / 2, -w / 2, 10 + w / 2, 5 + w / 2).difference(box(w / 2, w / 2, 10 - w / 2, 5 - w / 2))
    loop = affinity.scale(loop.difference(box(4.95, -1, 5.05, 1)), MM, MM, origin=(0, 0))
    board = _board(_stack(("F.Cu", T_CU)), (-0.5, -0.5, 10.5, 5.5), ["VDD"], [_fill("VDD", "F.Cu", loop)],
                   [_rect_pad("P1", "1", "VDD", "F.Cu", 4.925, 0, 0.05, w),
                    _rect_pad("P1", "2", "VDD", "F.Cu", 5.075, 0, 0.05, w)])
    spec = _spec(board, ["P1:1"], ["P1:2"], ["F.Cu"])
    grid = peec._grid(board, spec, G)
    net = peec._network(board, spec, grid)
    sysm = peec._System(grid, net, 2 * math.pi * 1e8)
    lp = sysm.loops
    nb = net.n_branches
    a = np.zeros((net.n_nodes, nb))
    np.add.at(a, (net.tail, np.arange(nb)), 1.0)
    np.add.at(a, (net.head, np.arange(nb)), -1.0)
    rng = np.random.default_rng(0)
    j = rng.standard_normal(lp.n) + 1j * rng.standard_normal(lp.n)
    x = lp.currents(j)
    assert np.abs(a @ x).max() <= 1e-12 * np.abs(x).max()
    assert np.array_equal(x[lp.cot], j)
    wv = rng.standard_normal(nb) + 1j * rng.standard_normal(nb)
    assert abs(wv @ x - lp.project(wv) @ j) <= 1e-12 * abs(wv @ x)
    xp = peec._Precond(sysm).apply(rng.standard_normal(lp.n) + 0j)
    assert np.abs(a @ xp).max() <= 1e-12 * np.abs(xp).max()


def test_loop_basis_past_int32_node_products():
    """The tree-cotree basis on a network of more than 46341 nodes (the via pair's 10 x 10 mm plates, 79942), where a
    node pair's key n_a * n_nodes + n_b passes 2^31: csgraph's breadth-first order is int32, and a product taken in
    int32 picked the wrong tree branches (M j broke KCL by 1.2 times its largest current, and M^T was not its
    transpose, by 0.42)."""
    board, spec, _, _ = _via_pair(2.5)
    grid = peec._grid(board, spec, G)
    net = peec._network(board, spec, grid)
    assert net.n_nodes ** 2 > 2 ** 31
    lp = peec._Loops(net)
    rng = np.random.default_rng(0)
    j = rng.standard_normal(lp.n) + 1j * rng.standard_normal(lp.n)
    x = lp.currents(j)
    kcl = np.zeros(net.n_nodes, dtype=complex)
    np.add.at(kcl, net.tail, x)
    np.add.at(kcl, net.head, -x)
    assert np.abs(kcl).max() <= 1e-12 * np.abs(x).max()
    wv = rng.standard_normal(x.size) + 1j * rng.standard_normal(x.size)
    assert abs(wv @ x - lp.project(wv) @ j) <= 1e-12 * abs(wv @ x)


# ---- the strips (peec._strip_l): a barrel's NSTRIP vertical bars and their partial inductances

P_M = peec.PLATING_M


def _barrel_strips(*barrels: tuple[float, float, float, float, float]) -> peec._Strips:
    """Strips as peec._barrels lays them: each barrel (x, y, drill, z_lo, z_hi) gives NSTRIP strips on the radius
    drill / 2 + PLATING_M / 2, strip k at the angle 2 pi (k + 1/2) / NSTRIP, w = 2 r sin(pi / NSTRIP)."""
    cols: dict[str, list] = {k: [] for k in ("x", "y", "a", "w", "z_lo", "z_hi", "seg")}
    for n, (x, y, drill, z_lo, z_hi) in enumerate(barrels):
        r = drill / 2 + P_M / 2
        for k in range(peec.NSTRIP):
            a = 2 * math.pi * (k + 0.5) / peec.NSTRIP
            w = 2 * r * math.sin(math.pi / peec.NSTRIP)
            for key, v in zip(cols, (x + r * math.cos(a), y + r * math.sin(a), a, w, z_lo, z_hi, n)):
                cols[key].append(v)
    z = np.zeros(len(cols["x"]), dtype=np.int64)
    return peec._Strips(*(np.array(cols[k], dtype=float) for k in ("x", "y", "a", "w", "z_lo", "z_hi")), z, z,
                        np.array(cols["seg"], dtype=np.int64))


def _strip_frame(s: peec._Strips, k: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Strip k's centre, tangent (along its width) and radial (along its thickness) unit vectors."""
    a = s.a[k]
    return np.array([s.x[k], s.y[k]]), np.array([-math.sin(a), math.cos(a)]), np.array([math.cos(a), math.sin(a)])


def _strip_gl(s: peec._Strips, i: int, j: int, nw: int, nt: int) -> float:
    """The partial inductance of strips i and j by Gauss-Legendre, nw x nt nodes over each cross-section, of the
    Neumann kernel of the two spans (peec's _parallel)."""
    pts = []
    for k in (i, j):
        c, tu, ru = _strip_frame(s, k)
        xu, wu = roots_legendre(nw)
        xv, wv = roots_legendre(nt)
        u, v = np.meshgrid(xu * s.w[k] / 2, xv * P_M / 2, indexing="ij")
        pts.append((c + u.ravel()[:, None] * tu + v.ravel()[:, None] * ru, (np.outer(wu, wv) / 4).ravel()))
    (pi, wi), (pj, wj) = pts
    rho = np.hypot(pi[:, None, 0] - pj[None, :, 0], pi[:, None, 1] - pj[None, :, 1])
    val = peec._parallel(s.z_lo[i], s.z_hi[i], s.z_lo[j], s.z_hi[j], rho)
    return MU0 / (4 * math.pi) * float(wi @ val @ wj)


def _strip_split(s: peec._Strips, i: int, j: int, n: int) -> float:
    """The partial inductance of strips i and j whose cross-sections meet (a barrel's neighbours overlap at their
    inner corners; a column's strips coincide): the spans' kernel K(rho) = S(rho) - c ln(rho) + e rho (c the sum of
    +-|u| over its four length offsets u, e minus the sum of the signs of those that vanish). S, the sum over the
    offsets u that do not vanish of +-(|u| ln(|u| + R) - R), R = hypot(u, rho), is analytic for rho^2 > -u^2: by
    Gauss-Legendre, 16 x 8 nodes a cross-section. The integrals of ln|p - q| and |p - q| over both cross-sections:
    strip j's exact potentials (kernels._rect_potentials) integrated over strip i, cut by the lines of strip j's
    sides into convex cells (shapely), each a fan of triangles taking n x n Gauss-Legendre nodes on the collapsed
    square."""
    us = np.array([s.z_hi[j] - s.z_lo[i], s.z_hi[j] - s.z_hi[i], s.z_lo[j] - s.z_lo[i], s.z_lo[j] - s.z_hi[i]])
    sg = np.array([1.0, -1.0, -1.0, 1.0])
    zero = np.abs(us) <= 1e-12 * (s.z_hi[i] - s.z_lo[i] + s.z_hi[j] - s.z_lo[j])
    c, e = float(sg @ np.abs(us)), float(-sg[zero].sum())
    smooth = []
    for k in (i, j):
        cc, tu, ru = _strip_frame(s, k)
        xu, wu = roots_legendre(16)
        xv, wv = roots_legendre(8)
        u, v = np.meshgrid(xu * s.w[k] / 2, xv * P_M / 2, indexing="ij")
        smooth.append((cc + u.ravel()[:, None] * tu + v.ravel()[:, None] * ru, (np.outer(wu, wv) / 4).ravel()))
    (pi, wi), (pj, wj) = smooth
    rho = np.hypot(pi[:, None, 0] - pj[None, :, 0], pi[:, None, 1] - pj[None, :, 1])
    k_s = sum(g * (abs(u) * np.log(abs(u) + np.hypot(u, rho)) - np.hypot(u, rho))
              for u, g, z in zip(us, sg, zero) if not z)
    cj, tj, rj = _strip_frame(s, j)
    ci, ti, ri = _strip_frame(s, i)
    a_poly = Polygon([((ci + sx * s.w[i] / 2 * ti + sy * P_M / 2 * ri - cj) @ tj,
                       (ci + sx * s.w[i] / 2 * ti + sy * P_M / 2 * ri - cj) @ rj)
                      for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))])
    big, hw, ht = 1.0, s.w[j] / 2, P_M / 2
    x, wx = roots_legendre(n)
    x, wx = (x + 1) / 2, wx / 2
    q, r = (m.ravel() for m in np.meshgrid(x, x, indexing="ij"))
    wq = (np.outer(wx, wx) * np.meshgrid(x, x, indexing="ij")[0]).ravel()
    m_ln = m_r = area = 0.0
    for u0, u1 in ((-big, -hw), (-hw, hw), (hw, big)):
        for v0, v1 in ((-big, -ht), (-ht, ht), (ht, big)):
            cell = a_poly.intersection(box(u0, v0, u1, v1))
            if cell.area <= 0 or cell.geom_type != "Polygon":
                continue
            vx = np.array(cell.exterior.coords)[:-1]
            for k in range(1, len(vx) - 1):
                e1, e2 = vx[k] - vx[0], vx[k + 1] - vx[k]
                a2 = abs(e1[0] * (vx[k + 1] - vx[0])[1] - e1[1] * (vx[k + 1] - vx[0])[0])
                p = vx[0] + q[:, None] * e1 + (q * r)[:, None] * e2
                phi_ln, phi_r = kernels._rect_potentials(p[:, 0], p[:, 1], s.w[j], P_M)
                m_ln += a2 * float(wq @ phi_ln)
                m_r += a2 * float(wq @ phi_r)
                area += a2 * float(wq.sum())
    norm = area * s.w[j] * P_M
    return MU0 / (4 * math.pi) * (float(wi @ k_s @ wj) - c * m_ln / norm + e * m_r / norm)


def _strip_reference(s: peec._Strips, i: int, j: int) -> float:
    """A converged reference for the partial inductance of strips i and j (test_strip_references_converge):
    _strip_split where their cross-sections meet, _strip_gl (24 x 10 nodes) where they do not."""
    corners = ((-1, -1), (1, -1), (1, 1), (-1, 1))
    a, b = (Polygon([tuple(c + sx * s.w[k] / 2 * tu + sy * P_M / 2 * ru) for sx, sy in corners])
            for k in (i, j) for c, tu, ru in [_strip_frame(s, k)])
    return _strip_split(s, i, j, 24) if a.intersects(b) else _strip_gl(s, i, j, 24, 10)


def test_rect_potentials_are_the_rectangles_integrals():
    """The potentials of a w x t rectangle (ln|p - q| and |p - q| integrated over q in it), a corner sum, against
    400 x 400-node Gauss-Legendre outside the rectangle and 4 x (400 x 400) on its quarters about a point inside it:
    within 1e-12."""
    w, t = 0.105 * MM, P_M
    x, wx = roots_legendre(400)
    for px, py, inside in ((0.3 * MM, 0.04 * MM, False), (0.06 * MM, 0.02 * MM, False), (0.01 * MM, 3e-6, True)):
        parts = ([((-w / 2, px), (-t / 2, py)), ((px, w / 2), (-t / 2, py)), ((-w / 2, px), (py, t / 2)),
                  ((px, w / 2), (py, t / 2))] if inside else [((-w / 2, w / 2), (-t / 2, t / 2))])
        ref_ln = ref_r = 0.0
        for (a, b), (c, d) in parts:
            u, v = np.meshgrid(a + (x + 1) / 2 * (b - a), c + (x + 1) / 2 * (d - c), indexing="ij")
            wt = np.outer(wx, wx) * (b - a) * (d - c) / 4
            r = np.hypot(u - px, v - py)
            ref_ln += float(np.sum(wt * np.log(r)))
            ref_r += float(np.sum(wt * r))
        phi_ln, phi_r = kernels._rect_potentials(np.array(px), np.array(py), w, t)
        assert float(phi_ln) == _approx(ref_ln, 1e-12)
        assert float(phi_r) == _approx(ref_r, 1e-12)


def test_strip_references_converge():
    """The references of test_strip_l are converged and exact: _strip_split at 24 nodes against 32 within 1e-10
    (measured 2.8e-11 at most) on a barrel's neighbours and on a column's two strips, _strip_gl at 24 x 10 against
    32 x 14 within 1e-12 (2.2e-16) on the closest strips of the via pair (s / r 2.5) and on a barrel's farther strips;
    and both meet Hoer and Love's closed form (bar_mutual) where the strips are axis-aligned bars: a column's two
    strips end to end (the kernel's singular part alone, e rho) and a barrel's opposite and quarter-turn strips,
    _strip_split within 1e-10 (2.1e-11), _strip_gl within 1e-12 (6.0e-14)."""
    l = 0.135 * MM
    for drill in (0.1 * MM, 0.25 * MM, 0.4 * MM):
        s = _barrel_strips((0.0, 0.0, drill, 0.0, l), (0.0, 0.0, drill, l, 2 * l))
        w = s.w[0]
        for j in (1, 8, 9):
            assert _strip_split(s, 0, j, 24) == _approx(_strip_split(s, 0, j, 32), 1e-10)
        stacked = peec.bar_mutual(l, w, P_M, w, P_M, l, 0.0, 0.0)
        assert _strip_split(s, 0, 8, 24) == _approx(stacked, 1e-10)
        for j, (wj, tj) in ((4, (w, P_M)), (2, (P_M, w))):
            c0, t0, r0 = _strip_frame(s, 0)
            cj, _, _ = _strip_frame(s, j)
            hl = peec.bar_mutual(l, w, P_M, wj, tj, 0.0, (cj - c0) @ t0, (cj - c0) @ r0)
            assert _strip_gl(s, 0, j, 24, 10) == _approx(hl, 1e-12)
            assert _strip_split(s, 0, j, 24) == _approx(hl, 1e-10)
    _, _, sep, _ = _via_pair(2.5)
    s = _barrel_strips((-sep / 2, 0.0, 0.25 * MM, 0.0, l), (sep / 2, 0.0, 0.25 * MM, 0.0, l))
    for i, j in ((0, 11), (7, 12), (0, 12), (0, 3)):
        assert _strip_gl(s, i, j, 24, 10) == _approx(_strip_gl(s, i, j, 32, 14), 1e-12)


def _strip_cases() -> dict[str, tuple[peec._Strips, list[tuple[int, int]]]]:
    """test_strip_l's strip sets and the pairs checked: one barrel of each window drill (0.1, 0.25 and 0.3 mm: the
    p4 and J_SOM240_1 windows' 47.8, 86.1, 105.2 and 124.4 um strips) and of 0.4 mm, at their spans; a via of two
    segments (end to end, and apart by one); the via pair at s / r 2.5 and 5; and two barrels at 0.6 to 6 mm, whose
    pairs cross the rule's bands (1.5 to 60 strip widths apart)."""
    l = 0.135 * MM
    one = [(0, j) for j in range(1, peec.NSTRIP)]
    cases = {}
    for drill, span in ((0.1 * MM, 0.1465 * MM), (0.2 * MM, 0.235 * MM), (0.25 * MM, l), (0.3 * MM, 0.235 * MM),
                        (0.4 * MM, 0.1 * MM)):
        cases[f"barrel {drill / MM:g} mm"] = (_barrel_strips((0.0, 0.0, drill, 0.0, span)), one)
    col = _barrel_strips(*((0.0, 0.0, 0.25 * MM, k * l, (k + 1) * l) for k in range(3)))
    cases["column"] = (col, [(0, j) for j in range(8, 24)] + [(1, j) for j in range(8, 24)])
    cross = [(i, j) for i in (0, 1) for j in range(8, 16)]
    for s_over_r in (2.5, 5.0):
        _, _, sep, _ = _via_pair(s_over_r)
        pair = _barrel_strips((-sep / 2, 0.0, 0.25 * MM, 0.0, l), (sep / 2, 0.0, 0.25 * MM, 0.0, l))
        cases[f"pair {s_over_r:g}"] = (pair, [(i, j) for i in range(8) for j in range(8, 16)])
    for dist in (0.6, 1.0, 2.5, 5.0):
        other = (dist * MM * 0.8, dist * MM * 0.6, 0.3 * MM, 0.0, 0.235 * MM)
        two = _barrel_strips((0.0, 0.0, 0.25 * MM, 0.0, l), other)
        cases[f"barrels {dist:g} mm"] = (two, cross)
    return cases


@pytest.mark.parametrize("case", list(_strip_cases()))
def test_strip_l(case):
    """_strip_l against the converged references (_strip_reference): every partial inductance checked within the
    spec's 1e-6 (§8.1). Measured: 1.4e-8 at most (a column's strips), 8.7e-9 on a barrel, 5.4e-9 on two; the rule
    before this test (8 x 2 nodes below 3 strip sizes, 3 x 1 to 20, the centre lines beyond) missed by 2.5e-3 (a 0.1
    mm barrel's strips), 1.5e-3 (a column's) and 5.5e-4 (the via pair's)."""
    s, pairs = _strip_cases()[case]
    got = peec._strip_l(s)
    worst = max(abs(got[i, j] / _strip_reference(s, i, j) - 1) for i, j in pairs)
    assert worst <= 1e-6, f"{case}: worst relative miss {worst:.2e}"
