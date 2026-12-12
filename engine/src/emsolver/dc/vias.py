"""Via and plated-through-hole barrel links between copper layers."""

from __future__ import annotations

import math

import numpy as np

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


def via_links(board: Board, net: str, layers: list[str], grids: list[LayerGrid], node_index: np.ndarray,
              rho: float = RHO_CU_20, plating: float = PLATING_DEFAULT_M) -> list[tuple[int, int, float]]:
    """One link per pair of consecutive net layers inside each via's span (and each plated
    through-hole pad's layers), between the nodes under the barrel centre."""
    st = board.stackup
    barrels: list[tuple[tuple[float, float], float, list[str]]] = []
    for v in board.vias:
        if v.net != net:
            continue
        lo, hi = sorted((st.index(v.layers[0]), st.index(v.layers[1])))
        barrels.append((v.center, v.drill, [l for l in layers if lo <= st.index(l) <= hi]))
    for p in board.pads:
        if p.net == net and p.drill > 0 and len(p.layers) >= 2:
            barrels.append((p.center, p.drill, [l for l in layers if l in p.layers]))
    out: list[tuple[int, int, float]] = []
    li_of = {l: i for i, l in enumerate(layers)}
    for (x, y), drill, span in barrels:
        nodes = [(l, _node_at(grids[li_of[l]], node_index[li_of[l]], x, y)) for l in span]
        nodes = [(l, n) for l, n in nodes if n >= 0]
        for (la, na), (lb, nb) in zip(nodes, nodes[1:]):
            out.append((na, nb, via_segment_conductance(drill, plating, st.z_center(la, lb), rho)))
    return out


def via_links_arrays(board, net, layers, grids, node_index, rho):
    links = via_links(board, net, layers, grids, node_index, rho)
    if not links:
        return np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0)
    a, b, g = zip(*links)
    return np.array(a, np.int64), np.array(b, np.int64), np.array(g, np.float64)
