"""Fix suggestions: more vias or wider copper where a solved net is over a current limit, each one solved again.

Nothing is guessed about the effect: the change is made on a copy of the board, the net is solved again on the same mesh with
the same currents, and the share of the current limit and the drop at the net's worst load are compared.

Room. A new via must reach the net's copper on the layers its current changes between: it lands on it, or gets a strip of new
copper as wide as itself from the via it helps. It keeps CLEARANCE from other nets' tracks, pads and vias on every layer it
passes, from the board's edge, and from every other hole. Added copper keeps the same clearance on its layer. Of other nets' pours only the ground's (`yields`) may be pushed back by it, which KiCad's refill
does: taking copper from another supply or a switching node would trade one fault for another. A via may pass through any
pour, as every via does. Other nets are not solved again with those cut-backs. The clearance is an assumption (the design rules are not in the board file): KiCad's DRC decides."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace

import numpy as np
import shapely
from scipy import ndimage
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
from shapely.ops import split, unary_union

from .arcs import arc_points
from .dc.loading import MERGE_MM, copper_share, necks
from .dc.network import DcSolution, Rail, solve_dc_once
from .findings import segment_limits_a
from .geometry import QUAD_SEGS, net_copper, pad_polygon
from .model import Board, Via, Zone

CLEARANCE = 0.2e-3  # m, copper to other copper and hole to hole
EDGE = 0.5e-3  # m, copper to the board's edge
REACH = 3e-3  # m: a new via further from the one it helps takes little of its current
GRID = 0.1e-3  # m, step of the places tried for a via
CLUSTER = 2e-3  # m: vias over their limit closer than this are helped together
MAX_FIXES = 8
MARGIN = 1.05  # aim a little under the limit
MIN_ROOM = 0.15  # of the wanted copper: less is no fix
DEFAULT_VIA = (0.6e-3, 0.3e-3)


@dataclass(frozen=True)
class Solved:
    """One solved net: the rail it was solved as (its currents) and the solution, `loading` included."""
    net: str
    rail: Rail
    sol: DcSolution
    merge: bool = False


@dataclass
class Fix:
    kind: str  # "vias" | "copper"
    net: str
    layers: tuple[str, ...]  # the layers the vias must join, or the one layer of the copper
    at: tuple[float, float]  # m, the worst place
    share_before: float
    load: str  # the net's worst load
    drop_before: float  # V, on this net only
    vias: list[Via] = field(default_factory=list)
    copper: dict[str, MultiPolygon] = field(default_factory=dict)  # new copper by layer
    width: tuple[float, float] | None = None  # m, now and wanted
    share_after: float | None = None  # None: not solved, no room
    drop_after: float | None = None
    takes_from: tuple[str, ...] = ()  # nets whose zone fill gives way
    partial: bool = False  # less than was wanted fits
    helps: tuple[str, ...] = ()  # the barrels a via fix is for
    stretch: object = None  # the copper over its limit

    @property
    def fits(self) -> bool:
        return self.share_after is not None


class _Shapes:
    """What other nets have in the way, by layer, for quick local queries."""

    def __init__(self, board: Board, yields: set[str] = frozenset()):
        self.board, self.yields = board, yields
        geoms, self.layers, self.nets, self.refs = [], [], [], []
        order = [c.name for c in board.stackup.copper]

        def add(g, layers, net, ref=""):
            geoms.append(g)
            self.layers.append(frozenset(layers))
            self.nets.append(net)
            self.refs.append(ref)  # a pad's part
        lines = [LineString([t.start, t.end]) if t.start != t.end else Point(t.start) for t in board.tracks]
        for t, g in zip(board.tracks, shapely.buffer(lines, [t.width / 2 for t in board.tracks]) if lines else []):
            add(g, (t.layer,), t.net)
        for a in board.arcs:
            add(LineString(arc_points(a.start, a.mid, a.end)).buffer(a.width / 2), (a.layer,), a.net)
        for z in board.zones:  # teardrops give way to nothing: they are the ends of tracks, no pour
            for k in z.teardrops:
                if len(z.filled[k]) > 2:
                    add(Polygon(z.filled[k]).buffer(0), (z.layer,), z.net)
        self.first_hole = len(geoms)
        for p in board.pads:
            add(pad_polygon(p), order if p.drill else p.layers, p.net, p.ref)
        self.first_via = len(geoms)
        for v in board.vias:
            i, j = sorted((order.index(v.layers[0]), order.index(v.layers[1])))
            add(Point(v.center).buffer(v.diameter / 2), order[i:j + 1], v.net)
        self.first_pour = len(geoms)
        for z in board.zones:
            for ring in z.pours:
                if len(ring) > 2 and z.net not in yields:
                    add(Polygon(ring).buffer(0), (z.layer,), z.net)
        self.geoms = np.array(geoms, dtype=object)
        self.tree = shapely.STRtree(self.geoms)
        edge = Polygon(board.outline) if len(board.outline) > 2 else None
        self.inside = edge.buffer(0) if edge is not None else None

    def near(self, area, layers: set[str], net: str, via: bool = False):
        """Union of what new copper of `net` on `layers` near `area` must keep clear of. via: a new via instead, which also
        keeps clear of this net's own pads and vias but passes through pours."""
        hit = [k for k in self.tree.query(area) if self.layers[k] & layers and not (via and k >= self.first_pour)
               and (self.nets[k] != net or (via and k >= self.first_hole))]
        return unary_union(list(self.geoms[hit])) if hit else MultiPolygon()


def _on_cells(mask: np.ndarray, g) -> object:
    """The cells of `mask` as one polygon, m: runs along x, joined."""
    out = []
    for j in np.flatnonzero(mask.any(axis=1)):
        edge = np.flatnonzero(np.diff(np.pad(mask[j].astype(np.int8), 1)))
        out += [box(g.x0 + a * g.h, g.y0 + j * g.h, g.x0 + b * g.h, g.y0 + (j + 1) * g.h) for a, b in edge.reshape(-1, 2)]
    return unary_union(out)


def _no_holes(p: Polygon) -> list[Polygon]:
    """`p` cut into pieces without holes: a board's zone fill is stored as single rings."""
    if not p.interiors:
        return [p]
    x0, y0, x1, y1 = p.bounds
    x = Polygon(p.interiors[0]).centroid.x
    return [q for part in split(p, LineString([(x, y0 - 1), (x, y1 + 1)])).geoms if part.geom_type == "Polygon"
            for q in _no_holes(part)]


def with_fixes(board: Board, fixes: list[Fix]) -> Board:
    """A copy of the board with the new vias and the added copper in it."""
    zones = [Zone(f.net, layer, [list(q.exterior.coords)[:-1]])
             for f in fixes for layer, g in f.copper.items() for p in g.geoms for q in _no_holes(p)]
    return replace(board, vias=[*board.vias, *(v for f in fixes for v in f.vias)], zones=[*board.zones, *zones])


def _via_shares(board: Board, sol: DcSolution) -> dict[str, tuple[float, object]]:
    """Per barrel (share of its limit, its most loaded segment)."""
    out: dict[str, tuple[float, object]] = {}
    for v, lim in zip(sol.vias, segment_limits_a(board, [v.name for v in sol.vias])):
        k = abs(v.current) / lim if v.connected and lim else 0.0
        if v.name not in out or k > out[v.name][0]:
            out[v.name] = (k, v)
    return out


def _joined(board: Board, sol: DcSolution, name: str, worst: float) -> tuple[str, str]:
    """The ends of the run of layers through which the barrel carries at least half of its highest current."""
    order = [c.name for c in board.stackup.copper]
    used = [v for v in sol.vias if v.name == name and abs(v.current) >= 0.5 * worst]
    return (min((v.from_layer for v in used), key=order.index), max((v.to_layer for v in used), key=order.index))


def _multi(g) -> MultiPolygon:
    parts = [p for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and not p.is_empty]
    return MultiPolygon(parts)


def places(net_cu: dict, shapes: _Shapes, net: str, around: list[tuple[float, float]], ends: tuple[str, str],
           diameter: float, n: int) -> tuple[list[tuple[float, float]], dict[str, MultiPolygon]]:
    """Up to n centres for a new through via of `net`, and the copper they need on `ends`: first those that land on the net's
    copper, then those a strip from the nearest of `around` can reach, the nearest first."""
    area = unary_union([Point(p).buffer(REACH) for p in around])
    ok = area
    if shapes.inside is not None:
        ok = ok.intersection(shapes.inside.buffer(-EDGE - diameter / 2))
    every = {c.name for c in shapes.board.stackup.copper}
    ok = ok.difference(shapes.near(area.buffer(diameter), every, net, via=True).buffer(CLEARANCE + diameter / 2))
    for k in shapes.board.keepouts:
        if len(k.rings[0]) > 2:
            ok = ok.difference(Polygon(k.rings[0]).buffer(diameter / 2))
    if ok.is_empty:
        return [], {}
    x0, y0, x1, y1 = ok.bounds
    x, y = (a.ravel() for a in np.meshgrid(np.arange(x0, x1 + GRID, GRID), np.arange(y0, y1 + GRID, GRID)))
    shapely.prepare(ok)
    m = shapely.contains_xy(ok, x, y)
    x, y = x[m], y[m]
    if not len(x):
        return [], {}
    far = np.array([np.hypot(x - a, y - b) for a, b in around])
    old = np.array(around)[far.argmin(axis=0)]
    d = far.min(axis=0)
    strips = shapely.buffer(shapely.linestrings(np.stack([old, np.column_stack([x, y])], axis=1)), diameter / 2)
    lands, usable = np.ones(len(x), bool), np.ones(len(x), bool)
    here = {layer: net_cu.get(layer, MultiPolygon()).intersection(area.buffer(diameter)) for layer in dict.fromkeys(ends)}
    for layer, cu in here.items():
        inner = cu.buffer(-diameter / 2)
        on = shapely.contains_xy(inner, x, y) if not inner.is_empty else np.zeros(len(x), bool)
        block = shapes.near(area.buffer(diameter), {layer}, net)
        shapely.prepare(block)
        clear = on.copy()
        clear[~on] = True if block.is_empty else shapely.distance(strips[~on], block) >= CLEARANCE
        lands &= on
        usable &= clear
    out: list[int] = []
    free = usable.copy()
    for k in np.lexsort((d, ~lands)):
        if free[k]:
            out.append(k)
            if len(out) == n:
                break
            free &= np.hypot(x - x[k], y - y[k]) >= diameter + CLEARANCE
    copper = {}
    for layer, cu in here.items():
        new = _multi(unary_union([strips[k] for k in out]).difference(cu)) if out else MultiPolygon()
        if new.area > 1e-12:  # m^2: a millionth of a mm^2 is rounding
            copper[layer] = new
    return [(float(x[k]), float(y[k])) for k in out], copper


def _worst_load(s: Solved) -> tuple[str, float]:
    ref = max(s.sol.load_drops, key=s.sol.load_drops.get)
    return ref, s.sol.load_drops[ref]


def _candidates(board: Board, s: Solved) -> list[Fix]:
    load, drop = _worst_load(s)
    base = {"net": s.net, "load": load, "drop_before": drop}
    out = []
    over = sorted(((k, v) for k, v in _via_shares(board, s.sol).values() if k > 1), key=lambda t: -t[0])
    groups: list[list] = []
    for k, v in over:
        ends = _joined(board, s.sol, v.name, abs(v.current))
        for g in groups:
            if g[0] == ends and math.hypot(v.x - g[1][0][1].x, v.y - g[1][0][1].y) <= CLUSTER:
                g[1].append((k, v))
                break
        else:
            groups.append([ends, [(k, v)]])
    for ends, members in groups:
        k, v = members[0]
        out.append(Fix("vias", layers=ends, at=(v.x, v.y), share_before=k, helps=tuple(m.name for _, m in members), **base))
    for n in necks(board, s.sol):
        out.append(Fix("copper", layers=(n.layer,), at=(n.x, n.y), share_before=n.share, width=(n.width, n.needed * MARGIN),
                       **base))
    return out


def _via_size(board: Board, net: str, helps: tuple[str, ...]) -> tuple[float, float, tuple[str, str]]:
    """Diameter, drill and span of a new via: as the one it helps, else the net's most common through via."""
    ends = (board.stackup.copper[0].name, board.stackup.copper[-1].name)
    for name in helps:
        if name.startswith("via "):
            v = board.vias[int(name[4:])]
            return v.diameter, v.drill, v.layers
    for pool in ([v for v in board.vias if v.net == net], board.vias):
        sizes = Counter((v.diameter, v.drill) for v in pool if set(v.layers) == set(ends))
        if sizes:
            return *sizes.most_common(1)[0][0], ends
    return *DEFAULT_VIA, ends


class _Work:
    """One solved net, its copper and the change of one fix on it."""

    def __init__(self, board: Board, shapes: _Shapes, s: Solved):
        self.board, self.shapes, self.s = board, shapes, s
        self.cu = net_copper(board, s.net)

    def solve(self, board: Board) -> DcSolution:
        cu = net_copper(board, self.s.net)
        sol = solve_dc_once(board, self.s.rail, self.s.sol.h, guess=self.s.sol, net_cu=cu, merge=self.s.merge)
        return replace(sol, loading=copper_share(board, sol, cu))

    def fit(self, f: Fix, n: int | None = None) -> bool:
        """Put the fix's vias or copper where there is room; False when there is none."""
        if f.kind == "vias":
            v = [self.board.vias[int(h[4:])].center if h.startswith("via ") else f.at for h in f.helps]
            d, drill, span = _via_size(self.board, f.net, f.helps)
            want = n or max(1, math.ceil(f.share_before * MARGIN * len(f.helps)) - len(f.helps))
            got, f.copper = places(self.cu, self.shapes, f.net, v, f.layers, d, want)
            f.partial = len(got) < want
            f.vias = [Via(f.net, at, d, drill, span) for at in got]
            f.takes_from = self._pours(f)
            return bool(got)
        layer, (now, wanted) = f.layers[0], f.width
        grid = next(k for k, g in enumerate(self.s.sol.grids) if g.layer == layer)
        g, share = self.s.sol.grids[grid], np.nan_to_num(self.s.sol.loading[grid][0])
        labels, _ = ndimage.label(_spread(share > 1, MERGE_MM * 0.5e-3 / g.h), structure=np.ones((3, 3)))
        j, i = int((f.at[1] - g.y0) / g.h), int((f.at[0] - g.x0) / g.h)
        f.stretch = _on_cells((labels == labels[j, i]) & (share > 1), g)
        goal = f.stretch.buffer((wanted - now) / 2, quad_segs=QUAD_SEGS).difference(self.cu[layer])
        room = goal.difference(self.shapes.near(goal.buffer(CLEARANCE), {layer}, f.net).buffer(CLEARANCE))
        if self.shapes.inside is not None:
            room = room.intersection(self.shapes.inside.buffer(-EDGE))
        room = room.buffer(-g.h / 2).buffer(g.h / 2)  # slivers no fab can make
        parts = [p for p in getattr(room, "geoms", [room]) if p.geom_type == "Polygon" and p.area > 4 * g.h ** 2
                 and p.distance(self.cu[layer]) < g.h]
        new = MultiPolygon(parts)
        if goal.is_empty or new.area < MIN_ROOM * goal.area:
            return False
        f.copper = {layer: new}
        f.partial = new.area < 0.9 * goal.area
        f.takes_from = self._pours(f)
        return True

    def _pours(self, f: Fix) -> tuple[str, ...]:
        """The nets whose zone fill the new copper takes room from."""
        return tuple(sorted({z.net for z in self.board.zones if z.net != f.net and z.layer in f.copper
                             and any(len(r) > 2 and Polygon(r).buffer(0).intersects(f.copper[z.layer]) for r in z.pours)}))

    def judge(self, f: Fix, board: Board, sol: DcSolution) -> None:
        """The place's highest share of its limit, and the drop at the same load, after the change."""
        f.drop_after = sol.load_drops[f.load]
        if f.kind == "vias":
            shares = _via_shares(board, sol)
            f.share_after = max(shares.get(n, (0.0, None))[0]
                                for n in (*f.helps, *(f"via {k}" for k, v in enumerate(board.vias) if v in f.vias)))
            return
        k = next(k for k, g in enumerate(sol.grids) if g.layer == f.layers[0])
        g, share = sol.grids[k], sol.loading[k][0]
        x0, y0, x1, y1 = f.stretch.bounds
        a, b = max(0, int((y0 - g.y0) / g.h) - 1), max(0, int((x0 - g.x0) / g.h) - 1)
        part = share[a:int((y1 - g.y0) / g.h) + 2, b:int((x1 - g.x0) / g.h) + 2]
        jj, ii = np.nonzero(np.isfinite(part))
        on = shapely.contains_xy(f.stretch.buffer(g.h), g.x0 + (ii + b + 0.5) * g.h, g.y0 + (jj + a + 0.5) * g.h)
        f.share_after = float(part[jj[on], ii[on]].max())


def _spread(mask: np.ndarray, cells: float) -> np.ndarray:
    return ndimage.distance_transform_edt(~mask) <= cells


def count_over(board: Board, sol: DcSolution) -> int:
    """How many vias and separate stretches of copper of a net are over their limit."""
    return sum(k > 1 for k, _ in _via_shares(board, sol).values()) + len(necks(board, sol))


def suggest(board: Board, solved: list[Solved], ground: str,
            tell: Callable[[int, int, str], None] = lambda *_: None) -> tuple[list[Fix], int]:
    """The fixes for what is over a current limit on `solved`, the worst first, each solved alone; and how many places were
    left out (MAX_FIXES)."""
    found = sorted(((f, s) for s in solved for f in _candidates(board, s)), key=lambda t: -t[0].share_before)
    todo, left = found[:MAX_FIXES], max(0, len(found) - MAX_FIXES)
    if not todo:
        return [], 0
    shapes = _Shapes(board, {ground})
    work = {s.net: _Work(board, shapes, s) for s in {id(s): s for _, s in todo}.values()}
    for k, (f, s) in enumerate(todo, start=1):
        tell(k, len(todo) + 1, f"{s.net}: " + ("more vias" if f.kind == "vias" else f"wider copper on {f.layers[0]}"))
        w = work[s.net]
        if not w.fit(f):
            continue
        changed = with_fixes(board, [f])
        w.judge(f, changed, w.solve(changed))
        if f.kind == "vias" and f.share_after > 1 and not f.partial:
            # the current does not spread evenly: the vias next to where it comes from take more. Once more, with the rest
            fewer = (f.vias, f.copper, f.takes_from, f.share_after, f.drop_after)
            w.fit(f, math.ceil((len(f.vias) + len(f.helps)) * f.share_after * MARGIN) - len(f.helps))
            changed = with_fixes(board, [f])
            w.judge(f, changed, w.solve(changed))
            if f.share_after >= fewer[3]:
                f.vias, f.copper, f.takes_from, f.share_after, f.drop_after = fewer
    return [f for f, _ in todo], left


def together(fixes: list[Fix]) -> list[Fix]:
    """The fixes that fit and go together: a via too close to one of an earlier fix is left out."""
    out: list[Fix] = []
    taken: list[Via] = []
    for f in fixes:
        if not f.fits:
            continue
        keep = [v for v in f.vias if all(math.dist(v.center, t.center) >= (v.diameter + t.diameter) / 2 + CLEARANCE - 1e-9
                                         for t in taken)]
        taken += keep
        out.append(replace(f, vias=keep))
    return out
