"""Capacitance per metre of one trace cross-section, by a 2D electrostatic field solve (quasi-static: the wavelength is much
longer than the cross-section, which holds past 10 GHz for ordinary boards).

Method: bilinear finite elements on a graded grid whose lines run through every edge in the section. The energy of a finite
element field is never below the true one, so the capacitance falls towards the answer as the mesh is made finer. Each section
is solved on a grid and on that grid with every cell halved; the change between the two is the convergence measure and gives
the extrapolated value. Solving again with air in place of every dielectric gives the inductance (L = mu0 eps0 / C_air).

Lengths in metres. x runs across the trace; z is the depth below the top copper surface (Stackup.z_top), positive down.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spl

from ..constants import C0, EPS0

CONVERGENCE_TOL = 0.005  # largest change of an impedance between the last two meshes
MAX_REFINEMENTS = 2  # halvings tried after the first mesh
GROWTH = 1.5  # ratio of neighbouring cells away from an edge
CELLS = 6  # cells across the smallest dimension at a signal conductor, on the first mesh
COAT_CELLS = 3  # and across the solder mask
# error left after a halving, as a share of the last change: 1 / (2^p - 1) with p = 4/3, the energy order at a 90 degree
# conductor corner (r^(2/3) potential); a conductor without thickness has p = 1
REST_CORNER, REST_EDGE = 1 / (2 ** (4 / 3) - 1), 1.0


@dataclass(frozen=True)
class Rect:
    x0: float
    x1: float
    z0: float
    z1: float


@dataclass(frozen=True)
class Coat:
    """Solder mask: a layer on the laminate that follows the conductors on it. up: on the top side (towards smaller z)."""
    z: float  # the laminate surface
    t: float
    eps_r: float
    up: bool


@dataclass(frozen=True)
class Section:
    signals: tuple[Rect, ...]  # one trace, the two of a pair, or a trace and its neighbours
    refs: tuple[Rect, ...]  # copper at 0 V
    slabs: tuple[tuple[float, float, float], ...]  # (z0, z1, eps_r); air elsewhere
    x: tuple[float, float]  # the domain
    z: tuple[float, float]
    coats: tuple[Coat, ...] = ()
    etch: float = 0.0  # how much narrower the narrow side of a signal trace is (m, both flanks together)
    narrow_up: bool = True  # the narrow side is the upper one


@dataclass(frozen=True)
class Line:
    z0: float  # ohm
    eps_eff: float

    @property
    def delay(self) -> float:
        """s per metre."""
        return math.sqrt(self.eps_eff) / C0


@dataclass(frozen=True)
class Solved:
    c: np.ndarray  # F/m, Maxwell capacitance matrix of the signals with every reference at 0 V
    c_air: np.ndarray
    delta: float  # largest relative change of an impedance between the last two meshes
    converged: bool
    unknowns: int

    def single(self, k: int = 0) -> Line:
        """Signal k with the others, if any, floating (a quiet neighbour carries no net charge)."""
        return _line(_floating(self.c, k), _floating(self.c_air, k))

    def differential(self) -> Line:
        """The pair driven with equal and opposite charge and no common current, equal halves or not."""
        return _line(_balanced(self.c), _balanced(self.c_air))

    def lines(self) -> list[Line]:
        n = len(self.c)
        return [self.single(0), self.single(1), self.differential()] if n == 2 else [self.single(k) for k in range(n)]

    def inductance(self) -> np.ndarray:
        """H/m, of the current on the copper's surface: the inverse of the capacitance in air."""
        return np.linalg.inv(self.c_air) / C0 ** 2


def _line(c: float, c_air: float) -> Line:
    return Line(1 / (C0 * math.sqrt(c * c_air)), c / c_air)


def _floating(c: np.ndarray, k: int) -> float:
    if len(c) == 1:
        return float(c[0, 0])
    if len(c) > 2:
        return float(1 / np.linalg.inv(c)[k, k])
    o = 1 - k
    return float(c[k, k] - c[k, o] * c[o, k] / c[o, o])


def _balanced(c: np.ndarray) -> float:
    m = (c[0, 1] + c[1, 0]) / 2
    return float((c[0, 0] * c[1, 1] - m * m) / (c[0, 0] + c[1, 1] + 2 * m))


def solve_section(s: Section, refinements: int = MAX_REFINEMENTS) -> Solved:
    """The section's capacitance matrices. refinements 0: the first mesh alone (for comparing sections; delta is inf)."""
    x, z = _grid(s)
    zero_t = any(r.z1 <= r.z0 for r in s.signals)
    rest = REST_EDGE if zero_t else REST_CORNER
    last = _capacitance(s, x, z)
    if refinements == 0:
        return Solved(*last, float("inf"), False, len(x) * len(z))
    delta, est = float("inf"), last
    before = None
    for _ in range(refinements):
        x, z = _halve(x), _halve(z)
        now = _capacitance(s, x, z)
        est = tuple(n + (n - p) * rest for n, p in zip(now, last))
        # the change of the answer itself: of the plain values first, of the extrapolated ones once there are two
        a, b = (before, est) if before is not None else (last, now)
        delta = max(abs(p.z0 / q.z0 - 1) for p, q in zip(Solved(*a, 0, True, 0).lines(), Solved(*b, 0, True, 0).lines()))
        last, before = now, est
        if delta <= CONVERGENCE_TOL:
            break
    return Solved(*est, delta, delta <= CONVERGENCE_TOL, len(x) * len(z))


# ---- mesh ------------------------------------------------------------------------------------------------------------

def _halve(a: np.ndarray) -> np.ndarray:
    out = np.empty(2 * len(a) - 1)
    out[::2], out[1::2] = a, (a[1:] + a[:-1]) / 2
    return out


def _grade(breaks: list[float], sizes: list[float]) -> np.ndarray:
    """Grid lines through every break, cells of `sizes` there and growing by GROWTH away from it."""
    out = [breaks[0]]
    for a, b, ha, hb in zip(breaks, breaks[1:], sizes, sizes[1:]):
        left, right = [a], [b]
        while right[-1] - left[-1] > ha + hb:
            if ha <= hb:
                left.append(left[-1] + ha)
                ha *= GROWTH
            else:
                right.append(right[-1] - hb)
                hb *= GROWTH
        gap, n = right[-1] - left[-1], 1
        if gap > 1.2 * min(ha, hb) and len(left) + len(right) > 2:
            n = 2
        mids = [left[-1] + gap * k / n for k in range(1, n)]
        out += left[1:] + mids + right[::-1]
    return np.array(out)


def _grid(s: Section) -> tuple[np.ndarray, np.ndarray]:
    tr = s.signals
    t = [r.z1 - r.z0 for r in tr if r.z1 > r.z0]
    gaps = [d for r in tr for q in s.refs for d in (r.z0 - q.z1, q.z0 - r.z1) if d > 0]
    apart = [q.x0 - r.x1 for r in tr for q in tr if q is not r and q.x0 >= r.x1 and q.z0 < r.z1 + 1e-9 and r.z0 < q.z1 + 1e-9]
    near = min([min(r.x1 - r.x0 for r in tr), *t, *gaps, *apart])
    base = min([near / CELLS, *(c.t / COAT_CELLS for c in s.coats)])
    xs, zs = {s.x[0], s.x[1]}, {s.z[0], s.z[1]}
    fine_x, fine_z = set(), set()
    for r in tr:
        fine_x |= {r.x0, r.x1}
        fine_z |= {r.z0, r.z1}
        for c in s.coats:
            if _on(c, r):
                fine_x |= {r.x0 - c.t, r.x1 + c.t}
    for r in s.refs:
        xs |= {r.x0, r.x1}
        zs |= {r.z0, r.z1}
    for a, b, _ in s.slabs:
        zs |= {a, b}
    for c in s.coats:
        tops = {c.z - c.t if c.up else c.z + c.t}
        tops |= {r.z0 - c.t if c.up else r.z1 + c.t for r in (*tr, *s.refs) if _on(c, r)}
        zs |= tops

    def lines(all_, fine, lo, hi):
        pts = sorted({round(v, 10) for v in (*all_, *fine) if lo - 1e-12 <= v <= hi + 1e-12})
        f = np.array(sorted(fine))
        size = [max(base, 0.12 * float(np.abs(f - p).min())) for p in pts]
        return _grade(pts, size)
    return lines(xs, fine_x, *s.x), lines(zs, fine_z, *s.z)


def _on(c: Coat, r: Rect) -> bool:
    """Whether r lies on the coat's laminate surface."""
    return abs((r.z1 if c.up else r.z0) - c.z) < 1e-9


class EtchError(ValueError):
    """A trace cannot be that much narrower at its top."""


def _taper(s: Section, x: np.ndarray, z: np.ndarray, X: np.ndarray) -> np.ndarray:
    """Grid nodes moved so that the flanks of the signal traces lean in by etch / 2 at their narrow side; the shift dies out
    before the nearest other conductor."""
    for k, r in enumerate(s.signals):
        t, w = r.z1 - r.z0, r.x1 - r.x0
        if t <= 0:
            continue
        others = [q for q in (*s.refs, *(o for j, o in enumerate(s.signals) if j != k))]
        level = [q for q in others if q.z0 < r.z1 + 1e-9 and q.z1 > r.z0 - 1e-9]
        side = [d for q in level for d in (q.x0 - r.x1, r.x0 - q.x1) if d > 0]
        reach = min([w / 2, *(d / 2 for d in side)])
        apart = [d for q in others for d in (r.z0 - q.z1, q.z0 - r.z1) if d > 0]
        deep = min([w / 2, *(d * 0.9 for d in apart)])
        f = np.clip((z - r.z0) / t, 0, 1)
        f = 1 - f if s.narrow_up else f
        out = np.where(z < r.z0, r.z0 - z, np.where(z > r.z1, z - r.z1, 0.0))
        f = f * np.clip(1 - out / deep, 0, 1)
        u = x - (r.x0 + r.x1) / 2
        prof = np.where(abs(u) <= w / 2, u / (w / 2), np.sign(u) * np.clip(1 - (abs(u) - w / 2) / reach, 0, 1))
        X = X - np.outer(f, prof) * s.etch / 2
    return X


# ---- finite elements -------------------------------------------------------------------------------------------------

_G = 1 / math.sqrt(3)
_SHAPE = [np.array([[-(1 - b), 1 - b, 1 + b, -(1 + b)], [-(1 - a), -(1 + a), 1 + a, 1 - a]]) / 4
          for a in (-_G, _G) for b in (-_G, _G)]


def _capacitance(s: Section, x: np.ndarray, z: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    nx, nz = len(x), len(z)
    X, Z = np.meshgrid(x, z)
    if s.etch > 0:
        X = _taper(s, x, z, X)
    xc, zc = (x[1:] + x[:-1]) / 2, (z[1:] + z[:-1]) / 2
    eps = np.ones((nz - 1, nx - 1))
    for a, b, e in s.slabs:
        eps[(zc > a) & (zc < b)] = e
    for c in s.coats:
        lo, hi = (c.z - c.t, c.z) if c.up else (c.z, c.z + c.t)
        eps[(zc > lo) & (zc < hi)] = c.eps_r
        for r in (*s.signals, *s.refs):
            if _on(c, r):
                a, b = (r.z0 - c.t, r.z1) if c.up else (r.z0, r.z1 + c.t)
                eps[np.ix_((zc > a) & (zc < b), (xc > r.x0 - c.t) & (xc < r.x1 + c.t))] = c.eps_r
    j, i = np.meshgrid(np.arange(nz - 1), np.arange(nx - 1), indexing="ij")
    n = np.stack([j * nx + i, j * nx + i + 1, (j + 1) * nx + i + 1, (j + 1) * nx + i], -1).reshape(-1, 4)
    px, pz = X.ravel()[n], Z.ravel()[n]
    k0 = np.zeros((len(n), 4, 4))
    for d in _SHAPE:
        j11, j12, j21, j22 = px @ d[0], pz @ d[0], px @ d[1], pz @ d[1]
        det = j11 * j22 - j12 * j21
        if not (det > 0).all():
            raise EtchError("the etch of the trace is too large for its width or thickness")
        gx = (j22[:, None] * d[0] - j12[:, None] * d[1]) / det[:, None]
        gz = (-j21[:, None] * d[0] + j11[:, None] * d[1]) / det[:, None]
        k0 += (gx[:, :, None] * gx[:, None, :] + gz[:, :, None] * gz[:, None, :]) * det[:, None, None]
    own = np.full((nz, nx), -1)
    tol = 1e-10
    for q, r in [(0, r) for r in s.refs] + [(k, r) for k, r in enumerate(s.signals, start=1)]:
        own[np.ix_((z >= r.z0 - tol) & (z <= r.z1 + tol), (x >= r.x0 - tol) & (x <= r.x1 + tol))] = q
    own = own.ravel()
    free = own < 0
    rows, cols = np.repeat(n, 4, axis=1).ravel(), np.tile(n, (1, 4)).ravel()
    m = len(s.signals)
    out = []
    for e in (eps.ravel(), np.ones(eps.size)):
        a = sp.csr_matrix(((k0 * e[:, None, None]).ravel(), (rows, cols)), shape=(nx * nz, nx * nz))
        af = a[free]
        lu = spl.splu(af[:, free].tocsc(), permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0,
                      options={"SymmetricMode": True})
        v = np.zeros((nx * nz, m))
        for k in range(m):
            v[own == k + 1, k] = 1.0
        v[free] = lu.solve(-(af[:, ~free] @ v[~free]))
        out.append(EPS0 * (v.T @ (a @ v)))
    return out[0], out[1]
