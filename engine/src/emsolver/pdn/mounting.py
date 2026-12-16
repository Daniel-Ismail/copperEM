"""Decap mounting geometry (spec 6.4): from each pad of a decap, the copper path to the vias that reach its plane,
and the depths of the plane pair below the mounting layer. The closed-form loop inductance built on it is Task 6.

Search rule. From each pad, walk the tracks and arcs of the pad's net on the pad's layer that touch it, and stop at
the first via or plated hole whose span includes both the pad's layer and the target plane layer (the rail plane for
the rail pad, the reference plane for the reference pad). The graph's nodes are track/arc endpoints shared within 1 um;
a segment is split at any node lying within half its width of its centreline (a track ending mid-segment or inside
another track's copper: a T-junction, as KiCad connects it); nodes inside the pad polygon are the start. A via (or
plated hole) whose disk overlaps the pad polygon is reached directly, at escape = pad edge to via centre (0 when the
centre is inside the pad: via-in-pad). If the pad touches a filled zone of its net on its layer (pour-connected decap),
vias inside that same filled polygon are reachable too, at the straight distance from the pad edge to the via centre.
Paths longer than 10 mm are not searched: the decap is then "not locally connected". A via shared with another decap
is used by both.

Several targets per pad: the nearest one sets escape_m / escape_width_m / path_mm; targets whose escape lies within one
diameter of the nearest target of it are listed with it (at most 4, nearest first), each with its own escape in
escapes_m (Task 6 combines each target's escape + barrel as parallel branches). Ties: vias before plated holes, then
board index (vias) or "REF.NUM" (holes).

Units: metres in the model; path_mm is in mm, z = depth below the top surface of the top copper layer (positive
down, Stackup.z_top / z_mid), each point at the mid-plane of its copper layer.
"""

from __future__ import annotations

import heapq
import itertools
import math
from dataclasses import dataclass

import shapely
from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon

from ..arcs import arc_points
from ..geometry import _shapes, pad_polygon
from ..model import Board, Pad, Stackup

SEARCH_CUT_M = 10e-3  # spec 6.4: the escape search stops at 10 mm of path
SNAP_M = 1e-6  # endpoints closer than this are one node
GROUP_MAX = 4  # at most this many targets (vias + plated holes) listed per pad
_FILLS_KEY = "_emsolver_mount_fills"


@dataclass(frozen=True)
class PadMount:
    pad: str  # "C12.1"
    net: str
    escape_m: float  # copper path length pad edge -> nearest via centre (0 for via-in-pad); == min(escapes_m)
    escape_width_m: float  # narrowest track width on the path (pad width across the path if no track is used)
    vias: tuple[int, ...]  # board.vias indices reaching the target plane layer, nearest first
    holes: tuple[str, ...]  # plated pads ("REF.NUM") reaching the target plane layer, used as vias, nearest first
    path_mm: tuple[tuple[float, float, float], ...]  # pad centre -> via -> plane z (mm, z down from the board top)
    escapes_m: tuple[float, ...]  # per target, parallel to vias + holes in that order (vias first, then holes)


@dataclass(frozen=True)
class MountGeometry:
    """Mounting geometry of one decap.

    depth_m and pair_h_m are Stackup.z_between (insulation, surface to surface) from the mounting layer to the nearer
    and the farther plane of the pair. depth_m == 0 means the part is mounted on a plane layer itself (e.g. a 2-layer
    board with the rail plane on the mounting side); the loop height is then pair_h_m. A via barrel between two layers
    is z_mid(b) - z_mid(a) (== Stackup.z_center), not z_between."""

    ref: str
    side_layer: str  # mounting copper layer
    rail: PadMount
    ret: PadMount
    plane_layers: tuple[str, str]  # (rail plane, reference plane) as used by pdn.find_plane
    depth_m: float  # mounting layer to the nearer plane (Stackup.z_between); 0 = mounted on a plane layer
    pair_h_m: float  # mounting layer to the farther plane of the pair (Stackup.z_between)


def z_mid_mm(st: Stackup, layer: str) -> float:
    """Depth of a copper layer's mid-plane below the top surface of the top copper layer, mm (Stackup.z_mid)."""
    return st.z_mid(layer) * 1e3


def _spans(st: Stackup, span: tuple[str, str], *layers: str) -> bool:
    a, b = sorted((st.index(span[0]), st.index(span[1])))
    return all(a <= st.index(l) <= b for l in layers)


def _width_across(geom, d: tuple[float, float]) -> float:
    """Extent of `geom` (any geometry, e.g. a multi-part custom pad) perpendicular to direction d."""
    n = math.hypot(*d)
    if n == 0:
        return 0.0
    px, py = -d[1] / n, d[0] / n
    proj = [x * px + y * py for x, y in shapely.get_coordinates(geom)]
    return max(proj) - min(proj)


def _fills(board: Board, layer: str, net: str) -> list:
    """The filled polygons of `net` on `layer`, repaired (is_valid / buffer(0)), cached on the board per (layer, net)
    (as geometry._shapes: Board is frozen, the cache goes with the instance)."""
    cache = board.__dict__.get(_FILLS_KEY)
    if cache is None:
        cache = board.__dict__.setdefault(_FILLS_KEY, {})
    got = cache.get((layer, net))
    if got is None:
        got = []
        for z in _shapes(board).zones.get((layer, net), ()):
            for ring in z.filled:
                if len(ring) < 3:
                    continue
                fill = Polygon(ring)
                if not fill.is_valid:
                    fill = fill.buffer(0)
                if not fill.is_empty:
                    got.append(fill)
        cache[(layer, net)] = got
    return got


@dataclass
class _Target:
    key: tuple  # ("via", index) or ("hole", "REF.NUM")
    at: tuple[float, float]
    radius: float


def _targets(board: Board, net: str, layer: str, plane: str) -> list[_Target]:
    st = board.stackup
    out = [_Target(("via", k), v.center, v.diameter / 2) for k, v in enumerate(board.vias)
           if v.net == net and _spans(st, v.layers, layer, plane)]
    out += [_Target(("hole", f"{p.ref}.{p.number}"), p.center, max(p.size) / 2) for p in board.pads
            if p.net == net and p.drill > 0 and layer in p.layers and plane in p.layers]
    return out


def _cut(pts: list, cum: list[float], s0: float, s1: float) -> list:
    """The part of polyline `pts` (cumulative lengths `cum`) between arc lengths s0 <= s1."""

    def at(s):
        i = max(1, min(len(pts) - 1, next((k for k in range(1, len(cum)) if cum[k] >= s), len(cum) - 1)))
        seg = cum[i] - cum[i - 1]
        f = 0.0 if seg <= 0 else min(1.0, max(0.0, (s - cum[i - 1]) / seg))
        (x0, y0), (x1, y1) = pts[i - 1], pts[i]
        return i, (x0 + f * (x1 - x0), y0 + f * (y1 - y0))

    i0, p0 = at(s0)
    i1, p1 = at(s1)
    return [p0, *[pts[k] for k in range(i0, i1) if s0 < cum[k] < s1], p1]


class _Graph:
    """Tracks and arcs of one (layer, net) as a graph on snapped endpoints, split at T-junctions."""

    def __init__(self, board: Board, layer: str, net: str, near: tuple[float, float], reach: float):
        idx = _shapes(board)
        self.nodes: list[tuple[float, float]] = []
        self._cells: dict[tuple[int, int], list[int]] = {}
        self.adj: dict[int, list[tuple[int, list, float]]] = {}  # node -> (node, polyline, width)
        polylines = [([t.start, t.end], t.width) for t in idx.tracks.get((layer, net), ())]
        polylines += [(arc_points(a.start, a.mid, a.end), a.width) for a in idx.arcs.get((layer, net), ())]
        centre = Point(near)
        kept = []
        for pts, w in polylines:
            line = LineString(pts)
            if line.length <= SNAP_M or line.distance(centre) > reach:
                continue  # wholly beyond reach: cannot be on a path shorter than the cut
            kept.append((pts, w, line, self._node(pts[0]), self._node(pts[-1])))
        if not kept:
            return
        tree = STRtree([Point(q) for q in self.nodes])
        for pts, w, line, a, b in kept:
            cuts = {a: 0.0, b: line.length}
            for k in tree.query(line, predicate="dwithin", distance=w / 2 + SNAP_M):
                k = int(k)
                if k not in cuts:
                    cuts[k] = line.project(Point(self.nodes[k]))
            order = sorted(cuts.items(), key=lambda kv: (kv[1], kv[0] != a, kv[0] == b))
            cum = [0.0]
            for (x0, y0), (x1, y1) in itertools.pairwise(pts):
                cum.append(cum[-1] + math.hypot(x1 - x0, y1 - y0))
            for (i, s0), (j, s1) in itertools.pairwise(order):
                if i == j:
                    continue
                piece = _cut(pts, cum, s0, s1)
                self.adj.setdefault(i, []).append((j, piece, w))
                self.adj.setdefault(j, []).append((i, piece[::-1], w))

    def _node(self, p) -> int:
        ci, cj = math.floor(p[0] / SNAP_M), math.floor(p[1] / SNAP_M)
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                for k in self._cells.get((ci + di, cj + dj), ()):
                    q = self.nodes[k]
                    if math.hypot(p[0] - q[0], p[1] - q[1]) <= SNAP_M:
                        return k
        self.nodes.append((p[0], p[1]))
        self._cells.setdefault((ci, cj), []).append(len(self.nodes) - 1)
        return len(self.nodes) - 1


def _outside_len(pts, pad_poly) -> float:
    line = LineString(pts)
    if line.length <= SNAP_M:
        return 0.0  # a junction inside another track's copper: no length of its own
    if not line.intersects(pad_poly):
        return line.length
    return line.difference(pad_poly).length


def _search(board: Board, pad: Pad, other: Pad, layer: str, plane: str):
    """Candidate targets: {key: (escape_m, width_m, polyline_xy, radius_m)} within the 10 mm cut."""
    poly = pad_polygon(pad)
    reach = SEARCH_CUT_M + max(pad.size)  # no node of a path within the cut lies farther from the pad centre
    cx, cy = pad.center
    targets = [t for t in _targets(board, pad.net, layer, plane)
               if math.hypot(t.at[0] - cx, t.at[1] - cy) <= reach + t.radius]
    axis = (pad.center[0] - other.center[0], pad.center[1] - other.center[1])
    pad_w = _width_across(poly, axis) if math.hypot(*axis) > 0 else min(pad.size)
    found: dict[tuple, tuple[float, float, list, float]] = {}

    def offer(t: _Target, esc: float, width: float, xy: list):
        if esc <= SEARCH_CUT_M and (t.key not in found or esc < found[t.key][0]):
            found[t.key] = (esc, width, xy, t.radius)

    def straight(t: _Target):
        esc = poly.distance(Point(t.at))
        d = (t.at[0] - cx, t.at[1] - cy)
        w = _width_across(poly, d) if esc > 0 and math.hypot(*d) > 0 else pad_w
        offer(t, esc, w, [pad.center, t.at])

    for t in targets:  # via disk overlapping the pad (via-in-pad when the centre is inside): reached directly
        if poly.distance(Point(t.at)) <= t.radius + SNAP_M:
            straight(t)

    for fill in _fills(board, layer, pad.net):  # pour-connected: targets inside the filled polygon the pad touches
        if fill.distance(poly) > SNAP_M:
            continue
        for t in targets:
            if fill.distance(Point(t.at)) <= SNAP_M:
                straight(t)

    g = _Graph(board, layer, pad.net, pad.center, reach)
    dist: dict[int, float] = {}
    prev: dict[int, tuple[int, list, float, float]] = {}  # node -> (previous node, polyline, width, cost)
    heap = []
    for k, q in enumerate(g.nodes):
        if poly.distance(Point(q)) <= SNAP_M:
            dist[k] = 0.0
            heap.append((0.0, k))
    heapq.heapify(heap)
    done: set[int] = set()
    while heap:
        d, k = heapq.heappop(heap)
        if k in done or d > SEARCH_CUT_M:
            continue
        done.add(k)
        q = g.nodes[k]
        at_via = [t for t in targets if math.hypot(q[0] - t.at[0], q[1] - t.at[1]) <= max(t.radius, SNAP_M)]
        if at_via:
            xy, widths, j = [q], [], k
            while j in prev:
                j, pts, w, cost = prev[j]
                xy = pts[:-1] + xy
                if cost > 0:  # a track wholly inside the pad is not part of the escape
                    widths.append(w)
            for t in at_via:
                offer(t, d + math.hypot(q[0] - t.at[0], q[1] - t.at[1]), min(widths) if widths else pad_w,
                      [pad.center, *xy, t.at])
            continue  # stop at the first via on this branch
        for m, pts, w in g.adj.get(k, ()):
            cost = _outside_len(pts, poly)
            nd = d + cost
            if nd < dist.get(m, math.inf):
                dist[m] = nd
                prev[m] = (k, pts, w, cost)
                heapq.heappush(heap, (nd, m))
    return found


def _pad_mount(board: Board, pad: Pad, other: Pad, layer: str, plane: str) -> tuple[PadMount | None, str | None]:
    st = board.stackup
    name = f"{pad.ref}.{pad.number}"
    z_side, z_plane = z_mid_mm(st, layer), z_mid_mm(st, plane)
    if layer == plane:  # mounted on the plane layer itself: connected if the pad touches a fill of its net
        poly = pad_polygon(pad)
        if any(fill.distance(poly) <= SNAP_M for fill in _fills(board, layer, pad.net)):
            x, y = pad.center[0] * 1e3, pad.center[1] * 1e3
            return PadMount(name, pad.net, 0.0, min(pad.size), (), (), ((x, y, z_side),), ()), None
        return None, f"not locally connected: no via to {plane} within 10 mm of {name}"
    found = _search(board, pad, other, layer, plane)
    if not found:
        return None, f"not locally connected: no via to {plane} within 10 mm of {name}"
    # nearest first; ties: vias before plated holes, then board index (vias) / "REF.NUM" (holes)
    order = sorted(found, key=lambda key: (found[key][0], key[0] != "via", key[1]))
    esc, width, xy, radius = found[order[0]]
    chosen = [k for k in order if found[k][0] <= esc + 2 * radius][:GROUP_MAX]
    via_keys = [k for k in chosen if k[0] == "via"]
    hole_keys = [k for k in chosen if k[0] == "hole"]
    pts: list[tuple[float, float]] = []
    for p in xy:
        if not pts or math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > SNAP_M:
            pts.append(p)
    path = [(x * 1e3, y * 1e3, z_side) for x, y in pts]
    path.append((path[-1][0], path[-1][1], z_plane))
    return PadMount(name, pad.net, esc, width, tuple(k[1] for k in via_keys), tuple(k[1] for k in hole_keys),
                    tuple(path), tuple(found[k][0] for k in (*via_keys, *hole_keys))), None


def mount_geometry(board: Board, ref: str, net: str, ref_net: str,
                   plane_layers: tuple[str, str] | None) -> tuple[MountGeometry | None, str | None]:
    """Mounting geometry of decap `ref` between `net` and `ref_net`, closing through `plane_layers`
    ((rail plane, reference plane) from pdn.run.plane_layers). Returns (geometry, None) or (None, reason)."""
    if plane_layers is None:
        return None, "no plane pair for this rail"
    pads = [p for p in board.pads if p.ref == ref]
    if len(pads) != 2:
        return None, f"{ref} is not a 2-pad part ({len(pads)} pads): no mounting geometry"
    by_net = {p.net: p for p in pads}
    if set(by_net) != {net, ref_net}:
        nets = ", ".join(sorted(p.net or "no net" for p in pads))
        return None, f"{ref} does not connect {net} to {ref_net} (its nets: {nets}): no mounting geometry"
    rail_pad, ret_pad = by_net[net], by_net[ref_net]
    fp = next((f for f in board.footprints if f.ref == ref), None)
    side = fp.layer if fp is not None and fp.layer in rail_pad.layers else rail_pad.layers[0]
    st = board.stackup
    mounts = []
    for pad, other, plane in ((rail_pad, ret_pad, plane_layers[0]), (ret_pad, rail_pad, plane_layers[1])):
        layer = side if side in pad.layers else pad.layers[0]
        m, why = _pad_mount(board, pad, other, layer, plane)
        if m is None:
            return None, why
        mounts.append(m)
    d0, d1 = sorted(st.z_between(side, p) for p in plane_layers)
    return MountGeometry(ref, side, mounts[0], mounts[1], tuple(plane_layers), d0, d1), None
