"""Uniform-grid PEEC of the window problem (design 2026-12-23-plate-field-solve §6): the partial-inductance kernels
and the FFT operator that applies them.

Method (FastHenry's, package docstring). Each copper layer of the window has a uniform grid of pitch g; a link
between two adjacent cells is a bar g long and g wide along x or y, its thickness split as the decks split theirs
(filament_split: FastHenry's nhinc=3 rh=2, the planes t/4, t/2, t/4 thick). Each filament plane of a link carries a
uniform current along its length, and the solve (Task 4) needs the partial inductances between them: Ruehli's partial
inductance of two bars,

    L_p = (mu0 / 4 pi) (1 / (a1 a2)) integral over both volumes of dV1 dV2 / R,

with a1, a2 the bars' cross-sections (A. E. Ruehli, "Inductance calculations in a complex integrated circuit
environment", IBM J. Res. Dev. 16(5), 1972, pp. 470-481).

- Filaments (filament_mutual). Two parallel filaments of length l, offset dx along their length, rho apart: the
  Neumann double line integral in closed form, F. W. Grover, Inductance Calculations (1946), ch. 7 (equal parallel
  filaments, unequal and offset ones): (mu0 / 4 pi) [G(dx + l) - 2 G(dx) + G(dx - l)], G(u) = u asinh(u / rho) -
  sqrt(u^2 + rho^2), taken in an equal form whose terms cancel as D/l, not (D/l)^2, for filaments D apart (_grover).
  On one line (rho = 0) its limit, sum of +-|u| ln|u|: finite apart or touching, infinite when they overlap.
- Bars (bar_mutual, bar_self). Two parallel rectangular bars of one length: the exact 6-fold integral. Near, C. Hoer
  and C. Love, "Exact inductance equations for rectangular conductors with applications to more complicated
  geometries", J. Res. Natl. Bur. Stand. 69C(2), 1965, pp. 127-137: (mu0 / 4 pi) / (w1 t1 w2 t2) times the sum, with
  alternating signs, of their function f(x, y, z) over the 4 x 4 x 4 corner distances (_hoer_love). That sum is a
  second difference in each of x, y and z, so its terms cancel as (D/l)^2 (D/w)^2 (D/t)^2 once the bars lie D apart:
  in double precision it loses 2e-10 of the value 5 cells apart and 1e-5 forty cells apart between the grid's
  filament planes (measured against the quadrature below). So once the bars are QUAD_GAP of their largest
  cross-section size apart the same integral is taken in another exact way (_xs_quadrature): Grover's filament form,
  exact along the length, integrated over both cross-sections by Gauss-Legendre on the difference variables y2 - y1,
  z2 - z1 with their overlap weights (piecewise linear: one rule per linear piece). The integrand is analytic there
  (the bars do not touch), so the rule converges geometrically, and its node count is set from the gap (_n_nodes) to
  reach round-off. A bar longer than LEN_SPLIT cross-section sizes is cut along its length into equal pieces before
  the closed form is taken (the pieces' partials summed, sum over k of (n - |k|) M(dx + k l / n)), which keeps the
  closed form's sum conditioned for a long thin bar.
- Orthogonal bars couple by zero (FastHenry's mutual()): an x-bar and a y-bar have no mutual partial inductance, so
  the x and y links have their own tables and operators.

Kernel table (kernel_table). On a uniform grid a kernel depends only on the cell offset and the pair of filament
planes: table[a, b, kx + nx - 1, ky + ny - 1] is the partial inductance between the x-bar of plane a at cell (i, j)
and that of plane b at (i + kx, j + ky). Offsets with |kx| and |ky| both below K_NEAR take bar_mutual (bar_self at
offset 0 on one plane); every other offset takes filament_mutual between the planes' centre lines. The y-bars are
the x-bars turned a quarter: their table is kernel_table(g, (ny, nx), fil_z, fil_t).transpose(0, 1, 3, 2).

FFT operator (Convolver). y[a, p] = sum over b, q of table[a, b, q - p] i[b, q] for every plane a and cell p: a 2D
linear convolution per plane pair, applied by zero-padded FFT (scipy.fft, lengths scipy.fft.next_fast_len(2 n - 1)).
The table of kernel_table is even and symmetric, so its spectra are real and the pair (b, a) is the pair (a, b): the
operator keeps one real spectrum per unordered pair. dense: the same operator as a matrix (tests only).

Builder's constants (§11), each with the measurement that set it (engine/tests/test_local_peec.py):
- K_NEAR = 41. The smallest offset, in cells (Chebyshev: max(|kx|, |ky|)), from which filament_mutual is within
  1e-4 of bar_mutual for every pair of the filament planes of a g = 0.05 mm grid with 35 um copper: the worst miss
  over a ring of offsets is 1.026e-4 at 40 cells and 9.76e-5 at 41 (side by side, between t/4 planes: about
  1 / (6 k^2), the bars' g width that the filament leaves out), and it falls from there on (test_k_near_switch). The
  design's "about 4" was a guess: a filament misses a g-wide bar by 1 % at 4 cells.
- QUAD_GAP = 2. The closed form takes bars less than 2 cross-section sizes apart (their gap: the distance between
  their nearest points), the quadrature the others. Over the grid's in-layer plane pairs the closed form where it is
  taken (offsets to (2, 2) cells) meets the quadrature to 1.5e-12, and the two agree to 3.1e-12 over the switch
  (test_bar_mutual_closed_form_meets_the_cross_section_quadrature, within 1e-10); the closed form alone would miss
  by 1.9e-10 at (5, 5) cells, 7e-10 at 8 and 1e-5 at 40.
- LEN_SPLIT = 2. A 2 mm bar 0.05 mm x 8.75 um in the closed form misses the additivity of its halves by 2.1e-10;
  cut into pieces at most 2 cross-section sizes long, by 4.7e-15 (test_bar_self_additivity, within 1e-10).
- _Q_DIGITS = 32: nodes per linear piece n = ceil(32 / log2(2 r)) (3 to 16), r the gap over the piece's half length.
  Measured: 3 cells apart on one line (r = 4), 8 nodes reach 1e-15 and the rule takes 11; 40 cells side by side
  (r = 78), 3 reach 3.4e-13 and the rule takes 5.

Accuracy (measured, engine/tests/test_local_peec.py): bar_mutual and bar_self against a quadrature over both
cross-sections of filament_mutual (converged to 7e-16) to 2.1e-14, touching grid bars and the self term included;
filament_mutual against the Neumann line integral to 1.9e-13, out to 565 cells. MU0 is constants.MU0 (CODATA 2018);
FastHenry's 4 pi 1e-7 differs from it by 5.5e-10.

The solve (field_solve, field_l; §6). Cells by their centre (shapely.contains_xy, _grid), the body (§5) a grid layer
of its own; x- and y-links between adjacent cells of one net, each three filaments (filament_split); each pad one
node on each of its layers, the port's plus and minus pads on the mounting layer one node each, the port an open gap
between them or across the body's cut (_network). Vias, plated holes and shorts are NSTRIP strips each (make_cases'
_barrel), each strip's ends tied at its own position to the nearest cell of its net on its layer (_barrels, R2.6),
coupled among themselves (_strip_l) and not to the horizontal filaments. A tree-cotree loop basis (_Loops). The
branch impedance Z = R + j omega L: the grid's L by the FFT operator (_GridField: one real spectrum per kind of
plane pair shared by every pair of that kind, all planes' currents transformed at once and pruned, rfft along y on
the y-padded parts and fft along x, so that no transform runs over the padding's zeros; the multiply-accumulate a
matmul per frequency bin, its spectra taken by bin), the strips' dense. (M^T Z M) J = M^T v by restarted GMRES
(_solve: right preconditioned, classical Gram-Schmidt with a second pass where the first cancels (DGKS), the cycle as
long as KRYLOV_MB of Arnoldi vectors allows).

Preconditioners (PRECONDITIONER; field_solve's precond). "near", the reference: the near-field blocks Z~ of Z
(_Precond: the zero-offset coupling of each column of links through the layers, and each barrel segment's strips;
the saddle-point solve P1 = M (M^T Z~ M)^-1 M^T by a sparse factor of its Schur complement). "two_level", the default
(_TwoLevel): P1 plus a coarse-space correction for the kernel's long range (its 1 / |k| spectrum), which the
near-field blocks leave to the iteration,

    P = P1 + Q (A_c^-1 - COARSE_ALPHA A~_c^-1) Q^T,  Q = W[cotree],  A_c = W^T Z W,  A~_c = W^T Z~ W,

W the coarse space's divergence-free branch currents (_coarse_space), each on one grid layer and split over its
filaments as at DC (1/4, 1/2, 1/4): bilinear stream-function hats of pitch COARSE_K cells (_hats: the curl of a hat
on the present plaquettes, a self-loop link dropped), one function a hole of the copper (_voids: the stream function
1 on the void, falling to 0 over the hats' pitch), and three a pad's self-loops (1, x, y over each pad's links of one
direction). A_c is the Galerkin operator of the same kernels, assembled by the FFT operator (_galerkin); A~_c the
same of the near-field blocks, whose share P1 already holds (COARSE_ALPHA, 0.9 of it, taken out: the two would
count it twice). The operator, the network and RESID_TOL are the same for both: the two give one L to the
residual (test_preconditioners_agree).

Measured (Task 4 report, round 2), to RESID_TOL on 4 cores: the p4 window (37424 cells) 106 iterations with "near",
65 with "two_level" (365 coarse functions), 7.65 s with the window's build; J_SOM240_1's (45552 cells) 117 and 83
(546), 11.77 s; an iteration about 52 ms of matvec, 39 of the preconditioner and 21 of Gram-Schmidt there. The 5 s
budget of §3 is missed (ruling R4.2: MAX_CELLS).

Memory (MEM_LIMIT): field_solve, kernel_table, Convolver, dense and the FFT operator refuse, before allocating, a
problem whose estimated peak memory (peak_bytes, _field_bytes) passes MEM_LIMIT: ValueError with the estimate.

Threads: the operator's FFTs take FFT_WORKERS scipy.fft workers (None: threads.workers()); the module sizes scipy's
thread pool (DUCC0_NUM_THREADS, below) so that they are taken. field_l never calls threads.pmap; a caller that runs
it inside pmap sets FFT_WORKERS = 1 there.

Units: m and H.
"""

from __future__ import annotations

import functools
import itertools
import math
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
import scipy.sparse as sp
import shapely
from scipy import fft as sfft
from scipy import ndimage
from scipy.linalg import lu_factor, lu_solve, solve_triangular
from scipy.sparse import csgraph
from scipy.sparse.linalg import splu
from scipy.special import roots_legendre, xlogy
from shapely.geometry import LineString, Point

from emsolver.constants import MU0, PLATING_DEFAULT_M
from emsolver.geometry import copper, pad_polygon
from emsolver.pdn.plane import threads

if TYPE_CHECKING:
    from emsolver.model import Board
    from emsolver.pdn.plane.local.window import WindowSpec

# scipy.fft's backend (ducc0) sizes its thread pool once, at its first transform, from DUCC0_NUM_THREADS, else from
# OMP_NUM_THREADS, which the engine caps to 1 for BLAS (cli.py, the conftests): every transform then ran on one thread
# whatever its workers argument (measured: an 18-plane rfft2 of the p4 window 17.6 ms with workers=1 and with 4; 6.3 ms
# with 4 once the pool has 4). The pool is sized here to the cores this process may run on, unless the environment
# sets it; FFT_WORKERS (the workers argument) is what chooses the threads of each transform.
os.environ.setdefault("DUCC0_NUM_THREADS", str(len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity")
                                               else (os.cpu_count() or 1)))

SIGMA_CU = 5.8e7  # S/m: the decks' SIGMA_PER_MM, 5.8e4 S/mm
K_NEAR = 41  # cells; measured (module docstring): filament_mutual within 1e-4 of bar_mutual from 41 cells, not at 40
QUAD_GAP = 2.0  # cross-section sizes; measured (module docstring): closed form and quadrature agree to 3.1e-12 there
LEN_SPLIT = 2.0  # cross-section sizes; measured (module docstring): unsplit, a 2 mm grid bar's closed form loses 2e-10
_Q_DIGITS = 32.0  # Gauss-Legendre nodes per piece: ceil(_Q_DIGITS / log2(2 r)); measured (module docstring)
_N_MIN, _N_MAX = 3, 16

_MU_4PI = MU0 / (4.0 * math.pi)
_SIGNS = np.array([1.0, -1.0, 1.0, -1.0])  # of _corners' four distances
_SIGN3 = _SIGNS[:, None, None] * _SIGNS[None, :, None] * _SIGNS[None, None, :]


def filament_split(t: float) -> tuple[np.ndarray, np.ndarray]:
    """FastHenry's split of a segment's thickness t into nhinc=3 filaments of ratio rh=2 toward the middle, as the
    decks draw their copper: (centre offsets from the copper's mid-plane, thicknesses) = ((-3t/8, 0, 3t/8),
    (t/4, t/2, t/4)). The planes tile the copper face to face."""
    t = float(t)
    return np.array([-3.0 * t / 8.0, 0.0, 3.0 * t / 8.0]), np.array([t / 4.0, t / 2.0, t / 4.0])


# --------------------------------------------------------------------------------------------------------------------
# Filaments


def _grover(l: float, x: np.ndarray, r: np.ndarray) -> np.ndarray:
    """Grover's G(x + l) - 2 G(x) + G(x - l), G(u) = u asinh(u / r) - sqrt(u^2 + r^2): the Neumann integral over two
    parallel filaments of length l, x >= 0 apart along their length and r > 0 apart across it (without mu0 / 4 pi).

    Taken in an equal form whose terms cancel as D/l, not as (D/l)^2, for filaments D apart: with A(u) = asinh(u/r)
    and R(u) = sqrt(u^2 + r^2) at u+ = x + l, u0 = x, u- = x - l, the sum is x (dA+ - dA-) + l (dA+ + dA-) - (dR+ -
    dR-), dA+ = A(u+) - A(u0) = asinh((u+^2 - u0^2) / (u+ R(u0) + u0 R(u+))) (asinh a - asinh b = asinh(a sqrt(1 + b^2)
    - b sqrt(1 + a^2))), dA- likewise where u- >= 0 and A(u0) - A(u-) as it stands where u- < 0 (no cancellation
    there), dR+ = (u+^2 - u0^2) / (R(u+) + R(u0)) and dR- likewise. Measured against the Neumann line integral, g-long
    filaments: 41 cells apart (rho = 1e-6 g) 3.8e-15, where the plain sum of the three G misses by 1.1e-11; 400 cells
    apart (rho = 3 g) 1.9e-13, where it misses by 1.2e-10."""
    up, um = x + l, x - l
    rp, r0, rm = np.hypot(up, r), np.hypot(x, r), np.hypot(um, r)
    sq_p, sq_m = l * (2.0 * x + l), l * (2.0 * x - l)  # u+^2 - u0^2, u0^2 - u-^2
    dap = np.arcsinh(sq_p / (up * r0 + x * rp))
    apart = um >= 0.0
    if apart.all():
        dam = np.arcsinh(sq_m / (x * rm + um * r0))
    else:
        dam = np.empty(x.shape)
        dam[apart] = np.arcsinh(sq_m[apart] / (x[apart] * rm[apart] + um[apart] * r0[apart]))
        o = ~apart
        dam[o] = np.arcsinh(x[o] / r[o]) - np.arcsinh(um[o] / r[o])
    return x * (dap - dam) + l * (dap + dam) - (sq_p / (rp + r0) - sq_m / (r0 + rm))


def _neumann(l: float, dx, rho) -> np.ndarray:
    """The Neumann double line integral of 1/R over two parallel filaments of length l (Grover), elementwise over dx
    and rho. On one line (rho = 0) its limit: sum of +-|u| ln|u| where they lie apart or touch (the ln rho terms of
    G cancel there), infinite where they overlap; taken from 2 l apart as x ln(1 - (l/x)^2) + 2 l atanh(l/x), its
    equal form without the cancellation."""
    x = np.abs(np.asarray(dx, dtype=float))
    r = np.abs(np.asarray(rho, dtype=float))
    x, r = np.broadcast_arrays(x, r)
    pos = r > 0.0
    if pos.all():
        return _grover(l, x, r)
    out = np.empty(x.shape)
    out[pos] = _grover(l, x[pos], r[pos])
    x0 = x[~pos]
    a, c = x0 + l, np.abs(x0 - l)
    with np.errstate(divide="ignore", invalid="ignore"):
        u = l / x0
        line = np.where(x0 >= 2.0 * l, x0 * np.log1p(-u * u) + 2.0 * l * np.arctanh(np.minimum(u, 0.5)),
                        xlogy(a, a) - 2.0 * xlogy(x0, x0) + xlogy(c, c))
    out[~pos] = np.where(x0 < l, np.inf, line)
    return out


def filament_mutual(l: float, dx, rho):
    """Partial mutual inductance (H) of two parallel filaments of length l (m), offset dx along their length and rho
    apart across it: Grover's exact form (Inductance Calculations, 1946, ch. 7), mu0 / 4 pi times the Neumann double
    line integral. Elementwise over arrays of dx and rho; a float for scalars."""
    m = _MU_4PI * _neumann(float(l), dx, rho)
    return float(m) if m.ndim == 0 else m


# --------------------------------------------------------------------------------------------------------------------
# Bars: Hoer and Love's closed form


def _log_term(a: np.ndarray, b2: np.ndarray, c2: np.ndarray) -> np.ndarray:
    """(6 b^2 c^2 - b^4 - c^4) a asinh(a / sqrt(b^2 + c^2)), and its limit 0 where b = c = 0."""
    rho = np.sqrt(b2 + c2)
    ok = rho > 0.0
    k = (6.0 * b2 * c2 - b2 * b2 - c2 * c2) * a
    return np.where(ok, k * np.arcsinh(a / np.where(ok, rho, 1.0)), 0.0)


def _atan_terms(x: np.ndarray, y: np.ndarray, z: np.ndarray, r: np.ndarray) -> np.ndarray:
    """x y z (z^2 atan(x y / (z r)) + y^2 atan(x z / (y r)) + x^2 atan(y z / (x r))), and its limit 0 where any of
    x, y, z is 0."""
    ok = (x > 0.0) & (y > 0.0) & (z > 0.0)
    xs, ys, zs, rs = (np.where(ok, v, 1.0) for v in (x, y, z, r))
    v = xs * ys * zs * (zs * zs * np.arctan(xs * ys / (zs * rs)) + ys * ys * np.arctan(xs * zs / (ys * rs))
                        + xs * xs * np.arctan(ys * zs / (xs * rs)))
    return np.where(ok, v, 0.0)


def _hl_f(x: np.ndarray, y: np.ndarray, z: np.ndarray) -> np.ndarray:
    """Hoer and Love's f(x, y, z) (x, y, z >= 0; f is even in each), whose second difference in each of x, y and z is
    the 6-fold integral of 1/R over two parallel bars:
    f = r (x^4 + y^4 + z^4 - 3 x^2 y^2 - 3 y^2 z^2 - 3 z^2 x^2) / 60
        + [(6 y^2 z^2 - y^4 - z^4) x asinh(x / sqrt(y^2 + z^2)) + the same in (y; z, x) and (z; x, y)] / 24
        - x y z [z^2 atan(x y / (z r)) + y^2 atan(x z / (y r)) + x^2 atan(y z / (x r))] / 6,
    r = sqrt(x^2 + y^2 + z^2); asinh(x / rho) is their ln((x + r) / rho)."""
    x2, y2, z2 = x * x, y * y, z * z
    r = np.sqrt(x2 + y2 + z2)
    f = r * (x2 * x2 + y2 * y2 + z2 * z2 - 3.0 * (x2 * y2 + y2 * z2 + z2 * x2)) / 60.0
    f = f + (_log_term(x, y2, z2) + _log_term(y, z2, x2) + _log_term(z, x2, y2)) / 24.0
    return f - _atan_terms(x, y, z, r) / 6.0


def _corners(c: np.ndarray, s1: float, s2: float) -> np.ndarray:
    """The four distances of a second difference over two intervals of lengths s1 (about 0) and s2 (about c), signs
    _SIGNS: c - (s1 + s2)/2 (+), c + (s2 - s1)/2 (-), c + (s1 + s2)/2 (+), c + (s1 - s2)/2 (-)."""
    return np.stack([c - (s1 + s2) / 2.0, c + (s2 - s1) / 2.0, c + (s1 + s2) / 2.0, c + (s1 - s2) / 2.0], axis=-1)


def _hoer_love(l: float, w1: float, t1: float, w2: float, t2: float, dx, dy, dz) -> np.ndarray:
    """Hoer and Love's closed form for two parallel bars of length l along x: bar 1 (width w1 along y, thickness t1
    along z) centred on the origin, bar 2 (w2, t2) centred on (dx, dy, dz); elementwise over the offsets. Lengths are
    scaled to the largest dimension first, so that f's terms stay of order 1."""
    s = max(l, w1, t1, w2, t2)
    dx, dy, dz = np.broadcast_arrays(*(np.asarray(v, dtype=float) for v in (dx, dy, dz)))
    cx = np.abs(_corners(dx, l, l)) / s
    cy = np.abs(_corners(dy, w1, w2)) / s
    cz = np.abs(_corners(dz, t1, t2)) / s
    f = _hl_f(cx[..., :, None, None], cy[..., None, :, None], cz[..., None, None, :])
    total = np.sum(f * _SIGN3, axis=(-3, -2, -1))
    return _MU_4PI * s * total / ((w1 / s) * (t1 / s) * (w2 / s) * (t2 / s))


# --------------------------------------------------------------------------------------------------------------------
# Bars: the cross-section quadrature of Grover's form


def _gap(l, w1, t1, w2, t2, dx, dy, dz) -> np.ndarray:
    """The distance between the two bars' nearest points."""
    gx = np.maximum(np.abs(dx) - l, 0.0)
    gy = np.maximum(np.abs(dy) - (w1 + w2) / 2.0, 0.0)
    gz = np.maximum(np.abs(dz) - (t1 + t2) / 2.0, 0.0)
    return np.sqrt(gx * gx + gy * gy + gz * gz)


def _half_piece(s1: float, s2: float) -> float:
    """Half the length of the longest linear piece of the overlap weight of two intervals of lengths s1 and s2."""
    return max(min(s1, s2), abs(s1 - s2)) / 2.0


def _n_nodes(r: np.ndarray) -> np.ndarray:
    """Gauss-Legendre nodes per piece for a piece r of its half lengths from the integrand's nearest singularity:
    ceil(_Q_DIGITS / log2(2 r)), between _N_MIN and _N_MAX."""
    r = np.maximum(r, 1.0)
    return np.clip(np.ceil(_Q_DIGITS / np.log2(2.0 * r)), _N_MIN, _N_MAX).astype(int)


@functools.lru_cache(maxsize=256)
def _xs_nodes(s1: float, s2: float, n: int) -> tuple[np.ndarray, np.ndarray]:
    """Nodes u and weights of the difference variable of two intervals, lengths s1 and s2, whose centres lie c apart:
    the integral over both intervals of h(y2 - y1) is the sum of weight h(c + u). The weights carry the overlap weight,
    the trapezoid max(0, min(s1/2, s2/2 - u) - max(-s1/2, -s2/2 - u)), and n Gauss-Legendre nodes on each of its
    linear pieces."""
    x, w = roots_legendre(n)
    a, b = abs(s1 - s2) / 2.0, (s1 + s2) / 2.0
    us, ws = [], []
    for lo, hi in ((-b, -a), (-a, a), (a, b)):
        if hi > lo:
            u = (lo + hi) / 2.0 + (hi - lo) / 2.0 * x
            k = np.maximum(0.0, np.minimum(s1 / 2.0, s2 / 2.0 - u) - np.maximum(-s1 / 2.0, -s2 / 2.0 - u))
            us.append(u)
            ws.append((hi - lo) / 2.0 * w * k)
    u, wt = np.concatenate(us), np.concatenate(ws)
    u.flags.writeable = False
    wt.flags.writeable = False
    return u, wt


def _xs_quadrature(l: float, w1: float, t1: float, w2: float, t2: float, dx, dy, dz) -> np.ndarray:
    """The 6-fold integral of two parallel bars (as _hoer_love) by Gauss-Legendre over both cross-sections of
    Grover's filament form: (mu0 / 4 pi) / (w1 t1 w2 t2) sum over the y and z nodes of weight N(l, dx, |(dy + u,
    dz + v)|). Exact to round-off where the bars lie apart; the nodes per piece follow the gap (_n_nodes)."""
    dx, dy, dz = np.broadcast_arrays(*(np.abs(np.asarray(v, dtype=float)) for v in (dx, dy, dz)))
    s = _gap(l, w1, t1, w2, t2, dx, dy, dz)
    ny = _n_nodes(s / _half_piece(w1, w2))
    nz = _n_nodes(s / _half_piece(t1, t2))
    out = np.empty(dx.shape)
    code = ny * (_N_MAX + 1) + nz
    for c in np.unique(code):
        sel = code == c
        uy, wy = _xs_nodes(w1, w2, int(c) // (_N_MAX + 1))
        uz, wz = _xs_nodes(t1, t2, int(c) % (_N_MAX + 1))
        rho = np.hypot(dy[sel][:, None, None] + uy[None, :, None], dz[sel][:, None, None] + uz[None, None, :])
        n = _neumann(l, dx[sel][:, None, None], rho)
        out[sel] = np.einsum("kij,i,j->k", n, wy, wz)
    return _MU_4PI * out / (w1 * t1 * w2 * t2)


# --------------------------------------------------------------------------------------------------------------------
# Bars


def _closed(l: float, w1: float, t1: float, w2: float, t2: float, dx, dy, dz) -> np.ndarray:
    """The closed form, a bar longer than LEN_SPLIT cross-section sizes cut first into n equal pieces along its
    length: M = sum over k in (-(n - 1), n - 1) of (n - |k|) M_piece(dx + k l / n)."""
    n = max(1, math.ceil(l / (LEN_SPLIT * max(w1, t1, w2, t2))))
    if n == 1:
        return _hoer_love(l, w1, t1, w2, t2, dx, dy, dz)
    lp = l / n
    k = np.arange(1 - n, n)
    sub = _bar(lp, w1, t1, w2, t2, dx[..., None] + k * lp, np.broadcast_to(dy[..., None], dy.shape + k.shape),
               np.broadcast_to(dz[..., None], dz.shape + k.shape))
    return np.sum(sub * (n - np.abs(k)), axis=-1)


def _bar(l: float, w1: float, t1: float, w2: float, t2: float, dx, dy, dz) -> np.ndarray:
    """bar_mutual on arrays: the quadrature where the bars lie QUAD_GAP cross-section sizes apart, else the closed
    form."""
    dx, dy, dz = np.broadcast_arrays(*(np.abs(np.asarray(v, dtype=float)) for v in (dx, dy, dz)))
    far = _gap(l, w1, t1, w2, t2, dx, dy, dz) >= QUAD_GAP * max(w1, t1, w2, t2)
    out = np.empty(dx.shape)
    if far.any():
        out[far] = _xs_quadrature(l, w1, t1, w2, t2, dx[far], dy[far], dz[far])
    near = ~far
    if near.any():
        out[near] = _closed(l, w1, t1, w2, t2, dx[near], dy[near], dz[near])
    return out


def bar_mutual(l: float, w1: float, t1: float, w2: float, t2: float, dx, dy, dz):
    """Partial mutual inductance (H) of two parallel rectangular bars of length l along x (m): bar 1 of width w1 (along
    y) and thickness t1 (along z) centred on the origin, bar 2 of w2 and t2 centred on (dx, dy, dz). The exact 6-fold
    integral: Hoer and Love's closed form (J. Res. NBS 69C, 1965) near, the same integral by quadrature over the
    cross-sections of Grover's filament form (Inductance Calculations, 1946) once they lie QUAD_GAP cross-section
    sizes apart (module docstring). Elementwise over arrays of dx, dy, dz; a float for scalars. Even in each offset,
    and the same with the bars swapped."""
    m = _bar(float(l), float(w1), float(t1), float(w2), float(t2), dx, dy, dz)
    return float(m) if m.ndim == 0 else m


def bar_self(l: float, w: float, t: float) -> float:
    """Partial self inductance (H) of a rectangular bar of length l, width w and thickness t (m): Hoer and Love's
    closed form at zero offset (J. Res. NBS 69C, 1965; Ruehli's partial self inductance), a bar longer than LEN_SPLIT
    of w, t cut into pieces first."""
    return bar_mutual(l, w, t, w, t, 0.0, 0.0, 0.0)


# --------------------------------------------------------------------------------------------------------------------
# The kernel table


def _mirror_into(out: np.ndarray, q: np.ndarray) -> None:
    """Fill out (2 nx - 1, 2 ny - 1), offsets centred, from the quadrant q (nx, ny) of an even kernel."""
    nx, ny = q.shape
    out[nx - 1:, ny - 1:] = q
    out[:nx - 1, ny - 1:] = q[:0:-1, :]
    out[:, :ny - 1] = out[:, 2 * ny - 2:ny - 1:-1]


def kernel_table(g: float, shape: tuple[int, int], fil_z: np.ndarray, fil_t: np.ndarray) -> np.ndarray:
    """The partial inductances (H) of the x-bars of a uniform grid, g (m) long and g wide, over every cell offset:
    table[a, b, kx + nx - 1, ky + ny - 1] between the bar of filament plane a at a cell and that of plane b kx cells
    along x and ky along y from it, shape (F, F, 2 nx - 1, 2 ny - 1) for F planes, shape = (nx, ny). fil_z (F,): the
    planes' centre heights (m); fil_t (F,): their thicknesses (m).

    Offsets with |kx| < K_NEAR and |ky| < K_NEAR take bar_mutual (bar_self at offset 0 on one plane), the others
    filament_mutual between the planes' centre lines. The table is even in each offset and table[a, b, k] =
    table[b, a, -k]. For bars along y: kernel_table(g, (ny, nx), fil_z, fil_t).transpose(0, 1, 3, 2).

    Each kernel is taken once per kind of plane pair: (the two thicknesses, unordered; |z_b - z_a|), and the heights
    of two pairs that differ by less than 1e-12 g (round-off of the planes' heights on two layers) count as one."""
    g = float(g)
    nx, ny = (int(v) for v in shape)
    fil_z = np.asarray(fil_z, dtype=float).ravel()
    fil_t = np.asarray(fil_t, dtype=float).ravel()
    nf = fil_z.size
    if fil_t.size != nf or nx < 1 or ny < 1:
        raise ValueError("kernel_table: fil_z and fil_t must have one entry per plane, and the grid a cell")
    _check_memory(8.0 * nf * nf * (2 * nx - 1) * (2 * ny - 1) + 16.0 * nf * nf * nx * ny, "kernel_table")
    tol = 1e-12 * g
    kx, ky = np.arange(nx) * g, np.arange(ny) * g
    mx, my = min(nx, K_NEAR), min(ny, K_NEAR)
    near_x, near_y = np.meshgrid(kx[:mx], ky[:my], indexing="ij")
    table = np.empty((nf, nf, 2 * nx - 1, 2 * ny - 1))
    far: list[tuple[float, np.ndarray]] = []
    kinds: list[tuple[float, float, float, np.ndarray]] = []

    def far_quadrant(dz: float) -> np.ndarray:
        for d, q in far:
            if abs(d - dz) <= tol:
                return q
        q = _MU_4PI * _neumann(g, kx[:, None], np.hypot(ky[None, :], dz))
        far.append((dz, q))
        return q

    def quadrant(t_lo: float, t_hi: float, dz: float) -> np.ndarray:
        for a, b, d, q in kinds:
            if a == t_lo and b == t_hi and abs(d - dz) <= tol:
                return q
        q = far_quadrant(dz).copy()
        q[:mx, :my] = _bar(g, g, t_lo, g, t_hi, near_x, near_y, dz)
        kinds.append((t_lo, t_hi, dz, q))
        return q

    for a in range(nf):
        for b in range(a, nf):
            t_lo, t_hi = sorted((float(fil_t[a]), float(fil_t[b])))
            _mirror_into(table[a, b], quadrant(t_lo, t_hi, abs(float(fil_z[b] - fil_z[a]))))
            if b != a:
                table[b, a] = table[a, b]
    return table


# --------------------------------------------------------------------------------------------------------------------
# The FFT operator


class Convolver:
    """The operator i -> y, y[a, p] = sum over planes b and cells q of table[a, b, q - p] i[b, q], of a kernel table
    (kernel_table's layout) on an (nx, ny) grid, applied by zero-padded FFT (scipy.fft): each plane pair's kernel is
    laid on a periodic grid of next_fast_len(2 n - 1) per axis, long enough that the circular convolution is the linear
    one on the grid. A table that is even (table[a, b, -k] = table[a, b, k]) and symmetric (table[b, a] = table[a, b]),
    as kernel_table's, keeps one real spectrum per unordered pair; any other one complex spectrum per ordered pair.

    matvec(i): i of F nx ny values, real or complex, as (F, nx, ny) or flat (plane, then x, then y); y of i's shape."""

    def __init__(self, table: np.ndarray, shape: tuple[int, int]):
        table = np.asarray(table, dtype=float)
        nx, ny = (int(v) for v in shape)
        if table.ndim != 4 or table.shape[0] != table.shape[1] or table.shape[2:] != (2 * nx - 1, 2 * ny - 1):
            raise ValueError(f"Convolver: a table of shape (F, F, {2 * nx - 1}, {2 * ny - 1}) for grid {shape}, "
                             f"not {table.shape}")
        nf = table.shape[0]
        self.shape = (nx, ny)
        self.nf = nf
        self._fs = _fft_shape(nx, ny)
        nb = self._fs[0] * (self._fs[1] // 2 + 1)
        _check_memory(16.0 * nb * nf * nf + 8.0 * self._fs[0] * self._fs[1] * 2 + 6 * 2 * nf * nb * 16.0, "Convolver")
        self._sym = all(np.array_equal(table[a, b], table[a, b, ::-1, ::-1])
                        and np.array_equal(table[b, a], table[a, b]) for a in range(nf) for b in range(a, nf))
        pairs = [(a, b) for a in range(nf) for b in range(a if self._sym else 0, nf)]
        self._pairs = pairs
        h = None
        for k, (a, b) in enumerate(pairs):
            spec = self._spectrum(table[a, b])
            if h is None:
                h = np.empty((len(pairs),) + spec.shape, dtype=float if self._sym else complex)
            h[k] = spec.real if self._sym else spec
        self._h = h

    def _spectrum(self, kernel: np.ndarray) -> np.ndarray:
        """The spectrum of the kernel k[m] = kernel[(n - 1) - m] (m the output's cell less the input's), laid at
        m mod the FFT length."""
        nx, ny = self.shape
        p = np.zeros(self._fs)
        p[:2 * nx - 1, :2 * ny - 1] = kernel[::-1, ::-1]
        return sfft.rfft2(np.roll(p, (1 - nx, 1 - ny), axis=(0, 1)))

    def matvec(self, i: np.ndarray) -> np.ndarray:
        """y = L i (module docstring), i real or complex, (F, nx, ny) or flat; y of i's shape."""
        i = np.asarray(i)
        nx, ny = self.shape
        x = i.reshape(self.nf, nx, ny)
        cplx = np.iscomplexobj(x)
        xr = (np.stack([x.real, x.imag]) if cplx else x[None]).astype(np.float64, copy=False)
        spec = sfft.rfft2(xr, s=self._fs, axes=(-2, -1))
        acc = np.zeros_like(spec)
        for k, (a, b) in enumerate(self._pairs):
            acc[:, a] += self._h[k] * spec[:, b]
            if self._sym and b != a:
                acc[:, b] += self._h[k] * spec[:, a]
        y = sfft.irfft2(acc, s=self._fs, axes=(-2, -1))[..., :nx, :ny]
        out = y[0] + 1j * y[1] if cplx else y[0]
        return out.reshape(i.shape)


def dense(table: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """The operator of Convolver(table, shape) as a dense (F nx ny, F nx ny) matrix, rows and columns (plane, x, y):
    d[(a, p), (b, q)] = table[a, b, q - p]. Tests only."""
    table = np.asarray(table)
    nx, ny = (int(v) for v in shape)
    nf = table.shape[0]
    _check_memory(2 * 8.0 * (nf * nx * ny) ** 2, "dense")
    ix, iy = np.divmod(np.arange(nx * ny), ny)
    d = table[:, :, ix[None, :] - ix[:, None] + nx - 1, iy[None, :] - iy[:, None] + ny - 1]
    return d.transpose(0, 2, 1, 3).reshape(nf * nx * ny, nf * nx * ny)


# --------------------------------------------------------------------------------------------------------------------
# The solve (design §6): the grid of a window, its network, and the port's inductance

G_DEFAULT_M = 0.05e-3  # the grid's default pitch (§6)
G_MIN_M = 0.0125e-3  # the finest pitch: below it the port is out of envelope (§6)
G_STEPS = (0.05e-3, 0.025e-3, 0.0125e-3)  # the pitches grid_pitch chooses from, coarsest first
RESID_TOL = 1e-6  # the iterative solve's relative residual (§6)
MAX_ITER = 400  # the iterative solve's cap: past it, NotConverged
MAX_CELLS = 57_000  # the cell budget (§6; ruling R4.2: the 5 s target missed). Measured (Task 4 report, round 2;
#   median of 4 runs on 4 cores): the p4 window 37424 cells 7.65 s 271 MB, J_SOM240_1's 45552 cells 11.77 s 304 MB.
#   Scaled linearly from the two (507 us and 4.1 kB a cell past them), the time stays within the timing tests' 1.5 x
#   ceiling (17.7 s) to 57100 cells and the memory within 400 MB to 68600: 57000. Against the 5 s target the same
#   line gives 32000 cells, below both windows
F_FASTHENRY = 1e8  # Hz: the decks' frequency (validated.F_FASTHENRY, make_cases FREQ_HZ)
NSTRIP = 8  # strips per barrel (make_cases NSTRIP)
PLATING_M = PLATING_DEFAULT_M  # a barrel's plating (make_cases PLATING_MM)
TIE_REACH = 2.0  # pitches: a strip's end ties to the nearest cell of its copper this close (make_cases TIE_REACH_P)
FFT_WORKERS: int | None = None  # scipy.fft workers of the operator; None: threads.workers()
KRYLOV_MB = 120.0  # MB of Arnoldi vectors a GMRES cycle may keep (the restart length: KRYLOV_MB / 16 B per loop)
KRYLOV_MIN = 20  # the shortest cycle
PRECONDITIONER = "two_level"  # the solve's preconditioner: "two_level" (_TwoLevel: the near-field blocks and the
#   coarse correction) or "near" (_Precond: the near-field blocks alone, the reference: test_preconditioners_agree)
COARSE_K = 12  # cells: the coarse stream functions' pitch; measured (Task 4 report, round 2), coarse setup and solve:
#   the p4 window 7.6, 7.1, 7.9 s (59, 65, 73 iterations, 735, 365, 247 functions) at 8, 12, 16; J_SOM240_1's 11.7,
#   10.7, 11.3 s (83, 83, 89 iterations; 1053, 546, 361 functions)
COARSE_ALPHA = 0.9  # the share of the near-field blocks' coarse part the correction takes out; measured (round 2, at
#   COARSE_K): the p4 window's iterations 67, 65, 93 at 0.8, 0.9, 1.0; J_SOM240_1's 86, 83, 146
COARSE_MAX = 2000  # coarse functions at most (a dense complex LU of 2000 takes 0.33 s, of 1000 0.05): the pitch doubles
#   past it
MEM_LIMIT = 6e9  # bytes: a window whose estimated peak memory passes this is refused before anything is allocated
#   (R4.4: C115's window at 0.0125 mm, 2.5 M cells, took an unguarded solve to 14 GB)
_PRECONDS = ("two_level", "near")
_REORTH = 1 / math.sqrt(2)  # GMRES's second Gram-Schmidt pass, where the first leaves less than this of the vector
_STRIP_FAR = 20.0  # strip sizes: strips farther apart couple as filaments (their centre lines)
_STRIP_NEAR = 3.0  # strip sizes: strips closer than this (a barrel's own) take the fine cross-section rule


class NotConverged(RuntimeError):
    """The iterative solve did not reach RESID_TOL within MAX_ITER iterations."""


def _fft_workers() -> int:
    return max(1, int(FFT_WORKERS)) if FFT_WORKERS is not None else threads.workers()


# ---- the memory guard (R4.4)

def _check_memory(est: float, what: str) -> None:
    """ValueError where est (bytes) passes MEM_LIMIT."""
    if est > MEM_LIMIT:
        raise ValueError(f"{what}: estimated peak memory {est / 1e9:.1f} GB passes the limit of {MEM_LIMIT / 1e9:g} "
                         f"GB (MEM_LIMIT)")


def _fft_shape(nx: int, ny: int) -> tuple[int, int]:
    """The FFT grid of a linear convolution over (nx, ny) cells: next_fast_len(2 n - 1) per axis."""
    return sfft.next_fast_len(2 * nx - 1), sfft.next_fast_len(2 * ny - 1, real=True)


def _rfft2_pruned(a: np.ndarray, fs: tuple[int, int], workers: int) -> np.ndarray:
    """rfft2 over the last two axes on the FFT grid fs of a (..., nx, fs[1]): planes zero past their (nx, ny) cells,
    already padded along y. The real transform along y on the nx rows, then the complex one along x on rows padded
    to fs[0]: scipy.fft.rfft2(s=fs) transforms the zero rows too (measured on the p4 window's 18 planes: 3.8 ms
    against 2.6 on 4 threads)."""
    t = sfft.rfft(a, axis=-1, workers=workers)
    pad = np.zeros(a.shape[:-2] + (fs[0], t.shape[-1]), dtype=t.dtype)
    pad[..., :a.shape[-2], :] = t
    del t
    return sfft.fft(pad, axis=-2, workers=workers, overwrite_x=True)


def _irfft2_pruned(spec: np.ndarray, fs: tuple[int, int], shape: tuple[int, int], workers: int) -> np.ndarray:
    """irfft2(spec, s=fs)[..., :nx, :ny] over the last two axes: the complex transform along x, then the real one
    along y on the nx rows kept only (measured on the p4 window's: 2.3 ms against 2.9)."""
    t = sfft.ifft(spec, axis=-2, workers=workers)[..., :shape[0], :]
    return sfft.irfft(t, n=fs[1], axis=-1, workers=workers)[..., :shape[1]]


def _field_bytes(nf: int, fs: tuple[int, int]) -> float:
    """_GridField's own peak (bytes) for nf filament planes on the FFT grid fs: its kinds' real spectra (at most
    nf (nf + 1) / 2 kinds, two directions) and the buffers of one apply (the planes' spectra, their bins-major copy,
    the products, the transform back: about five arrays of nf x 2 complex planes)."""
    nb = fs[0] * (fs[1] // 2 + 1)
    return 2.0 * nb * 8 * (nf * (nf + 1) // 2) + 5.0 * nf * 2 * nb * 16


_BRANCH_BYTES = 600.0  # peak_bytes' share a branch at _BRANCH_REF branches, growing as their square root past it
_BRANCH_REF = 2.5e5  # (the near-field factor's fill grows faster than the branches). Measured (Task 4 report, round 2):
#   the solve's resident peak less peak_bytes' other terms, per branch, 0 on the microstrip (177 k branches), about
#   300 on the relief, p4 and J_SOM240_1 windows (223 to 268 k), 484 and 825 on the via pair at g 0.05 and 0.025 mm
#   (477 k, 1.9 M: 2.66 GB resident); the rule gives 600, 600, 829 and 1654: twice the measured or more


def peak_bytes(wboard: Board, wspec: WindowSpec, g: float, geoms: dict | None = None) -> float:
    """The field solve's estimated peak memory (bytes) on window wspec at pitch g, from the window's extent and its
    copper's area alone (nothing of the size of the grid is allocated): the grid's arrays, the FFT operator
    (_field_bytes), _BRANCH_BYTES a branch (six a cell: three filaments on each of a cell's two links; more past
    _BRANCH_REF) for the network, the loop basis, the near-field blocks and their factor, the Arnoldi vectors
    (KRYLOV_MB, or as many as MAX_ITER takes), and the coarse space's dense matrices and its assembly. The cells: each
    layer's copper area over g^2 plus its perimeter over g (the cells its edge cuts), and the body's, at most the
    grid's."""
    geoms = _layer_copper(wboard, wspec) if geoms is None else geoms
    x0, y0, x1, y1 = wspec.bbox
    nx = max(1, math.ceil((x1 - x0) / g - 1e-9))
    ny = max(1, math.ceil((y1 - y0) / g - 1e-9))
    nl = len(wspec.layers) + (wspec.body is not None)
    win = shapely.box(x0, y0, x1, y1)
    parts = [geoms[key].intersection(win) for key in geoms if key[0] in wspec.layers]
    if wspec.body is not None:
        parts.append(_body_strip(wspec).intersection(win))
    cells = min(float(nl) * nx * ny, sum(q.area / g ** 2 + q.length / g for q in parts))
    loops = 2.0 * cells
    krylov = 16.0 * loops * (min(MAX_ITER, max(KRYLOV_MIN, KRYLOV_MB * 1e6 // (16 * max(loops, 1.0)))) + 2)
    fs = _fft_shape(nx, ny)
    nb = fs[0] * (fs[1] // 2 + 1)
    n_c = min(COARSE_MAX, 2 * cells / COARSE_K ** 2 + 100)  # measured: 1.4 to 1.7 cells / COARSE_K^2
    coarse = 4 * 16.0 * n_c ** 2 + 2.0 * nl * nl * nb * 8 + 64e6
    branches = 6.0 * cells
    network = branches * _BRANCH_BYTES * max(1.0, math.sqrt(branches / _BRANCH_REF))
    return 40.0 * nl * nx * ny + _field_bytes(3 * nl, fs) + network + krylov + coarse


@dataclass
class Solution:
    """A field solve's result: z the port's impedance (ohm) at f, l = imag(z) / omega (H), and its size."""
    z: complex
    l: float
    f: float
    g: float
    cells: int  # copper cells over all grid layers (the body's included)
    filaments: int  # horizontal filaments (3 per link) and strips
    nodes: int
    loops: int
    iterations: int
    residual: float  # the final relative residual
    precond: str = "near"  # the preconditioner (PRECONDITIONER's choices)
    coarse: int = 0  # the two-level preconditioner's coarse functions


# ---- the grid

@dataclass
class _Grid:
    g: float
    x0: float
    y0: float
    nx: int
    ny: int
    names: tuple[str, ...]  # grid layers: W's layers in stack order, then "body" where wspec.body is set
    t: np.ndarray  # (L,) each grid layer's copper thickness
    z: np.ndarray  # (L,) its mid-plane's height (m, up)
    lab: np.ndarray  # (L, nx, ny): index into nets of the cell's copper, -1 none (the body's cells: 0)
    nets: tuple[str, ...]
    geoms: dict  # (layer, net) -> its copper (geometry.copper of the window Board), where it has any
    s: np.ndarray | None  # (nx, ny): the cell centres' distance along the body's axis from its plus end
    length: float  # the body's length

    @property
    def nl(self) -> int:
        return len(self.names)

    def xy(self) -> tuple[np.ndarray, np.ndarray]:
        xc = self.x0 + (np.arange(self.nx) + 0.5) * self.g
        yc = self.y0 + (np.arange(self.ny) + 0.5) * self.g
        return np.meshgrid(xc, yc, indexing="ij")


def _cells_in(geom, grid: _Grid, X: np.ndarray, Y: np.ndarray) -> np.ndarray:
    """(nx, ny) bool: the cells whose centres lie in geom (shapely.contains_xy), tested within geom's bounds."""
    out = np.zeros((grid.nx, grid.ny), dtype=bool)
    if geom.is_empty:
        return out
    bx0, by0, bx1, by1 = geom.bounds
    g = grid.g
    i0, i1 = max(0, math.floor((bx0 - grid.x0) / g - 0.5)), min(grid.nx, math.ceil((bx1 - grid.x0) / g + 0.5))
    j0, j1 = max(0, math.floor((by0 - grid.y0) / g - 0.5)), min(grid.ny, math.ceil((by1 - grid.y0) / g + 0.5))
    if i0 >= i1 or j0 >= j1:
        return out
    shapely.prepare(geom)
    out[i0:i1, j0:j1] = shapely.contains_xy(geom, X[i0:i1, j0:j1], Y[i0:i1, j0:j1])
    return out


def _layer_copper(wboard: Board, wspec: WindowSpec) -> dict:
    return {(n, net): c for n in wspec.layers for net in wboard.nets if not (c := copper(wboard, n, net)).is_empty}


def _body_strip(wspec: WindowSpec):
    """The body's strip (§5): from pad centre to pad centre, its width across."""
    a, b, w = wspec.body
    return LineString([a, b]).buffer(w / 2, cap_style="flat")


def _grid(wboard: Board, wspec: WindowSpec, g: float, geoms: dict | None = None) -> _Grid:
    """The window's grid at pitch g: over W's bbox, the cell centres at x0 + (i + 1/2) g; a cell is copper of a net
    where its centre lies in that net's copper (§6); the body (wspec.body) on a grid layer of its own, as thick as
    the mounting copper, on the mounting copper's outer face (§5)."""
    if wspec.mount not in (wspec.layers[0], wspec.layers[-1]):
        raise ValueError(f"field solve: the mounting layer {wspec.mount} is not an end of the window's layers "
                         f"{wspec.layers}")
    geoms = _layer_copper(wboard, wspec) if geoms is None else geoms
    x0, y0, x1, y1 = wspec.bbox
    nx = max(1, math.ceil((x1 - x0) / g - 1e-9))
    ny = max(1, math.ceil((y1 - y0) / g - 1e-9))
    st = wboard.stackup
    names = tuple(wspec.layers) + (("body",) if wspec.body is not None else ())
    t = [st.layer(n).thickness for n in wspec.layers]
    z = [-st.z_mid(n) for n in wspec.layers]
    nets = tuple(wboard.nets)
    lab = np.full((len(names), nx, ny), -1, dtype=np.int8)
    grid = _Grid(g, x0, y0, nx, ny, names, np.array([]), np.array([]), lab, nets, geoms, None, 0.0)
    X, Y = grid.xy()
    for k, n in enumerate(wspec.layers):
        for m, net in enumerate(nets):
            if (n, net) not in geoms:
                continue
            inside = _cells_in(geoms[(n, net)], grid, X, Y)
            if (inside & (lab[k] >= 0)).any():
                raise ValueError(f"field solve: the copper of two nets overlaps on {n}")
            lab[k][inside] = m
    if wspec.body is not None:
        k = wspec.layers.index(wspec.mount)
        tm = t[k]
        t.append(tm)
        z.append(z[k] + tm if k == 0 else z[k] - tm)
        lab[-1][_cells_in(_body_strip(wspec), grid, X, Y)] = 0
        (ax, ay), (bx, by), _ = wspec.body
        grid.length = math.hypot(bx - ax, by - ay)
        grid.s = ((X - ax) * (bx - ax) + (Y - ay) * (by - ay)) / grid.length
    grid.t, grid.z = np.array(t), np.array(z)
    return grid


def cells(wboard: Board, wspec: WindowSpec, g: float) -> int:
    """The window's copper cells at pitch g over all its grid layers (the body's included): the solve's size."""
    return int(np.count_nonzero(_grid(wboard, wspec, g).lab >= 0))


# ---- the pitch

def _topology(geom) -> tuple[int, int]:
    """(polygons, holes) of a geometry."""
    parts = [p for p in getattr(geom, "geoms", [geom]) if not p.is_empty and p.geom_type == "Polygon"]
    return len(parts), sum(len(p.interiors) for p in parts)


def _resolves(geoms: list, bbox, r: float) -> bool:
    """Whether every copper feature and gap of the window is at least 2 r wide: eroding each (layer, net)'s copper
    by r keeps its polygons and holes (the copper joined to a frame round W first, so that W's edge cuts no
    feature), and dilating it, and each layer's copper of every net together, by r keeps theirs."""
    x0, y0, x1, y1 = bbox
    m = 4 * r
    frame = shapely.box(x0 - m, y0 - m, x1 + m, y1 + m).difference(shapely.box(x0, y0, x1, y1))
    for layer in geoms:
        for geom in layer:
            k = shapely.union(geom, frame)
            if _topology(k) != _topology(k.buffer(-r, join_style="mitre")):
                return False
            if _topology(geom) != _topology(geom.buffer(r)):
                return False
        if len(layer) > 1:
            both = shapely.union_all(layer)
            if _topology(both) != _topology(both.buffer(r)):
                return False
    return True


def grid_pitch(wboard: Board, wspec: WindowSpec) -> float | None:
    """The largest of G_STEPS at most half the smallest copper feature or gap in W (§6): a relief gap, a clearance,
    a spoke, the body's width; None where G_MIN_M is not (the port is out of envelope). A feature or gap narrower
    than 2 g is one that a morphological opening or closing by g changes the topology of (_resolves: the test that
    stands for "half the smallest feature": a spoke cut, a gap closed, an island lost)."""
    geoms = _layer_copper(wboard, wspec)
    layers = [[geoms[(n, net)] for net in wboard.nets if (n, net) in geoms] for n in wspec.layers]
    if wspec.body is not None:
        layers.append([_body_strip(wspec)])
    for g in G_STEPS:
        if _resolves(layers, wspec.bbox, g * (1 - 1e-6)):
            return g
    return None


# ---- the network: links, strips, contacts and the port

@dataclass
class _Strips:
    """The barrels' strips (make_cases._barrel): vertical bars at xy from z_lo to z_hi, w wide along their tangent
    (angle a: the tangent is (-sin a, cos a)) and PLATING_M thick, each end tied to a cell (flat (layer, i, j)
    index); seg: the barrel segment each belongs to."""
    x: np.ndarray
    y: np.ndarray
    a: np.ndarray
    w: np.ndarray
    z_lo: np.ndarray
    z_hi: np.ndarray
    top: np.ndarray
    bot: np.ndarray
    seg: np.ndarray

    @property
    def n(self) -> int:
        return self.x.size


def _nearest(grid: _Grid, k: int, net: int, x: float, y: float, what: str) -> int:
    """The flat index of the cell of net on grid layer k nearest (x, y), within TIE_REACH pitches (make_cases' tie);
    ValueError past it."""
    g = grid.g
    ci, cj = (x - grid.x0) / g - 0.5, (y - grid.y0) / g - 0.5
    r = math.ceil(TIE_REACH) + 1
    i0, i1 = max(0, math.floor(ci) - r), min(grid.nx, math.floor(ci) + r + 2)
    j0, j1 = max(0, math.floor(cj) - r), min(grid.ny, math.floor(cj) + r + 2)
    if i0 < i1 and j0 < j1:
        ii, jj = np.meshgrid(np.arange(i0, i1), np.arange(j0, j1), indexing="ij")
        ok = grid.lab[k, i0:i1, j0:j1] == net
        if ok.any():
            d = np.hypot(ii - ci, jj - cj)
            d[~ok] = np.inf
            m = np.unravel_index(np.argmin(d), d.shape)
            if d[m] * g <= TIE_REACH * g * (1 + 1e-9):
                return int((k * grid.nx + ii[m]) * grid.ny + jj[m])
    raise ValueError(f"field solve: {what} has no copper cell within {TIE_REACH:g} pitches on {grid.names[k]}")


def _barrels(wboard: Board, wspec: WindowSpec, grid: _Grid) -> _Strips:
    """The window's barrels as strips (R2.6, make_cases._window_deck): each via and plated hole of the window Board
    between the layers of its span (clamped to W's) where its net's copper meets the disc of radius drill / 2 +
    PLATING_M about it, one barrel segment between each two of those; each short (wspec.shorts) between its cavity's
    two plates, on each the net whose copper covers its centre. NSTRIP strips on the radius drill / 2 + PLATING_M / 2,
    each end tied at its own place to the nearest cell of its copper (_nearest)."""
    st = wboard.stackup
    order = list(wspec.layers)
    lo, hi = st.index(order[0]), st.index(order[-1])
    k_of = {n: k for k, n in enumerate(order)}
    net_of = {net: m for m, net in enumerate(grid.nets)}
    segs: list[tuple[float, float, float, str, str, int, int, str]] = []

    def span(a: str, b: str) -> list[str]:
        i, j = sorted((st.index(a), st.index(b)))
        i, j = max(i, lo), min(j, hi)
        return [st.copper[q].name for q in range(i, j + 1)] if i < j else []

    holes = [(v.net, v.center, v.drill, span(*v.layers), "via") for v in wboard.vias]
    holes += [(q.net, q.center, q.drill, span(q.layers[0], q.layers[-1]), f"{q.ref}:{q.number}")
              for q in wboard.pads if q.drill > 0]
    for net, (x, y), drill, layers, what in holes:
        if net not in net_of or not layers:
            continue
        disc = Point(x, y).buffer(drill / 2 + PLATING_M, quad_segs=16)
        tie = [n for n in layers if (n, net) in grid.geoms and grid.geoms[(n, net)].intersects(disc)]
        for a, b in itertools.pairwise(tie):
            segs.append((x, y, drill / 2 + PLATING_M / 2, a, b, net_of[net], net_of[net], f"{net} {what}"))
    cav = {c.index: c for c in wspec.cavities}
    for n, sh in enumerate(wspec.shorts):
        c = cav[sh.cavity]
        on = []
        for layer in (c.upper, c.lower):
            hit = [m for m, net in enumerate(grid.nets) if (layer, net) in grid.geoms
                   and grid.geoms[(layer, net)].covers(Point(sh.xy))]
            if len(hit) != 1:
                raise ValueError(f"field solve: short {n} at {sh.xy} meets {len(hit)} plates on {layer}")
            on.append(hit[0])
        segs.append((sh.xy[0], sh.xy[1], sh.r - PLATING_M / 2, c.upper, c.lower, on[0], on[1], f"short {n}"))
    cols: dict[str, list] = {k: [] for k in ("x", "y", "a", "w", "z_lo", "z_hi", "top", "bot", "seg")}
    for s, (x, y, r_mid, a, b, na, nb, what) in enumerate(segs):
        ka, kb = sorted((k_of[a], k_of[b]))
        if ka == k_of[b]:
            na, nb = nb, na
        w = 2 * r_mid * math.sin(math.pi / NSTRIP)
        for k in range(NSTRIP):
            ang = 2 * math.pi * (k + 0.5) / NSTRIP
            xs, ys = x + r_mid * math.cos(ang), y + r_mid * math.sin(ang)
            cols["x"].append(xs)
            cols["y"].append(ys)
            cols["a"].append(ang)
            cols["w"].append(w)
            cols["z_hi"].append(grid.z[ka])
            cols["z_lo"].append(grid.z[kb])
            cols["top"].append(_nearest(grid, ka, na, xs, ys, f"{what} strip {k}"))
            cols["bot"].append(_nearest(grid, kb, nb, xs, ys, f"{what} strip {k}"))
            cols["seg"].append(s)
    return _Strips(**{k: np.array(v, dtype=np.int64 if k in ("top", "bot", "seg") else float)
                      for k, v in cols.items()})


@dataclass
class _Net:
    """The network: each branch from node tail to node head. Branches: the x-links' filaments (3 per link, link n's
    filament f at 3 n + f), then the y-links', then the strips, then the port (last)."""
    lx: np.ndarray  # (L, nx, ny) bool: an x-link from the cell to the next along x
    ly: np.ndarray
    ix: np.ndarray  # flat (layer, i, j) of each x-link's first cell
    iy: np.ndarray
    strips: _Strips
    node: np.ndarray  # flat cell -> node, -1 off copper
    tail: np.ndarray
    head: np.ndarray
    n_nodes: int

    @property
    def n_branches(self) -> int:
        return self.tail.size


def _merge(n: int, groups: list[np.ndarray]) -> tuple[np.ndarray, int]:
    """Labels of n items after merging each group into one (connected components)."""
    a = [gr[:1].repeat(gr.size - 1) for gr in groups if gr.size > 1]
    b = [gr[1:] for gr in groups if gr.size > 1]
    if a:
        a, b = np.concatenate(a), np.concatenate(b)
    else:
        a = b = np.zeros(0, dtype=np.int64)
    m = sp.coo_matrix((np.ones(a.size), (a, b)), shape=(n, n))
    k, lab = csgraph.connected_components(m, directed=False)
    return lab, k


def _network(wboard: Board, wspec: WindowSpec, grid: _Grid) -> _Net:
    """The links of each net's adjacent cells (§6), the strips (_barrels), the contacts and the port: every pad an
    equipotential contact on each of its layers (its cells of its net, one node: make_cases' contacts); the port's
    plus pads on the mounting layer one node, its minus pads another; the port between them, or, with a body,
    across the body's cut at its middle (its links across the cut removed, the cells within g of the cut on each side
    one node), the body's ends (its cells within g of each) joined to the plus and the minus node."""
    L, nx, ny = grid.lab.shape
    lab = grid.lab
    lx = np.zeros((L, nx, ny), dtype=bool)
    ly = np.zeros((L, nx, ny), dtype=bool)
    lx[:, :-1, :] = (lab[:, :-1, :] >= 0) & (lab[:, :-1, :] == lab[:, 1:, :])
    ly[:, :, :-1] = (lab[:, :, :-1] >= 0) & (lab[:, :, :-1] == lab[:, :, 1:])
    flat = lambda k, mask: (k * nx * ny + np.flatnonzero(mask)).astype(np.int64)
    g = grid.g
    groups: list[np.ndarray] = []
    X, Y = grid.xy()
    pad_cells: dict[tuple[str, str], list[np.ndarray]] = {}
    k_of = {n: k for k, n in enumerate(wspec.layers)}
    for q in wboard.pads:
        if q.net not in grid.nets:
            continue
        m = grid.nets.index(q.net)
        poly = pad_polygon(q)
        for n in q.layers:
            if n not in k_of:
                continue
            k = k_of[n]
            c = flat(k, _cells_in(poly, grid, X, Y) & (lab[k] == m))
            if c.size:
                groups.append(c)
                pad_cells.setdefault((f"{q.ref}:{q.number}", n), []).append(c)
    ends = []
    for side, keys in (("plus", wspec.plus), ("minus", wspec.minus)):
        cs = [c for key in keys for c in pad_cells.get((key, wspec.mount), [])]
        missing = [key for key in keys if (key, wspec.mount) not in pad_cells]
        if missing or not keys:
            raise ValueError(f"field solve: the port's {side} pads {missing or list(keys)} hold no copper cell on "
                             f"{wspec.mount}")
        cs = np.concatenate(cs)
        groups.append(cs)
        ends.append(cs)
    port = [ends[0][0], ends[1][0]]
    if wspec.body is not None:
        kb = L - 1
        on = lab[kb] >= 0
        s, half = grid.s, grid.length / 2
        side = s < half
        lx[kb, :-1, :] &= side[:-1, :] == side[1:, :]
        ly[kb, :, :-1] &= side[:, :-1] == side[:, 1:]
        parts = {"plus end": on & (s < g), "minus end": on & (s > grid.length - g),
                 "plus cut": on & side & (s > half - g), "minus cut": on & ~side & (s < half + g)}
        for what, mask in parts.items():
            if not mask.any():
                raise ValueError(f"field solve: the body's {what} holds no cell at pitch {g:g}")
        pe, me = flat(kb, parts["plus end"]), flat(kb, parts["minus end"])
        groups += [np.concatenate([pe, ends[0][:1]]), np.concatenate([me, ends[1][:1]])]
        pc, mc = flat(kb, parts["plus cut"]), flat(kb, parts["minus cut"])
        groups += [pc, mc]
        port = [pc[0], mc[0]]
    on = lab.ravel() >= 0
    cell = np.full(on.size, -1, dtype=np.int64)
    cell[on] = np.arange(np.count_nonzero(on))
    labels, n_nodes = _merge(int(np.count_nonzero(on)), [cell[gr] for gr in groups])
    node = np.full(on.size, -1, dtype=np.int64)
    node[on] = labels
    strips = _barrels(wboard, wspec, grid)
    ix, iy = np.flatnonzero(lx), np.flatnonzero(ly)
    tails = [np.repeat(node[ix], 3), np.repeat(node[iy], 3), node[strips.top], [node[port[0]]]]
    heads = [np.repeat(node[ix + ny], 3), np.repeat(node[iy + 1], 3), node[strips.bot], [node[port[1]]]]
    tail = np.concatenate(tails).astype(np.int64)
    head = np.concatenate(heads).astype(np.int64)
    return _Net(lx, ly, ix, iy, strips, node, tail, head, n_nodes)


# ---- the partial inductances: the grid's (FFT) and the strips' (dense)

def _planes(grid: _Grid) -> tuple[np.ndarray, np.ndarray]:
    """(heights, thicknesses) of the filament planes, plane 3 k + f the filament f of grid layer k (filament_split)."""
    z, t = [], []
    for k in range(grid.nl):
        dz, dt = filament_split(grid.t[k])
        z.append(grid.z[k] + dz)
        t.append(dt)
    return np.concatenate(z), np.concatenate(t)


def _kinds(fz: np.ndarray, ft: np.ndarray, g: float) -> tuple[np.ndarray, list[tuple[float, float, float]]]:
    """The kernel of each plane pair by kind (kernel_table's: the two thicknesses unordered, |dz|; heights within
    1e-12 g one): (kind of each pair (F, F), the kinds (t_lo, t_hi, dz))."""
    nf = fz.size
    kinds: list[tuple[float, float, float]] = []
    kmap = np.empty((nf, nf), dtype=np.int64)
    for a in range(nf):
        for b in range(a, nf):
            t_lo, t_hi = sorted((float(ft[a]), float(ft[b])))
            dz = abs(float(fz[b] - fz[a]))
            for n, (u, v, d) in enumerate(kinds):
                if u == t_lo and v == t_hi and abs(d - dz) <= 1e-12 * g:
                    break
            else:
                n = len(kinds)
                kinds.append((t_lo, t_hi, dz))
            kmap[a, b] = kmap[b, a] = n
    return kmap, kinds


class _GridField:
    """The operator i -> L i of the grid's horizontal filaments, x-bars and y-bars apart (orthogonal bars couple by
    zero): Convolver's FFT convolution, with one real spectrum per kind of plane pair (_kinds), shared by every pair
    of that kind, and no dense table (each kind's quadrant laid on the FFT grid as it is taken). The kernels are
    kernel_table's: bar_mutual within K_NEAR cells, filament_mutual beyond (the y-bars' the x-bars' turned a
    quarter, kernel_table's recipe). The planes are the last axis (bins-major): each frequency bin's F x F real
    spectrum matrix applied to the bin's F complex values by one batched matrix product per block of bins."""

    _CHUNK = 4096  # bins per batched product

    def __init__(self, grid: _Grid):
        g, nx, ny = grid.g, grid.nx, grid.ny
        fz, ft = _planes(grid)
        self.nf = fz.size
        self.shape = (nx, ny)
        self._fs = _fft_shape(nx, ny)
        self._nb = self._fs[0] * (self._fs[1] // 2 + 1)
        _check_memory(_field_bytes(self.nf, self._fs), "the grid's FFT operator")
        self.kmap, kinds = _kinds(fz, ft, g)
        self._kflat = self.kmap.ravel()
        kn = min(K_NEAR, max(nx, ny))
        near_a, near_c = np.meshgrid(np.arange(kn) * g, np.arange(kn) * g, indexing="ij")
        self.l0 = np.empty(len(kinds))
        hx = np.empty((self._nb, len(kinds)))
        hy = np.empty_like(hx)
        for n, (t_lo, t_hi, dz) in enumerate(kinds):
            near = _bar(g, g, t_lo, g, t_hi, near_a, near_c, dz)  # (along the bar, across it)
            self.l0[n] = near[0, 0]
            hx[:, n] = self._spectrum(self._quadrant(g, nx, ny, dz, near)).ravel()
            hy[:, n] = self._spectrum(self._quadrant(g, ny, nx, dz, near).T).ravel()
        self._h = (hx, hy)

    @staticmethod
    def _quadrant(g: float, n_along: int, n_across: int, dz: float, near: np.ndarray) -> np.ndarray:
        q = _MU_4PI * _neumann(g, np.arange(n_along)[:, None] * g, np.hypot(np.arange(n_across)[None, :] * g, dz))
        ma, mc = min(n_along, K_NEAR), min(n_across, K_NEAR)
        q[:ma, :mc] = near[:ma, :mc]
        return q

    def _spectrum(self, q: np.ndarray) -> np.ndarray:
        """The real spectrum of the even kernel of quadrant q (nx, ny), offsets laid mod the FFT lengths."""
        nx, ny = q.shape
        p = np.zeros(self._fs)
        p[:nx, :ny] = q
        p[self._fs[0] - nx + 1:, :ny] = q[:0:-1, :]
        p[:, self._fs[1] - ny + 1:] = p[:, ny - 1:0:-1]
        return sfft.rfft2(p, workers=_fft_workers()).real

    def spectrum_matrix(self, d: int) -> np.ndarray:
        """(bins, F, F): each bin's real spectrum matrix of the plane pairs (tests and the preconditioner)."""
        return self._h[d][:, self.kmap]

    def parts(self) -> np.ndarray:
        """A zero (F, 2, nx, fs_y) real array: apply_parts' input, the planes' real and imaginary parts padded along y
        to the FFT grid."""
        return np.zeros((self.nf, 2, self.shape[0], self._fs[1]))

    def apply(self, d: int, i: np.ndarray) -> np.ndarray:
        """L i for the bars along direction d (0 x, 1 y), i complex (F, nx, ny) (apply_parts)."""
        ny = self.shape[1]
        parts = self.parts()
        parts[:, 0, :, :ny], parts[:, 1, :, :ny] = i.real, i.imag
        y = self.apply_parts(d, parts)
        return y[:, 0] + 1j * y[:, 1]

    def apply_parts(self, d: int, parts: np.ndarray) -> np.ndarray:
        """L i for the bars along direction d (0 x, 1 y), of i's real and imaginary parts (parts: as self.parts()),
        as (F, 2, nx, ny): each part transformed as a real plane (_rfft2_pruned, FFT_WORKERS workers); in each bin,
        the F x F real spectrum matrix times the bin's (F, 4) real values (the two parts' spectra, real and
        imaginary), bins-major, the matrices taken from the kinds' spectra a block of bins at a time (np.take: a
        2-D fancy index there took 17 ms a direction on the p4 window, np.take 4.6); back by _irfft2_pruned."""
        nx, ny = self.shape
        nf, fs, w = self.nf, self._fs, _fft_workers()
        spec = _rfft2_pruned(parts, fs, w)  # (F, 2, b0, b1)
        sv = np.ascontiguousarray(spec.transpose(2, 3, 0, 1)).view(np.float64).reshape(self._nb, nf, 4)
        del spec
        out = np.empty_like(sv)
        h = self._h[d]
        for c in range(0, self._nb, self._CHUNK):
            sl = slice(c, c + self._CHUNK)
            np.matmul(h[sl].take(self._kflat, axis=1).reshape(-1, nf, nf), sv[sl], out=out[sl])
        del sv
        back = out.view(complex).reshape((fs[0], fs[1] // 2 + 1, nf, 2)).transpose(2, 3, 0, 1)
        return _irfft2_pruned(back, fs, (nx, ny), w)


def _parallel(a1, b1, a2, b2, rho) -> np.ndarray:
    """The Neumann double line integral of 1/R over two parallel filaments on [a1, b1] and [a2, b2] along their
    direction, rho apart across it (Grover, ch. 7, unequal and offset filaments): the sum of +-F(u), F(u) = u
    asinh(u / rho) - sqrt(u^2 + rho^2), over u = b2 - a1, b2 - b1, a2 - a1, a2 - b1, taken as |u| ln(|u| + R) - R
    less ln(rho) times the sum of +-|u| (which is 0 for filaments apart along one line, so rho = 0 is finite there)."""
    rho = np.asarray(rho, dtype=float)
    us = (b2 - a1, b2 - b1, a2 - a1, a2 - b1)
    sg = (1.0, -1.0, -1.0, 1.0)
    s = np.zeros(np.broadcast(*us, rho).shape)
    c = np.zeros_like(s)
    for u, k in zip(us, sg):
        au = np.abs(u)
        r = np.hypot(u, rho)
        s = s + k * (xlogy(au, au + r) - r)
        c = c + k * au
    tiny = np.abs(c) <= 1e-12 * (np.abs(b1 - a1) + np.abs(b2 - a2))
    return s - np.where(tiny, 0.0, c * np.log(np.where(tiny, 1.0, rho)))


def _xs_rule(w: float, t: float, nw: int, nt: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Gauss-Legendre nodes (u along the width, v along the thickness) and weights (summing to 1) over a w x t
    cross-section."""
    xu, wu = roots_legendre(nw)
    xv, wv = roots_legendre(nt)
    u, v = np.meshgrid(xu * w / 2, xv * t / 2, indexing="ij")
    return u.ravel(), v.ravel(), (np.outer(wu, wv) / 4).ravel()


def _strip_l(s: _Strips) -> np.ndarray:
    """The strips' partial inductances (H), (n, n): each a vertical bar (make_cases._barrel's strip: w wide along its
    tangent, PLATING_M thick radially). Self terms bar_self; a pair the Neumann integral of _parallel over both
    cross-sections, by Gauss-Legendre (8 x 2 nodes a strip for strips closer than _STRIP_NEAR strip sizes, a barrel's
    own, 3 x 1 to _STRIP_FAR, their centre lines beyond)."""
    n = s.n
    out = np.empty((n, n))
    if n == 0:
        return out
    size = max(float(s.w.max()), PLATING_M)
    d = np.hypot(s.x[:, None] - s.x[None, :], s.y[:, None] - s.y[None, :])
    iu, ju = np.triu_indices(n, 1)
    dd = d[iu, ju]
    rules = ((dd < _STRIP_NEAR * size, 8, 2), ((dd >= _STRIP_NEAR * size) & (dd < _STRIP_FAR * size), 3, 1),
             (dd >= _STRIP_FAR * size, 1, 1))
    for sel, nw, nt in rules:
        if not sel.any():
            continue
        i, j = iu[sel], ju[sel]
        pts = []
        for k in (i, j):
            u, v, wt = _xs_rule(1.0, 1.0, nw, nt)
            ca, sa = np.cos(s.a[k])[:, None], np.sin(s.a[k])[:, None]
            uu, vv = u[None, :] * s.w[k][:, None], v[None, :] * PLATING_M
            pts.append((s.x[k][:, None] - uu * sa + vv * ca, s.y[k][:, None] + uu * ca + vv * sa, wt))
        (xi, yi, wi), (xj, yj, wj) = pts
        rho = np.hypot(xi[:, :, None] - xj[:, None, :], yi[:, :, None] - yj[:, None, :])
        val = _parallel(s.z_lo[i][:, None, None], s.z_hi[i][:, None, None], s.z_lo[j][:, None, None],
                        s.z_hi[j][:, None, None], rho)
        m = _MU_4PI * np.einsum("pab,a,b->p", val, wi, wj)
        out[i, j] = m
        out[j, i] = m
    for k in range(n):
        out[k, k] = bar_self(float(s.z_hi[k] - s.z_lo[k]), float(s.w[k]), PLATING_M)
    return out


# ---- the loop basis

class _Loops:
    """A tree-cotree loop basis of the network (FastHenry's mesh analysis): a spanning forest by breadth-first search
    (scipy.sparse.csgraph, one tree per connected part, the port's branch never in it), each cotree branch (the port's
    among them) closing one loop through the tree. M (branches x loops) is never formed: with the nodes in
    breadth-first order and U = I - A, A[parent, child] = 1, the tree's currents are T = U^-1 (the cotree currents'
    outflow at each node), each tree branch carrying its child's T (with the sign s of its direction from parent to
    child); M^T w = w[cotree] + A_c^T lam, lam = U^-T (s w[tree]) (each node's sum of s w down the tree from its
    root), A_c the cotree branches' incidence. U is triangular, factored by splu in its natural order (no fill)."""

    def __init__(self, net: _Net):
        nb, nn = net.n_branches, net.n_nodes
        tail, head = net.tail, net.head
        nl = 3 * (net.ix.size + net.iy.size)
        cand = np.concatenate([np.arange(1, nl, 3), nl + np.arange(net.strips.n)])
        cand = cand[tail[cand] != head[cand]]
        lo, hi = np.minimum(tail[cand], head[cand]), np.maximum(tail[cand], head[cand])
        key, first = np.unique(lo * nn + hi, return_index=True)
        cand, lo, hi = cand[first], lo[first], hi[first]
        graph = sp.coo_matrix((np.ones(cand.size), (lo, hi)), shape=(nn, nn)).tocsr()
        _, comp = csgraph.connected_components(graph, directed=False)
        if comp[tail[-1]] != comp[head[-1]]:
            raise ValueError("field solve: the port's plus and minus terminals are not joined through the window's "
                             "copper, barrels and shorts (an open circuit)")
        roots = np.unique(comp, return_index=True)[1]
        rows = np.concatenate([lo, np.full(roots.size, nn)])
        cols = np.concatenate([hi, roots])
        g2 = sp.coo_matrix((np.ones(rows.size), (rows, cols)), shape=(nn + 1, nn + 1)).tocsr()
        order, pred = csgraph.breadth_first_order(g2, nn, directed=False, return_predecessors=True)
        order, pred = order[1:].astype(np.int64), pred.astype(np.int64)  # csgraph's int32 would overflow p * nn
        pos = np.empty(nn, dtype=np.int64)
        pos[order] = np.arange(nn)
        par = pred[order]  # each node's parent (in BFS order), nn for a root
        child = par != nn
        p, c = par[child], order[child]
        e = np.searchsorted(key, np.minimum(p, c) * nn + np.maximum(p, c))
        tb = cand[e]  # tree branch of each non-root node, in BFS order
        self.sign = np.where(tail[tb] == p, 1.0, -1.0)
        self.tree = tb
        self.child_pos = pos[c]
        in_tree = np.zeros(nb, dtype=bool)
        in_tree[tb] = True
        self.cot = np.flatnonzero(~in_tree)
        self.n = self.cot.size
        self.nb, self.nn = nb, nn
        self.pos = pos
        self.roots = pos[roots]
        u = sp.identity(nn, format="csc") - sp.csc_matrix((np.ones(p.size), (pos[p], pos[c])), shape=(nn, nn))
        self._u = splu(u, permc_spec="NATURAL", diag_pivot_thresh=0.0, options={"SymmetricMode": True})
        ct = self.cot
        self.a_cot = sp.csr_matrix((np.concatenate([np.ones(ct.size), -np.ones(ct.size)]),
                                    (np.concatenate([pos[tail[ct]], pos[head[ct]]]),
                                     np.concatenate([np.arange(ct.size)] * 2))), shape=(nn, ct.size))
        self.a_cot_t = self.a_cot.T.tocsr()

    def _solve(self, b: np.ndarray, trans: str) -> np.ndarray:
        x = self._u.solve(np.column_stack([b.real, b.imag]), trans=trans)
        return x[:, 0] + 1j * x[:, 1]

    def currents(self, j: np.ndarray) -> np.ndarray:
        """M j: the branch currents of loop currents j."""
        x = np.zeros(self.nb, dtype=complex)
        x[self.cot] = j
        t = self._solve(self.a_cot @ j, "N")
        x[self.tree] = self.sign * t[self.child_pos]
        return x

    def project(self, w: np.ndarray) -> np.ndarray:
        """M^T w: the loop sums of branch voltages w."""
        b = np.zeros(self.nn, dtype=complex)
        b[self.child_pos] = self.sign * w[self.tree]
        lam = self._solve(b, "T")
        return w[self.cot] + self.a_cot_t @ lam


# ---- the system, its preconditioner and the iterative solve

class _System:
    """(M^T (R + j omega L) M) J = M^T v of the window (§6): the branch impedances (R + j omega L: the grid's by the
    FFT operator, the strips' dense, the port's 0) and the loop basis."""

    def __init__(self, grid: _Grid, net: _Net, omega: float):
        self.grid, self.net, self.omega = grid, net, omega
        self.field = _GridField(grid)
        self.loops = _Loops(net)
        _, nx, ny = grid.lab.shape
        _, ft = _planes(grid)
        self.r_plane = 1.0 / (SIGMA_CU * ft)  # a g-long, g-wide filament: g / (sigma g t_f)
        self.nlx, self.nly = net.ix.size, net.iy.size
        self._at = [(net.ix // (nx * ny), net.ix % (nx * ny)), (net.iy // (nx * ny), net.iy % (nx * ny))]
        self._ij = [np.divmod(c, ny) for _, c in self._at]
        s = net.strips
        self.r_strip = (s.z_hi - s.z_lo) / (SIGMA_CU * s.w * PLATING_M)
        self.l_strip = _strip_l(s)

    def _slices(self) -> list[slice]:
        a, b = 3 * self.nlx, 3 * (self.nlx + self.nly)
        return [slice(0, a), slice(a, b), slice(b, b + self.net.strips.n)]

    def voltages(self, x: np.ndarray) -> np.ndarray:
        """Z x: the branch voltages of branch currents x."""
        L, nx, ny = self.grid.lab.shape
        w = np.zeros_like(x)
        sx, sy, ss = self._slices()
        r = self.r_plane.reshape(L, 3)
        for d, sl in enumerate((sx, sy)):
            k = self._at[d][0]
            ci, cj = self._ij[d]
            parts = self.field.parts().reshape(L, 3, 2, nx, -1)
            xd = x[sl].reshape(-1, 3)
            parts[k, :, 0, ci, cj] = xd.real
            parts[k, :, 1, ci, cj] = xd.imag
            v = self.field.apply_parts(d, parts.reshape(3 * L, 2, nx, -1)).reshape(L, 3, 2, nx, ny)
            vk = v[k, :, :, ci, cj]  # (links, 3, 2)
            w[sl] = (1j * self.omega * (vk[:, :, 0] + 1j * vk[:, :, 1]) + r[k] * xd).ravel()
        w[ss] = self.r_strip * x[ss] + 1j * self.omega * (self.l_strip @ x[ss])
        return w

    def matvec(self, x: np.ndarray) -> np.ndarray:
        """M^T Z x for the branch currents x = M J of loop currents J."""
        return self.loops.project(self.voltages(x))


def _near(sysm: _System, blocks: bool = False) -> tuple[sp.csr_matrix, sp.csr_matrix | None]:
    """(Z~^-1, Z~ where blocks, else None) over every branch but the port's: Z~ keeps of Z, for the grid, each column
    of links (the links of every grid layer at one cell and direction: their filaments' R + j omega L at zero offset,
    the layers' coupling through one another and the filaments' own), and for the strips each barrel segment's
    NSTRIP strips; block diagonal."""
    grid, net, om = sysm.grid, sysm.net, sysm.omega
    L, nx, ny = grid.lab.shape
    l0 = sysm.field.l0[sysm.field.kmap]  # (F, F) zero-offset partial inductances
    rows, cols, inv, vals = [], [], [], []
    off = 0
    for mask, idx in ((net.lx, net.ix), (net.ly, net.iy)):
        link = np.full(L * nx * ny, -1, dtype=np.int64)
        link[idx] = np.arange(idx.size)
        link = link.reshape(L, nx * ny)
        code = (mask.reshape(L, nx * ny) * (1 << np.arange(L))[:, None]).sum(axis=0)
        for c in np.unique(code[code > 0]):
            at = np.flatnonzero(code == c)
            lay = [k for k in range(L) if c >> k & 1]
            pl = np.array([3 * k + f for k in lay for f in range(3)])
            blk = np.diag(sysm.r_plane[pl]) + 1j * om * l0[np.ix_(pl, pl)]
            br = np.stack([off + 3 * link[k, at] + f for k in lay for f in range(3)], axis=1)  # (cols, slots)
            rows.append(np.repeat(br, br.shape[1], axis=1).ravel())
            cols.append(np.tile(br, (1, br.shape[1])).ravel())
            inv.append(np.broadcast_to(np.linalg.inv(blk).ravel(), (at.size, blk.size)).ravel())
            if blocks:
                vals.append(np.broadcast_to(blk.ravel(), (at.size, blk.size)).ravel())
        off += 3 * idx.size
    s = net.strips
    for seg in np.unique(s.seg):
        k = np.flatnonzero(s.seg == seg)
        blk = np.diag(sysm.r_strip[k]) + 1j * om * sysm.l_strip[np.ix_(k, k)]
        br = off + k
        rows.append(np.repeat(br, k.size))
        cols.append(np.tile(br, k.size))
        inv.append(np.linalg.inv(blk).ravel())
        if blocks:
            vals.append(blk.ravel())
    nz = net.n_branches - 1
    rows, cols = np.concatenate(rows), np.concatenate(cols)
    zinv = sp.csr_matrix((np.concatenate(inv), (rows, cols)), shape=(nz, nz))
    z = sp.csr_matrix((np.concatenate(vals), (rows, cols)), shape=(nz, nz)) if blocks else None
    return zinv, z


class _Precond:
    """The near-field block preconditioner P = (M^T Z~ M)^-1 (Z~: _near). It is applied in branch space as the
    saddle-point solve [Z~ A^T; A 0] [x; phi] = [E r; 0] (E r: r on the cotree branches; then x = M y and M^T Z~ M y =
    r, y = x on the cotree): Z~ is block diagonal, so the nodes' Schur complement S = A Z~^-1 A^T is sparse; the port's
    branch (impedance 0) a constraint row; one node of each connected part grounded; factored once (splu, K being
    complex symmetric: minimum degree on K^T + K, symmetric mode, a pivot off the diagonal only where the diagonal is
    below a tenth of its column. Measured: on the p4 window half COLAMD's fill, 3.1 M entries against 6.2 M, a solve
    13 ms against 22; on J_SOM240_1's 2.7 M against 5.8 M, 13 ms against 21, factored in 0.22 s against 0.42 (2.2 s
    without symmetric mode); the residual of a solve 8e-11 in each)."""

    def __init__(self, sysm: _System, blocks: bool = False):
        net, loops = sysm.net, sysm.loops
        nz = net.n_branches - 1
        self.zinv, self.z = _near(sysm, blocks)  # Z~ itself kept where blocks (the two-level's At_c)
        pos = loops.pos
        tail, head = pos[net.tail[:-1]], pos[net.head[:-1]]
        a = sp.csr_matrix((np.concatenate([np.ones(nz), -np.ones(nz)]),
                           (np.concatenate([tail, head]), np.concatenate([np.arange(nz)] * 2))), shape=(loops.nn, nz))
        self.a, self.at = a, a.T.tocsr()
        schur = (a @ self.zinv @ self.at).tocsc()
        keep = np.ones(loops.nn, dtype=bool)
        keep[loops.roots] = False
        self.keep = np.flatnonzero(keep)
        ap = np.zeros(loops.nn)
        ap[pos[net.tail[-1]]] += 1.0
        ap[pos[net.head[-1]]] -= 1.0
        apk = sp.csc_matrix(ap[self.keep][:, None])
        k = sp.bmat([[schur[self.keep][:, self.keep], -apk], [-apk.T, None]], format="csc")
        del schur
        self._lu = splu(k, permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.1, options={"SymmetricMode": True})
        self.loops = loops

    def apply(self, r: np.ndarray) -> np.ndarray:
        """The branch currents x = M P r of loop-space r (P r = x on the cotree)."""
        loops = self.loops
        s = np.zeros(loops.nb, dtype=complex)
        s[loops.cot] = r
        return self.apply_branches(s)

    def apply_branches(self, s: np.ndarray) -> np.ndarray:
        """apply(r) from s = E r, r on the cotree branches (0 on the tree)."""
        loops = self.loops
        u = self.zinv @ s[:-1]
        rhs = np.concatenate([(self.a @ u)[self.keep], [-s[-1]]])
        sol = self._lu.solve(rhs)
        phi = np.zeros(loops.nn, dtype=complex)
        phi[self.keep] = sol[:-1]
        x = np.empty(loops.nb, dtype=complex)
        x[:-1] = u - self.zinv @ (self.at @ phi)
        x[-1] = sol[-1]
        return x


# ---- the coarse space and the two-level preconditioner

_W_F = filament_split(1.0)[1]  # a link's current over its three filaments as its DC split (t/4, t/2, t/4 of t)


def _hats(n: int, k: int) -> sp.csr_matrix:
    """(n, m): the piecewise-linear hats of pitch k on points 0 .. n - 1 (hat a 1 at a k, 0 from (a +- 1) k), those
    with no support left out."""
    i = np.arange(n)
    q, f = np.divmod(i, k)
    w = f / k
    h = sp.csc_matrix((np.concatenate([1 - w, w]), (np.concatenate([i, i]), np.concatenate([q, q + 1]))),
                      shape=(n, (n - 1) // k + 2))
    h.eliminate_zeros()
    return h[:, np.flatnonzero(h.getnnz(axis=0))].tocsr()


def _curl(nx: int, ny: int) -> tuple[sp.csr_matrix, sp.csr_matrix]:
    """The link currents of a stream function psi on the plaquettes of an (nx, ny) cell grid (plaquette (i, j) the
    square of cells (i, j), (i + 1, j), (i, j + 1), (i + 1, j + 1)), (cells, plaquettes) each: the x-link from cell
    (i, j) carries psi(i, j) - psi(i, j - 1), the y-link from it psi(i - 1, j) - psi(i, j) (psi 0 off the
    plaquettes); each plaquette's own psi a loop round it, counter-clockwise, so any psi is divergence-free."""
    px, py = nx - 1, ny - 1
    pi, pj = np.divmod(np.arange(px * py), py)
    col = np.arange(px * py)
    ones = np.concatenate([np.ones(px * py), -np.ones(px * py)])
    dx = sp.csr_matrix((ones, (np.concatenate([pi * ny + pj, pi * ny + pj + 1]), np.concatenate([col, col]))),
                       shape=(nx * ny, px * py))
    dy = sp.csr_matrix((ones, (np.concatenate([(pi + 1) * ny + pj, pi * ny + pj]), np.concatenate([col, col]))),
                       shape=(nx * ny, px * py))
    return dx, dy


def _voids(lx: np.ndarray, ly: np.ndarray) -> tuple[np.ndarray, int]:
    """The plaquettes of one grid layer (lx, ly: its links, (nx, ny) each) by void: the plaquettes a missing link
    borders joined across it, those on the grid's edge to an outer one: (each plaquette's void, -1 for one whose
    four links are all there (present) and for those joined to the outer one; the voids' count)."""
    nx, ny = lx.shape
    px, py = nx - 1, ny - 1
    outer = px * py
    i, j = np.nonzero(~lx[:px, :])
    a = [np.where(j >= 1, i * py + j - 1, outer), np.where(j < py, i * py + j, outer)]
    i, j = np.nonzero(~ly[:, :py])
    b = [np.where(i >= 1, (i - 1) * py + j, outer), np.where(i < px, i * py + j, outer)]
    u, v = np.concatenate([a[0], b[0]]), np.concatenate([a[1], b[1]])
    absent = np.zeros(px * py + 1, dtype=bool)
    absent[u] = absent[v] = True
    m = sp.coo_matrix((np.ones(u.size), (u, v)), shape=(px * py + 1, px * py + 1))
    _, comp = csgraph.connected_components(m, directed=False)
    lab = np.where(absent & (comp != comp[outer]), comp, -1)[:outer]
    keys = np.unique(lab[lab >= 0])
    void = np.full(outer, -1, dtype=np.int64)
    void[lab >= 0] = np.searchsorted(keys, lab[lab >= 0])
    return void, int(keys.size)


def _coarse(sysm: _System, k: int) -> tuple[sp.csc_matrix, sp.csc_matrix, np.ndarray]:
    """The coarse space: link currents (CX (x-links, n), CY (y-links, n)) of n divergence-free functions, each on one
    grid layer (lay, (n,)), each link's current over its filaments as _W_F. Three kinds:
    - stream-function hats: on each layer, the bilinear hats of pitch k (cells) as stream functions (_curl) on the
      plaquettes whose four links are there, 0 elsewhere (so no current on a link that is not there);
    - holes: for each void of a layer (_voids) not joined to the grid's edge, the stream function 1 on it, falling
      as 1 - d / k with the distance d (plaquettes) from it over the present plaquettes, 0 on the other voids: the
      current round the hole that no hat holds;
    - pads: the links inside one node (a pad's cells, merged: each such link a loop of its own), on each layer and
      direction, currents 1, x - x_mean, y - y_mean over them, orthonormalised.
    The hats and holes carry nothing on links inside a node (those are the pads' functions). Functions with no
    current are left out."""
    grid, net = sysm.grid, sysm.net
    L, nx, ny = grid.lab.shape
    nxy = nx * ny
    nlx, nly = net.ix.size, net.iy.size
    mid = (3 * np.arange(nlx) + 1, 3 * (nlx + np.arange(nly)) + 1)
    own = [net.tail[m] == net.head[m] for m in mid]  # links inside one node
    lay_l = (net.ix // nxy, net.iy // nxy)
    cell_l = (net.ix % nxy, net.iy % nxy)
    cx, cy, lay = [], [], []
    if nx > 1 and ny > 1:
        dx, dy = _curl(nx, ny)
        px, py = nx - 1, ny - 1
        hat = sp.kron(_hats(px, k), _hats(py, k), format="csr")  # (plaquettes, hats)
        ii, jj = np.divmod(np.arange(px * py), py)
        for l in range(L):
            lx, ly = net.lx[l], net.ly[l]
            here = (lx[:-1, :-1] & lx[:-1, 1:] & ly[:-1, :-1] & ly[1:, :-1]).ravel()
            psi = [sp.diags(here.astype(float)) @ hat]
            void, n_void = _voids(lx, ly)
            if n_void:
                d_of = ndimage.distance_transform_edt
                cols = []
                for v in range(n_void):
                    at = np.flatnonzero(void == v)
                    i0, i1 = max(0, ii[at].min() - k - 1), min(px, ii[at].max() + k + 2)
                    j0, j1 = max(0, jj[at].min() - k - 1), min(py, jj[at].max() + k + 2)
                    on = np.zeros((i1 - i0, j1 - j0), dtype=bool)
                    on[ii[at] - i0, jj[at] - j0] = True
                    f = np.clip(1.0 - d_of(~on) / k, 0.0, 1.0)
                    box_here = here.reshape(px, py)[i0:i1, j0:j1]
                    f[~box_here & ~on] = 0.0
                    bi, bj = np.nonzero(f)
                    cols.append(sp.csc_matrix((f[bi, bj], ((bi + i0) * py + bj + j0, np.zeros(bi.size, dtype=int))),
                                              shape=(px * py, 1)))
                psi.append(sp.hstack(cols, format="csr"))
            psi = sp.hstack(psi, format="csr")
            for d, (dm, store) in enumerate(((dx, cx), (dy, cy))):
                sel = np.flatnonzero(lay_l[d] == l)
                c = sp.csr_matrix((lay_l[d].size, psi.shape[1]))
                if sel.size:
                    rows = (sp.diags((~own[d][sel]).astype(float)) @ (dm[cell_l[d][sel]] @ psi)).tocoo()
                    c = sp.csr_matrix((rows.data, (sel[rows.row], rows.col)), shape=c.shape)
                store.append(c)
            lay.append(np.full(psi.shape[1], l))
    # pads: per node, layer and direction, 1, x - x_mean, y - y_mean over the links inside it
    for d in range(2):
        sel = np.flatnonzero(own[d])
        if not sel.size:
            continue
        node = net.tail[mid[d][sel]]
        key = node * L + lay_l[d][sel]
        order = np.argsort(key, kind="stable")
        sel, key = sel[order], key[order]
        cuts = np.flatnonzero(np.diff(key)) + 1
        rows, cols, vals, lays = [], [], [], []
        n0 = 0
        for grp in np.split(sel, cuts):
            ci, cj = np.divmod(cell_l[d][grp], ny)
            b = np.column_stack([np.ones(grp.size), ci - ci.mean(), cj - cj.mean()])
            u, sv, _ = np.linalg.svd(b, full_matrices=False)
            q = u[:, sv > 1e-6 * sv[0]]
            rows.append(np.repeat(grp, q.shape[1]))
            cols.append(n0 + np.tile(np.arange(q.shape[1]), grp.size))
            vals.append(q.ravel())
            lays.append(np.full(q.shape[1], lay_l[d][grp[0]]))
            n0 += q.shape[1]
        c = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                          shape=(lay_l[d].size, n0))
        z = sp.csr_matrix((lay_l[1 - d].size, n0))
        (cx if d == 0 else cy).append(c)
        (cy if d == 0 else cx).append(z)
        lay.append(np.concatenate(lays))
    if not lay:
        return sp.csc_matrix((nlx, 0)), sp.csc_matrix((nly, 0)), np.zeros(0, dtype=np.int64)
    cx, cy, lay = sp.hstack(cx, format="csc"), sp.hstack(cy, format="csc"), np.concatenate(lay)
    cx.eliminate_zeros()
    cy.eliminate_zeros()
    keep = np.flatnonzero(cx.getnnz(axis=0) + cy.getnnz(axis=0))
    return cx[:, keep], cy[:, keep], lay[keep]


def _coarse_space(sysm: _System) -> tuple[sp.csc_matrix, sp.csc_matrix, np.ndarray, int]:
    """_coarse at COARSE_K, the pitch doubled while it gives more than COARSE_MAX functions: (CX, CY, lay, k)."""
    k = COARSE_K
    while True:
        cx, cy, lay = _coarse(sysm, k)
        if lay.size <= COARSE_MAX or k >= max(sysm.grid.nx, sysm.grid.ny):
            return cx, cy, lay, k
        k *= 2


def _galerkin(sysm: _System, cx: sp.csc_matrix, cy: sp.csc_matrix, lay: np.ndarray) -> np.ndarray:
    """W^T Z W (n, n) of the coarse functions (W: _coarse's link currents over the filaments as _W_F): their
    resistance W^T R W (sparse, exact) and j omega their partial inductance W^T L W = sum over the directions and the
    layers l, m of C_l^T K_lm C_m, K_lm the link-level kernel (the sum over the filaments a, b of _W_F[a] _W_F[b]
    times the kernel of planes 3 l + a, 3 m + b; its spectrum from _GridField's), applied by FFT to the functions a
    batch at a time: one transform each, one back per target layer m >= l (the blocks m < l by symmetry). The
    transforms are taken in single precision (about 2e-7 of the largest entry): the coarse operator is the
    preconditioner's, never the solve's, and single precision halves its cost."""
    grid, field = sysm.grid, sysm.field
    L, nx, ny = grid.lab.shape
    nxy = nx * ny
    n = lay.size
    fs = field._fs
    nb1 = fs[1] // 2 + 1
    wf = _W_F
    r = sysm.r_plane.reshape(L, 3) @ (wf ** 2)  # a link's resistance with its current split as _W_F
    out = np.zeros((n, n), dtype=complex)
    batch = int(max(1, min(n, 32e6 // (16 * fs[0] * nb1))))  # about 32 MB of spectra a batch
    w = _fft_workers()
    for d, (c, idx) in enumerate(((cx, sysm.net.ix), (cy, sysm.net.iy))):
        c = c.tocsc()
        ll, cell = idx // nxy, idx % nxy
        ci, cj = np.divmod(cell, ny)
        out += (c.T @ sp.diags(r[ll]) @ c).toarray()
        h = field._h[d]  # (bins, kinds)
        spec = np.zeros((L, L, field._nb))
        for a, b in itertools.product(range(L), repeat=2):
            for i, j in itertools.product(range(3), repeat=2):
                spec[a, b] += wf[i] * wf[j] * h[:, field.kmap[3 * a + i, 3 * b + j]]
        spec = spec.astype(np.float32).reshape(L, L, fs[0], nb1)
        coo = c.tocoo()
        test = []  # (n, cells) per layer m: each function's link currents on m, at the links' cells
        for m in range(L):
            on = ll[coo.row] == m
            test.append(sp.csr_matrix((coo.data[on], (coo.col[on], cell[coo.row[on]])), shape=(n, nxy)))
        lf = np.zeros((n, n))
        for src in range(L):
            cols = np.flatnonzero(lay == src)
            for b0 in range(0, cols.size, batch):
                cs = cols[b0:b0 + batch]
                blk = c[:, cs].tocoo()
                if blk.nnz == 0:
                    continue
                planes = np.zeros((cs.size, nx, fs[1]), dtype=np.float32)
                planes[blk.col, ci[blk.row], cj[blk.row]] = blk.data
                f_in = _rfft2_pruned(planes, fs, w)
                del planes
                for m in range(src, L):
                    if test[m].nnz:
                        v = _irfft2_pruned(f_in * spec[m, src], fs, (nx, ny), w)
                        lf[:, cs] += test[m] @ v.reshape(cs.size, nxy).T
        low = lay[:, None] < lay[None, :]
        lf[low] = lf.T[low]
        out += 1j * sysm.omega * lf
    return out


class _TwoLevel:
    """The two-level preconditioner: the near-field blocks' P1 (_Precond) and a Galerkin coarse correction,
    P = P1 + Q (A_c^-1 - COARSE_ALPHA At_c^-1) Q^T, Q = W[cot] the coarse functions' loop currents (W = M Q: they are
    divergence-free), A_c = Q^T A Q = W^T Z W (_galerkin: the full kernels) and At_c = W^T Z~ W the same of the
    near-field blocks (_near), whose loop-space inverse P1 is. P1 alone over-weights the smooth, long-range modes (it
    leaves out the kernel's far part: the Ritz values of P1 A reach about 100 on the p4 window, on layer-balanced
    sheet currents), and adding A_c^-1 cannot take that back; the difference replaces P1's coarse part (the share
    COARSE_ALPHA of At_c^-1) by the exact one, one matvec an iteration. The coarse functions: _coarse_space."""

    def __init__(self, sysm: _System, near: _Precond):
        self.near = near
        self.loops = sysm.loops
        cx, cy, lay, self.k = _coarse_space(sysm)
        self.coarse = lay.size
        self._cx, self._cy = cx.tocsr(), cy.tocsr()
        self._cxt, self._cyt = cx.T.tocsr(), cy.T.tocsr()
        self._nlx, self._nly = cx.shape[0], cy.shape[0]
        z = near.z if near.z is not None else _near(sysm, True)[1]
        near.z = None
        if not self.coarse:
            return
        ac = _galerkin(sysm, cx, cy, lay)
        wz = self.w[:-1]
        at = (wz.T @ (z @ wz)).toarray()
        del z, wz
        self._lu, self._lut = lu_factor(ac, check_finite=False), lu_factor(at, check_finite=False)

    @property
    def w(self) -> sp.csr_matrix:
        """W (branches, coarse functions): the coarse functions' branch currents."""
        wf = sp.csr_matrix(_W_F[:, None])
        rest = self.loops.nb - 3 * (self._nlx + self._nly)
        return sp.vstack([sp.kron(self._cx, wf), sp.kron(self._cy, wf), sp.csr_matrix((rest, self.coarse))],
                         format="csr")

    def apply(self, r: np.ndarray) -> np.ndarray:
        """The branch currents x = M P r of loop-space r: P1's, and the correction's W y (y the coarse solve of
        W^T s, s = E r: r on the cotree branches)."""
        s = np.zeros(self.loops.nb, dtype=complex)
        s[self.loops.cot] = r
        x = self.near.apply_branches(s)
        if self.coarse:
            a, b = 3 * self._nlx, 3 * (self._nlx + self._nly)
            rc = self._cxt @ (s[:a].reshape(-1, 3) @ _W_F) + self._cyt @ (s[a:b].reshape(-1, 3) @ _W_F)
            y = lu_solve(self._lu, rc, check_finite=False) - COARSE_ALPHA * lu_solve(self._lut, rc, check_finite=False)
            x[:a] += ((self._cx @ y)[:, None] * _W_F).ravel()
            x[a:b] += ((self._cy @ y)[:, None] * _W_F).ravel()
        return x


def _cycle(sysm: _System, pre: _Precond | _TwoLevel, r: np.ndarray, m: int, done: int, tol: float):
    """One cycle of right-preconditioned GMRES (Saad and Schultz, SIAM J. Sci. Stat. Comput. 7(3), 1986) from the
    residual r, at most m Arnoldi steps (classical Gram-Schmidt, a second pass where the first leaves less than
    _REORTH of the vector: J. W. Daniel, W. B. Gragg, L. Kaufman and G. W. Stewart, Math. Comp. 30(136), 1976),
    stopping at the absolute residual tol: (the branch currents of the correction, P V y, the steps taken, the
    estimated residual)."""
    n = r.size
    beta0 = float(np.linalg.norm(r))
    v = np.empty((m + 1, n), dtype=complex)
    v[0] = r / beta0
    hh = np.zeros((m + 1, m), dtype=complex)
    cs, sn = np.zeros(m, dtype=complex), np.zeros(m, dtype=complex)
    gg = np.zeros(m + 1, dtype=complex)
    gg[0] = beta0
    res, j = beta0, 0
    for j in range(m):
        if done + j >= MAX_ITER:
            j -= 1
            break
        w = sysm.matvec(pre.apply(v[j]))
        w0 = float(np.linalg.norm(w))
        h = (v[:j + 1] @ w.conj()).conj()  # V^H w, without a conjugated copy of V
        w -= v[:j + 1].T @ h
        beta = float(np.linalg.norm(w))
        if beta < _REORTH * w0:  # the DGKS test: a second pass where the first cancelled much of w
            h2 = (v[:j + 1] @ w.conj()).conj()
            w -= v[:j + 1].T @ h2
            h += h2
            beta = float(np.linalg.norm(w))
        col = np.concatenate([h, [beta]])
        for i in range(j):  # the earlier rotations
            a, b = col[i], col[i + 1]
            col[i], col[i + 1] = np.conj(cs[i]) * a + np.conj(sn[i]) * b, -sn[i] * a + cs[i] * b
        a, b = col[j], col[j + 1]
        rr = math.hypot(abs(a), abs(b))
        cs[j], sn[j] = (a / rr, b / rr) if rr > 0 else (1.0, 0.0)
        col[j], col[j + 1] = rr, 0.0
        gg[j], gg[j + 1] = np.conj(cs[j]) * gg[j], -sn[j] * gg[j]
        hh[:j + 2, j] = col
        res = abs(gg[j + 1])
        if res <= tol or beta == 0.0:
            break
        v[j + 1] = w / beta
    k = j + 1
    if k == 0:
        return np.zeros(sysm.loops.nb, dtype=complex), 0, beta0
    y = solve_triangular(hh[:k, :k], gg[:k])
    return pre.apply(y @ v[:k]), k, float(res)


def _solve(sysm: _System, pre: _Precond | _TwoLevel) -> tuple[complex, int, float]:
    """M^T Z M J = e_port (the port's loop driven by 1 V) by restarted right-preconditioned GMRES from J = 0, to the
    relative residual RESID_TOL (b has norm 1): (the port's current, iterations, the true final residual). A cycle
    keeps at most KRYLOV_MB of Arnoldi vectors; each restart takes the true residual. NotConverged past MAX_ITER."""
    n = sysm.loops.n
    m = int(min(MAX_ITER, max(KRYLOV_MIN, KRYLOV_MB * 1e6 // (16 * n))))
    b = np.zeros(n, dtype=complex)
    b[-1] = 1.0  # b = M^T v: the port's loop (the last cotree branch) holds the 1 V source
    x = np.zeros(sysm.loops.nb, dtype=complex)  # branch currents M J
    r, its, res = b, 0, 1.0
    while its < MAX_ITER:
        dx, k, _ = _cycle(sysm, pre, r, m, its, RESID_TOL)
        x += dx
        its += k
        r = b - sysm.matvec(x)
        res = float(np.linalg.norm(r))
        if res <= RESID_TOL or k == 0:
            break
    if res > RESID_TOL:
        raise NotConverged(f"field solve: relative residual {res:.3g} after {its} iterations, not {RESID_TOL:g}")
    return complex(x[-1]), its, res


def field_solve(wboard: Board, wspec: WindowSpec, g: float | None = None, f: float = F_FASTHENRY,
                precond: str | None = None) -> Solution:
    """The window's field solve (§6) at pitch g (grid_pitch's where None; ValueError where it has none) and frequency
    f: the port's impedance Z = 1 / J_port with the port's loop driven by 1 V, and L = imag(Z) / omega. precond: the
    preconditioner (None: PRECONDITIONER), "two_level" or "near". ValueError, before anything is allocated, where the
    window's estimated peak memory (peak_bytes) passes MEM_LIMIT."""
    kind = PRECONDITIONER if precond is None else precond
    if kind not in _PRECONDS:
        raise ValueError(f"field solve: no preconditioner {kind!r} (one of {', '.join(_PRECONDS)})")
    if g is None:
        g = grid_pitch(wboard, wspec)
        if g is None:
            raise ValueError("field solve: the window has a feature or gap below 2 G_MIN_M")
    omega = 2 * math.pi * f
    geoms = _layer_copper(wboard, wspec)
    _check_memory(peak_bytes(wboard, wspec, g, geoms), "field solve")
    grid = _grid(wboard, wspec, g, geoms)
    net = _network(wboard, wspec, grid)
    sysm = _System(grid, net, omega)
    pre = _Precond(sysm, blocks=kind == "two_level")
    if kind == "two_level":
        pre = _TwoLevel(sysm, pre)
    j_port, its, res = _solve(sysm, pre)
    z = 1.0 / j_port
    return Solution(z, z.imag / omega, f, g, int(np.count_nonzero(grid.lab >= 0)),
                    3 * (net.ix.size + net.iy.size) + net.strips.n, net.n_nodes, sysm.loops.n, its, res, kind,
                    getattr(pre, "coarse", 0))


def field_l(wboard: Board, wspec: WindowSpec, g: float | None = None, f: float = F_FASTHENRY,
            precond: str | None = None) -> float:
    """The port's inductance from the window's field solve: imag(Z_port) / omega (H) (field_solve). NotConverged
    where the iterative solve misses RESID_TOL; ValueError where the window's estimated peak memory passes
    MEM_LIMIT."""
    return field_solve(wboard, wspec, g, f, precond).l
