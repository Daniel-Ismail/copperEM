"""The partial-inductance kernels of the local field solve (design 2026-12-23-plate-field-solve §6) and the FFT
operator that applies them on a uniform grid.

Method (FastHenry's, package docstring). Each copper layer of the window has a uniform grid of pitch g; a link
between two adjacent cells is a bar g long and g wide along x or y, its thickness split as the decks split theirs
(filament_split: FastHenry's nhinc=3 rh=2, the planes t/4, t/2, t/4 thick). Each filament plane of a link carries a
uniform current along its length, and the solve (peec.py) needs the partial inductances between them: Ruehli's partial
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

Parallel filaments of unequal spans (_parallel): the Neumann integral of two parallel filaments on [a1, b1] and
[a2, b2] along their direction, Grover's sum of +-F(u); _xs_rule: a Gauss-Legendre rule over a w x t cross-section.
peec.py's strips (vertical bars) take their mutual partial inductances from them. Where two strips' cross-sections
meet or nearly meet, the kernel is split (_span_split) into an analytic part (_smooth_part) and -c ln(rho) + e rho,
whose integrals over both cross-sections are a rectangle's exact potentials (_rect_potentials: corner sums of
antiderivatives of ln r and r) integrated over the other, cut along the rectangle's sides (_singular_means).

Memory (MEM_LIMIT): kernel_table, Convolver and dense refuse, before allocating, a table or operator whose estimated
size passes MEM_LIMIT (_check_memory: ValueError with the estimate); peec.py's solve takes the same guard.

Threads: the FFT helpers (_rfft2_pruned, _irfft2_pruned) take their scipy.fft workers as an argument; the module sizes
scipy's thread pool (DUCC0_NUM_THREADS, below) so that they are taken.

Units: m and H.
"""

from __future__ import annotations

import functools
import math
import os

import numpy as np
from scipy import fft as sfft
from scipy.special import roots_legendre, xlogy

from emsolver.constants import MU0

# scipy.fft's backend (ducc0) sizes its thread pool once, at its first transform, from DUCC0_NUM_THREADS, else from
# OMP_NUM_THREADS, which the engine caps to 1 for BLAS (cli.py, the conftests): every transform then ran on one thread
# whatever its workers argument (measured: an 18-plane rfft2 of the p4 window 17.6 ms with workers=1 and with 4; 6.3 ms
# with 4 once the pool has 4). The pool is sized here to the cores this process may run on, unless the environment
# sets it; peec.FFT_WORKERS (the workers argument) is what chooses the threads of each transform.
os.environ.setdefault("DUCC0_NUM_THREADS", str(len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity")
                                               else (os.cpu_count() or 1)))

K_NEAR = 41  # cells; measured (module docstring): filament_mutual within 1e-4 of bar_mutual from 41 cells, not at 40
QUAD_GAP = 2.0  # cross-section sizes; measured (module docstring): closed form and quadrature agree to 3.1e-12 there
LEN_SPLIT = 2.0  # cross-section sizes; measured (module docstring): unsplit, a 2 mm grid bar's closed form loses 2e-10
_Q_DIGITS = 32.0  # Gauss-Legendre nodes per piece: ceil(_Q_DIGITS / log2(2 r)); measured (module docstring)
_N_MIN, _N_MAX = 3, 16
MEM_LIMIT = 6e9  # bytes: a window whose estimated peak memory passes this is refused before anything is allocated
#   (R4.4: C115's window at 0.0125 mm, 2.5 M cells, took an unguarded solve to 14 GB)

_MU_4PI = MU0 / (4.0 * math.pi)
_SIGNS = np.array([1.0, -1.0, 1.0, -1.0])  # of _corners' four distances
_SIGN3 = _SIGNS[:, None, None] * _SIGNS[None, :, None] * _SIGNS[None, None, :]


def _check_memory(est: float, what: str) -> None:
    """ValueError where est (bytes) passes MEM_LIMIT."""
    if est > MEM_LIMIT:
        raise ValueError(f"{what}: estimated peak memory {est / 1e9:.1f} GB passes the limit of {MEM_LIMIT / 1e9:g} "
                         f"GB (MEM_LIMIT)")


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
# Parallel filaments of unequal spans, and a cross-section rule (peec.py's strips)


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


# --------------------------------------------------------------------------------------------------------------------
# Parallel bars whose cross-sections meet or nearly meet (peec.py's strips of one barrel): the kernel's singular part
# in closed form

_SG4 = np.array([1.0, -1.0, -1.0, 1.0])  # _parallel's signs of u = b2 - a1, b2 - b1, a2 - a1, a2 - b1


def _span_split(a1, b1, a2, b2) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """_parallel(a1, b1, a2, b2, rho) split as smooth(rho) - c ln(rho) + e rho, elementwise over the spans: (au, zero,
    c, e) with au (4, ...) the |u| of _parallel's four offsets (0 where zero), zero (4, ...) the offsets that vanish
    (the spans share an end, or are equal: |u| within 1e-12 of the spans' lengths), c the sum of +-|u| and e minus the
    sum of the vanishing offsets' signs. smooth (_smooth_part), the sum over the other offsets of +-(|u| ln(|u| + R) -
    R), R = hypot(u, rho), is analytic in rho^2 for rho^2 > -min |u|^2: the cross-sections' integral of it converges
    geometrically however near the bars, and only the singular part -c ln(rho) + e rho needs their geometry."""
    us = np.stack(np.broadcast_arrays(*(np.asarray(v, dtype=float) for v in (b2 - a1, b2 - b1, a2 - a1, a2 - b1))))
    zero = np.abs(us) <= 1e-12 * (np.abs(b1 - a1) + np.abs(b2 - a2))
    au = np.where(zero, 0.0, np.abs(us))
    sg = _SG4.reshape((4,) + (1,) * (us.ndim - 1))
    return au, zero, np.sum(sg * au, axis=0), -np.sum(np.where(zero, sg, 0.0), axis=0)


def _smooth_part(au: np.ndarray, zero: np.ndarray, rho: np.ndarray) -> np.ndarray:
    """_span_split's smooth part at rho: au and zero (4, P) of P pairs, rho (P, ...)."""
    rho = np.asarray(rho, dtype=float)
    out = np.zeros(rho.shape)
    tail = (1,) * (rho.ndim - 1)
    for k in range(4):
        a = au[k].reshape(au.shape[1:] + tail)
        r = np.hypot(a, rho)
        out += np.where(zero[k].reshape(zero.shape[1:] + tail), 0.0, _SG4[k] * (xlogy(a, a + r) - r))
    return out


def _g_ln(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """An antiderivative G of ln(r) (d2G / dx dy = ln hypot(x, y)), odd in x and in y: x y (ln r - 3/2) + x^2 / 2
    atan(y / x) + y^2 / 2 atan(x / y)."""
    r2 = x * x + y * y
    with np.errstate(divide="ignore", invalid="ignore"):
        lg = 0.5 * np.log(np.where(r2 > 0, r2, 1.0))
        ax = np.where(x != 0, x * x * np.arctan(y / np.where(x != 0, x, 1.0)), 0.0)
        ay = np.where(y != 0, y * y * np.arctan(x / np.where(y != 0, y, 1.0)), 0.0)
    return x * y * (lg - 1.5) + 0.5 * (ax + ay)


def _g_r(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """An antiderivative G of r (d2G / dx dy = hypot(x, y)), odd in x and in y: x y r / 3 + x^3 / 6 asinh(y / |x|) +
    y^3 / 6 asinh(x / |y|)."""
    ax, ay = np.abs(x), np.abs(y)
    with np.errstate(divide="ignore", invalid="ignore"):
        sx = np.where(ax > 0, x ** 3 * np.arcsinh(y / np.where(ax > 0, ax, 1.0)), 0.0)
        sy = np.where(ay > 0, y ** 3 * np.arcsinh(x / np.where(ay > 0, ay, 1.0)), 0.0)
    return x * y * np.hypot(x, y) / 3.0 + (sx + sy) / 6.0


def _rect_potentials(u: np.ndarray, v: np.ndarray, w, t) -> tuple[np.ndarray, np.ndarray]:
    """The integrals of ln|p - q| and of |p - q| over q in the rectangle [-w/2, w/2] x [-t/2, t/2], at p = (u, v) in
    its frame: the corner sums of _g_ln and _g_r, exact."""
    w = np.asarray(w, dtype=float)
    t = np.asarray(t, dtype=float)
    out = []
    for g in (_g_ln, _g_r):
        acc = np.zeros(np.broadcast(u, v, w, t).shape)
        for sx in (1.0, -1.0):
            for sy in (1.0, -1.0):
                acc += sx * sy * g(sx * w / 2 - u, sy * t / 2 - v)
        out.append(acc)
    return out[0], out[1]


def _clip(poly: list[np.ndarray], n: np.ndarray, off: float) -> list[np.ndarray]:
    """The convex polygon poly (its vertices in order) where n . p <= off."""
    out = []
    for k, p in enumerate(poly):
        q = poly[(k + 1) % len(poly)]
        fp, fq = float(n @ p) - off, float(n @ q) - off
        if fp <= 0:
            out.append(p)
        if fp * fq < 0:
            out.append(p + (q - p) * (fp / (fp - fq)))
    return out


@functools.lru_cache(maxsize=8)
def _triangle_rule(n: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """n x n Gauss-Legendre on the unit square collapsed onto a triangle (Duffy): p = v0 + s (v1 - v0) + s r (v2 -
    v1), weights (s ds dr) to be scaled by twice the triangle's area."""
    x, wx = roots_legendre(n)
    x, wx = (x + 1) / 2, wx / 2
    s, r = np.meshgrid(x, x, indexing="ij")
    return s.ravel(), r.ravel(), (np.outer(wx, wx) * s).ravel()


def _singular_means(corners_a: np.ndarray, w_b: float, t_b: float, n: int) -> tuple[float, float]:
    """The means over p in polygon A (corners_a, (4, 2), in the frame of rectangle B: B is [-w_b/2, w_b/2] x
    [-t_b/2, t_b/2]) and q in B of ln|p - q| and |p - q|: B's potentials (_rect_potentials, exact) integrated over A,
    A cut by the four lines of B's sides into convex cells (the potentials are smooth on each: their second
    derivatives jump on B's sides), each cell a fan of triangles taking _triangle_rule(n)."""
    cells = [list(corners_a)]
    for nrm, off in ((np.array([1.0, 0.0]), w_b / 2), (np.array([1.0, 0.0]), -w_b / 2),
                     (np.array([0.0, 1.0]), t_b / 2), (np.array([0.0, 1.0]), -t_b / 2)):
        cells = [q for c in cells for sg in (1.0, -1.0) if len(q := _clip(c, sg * nrm, sg * off)) >= 3]
    s, r, wt = _triangle_rule(n)
    pts, wts = [], []
    for c in cells:
        for k in range(1, len(c) - 1):
            e1, e2 = c[k] - c[0], c[k + 1] - c[k]
            area2 = abs(e1[0] * (c[k + 1] - c[0])[1] - e1[1] * (c[k + 1] - c[0])[0])
            if area2 > 0:
                pts.append(c[0] + s[:, None] * e1 + (s * r)[:, None] * e2)
                wts.append(area2 * wt)
    p, wq = np.concatenate(pts), np.concatenate(wts)
    phi_ln, phi_r = _rect_potentials(p[:, 0], p[:, 1], w_b, t_b)
    area = wq.sum() * w_b * t_b
    return float(wq @ phi_ln) / area, float(wq @ phi_r) / area
