"""Area-coverage and face-length rasterisation of copper polygons onto a square cell grid.

Scanline core with the even-odd rule: exact copper intervals along x on horizontal sample lines.

* Coverage: `sub` sample lines per cell row; a line misses nothing wider than the line spacing
  h/sub, so callers choose sub from the thinnest feature (see network.choose_sub).
* Face lengths: the copper length on every cell face, measured exactly on the face lines
  themselves (horizontal faces directly, vertical faces on the transposed polygon). Each face is
  sampled just above and just below the line and the smaller length is kept, so a copper edge
  lying exactly on a face does not count as copper on the face. The network uses these for the
  link conductances (cut-cell finite volumes, see network.py).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

FACE_EPS = 1e-6  # face sample offset, in cells


@dataclass(frozen=True)
class LayerGrid:
    layer: str
    x0: float
    y0: float
    h: float
    nx: int
    ny: int
    coverage: np.ndarray  # float32, shape (ny, nx), copper fraction of each cell in [0, 1]
    fx: np.ndarray | None = None  # float32 (ny, nx - 1): copper length / h on the face between (j, i) and (j, i + 1)
    fy: np.ndarray | None = None  # float32 (ny - 1, nx): copper length / h on the face between (j, i) and (j + 1, i)

    def centers(self) -> tuple[np.ndarray, np.ndarray]:
        return (self.x0 + (np.arange(self.nx) + 0.5) * self.h, self.y0 + (np.arange(self.ny) + 0.5) * self.h)


def grid_shape(bounds: tuple[float, float, float, float], h: float) -> tuple[int, int]:
    x0, y0, x1, y1 = bounds
    nx = max(1, int(math.ceil((x1 - x0) / h - 1e-9)))
    ny = max(1, int(math.ceil((y1 - y0) / h - 1e-9)))
    return nx, ny


def _edges(poly) -> np.ndarray:
    rings = []
    geoms = getattr(poly, "geoms", [poly])
    for g in geoms:
        if g.is_empty or g.geom_type != "Polygon":
            continue
        for ring in (g.exterior, *g.interiors):
            c = np.asarray(ring.coords, dtype=np.float64)
            if len(c) >= 2:
                rings.append(np.hstack([c[:-1], c[1:]]))
    return np.vstack(rings) if rings else np.zeros((0, 4))


def _intervals(e: np.ndarray, y_first: float, dy: float, n_lines: int):
    """Copper intervals on the lines y = y_first + k dy, k = 0 .. n_lines - 1 (even-odd rule).
    Returns (k, xa, xb) arrays, one entry per interval."""
    e = e[e[:, 1] != e[:, 3]]  # horizontal edges never cross a scanline
    empty = (np.zeros(0, np.int64), np.zeros(0), np.zeros(0))
    if not len(e):
        return empty
    ymin = np.minimum(e[:, 1], e[:, 3])
    ymax = np.maximum(e[:, 1], e[:, 3])
    # an edge owns the lines with ymin <= y < ymax
    kmin = np.maximum(np.ceil((ymin - y_first) / dy).astype(np.int64), 0)
    kmax = np.minimum(np.ceil((ymax - y_first) / dy).astype(np.int64) - 1, n_lines - 1)
    cnt = np.maximum(kmax - kmin + 1, 0)
    if not cnt.sum():
        return empty
    idx = np.repeat(np.arange(len(e)), cnt)
    start = np.repeat(np.cumsum(cnt) - cnt, cnt)
    k = kmin[idx] + (np.arange(cnt.sum()) - start)
    ys = y_first + k * dy
    xa, ya, xb, yb = e[idx, 0], e[idx, 1], e[idx, 2], e[idx, 3]
    xs = xa + (ys - ya) * (xb - xa) / (yb - ya)
    order = np.lexsort((xs, k))
    k, xs = k[order], xs[order]
    if len(k) % 2 or np.any(k[0::2] != k[1::2]):
        raise ValueError("rasterize: open polygon ring (odd number of crossings on a scanline)")
    return k[0::2], xs[0::2], xs[1::2]


def _column_lengths(rows: np.ndarray, xa: np.ndarray, xb: np.ndarray, x0: float, h: float, n_rows: int,
                    nx: int) -> np.ndarray:
    """(n_rows, nx): summed interval length inside each column [x0 + i h, x0 + (i + 1) h], in units of h."""
    out = np.zeros((n_rows, nx), dtype=np.float64)
    ua = np.clip((xa - x0) / h, 0, nx)
    ub = np.clip((xb - x0) / h, 0, nx)
    keep = ub > ua
    r, ua, ub = rows[keep], ua[keep], ub[keep]
    ia = np.minimum(np.floor(ua).astype(np.int64), nx - 1)
    ib = np.minimum(np.floor(ub).astype(np.int64), nx - 1)
    same = ia == ib
    np.add.at(out, (r[same], ia[same]), ub[same] - ua[same])
    d = ~same
    np.add.at(out, (r[d], ia[d]), (ia[d] + 1) - ua[d])
    np.add.at(out, (r[d], ib[d]), ub[d] - ib[d])
    full = np.zeros((n_rows, nx + 1), dtype=np.float64)
    np.add.at(full, (r[d], ia[d] + 1), 1.0)
    np.add.at(full, (r[d], ib[d]), -1.0)
    out += np.cumsum(full, axis=1)[:, :nx]
    return out


def _face_lengths(e: np.ndarray, x0: float, y0: float, h: float, nx: int, ny: int) -> np.ndarray:
    """(ny + 1, nx): copper length / h on the horizontal face lines y = y0 + j h."""
    eps = FACE_EPS * h
    lo = _column_lengths(*_intervals(e, y0 - eps, h, ny + 1), x0, h, ny + 1, nx)
    hi = _column_lengths(*_intervals(e, y0 + eps, h, ny + 1), x0, h, ny + 1, nx)
    return np.minimum(lo, hi)


def rasterize(poly, bounds: tuple[float, float, float, float], h: float, sub: int = 4, layer: str = "") -> LayerGrid:
    """Copper coverage of each h x h cell of the grid anchored at (bounds[0], bounds[1]), and the
    copper length on each interior cell face."""
    x0, y0 = bounds[0], bounds[1]
    nx, ny = grid_shape(bounds, h)
    e = _edges(poly)
    dy = h / sub
    k, xa, xb = _intervals(e, y0 + 0.5 * dy, dy, ny * sub)
    cov = _column_lengths(k // sub, xa, xb, x0, h, ny, nx) / sub
    hf = _face_lengths(e, x0, y0, h, nx, ny)  # horizontal faces
    vf = _face_lengths(e[:, [1, 0, 3, 2]], y0, x0, h, ny, nx).T  # vertical faces, (ny, nx + 1)
    f32 = np.float32
    return LayerGrid(layer, x0, y0, h, nx, ny, np.clip(cov, 0.0, 1.0).astype(f32),
                     np.clip(vf[:, 1:-1], 0.0, 1.0).astype(f32), np.clip(hf[1:-1], 0.0, 1.0).astype(f32))
