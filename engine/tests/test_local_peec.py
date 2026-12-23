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
from emsolver.pdn.plane.local import peec, window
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


@pytest.mark.xfail(strict=True, reason="BLOCKED, Task 4 report: at g = 0.05 mm with 35 um copper L' reads +10.1, +7.5, +6.1, +5.2 % over Hammerstad-Jensen (w/h 0.5, 1, 2, 5). The share the 3-filament thickness split (filament_split, the decks' nhinc=3 rh=2) adds, t / 4 to the separation (+4.4 %), and the width's discretisation: at 10 GHz +4.2 % (w/h 5); 10 um copper +2.3 % (w/h 5), +4.4 % at g 0.05 and +2.9 % at g 0.025 (w/h 1). The tolerance is the brief's; the comparison awaits a decision")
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


@pytest.mark.xfail(strict=True, reason="BLOCKED, Task 4 report: 35.39 and 69.82 pH (s/r 2.5, 5) against the closed form's 27.73 and 62.67 (+27.6, +11.4 %); FastHenry's pair decks of this geometry (pair_2p5, pair_5) read 33.75 and 73.80 pH (+21.7, +17.8 % over it): the closed form leaves out the plates' thickness, the antipad and the ring contact. The tolerance is the brief's; the comparison awaits a decision")
@pytest.mark.parametrize("s_over_r", [2.5, 5.0])
def test_via_pair_in_a_plate_pair(s_over_r):
    """A via pair across a plate pair (_via_pair) against the two-cylinder (mu0 d / pi) acosh(s / 2r), d the cavity,
    within 2 %."""
    board, spec, s, r = _via_pair(s_over_r)
    want = MU0 * PAIR["cavity_mm"] * MM / math.pi * math.acosh(s / (2 * r))
    assert peec.field_l(board, spec, peec.G_DEFAULT_M) == _approx(want, rel=0.02)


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


def test_grid_pitch():
    """The largest of G_STEPS at most half the smallest copper feature or gap: 0.3 mm spokes in 0.12 mm gaps give
    0.05 mm; a 0.04 mm gap 0.0125 mm (0.025 mm is more than half of it); a 0.02 mm gap none (below G_MIN_M)."""
    assert peec.G_STEPS == (0.05e-3, 0.025e-3, 0.0125e-3)
    assert (peec.G_DEFAULT_M, peec.G_MIN_M) == (0.05e-3, 0.0125e-3)
    assert peec.grid_pitch(*_relief(0.12)) == 0.05e-3
    assert peec.grid_pitch(*_relief(0.04)) == 0.0125e-3
    assert peec.grid_pitch(*_relief(0.02)) is None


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
