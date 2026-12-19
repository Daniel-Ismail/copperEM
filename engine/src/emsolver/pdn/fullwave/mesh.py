"""Rectilinear graded FDTD mesh for the full-wave model (spec §6.3).

Fixed lines first, then graded filling:
- x, y: the board outline's extent and its long axis-parallel edges; the same for every copper polygon (plate edges,
  slots, a region's cut: edges of MIN_EDGE_M or more, and the extent of each polygon that large); both faces of every
  via prism, and of its square antipad when it runs through the stack (geometry.py: with lines on both, no staircase
  of a plane can touch the via); every strap edge; every port box face.
- z: every copper face and dielectric interface, the strap levels and port box faces.
- an air margin of max(AIR_MARGIN_M, lambda0 / 20 at f_top) on every side, closed by the writer's MUR boundaries.
x and y lines closer than min_space are merged into their mean (each via would otherwise add lines across the whole
board, §6.3), so no two x or y lines end up closer than min_space. The stack's z lines are never merged: a 17 um inner
layer merged into one line would move a plate and change a 75 um cavity by over 10 %.

Then every cell is split until it is at most lambda / 20 at f_top in the highest eps_r (all axes), a dielectric layer's
cells at most a third of its thickness (>= 3 cells across it), and neighbouring cells differ by at most RATIO: the
largest offending cell is filled first with cells growing geometrically from its neighbours, the number of cells
chosen to keep every ratio as small as it can be. New cells are never below min_space (x, y) or below a third of the
thinnest dielectric (z), so where fixed lines sit closer than that a ratio above RATIO can remain. Deterministic: the
same model gives the same lines to the bit.

Units: m (the model's)."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ...constants import C0
from . import FullwaveError
from .geometry import FwModel, antipad_half

RATIO = 1.5  # max ratio of neighbouring cells
LAMBDA_DIV = 20  # max cell: lambda / 20 at f_top in the highest eps_r
MIN_EDGE_M = 1e-3  # copper edges (axis-parallel) at least this long, and polygons at least this large, set lines
AIR_MARGIN_M = 10e-3  # air around the board, at least (lambda0 / 20 at f_top when larger)
CELLS_PER_DIELECTRIC = 3
_GROWTH = RATIO ** 0.75  # growth of a filled run: leaves room (RATIO / _GROWTH) to fit it to its gap
_AXIS_TOL = 1e-9  # an edge whose ends differ by less than this in x (y) is parallel to y (x)
_Z_MERGE = 1e-9  # z lines this close are one line (only coincident faces)
_MAX_SPLITS = 200_000


@dataclass(frozen=True)
class FwMesh:
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray

    @property
    def cells(self) -> int:
        """FDTD cells as openEMS counts them ("FDTD simulation size: nx x ny x nz --> cells"): one per mesh node."""
        return len(self.x) * len(self.y) * len(self.z)


def _polygon_lines(geom, min_len: float, xs: list, ys: list, all_edges: bool = False) -> None:
    """Lines at the axis-parallel edges of every polygon of `geom` (exterior and holes) at least min_len long (every
    one with all_edges), and at the extent of each polygon at least min_len across (each one with all_edges)."""
    for poly in getattr(geom, "geoms", [geom]):
        if poly.is_empty:
            continue
        x0, y0, x1, y1 = poly.bounds
        if all_edges or max(x1 - x0, y1 - y0) >= min_len:
            xs += [x0, x1]
            ys += [y0, y1]
        for ring in (poly.exterior, *poly.interiors):
            c = np.asarray(ring.coords)
            dx, dy = np.abs(np.diff(c[:, 0])), np.abs(np.diff(c[:, 1]))
            lim = 0.0 if all_edges else min_len
            vert = (dx <= _AXIS_TOL) & (dy >= lim) & (dy > 0)
            horz = (dy <= _AXIS_TOL) & (dx >= lim) & (dx > 0)
            xs += list((c[:-1, 0][vert] + c[1:, 0][vert]) / 2)
            ys += list((c[:-1, 1][horz] + c[1:, 1][horz]) / 2)


def _fixed_lines(m: FwModel) -> tuple[list[float], list[float], list[float]]:
    xs: list[float] = []
    ys: list[float] = []
    zs: list[float] = []
    _polygon_lines(m.outline, MIN_EDGE_M, xs, ys)
    for _, g, z0, z1 in m.metals:
        _polygon_lines(g, MIN_EDGE_M, xs, ys)
        zs += [z0, z1]
    for z0, z1, _, _ in m.dielectrics:
        zs += [z0, z1]
    stack = (min(zs), max(zs)) if zs else (0.0, 0.0)
    for x, y, s, z0, z1 in m.vias:
        halves = [s / 2]
        if min(z1, stack[1]) - max(z0, stack[0]) > _AXIS_TOL:  # a barrel through the stack, not a strap post
            halves.append(antipad_half(s))
        for h in halves:
            xs += [x - h, x + h]
            ys += [y - h, y + h]
        zs += [z0, z1]
    for _, g, z in m.straps:
        _polygon_lines(g, 0.0, xs, ys, all_edges=True)
        zs.append(z)
    for _, (x0, y0, z0, x1, y1, z1), _ in m.ports:
        xs += [x0, x1]
        ys += [y0, y1]
        zs += [z0, z1]
    return xs, ys, zs


def _merge(values: list[float], min_space: float) -> np.ndarray:
    """Sorted lines with every run of lines less than min_space apart (chained) replaced by its mean: the means of
    two runs are at least min_space apart."""
    v = np.unique(np.asarray(values, dtype=float))
    if v.size < 2:
        return v
    breaks = np.flatnonzero(np.diff(v) >= min_space) + 1
    return np.array([run.mean() for run in np.split(v, breaks)])


def _fill(d: float, a: float, b: float, cap: float, floor: float) -> np.ndarray:
    """Sizes (summing to d, each in [floor, cap]) of the cells that replace a cell of size d between neighbour cells
    a (left) and b (right) (math.inf at the domain's ends): runs growing by _GROWTH from both neighbours, capped,
    scaled to fit, with the number of cells that keeps the largest neighbour ratio lowest."""
    n_lo = max(2, math.ceil(d / cap - 1e-9))
    n_hi = max(2, math.floor(d / floor + 1e-9))
    best, best_cost = None, math.inf
    for n in range(n_lo, n_hi + 1):
        k = np.arange(1, n + 1, dtype=float)
        with np.errstate(over="ignore"):
            u = np.minimum(cap, np.minimum(a * _GROWTH ** k, b * _GROWTH ** (n + 1 - k)))
        total = u.sum()
        c = u * (d / total)
        if c.max() <= cap * (1 + 1e-9) and c.min() >= floor * (1 - 1e-9):
            seq = np.array([v for v in (a, *c, b) if math.isfinite(v)])
            cost = float(np.max(np.maximum(seq[1:] / seq[:-1], seq[:-1] / seq[1:])))
            if cost < best_cost - 1e-12:
                best, best_cost = c, cost
        if total >= 2 * d:  # more cells only shrink them further
            break
    if best is None:
        n = min(max(n_lo, 2), n_hi)
        best = np.full(n, d / n)
    return best


def _graded(fixed: np.ndarray, caps, floor: float) -> np.ndarray:
    """Split cells of `fixed` (sorted lines) until each is within its cap (caps(lo, hi) -> per-cell max size) and at
    most RATIO times each neighbour, largest offending cell first; cells below 2 floor are left as they are."""
    lines = np.asarray(fixed, dtype=float)
    for _ in range(_MAX_SPLITS):
        d = np.diff(lines)
        if d.size == 0:
            break
        cap = caps(lines[:-1], lines[1:])
        lim = cap.copy()
        lim[1:] = np.minimum(lim[1:], RATIO * d[:-1])
        lim[:-1] = np.minimum(lim[:-1], RATIO * d[1:])
        bad = (d > lim * (1 + 1e-9)) & (d >= 2 * floor)
        if not bad.any():
            break
        i = int(np.argmax(np.where(bad, d, -1.0)))
        a = d[i - 1] if i > 0 else math.inf
        b = d[i + 1] if i + 1 < d.size else math.inf
        cells = _fill(float(d[i]), float(a), float(b), float(cap[i]), floor)
        inner = lines[i] + np.cumsum(cells)[:-1]
        lines = np.concatenate([lines[: i + 1], inner, lines[i + 1:]])
    return lines


def build_mesh(m: FwModel, f_top: float, cell_cap: int = 20_000_000, min_space: float | None = None) -> FwMesh:
    """The mesh of `m` for a run up to f_top (Hz) (module docstring), its lines merged at m.min_space (the resolution
    build_fw_model checked the stacked straps at; MIN_SPACE_M, 20 um, by default). Raises FullwaveError when it has
    more than cell_cap cells (FwMesh.cells), or when a min_space other than the model's is asked for (build the model
    at that min_space instead)."""
    if min_space is None:
        min_space = m.min_space
    elif not math.isclose(min_space, m.min_space, rel_tol=1e-9, abs_tol=0.0):
        raise FullwaveError(f"a mesh at a min_space of {min_space * 1e6:.3g} um for a model whose straps were checked "
                            f"at {m.min_space * 1e6:.3g} um: build the model at the mesh's min_space")
    eps_max = max([1.0, *(e for _, _, e, _ in m.dielectrics)])
    h = C0 / (f_top * math.sqrt(eps_max)) / LAMBDA_DIV
    margin = max(AIR_MARGIN_M, C0 / f_top / LAMBDA_DIV)
    xs, ys, zs = _fixed_lines(m)
    xs += [min(xs) - margin, max(xs) + margin]
    ys += [min(ys) - margin, max(ys) + margin]
    zs += [min(zs) - margin, max(zs) + margin]

    def flat(lo, hi):
        return np.full(lo.shape, h)

    x = _graded(_merge(xs, min_space), flat, min_space)
    y = _graded(_merge(ys, min_space), flat, min_space)

    layers = sorted((z0, z1) for z0, z1, _, _ in m.dielectrics if z1 > z0)

    def z_caps(lo, hi):
        mid = (lo + hi) / 2
        cap = np.full(lo.shape, h)
        for z0, z1 in layers:
            inside = (mid > z0) & (mid < z1)
            cap[inside] = np.minimum(cap[inside], (z1 - z0) / CELLS_PER_DIELECTRIC)
        return cap

    thinnest = min((z1 - z0 for z0, z1 in layers), default=math.inf)
    z = _graded(_merge(zs, _Z_MERGE), z_caps, min(min_space, 0.999 * thinnest / CELLS_PER_DIELECTRIC))
    mesh = FwMesh(x, y, z)
    if mesh.cells > cell_cap:
        raise FullwaveError(f"the full-wave mesh would have {len(x)} x {len(y)} x {len(z)} lines = {mesh.cells:,} "
                            f"cells, over the cap of {cell_cap:,} cells: pick a region or a coarser mesh")
    return mesh
