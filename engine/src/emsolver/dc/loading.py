"""How close each piece of copper is to its current limit: current through the local width against IPC-2221.

Width. At a point of the copper the width is the diameter of the largest disc that lies inside the copper and covers the
point. In a track that is its width, in a neck between two pours the width of the neck. Copper wider than WIDTH_MAX is
judged on discs of that width: what lies further away does not carry the heat of the middle.

Current. The mean current density inside the disc (A per metre of width) times its diameter. In a straight track that is
exactly the current in it. At a corner or beside a via, where the density at one point grows without limit as the mesh gets
finer, the mean stays finite, so the result does not depend on the mesh.

Limit. IPC-2221, I = k dT^0.44 A^0.725 with A = width x thickness in mil^2, k = 0.048 on the outer layers and 0.024 inside,
for a 10 K rise. It is written for long tracks: a neck of a millimetre or two is cooled by the copper on both sides and runs
cooler than this says. It says nothing about the voltage drop, which the solve gives."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import shapely
from scipy import ndimage
from scipy.signal import fftconvolve

from .grid import LayerGrid
from ..model import Board
from .network import DcSolution, node_mask

MIL = 25.4e-6
DT_C = 10.0
K_OUTER, K_INNER = 0.048, 0.024
WIDTH_MAX = 10e-3
CELL_MIN = 0.05e-3  # a finer mesh is measured in blocks of cells of about this size: no neck is that small
REFINE_CELLS = 12.0  # a disc of fewer cells than this in radius is measured on the exact outline where it could be over
SUB = 5  # points per cell side in that measurement
QUIET = 0.02  # a layer nowhere above this share even at its peak density is not measured: its shares are upper bounds
RIDGE_TOL = 0.1  # cells: a disc that a neighbour's covers but for this much is left out; the cells' own rounding is larger
PAINT_CELLS = 200  # discs of more cells than this are painted one by one, smaller ones together
MERGE_MM = 1.0  # places over the limit closer than this are one neck


def copper_limit_a(width, thickness: float, outer: bool, dt_c: float = DT_C):
    """IPC-2221 current of copper `width` x `thickness` (m) for a rise of dt_c."""
    return (K_OUTER if outer else K_INNER) * dt_c ** 0.44 * (np.asarray(width) * thickness / (MIL * MIL)) ** 0.725


def copper_width_m(current: float, thickness: float, outer: bool, dt_c: float = DT_C) -> float:
    """The width whose limit is `current`: copper_limit_a solved for the width."""
    return (current / ((K_OUTER if outer else K_INNER) * dt_c ** 0.44)) ** (1 / 0.725) * MIL * MIL / thickness


def _disc(cells: float) -> tuple[np.ndarray, np.ndarray]:
    n = int(cells)
    j, i = np.mgrid[-n:n + 1, -n:n + 1]
    m = j * j + i * i <= cells * cells
    return j[m], i[m]


def _exact_radius(geom, x0: float, y0: float, h: float, jj: np.ndarray, ii: np.ndarray) -> np.ndarray:
    """The largest distance to the copper's outline from any of SUB x SUB points in each cell, 0 outside the copper."""
    off = (np.arange(SUB) + 0.5) / SUB
    best = np.zeros(len(jj))
    edge = shapely.boundary(geom)
    shapely.prepare(edge)
    shapely.prepare(geom)
    for a in off:
        for b in off:
            p = shapely.points(x0 + (ii + a) * h, y0 + (jj + b) * h)
            best = np.maximum(best, np.where(shapely.contains(geom, p), shapely.distance(edge, p), 0.0))
    return best


def _blocks(a: np.ndarray, k: int) -> np.ndarray:
    """Sums over k x k cells, the last ones filled up with zeros."""
    ny, nx = a.shape
    full = np.zeros((-(-ny // k) * k, -(-nx // k) * k))
    full[:ny, :nx] = a
    return full.reshape(full.shape[0] // k, k, full.shape[1] // k, k).sum(axis=(1, 3))


def layer_share(g: LayerGrid, j: np.ndarray, geom, thickness: float, outer: bool) -> tuple[np.ndarray, np.ndarray]:
    """(share of the limit, width in m) per cell of one layer, NaN where there is no copper. j: |J| in A/m, geom: the
    layer's copper."""
    cells = node_mask(g)
    if not cells.any():
        return np.full(cells.shape, np.nan), np.full(cells.shape, np.nan)
    peak = float(np.max(j[cells])) * WIDTH_MAX / float(copper_limit_a(WIDTH_MAX, thickness, outer))
    if peak < QUIET:  # at one density the share grows with the width, so the widest disc gives the most
        return (np.where(cells, j * WIDTH_MAX / float(copper_limit_a(WIDTH_MAX, thickness, outer)), np.nan),
                np.where(cells, WIDTH_MAX, np.nan))
    weight = np.where(cells, np.maximum(g.coverage, 1e-3), 0.0)
    flow = np.where(cells, j, 0.0) * weight
    k = max(1, int(CELL_MIN / g.h + 0.5))
    if k == 1:
        return _measure(cells, flow, weight, g.x0, g.y0, g.h, geom, thickness, outer)
    got = _measure(_blocks(cells, k) > 0, _blocks(flow, k), _blocks(weight, k), g.x0, g.y0, g.h * k, geom, thickness, outer)
    return tuple(np.where(cells, a.repeat(k, 0).repeat(k, 1)[:g.ny, :g.nx], np.nan) for a in got)


def _measure(on: np.ndarray, flow: np.ndarray, weight: np.ndarray, x0: float, y0: float, h: float, geom,
             thickness: float, outer: bool) -> tuple[np.ndarray, np.ndarray]:
    share, width = np.full(on.shape, np.nan), np.full(on.shape, np.nan)
    pad = np.pad(on, 1)
    r = (ndimage.distance_transform_edt(pad)[1:-1, 1:-1] - 0.5) * on  # cells, to the outline
    cap = WIDTH_MAX / 2 / h

    # ---- copper wider than WIDTH_MAX: one disc size, the mean by convolution
    wide = r >= cap
    if wide.any():
        n = int(cap)
        a, b = np.mgrid[-n:n + 1, -n:n + 1]
        k = (a * a + b * b <= cap * cap).astype(float)
        mean = fftconvolve(flow, k, "same") / np.maximum(fftconvolve(weight, k, "same"), 1e-9)
        at = np.maximum(mean, 0.0) * WIDTH_MAX / float(copper_limit_a(WIDTH_MAX, thickness, outer))

    # ---- narrower: the discs no neighbour's disc contains, small to large, so the largest over a cell stays
    ridge = on & ~wide
    for dj, di in ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)):
        other = np.pad(r, 1)[1 + dj:1 + dj + on.shape[0], 1 + di:1 + di + on.shape[1]]
        ridge &= other < r + math.hypot(dj, di) - RIDGE_TOL
    jj, ii = np.nonzero(ridge)
    rad = r[jj, ii]
    order = np.argsort(rad, kind="stable")
    jj, ii, rad = jj[order], ii[order], rad[order]
    ny, nx = on.shape
    discs = [(_disc(max(x, 0.75))) for x in np.arange(0, math.ceil(cap) + 1, 0.5)]
    bucket = np.ceil(rad * 2).astype(int)
    # sums over a disc row by row, from running sums along x: a plane full of holes has many thousand wide discs
    run_f, run_w = (np.pad(np.cumsum(x, axis=1), ((0, 0), (1, 0))) for x in (flow, weight))
    mean_j = np.zeros(len(rad))
    for b in np.unique(bucket):
        dj, di = discs[min(b, len(discs) - 1)]
        sel = np.flatnonzero(bucket == b)
        total, area = np.zeros(len(sel)), np.zeros(len(sel))
        for row in range(int(dj.min()), int(dj.max()) + 1):
            half = int(di[dj == row].max())
            a = jj[sel] + row
            ok = (a >= 0) & (a < ny)
            a = np.where(ok, a, 0)
            lo, hi = np.maximum(ii[sel] - half, 0), np.minimum(ii[sel] + half + 1, nx)
            total += (run_f[a, hi] - run_f[a, lo]) * ok
            area += (run_w[a, hi] - run_w[a, lo]) * ok
        mean_j[sel] = total / np.maximum(area, 1e-9)
    metres = 2 * np.maximum(rad, 0.5) * h
    s = mean_j * metres / copper_limit_a(metres, thickness, outer)
    # The cells give the width to about one cell. At one current density the share goes with width^0.275, so that is a few
    # percent of the share: only where it decides whether the copper is over its limit is the exact outline worth its time.
    fine = np.flatnonzero((rad < REFINE_CELLS) & (s * (1 + 1 / np.maximum(rad, 0.5)) ** 0.275 > 1))
    if len(fine):
        exact = 2 * _exact_radius(geom, x0, y0, h, jj[fine], ii[fine])
        metres[fine] = np.where(exact > 0, exact, metres[fine])
        s[fine] = mean_j[fine] * metres[fine] / copper_limit_a(metres[fine], thickness, outer)
    w = metres
    for b in np.unique(bucket):
        dj, di = discs[min(b, len(discs) - 1)]
        sel = np.flatnonzero(bucket == b)
        sel = sel[np.argsort(s[sel], kind="stable")]  # equal discs: the higher share stays
        if len(dj) > PAINT_CELLS:
            n = int(dj.max())
            full = np.zeros((2 * n + 1, 2 * n + 1), bool)
            full[dj + n, di + n] = True
            for q in sel:
                y, x = jj[q] - n, ii[q] - n
                box = slice(max(y, 0), y + 2 * n + 1), slice(max(x, 0), x + 2 * n + 1)
                m = full[max(-y, 0):ny - y, max(-x, 0):nx - x]
                np.copyto(share[box], s[q], where=m)
                np.copyto(width[box], w[q], where=m)
            continue
        for part in np.array_split(sel, max(1, len(sel) * len(dj) // 4_000_000 + 1)):
            a, c = jj[part, None] + dj, ii[part, None] + di
            ok = (a >= 0) & (a < ny) & (c >= 0) & (c < nx)
            rows = np.broadcast_to(np.arange(len(part))[:, None], a.shape)
            share[a[ok], c[ok]] = s[part][rows[ok]]
            width[a[ok], c[ok]] = w[part][rows[ok]]
    if wide.any():
        d, (nj, ni) = ndimage.distance_transform_edt(~wide, return_indices=True)
        cover = d <= cap
        share[cover], width[cover] = at[nj[cover], ni[cover]], WIDTH_MAX
    left = on & np.isnan(share)
    if left.any():
        metres = 2 * np.maximum(r[left], 0.5) * h
        share[left], width[left] = flow[left] / weight[left] * metres / copper_limit_a(metres, thickness, outer), metres
    share[~on] = width[~on] = np.nan
    return share, width


def copper_share(board: Board, s: DcSolution, copper: dict) -> list[tuple[np.ndarray, np.ndarray]]:
    """layer_share of every layer of a solution, float32. copper: geometry.net_copper of its net."""
    ends = {board.stackup.copper[0].name, board.stackup.copper[-1].name}

    def one(k: int):
        g = s.grids[k]
        a, b = layer_share(g, s.j[k], copper[g.layer], board.stackup.layer(g.layer).thickness, g.layer in ends)
        return a.astype(np.float32), b.astype(np.float32)

    return [one(k) for k in range(len(s.grids))]  # threads make it slower: many small steps that wait for each other


@dataclass(frozen=True)
class Neck:
    """A place where the copper is over its current limit, at its worst point."""
    layer: str
    x: float  # m
    y: float
    width: float  # m
    current: float  # A
    limit: float  # A
    share: float
    needed: float  # m: the width whose limit is the current


def necks(board: Board, s: DcSolution, above: float = 1.0) -> list[Neck]:
    """Every separate place whose share is over `above`, the worst first."""
    ends = {board.stackup.copper[0].name, board.stackup.copper[-1].name}
    out = []
    for g, (share, width) in zip(s.grids, s.loading or []):
        over = np.nan_to_num(share, nan=0.0) > above
        if not over.any():
            continue
        t, outer = board.stackup.layer(g.layer).thickness, g.layer in ends
        near = ndimage.distance_transform_edt(~over) * g.h <= MERGE_MM * 0.5e-3
        labels, n = ndimage.label(near, structure=np.ones((3, 3)))
        for j, i in ndimage.maximum_position(np.where(over, share, 0.0), labels, range(1, n + 1)):
            w, k = float(width[j, i]), float(share[j, i])
            limit = float(copper_limit_a(w, t, outer))
            out.append(Neck(g.layer, g.x0 + (i + 0.5) * g.h, g.y0 + (j + 0.5) * g.h, w, k * limit, limit, k,
                            copper_width_m(k * limit, t, outer)))
    return sorted(out, key=lambda x: -x.share)


# ---- maps of several nets on one grid --------------------------------------------------------------------------------

MAP_CELLS = 1600  # cells on the longer side of a map of several nets
VIA_SHOWN = 0.35e-3  # radius a via is drawn with at least, so that it can be seen on a whole board


@dataclass(frozen=True)
class LayerMap:
    """Values on one layer of one net: NaN where the net has no copper."""
    layer: str
    x0: float
    y0: float
    h: float
    values: np.ndarray


def current_maps(s: DcSolution) -> list[LayerMap]:
    return [LayerMap(g.layer, g.x0, g.y0, g.h, share) for g, (share, _) in zip(s.grids, s.loading or [])]


def drop_maps(s: DcSolution) -> list[LayerMap]:
    return [LayerMap(g.layer, g.x0, g.y0, g.h, s.drop_map(k).astype(np.float32)) for k, g in enumerate(s.grids)]


def merge_maps(maps: list[LayerMap], discs: list[tuple[float, float, float, float]] = ()) -> LayerMap | None:
    """The maps (all of one layer) on one grid, each cell the largest value of any map in it, with the discs
    (x, y, radius, value) on top, small values first. None without copper."""
    maps = [m for m in maps if np.isfinite(m.values).any()]
    if not maps:
        return None
    x0, y0 = min(m.x0 for m in maps), min(m.y0 for m in maps)
    x1 = max(m.x0 + m.h * m.values.shape[1] for m in maps)
    y1 = max(m.y0 + m.h * m.values.shape[0] for m in maps)
    h = max(min(m.h for m in maps), max(x1 - x0, y1 - y0) / MAP_CELLS)
    nx, ny = max(1, math.ceil((x1 - x0) / h - 1e-9)), max(1, math.ceil((y1 - y0) / h - 1e-9))
    out = np.full((ny, nx), -np.inf, np.float32)
    for m in maps:
        my, mx = m.values.shape
        v = np.where(np.isfinite(m.values), m.values, -np.inf)
        if m.h > h:  # coarser than the map: every cell of the map takes the value under its centre
            i = np.floor((x0 + (np.arange(nx) + 0.5) * h - m.x0) / m.h).astype(int)
            j = np.floor((y0 + (np.arange(ny) + 0.5) * h - m.y0) / m.h).astype(int)
            a, b = np.flatnonzero((j >= 0) & (j < my)), np.flatnonzero((i >= 0) & (i < mx))
            out[np.ix_(a, b)] = np.maximum(out[np.ix_(a, b)], v[np.ix_(j[a], i[b])])
        else:  # finer: no peak is lost
            jj, ii = np.nonzero(np.isfinite(v))
            j = np.minimum(((m.y0 + (jj + 0.5) * m.h - y0) / h).astype(int), ny - 1)
            i = np.minimum(((m.x0 + (ii + 0.5) * m.h - x0) / h).astype(int), nx - 1)
            np.maximum.at(out, (j, i), v[jj, ii])
    for x, y, r, value in sorted(discs, key=lambda d: d[3]):
        i0, i1 = max(0, int((x - r - x0) / h)), min(nx, int((x + r - x0) / h) + 1)
        j0, j1 = max(0, int((y - r - y0) / h)), min(ny, int((y + r - y0) / h) + 1)
        if i0 >= i1 or j0 >= j1:
            continue
        dx, dy = x0 + (np.arange(i0, i1) + 0.5) * h - x, y0 + (np.arange(j0, j1) + 0.5) * h - y
        out[j0:j1, i0:i1][dx[None, :] ** 2 + dy[:, None] ** 2 <= r * r] = value
    return LayerMap(maps[0].layer, x0, y0, h, np.where(np.isfinite(out), out, np.nan).astype(np.float32))


def via_discs(board: Board, vias, limits: list[float | None], layer: str) -> list[tuple[float, float, float, float]]:
    """(x, y, radius, share of the limit) of every barrel that crosses `layer`, by its most loaded segment."""
    st = board.stackup
    li, worst = st.index(layer), {}
    span: dict[str, list[int]] = {}
    for v, lim in zip(vias, limits):
        if not v.connected or not lim:
            continue
        a, b = st.index(v.from_layer), st.index(v.to_layer)
        lo, hi = span.setdefault(v.name, [a, b])
        span[v.name] = [min(lo, a), max(hi, b)]
        k = abs(v.current) / lim
        if v.name not in worst or k > worst[v.name][1]:
            worst[v.name] = (v, k)
    out = []
    for name, (v, k) in worst.items():
        if span[name][0] <= li <= span[name][1]:
            r = board.vias[int(name[4:])].diameter / 2 if name.startswith("via ") else 0.0
            out.append((v.x, v.y, max(r, VIA_SHOWN), k))
    return out


def layer_peaks(board: Board, maps: list[LayerMap], vias, limits: list[float | None]) -> list[dict]:
    """[{layer, max_share}] in stackup order: the highest share of a current limit, copper or via, on each layer."""
    out = []
    for c in board.stackup.copper:
        peak = [float(np.nanmax(m.values)) for m in maps if m.layer == c.name and np.isfinite(m.values).any()]
        if peak:
            out.append({"layer": c.name, "max_share": max([*peak, *(d[3] for d in via_discs(board, vias, limits, c.name))])})
    return out
