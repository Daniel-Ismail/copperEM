"""The fine-grid check: is a drop that still moved at the last refinement settled, once the grid is refined where the
current crowds?

run_dc halves the cell size on the whole board until the worst drop changes by less than CONVERGENCE_TOL. On a large net
the cell limit ends that while the cells are still coarse against a small pad or a via on a narrow strip, and nearly all
of the remaining change comes from those few square millimetres. Here they are cut out of the last solve and solved
alone on grids 2 and 4 times finer (2 times only around very large pads, MAX_WINDOW_CELLS).

Exact split. Let J be the solved flow and J_k the flow of 1 A from the source to pad k. Then (Tellegen)
D_k = sum over all links of r J J_k, so a window of the board has its own share c of the drop. For a window that holds
one terminal at 0 V (the source, or pad k itself) and takes the currents q and q_k through its boundary,
c = sum over the boundary of q_k u, with u the window's own potentials: no interior field is needed. On the grid of the
last solve this reproduces that solve's share, which is checked (`mismatch`). The split holds for any J_k that carries
1 A from the source to pad k without losing any, so J_k is solved on the grid before the last one, four times cheaper.

What is compared, for every load whose drop is near the worst one:
* inside the windows (around the source's pads and around pad k): the share on the finer grids against the share on the
  last solve's grid, the boundary currents held. Those currents come from the last solve; both flows being stationary, an
  error in them enters c only as a product of two errors;
* everywhere else: what is left of the change between the last two board solves once the windows' part is taken out.
The sizes of both are added, never offset against each other, and the sum must stay below the tolerance. So every part
of the copper passes a halving of its cells, and the reported drop itself (still the last board solve's) is within the
tolerance of the finer result. The part outside the windows is held to a quarter of the tolerance.

One error a halving can miss entirely: two pieces of the net closer together than a cell share that cell and are joined
by it, until the cells get smaller than the gap. Cells where that can happen are found from the copper's own outline, and
outside the windows no such gap may carry GAP_CURRENT of a checked load's current or more. Anything the check cannot do leaves the result not converged.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace

import numpy as np
from scipy.ndimage import label
from shapely import box

from ..geometry import pad_polygon
from ..model import Board
from .grid import FACE_EPS, _column_lengths, _edges, _intervals
from .network import DcSetupError, DcSolution, Network, Rail, Terminal, _terminal_pads, assemble, spd_solver
from .vias import _barrels

MARGIN_CELLS = 32  # copper around the pads taken into a window, in cells of the last solve
NUDGE = 12  # a window's side moves outward by up to this many cell pairs to stay clear of vias
OUTSIDE_SHARE = 0.25  # of the tolerance: the most that may come from copper outside the windows (random boards, tests)
GAP_CURRENT = 0.05  # random boards: 12 % and up where a bridged gap made the drop wrong; under 1 % on real boards
NEAR_WORST = 0.9  # loads whose drop is at least this share of the worst one are checked
MAX_LOADS = 6
MAX_WINDOW_CELLS = 250_000  # per layer, for a window's finest grid: around a pad of 70 cells or more, h/8 alone is solved
RTOL = 1e-3  # relative residual of the check's own iterative solves: moves its figures by under 1e-5 of the drop
WORKERS = 2  # more only wait for each other (the GIL): measured


@dataclass(frozen=True)
class LocalCheck:
    """What the fine-grid check found. Shares of the worst drop; each is the largest over the loads checked."""
    delta: float  # inside + outside + mismatch
    inside: float  # change inside the windows, from the last solve's grid to the finer ones
    outside: float  # change of everything else between the last two board solves
    mismatch: float  # how far the windows miss the board solve's share on its own grid, and current that lost its copper
    gap: float  # largest current across one gap the cells bridge outside the windows, as a share of the load's
    grid_delta: float  # the whole board's change at the last refinement (what failed the tolerance)
    h: float  # finest cell size used in every window, m
    refs: tuple[str, ...]  # the parts the windows are around

    def settled(self, tol: float) -> bool:
        """Whether the drop is settled within `tol`. The copper outside the windows must have moved far less than that: it
        was refined only once, and a neck there can move more at the next halving than at this one. Nor may a gap that the
        cells cannot see matter there."""
        return self.delta < tol and self.outside < tol * OUTSIDE_SHARE and self.gap < GAP_CURRENT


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
    """The check on `fine` against `coarse`, twice its cell size (both solved with keep=True); None when it cannot be made."""
    if fine.network is None or coarse.network is None or abs(coarse.h / fine.h - 2) > 1e-6 or any(t.tied for t in rail.sinks) or not fine.max_drop:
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
    net2: Network = coarse.network
    unk = net2.unknowns
    start = np.zeros(len(net2.uniq))  # J's own shape: close to J_k's
    start[net2.inv] = np.nan_to_num(coarse.v - coarse.v_source) / sum(cur for *_, cur in net.sink_groups)

    def flow(k: int) -> np.ndarray:
        """The potentials of J_k, per raw node of `coarse`."""
        rhs = np.zeros(len(net2.uniq))
        rhs[_row(net2, k)] = -1.0
        x = np.where(net2.live, 0.0, np.nan)
        x[unk] = solve(rhs[unk], start[unk])
        return x[net2.inv]
    found = []
    # the flows and every window's solves do not depend on each other, and most of their time is outside the GIL
    with ThreadPoolExecutor(WORKERS) as pool:
        windows = {k: _windows(board, rail, pads, k, fine) for k in worst}
        cut = {w: _cut(board, rail, pads, w, fine, u, net_cu) for w in dict.fromkeys(w for ws in windows.values() for w in ws)}
        levels = {w: {s: pool.submit(_solve_window, c, s) for s in sorted(c.scales)} for w, c in cut.items()}
        solve = spd_solver(net2.L[unk][:, unk].tocsr(), RTOL, net2.amg)
        flows = {k: pool.submit(flow, k) for k in worst}
        levels = {w: {s: f.result() for s, f in sorted(by.items(), reverse=True)} for w, by in levels.items()}
        bridged = pool.submit(_bridging, fine, net_cu)
        flows = {k: f.result() for k, f in flows.items()}
    bridged = bridged.result()
    currents = {t.ref: t.current for t in rail.sinks}
    for ref, k in zip(near, worst):
        gap = _gap_current(bridged, windows[k]) / currents[ref]
        uk = flows[k]
        inside = mismatch = 0.0
        moved = fine.load_drops[ref] - coarse.load_drops[ref]
        h = 0.0
        for w in windows[k]:
            c_full, c, loose = _shares(cut[w], levels[w], k, coarse, uk)
            base = c.pop(1.0)
            moved -= base - c.pop(2.0)
            inside += max(abs(v - base) for v in c.values())
            mismatch += abs(base - c_full) + loose
            h = max(h, min(c) * fine.h)
        d = fine.max_drop
        found.append(LocalCheck((inside + abs(moved) + mismatch) / d, inside / d, abs(moved) / d, mismatch / d,
                                gap, grid_delta, h, (rail.source.ref, *near)))
    top = {name: max(getattr(f, name) for f in found) for name in ("delta", "inside", "outside", "mismatch", "gap", "h")}
    return replace(found[0], **top)


def _bridging(sol: DcSolution, net_cu: dict, sub: int = 4) -> list[np.ndarray]:
    """Per layer (ny, nx): the current across gaps inside single cells, A. A cell that holds both sides of a gap in the
    copper, along x or along y, joins them: what it carries in that direction is counted."""
    out = []
    for g, jx, jy in zip(sol.grids, sol.jx, sol.jy):
        e = _edges(net_cu[g.layer])
        total = np.zeros((g.ny, g.nx))
        for edges, a0, b0, j in ((e, g.x0, g.y0, jx), (e[:, [1, 0, 3, 2]], g.y0, g.x0, jy.T)):
            m = np.zeros(j.shape, dtype=bool)
            k, xa, xb = _intervals(edges, b0 + g.h / sub / 2, g.h / sub, j.shape[0] * sub)
            near = (k[1:] == k[:-1]) & (xa[1:] - xb[:-1] > 1e-9)
            c0, c1 = (np.floor((x[near] - a0) / g.h).astype(np.int64) for x in (xb[:-1], xa[1:]))
            m[k[:-1][near][c0 == c1] // sub, c0[c0 == c1]] = True
            cur = np.where(m, np.abs(j), 0.0) * g.h
            total += cur if edges is e else cur.T
        out.append(total)
    return out


def _gap_current(bridged: list[np.ndarray], windows: list[_Window]) -> float:
    """The largest current across one gap outside `windows`, A: summed over the touching cells that bridge it."""
    top = 0.0
    for cur in bridged:
        cur = cur.copy()
        for w in windows:
            cur[w.j0:w.j1, w.i0:w.i1] = 0.0
        groups, n = label(cur > 0, structure=np.ones((3, 3)))
        if n:
            top = max(top, float(np.bincount(groups.ravel(), cur.ravel())[1:].max()))
    return top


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


@dataclass(frozen=True)
class _Cut:
    """One window cut out of the board: what its solves at every cell size share."""
    w: _Window
    fine: DcSolution
    part: Board  # the window's pads and vias
    rail: Rail  # its terminals, the one at 0 V as the source
    copper: dict  # per layer, cut at the window's sides
    edges: dict  # per layer, the copper's edges a little beyond them
    rect: tuple[float, float, float, float]
    scales: list[float]  # cell sizes, in units of the board solve's
    th: list[float]  # copper thickness per layer, m
    held: list[int]  # the sink pads inside, by index
    q: dict  # _boundary of the solved flow J
    ref: int | None  # raw node of the sink pad at 0 V; None: the source is


@dataclass(frozen=True)
class _Level:
    """A window solved for J at one cell size."""
    s: float
    faces: dict  # copper length on the boundary faces, in cells
    ok: np.ndarray  # per boundary face: it reaches copper joined to the window's 0 V
    u: np.ndarray  # potential on each face with ok, V
    lost: np.ndarray  # |J| through the faces without, A per pair of the board solve's faces
    pad_u: dict[int, float]  # potential of the sink pads inside, V


def _solve_window(c: _Cut, s: float) -> _Level:
    net: Network = c.fine.network
    w, h, rect = c.w, c.fine.h, c.rect
    wn = assemble(c.part, c.rail, s * h, net_cu=c.copper, merge=True, bounds=rect)
    ny, nx = wn.node_index.shape[1:]
    if (ny, nx) != (round((w.j1 - w.j0) / s), round((w.i1 - w.i0) / s)):
        raise _Unavailable
    faces = {}
    for li, l in enumerate(net.layers):
        e, t = c.edges[l], c.edges[l][:, [1, 0, 3, 2]]
        faces[li, "left"] = _line(t, rect[0], rect[1], s * h, ny)
        faces[li, "right"] = _line(t, rect[2], rect[1], s * h, ny)
        faces[li, "low"] = _line(e, rect[1], rect[0], s * h, nx)
        faces[li, "high"] = _line(e, rect[3], rect[0], s * h, nx)
    ids = np.concatenate([_side(wn.node_index[li], side) for li, side in faces])
    length = np.concatenate([L * c.th[li] for (li, _), L in faces.items()])
    q = np.concatenate([_spread(c.q[key][0], L, s) for key, L in faces.items()])
    ok = ids >= 0
    ok[ok] = wn.live[wn.inv[ids[ok]]]
    ok &= length > 0
    rows = wn.inv[ids[ok]]
    rhs = np.zeros(len(wn.uniq))
    np.add.at(rhs, rows, q[ok])
    sink_rows = {}
    for i, (_, _, gid, _) in zip([i for i in c.held if i != w.pad], wn.sink_groups):
        sink_rows[i] = int(np.searchsorted(wn.uniq, gid))
        rhs[sink_rows[i]] -= net.sink_groups[i][3]
    x = np.zeros(len(wn.uniq))
    unk = wn.unknowns
    if len(unk):
        x[unk] = spd_solver(wn.L[unk][:, unk].tocsr(), RTOL)(rhs[unk], _start(c, wn, s)[unk])
    # the potential on the boundary itself: half a cell beyond the last cell centre
    return _Level(s, faces, ok, x[rows] + q[ok] / (2 * wn.sigma * length[ok]),
                  _pairs(np.where(ok, 0.0, np.abs(q)), s).sum(axis=1), {i: float(x[r]) for i, r in sink_rows.items()})


def _start(c: _Cut, wn: Network, s: float) -> np.ndarray:
    """The board solve's potentials on the window's reduced nodes, as a start for the iterative solver."""
    fine, w = c.fine, c.w
    li, j, i = np.nonzero(wn.node_index >= 0)  # in the order of the raw node ids
    at = fine.network.node_index[li, np.minimum(w.j0 + (j * s).astype(np.int64), fine.grids[0].ny - 1),
                                 np.minimum(w.i0 + (i * s).astype(np.int64), fine.grids[0].nx - 1)]
    zero = fine.v_source if c.ref is None else fine.v[c.ref]
    v = np.zeros(len(wn.inv))
    v[:len(at)] = np.where(at >= 0, np.nan_to_num(fine.v[at] - zero), 0.0)
    x = np.zeros(len(wn.uniq))
    x[wn.inv[:len(at)]] = v[:len(at)]
    return x


def _shares(c: _Cut, levels: dict[float, _Level], k: int, coarse: DcSolution, uk: np.ndarray
            ) -> tuple[float, dict[float, float], float]:
    """The window's share of pad k's drop: by the board solve itself, and by the window's own solve per cell size (in
    units of the board solve's: 2, 1 and the finer ones). Last, a bound on the effect of boundary current that reaches
    the window's copper on one grid and not on another (a sliver, or a piece that only joins outside the window)."""
    net: Network = c.fine.network
    inside = c.w.pad is None and k in c.held
    net2: Network = coarse.network
    half = _Window(c.w.i0 // 2, c.w.i1 // 2, c.w.j0 // 2, c.w.j1 // 2, c.w.pad)
    qk = _boundary(net2, coarse.grids, c.th, half, uk)  # on faces twice as long
    keys = list(c.q)
    on_face = [np.concatenate([c.q[key][1] for key in keys]), np.repeat(np.concatenate([qk[key][1] for key in keys]), 2)]
    if c.ref is not None:
        on_face = [on_face[0] - (c.fine.v[c.ref] - c.fine.v_source), on_face[1] - uk[np.argmax(net2.inv == _row(net2, c.w.pad))]]
    out, lost = {}, {}
    for s, lv in levels.items():
        q = np.concatenate([_spread(qk[key][0], L, s / 2) for key, L in lv.faces.items()])
        out[s] = float(q[lv.ok] @ lv.u) - (lv.pad_u[k] if inside else 0.0)
        lost[s] = _pairs(np.where(lv.ok, 0.0, np.abs(q)), s).sum(axis=1)
        if s == 1.0:
            c_full = float(q[lv.ok] @ on_face[0][lv.ok]) + (_drop(net, c.fine, k) if inside else 0.0)
    size_j, size_k = (np.abs(_pairs(f, 1.0)).max(axis=1) for f in on_face)
    loose = max(float(np.abs(lv.lost - levels[1.0].lost) @ size_k + np.abs(lost[s] - lost[1.0]) @ size_j)
                for s, lv in levels.items())
    return c_full, out, loose


def _pairs(x: np.ndarray, s: float) -> np.ndarray:
    """Face values on a grid s times the board solve's cell size, one row per pair of that solve's faces."""
    return x.reshape(-1, round(2 / s))


def _inside(b, rect) -> bool:
    return b[0] >= rect[0] and b[1] >= rect[1] and b[2] <= rect[2] and b[3] <= rect[3]


def _cut(board: Board, rail: Rail, pads, w: _Window, fine: DcSolution, u: np.ndarray, net_cu: dict) -> _Cut:
    net: Network = fine.network
    g0, h = fine.grids[0], fine.h
    scales = [2.0, 1.0] + [s for s in (0.5, 0.25) if (w.i1 - w.i0) * (w.j1 - w.j0) / s**2 <= MAX_WINDOW_CELLS]
    if len(scales) < 3:
        raise _Unavailable
    rect = (g0.x0 + w.i0 * h, g0.y0 + w.j0 * h, g0.x0 + w.i1 * h, g0.y0 + w.j1 * h)
    held = [i for i, (_, p) in enumerate(pads) if _inside(pad_polygon(p).bounds, rect)]
    rim = (rect[0] - h, rect[1] - h, rect[2] + h, rect[3] + h)
    edges = {l: _edges(net_cu[l].intersection(box(*rim))) for l in net.layers}
    mine = [p for p in board.pads if p.net == rail.net and _inside(pad_polygon(p).bounds, rim)
            and p.ref not in {t.ref for t in (rail.source, *rail.sinks)}]
    inside = {pads[i][0].ref for i in held if i != w.pad}
    mine += [pads[i][1] for i in held if i != w.pad]
    if w.pad is None:
        mine += _terminal_pads(board, rail, rail.source)
        source = Terminal(rail.source.ref, voltage=0.0)
    else:
        mine.append(replace(pads[w.pad][1], ref="(held pad)"))
        source = Terminal("(held pad)", voltage=0.0)
    vias = [v for v in board.vias
            if v.net == rail.net and rect[0] <= v.center[0] < rect[2] and rect[1] <= v.center[1] < rect[3]]
    th = [board.stackup.layer(l).thickness for l in net.layers]
    return _Cut(w, fine, replace(board, pads=mine, vias=vias),
                Rail(rail.net, source, [Terminal(t.ref, current=0.0) for t in rail.sinks if t.ref in inside], rail.temp_c),
                {l: net_cu[l].intersection(box(*rect)) for l in net.layers}, edges, rect, scales, th, held,
                _boundary(net, fine.grids, th, w, u), None if w.pad is None else int(np.argmax(net.inv == _row(net, w.pad))))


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
    """The currents `q` through the faces of one grid on the faces of a grid s times its cell size, holding `length`."""
    if s == 1:
        return q
    if s > 1:
        return q.reshape(-1, int(s)).sum(axis=1)
    m = round(1 / s)
    part = length.reshape(-1, m)
    total = part.sum(axis=1, keepdims=True)
    return (q[:, None] * np.divide(part, total, out=np.zeros_like(part), where=total > 0)).ravel()
