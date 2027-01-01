"""The fine-grid check: is a drop that still moved at the last refinement settled, once the grid is refined where the
current crowds?

run_dc halves the cell size on the whole board until the worst drop changes by less than CONVERGENCE_TOL. On a large net
the cell limit ends that while the cells are still coarse against a small pad or a via on a narrow strip, and nearly all
of the remaining change comes from those few square millimetres. Here they are cut out of the last solve and solved
alone on grids 2 and 4 times finer.

Exact split. Let J be the solved flow and J_k the flow of 1 A from the source to pad k. Then (Tellegen)
D_k = sum over all links of r J J_k, so a window of the board has its own share c of the drop. For a window that holds
one terminal at 0 V (the source, or pad k itself) and takes the currents q and q_k through its boundary,
c = sum over the boundary of q_k u, with u the window's own potentials: no interior field is needed. On the grid of the
last solve this reproduces that solve's share, which is checked (`mismatch`).

What is compared, for every load whose drop is near the worst one:
* inside the windows (around the source's pads and around pad k): the share on the finer grids against the share on the
  last solve's grid, the boundary currents held. Those currents come from the last solve; both flows being stationary, an
  error in them enters c only as a product of two errors;
* everywhere else: what is left of the change between the last two board solves once the windows' part is taken out.
The sizes of both are added, never offset against each other, and the sum must stay below the tolerance. So every part
of the copper passes a halving of its cells, and the reported drop itself (still the last board solve's) is within the
tolerance of the finer result. The part outside the windows is held to a quarter of the tolerance
(LocalCheck.settled). Anything the check cannot do leaves the result not converged.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np
from shapely import box

from ..geometry import pad_polygon
from ..model import Board
from .grid import FACE_EPS, _column_lengths, _edges, _intervals
from .network import DcSetupError, DcSolution, Network, Rail, Terminal, _terminal_pads, assemble, spd_solver
from .vias import _barrels

MARGIN_CELLS = 32  # copper around the pads taken into a window, in cells of the last solve
NUDGE = 12  # a window's side moves outward by up to this many cell pairs to stay clear of vias
OUTSIDE_SHARE = 0.25  # of the tolerance: the most that may come from copper outside the windows (random boards, see the test)
NEAR_WORST = 0.9  # loads whose drop is at least this share of the worst one are checked
MAX_LOADS = 6
MAX_WINDOW_CELLS = 600_000  # per layer, for a window's finest grid


@dataclass(frozen=True)
class LocalCheck:
    """What the fine-grid check found. Shares of the worst drop; each is the largest over the loads checked."""
    delta: float  # inside + outside + mismatch
    inside: float  # change inside the windows, from the last solve's grid to the finer ones
    outside: float  # change of everything else between the last two board solves
    mismatch: float  # how far the windows miss the board solve's share on its own grid, and current that lost its copper
    grid_delta: float  # the whole board's change at the last refinement (what failed the tolerance)
    h: float  # finest cell size used in every window, m
    refs: tuple[str, ...]  # the parts the windows are around

    def settled(self, tol: float) -> bool:
        """Whether the drop is settled within `tol`. The copper outside the windows must have moved far less than that: it
        was refined only once, and a neck there can move more at the next halving than at this one."""
        return self.delta < tol and self.outside < tol * OUTSIDE_SHARE


@dataclass(frozen=True)
class _Window:
    i0: int  # cell range on the last solve's grid: [i0, i1) x [j0, j1), all even unless at the grid's end
    i1: int
    j0: int
    j1: int
    pad: int | None  # index of the sink pad held at 0 V; None: the source is


class _Unavailable(Exception):
    pass


def local_check(board: Board, rail: Rail, coarse: DcSolution, fine: DcSolution, net_cu: dict,
                grid_delta: float) -> LocalCheck | None:
    """The check on `fine` (solved with keep=True) against `coarse`, twice its cell size; None when it cannot be made."""
    if fine.network is None or abs(coarse.h / fine.h - 2) > 1e-6 or any(t.tied for t in rail.sinks) or not fine.max_drop:
        return None
    try:
        return _check(board, rail, coarse, fine, net_cu, grid_delta)
    except (_Unavailable, DcSetupError):
        return None


def _check(board, rail, coarse, fine, net_cu, grid_delta) -> LocalCheck:
    net: Network = fine.network
    pads = [(t, p) for t in rail.sinks for p in _terminal_pads(board, rail, t)]  # same order as net.sink_groups
    drops = [_drop(net, fine, k) for k in range(len(pads))]
    near = [ref for ref, d in fine.load_drops.items() if d >= NEAR_WORST * fine.max_drop]
    if len(near) > MAX_LOADS:
        raise _Unavailable
    worst = [max((k for k, (t, _) in enumerate(pads) if t.ref == ref), key=lambda k: drops[k]) for ref in near]
    u = fine.v - fine.v_source
    unk = net.unknowns
    solve = spd_solver(net.L[unk][:, unk].tocsr())
    done: dict[_Window, tuple] = {}
    found = []
    for ref, k in zip(near, worst):
        rhs = np.zeros(len(net.uniq))
        rhs[_row(net, k)] = -1.0
        x = np.where(net.live, 0.0, np.nan)
        x[unk] = solve(rhs[unk])
        uk = x[net.inv]
        inside = mismatch = 0.0
        moved = fine.load_drops[ref] - coarse.load_drops[ref]
        h = 0.0
        for w in _windows(board, rail, pads, k, fine):
            c_full, c, loose = _shares(board, rail, pads, k, w, fine, u, uk, net_cu, done)
            base = c.pop(1.0)
            moved -= base - c.pop(2.0)
            inside += max(abs(v - base) for v in c.values())
            mismatch += abs(base - c_full) + loose
            h = max(h, min(c) * fine.h)
        d = fine.max_drop
        found.append(LocalCheck((inside + abs(moved) + mismatch) / d, inside / d, abs(moved) / d, mismatch / d,
                                grid_delta, h, (rail.source.ref, *near)))
    top = {name: max(getattr(f, name) for f in found) for name in ("delta", "inside", "outside", "mismatch", "h")}
    return replace(found[0], **top)


def _row(net: Network, k: int) -> int:
    return int(np.searchsorted(net.uniq, net.sink_groups[k][2]))


def _drop(net: Network, sol: DcSolution, k: int) -> float:
    return sol.v_source - float(sol.v[np.argmax(net.inv == _row(net, k))])


def _windows(board: Board, rail: Rail, pads, k: int, sol: DcSolution) -> list[_Window]:
    """The window around the source's pads and the one around pad k; one window when they meet."""
    src = [pad_polygon(p).bounds for p in _terminal_pads(board, rail, rail.source)]
    a = _place(board, rail, src, sol)
    b = _place(board, rail, [pad_polygon(pads[k][1]).bounds], sol)
    if a[0] < b[1] and b[0] < a[1] and a[2] < b[3] and b[2] < a[3]:
        g = sol.grids[0]
        both = (g.x0 + min(a[0], b[0]) * g.h, g.y0 + min(a[2], b[2]) * g.h,
                g.x0 + max(a[1], b[1]) * g.h, g.y0 + max(a[3], b[3]) * g.h)
        return [_Window(*_place(board, rail, [both], sol, 0), None)]
    return [_Window(*a, None), _Window(*b, k)]


def _place(board: Board, rail: Rail, boxes, sol: DcSolution, margin: int = MARGIN_CELLS) -> tuple[int, int, int, int]:
    """Cell range around `boxes`: whole cell pairs, no terminal pad cut, and sides clear of vias where that is possible."""
    g = sol.grids[0]
    origin, n = (g.x0, g.y0), (g.nx, g.ny)
    terms = np.array([pad_polygon(p).bounds for t in (rail.source, *rail.sinks) for p in _terminal_pads(board, rail, t)])
    terms = (terms - np.array([*origin, *origin])) / g.h  # in cells
    holes = np.array([(x, y, d / 2) for _, _, (x, y), d, _ in _barrels(board, rail.net, [q.layer for q in sol.grids])])
    holes = holes.reshape(-1, 3)
    holes = (holes - np.array([*origin, 0.0])) / g.h
    bx = np.array(boxes)
    lo = [int((bx[:, a].min() - origin[a]) / g.h) - margin for a in (0, 1)]
    hi = [int((bx[:, 2 + a].max() - origin[a]) / g.h) + 1 + margin for a in (0, 1)]

    def snap():
        for a in (0, 1):
            lo[a] = max(0, lo[a] // 2 * 2)
            hi[a] = min(n[a] + n[a] % 2, -(-hi[a] // 2) * 2)
    while True:  # take in every terminal pad the window touches, with a few cells around it
        snap()
        before = (*lo, *hi)
        for t in terms:
            if t[0] - 2 < hi[0] and t[2] + 2 > lo[0] and t[1] - 2 < hi[1] and t[3] + 2 > lo[1]:
                for a in (0, 1):
                    lo[a], hi[a] = min(lo[a], int(t[a]) - 4), max(hi[a], int(t[2 + a]) + 5)
        snap()
        for a in (0, 1):  # holes near a side line, over the window's length (and its nudging room)
            o = 1 - a
            along = (holes[:, o] > lo[o] - 2 * NUDGE) & (holes[:, o] < hi[o] + 2 * NUDGE)
            at, clear = holes[along, a], holes[along, 2] + 3.0
            for side, step, end in ((lo, -2, 0), (hi, 2, n[a] + n[a] % 2)):
                best = None
                for m in range(NUDGE + 1):
                    c = side[a] + m * step
                    if c * step > end * step:
                        break
                    cut = 0 if c == end else int((np.abs(at - c) < clear).sum())
                    if best is None or cut < best[0]:
                        best = (cut, c)
                    if not cut:
                        break
                side[a] = best[1]
        if (*lo, *hi) == before:
            return lo[0], hi[0], lo[1], hi[1]


def _shares(board, rail, pads, k, w: _Window, fine: DcSolution, u, uk, net_cu, done) -> tuple[float, dict[float, float], float]:
    """The window's share of pad k's drop: by the board solve itself, and by the window's own solve per cell size (in
    units of the board solve's: 2, 1 and the finer ones). Last, a bound on the effect of boundary current that reaches
    the window's copper on one grid and not on another (a sliver, or a piece that only joins outside the window)."""
    net: Network = fine.network
    g0 = fine.grids[0]
    h = fine.h
    nx, ny = w.i1 - w.i0, w.j1 - w.j0
    scales = [2.0, 1.0] + [s for s in (0.5, 0.25) if nx * ny / s**2 <= MAX_WINDOW_CELLS]
    if len(scales) < 3:
        raise _Unavailable
    rect = (g0.x0 + w.i0 * h, g0.y0 + w.j0 * h, g0.x0 + w.i1 * h, g0.y0 + w.j1 * h)
    held = [i for i, (_, p) in enumerate(pads) if _inside(pad_polygon(p).bounds, rect)]
    if w not in done:
        done[w] = _window_networks(board, rail, pads, held, w, scales, h, rect, net, net_cu)
    levels = done[w]

    # currents into the window through each boundary face of the board solve's grid, for both flows
    th = [board.stackup.layer(l).thickness for l in net.layers]
    q = [_boundary(net, fine.grids, th, w, f) for f in (u, uk)]
    at = None if w.pad is None else np.argmax(net.inv == _row(net, w.pad))
    ref, ref_k = (0.0, 0.0) if at is None else (u[at], uk[at])

    c_full, out, lost = 0.0, {}, {}
    for s, (wn, solve, faces) in levels.items():
        ids, length, qs = [], [], ([], [])
        for (li, side), L in faces.items():
            cells = _side(wn.node_index[li], side)
            ids.append(cells)
            length.append(L * th[li])
            for acc, src in zip(qs, q):
                acc.append(_spread(src[li, side][0], L, s))
        ids, length = np.concatenate(ids), np.concatenate(length)
        q_j, q_k = np.concatenate(qs[0]), np.concatenate(qs[1])
        ok = ids >= 0
        ok[ok] = wn.live[wn.inv[ids[ok]]]
        ok &= length > 0
        lost[s] = [_pairs(np.where(ok, 0.0, np.abs(x)), s).sum(axis=1) for x in (q_j, q_k)]
        rows = wn.inv[ids[ok]]
        rhs = np.zeros(len(wn.uniq))
        np.add.at(rhs, rows, q_j[ok])
        sink_rows = []
        for i, (_, _, gid, _) in zip([i for i in held if i != w.pad], wn.sink_groups):
            r = int(np.searchsorted(wn.uniq, gid))
            sink_rows.append((i, r))
            rhs[r] -= net.sink_groups[i][3]
        x = np.zeros(len(wn.uniq))
        unk = wn.unknowns
        x[unk] = solve(rhs[unk])
        # the potential on the boundary itself: half a cell beyond the last cell centre
        face_u = x[rows] + q_j[ok] / (2 * wn.sigma * length[ok])
        out[s] = float(q_k[ok] @ face_u) + sum(-float(x[r]) for i, r in sink_rows if i == k and w.pad is None)
        if s == 1.0:
            uf = np.concatenate([src[1] for src in (q[0][key] for key in faces)])
            c_full = float(q_k[ok] @ (uf[ok] - ref))
            if w.pad is None and k in held:
                c_full += _drop(net, fine, k)
    keys = next(iter(levels.values()))[2]
    size_j, size_k = (np.abs(_pairs(np.concatenate([src[key][1] for key in keys]) - r0, 1.0)).max(axis=1)
                      for src, r0 in zip(q, (ref, ref_k)))
    loose = max(float(np.abs(lj - lost[1.0][0]) @ size_k + np.abs(lk - lost[1.0][1]) @ size_j) for lj, lk in lost.values())
    return c_full, out, loose


def _pairs(x: np.ndarray, s: float) -> np.ndarray:
    """Face values on a grid s times the board solve's cell size, one row per pair of that solve's faces."""
    return x.reshape(-1, round(2 / s))


def _inside(b, rect) -> bool:
    return b[0] >= rect[0] and b[1] >= rect[1] and b[2] <= rect[2] and b[3] <= rect[3]


def _window_networks(board, rail, pads, held, w, scales, h, rect, net, net_cu) -> dict:
    """Per cell size: the window's network, its solver, and the copper length on its boundary faces (in cells)."""
    cut = {l: net_cu[l].intersection(box(*rect)) for l in net.layers}
    rim = (rect[0] - h, rect[1] - h, rect[2] + h, rect[3] + h)
    edges = {l: _edges(net_cu[l].intersection(box(*rim))) for l in net.layers}
    mine = [p for p in board.pads if p.net == rail.net and _inside(pad_polygon(p).bounds, rim)
            and p.ref not in {t.ref for t in (rail.source, *rail.sinks)}]
    sinks: dict[str, Terminal] = {}
    for i in held:
        if i != w.pad:
            t = pads[i][0]
            sinks[t.ref] = Terminal(t.ref, current=0.0)
            mine.append(pads[i][1])
    if w.pad is None:
        mine += _terminal_pads(board, rail, rail.source)
        source = Terminal(rail.source.ref, voltage=0.0)
    else:
        mine.append(replace(pads[w.pad][1], ref="(held pad)"))
        source = Terminal("(held pad)", voltage=0.0)
    vias = [v for v in board.vias if v.net == rail.net and rect[0] <= v.center[0] < rect[2] and rect[1] <= v.center[1] < rect[3]]
    part = replace(board, pads=mine, vias=vias)
    order = [sinks[t.ref] for t in rail.sinks if t.ref in sinks]
    out = {}
    for s in scales:
        wn = assemble(part, Rail(rail.net, source, order, rail.temp_c), s * h, net_cu=cut, merge=True, bounds=rect)
        if wn.node_index.shape[1:] != (round((w.j1 - w.j0) / s), round((w.i1 - w.i0) / s)):
            raise _Unavailable
        ny, nx = wn.node_index.shape[1:]
        faces = {}
        for li, l in enumerate(net.layers):
            e, t = edges[l], edges[l][:, [1, 0, 3, 2]]
            faces[li, "left"] = _line(t, rect[0], rect[1], s * h, ny)
            faces[li, "right"] = _line(t, rect[2], rect[1], s * h, ny)
            faces[li, "low"] = _line(e, rect[1], rect[0], s * h, nx)
            faces[li, "high"] = _line(e, rect[3], rect[0], s * h, nx)
        unk = wn.unknowns
        out[s] = wn, (spd_solver(wn.L[unk][:, unk].tocsr()) if len(unk) else (lambda b: b)), faces
    return out


def _line(e: np.ndarray, at: float, start: float, h: float, n: int) -> np.ndarray:
    """Copper length, in cells, on the n faces along the line y = at, measured as grid.rasterize measures a face."""
    eps = FACE_EPS * h
    lo, hi = (_column_lengths(*_intervals(e, at + d, h, 1), start, h, 1, n)[0] for d in (-eps, eps))
    return np.minimum(lo, hi)


def _side(a: np.ndarray, side: str) -> np.ndarray:
    return {"left": a[:, 0], "right": a[:, -1], "low": a[0], "high": a[-1]}[side]


def _boundary(net: Network, grids, th, w: _Window, u: np.ndarray) -> dict:
    """Per layer and side of the window: (current into it through each face, A; potential on the face, V)."""
    out = {}
    ny, nx = net.node_index.shape[1:]

    def along(a, lo, hi):  # the window may end one cell beyond an odd grid
        v = a[lo:min(hi, len(a))]
        return np.concatenate([v, np.full(hi - lo - len(v), v.dtype.type(-1 if v.dtype.kind == "i" else 0))])
    for li, g in enumerate(grids):
        idx = net.node_index[li]
        for side, pos, end in (("left", w.i0, nx), ("right", w.i1, nx), ("low", w.j0, ny), ("high", w.j1, ny)):
            vertical = side in ("left", "right")
            lo, hi = (w.j0, w.j1) if vertical else (w.i0, w.i1)
            if pos <= 0 or pos >= end:  # the grid's own edge: no copper beyond
                out[li, side] = np.zeros(hi - lo), np.zeros(hi - lo)
                continue
            first, second = (idx[:, pos - 1], idx[:, pos]) if vertical else (idx[pos - 1], idx[pos])
            face = along(g.fx[:, pos - 1] if vertical else g.fy[pos - 1], lo, hi).astype(np.float64)
            inner, outer = (second, first) if side in ("left", "low") else (first, second)
            inner, outer = along(inner, lo, hi), along(outer, lo, hi)
            ok = (inner >= 0) & (outer >= 0)
            ui, uo = np.where(ok, u[inner], 0.0), np.where(ok, u[outer], 0.0)
            ui, uo = np.nan_to_num(ui), np.nan_to_num(uo)  # NaN: copper not connected to the source
            out[li, side] = net.sigma * th[li] * face * (uo - ui), (uo + ui) / 2
    return out


def _spread(q: np.ndarray, length: np.ndarray, s: float) -> np.ndarray:
    """The face currents `q` of the board solve's grid on a grid s times its cell size, whose faces hold `length`."""
    if s > 1:
        return q.reshape(-1, int(s)).sum(axis=1)
    m = round(1 / s)
    part = length.reshape(-1, m)
    total = part.sum(axis=1, keepdims=True)
    return (q[:, None] * np.divide(part, total, out=np.zeros_like(part), where=total > 0)).ravel()
