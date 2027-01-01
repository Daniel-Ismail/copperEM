"""Cells that hold more than one piece of copper.

Two pieces of a net closer together than a cell can share that cell. With one node per cell they would be joined there, at
every cell size larger than the gap: a slit across a plane would vanish from the result, and halving the cells would not
show it. So such a cell gets one node per piece, and the copper on its faces is shared out between them: a link then
joins two pieces only where they really meet on the face. (Gaps of 1 um or
less are closed before, in geometry.net_copper: rounding in the file, not copper that can be etched apart.)

A cell can hold several pieces only if the outline crosses its border four times or more. Those cells are found from the
outline's crossings with the grid lines, and only their copper is cut out and taken apart.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import shapely

from .grid import FACE_EPS, LayerGrid, _edges, _intervals

SIDES = ("left", "right", "low", "high")
TOUCH = 1e-6  # of a cell: closer to a face line than this is on it
TILE = 64  # cells cut from one part of the outline at a time


@dataclass
class Split:
    """The cells taken apart, over all layers of a network."""
    n_cells: int
    cell_of: np.ndarray  # raw node (cells, then the extra pieces) -> its cell's raw node
    share: np.ndarray  # raw node -> its part of the cell's copper
    pieces: dict[int, list[tuple[int, object]]] = field(default_factory=dict)  # cell -> (raw node, polygon) per piece
    contact: dict[tuple[int, str], list[tuple[int, float, float]]] = field(default_factory=dict)
    # ^ (cell, side) -> (raw node, from, to) along the face, m

    def node_at(self, cell: int, geom) -> int:
        """The piece of `cell` that `geom` (a pad, a via's centre) is on; the cell itself when it is whole."""
        if cell not in self.pieces:
            return cell
        return min(self.pieces[cell], key=lambda p: (-p[1].intersection(geom).area, p[1].distance(geom)))[0]


def _crossings(e: np.ndarray, x0: float, y0: float, h: float, nx: int, ny: int) -> np.ndarray:
    """(ny, nx): how often the outline crosses the two horizontal faces of each cell, just inside the cell."""
    out = np.zeros((ny, nx), dtype=np.int64)
    for at in (FACE_EPS, 1 - FACE_EPS):
        k, xa, xb = _intervals(e, y0 + at * h, h, ny)
        for x in (xa, xb):
            i = np.floor((x - x0) / h).astype(np.int64)
            ok = (i >= 0) & (i < nx)
            np.add.at(out, (k[ok], i[ok]), 1)
    return out


def _cut_out(poly, boxes: np.ndarray, b: np.ndarray, out: np.ndarray, which: np.ndarray) -> None:
    """out[which] = poly inside each box; the outline is halved until few boxes share a part of it."""
    if len(which) <= TILE:
        out[which] = shapely.intersection(boxes[which], poly)
        return
    c = b[which]
    a = int(np.ptp(c[:, 1]) > np.ptp(c[:, 0]))
    low = c[:, a] <= np.median(c[:, a])
    if low.all():
        low = c[:, a] < c[:, a].max()
    for part in ((which[low], which[~low]) if 0 < low.sum() < len(low) else (which[: len(which) // 2], which[len(which) // 2:])):
        q = b[part]
        _cut_out(poly.intersection(shapely.box(q[:, 0].min(), q[:, 1].min(), q[:, 2].max(), q[:, 3].max())), boxes, b, out,
                 part)


def split_cells(polys: list, grids: list[LayerGrid], node_index: np.ndarray, min_face: float) -> Split:
    """Take apart every node cell that holds two or more pieces of copper reaching its border (min_face, in cells, or
    more of it). The piece nearest to the cell's centre keeps the cell's node; the others get nodes after the cells'."""
    n = int(node_index.max()) + 1
    s = Split(n, np.arange(n), np.ones(n))
    extra_cell: list[int] = []
    extra_share: list[float] = []
    for li, (poly, g) in enumerate(zip(polys, grids)):
        e = _edges(poly)
        if not len(e):
            continue
        cuts = _crossings(e, g.x0, g.y0, g.h, g.nx, g.ny) + _crossings(e[:, [1, 0, 3, 2]], g.y0, g.x0, g.h, g.ny, g.nx).T
        j, i = np.nonzero((cuts >= 4) & (node_index[li] >= 0))
        if not len(j):
            continue
        b = np.stack([g.x0 + i * g.h, g.y0 + j * g.h, g.x0 + (i + 1) * g.h, g.y0 + (j + 1) * g.h], 1)
        boxes = shapely.box(*b.T)
        got = np.empty(len(j), dtype=object)
        _cut_out(poly, boxes, b, got, np.arange(len(j)))
        parts, of = shapely.get_parts(got, return_index=True)
        flat = shapely.get_type_id(parts) == 3
        parts, of = parts[flat], of[flat]
        several = np.bincount(of, minlength=len(j))[of] > 1
        parts, of = parts[several], of[several]
        if not len(parts):
            continue
        # the copper each piece has on each side of its cell: outline edges that lie on the side
        xy, piece = shapely.get_coordinates(shapely.get_exterior_ring(parts), return_index=True)
        same = piece[1:] == piece[:-1]
        p, a, z = piece[:-1][same], xy[:-1][same], xy[1:][same]
        tol, touching = TOUCH * g.h, {}
        for side, (axis, edge) in zip(SIDES, ((0, 0), (0, 2), (1, 1), (1, 3))):
            at = b[of[p], edge]
            on = (np.abs(a[:, axis] - at) < tol) & (np.abs(z[:, axis] - at) < tol)
            u, v = a[on, 1 - axis], z[on, 1 - axis]
            for q, lo, hi in zip(p[on].tolist(), np.minimum(u, v).tolist(), np.maximum(u, v).tolist()):
                touching.setdefault(q, []).append((side, lo, hi))
        centre = shapely.points((b[of, 0] + b[of, 2]) / 2, (b[of, 1] + b[of, 3]) / 2)
        away, area = shapely.distance(parts, centre), shapely.area(parts)
        cells: dict[int, list[int]] = {}
        for q in range(len(parts)):
            if sum(hi - lo for _, lo, hi in touching.get(q, [])) >= min_face * g.h:
                cells.setdefault(int(of[q]), []).append(q)
        for c, qs in cells.items():
            if len(qs) < 2:
                continue
            cell = int(node_index[li, j[c], i[c]])
            total = sum(area[q] for q in qs)
            qs.sort(key=lambda q: (away[q], -area[q]))
            s.pieces[cell] = []
            for k, q in enumerate(qs):
                if k:
                    node = n + len(extra_cell)
                    extra_cell.append(cell)
                    extra_share.append(area[q] / total)
                else:
                    node = cell
                    s.share[cell] = area[q] / total
                s.pieces[cell].append((node, parts[q]))
                for side, lo, hi in touching[q]:
                    s.contact.setdefault((cell, side), []).append((node, lo, hi))
    s.cell_of = np.concatenate([s.cell_of, np.array(extra_cell, dtype=np.int64)])
    s.share = np.concatenate([s.share, np.array(extra_share)])
    return s


def split_links(s: Split, a: np.ndarray, b: np.ndarray, g: np.ndarray, x_link: np.ndarray
                ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """The in-plane links a - b (b right of a where x_link, else above it) with conductances g, between pieces instead of
    cells. Returns (a, b, g, index of the face each link crosses); the links of one face add up to its conductance."""
    face = np.arange(len(a))
    if not s.pieces:
        return a, b, g, face
    hit = np.zeros(s.n_cells, dtype=bool)
    hit[list(s.pieces)] = True
    todo = hit[a] | hit[b]
    na, nb, ng, nf = [], [], [], []
    for f in np.flatnonzero(todo).tolist():
        ca, cb = int(a[f]), int(b[f])
        sa, sb = ("right", "left") if x_link[f] else ("high", "low")
        pa = s.contact.get((ca, sa), []) if hit[ca] else [(ca, -np.inf, np.inf)]
        pb = s.contact.get((cb, sb), []) if hit[cb] else [(cb, -np.inf, np.inf)]
        shared: dict[tuple[int, int], float] = {}
        for p, lo, hi in pa:
            for q, lo2, hi2 in pb:
                if (length := min(hi, hi2) - max(lo, lo2)) > 0:
                    shared[p, q] = shared.get((p, q), 0.0) + length
        total = sum(shared.values())
        for (p, q), length in shared.items():
            na.append(p)
            nb.append(q)
            ng.append(g[f] * length / total)
            nf.append(f)
    keep = ~todo
    return (np.concatenate([a[keep], np.array(na, dtype=np.int64)]), np.concatenate([b[keep], np.array(nb, dtype=np.int64)]),
            np.concatenate([g[keep], np.array(ng, dtype=np.float64)]), np.concatenate([face[keep], np.array(nf, dtype=np.int64)]))
