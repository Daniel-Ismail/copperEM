"""Via and plated-through-hole barrel links between copper layers."""

from __future__ import annotations

import math

import numpy as np

from dataclasses import dataclass, field

from shapely.geometry import Point

from ..constants import PLATING_DEFAULT_M, RHO_CU_20
from ..model import Board
from .grid import LayerGrid


def via_segment_conductance(drill: float, plating: float, length: float, rho: float) -> float:
    """Barrel conductance pi (r_o^2 - r_i^2) / (rho L), r_o = drill / 2, r_i = r_o - plating.
    A drill no wider than twice the plating is treated as a filled copper cylinder."""
    r_o = drill / 2
    r_i = max(r_o - plating, 0.0)
    return math.pi * (r_o * r_o - r_i * r_i) / (rho * length)


def _node_at(g: LayerGrid, idx2d: np.ndarray, x: float, y: float) -> int:
    i = int(math.floor((x - g.x0) / g.h))
    j = int(math.floor((y - g.y0) / g.h))
    best, best_d = -1, math.inf
    for jj in range(j - 1, j + 2):
        for ii in range(i - 1, i + 2):
            if 0 <= jj < g.ny and 0 <= ii < g.nx and idx2d[jj, ii] >= 0:
                d = (g.x0 + (ii + 0.5) * g.h - x) ** 2 + (g.y0 + (jj + 0.5) * g.h - y) ** 2
                if (jj, ii) == (j, i):
                    d = -1.0  # the cell that contains the centre wins
                if d < best_d:
                    best, best_d = int(idx2d[jj, ii]), d
    return best


PEACEMAN_R0 = 0.198  # equivalent radius of a 5-point-stencil cell node, in cells (Peaceman 1978)
FULL = 0.95  # coverage above which a cell counts as solid plane


@dataclass
class ViaAttachments:
    n_aux: int = 0
    extra: list[tuple[int, int, float]] = field(default_factory=list)  # boost links and aux-to-cell links
    barrel: list[tuple[int, int, float]] = field(default_factory=list)  # layer-to-layer barrel segments
    barrel_info: list[tuple[str, float, float, str, str, str]] = field(default_factory=list)  # (name, x, y, from, to, uuid)
    discs: list[tuple[np.ndarray, object]] = field(default_factory=list)  # (cells, circle) equipotential discs


def _barrels(board: Board, net: str, layers: list[str]):
    st = board.stackup
    out = []
    for k, v in enumerate(board.vias):
        if v.net != net:
            continue
        lo, hi = sorted((st.index(v.layers[0]), st.index(v.layers[1])))
        out.append((f"via {k}", v.uuid, v.center, v.drill, [l for l in layers if lo <= st.index(l) <= hi]))
    for p in board.pads:
        if p.net == net and p.drill > 0 and len(p.layers) >= 2:
            out.append((f"pad {p.ref}.{p.number}", p.uuid, p.center, p.drill, [l for l in layers if l in p.layers]))
    return out


def via_attachments(board: Board, net: str, layers: list[str], grids: list[LayerGrid], node_index: np.ndarray,
                    n_cells: int, sigma: float, rho: float = RHO_CU_20,
                    plating: float = PLATING_DEFAULT_M, split=None) -> ViaAttachments:
    """How each barrel meets each layer it crosses, such that the via's spreading resistance into a
    plane does not depend on the cell size h (r_w = drill / 2, the barrel shorts its hole):

    * not inside solid plane (tracks, plane edges): attach to the cell under the centre;
    * r_w >= 0.95 h: the cells inside the barrel circle form one equipotential disc;
    * 0.198 h < r_w < 0.95 h: the cell's four links get parallel boosts so the node behaves like
      a disc of radius r_w: factor f = 1 / (1 - (2/pi) ln(r_w / r0)), r0 = 0.198 h;
    * r_w <= 0.198 h: Peaceman well model, an extra node joined to the cell by ln(r0/r_w)/(2 pi sigma t).
    split (pieces.Split): a cell with several pieces is never solid plane, and the barrel joins the piece it is on.
    """
    st = board.stackup
    out = ViaAttachments()
    li_of = {l: i for i, l in enumerate(layers)}
    for name, uuid, (x, y), drill, span in _barrels(board, net, layers):
        r_w = drill / 2
        attach: list[tuple[str, int]] = []
        for layer in span:
            li = li_of[layer]
            g, idx = grids[li], node_index[li]
            c = _node_at(g, idx, x, y)
            if c < 0:
                continue
            i = int(math.floor((x - g.x0) / g.h))
            j = int(math.floor((y - g.y0) / g.h))
            nbs = [(j, i + 1), (j, i - 1), (j + 1, i), (j - 1, i)]
            interior = (0 <= j < g.ny and 0 <= i < g.nx and idx[j, i] == c and g.coverage[j, i] >= FULL
                        and all(0 <= jj < g.ny and 0 <= ii < g.nx and idx[jj, ii] >= 0 and g.coverage[jj, ii] >= FULL
                                for jj, ii in nbs)
                        and not (split and any(int(idx[q]) in split.pieces for q in ((j, i), *nbs))))
            h = g.h
            r0 = PEACEMAN_R0 * h
            node = split.node_at(c, Point(x, y)) if split else c
            if interior:
                t = st.layer(layer).thickness
                g_link = sigma * t
                if r_w >= FULL * h:
                    jj, ii = np.mgrid[max(0, j - int(r_w / h) - 1): min(g.ny, j + int(r_w / h) + 2),
                                      max(0, i - int(r_w / h) - 1): min(g.nx, i + int(r_w / h) + 2)]
                    cx = g.x0 + (ii + 0.5) * h
                    cy = g.y0 + (jj + 0.5) * h
                    ids = idx[jj, ii]
                    inside = ((cx - x) ** 2 + (cy - y) ** 2 <= r_w * r_w) & (ids >= 0)
                    cells = np.unique(np.append(ids[inside], c))
                    out.discs.append((cells, Point(x, y).buffer(r_w, quad_segs=16)))
                elif r_w > r0:
                    f = 1.0 / (1.0 - (2.0 / math.pi) * math.log(r_w / r0))
                    for jj, ii in nbs:
                        out.extra.append((c, int(idx[jj, ii]), (f - 1.0) * g_link))
                else:
                    node = n_cells + out.n_aux
                    out.n_aux += 1
                    out.extra.append((node, c, 2 * math.pi * g_link / math.log(r0 / r_w)))
            attach.append((layer, node))
        for (la, na), (lb, nb) in zip(attach, attach[1:]):
            out.barrel.append((na, nb, via_segment_conductance(drill, plating, st.z_center(la, lb), rho)))
            out.barrel_info.append((name, x, y, la, lb, uuid))
    return out


def via_links(board: Board, net: str, layers: list[str], grids: list[LayerGrid], node_index: np.ndarray,
              rho: float = RHO_CU_20, plating: float = PLATING_DEFAULT_M) -> list[tuple[int, int, float]]:
    """Barrel links only (layer-to-layer), for inspection and tests."""
    n_cells = int(node_index.max()) + 1
    return via_attachments(board, net, layers, grids, node_index, n_cells, 1.0 / rho, rho, plating).barrel
