"""A signal as a graph of its copper (tracks, arcs, via barrels, pads, series parts) and the path between two pads.

A length is measured along the centre lines, from pad centre to pad centre, as KiCad's length tuning does: the part inside a
pad is the straight line to the pad's centre. Branches off the path are listed apart and never added to it. Copper pours are
not followed: a pad reached only through one is not on the graph, and the caller says so.
"""

from __future__ import annotations

import heapq
import itertools
import math
from dataclasses import dataclass, field, replace

from shapely.geometry import Point

from ..arcs import arc_points
from ..geometry import _shapes, pad_polygon
from ..model import Board, Pad, Pt

SAME = 1e-6  # m: points closer than this are one point
MIN_STUB_M = 0.5e-3  # shorter branches are the ends of tracks inside pads and corners


@dataclass(frozen=True)
class Step:
    """One piece of a path, in its direction. track: pts and width on `layer`; via: a barrel from `layer` to `layer2`; pad: the
    straight line inside a pad or between a track's end and what it touches; part: through a series part `ref`."""
    kind: str  # "track" | "via" | "pad" | "part"
    length: float
    net: str
    layer: str = ""
    pts: tuple[Pt, ...] = ()
    width: float = 0.0
    layer2: str = ""
    ref: str = ""
    span: tuple[str, str] = ("", "")  # via: the layers its barrel really joins
    uuid: str = ""

    def reversed(self) -> Step:
        return replace(self, pts=self.pts[::-1], layer=self.layer2 or self.layer, layer2=self.layer if self.layer2 else "")


@dataclass(frozen=True)
class Stub:
    length: float
    at: Pt  # where it leaves the path
    end: str  # "U3.7", or "" for an open end
    kind: str  # "track" | "via"
    layer: str = ""


@dataclass(frozen=True)
class Path:
    start: Pad
    end: Pad
    steps: tuple[Step, ...]
    stubs: tuple[Stub, ...]
    edges: tuple[int, ...] = ()  # of the graph, one per step

    @property
    def length(self) -> float:
        return sum(s.length for s in self.steps)


@dataclass
class Graph:
    pads: list[Pad] = field(default_factory=list)
    edges: list[tuple[int, int, Step]] = field(default_factory=list)
    adj: dict[int, list[int]] = field(default_factory=dict)  # node -> edges
    where: list[tuple[str, Pt]] = field(default_factory=list)  # node -> (layer, point)
    pad_node: dict[int, int] = field(default_factory=dict)  # index in pads -> its node on its first layer
    node_pad: dict[int, int] = field(default_factory=dict)
    barrels: dict[int, tuple[Pt, float]] = field(default_factory=dict)

    def node(self, layer: str, at: Pt) -> int:
        self.where.append((layer, at))
        self.adj[len(self.where) - 1] = []
        return len(self.where) - 1

    def join(self, a: int, b: int, step: Step) -> None:
        self.edges.append((a, b, step))
        self.adj[a].append(len(self.edges) - 1)
        self.adj[b].append(len(self.edges) - 1)

    def _spread(self, sources: list[int], blocked: frozenset[int] = frozenset()) -> tuple[dict[int, float], dict[int, int]]:
        """Shortest distances from the sources and the edge each node was reached by, over edges not in `blocked`."""
        dist, came, done = dict.fromkeys(sources, 0.0), {}, set()
        heap = [(0.0, n) for n in sources]
        while heap:
            d, n = heapq.heappop(heap)
            if n in done:
                continue
            done.add(n)
            for e in self.adj[n]:
                if e in blocked:
                    continue
                a, b, step = self.edges[e]
                m = b if a == n else a
                if m not in done and d + step.length < dist.get(m, math.inf):
                    dist[m], came[m] = d + step.length, e
                    heapq.heappush(heap, (dist[m], m))
        return dist, came

    def path(self, start: int, end: int, stack=None) -> Path | None:
        """From pads[start] to pads[end], or None when no track joins them. stack: the board's Stackup, for via stubs."""
        a, b = self.pad_node[start], self.pad_node[end]
        dist, came = self._spread([a])
        if b not in dist:
            return None
        steps, on, used = [], [b], []
        n = b
        while n != a:
            e = came[n]
            p, q, step = self.edges[e]
            used.append(e)
            steps.append(step if q == n else step.reversed())
            n = p if q == n else q
            on.append(n)
        stubs = self._stubs(on, frozenset(used))
        if stack is not None:
            stubs += _via_stubs(steps[::-1], stack, stubs)
        return Path(self.pads[start], self.pads[end], tuple(steps[::-1]), tuple(stubs), tuple(used[::-1]))

    def reached(self, start: int) -> set[int]:
        """The pads joined to pads[start] by tracks, itself included."""
        dist, _ = self._spread([self.pad_node[start]])
        return {i for i, n in self.pad_node.items() if n in dist}

    def _stubs(self, on: list[int], used: frozenset[int]) -> list[Stub]:
        """The longest branch at each place where copper leaves the path."""
        dist, came = self._spread(on, used)
        best: dict[int, tuple[float, bool, int]] = {}
        for n, d in dist.items():
            if n not in came:
                continue
            m, tracked = n, 0.0
            while m in came:
                p, q, step = self.edges[came[m]]
                tracked += step.length if step.kind != "pad" else 0.0
                m = p if q == m else q
            got = (round(d, 9), n in self.node_pad, n)  # at the same length a pad names the end
            if tracked > MIN_STUB_M and got > best.get(m, (0.0, False, 0)):
                best[m] = got
        out = []
        for root, (d, _, n) in best.items():
            p = self.node_pad.get(n)
            out.append(Stub(d, self.where[root][1], f"{self.pads[p].ref}.{self.pads[p].number}" if p is not None else "",
                            "track", self.where[root][0]))
        return sorted(out, key=lambda s: -s.length)


def _via_stubs(steps: list[Step], stack, branches: list[Stub]) -> list[Stub]:
    """The unused ends of the barrels on the path. A barrel's steps follow each other, so its first and last layer are the
    ones the signal uses; a branch that leaves at the barrel uses more of it and is listed already."""
    out, k = [], 0
    while k < len(steps):
        if steps[k].kind != "via":
            k += 1
            continue
        j = k
        while j + 1 < len(steps) and steps[j + 1].kind == "via" and steps[j + 1].pts == steps[k].pts:
            j += 1
        lay = sorted((stack.index(steps[k].layer), stack.index(steps[j].layer2)))
        top, bottom = stack.index(steps[k].span[0]), stack.index(steps[k].span[1])
        names = [c.name for c in stack.copper]
        at = steps[k].pts[0]
        taken = any(math.dist(b.at, at) < SAME for b in branches)
        for a, b in ((top, lay[0]), (lay[1], bottom)):
            if b > a and not taken:
                out.append(Stub(stack.z_center(names[a], names[b]), at, "", "via", names[a if a < lay[0] else b]))
        k = j + 1
    return out


def polyline_length(pts) -> float:
    return sum(math.dist(p, q) for p, q in itertools.pairwise(pts))


def _nearest(pts, p: Pt) -> tuple[float, float, Pt]:
    """(distance, position along the line, the point) of the point of the polyline nearest to p."""
    best, run = (math.inf, 0.0, pts[0]), 0.0
    for a, b in itertools.pairwise(pts):
        dx, dy = b[0] - a[0], b[1] - a[1]
        n = dx * dx + dy * dy
        t = 0.0 if n == 0 else min(1.0, max(0.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n))
        q = (a[0] + t * dx, a[1] + t * dy)
        d, seg = math.dist(p, q), math.sqrt(n)
        if d < best[0] - 1e-12:
            best = (d, run + t * seg, q)
        run += seg
    return best


def _cut(pts, at: list[float]) -> list[tuple[Pt, ...]]:
    """The polyline cut at these positions along it (sorted, strictly inside)."""
    out, cur, run, k = [], [pts[0]], 0.0, 0
    for a, b in itertools.pairwise(pts):
        seg = math.dist(a, b)
        while k < len(at) and at[k] < run + seg - 1e-12:
            t = (at[k] - run) / seg
            q = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
            if cur[-1] != q:
                cur.append(q)
            out.append(tuple(cur))
            cur = [q]
            k += 1
        cur.append(b)
        run += seg
    out.append(tuple(cur))
    return out


@dataclass
class _Line:
    layer: str
    net: str
    pts: tuple[Pt, ...]
    width: float
    uuid: str
    length: float
    marks: list[tuple[float, int]] = field(default_factory=list)  # (position, node) of what joins it


def net_graph(board: Board, nets: list[str], series: tuple[str, ...] = ()) -> Graph:
    """The copper of these nets, joined through the two-pad parts in `series`."""
    g = Graph()
    names = [c.name for c in board.stackup.copper]
    wanted = set(nets)
    lines: list[_Line] = []
    idx = _shapes(board)
    for key in [(lay, net) for net in nets for lay in names]:
        for t in idx.tracks.get(key, ()):
            if math.dist(t.start, t.end) > 1e-9:
                lines.append(_Line(t.layer, t.net, (t.start, t.end), t.width, t.uuid, math.dist(t.start, t.end)))
        for a in idx.arcs.get(key, ()):
            pts = tuple(arc_points(a.start, a.mid, a.end, max_err=1e-7))
            lines.append(_Line(a.layer, a.net, pts, a.width, a.uuid, polyline_length(pts)))
    grid: dict[tuple[str, str, int, int], list[int]] = {}
    size = 1e-3

    def cells(x0, y0, x1, y1):
        return [(i, j) for i in range(math.floor(x0 / size), math.floor(x1 / size) + 1)
                for j in range(math.floor(y0 / size), math.floor(y1 / size) + 1)]
    for k, ln in enumerate(lines):
        for a, b in zip(ln.pts, ln.pts[1:]):
            h = ln.width / 2 + SAME
            for c in cells(min(a[0], b[0]) - h, min(a[1], b[1]) - h, max(a[0], b[0]) + h, max(a[1], b[1]) + h):
                got = grid.setdefault((ln.layer, ln.net, *c), [])
                if not got or got[-1] != k:
                    got.append(k)

    def near(layer, net, p, reach):
        seen = {k for c in cells(p[0] - reach, p[1] - reach, p[0] + reach, p[1] + reach)
                for k in grid.get((layer, net, *c), ())}
        return sorted(seen)

    ends: dict[tuple[int, int], int] = {}  # (line, 0 | 1) -> node
    points: dict[tuple[str, str, int, int], list[int]] = {}

    def point_node(layer, net, p) -> tuple[int, bool]:
        """The node of a track end at p, and whether it was there already."""
        i, j = round(p[0] / SAME), round(p[1] / SAME)
        for di in (0, -1, 1):
            for dj in (0, -1, 1):
                for n in points.get((layer, net, i + di, j + dj), ()):
                    if math.dist(g.where[n][1], p) <= SAME:
                        return n, True
        n = g.node(layer, p)
        points.setdefault((layer, net, i, j), []).append(n)
        return n, False

    shared: dict[int, int] = {}
    for k, ln in enumerate(lines):
        for e, p in ((0, ln.pts[0]), (1, ln.pts[-1])):
            n, _ = point_node(ln.layer, ln.net, p)
            ends[k, e] = n
            shared[n] = shared.get(n, 0) + 1
    held = {n for n, c in shared.items() if c > 1}  # track ends that already join something

    def link(layer, net, a, b, uuid=""):
        pa, pb = g.where[a][1], g.where[b][1]
        g.join(a, b, Step("pad", math.dist(pa, pb), net, layer, (pa, pb), uuid=uuid))

    def attach(n, k, pos, q):
        """Joins node n to line k at position pos (point q)."""
        ln = lines[k]
        if pos <= SAME:
            m = ends[k, 0]
        elif pos >= ln.length - SAME:
            m = ends[k, 1]
        else:
            m = next((m for at, m in ln.marks if abs(at - pos) <= SAME), None)
            if m is None:
                m = n if math.dist(g.where[n][1], q) <= SAME else g.node(ln.layer, q)
                ln.marks.append((pos, m))
        if m != n:
            link(ln.layer, ln.net, n, m)

    # pads and vias: a node per layer they have copper on, joined by the barrel
    def barrel(at, net, layers, span, uuid):
        nodes = [g.node(lay, at) for lay in layers]
        for a, b, la, lb in zip(nodes, nodes[1:], layers, layers[1:]):
            g.join(a, b, Step("via", board.stackup.z_center(la, lb), net, la, (at, at), layer2=lb, span=span, uuid=uuid))
        return nodes

    side = {f.ref: f.layer for f in board.footprints}
    pad_nodes = []  # (pad, layer, node, polygon)
    for p in board.pads:
        if p.net not in wanted or not p.layers:
            continue
        poly = pad_polygon(p)
        nodes = barrel(p.center, p.net, p.layers, (p.layers[0], p.layers[-1]), p.uuid) if p.drill > 0 and len(p.layers) > 1 \
            else [g.node(p.layers[0], p.center)]
        g.pads.append(p)
        i = len(g.pads) - 1
        g.pad_node[i] = nodes[-1 if side.get(p.ref) == names[-1] else 0]  # where the part's lead meets the board
        for lay, n in zip(p.layers, nodes):
            g.node_pad[n] = i
            pad_nodes.append((p, lay, n, poly))
        for lay, n in zip(p.layers, nodes):
            r = max(math.dist(p.center, c) for c in poly.exterior.coords) if poly.geom_type == "Polygon" else max(p.size)
            for k in near(lay, p.net, p.center, r):
                ln = lines[k]
                for e, q in ((0, ln.pts[0]), (1, ln.pts[-1])):
                    if poly.distance(Point(q)) <= SAME and not any(g.edges[x][2].kind == "pad" and n in g.edges[x][:2]
                                                                 for x in g.adj[ends[k, e]]):
                        if ends[k, e] != n:
                            link(lay, p.net, ends[k, e], n)
                        held.add(ends[k, e])
                d, pos, q = _nearest(ln.pts, p.center)
                if d <= SAME < pos < ln.length - SAME:
                    attach(n, k, pos, q)
            if not any(g.edges[x][2].kind == "pad" for x in g.adj[n]):  # no track ends in the pad: one may cross it
                over = sorted((*_nearest(lines[k].pts, p.center), k) for k in near(lay, p.net, p.center, r))
                over = [x for x in over if poly.distance(Point(x[2])) <= SAME]
                for _, pos, q, k in over[:1]:
                    attach(n, k, pos, q)
    for v in board.vias:
        if v.net not in wanted:
            continue
        a, b = sorted((board.stackup.index(v.layers[0]), board.stackup.index(v.layers[1])))
        layers = names[a:b + 1]
        nodes = barrel(v.center, v.net, layers, (names[a], names[b]), v.uuid)
        for lay, n in zip(layers, nodes):
            got = [(*_nearest(lines[k].pts, v.center), k) for k in near(lay, v.net, v.center, v.diameter / 2)]
            exact = [x for x in got if x[0] <= SAME]
            touching = sorted(x for x in got if x[0] <= v.diameter / 2)
            for _, pos, q, k in exact or touching[:1]:
                before = len(g.edges)
                attach(n, k, pos, q)
                if len(g.edges) > before:
                    held.update(g.edges[-1][:2])
            for p, play, pn, poly in pad_nodes:
                if play == lay and p.net == v.net and poly.distance(Point(v.center)) <= SAME:
                    link(lay, v.net, n, pn)
    # track ends on other tracks: at a point of one (always), else on its copper (only an end that joins nothing yet)
    for (k, e), n in ends.items():
        ln, p = lines[k], g.where[n][1]
        got = sorted((*_nearest(lines[j].pts, p), j) for j in near(ln.layer, ln.net, p, ln.width / 2) if j != k)
        exact = [x for x in got if x[0] <= SAME < x[1] < lines[x[3]].length - SAME]
        loose = [x for x in got if SAME < x[0] <= max(lines[x[3]].width, ln.width) / 2] if n not in held else []
        for _, pos, q, j in exact or loose[:1]:
            attach(n, j, pos, q)
    for k, ln in enumerate(lines):
        marks = sorted(ln.marks)
        chain = [ends[k, 0], *(m for _, m in marks), ends[k, 1]]
        for a, b, pts in zip(chain, chain[1:], _cut(ln.pts, [at for at, _ in marks])):
            if a != b:
                g.join(a, b, Step("track", polyline_length(pts), ln.net, ln.layer, pts, ln.width, uuid=ln.uuid))
    for ref in series:
        two = [i for i, p in enumerate(g.pads) if p.ref == ref]
        if len(two) == 2 and g.pads[two[0]].net != g.pads[two[1]].net:
            g.join(g.pad_node[two[0]], g.pad_node[two[1]], Step("part", 0.0, "", ref=ref))
    return g
