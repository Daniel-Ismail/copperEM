"""Uniform-grid PEEC of the window problem (design 2026-12-23-plate-field-solve §6): the grid of a window, its
network, the loop basis, the memory model and the field solve (field_solve, field_l). The partial-inductance kernels
are kernels.py's, the preconditioners and the GMRES solve krylov.py's; their names are importable from here too.

The solve (field_solve, field_l; §6). The cells are the board's lattice of pitch g, [i g, (i + 1) g) in board
coordinates whatever the window's corner, so that copper on round coordinates has its edges on cell boundaries
(_lattice, _grid); a cell is copper where its centre is drawn in it, a centre on an edge settled half-open (_drawn_xy:
a width of n g is n cells wherever it lies, no tie adds or drops one; an edge off the lattice is drawn within g / 2, a
width off it under a cell off, drawn_widths); the pitch is the coarsest of G_STEPS at most half the smallest copper
feature or gap (grid_pitch: it holds no width, ruling R4.12; what an edge off the lattice costs is §8.5's offline
convergence gate's); the body (§5) a grid layer of its own; x- and y-links between adjacent cells of one net, each
three filaments (filament_split); each pad one node on each of its layers, the port's plus and minus pads on the
mounting layer one node each, the port an open gap between them or across the body's cut (_network). Vias, plated
holes and shorts are NSTRIP strips each (make_cases' _barrel), each strip's ends tied at its own position to the
nearest cell of its net on its layer (_barrels, R2.6), coupled among themselves (_strip_l) and not to the horizontal
filaments. A tree-cotree loop basis (_Loops). The branch impedance Z = R + j omega L: the grid's L by the FFT operator
(_GridField: one real spectrum per kind of plane pair shared by every pair of that kind, all planes' currents
transformed at once and pruned, rfft along y on the y-padded parts and fft along x, so that no transform runs over the
padding's zeros; the multiply-accumulate a matmul per frequency bin, its spectra taken by bin), the strips' dense.
(M^T Z M) J = M^T v by restarted GMRES (krylov._solve: right preconditioned, classical Gram-Schmidt with a second pass
where the first cancels (DGKS), the cycle as long as KRYLOV_MB of Arnoldi vectors allows).

Preconditioners (PRECONDITIONER; field_solve's precond): "two_level", the default (krylov._TwoLevel: the near-field
blocks and a coarse-space correction for the kernel's long range), or "near" (krylov._Precond: the near-field blocks
alone, the reference). The operator, the network and RESID_TOL are the same for both: the two give one L to the
residual (test_preconditioners_agree).

Measured (Task 4 report, round 2), to RESID_TOL on 4 cores: the p4 window (37424 cells) 106 iterations with "near",
65 with "two_level" (365 coarse functions), 7.65 s with the window's build; J_SOM240_1's (45552 cells) 117 and 83
(546), 11.77 s; an iteration about 52 ms of matvec, 39 of the preconditioner and 21 of Gram-Schmidt there. The 5 s
budget of §3 is missed (ruling R4.2: MAX_CELLS). Fix round 3 (ruling R4.12: grid_pitch the feature rule alone; fix
round 2's width rule had taken J_SOM240_1's window to 0.025 mm, 182288 cells, 113.87 s, 1097 MB): on the board's
lattice at 0.05 mm, the p4 window 37424 cells, 65 iterations, 8.35 s, 271.7 MB; J_SOM240_1's 45774 cells, 83
iterations, 13.04 s, 307.8 MB (medians of 4 runs, the same hour).

Strips (_strip_l; its rule measured against test_strip_l's converged references, engine/tests/test_local_peec.py,
worst over strips 47.8 to 163 um wide, spans 50 to 235 um and every relative turn and direction). Gauss-Legendre on
an analytic integrand whose nearest singularity lies x cross-section sizes off misses by about (k x)^(-2 n) with n
nodes a direction, so _strip_nodes takes n = ceil(digits / (2 log10(k x))):
- the plain rule (pairs from _STRIP_NEAR = 1.5 strip sizes apart: the singularity is the kernel's ln(rho), the centre
  distance d away): k = 3, x = d / w and d / PLATING_M; misses measured a direction, against (3 x)^(-2 n): 2 nodes
  7e-8 at x = 20 and 4e-9 at 40, 3 nodes 7e-10 at 10, 4 nodes 6e-9 at 3, 5 nodes 3e-9 at 2, 6 nodes 3e-9 at 1.5;
  through the thickness 2 nodes 1e-8 at x = 30, 3 nodes 7e-9 at 7.5, 4 nodes 1e-8 at 2.9, 1 node 1e-6 at 400 (the
  old 3 x 1 and centre-line rules: 1.8e-4 at 3.5 and 21 strip sizes). _STRIP_DIGITS = 8: 1e-8 a direction.
- the split kernel's smooth part (closer pairs: S(rho), singular at rho^2 = -u^2, u the spans' shortest offset that
  does not vanish): k = 10, x = u / w and u / PLATING_M; misses a direction: 4 nodes 4e-8 and 5 nodes 5e-10 at x = 1,
  6 nodes 1e-8 at 0.5, 10 nodes 8e-9 at 0.3; through the thickness 3 nodes 9e-9 at 3.2, 4 nodes 9e-9 at 1.3.
  _SMOOTH_DIGITS = 8.7 (5 (10 x)^(-2 n) <= 1e-8).
- the split kernel's ln and rho integrals: strip j's potentials over strip i by _STRIP_OUTER = 24 x 12 nodes where
  the two are apart, 8e-9 at most down to a gap of 0.1 um (2.4 um gap, 47.8 um strips: 16 x 6 nodes 3e-7, 24 x 8
  4e-8); _STRIP_TRI = 20 nodes a triangle's side where they meet (a barrel's neighbours 9e-12 to 1e-10, a column's
  strips 6e-12 to 3e-10; 16 nodes up to 8e-10 and 2e-9). Where they meet, uncut, the same integral misses by 4e-8.
- _STRIP_NEAR = 1.5: below it the plain rule takes 7 nodes a direction and more; the old near rule (8 x 2) missed by
  1.2e-4 on a 0.25 mm barrel's neighbours and 2.5e-3 on a 0.1 mm one's.
_strip_l against the references: 1.4e-8 at most (a column's strips), 8.7e-9 on a barrel, 5.4e-9 on two barrels (the
old rule: 2.5e-3, 1.5e-3 and 5.5e-4). Time: 380 and 258 ms on the p4 and J_SOM240_1 windows' 464 and 416 strips, against
the old rule's 136 and 119 ms: 3.3 and 1.2 % more on their solves (7.4 and 11.8 s).

Memory (MEM_LIMIT, the guard of kernels.py): field_solve and the FFT operator, as kernel_table, Convolver and dense,
refuse, before allocating, a problem whose estimated peak memory (peak_bytes, _field_bytes) passes MEM_LIMIT:
ValueError with the estimate.

Threads: the operator's FFTs, and the two-level preconditioner's, take FFT_WORKERS scipy.fft workers (None:
threads.workers()); kernels.py sizes scipy's thread pool (DUCC0_NUM_THREADS) so that they are taken. field_l never
calls threads.pmap; a caller that runs it inside pmap sets FFT_WORKERS = 1 there.

Units: m and H.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
import scipy.sparse as sp
import shapely
from scipy import fft as sfft
from scipy.sparse import csgraph
from scipy.sparse.linalg import splu
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from emsolver.arcs import arc_points
from emsolver.constants import PLATING_DEFAULT_M
from emsolver.geometry import QUAD_SEGS, copper, pad_polygon
from emsolver.pdn.plane import threads
from emsolver.pdn.plane.local.kernels import (
    _MU_4PI,
    _bar,
    _check_memory,
    _fft_shape,
    _irfft2_pruned,
    _neumann,
    _parallel,
    _rect_potentials,
    _rfft2_pruned,
    _singular_means,
    _smooth_part,
    _span_split,
    _xs_rule,
    bar_self,
    filament_split,
)
from emsolver.pdn.plane.local.krylov import _Precond, _solve, _TwoLevel

# isort: split
# kernels.py's and krylov.py's names, importable from here as before they moved out of this module
from emsolver.pdn.plane.local.kernels import (  # noqa: F401
    K_NEAR,
    LEN_SPLIT,
    MEM_LIMIT,
    QUAD_GAP,
    Convolver,
    _hoer_love,
    _xs_quadrature,
    bar_mutual,
    dense,
    filament_mutual,
    kernel_table,
)
from emsolver.pdn.plane.local.krylov import (  # noqa: F401
    COARSE_ALPHA,
    COARSE_K,
    COARSE_MAX,
    NotConverged,
)

if TYPE_CHECKING:
    from emsolver.model import Board
    from emsolver.pdn.plane.local.window import WindowSpec

SIGMA_CU = 5.8e7  # S/m: the decks' SIGMA_PER_MM, 5.8e4 S/mm
G_DEFAULT_M = 0.05e-3  # the grid's default pitch (§6)
G_MIN_M = 0.0125e-3  # the finest pitch: below it the port is out of envelope (§6)
G_STEPS = (0.05e-3, 0.025e-3, 0.0125e-3)  # the pitches grid_pitch chooses from, coarsest first
TIE_M = 1e-10  # m: a cell centre this close to a copper edge lies on it, a tie (_cells_in: settled half-open). A tenth
#   of KiCad's 1 nm resolution, and far above the rounding of the board's coordinates and of the copper's computed
#   edges (about 1e-16 m at 0.3 m): on audit 1's decks that rounding put both edge cells of a 0.3 mm track in at
#   0.1 mm and both of a 0.25 mm track out at 0.05 mm
_TIE_XY = (TIE_M * math.cos(math.pi / 8), TIE_M * math.sin(math.pi / 8))  # the tie's move: up and to the right, at
#   an irrational slope (tan 22.5 deg = sqrt 2 - 1), so that no edge through cell centres (slope 0, 1, 2, 1/2, ...;
#   vertical) runs along it
RESID_TOL = 1e-6  # the iterative solve's relative residual (§6)
MAX_ITER = 400  # the iterative solve's cap: past it, NotConverged. Measured, the most iterations to RESID_TOL: 176
#   with "near" (the via pair s/r 2.5, g 0.05 mm), 120 with "two_level" (pair_5 at g 0.025 mm, 319 k cells; pair_2p5
#   113): 400 is 2.3 and 3.3 times those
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
KRYLOV_MB = 120.0  # MB of Arnoldi vectors a GMRES cycle may keep (the restart length: KRYLOV_MB / 16 B per loop).
#   Measured, "two_level", FastHenry running alongside: at 60, 120 and 240 MB the p4 window's cycle is 20, 40 and 80
#   vectors, 72, 65 and 60 iterations, 8.89, 8.84 and 8.49 s; J_SOM240_1's 20, 33 and 66, 97, 83 and 65, 13.99, 12.45
#   and 11.28 s. 240 MB would take J_SOM240_1's peak (304 MB at 120, Task 4 report) past the timing tests' 400 MB
KRYLOV_MIN = 20  # the shortest cycle. Measured: a 10-vector cycle takes the p4 window 99 iterations and 11.45 s, a
#   20-vector one 72 and 8.89 s (the round 1 GMRES(m) table, "near": GMRES(30) 113, GMRES(40) 106, GMRES(50) 97)
PRECONDITIONER = "two_level"  # the solve's preconditioner: "two_level" (_TwoLevel: the near-field blocks and the
#   coarse correction) or "near" (_Precond: the near-field blocks alone, the reference: test_preconditioners_agree)
_PRECONDS = ("two_level", "near")
# The strips' rule (_strip_l), each constant measured in the module docstring's Strips:
_STRIP_NEAR = 1.5  # strip sizes: closer strips, and strips whose cross-sections meet, take the split kernel
_STRIP_DIGITS = 8.0  # the plain rule's nodes a direction, for 1e-8 (_strip_nodes, k = 3)
_SMOOTH_DIGITS = 8.7  # the split kernel's smooth part, for 1e-8 (_strip_nodes, k = 10)
_STRIP_OUTER = (24, 12)  # nodes over strip i for strip j's potentials, the two apart
_STRIP_TRI = 20  # nodes a side of each triangle for strip j's potentials, the two meeting
_STRIP_N_MAX = 16  # _strip_nodes' cap: the plain rule takes 7 at 1.5 strip sizes, the smooth part 10 at a span of
#   0.3 strip widths (measured there 8e-9; module docstring, Strips)


def _fft_workers() -> int:
    return max(1, int(FFT_WORKERS)) if FFT_WORKERS is not None else threads.workers()


# ---- the memory model (R4.4; the guard, MEM_LIMIT and _check_memory, is kernels.py's)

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


_GRID_BYTES = 40.0  # peak_bytes' share a grid cell (each layer's, copper or not). Measured (tracemalloc): _grid's
#   peak 14.7, 11.9 and 10.5 B a cell on the p4, J_SOM240_1 and pair_5 windows (the cell centres' coordinates, its
#   int8 labels kept), and _grid with _network 11.4, 13.5 and 22.9 MB in all, within this share and _BRANCH_BYTES'
#   (136, 163 and 290 MB)
_GALERKIN_BYTES = 80e6  # peak_bytes' fixed share of the coarse space: krylov._galerkin's batch of about 32 MB of
#   spectra, its transforms and products. Measured (tracemalloc): _galerkin's peak less its n_c^2 output and its
#   plane-pair spectra, 68, 69 and 75 MB on the p4, J_SOM240_1 and pair_5 windows (64 MB before this measurement).
#   W^T Z~ W, its other transient, about 450 B a branch (406 to 455 measured), is within _BRANCH_BYTES' share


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
    _, _, nx, ny = _lattice(wspec.bbox, g)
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
    coarse = 4 * 16.0 * n_c ** 2 + 2.0 * nl * nl * nb * 8 + _GALERKIN_BYTES
    branches = 6.0 * cells
    network = branches * _BRANCH_BYTES * max(1.0, math.sqrt(branches / _BRANCH_REF))
    return _GRID_BYTES * nl * nx * ny + _field_bytes(3 * nl, fs) + network + krylov + coarse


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


def _lattice(bbox, g: float) -> tuple[int, int, int, int]:
    """(i0, j0, nx, ny): the cells of the board's lattice of pitch g (cell (i, j) is [i g, (i + 1) g) x [j g,
    (j + 1) g) in board coordinates) that cover W's bounding box, from cell (i0, j0); a box edge within TIE_M of a
    lattice line lies on it."""
    x0, y0, x1, y1 = bbox
    t = TIE_M / g
    i0, j0 = math.floor(x0 / g + t), math.floor(y0 / g + t)
    return i0, j0, max(1, math.ceil(x1 / g - t) - i0), max(1, math.ceil(y1 / g - t) - j0)


def _drawn_xy(geom, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Whether the cell centres (x, y) are drawn in geom (prepared): in its interior, a centre on its boundary (within
    TIE_M) settled half-open, to the side the move _TIE_XY points into. A feature [a, b) x [c, d) thus holds the
    centres a <= x < b, c <= y < d: one whose edges lie on centres is drawn (b - a) / g by (d - c) / g cells."""
    return shapely.contains_xy(geom, x + _TIE_XY[0], y + _TIE_XY[1])


def _cells_in(geom, grid: _Grid, X: np.ndarray, Y: np.ndarray) -> np.ndarray:
    """(nx, ny) bool: the cells drawn in geom (_drawn_xy, by their centres), tested within geom's bounds."""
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
    out[i0:i1, j0:j1] = _drawn_xy(geom, X[i0:i1, j0:j1], Y[i0:i1, j0:j1])
    return out


def _layer_copper(wboard: Board, wspec: WindowSpec) -> dict:
    return {(n, net): c for n in wspec.layers for net in wboard.nets if not (c := copper(wboard, n, net)).is_empty}


def _body_strip(wspec: WindowSpec):
    """The body's strip (§5): from pad centre to pad centre, its width across."""
    a, b, w = wspec.body
    return LineString([a, b]).buffer(w / 2, cap_style="flat")


def _grid(wboard: Board, wspec: WindowSpec, g: float, geoms: dict | None = None) -> _Grid:
    """The window's grid at pitch g: the cells of the board's lattice of pitch g that cover W's bbox (_lattice: the
    cell boundaries on the multiples of g in board coordinates, whatever W's corner, so that copper on round
    coordinates has its edges on cell boundaries), the centres at (i + 1/2) g; a cell is copper of a net where its
    centre is drawn in that net's copper (§6; _drawn_xy: a centre on an edge settled half-open); the body
    (wspec.body) on a grid layer of its own, as thick as the mounting copper, on the mounting copper's outer face
    (§5)."""
    if wspec.mount not in (wspec.layers[0], wspec.layers[-1]):
        raise ValueError(f"field solve: the mounting layer {wspec.mount} is not an end of the window's layers "
                         f"{wspec.layers}")
    geoms = _layer_copper(wboard, wspec) if geoms is None else geoms
    i0, j0, nx, ny = _lattice(wspec.bbox, g)
    x0, y0 = i0 * g, j0 * g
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


@dataclass(frozen=True)
class DrawnWidth:
    """A conductor's width as the grid draws it at a pitch (drawn_widths): what it is ("track", "arc" or "body"),
    its layer and net, its width (m), its drawn width (m: the mean over its cross-sections) and the cross-sections
    (lattice lines) read."""
    what: str
    layer: str
    net: str
    width: float
    drawn: float
    lines: int

    @property
    def error(self) -> float:
        """The drawn width against the width, less 1."""
        return self.drawn / self.width - 1.0


def _conductors(wboard: Board, wspec: WindowSpec, geoms: dict) -> list[tuple[str, str, str, float, list, object]]:
    """(what, layer, net, width, centre line (points), the copper it is drawn in) of each track and arc of a drawn
    net on W's layers, and of the body strip (§5, its own grid layer)."""
    out = []
    for t in wboard.tracks:
        if (t.layer, t.net) in geoms and t.start != t.end and t.width > 0:
            out.append(("track", t.layer, t.net, t.width, [t.start, t.end], geoms[(t.layer, t.net)]))
    for a in wboard.arcs:
        if (a.layer, a.net) in geoms and a.width > 0:
            out.append(("arc", a.layer, a.net, a.width, arc_points(a.start, a.mid, a.end),
                        geoms[(a.layer, a.net)]))
    if wspec.body is not None:
        (ax, ay), (bx, by), w = wspec.body
        out.append(("body", "body", "", w, [(ax, ay), (bx, by)], _body_strip(wspec)))
    return out


def _runs(wboard: Board, layer: str, net: str, w: float) -> np.ndarray:
    """The exposed runs of the net's tracks and arcs w wide on the layer: their union (round caps, as copper() draws
    them) less the net's other copper there (its pads, via discs and fills, and its tracks and arcs of other widths),
    split into its connected parts. Tracks and arcs of one width joined end to end are one run."""
    def same(width: float) -> bool:
        return math.isclose(width, w, rel_tol=1e-9)

    mine, rest = [], []
    for t in wboard.tracks:
        if t.layer == layer and t.net == net and t.start != t.end and t.width > 0:
            (mine if same(t.width) else rest).append(
                LineString([t.start, t.end]).buffer(t.width / 2, quad_segs=QUAD_SEGS))
    for a in wboard.arcs:
        if a.layer == layer and a.net == net and a.width > 0:
            (mine if same(a.width) else rest).append(
                LineString(arc_points(a.start, a.mid, a.end)).buffer(a.width / 2, quad_segs=QUAD_SEGS))
    if not mine:
        return np.array([], dtype=object)
    st = wboard.stackup
    k = st.index(layer)
    rest += [pad_polygon(q) for q in wboard.pads if q.net == net and layer in q.layers]
    for v in wboard.vias:
        a, b = sorted((st.index(v.layers[0]), st.index(v.layers[1])))
        if v.net == net and a <= k <= b:
            rest.append(Point(v.center).buffer(v.diameter / 2, quad_segs=QUAD_SEGS))
    for z in wboard.zones:
        if z.layer == layer and z.net == net:
            for ring in z.filled:
                poly = Polygon(ring)
                rest.append(poly if poly.is_valid else poly.buffer(0))
    exposed = unary_union(mine)
    if rest:
        exposed = exposed.difference(unary_union(rest))
    return shapely.get_parts(exposed)


def _cross_sections(copper, line: list, w: float, g: float, win, held) -> tuple[float, float, int]:
    """(the true and the drawn lengths summed over its cross-sections, their number) of a conductor w wide along the
    centre line `line` (points), drawn in `copper` at pitch g. Its cross-sections are the lattice lines through the
    cell centres ((m + 1/2) g) that cross each of its segments' flat-ended body from side to side, along y where the
    segment runs closer to x than to y and along x otherwise: on each, its run of copper (the part of the line in
    the conductor's band, the line ∩ its flat-ended buffer, through the segment's body), true length the run's, drawn
    length g times the cell centres drawn in the copper (_drawn_xy) within g / 2 of the run. A line is read only where
    the run is the copper's whole run there (no other copper, a pad, a fill, another track, within g of its ends
    along the line, and the run within W) and where it crosses `held` (the conductor's runs that are read at its
    width, drawn_widths): elsewhere the conductor's width is not what the line crosses."""
    band = LineString(line).buffer(w / 2, cap_style="flat", quad_segs=QUAD_SEGS)
    seen: set[tuple[int, int]] = set()
    rows: list[tuple[int, float, object]] = []  # (axis of the line: 0 along y at x = c, 1 along x at y = c; c; body)
    for p, q in itertools.pairwise(line):
        dx, dy = q[0] - p[0], q[1] - p[1]
        if dx == 0 and dy == 0:
            continue
        ax = 0 if abs(dx) >= abs(dy) else 1
        body = LineString([p, q]).buffer(w / 2, cap_style="flat")
        lo, hi = sorted((p[ax], q[ax]))
        for m in range(math.ceil(lo / g - 0.5), math.floor(hi / g - 0.5) + 1):
            if (ax, m) not in seen:
                seen.add((ax, m))
                rows.append((ax, (m + 0.5) * g, body))
    if not rows:
        return 0.0, 0.0, 0
    bx0, by0, bx1, by1 = band.bounds
    ax = np.array([r[0] for r in rows])
    c = np.array([r[1] for r in rows])
    a0 = np.where(ax == 0, by0, bx0) - 2 * g
    a1 = np.where(ax == 0, by1, bx1) + 2 * g
    pts = np.stack([np.where(ax == 0, c, a0), np.where(ax == 0, a0, c), np.where(ax == 0, c, a1),
                    np.where(ax == 0, a1, c)], axis=1).reshape(-1, 2, 2)
    lines = shapely.linestrings(pts)
    mids = shapely.line_interpolate_point(shapely.intersection(lines, np.array([r[2] for r in rows])), 0.5,
                                          normalized=True)
    runs, idx = shapely.get_parts(shapely.intersection(lines, band), return_index=True)
    hit = shapely.dwithin(runs, mids[idx], TIE_M)
    run = np.full(len(rows), None, dtype=object)
    run[idx[hit]] = runs[hit]
    ok = np.array([r is not None and r.geom_type == "LineString" and not r.is_empty for r in run])
    ok &= shapely.dwithin(held, mids, TIE_M)
    if not ok.any():
        return 0.0, 0.0, 0
    ax, c, run = ax[ok], c[ok], run[ok]
    b = shapely.bounds(run)  # the run's ends along its line: y for the lines along y (axis 0), x for the others
    s0, s1 = np.where(ax == 0, b[:, 1], b[:, 0]), np.where(ax == 0, b[:, 3], b[:, 2])
    e0, e1 = s0 - g, s1 + g
    ext = shapely.linestrings(np.stack([np.where(ax == 0, c, e0), np.where(ax == 0, e0, c), np.where(ax == 0, c, e1),
                                        np.where(ax == 0, e1, c)], axis=1).reshape(-1, 2, 2))
    shapely.prepare(copper)
    alone = np.abs(shapely.length(shapely.intersection(ext, copper)) - (s1 - s0)) <= 4 * TIE_M
    keep = alone & shapely.covers(win, ext)
    if not keep.any():
        return 0.0, 0.0, 0
    ax, c, s0, s1 = ax[keep], c[keep], s0[keep], s1[keep]
    n0 = np.ceil((s0 - g / 2) / g - 0.5).astype(np.int64)  # the centres within g / 2 of the run
    n1 = np.floor((s1 + g / 2) / g - 0.5).astype(np.int64)
    cnt = n1 - n0 + 1
    line_of = np.repeat(np.arange(ax.size), cnt)
    n = np.arange(cnt.sum()) - np.repeat(np.cumsum(cnt) - cnt, cnt) + np.repeat(n0, cnt)
    across = (n + 0.5) * g
    at = c[line_of]
    hor = ax[line_of] == 0
    drawn = _drawn_xy(copper, np.where(hor, at, across), np.where(hor, across, at))
    return float((s1 - s0).sum()), float(g * np.count_nonzero(drawn)), int(ax.size)


def drawn_widths(wboard: Board, wspec: WindowSpec, g: float, geoms: dict | None = None) -> list[DrawnWidth]:
    """Each conductor's drawn width at pitch g: every track and arc of W's drawn copper and the body strip
    (_conductors), its width as the grid draws it read across its cross-sections (_cross_sections), the mean drawn
    width w times the drawn over the true length of its runs. A measure, not a rule: grid_pitch does not read it
    (ruling R4.12). Off the lattice a width is drawn under one cell, g, off (each edge within g / 2 along each
    lattice line); what that costs dL is checked by §8.5's offline convergence gate (g to g / 2; Task 7).

    Why this measure: a conductor's width is what its cross-section holds, and the lattice lines that cross it are
    its cross-sections as the grid draws it; read there, nothing but its two edges enters. The drawn area of each
    conductor piece against its true area mixes in the piece's ends and junctions: a piece joined to a plate is
    diluted by the plate (audit 1's 0.5 mm track into the F.Cu plate missed by 20 % at 0.1 mm and read about -2 % as
    a piece), and a short piece reads its junction cells (on J_SOM240_1's window, fill pieces of 3 to 17 cells read
    -13 to +8 % at 0.05 mm with no width drawn off). On an axis-aligned conductor the measure is exact: a width of
    n g is n cells wherever it lies, any other the half-open count of its centres; at another angle it is the mean
    over its lines, within g / sqrt(2) at 45 deg.

    Where it reads: a track or arc is a conductor of its width only along an exposed run (_runs: the part of the
    net's tracks and arcs of its width on its layer that no other copper of the net covers, no pad, via disc, fill or
    track of another width; tracks of one width end to end one run) at least as long as it is wide, its area at
    least w^2 (its mean length, area / w, at least w). There its width is its narrow dimension, the one that sets its
    resistance and inductance per length. A shorter run is a junction, its narrow dimension its length: current
    spreads across it in two dimensions as in a pad, and its width does not set what it adds (J_SOM240_1's window:
    its 0.4 mm GND stubs, runs 0.09 to 0.28 mm long between pads and fill, would read -7.3 to +5.9 % at 0.05 mm on
    one to seven lattice lines, and are not read; its two 0.182 mm GND runs 0.193 mm long are, -7.84 % at 0.05 mm).
    The body strip is one run on its own layer, read alike. Fills and pads are not conductors of a stated width
    here: a fill's narrow features and gaps are held to 2 g by the topology rule (_resolves, grid_pitch) and its
    edges, as every edge, are drawn to within g / 2 (_lattice, _drawn_xy); a pad is a contact, one node."""
    geoms = _layer_copper(wboard, wspec) if geoms is None else geoms
    x0, y0, x1, y1 = wspec.bbox
    win = shapely.box(x0, y0, x1, y1)
    runs: dict[tuple[str, str, float], np.ndarray] = {}
    out = []
    for what, layer, net, w, line, copper_ in _conductors(wboard, wspec, geoms):
        if what == "body":
            parts = np.array([copper_], dtype=object)
        else:
            if (layer, net, w) not in runs:
                runs[(layer, net, w)] = _runs(wboard, layer, net, w)
            parts = runs[(layer, net, w)]
        held = parts[shapely.area(parts) >= w * w * (1 - 1e-9)] if parts.size else parts
        if not held.size:
            continue
        true, drawn, n = _cross_sections(copper_, line, w, g, win, shapely.union_all(held))
        if n:
            out.append(DrawnWidth(what, layer, net, w, w * drawn / true, n))
    return out


def grid_pitch(wboard: Board, wspec: WindowSpec) -> float | None:
    """The largest of G_STEPS at most half the smallest copper feature or gap in W (§6): a relief gap, a clearance,
    a spoke, the body's width; None where G_MIN_M is not (the port is out of envelope). A feature or gap narrower
    than 2 g is one that a morphological opening or closing by g changes the topology of (_resolves: the test that
    stands for "half the smallest feature": a spoke cut, a gap closed, an island lost).

    The pitch holds no width (ruling R4.12). Copper on the board's lattice is drawn exactly (_lattice, _drawn_xy: a
    width of n g is n cells). An edge off it is drawn within g / 2 of its place along each lattice line (exactly g / 2
    only where it lies on a cell centre), so a width off it up to one cell off, under g (a track of 2.5 cells is
    drawn 2 or 3; drawn_widths measures it). What that costs is checked offline, not here: §8.5's convergence gate
    (on every validation case, dL moves at most 3 % of L_2D(W) from g to g / 2; Task 7)."""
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

    _CHUNK = 4096  # bins per batched product. Measured, apply_parts on the p4 window (median of 7): 15.3, 13.8, 13.7,
    #   13.0, 12.9, 13.5 and 14.9 ms at 512, 1024, 2048, 4096, 8192, 16384 and 65536 bins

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

    @staticmethod
    def workers() -> int:
        """The scipy.fft workers of each transform (FFT_WORKERS; None: threads.workers())."""
        return _fft_workers()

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


def _strip_nodes(x: np.ndarray, k: float, digits: float) -> np.ndarray:
    """Gauss-Legendre nodes a direction for an error of 10^-digits, the integrand's nearest singularity x of the
    cross-section's size away (k x its Bernstein ellipse's parameter; measured: module docstring, Strips):
    ceil(digits / (2 log10(k x))), 1 to _STRIP_N_MAX."""
    kx = np.maximum(k * np.asarray(x, dtype=float), 1.0 + 1e-9)
    return np.clip(np.ceil(digits / (2.0 * np.log10(kx))), 1, _STRIP_N_MAX).astype(int)


def _strip_points(s: _Strips, k: np.ndarray, nw: int, nt: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Gauss-Legendre nodes (x, y: (len(k), nw nt)) and weights (summing to 1) over the cross-sections of strips k."""
    u, v, wt = _xs_rule(1.0, 1.0, nw, nt)
    ca, sa = np.cos(s.a[k])[:, None], np.sin(s.a[k])[:, None]
    uu, vv = u[None, :] * s.w[k][:, None], v[None, :] * PLATING_M
    return s.x[k][:, None] - uu * sa + vv * ca, s.y[k][:, None] + uu * ca + vv * sa, wt


def _strip_mean(s: _Strips, i: np.ndarray, j: np.ndarray, nw: np.ndarray, nt: np.ndarray, kernel) -> np.ndarray:
    """The mean of kernel(sel, rho) over both cross-sections of each pair (i, j) by Gauss-Legendre, nw x nt nodes a
    cross-section (the pair's own), pairs of one rule taken together, in blocks of about 4 M node pairs."""
    out = np.empty(i.size)
    for a, b in {(int(p), int(q)) for p, q in zip(nw, nt)}:
        sel = np.flatnonzero((nw == a) & (nt == b))
        for c in range(0, sel.size, max(1, 4_000_000 // (a * b) ** 2)):
            blk = sel[c:c + max(1, 4_000_000 // (a * b) ** 2)]
            xi, yi, wt = _strip_points(s, i[blk], a, b)
            xj, yj, _ = _strip_points(s, j[blk], a, b)
            rho = np.hypot(xi[:, :, None] - xj[:, None, :], yi[:, :, None] - yj[:, None, :])
            out[blk] = (kernel(blk, rho) @ wt) @ wt
    return out


def _strip_corners(s: _Strips, i: int, j: int) -> np.ndarray:
    """Strip i's cross-section corners (4, 2) in strip j's frame (its tangent, its radial direction)."""
    ci, ti, ri = np.array([s.x[i], s.y[i]]), np.array([-math.sin(s.a[i]), math.cos(s.a[i])]), \
        np.array([math.cos(s.a[i]), math.sin(s.a[i])])
    cj, tj, rj = np.array([s.x[j], s.y[j]]), np.array([-math.sin(s.a[j]), math.cos(s.a[j])]), \
        np.array([math.cos(s.a[j]), math.sin(s.a[j])])
    pts = [ci + sx * s.w[i] / 2 * ti + sy * PLATING_M / 2 * ri - cj for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    return np.array([[p @ tj, p @ rj] for p in pts])


def _strips_meet(s: _Strips, i: np.ndarray, j: np.ndarray) -> np.ndarray:
    """Whether the cross-sections of strips i and j meet (overlap or touch, within 1e-12 of their reach): the
    separating-axis test on the directions of their sides (each strip's tangent and radial direction)."""
    meet = np.ones(i.size, dtype=bool)
    dx, dy = s.x[j] - s.x[i], s.y[j] - s.y[i]
    for k in (i, j):
        for ang in (s.a[k] + math.pi / 2, s.a[k]):
            nx, ny = np.cos(ang), np.sin(ang)
            reach = 0.0
            for m in (i, j):  # each rectangle's half extent along (nx, ny): its tangent (-sin a, cos a), radial
                tang = np.abs(-np.sin(s.a[m]) * nx + np.cos(s.a[m]) * ny)
                rad = np.abs(np.cos(s.a[m]) * nx + np.sin(s.a[m]) * ny)
                reach = reach + s.w[m] / 2 * tang + PLATING_M / 2 * rad
            meet &= np.abs(dx * nx + dy * ny) <= reach * (1 + 1e-12)
    return meet


def _strip_l(s: _Strips) -> np.ndarray:
    """The strips' partial inductances (H), (n, n): each a vertical bar (make_cases._barrel's strip: w wide along its
    tangent, PLATING_M thick radially), a pair's the Neumann kernel of their spans (_parallel) over both
    cross-sections. Self terms bar_self. Pairs closer than _STRIP_NEAR strip sizes (a barrel's neighbours, whose
    cross-sections overlap at their inner corners; a column's strips, which coincide; strips of two barrels nearly
    touching) split the kernel (_span_split) as S(rho) - c ln(rho) + e rho: S, analytic, by Gauss-Legendre at nodes
    set from the spans' shortest offset (_strip_nodes, _SMOOTH_DIGITS); the ln(rho) and rho integrals as strip j's
    exact potentials over strip i (_singular_means where the cross-sections meet, cut along strip j's sides; else
    _STRIP_OUTER Gauss-Legendre nodes over strip i). Other pairs: Gauss-Legendre at nodes set a direction from the
    centre distance over the strips' width and over their thickness (_strip_nodes, _STRIP_DIGITS)."""
    n = s.n
    out = np.empty((n, n))
    if n == 0:
        return out
    iu, ju = np.triu_indices(n, 1)
    size = np.maximum(np.maximum(s.w[iu], s.w[ju]), PLATING_M)
    d = np.hypot(s.x[iu] - s.x[ju], s.y[iu] - s.y[ju])
    meet = np.zeros(iu.size, dtype=bool)
    close = d < (np.hypot(s.w[iu], PLATING_M) + np.hypot(s.w[ju], PLATING_M)) / 2
    meet[close] = _strips_meet(s, iu[close], ju[close])
    near = meet | (d < _STRIP_NEAR * size)
    val = np.empty(iu.size)
    far = np.flatnonzero(~near)
    if far.size:
        i, j = iu[far], ju[far]
        val[far] = _MU_4PI * _strip_mean(
            s, i, j, _strip_nodes(d[far] / size[far], 3.0, _STRIP_DIGITS),
            _strip_nodes(d[far] / PLATING_M, 3.0, _STRIP_DIGITS),
            lambda b, rho: _parallel(s.z_lo[i[b]][:, None, None], s.z_hi[i[b]][:, None, None],
                                     s.z_lo[j[b]][:, None, None], s.z_hi[j[b]][:, None, None], rho))
    close_ = np.flatnonzero(near)
    if close_.size:
        i, j = iu[close_], ju[close_]
        au, zero, c, e = _span_split(s.z_lo[i], s.z_hi[i], s.z_lo[j], s.z_hi[j])
        u_min = np.where(zero, np.inf, au).min(axis=0)
        sm = _strip_mean(s, i, j, _strip_nodes(u_min / size[close_], 10.0, _SMOOTH_DIGITS),
                         _strip_nodes(u_min / PLATING_M, 10.0, _SMOOTH_DIGITS),
                         lambda b, rho: _smooth_part(au[:, b], zero[:, b], rho))
        m_ln, m_r = np.zeros(i.size), np.zeros(i.size)
        sing = (c != 0) | (e != 0)
        apart = np.flatnonzero(sing & ~meet[close_])
        if apart.size:
            xi, yi, wt = _strip_points(s, i[apart], *_STRIP_OUTER)
            cj, sj = np.cos(s.a[j[apart]])[:, None], np.sin(s.a[j[apart]])[:, None]
            ox, oy = xi - s.x[j[apart]][:, None], yi - s.y[j[apart]][:, None]
            phi_ln, phi_r = _rect_potentials(-ox * sj + oy * cj, ox * cj + oy * sj, s.w[j[apart]][:, None], PLATING_M)
            area = s.w[j[apart]] * PLATING_M
            m_ln[apart], m_r[apart] = phi_ln @ wt / area, phi_r @ wt / area
        memo: dict[tuple, tuple[float, float]] = {}
        for k in np.flatnonzero(sing & meet[close_]):
            corners = _strip_corners(s, int(i[k]), int(j[k]))
            key = (round(float(s.w[j[k]]) * 1e15), *np.round(corners.ravel() * 1e15).astype(np.int64).tolist())
            if key not in memo:
                memo[key] = _singular_means(corners, float(s.w[j[k]]), PLATING_M, _STRIP_TRI)
            m_ln[k], m_r[k] = memo[key]
        val[close_] = _MU_4PI * (sm - c * m_ln + e * m_r)
    out[iu, ju] = val
    out[ju, iu] = val
    selfs: dict[tuple[float, float], float] = {}
    for k in range(n):
        key = (float(s.z_hi[k] - s.z_lo[k]), float(s.w[k]))
        if key not in selfs:
            selfs[key] = bar_self(*key, PLATING_M)
        out[k, k] = selfs[key]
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
    j_port, its, res = _solve(sysm, pre, RESID_TOL, MAX_ITER, KRYLOV_MB, KRYLOV_MIN)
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
