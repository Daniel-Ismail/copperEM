"""Area-coverage rasterisation of copper polygons onto a square cell grid.

Scanline fill with the even-odd rule: `sub` horizontal sample lines per cell row, and exact
interval coverage along x on each line. A line misses nothing wider than the line spacing
h/sub, so callers choose sub from the thinnest feature (see network.choose_sub).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class LayerGrid:
    layer: str
    x0: float
    y0: float
    h: float
    nx: int
    ny: int
    coverage: np.ndarray  # float32, shape (ny, nx), copper fraction of each cell in [0, 1]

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


def rasterize(poly, bounds: tuple[float, float, float, float], h: float, sub: int = 4, layer: str = "") -> LayerGrid:
    """Copper coverage of each h x h cell of the grid anchored at (bounds[0], bounds[1])."""
    x0, y0 = bounds[0], bounds[1]
    nx, ny = grid_shape(bounds, h)
    cov = np.zeros((ny, nx), dtype=np.float64)
    e = _edges(poly)
    e = e[e[:, 1] != e[:, 3]]  # horizontal edges never cross a scanline
    if len(e):
        dy = h / sub
        ymin = np.minimum(e[:, 1], e[:, 3])
        ymax = np.maximum(e[:, 1], e[:, 3])
        # scanline k sits at y0 + (k + 0.5) dy; an edge owns lines with ymin <= y < ymax
        kmin = np.ceil((ymin - y0) / dy - 0.5).astype(np.int64)
        kmax = np.ceil((ymax - y0) / dy - 0.5).astype(np.int64) - 1
        kmin = np.maximum(kmin, 0)
        kmax = np.minimum(kmax, ny * sub - 1)
        cnt = np.maximum(kmax - kmin + 1, 0)
        if cnt.sum():
            idx = np.repeat(np.arange(len(e)), cnt)
            start = np.repeat(np.cumsum(cnt) - cnt, cnt)
            k = kmin[idx] + (np.arange(cnt.sum()) - start)
            ys = y0 + (k + 0.5) * dy
            xa, ya, xb, yb = e[idx, 0], e[idx, 1], e[idx, 2], e[idx, 3]
            xs = xa + (ys - ya) * (xb - xa) / (yb - ya)
            order = np.lexsort((xs, k))
            k, xs = k[order], xs[order]
            if len(k) % 2 or np.any(k[0::2] != k[1::2]):
                raise ValueError("rasterize: open polygon ring (odd number of crossings on a scanline)")
            r = k[0::2] // sub
            ua = np.clip((xs[0::2] - x0) / h, 0, nx)
            ub = np.clip((xs[1::2] - x0) / h, 0, nx)
            keep = ub > ua
            r, ua, ub = r[keep], ua[keep], ub[keep]
            ia = np.minimum(np.floor(ua).astype(np.int64), nx - 1)
            ib = np.minimum(np.floor(ub).astype(np.int64), nx - 1)
            same = ia == ib
            np.add.at(cov, (r[same], ia[same]), ub[same] - ua[same])
            d = ~same
            np.add.at(cov, (r[d], ia[d]), (ia[d] + 1) - ua[d])
            np.add.at(cov, (r[d], ib[d]), ub[d] - ib[d])
            full = np.zeros((ny, nx + 1), dtype=np.float64)
            np.add.at(full, (r[d], ia[d] + 1), 1.0)
            np.add.at(full, (r[d], ib[d]), -1.0)
            cov += np.cumsum(full, axis=1)[:, :nx]
            cov /= sub
    return LayerGrid(layer, x0, y0, h, nx, ny, np.clip(cov, 0.0, 1.0).astype(np.float32))
