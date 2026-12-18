"""Segmentation reference for plane shapes made of rectangles (spec §8 case 3: Chadha & Gupta 1981), and the
multi-port rectangle Z matrix it is assembled from (also case 4's analytic cavities). Validation only: the engine
never imports this module, and nothing here comes from the 2D plane solver.

Rectangle Z matrix (pdn/cavity.py's modal sum, extended to several ports and to edge ports). A port is an
axis-aligned box [x_lo, x_hi] x [y_lo, y_hi] of uniform current density in the rectangle's own coordinates (from its
lower-left corner): a square port of side w (a via of barrel radius r is the square of side r / GMD_SQUARE, ruling
R10.1: the same geometric mean distance from itself, so the same static self term, and point-like mutuals), or an
edge port, a segment of an edge with no width across it (current entering through the edge, uniform along the
segment). For an a x b rectangle

    Z_ij = Z' / (a b) * sum_{m, n >= 0} e_m e_n X_i(m) X_j(m) Y_i(n) Y_j(n) / (k_mn^2 - k^2),

e_0 = 1, e_{>0} = 2, k_mn^2 = (m pi / a)^2 + (n pi / b)^2, X_i(m) = cos(m pi x_c / a) sinc(m w_x / 2a), the mean of
cos(m pi x / a) over the port's x extent (cavity._cos_sinc; 1 for an edge port across an x edge), Y_i(n) likewise,
and Z', k^2 as cavity.z_cavity (Material.full_zs: the full Z' = j w mu0 d + 2 Z_s and k^2 = -Z' Y'; else j w mu0 d and
the lossy wavenumber). Unlike cavity.z_cavity the (0, 0) term, -Z' / (a b k^2) = 1 / (Y' a b), is in every entry: it is
the rectangle's share of the plane capacitance, which a segment carries.

Summation: cavity.py's split 1 / (k_mn^2 - k^2) = 1 / k_mn^2 + k^2 / (k_mn^2 (k_mn^2 - k^2)). The dynamic part (the
second) is a double sum over the modes with k_mn^2 <= k_ref^2 / DYNAMIC_TOL (k_ref of max(f_top, cavity.F_REF_MIN)),
as cavity.z_cavity (which uses 1e-3): each mode up to k_ref^2 / EXACT_TOL exactly, the rest (|k^2 / k_mn^2| <= 1e-2)
by the first three terms of 1 / (k_mn^2 (k_mn^2 - k^2)) = sum_j k^2j / k_mn^(2j + 4), three frequency-independent
matrices (error < 1e-6 of their share). The static part (the first) is where edge ports differ: with no width across
its edge, a port's factor along that axis does not decay, and cavity._static_sum's double sum converges only as 1 / M
there. It is a single series instead, the other axis summed in closed form (the 1D Neumann Green's function):

    sum_{m >= 0} e_m cos(m pi x / a) cos(m pi x' / a) / ((m pi / a)^2 + g^2)
        = a cosh(g x<) cosh(g (a - x>)) / (g sinh(g a)) = (a / 2g) (c(|x - x'|) + c(x + x')),
    c(v) = cosh(g (a - v)) / sinh(g a),                       for each n >= 1 with g = n pi / b;
    sum_{m >= 1} 2 cos(m pi x / a) cos(m pi x' / a) / (m pi / a)^2 = p(|x - x'|) + p(x + x'),
    p(v) = a^2 / 6 - a v / 2 + v^2 / 4 (the Bernoulli polynomial),   for n = 0 (no (0, 0) term);

each averaged over the two ports' x extents in closed form (antiderivatives of the kernels in x - x' and x + x'), so
the series runs over n alone and decays at least as 1 / n^3 whenever one of the two ports has width in y (its sinc).
A pair of edge ports that both lie on edges across y (no width in y) is summed with x and y exchanged. The series runs
to n = SERIES_PER_WIDTH * b / (the smallest port width along y): truncation ~1e-5 relative. Checked in
test_plane_segmentation.py against cavity.z_cavity / transfer_map (square ports), the two orders of summation against
each other, and a rectangle cut in pieces against the whole one.

Segmentation (Chadha & Gupta 1981). The shape is the union of rectangles; each pair of rectangles that share an edge is
a Joint. The shared segment is split into n_edge equal pieces, each a pair of edge ports (one in each rectangle) held
at equal voltage with opposite currents (the current leaving one rectangle through a piece enters the other). With Z
the block-diagonal matrix of every rectangle's ports and M the (ports x pieces) incidence (+1 at the piece's port in
the joint's first rectangle, -1 at the one in its second), the external ports see

    Z_ext = Z_pp - Z_pc M (M^T Z_cc M)^-1 M^T Z_cp.

n_edge discretises the joints (the field is singular at a re-entrant corner, so the error falls about as 1 / n_edge):
segment_z_converged doubles it until the result moves less than JOINT_TOL (0.2 %).

Units: SI (m, ohm, Hz).
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from emsolver.constants import EPS0, MU0
from emsolver.pdn.cavity import F_REF_MIN, CavityPlane, _cos_sinc, _full_zs, _k2

GMD_SQUARE = 0.447049  # geometric mean distance of a uniform square from itself, per unit side (ruling R10.1)
SERIES_PER_WIDTH = 64  # static series terms per (b / smallest port width along the series axis)
DYNAMIC_TOL = 1e-4  # dynamic modes summed up to k_mn^2 <= k_ref^2 / DYNAMIC_TOL
EXACT_TOL = 1e-2  # ... each one exactly up to k_ref^2 / EXACT_TOL, above as 3 terms of a series in k^2 / k_mn^2
JOINT_TOL = 2e-3  # segment_z_converged: n_edge doubled until the result moves less than this
CHUNK_BYTES = 64 * 2**20  # frequencies are assembled in blocks of about this many bytes of port matrices


@dataclass(frozen=True)
class Rect:
    """An axis-aligned rectangle of the shape, board coordinates (m)."""
    x0: float
    y0: float
    x1: float
    y1: float


@dataclass(frozen=True)
class Joint:
    """Rectangles rects[a] and rects[b] share (part of) an edge."""
    a: int
    b: int


@dataclass(frozen=True)
class Material:
    """The plane pair: d apart (m), dielectric eps_r and tan_d, plates of thickness t_cu (m); full_zs as
    cavity.z_cavity."""
    d: float
    eps_r: float
    tan_d: float
    t_cu: float = 35e-6
    full_zs: bool = True

    def zk(self, f: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(Z', k^2) per frequency, as cavity.z_cavity computes them."""
        f = np.asarray(f, dtype=np.float64)
        p = CavityPlane(1.0, 1.0, self.d, self.eps_r, self.tan_d, (0.0, 0.0), 1.0, t_cu=self.t_cu)  # material only
        if self.full_zs:
            return _full_zs(p, f, 1.0)
        return 1j * 2 * np.pi * f * MU0 * self.d, _k2(p, f, EPS0 * self.eps_r)

    def mode00(self, f: np.ndarray, area: float) -> np.ndarray:
        """The constant-mode (plane capacitance) term of a plane of this area, -Z' / (area k^2) = 1 / (Y' area)."""
        zp, k2 = self.zk(f)
        return -zp / (area * k2)


def via_square(r: float) -> float:
    """Side of the square port that stands for a via of barrel radius r (ruling R10.1)."""
    return r / GMD_SQUARE


# ---- 1D kernels: the Neumann Green's function of [0, a] along the closed-form axis, averaged over two intervals ----

class _Hyperbolic:
    """(a / 2g) c(v) in v = |x - x'| and in v = x + x', with first and second antiderivatives (g > 0, an array)."""

    def __init__(self, a: float, g: np.ndarray):
        self.a, self.g = a, g
        self.den = -np.expm1(-2 * g * a)  # 1 - exp(-2 g a)

    def _c(self, v: float) -> np.ndarray:
        return (np.exp(-self.g * v) + np.exp(-self.g * (2 * self.a - v))) / self.den

    def _sigma_minus_1(self, v: float) -> np.ndarray:
        """sinh(g (a - v)) / sinh(g a) - 1, without cancellation at small g v."""
        g, a = self.g, self.a
        return (np.expm1(-g * v) - (np.exp(-g * (2 * a - v)) - np.exp(-2 * g * a))) / self.den

    def diff(self, u: float, order: int) -> np.ndarray:
        a, g, v = self.a, self.g, abs(u)
        if order == 0:
            return a / (2 * g) * self._c(v)
        if order == 1:  # odd, 0 at 0
            return -math.copysign(1.0, u) * (a / (2 * g * g)) * self._sigma_minus_1(v) if u else np.zeros_like(g)
        return a / (2 * g**3) * self._c(v) + a / (2 * g * g) * v  # even

    def sum(self, s: float, order: int) -> np.ndarray:
        a, g = self.a, self.g
        if order == 0:
            return a / (2 * g) * self._c(s)
        if order == 1:
            return -(a / (2 * g * g)) * (self._sigma_minus_1(s) + 1.0)
        return a / (2 * g**3) * self._c(s)


class _Bernoulli:
    """p(v) = a^2 / 6 - a v / 2 + v^2 / 4 in v = |x - x'| and in v = x + x', with antiderivatives (the n = 0 row)."""

    def __init__(self, a: float):
        self.a = a

    def diff(self, u: float, order: int) -> float:
        a, v = self.a, abs(u)
        if order == 0:
            return a * a / 6 - a * v / 2 + u * u / 4
        if order == 1:
            return a * a * u / 6 - a * u * v / 4 + u**3 / 12
        return a * a * u * u / 12 - a * v**3 / 12 + u**4 / 48

    def sum(self, s: float, order: int) -> float:
        a = self.a
        if order == 0:
            return a * a / 6 - a * s / 2 + s * s / 4
        if order == 1:
            return a * a * s / 6 - a * s * s / 4 + s**3 / 12
        return a * a * s * s / 12 - a * s**3 / 12 + s**4 / 48


def _mean(kern, i: tuple[float, float], j: tuple[float, float]):
    """kern.diff(x - x') + kern.sum(x + x') averaged over x in interval i and x' in interval j (either may be a
    point)."""
    p0, p1 = i
    q0, q1 = j
    wi, wj = p1 - p0, q1 - q0
    if wi == 0 and wj == 0:
        return kern.diff(p0 - q0, 0) + kern.sum(p0 + q0, 0)
    if wj == 0:
        return ((kern.diff(p1 - q0, 1) - kern.diff(p0 - q0, 1)) + (kern.sum(p1 + q0, 1) - kern.sum(p0 + q0, 1))) / wi
    if wi == 0:
        return ((kern.diff(p0 - q0, 1) - kern.diff(p0 - q1, 1)) + (kern.sum(p0 + q1, 1) - kern.sum(p0 + q0, 1))) / wj
    return ((kern.diff(p1 - q0, 2) - kern.diff(p1 - q1, 2) - kern.diff(p0 - q0, 2) + kern.diff(p0 - q1, 2))
            + (kern.sum(p1 + q1, 2) - kern.sum(p1 + q0, 2) - kern.sum(p0 + q1, 2) + kern.sum(p0 + q0, 2))) / (wi * wj)


def _checked(f, f_top: float) -> np.ndarray:
    """f as a 1D float array, none above f_top (the dynamic sum's cut and series are set for f_top)."""
    f = np.atleast_1d(np.asarray(f, dtype=np.float64))
    if f.size and f.max() > f_top * (1 + 1e-12):
        raise ValueError(f"segmentation: {f.max():.6g} Hz is above the model's f_top {f_top:.6g} Hz")
    return f


def _chunk(n_ports: int) -> int:
    """Frequencies per block: CHUNK_BYTES of (n_ports, n_ports) complex matrices, at least one."""
    return max(1, CHUNK_BYTES // (16 * n_ports * n_ports))


def _factors(count: int, length: float, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    """(P, count + 1): each port's mean of cos(i pi x / length) over [lo, hi], i = 0..count (cavity._cos_sinc)."""
    return np.vstack([_cos_sinc(count, length, np.array([(u + v) / 2]), v - u)[0] for u, v in zip(lo, hi)])


def _static_series(a: float, b: float, boxes: np.ndarray, need: np.ndarray, per_width: float) -> np.ndarray:
    """Static part (no (0, 0) term) of every needed pair, closed form along x (length a), series in n along y
    (length b) up to per_width * b / (the smallest y width); boxes (P, 4) as x_lo, x_hi, y_lo, y_hi (module
    docstring)."""
    out = np.zeros(need.shape)
    if not need.any():
        return out
    wy = boxes[:, 3] - boxes[:, 2]
    used = np.flatnonzero(need.any(axis=0) | need.any(axis=1))
    n_max = math.ceil(per_width * b / wy[used][wy[used] > 0].min())
    y = _factors(n_max, b, boxes[:, 2], boxes[:, 3])
    e = np.full(n_max + 1, 2.0)
    e[0] = 1.0
    hyp = _Hyperbolic(a, np.arange(1, n_max + 1) * np.pi / b)
    poly = _Bernoulli(a)
    keys, group = np.unique(boxes[:, :2], axis=0, return_inverse=True)  # ports grouped by their x extent
    members = [np.flatnonzero(group.ravel() == k) for k in range(len(keys))]
    for gi in range(len(keys)):
        for gj in range(gi, len(keys)):
            mi, mj = members[gi], members[gj]
            sub = need[np.ix_(mi, mj)] | need[np.ix_(mj, mi)].T
            if not sub.any():
                continue
            xi, xj = (float(keys[gi, 0]), float(keys[gi, 1])), (float(keys[gj, 0]), float(keys[gj, 1]))
            w = np.empty(n_max + 1)
            w[0] = _mean(poly, xi, xj)
            w[1:] = _mean(hyp, xi, xj)
            block = (y[mi] * (e * w)) @ y[mj].T
            out[np.ix_(mi, mj)] = np.where(sub, block, out[np.ix_(mi, mj)])
            out[np.ix_(mj, mi)] = np.where(sub.T, block.T, out[np.ix_(mj, mi)])
    return out


def static_part(a: float, b: float, boxes: np.ndarray, *, swap: np.ndarray | None = None,
                per_width: float = SERIES_PER_WIDTH) -> np.ndarray:
    """(P, P) static part sum_{(m, n) != (0, 0)} e_m e_n X X Y Y / k_mn^2 of the port boxes: x in closed form, except
    the pairs where `swap` is True (default: two ports with no width in y, edge ports across y edges), which are
    summed with x and y exchanged (module docstring)."""
    boxes = np.asarray(boxes, dtype=np.float64).reshape(-1, 4)
    if swap is None:
        flat_y = boxes[:, 3] == boxes[:, 2]
        swap = flat_y[:, None] & flat_y[None, :]
    s_x = _static_series(a, b, boxes, ~swap, per_width)
    s_y = _static_series(b, a, boxes[:, [2, 3, 0, 1]], swap, per_width)
    return np.where(swap, s_y, s_x)


class RectModel:
    """The Z matrix of port boxes in an a x b rectangle (module docstring), built once (static part, dynamic modes)
    for evaluation at any frequencies up to f_top."""

    def __init__(self, a: float, b: float, boxes, material: Material, f_top: float = F_REF_MIN):
        boxes = np.asarray(boxes, dtype=np.float64).reshape(-1, 4)
        tol = 1e-9 * max(a, b)
        if ((boxes[:, [0, 2]] < -tol).any() or (boxes[:, 1] > a + tol).any() or (boxes[:, 3] > b + tol).any()
                or (boxes[:, [1, 3]] < boxes[:, [0, 2]]).any()):
            raise ValueError("RectModel: a port box lies outside the rectangle or is inverted")
        self.a, self.b, self.material, self.f_top = a, b, material, max(f_top, F_REF_MIN)
        k_ref2 = (2 * np.pi * self.f_top) ** 2 * MU0 * EPS0 * material.eps_r
        k_cut2 = k_ref2 / DYNAMIC_TOL
        mx, ny = math.floor(math.sqrt(k_cut2) * a / np.pi), math.floor(math.sqrt(k_cut2) * b / np.pi)
        kmn2 = (np.arange(mx + 1) * np.pi / a)[:, None] ** 2 + (np.arange(ny + 1) * np.pi / b)[None, :] ** 2
        mi, ni = np.nonzero((kmn2 <= k_cut2) & (kmn2 > 0))
        x = _factors(mx, a, boxes[:, 0], boxes[:, 1]) * np.where(np.arange(mx + 1) > 0, math.sqrt(2.0), 1.0)
        y = _factors(ny, b, boxes[:, 2], boxes[:, 3]) * np.where(np.arange(ny + 1) > 0, math.sqrt(2.0), 1.0)
        phi = x[:, mi] * y[:, ni]  # (P, M) sqrt(e_m e_n) X(m) Y(n) of the dynamic modes
        kk = kmn2[mi, ni]  # (M,) their k_mn^2
        low = kk <= k_ref2 / EXACT_TOL
        self.phi, self.kk = phi[:, low], kk[low]
        # the others: 1 / (kk (kk - k^2)) = sum_j k^2j / kk^(j + 2), |k^2 / kk| <= EXACT_TOL, three terms
        self.tail = [(phi[:, ~low] / kk[~low] ** (j + 2)) @ phi[:, ~low].T for j in range(3)]
        self.s0 = static_part(a, b, boxes)  # (P, P)

    def z_at(self, zp: np.ndarray, k2: np.ndarray) -> np.ndarray:
        """(F, P, P) at the frequencies of zp = Z', k2 = k^2 (each (F,)), the (0, 0) term included."""
        w = 1.0 / (self.kk[None, :] * (self.kk[None, :] - k2[:, None]))  # (F, M)
        k2_ = k2[:, None, None]
        dyn = (self.phi[None, :, :] * w[:, None, :]) @ self.phi.T
        dyn += self.tail[0] + k2_ * (self.tail[1] + k2_ * self.tail[2])
        return (zp / (self.a * self.b))[:, None, None] * (self.s0[None] + k2_ * dyn - 1.0 / k2_)

    def z(self, f) -> np.ndarray:
        """(F, P, P) at f (Hz, up to f_top)."""
        zp, k2 = self.material.zk(_checked(f, self.f_top))
        step = _chunk(len(self.s0))
        return np.concatenate([self.z_at(zp[c:c + step], k2[c:c + step]) for c in range(0, len(zp), step)])


def _shared_edge(ra: Rect, rb: Rect) -> tuple[bool, float, float, float]:
    """(vertical, c, lo, hi): the edge ra and rb share, x = c (vertical) or y = c, from lo to hi along it."""
    tol = 1e-9 * max(ra.x1 - ra.x0, ra.y1 - ra.y0)
    for vertical, (a0, a1, b0, b1) in ((True, (ra.x0, ra.x1, rb.x0, rb.x1)), (False, (ra.y0, ra.y1, rb.y0, rb.y1))):
        for c, other in ((a1, b0), (a0, b1)):
            if abs(c - other) <= tol:
                lo, hi = ((max(ra.y0, rb.y0), min(ra.y1, rb.y1)) if vertical else
                          (max(ra.x0, rb.x0), min(ra.x1, rb.x1)))
                if hi - lo > tol:
                    return vertical, c, lo, hi
    raise ValueError(f"joint: {ra} and {rb} share no edge")


def _local(r: Rect, box: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    """A box in board coordinates in r's own (clipped to r against rounding)."""
    a, b = r.x1 - r.x0, r.y1 - r.y0
    x0, x1, y0, y1 = box
    return (min(max(x0 - r.x0, 0.0), a), min(max(x1 - r.x0, 0.0), a),
            min(max(y0 - r.y0, 0.0), b), min(max(y1 - r.y0, 0.0), b))


class SegmentedPlane:
    """segment_z's model (module docstring), built once for evaluation at any frequencies up to f_top."""

    def __init__(self, rects: Sequence[Rect], joints: Sequence[Joint], ports: Sequence[tuple[float, float, float]],
                 n_edge: int, material: Material, f_top: float = F_REF_MIN):
        boxes: list[list[tuple[float, float, float, float]]] = [[] for _ in rects]
        index: list[list[int]] = [[] for _ in rects]
        for k, (x, y, w) in enumerate(ports):
            home = [i for i, r in enumerate(rects)
                    if r.x0 < x - w / 2 and x + w / 2 < r.x1 and r.y0 < y - w / 2 and y + w / 2 < r.y1]
            if len(home) != 1:
                raise ValueError(f"segment_z: port {k} at ({x}, {y}) is not inside exactly one rectangle")
            boxes[home[0]].append(_local(rects[home[0]], (x - w / 2, x + w / 2, y - w / 2, y + w / 2)))
            index[home[0]].append(k)
        n = len(ports)
        pairs: list[tuple[int, int]] = []
        for jt in joints:
            vertical, c, lo, hi = _shared_edge(rects[jt.a], rects[jt.b])
            cuts = np.linspace(lo, hi, n_edge + 1)
            for s0, s1 in itertools.pairwise(cuts):
                for side in (jt.a, jt.b):
                    boxes[side].append(_local(rects[side], (c, c, s0, s1) if vertical else (s0, s1, c, c)))
                    index[side].append(n)
                    n += 1
                pairs.append((n - 2, n - 1))
        self.material, self.n_ports, self.n_all, self.f_top = material, len(ports), n, max(f_top, F_REF_MIN)
        self.models = [RectModel(r.x1 - r.x0, r.y1 - r.y0, bx, material, f_top) if bx else None
                       for r, bx in zip(rects, boxes)]
        self.index = [np.array(ix, dtype=np.int64) for ix in index]
        self.q = np.array([p for p, _ in pairs], dtype=np.int64)
        self.r = np.array([p for _, p in pairs], dtype=np.int64)

    def z(self, f) -> np.ndarray:
        """(F, P, P) impedance between the external ports at f (Hz, up to f_top)."""
        zp, k2 = self.material.zk(_checked(f, self.f_top))
        ext, q, r = np.arange(self.n_ports), self.q, self.r
        out = np.empty((len(zp), self.n_ports, self.n_ports), dtype=np.complex128)
        step = _chunk(self.n_all)
        for c0 in range(0, len(zp), step):
            sl = slice(c0, c0 + step)
            z = np.zeros((len(zp[sl]), self.n_all, self.n_all), dtype=np.complex128)
            for model, ix in zip(self.models, self.index):
                if model is not None:
                    z[:, ix[:, None], ix[None, :]] = model.z_at(zp[sl], k2[sl])
            out[sl] = z[:, ext[:, None], ext[None, :]]
            if len(q):
                zce = z[:, q[:, None], ext[None, :]] - z[:, r[:, None], ext[None, :]]  # M^T Z_cp
                zcc = (z[:, q[:, None], q[None, :]] - z[:, q[:, None], r[None, :]]
                       - z[:, r[:, None], q[None, :]] + z[:, r[:, None], r[None, :]])  # M^T Z_cc M
                out[sl] -= np.transpose(zce, (0, 2, 1)) @ np.linalg.solve(zcc, zce)  # Z_pc M = (M^T Z_cp)^T
        return out


def segment_z(rects: Sequence[Rect], joints: Sequence[Joint], ports: Sequence[tuple[float, float, float]],
              f: np.ndarray, n_edge: int, *, material: Material) -> np.ndarray:
    """(F, P, P) impedance between the square ports (x, y, w: centre and side, board coordinates, m; each inside one
    rectangle) of the plane pair whose shape is the union of rects joined at `joints`, each joint's shared edge split
    into n_edge edge-port pairs, at f (Hz) (module docstring)."""
    f = np.atleast_1d(np.asarray(f, dtype=np.float64))
    return SegmentedPlane(rects, joints, ports, n_edge, material, float(f.max())).z(f)


def segment_z_converged(rects: Sequence[Rect], joints: Sequence[Joint], ports: Sequence[tuple[float, float, float]],
                        f: np.ndarray, *, material: Material, n_edge: int = 8, n_max: int = 512,
                        tol: float = JOINT_TOL) -> tuple[SegmentedPlane, list[tuple[int, float]]]:
    """n_edge doubled from `n_edge` until no entry of Z at any frequency of f moves by tol or more (relative): the
    model at the final n_edge and the history [(n_edge, relative change from the level before; NaN for the first)].
    Raises if n_max is passed first."""
    f = np.atleast_1d(np.asarray(f, dtype=np.float64))
    model = SegmentedPlane(rects, joints, ports, n_edge, material, float(f.max()))
    z = model.z(f)
    history = [(n_edge, math.nan)]
    while 2 * n_edge <= n_max:
        n_edge *= 2
        model = SegmentedPlane(rects, joints, ports, n_edge, material, float(f.max()))
        finer = model.z(f)
        change = float(np.max(np.abs(finer - z) / np.abs(finer)))
        history.append((n_edge, change))
        z = finer
        if change < tol:
            return model, history
    raise RuntimeError(f"segment_z: joints not converged to {tol:g} by n_edge = {n_edge}: {history}")
