"""Decap mounting geometry and inductance (spec 6.4): from each pad of a decap, the copper path to the vias that
reach its plane, the depths of the plane pair below the mounting layer (mount_geometry), and the closed-form loop
inductance built on it (mount_inductance), checked against FastHenry 3D solves (mount_l_validated).

Inductance sources (details in mount_inductance and microstrip_l_per_m):
- surface loop: air-microstrip inductance per length, E. O. Hammerstad, "Equations for Microstrip Circuit Design",
  Proc. 5th European Microwave Conf., 1975 (after H. A. Wheeler, 1965);
- via pairs: (mu0 h / pi) ln(s / r) and its multi-via form with mutual terms, as used for bypass-capacitor mounting
  inductance by I. Novak, "Quiet Power: Inductance of Bypass Capacitors" (I-Connect007 column; Parts II and III:
  iconnect007.com/article/53089, iconnect007.com/article/53759) and M. Swaminathan & A. E. Engin, Power Integrity
  Modeling and Design for Semiconductors and Systems, Prentice Hall, 2007 (decoupling-capacitor mounting);
  partial-inductance basis: C. R. Paul, Inductance: Loop and Partial, 2010.
- references: tools/fasthenry (FastHenry 3.0.1), cases in mount_l_cases.json, table in validation/README.md.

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
diameter of the nearest target of it are listed with it (at most 4, nearest first; the plane model's ports lift the cap,
_pad_mount group_max), each with its own escape in
escapes_m (Task 6 combines each target's escape + barrel as parallel branches). Ties: vias before plated holes, then
board index (vias) or "REF.NUM" (holes); the plane model's whole group (group_max None) breaks them by position (the
target nearest the pad centre first), so it does not depend on the order the board lists its vias.

Units: metres in the model; path_mm is in mm, z = depth below the top surface of the top copper layer (positive
down, Stackup.z_top / z_mid), each point at the mid-plane of its copper layer.
"""

from __future__ import annotations

import functools
import heapq
import itertools
import json
import math
from dataclasses import dataclass
from importlib import resources

import numpy as np
import shapely
from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon

from ..arcs import arc_points
from ..constants import MU0, PLATING_DEFAULT_M
from ..geometry import _shapes, pad_polygon
from ..model import Board, Pad, Stackup

SEARCH_CUT_M = 10e-3  # spec 6.4: the escape search stops at 10 mm of path
SNAP_M = 1e-6  # endpoints closer than this are one node
GROUP_MAX = 4  # at most this many targets (vias + plated holes) listed per pad
_FILLS_KEY = "_emsolver_mount_fills"
_PAD_MOUNT_KEY = "_emsolver_pad_mounts"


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
    # per target, parallel to escapes_m: (x, y, barrel radius) in m, radius = drill / 2 + PLATING_DEFAULT_M
    targets_m: tuple[tuple[float, float, float], ...] = ()
    pad_w_m: float = 0.0  # pad width across the part's pad-to-pad axis (the width of the loop under the body)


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
    """The poured polygons of `net` on `layer` (no teardrops: a via in one is reached along its track), repaired
    (is_valid / buffer(0)), cached on the board per (layer, net)
    (as geometry._shapes: Board is frozen, the cache goes with the instance)."""
    cache = board.__dict__.get(_FILLS_KEY)
    if cache is None:
        cache = board.__dict__.setdefault(_FILLS_KEY, {})
    got = cache.get((layer, net))
    if got is None:
        got = []
        for z in _shapes(board).zones.get((layer, net), ()):
            for ring in z.pours:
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


def _neck_w(esc: float, radius: float, pad_w: float, track_w: float) -> float:
    """The escape width of a via whose pad (radius) overlaps the part's pad with its centre esc > 0 outside it (the
    plane model's, final review I2): the neck where the via's pad crosses the pad's edge, its chord
    2 sqrt(radius^2 - esc^2), or the widest track joining the pad to the via's pad (track_w, 0: none) where that is
    wider, never wider than the pad across the path (pad_w). Where the via's pad is tangent to the pad it is the
    track's width, the one the search takes once the via's pad is clear of the pad, so the escape's width does not
    step as a via moves out of its pad (before, it went from the pad's width to the track's there: +26 pH on case 7's
    0402, on the optimistic side of FastHenry). A tangent via with no track touches at a point: the chord at SNAP_M
    inside the tangency, the search's own tolerance, is the floor."""
    floor = 2 * math.sqrt(max(0.0, radius * radius - (radius - SNAP_M) ** 2))
    chord = 2 * math.sqrt(max(0.0, radius * radius - esc * esc))
    return min(pad_w, max(chord, track_w, floor))


def _search(board: Board, pad: Pad, other: Pad, layer: str, plane: str, neck: bool = False):
    """Candidate targets: {key: (escape_m, width_m, polyline_xy, radius_m)} within the 10 mm cut. neck (the plane
    model's search): a via whose pad overlaps the pad, its centre outside it and no pour joining them, takes the
    neck's width (_neck_w) in place of the pad's width across the path."""
    poly = pad_polygon(pad)
    reach = SEARCH_CUT_M + max(pad.size)  # no node of a path within the cut lies farther from the pad centre
    cx, cy = pad.center
    targets = [t for t in _targets(board, pad.net, layer, plane)
               if math.hypot(t.at[0] - cx, t.at[1] - cy) <= reach + t.radius]
    axis = (pad.center[0] - other.center[0], pad.center[1] - other.center[1])
    pad_w = _width_across(poly, axis) if math.hypot(*axis) > 0 else min(pad.size)
    found: dict[tuple, tuple[float, float, list, float]] = {}
    overlap: dict[tuple, float] = {}  # via pads overlapping the pad, centre outside it -> the pad's width across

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
            if found[t.key][0] > 0:
                overlap[t.key] = found[t.key][1]

    for fill in _fills(board, layer, pad.net):  # pour-connected: targets inside the filled polygon the pad touches
        if fill.distance(poly) > SNAP_M:
            continue
        for t in targets:
            if fill.distance(Point(t.at)) <= SNAP_M:
                straight(t)
                overlap.pop(t.key, None)  # the pour, not the via's pad, joins them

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
    if neck and overlap:
        idx = _shapes(board)
        lines = [(LineString([tr.start, tr.end]), tr.width) for tr in idx.tracks.get((layer, pad.net), ())]
        lines += [(LineString(arc_points(a.start, a.mid, a.end)), a.width) for a in idx.arcs.get((layer, pad.net), ())]
        for t in targets:
            if t.key in overlap:  # a track joins them when its centreline enters the via's pad and its copper the pad
                esc, _, xy, radius = found[t.key]
                at = Point(t.at)
                joins = [w for line, w in lines
                         if line.distance(at) <= t.radius and line.distance(poly) <= w / 2 + SNAP_M]
                found[t.key] = (esc, _neck_w(esc, radius, overlap[t.key], max(joins, default=0.0)), xy, radius)
    return found


def _pad_mount(board: Board, pad: Pad, other: Pad, layer: str, plane: str, group_max: int | None = GROUP_MAX
               ) -> tuple[PadMount | None, str | None]:
    """Mounting of one pad through its nearest target group (module docstring); group_max None lists the whole
    group (the plane model: every via of a via-in-pad field is its own node). Cached on the board per arguments
    (Board is frozen: the cache goes with the instance), so the plane model's port search and branch networks share
    one search per pad and plane."""
    cache = board.__dict__.get(_PAD_MOUNT_KEY)
    if cache is None:
        cache = board.__dict__.setdefault(_PAD_MOUNT_KEY, {})
    key = (pad, other, layer, plane, group_max)
    got = cache.get(key)
    if got is None:
        got = cache[key] = _pad_mount_search(board, pad, other, layer, plane, group_max)
    return got


def _pad_mount_search(board: Board, pad: Pad, other: Pad, layer: str, plane: str, group_max: int | None
                      ) -> tuple[PadMount | None, str | None]:
    st = board.stackup
    name = f"{pad.ref}.{pad.number}"
    z_side, z_plane = z_mid_mm(st, layer), z_mid_mm(st, plane)
    axis = (pad.center[0] - other.center[0], pad.center[1] - other.center[1])
    pad_w = _width_across(pad_polygon(pad), axis) if math.hypot(*axis) > 0 else min(pad.size)
    if layer == plane:  # mounted on the plane layer itself: connected if the pad touches a fill of its net
        poly = pad_polygon(pad)
        if any(fill.distance(poly) <= SNAP_M for fill in _fills(board, layer, pad.net)):
            x, y = pad.center[0] * 1e3, pad.center[1] * 1e3
            return PadMount(name, pad.net, 0.0, min(pad.size), (), (), ((x, y, z_side),), (), (), pad_w), None
        return None, f"not locally connected: no via to {plane} within 10 mm of {name}"
    found = _search(board, pad, other, layer, plane, neck=group_max is None)  # the plane model's search
    if not found:
        return None, f"not locally connected: no via to {plane} within 10 mm of {name}"
    # nearest first; ties: vias before plated holes, then board index (vias) / "REF.NUM" (holes). The plane model's
    # whole group (group_max None) breaks ties by position instead, the target nearest the pad centre first (then x,
    # y): the nearest target sets the pad's run (_in_pad_m) and the escape width, and in a via-in-pad field every via
    # ties at escape 0, so the board's listing order must not pick it. The legacy listing (group_max set) is unchanged.
    if group_max is None:
        def rank(key):
            (x, y) = found[key][2][-1]
            return found[key][0], key[0] != "via", math.hypot(x - pad.center[0], y - pad.center[1]), x, y, key[1]
    else:
        def rank(key):
            return found[key][0], key[0] != "via", key[1]
    order = sorted(found, key=rank)
    esc, width, xy, radius = found[order[0]]
    chosen = [k for k in order if found[k][0] <= esc + 2 * radius][:group_max]
    via_keys = [k for k in chosen if k[0] == "via"]
    hole_keys = [k for k in chosen if k[0] == "hole"]
    pts: list[tuple[float, float]] = []
    for p in xy:
        if not pts or math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > SNAP_M:
            pts.append(p)
    path = [(x * 1e3, y * 1e3, z_side) for x, y in pts]
    path.append((path[-1][0], path[-1][1], z_plane))
    holes = {f"{p.ref}.{p.number}": p for p in board.pads if p.drill > 0}
    barrels = [(board.vias[k[1]].center, board.vias[k[1]].drill) for k in via_keys]
    barrels += [(holes[k[1]].center, holes[k[1]].drill) for k in hole_keys]
    return PadMount(name, pad.net, esc, width, tuple(k[1] for k in via_keys), tuple(k[1] for k in hole_keys),
                    tuple(path), tuple(found[k][0] for k in (*via_keys, *hole_keys)),
                    tuple((at[0], at[1], drill / 2 + PLATING_DEFAULT_M) for at, drill in barrels), pad_w), None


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


# ---- closed-form mounting inductance (Task 6) -----------------------------------------------------------------------

CASES_FILE = "mount_l_cases.json"  # in this package; written by tools/fasthenry/make_cases.py
FORMULA_SOURCES = ("surface: air-microstrip L' = Z0/c0 [Hammerstad 1975, after Wheeler]; vias: "
                   "(mu0 h/pi) ln(s/r) per pair, parallel vias with mutuals [I. Novak, \"Quiet Power: Inductance of "
                   "Bypass Capacitors\" (I-Connect007 column); Swaminathan & Engin, Power Integrity Modeling and "
                   "Design, 2007]")


@dataclass(frozen=True)
class MountL:
    total_h: float
    surface_h: float  # loop above the nearer plane: pads + escapes + body
    via_h: float  # via pair(s) down to the far plane, mutuals included
    dominant: str  # "escape length" | "via count" | "depth" (largest contributor, for the fix text)
    formula: str  # one-line formula + source citation, shown in "why"


def microstrip_l_per_m(w: float, h: float) -> float:
    """Inductance per metre of a strip of width w at height h over a plane (zero thickness, air): L' = Z0 / c0 with
    Hammerstad's microstrip Z0 (E. O. Hammerstad, "Equations for Microstrip Circuit Design", Proc. 5th European
    Microwave Conf., 1975, after H. A. Wheeler 1965); within 1 % of the exact conformal-map result for all w/h:
    u = w/h <= 1: L' = (mu0/2pi) ln(8/u + u/4);  u >= 1: L' = mu0 / (u + 1.393 + 0.667 ln(u + 1.444))."""
    u = w / h
    if u <= 1:
        return MU0 / (2 * math.pi) * math.log(8 / u + u / 4)
    return MU0 / (u + 1.393 + 0.667 * math.log(u + 1.444))


def _via_network(branches: list[tuple[float, float, float, float, int]], h: float) -> float:
    """Loop inductance of parallel vertical branches of height h between the surface and a plane: rail branches
    (sign +1) in parallel, return branches (sign -1) in parallel, every mutual included. Each branch is
    (x, y, r, l_series, sign), l_series its own escape inductance in series. Two-dimensional partial inductances of
    parallel conductors over a plane (images make the 2D form exact between plates): P_kj = -(mu0 h / 2pi) ln d_kj,
    d_kk = r_k (C. R. Paul, Inductance: Loop and Partial, 2010, ch. 5). For one pair this is (mu0 h / pi) ln(s / r).
    Solved for the branch currents with all rail tops at one potential and all return tops at another (Kirchhoff)."""
    n = len(branches)
    k_h = MU0 * h / (2 * math.pi)
    a = np.zeros((n + 2, n + 2))
    for i, (xi, yi, ri, li, si) in enumerate(branches):
        for j, (xj, yj, rj, _, _) in enumerate(branches):
            d = ri if i == j else max(math.hypot(xi - xj, yi - yj), ri, rj)
            a[i, j] = -k_h * math.log(d)
        a[i, i] += li
        col = n if si > 0 else n + 1
        a[i, col] = -1.0  # sum_j Z_ij i_j = V(rail) or V(return), currents positive down the rail branches
        a[col, i] = 1.0
    rhs = np.zeros(n + 2)
    rhs[n], rhs[n + 1] = 1.0, -1.0  # 1 A down the rail branches, 1 A up the return branches
    x = np.linalg.solve(a, rhs)
    return float(x[n] - x[n + 1])


def _merge_coincident(targets, escapes) -> list[tuple[float, float, float, float]]:
    """Same-net targets as (x, y, r, escape), merging any target whose centre lies within one barrel radius of a
    kept one (a via stacked on a via-in-pad, a via drilled on a plated hole): they are one conductor, and as two
    branches their partial-inductance rows would be equal (singular network). Shortest escape first, so the merged
    branch keeps the shortest escape (and its barrel)."""
    kept: list[tuple[float, float, float, float]] = []
    for (x, y, r), e in sorted(zip(targets, escapes), key=lambda te: te[1]):
        if all(math.hypot(x - kx, y - ky) > max(r, kr) for kx, ky, kr, _ in kept):
            kept.append((x, y, r, e))
    return kept


def _in_pad_m(p: PadMount) -> float:
    """Copper path from the pad centre to where the escape leaves the pad (pad centre -> nearest target, horizontal,
    less the escape)."""
    pts = [q for q in p.path_mm if abs(q[2] - p.path_mm[0][2]) < 1e-9]
    run = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:])) * 1e-3
    return max(0.0, run - p.escape_m)


def _run_out_m(p: PadMount, other_mm: tuple[float, ...]) -> float:
    """A two-pad part's pad run beyond the body (the near closure, R20.5): the point where the escape leaves the pad
    (_in_pad_m along the path from the pad centre), projected on the pad-to-pad axis pointing away from the other
    pad's centre `other_mm` (mm), never negative. The body strip (pad centre to pad centre, at the pad width) already
    holds the copper from the centre inward and across: an escape leaving the pad sideways or toward the body has no
    run; one leaving from the outer edge (the Task 11 layout) has the pad's outer half."""
    pts = [q for q in p.path_mm if abs(q[2] - p.path_mm[0][2]) < 1e-9]
    left = _in_pad_m(p) * 1e3
    (cx, cy), (ex, ey) = pts[0][:2], pts[0][:2]
    for a, b in itertools.pairwise(pts):
        seg = math.hypot(b[0] - a[0], b[1] - a[1])
        t = 1.0 if seg <= left or seg == 0 else left / seg
        ex, ey = a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
        left -= seg
        if left <= 0:
            break
    ux, uy = cx - other_mm[0], cy - other_mm[1]
    n = math.hypot(ux, uy)
    return 0.0 if n == 0 else max(0.0, ((ex - cx) * ux + (ey - cy) * uy) / n) * 1e-3


def escape_strip_m(escape_m: float, r: float) -> float:
    """An escape's strip length in the near closure (R20.5): to half a barrel radius r short of the via centre. The
    loop closes down the barrel's wall, not its axis (FastHenry on the physical copper: 0.47 r for Task 11's
    short_escape, 0.56 r for the demo's 0201 without via pads). 0 for a via in the pad (no escape)."""
    return max(0.0, escape_m - r / 2) if escape_m > 0 else 0.0


def _parallel(ls: list[float]) -> float:
    """Inductances in parallel, no mutuals (0 when any is 0)."""
    return 0.0 if any(x == 0 for x in ls) else 1.0 / sum(1.0 / x for x in ls)


def pad_pitch_m(g: MountGeometry) -> float:
    """Pad-centre to pad-centre distance of the part (the body length mount_inductance expects)."""
    a, b = g.rail.path_mm[0], g.ret.path_mm[0]
    return math.hypot(a[0] - b[0], a[1] - b[1]) * 1e-3


def mount_inductance(g: MountGeometry, body_len_m: float, closure: str = "far") -> MountL:
    """Mounting inductance of one decap: the loop from the capacitor body down to the plane pair (spec 6.4).

    Sum of two parts, each a closed form from PI practice (sources in FORMULA_SOURCES and in MountL.formula):

    1. Surface loop (surface_h): the pads, the body and the escape traces as a strip over the nearer plane of the
       pair, height h_s = depth_m (Stackup.z_between: at the decap's frequencies the currents flow on the facing
       copper surfaces, so the loop height is surface to surface). When the part sits on a plane layer (depth_m ==
       0) h_s = pair_h_m. Per-unit-length L' of a microstrip (microstrip_l_per_m) times length:
       body_len_m (pad centre to pad centre, pad_pitch_m) and each pad's run from its centre to the pad edge at the
       pad width (PadMount.pad_w_m), and each target's own escape (PadMount.escapes_m) at the escape width. The body
       is taken at pad level: the part's internal loop above the pads is its body ESL.
    2. Via pairs (via_h): every target of both pads as a vertical branch of height h_v, radius r =
       drill / 2 + plating (PadMount.targets_m), the rail and return targets in parallel with every mutual
       (_via_network): (mu0 h / pi) ln(s / r) for one pair. Same-net targets within one barrel radius of each
       other (a via stacked on a via-in-pad, a via on a plated hole) are one branch (_merge_coincident). A pad on
       the plane layer itself (no via, no hole) has no via: its branch is the pad (r = half its width).
       closure "far" (the legacy PDN model, the default): h_v = pair_h_m, mounting layer to the far plane
       (Stackup.z_between; spec 6.4 "h = via length to the far plane of the pair"). closure "near" (the plane
       model, which owns the barrel inside the cavity): h_v = depth_m, mounting layer to the near plane; with
       depth_m == 0 (the part on the near plane) there is no via segment and each side's targets are their escapes
       in parallel.

    Each target's escape is in series with its own via, so the escape share of the parallel network is
    total - (network without escapes); surface_h = pads + body + that share, via_h = the network without escapes,
    total_h = surface_h + via_h.

    The near closure draws the surface loop as the copper is (R20.5, FastHenry on the physical copper,
    validation/test_mount_l.py): the strips run to the via centres and hold the loop down to the near plane, the
    via pair's flux, so via_h = 0 and total_h = surface_h (the via network still sets how the escapes share the
    current); each pad's run is only its part beyond the body (_run_out_m: none for an escape leaving the pad
    sideways); each escape ends half a barrel radius short of its via's centre (escape_strip_m). The far closure
    (legacy) keeps the drawing above, bit for bit. Not modelled: spreading inductance in the plane pair from the
    decap to the load (the PDN lumps every decap at one node; spec 6.4 item 3). Validated against FastHenry:
    mount_l_validated."""
    if closure not in ("far", "near"):
        raise ValueError(f"closure {closure!r} is not 'far' or 'near'")
    h_s = g.depth_m if g.depth_m > 0 else g.pair_h_m
    far = closure == "far"
    h_v = g.pair_h_m if far else g.depth_m
    pads_h = 0.0
    branches = []
    for p, sign in ((g.rail, 1), (g.ret, -1)):
        w_pad = p.pad_w_m or p.escape_width_m
        other = (g.ret if sign > 0 else g.rail).path_mm[0]
        pads_h += microstrip_l_per_m(w_pad, h_s) * (_in_pad_m(p) if far else _run_out_m(p, other))
        l_esc = microstrip_l_per_m(p.escape_width_m, h_s)
        if p.vias or p.holes:
            n_t = len(p.vias) + len(p.holes)
            if not (len(p.targets_m) == len(p.escapes_m) == n_t):
                raise ValueError(f"{p.pad}: {n_t} vias/holes but {len(p.targets_m)} targets_m and "
                                 f"{len(p.escapes_m)} escapes_m (must be parallel)")
            branches += [(x, y, r, l_esc * (e if far else escape_strip_m(e, r)), sign)
                         for x, y, r, e in _merge_coincident(p.targets_m, p.escapes_m)]
        else:  # mounted on the plane layer (no via or hole): the pad itself is the branch
            c = p.path_mm[0]
            branches.append((c[0] * 1e-3, c[1] * 1e-3, w_pad / 2, 0.0, sign))
    w_body = min(g.rail.pad_w_m or g.rail.escape_width_m, g.ret.pad_w_m or g.ret.escape_width_m)
    pads_h += microstrip_l_per_m(w_body, h_s) * body_len_m
    if far or h_v > 0:
        via_h = _via_network([(*b[:3], 0.0, b[4]) for b in branches], h_v)
        escape_h = _via_network(branches, h_v) - via_h
    else:  # near closure on the near plane itself: no barrel above it, no mutuals; escapes in parallel per side
        via_h = 0.0
        escape_h = sum(_parallel([b[3] for b in branches if b[4] == sign]) for sign in (1, -1))
    n_rail, n_ret = (len(_merge_coincident(p.targets_m, p.escapes_m)) or 1 for p in (g.rail, g.ret))
    if far:
        formula = (f"L = L'(w, h={h_s * 1e3:.3g} mm) x (body + pads + escapes) + (mu0 h/pi) ln(s/r) "
                   f"(h={h_v * 1e3:.3g} mm, {n_rail}+{n_ret} vias in parallel with mutuals); {FORMULA_SOURCES}")
    else:  # R20.5: the strips hold the via pair's loop down to the near plane
        via_h = 0.0
        formula = (f"L = L'(w, h={h_s * 1e3:.3g} mm) x (body + pad runs beyond it + escapes to r/2 short of the "
                   f"via), closed in the near plane ({n_rail}+{n_ret} vias in parallel); {FORMULA_SOURCES}")
    parts = {"escape length": escape_h, "via count": via_h, "depth": pads_h}
    return MountL(pads_h + escape_h + via_h, pads_h + escape_h, via_h, max(parts, key=parts.get), formula)


def load_cases() -> dict:
    """The mounting-L reference cases shipped with the engine (emsolver/pdn/mount_l_cases.json). Located with
    importlib.resources so the same call works from a source checkout and in the frozen sidecar (PyInstaller
    --add-data in engine/packaging/build_sidecar.py)."""
    return json.loads(resources.files(__package__).joinpath(CASES_FILE).read_text(encoding="utf-8"))


def reference_case(geo: dict) -> tuple[MountGeometry, float]:
    """(MountGeometry, body length) of one canonical case of mount_l_cases.json, in the layout
    tools/fasthenry/make_cases.py draws: pad 1 (rail) at x = -pitch/2, pad 2 (return) at +pitch/2, escapes outward
    along x from the outer pad edge, vias_per_pad vias per pad spaced via_pitch_mm in y (each escape a straight
    trace from the middle of the outer pad edge to its via)."""
    mm = 1e-3
    pitch, plen, pw = geo["pad_pitch_mm"] * mm, geo["pad_len_mm"] * mm, geo["pad_w_mm"] * mm
    esc, ew = geo["escape_mm"] * mm, geo["escape_w_mm"] * mm
    r = (geo["via_drill_mm"] / 2 + geo["plating_mm"]) * mm
    n = geo["vias_per_pad"]
    mounts = []
    for sign, name, net in ((-1, "C1.1", "RAIL"), (1, "C1.2", "RET")):
        cx = sign * pitch / 2
        vx = sign * (pitch / 2 + (plen / 2 + esc if esc > 0 else 0.0))
        targets = tuple((vx, (k - (n - 1) / 2) * geo["via_pitch_mm"] * mm, r) for k in range(n))
        # escape traces run straight from the middle of the outer pad edge to each via
        escapes = tuple(math.hypot(esc, y) if esc > 0 else 0.0 for _, y, _ in targets)
        path = ((cx / mm, 0.0, 0.0), (vx / mm, targets[0][1] / mm, 0.0), (vx / mm, targets[0][1] / mm, 1.0))
        mounts.append(PadMount(name, net, min(escapes), ew if esc > 0 else pw, tuple(range(n)), (), path, escapes,
                               targets, pw))
    depth = geo["depth_mm"] * mm
    pair_h = depth + (geo["plane_t_mm"] + geo["cavity_mm"]) * mm
    planes = ("far", "near") if geo["near"] == "ret" else ("near", "far")
    return MountGeometry("C1", "top", mounts[0], mounts[1], planes, depth, pair_h), pitch


TOL = 0.20  # spec 6.4 / plan: every case within 20 % of its reference. Fixed in code: the JSON cannot loosen it
REQUIRED_CASES = ("via_in_pad", "short_escape", "long_escape")  # spec 6.4: the cases sign-off rests on


def _positive(x, what: str) -> float:
    v = float(x)
    if not (math.isfinite(v) and v > 0):
        raise ValueError(f"{what} {x!r} is not finite and > 0")
    return v


@functools.lru_cache(maxsize=None)
def mount_l_validated() -> tuple[bool, str]:
    """(True, summary) while every reference case of mount_l_cases.json is within TOL (20 %) of the current model,
    else (False, reason). Fails closed: an unreadable file, a JSON tolerance looser than TOL, a missing required case
    (REQUIRED_CASES), a reference or model value that is not finite and > 0, or any error while computing a case
    gives False with a reason naming the case. The worst failing case reads "case X: model 412 pH vs reference
    310 pH (+33 %)". Cached: the cases and the model do not change while the engine runs."""
    try:
        doc = load_cases()
        cases = doc["cases"]
        if not isinstance(cases, list):
            raise TypeError(f"'cases' is {type(cases).__name__}, not a list")
    except Exception as e:  # noqa: BLE001 - fail closed on anything
        return False, f"mounting-L validation cases unreadable: {type(e).__name__}: {e}"
    try:
        tol = float(doc.get("tolerance", TOL))
    except (TypeError, ValueError):
        return False, f"mounting-L validation cases: tolerance {doc.get('tolerance')!r} is not a number"
    if not (math.isfinite(tol) and 0 < tol <= TOL):
        return False, (f"mounting-L validation cases: tolerance {tol:g} is looser than the required "
                       f"{100 * TOL:.0f} %")
    rows = []
    for k, case in enumerate(cases):
        name = f"#{k}"
        try:
            name = str(case["geometry"]["name"])
            g, body = reference_case(case["geometry"])
            ref = _positive(case["reference_h"], "reference")
            model = _positive(mount_inductance(g, body).total_h, "model")
        except Exception as e:  # noqa: BLE001 - one bad case must not crash the engine or pass silently
            return False, f"case {name}: not computable ({type(e).__name__}: {e})"
        rows.append((abs(model - ref) / ref, name, model, ref))
    missing = [n for n in REQUIRED_CASES if n not in {r[1] for r in rows}]
    if missing:
        return False, f"mounting-L validation cases: required case(s) missing: {', '.join(missing)}"
    err, name, model, ref = max(rows)
    pct = 100 * (model - ref) / ref
    msg = f"case {name}: model {model * 1e12:.0f} pH vs reference {ref * 1e12:.0f} pH ({pct:+.0f} %)"
    if err > TOL:
        return False, msg
    return True, f"{len(rows)} cases within {100 * TOL:.0f} % of {doc.get('reference', 'the reference')}; worst {msg}"
