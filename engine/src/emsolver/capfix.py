"""Capacitor placement help: which decoupling capacitors have a long loop to the load, why, and what moving or mounting one better
does to the impedance, solved again.

The loop of a capacitor (network.effectiveness, 1 MHz) is what its own mounting adds (pads to planes, pdn.mounting) and what the
planes between it and the load add. `loops` lists both. The split is a reading aid: the mounting is a closed form to one plane pair,
the loop a solve over all of them, so the mounting is capped at the loop.

`suggest` tries two changes on a copy of the board: more vias right beside the pads ("mount"), and the part closer to the load with
such vias ("move"). A quick estimate on the solved port matrix picks which ones are worth a solve; only solved numbers are given.

Room. Pads, new vias and their short tracks keep fixes.CLEARANCE from other nets' copper (only the ground's pour gives way, which
KiCad's refill does) and fixes.EDGE from the board's edge, a new via lands on its plane, and the part keeps BODY_GAP from every other
part's pads and the area between them (the courtyards are not in the board model). It stays on its side. KiCad's DRC decides.

A capacitor is only moved when it serves no one else where it is: not near the rail's source (an output capacitor closes the
regulator's own loop and its stability depends on it), and not near another part on the rail."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace

import numpy as np
import shapely
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.ops import unary_union

from .fixes import CLEARANCE, EDGE, _Shapes, _via_size
from .geometry import net_copper, pad_polygon
from .model import Board, Pad, Track, Via
from .pdn.decap_detect import mount_dicts, mount_record
from .pdn.plane.network import z_elements, z_in
from .pdn.plane.run import curve_for, pinned
from .pdn.plane.threads import capped
from .pdn.run import PdnResult
from .project import RailSpec

BODY_GAP = 0.3e-3  # m, between the pad areas of two parts
PAD_GAP = 0.1e-3  # m, a new via's copper to the pad it serves: a via in the pad would draw the solder away
VIA_REACH = 1.2e-3  # m, a via further from its pad is no better mounting
VIA_STEP = 0.1e-3
MOVE_STEP = 0.25e-3
MOVE_TRIES = 400  # places tried with vias, the nearest to the load first
SOURCE_NEAR = 10e-3  # m: capacitors this close to the source stay
PART_NEAR = 5e-3  # m: and this close to another part on the rail
CLOSER = 0.7  # a move must bring the part at least this much closer
MAX_SOLVES = 4
MIN_GAIN = 0.01  # of the worst impedance: less is no suggestion


@dataclass(frozen=True)
class Loop:
    ref: str
    dist: float  # m, to the load
    total: float | None  # H; None: it reaches the load through no copper
    mount: float | None  # H, pads to planes; None: not worked out
    dominant: str | None  # of the mounting: "escape length" | "via count" | "depth"
    error: str | None  # why the mounting is not known
    removed: float | None  # ohm, what the worst impedance gains without the part

    @property
    def planes(self) -> float | None:
        return None if self.total is None or self.mount is None else max(0.0, self.total - self.mount)


@dataclass
class CapFix:
    kind: str  # "mount" | "move"
    ref: str
    layer: str
    pads: list[Pad]  # where they are after the change
    vias: list[Via]
    tracks: list[Track]
    dist: tuple[float, float]  # m, to the load, before and after
    mount: tuple[float | None, float]  # H
    guess: float = math.inf  # ohm
    worst: tuple[float, float] | None = None  # ohm, the highest |Z| up to f_max, before and after
    others: list[tuple[str, float, float]] = field(default_factory=list)  # other loads that get worse: ref, before, after

    @property
    def at(self) -> tuple[float, float]:
        return tuple(np.mean([p.center for p in self.pads], axis=0).tolist())


def worst_z(r: PdnResult, z: np.ndarray | None = None) -> float:
    return float((r.z if z is None else z)[r.f <= r.f_max * (1 + 1e-9)].max())


def loops(board: Board, spec: RailSpec, r: PdnResult) -> list[Loop]:
    """Every capacitor of a plane-model result, the longest loop first; one with no way to the load before all."""
    recs = {m["ref"]: m for m in mount_dicts(board, spec.net, spec.ref_net, r.decaps)}
    out = []
    for e in r.effectiveness:
        m, total = recs.get(e["ref"], {}), e["l_eff_h"]
        mount = m.get("mount_h")
        if mount is not None and total is not None:
            mount = min(mount, total)
        out.append(Loop(e["ref"], e["dist_mm"] / 1e3, total, mount, m.get("dominant"), m.get("error"), e["dz_removed_ohm"]))
    return sorted(out, key=lambda x: -(math.inf if x.total is None else x.total))


def with_changes(board: Board, fixes: list[CapFix]) -> Board:
    """A copy of the board with the parts where `fixes` put them, and the new vias and tracks. What a moved part leaves behind
    stays: it carries nothing."""
    new = {(p.ref, p.number): p for f in fixes for p in f.pads}
    at = {f.ref: f.at for f in fixes if f.kind == "move"}
    return replace(board, pads=[new.get((p.ref, p.number), p) for p in board.pads],
                   footprints=[replace(x, position=at[x.ref]) if x.ref in at else x for x in board.footprints],
                   tracks=[*board.tracks, *(t for f in fixes for t in f.tracks)],
                   vias=[*board.vias, *(v for f in fixes for v in f.vias)])


def _taken(board: Board, fixes: list[CapFix]) -> Board:
    """The board with the places `fixes` use taken, and those the parts leave still taken: each change must also work alone."""
    return replace(board, pads=[*board.pads, *(replace(p, ref=f"{p.ref} moved") for f in fixes if f.kind == "move" for p in f.pads)],
                   tracks=[*board.tracks, *(t for f in fixes for t in f.tracks)], vias=[*board.vias, *(v for f in fixes for v in f.vias)])


class _Room:
    """What is free around a load on one board, for the capacitors of one rail."""

    def __init__(self, board: Board, spec: RailSpec, planes: tuple[str, str]):
        self.board, self.spec = board, spec
        self.shapes = _Shapes(board, {spec.ref_net})
        self.layers = {c.name for c in board.stackup.copper}
        self.plane = {spec.net: planes[0], spec.ref_net: planes[1]}
        self.cu = {net: net_copper(board, net).get(layer, MultiPolygon()) for net, layer in self.plane.items()}
        self.size = {net: _via_size(board, net, ()) for net in self.plane}
        self.core = None if self.shapes.inside is None else self.shapes.inside.buffer(-EDGE)
        self.lands = {}  # where a via of each net lands on its plane, clear of the board's edge
        for net, cu in self.cu.items():
            half = self.size[net][0] / 2
            self.lands[net] = cu.buffer(-half) if self.core is None else cu.buffer(-half).intersection(self.core.buffer(-half))
        self.full: set[tuple] = set()  # places found without room, by the shape of the part
        self.no_fill = shapely.STRtree([Polygon(k.rings[0]) for k in board.keepouts if len(k.rings[0]) > 2])
        for g in (*self.lands.values(), self.core):
            if g is not None:
                shapely.prepare(g)
        by_ref: dict[str, list[Pad]] = {}
        for p in board.pads:
            by_ref.setdefault(p.ref, []).append(p)
        self.by_ref = by_ref
        self._bodies: dict[str, tuple[list[str], shapely.STRtree, np.ndarray]] = {}

    def bodies(self, side: str):
        if side not in self._bodies:
            refs, hulls = [], []
            for ref, pads in self.by_ref.items():
                on = [pad_polygon(p) for p in pads if side in p.layers or p.drill]
                if on:
                    refs.append(ref)
                    hulls.append(unary_union(on).convex_hull)
            self._bodies[side] = refs, shapely.STRtree(hulls), np.array(hulls, dtype=object)
        return self._bodies[side]

    def fits(self, ref: str, pads: list[Pad], side: str) -> bool:
        polys = [pad_polygon(p) for p in pads]
        body = unary_union(polys).convex_hull
        if self.core is not None and not self.core.contains(body):
            return False
        refs, tree, hulls = self.bodies(side)
        if any(refs[k] != ref and hulls[k].distance(body) < BODY_GAP for k in tree.query(body.buffer(BODY_GAP))):
            return False
        if any(shapely.dwithin(g, poly, CLEARANCE - 1e-9) for p, poly in zip(pads, polys)
               for g in self._others(poly.buffer(CLEARANCE), {side}, p.net, ref)):
            return False
        # no via, of any net, under the pads: it would draw the solder away
        return not any(self.shapes.nets[k] is not None and self.shapes.first_via <= k < self.shapes.first_pour
                       and self.shapes.geoms[k].distance(poly) < PAD_GAP
                       for poly in polys for k in self.shapes.tree.query(poly.buffer(PAD_GAP)))

    def _others(self, area, layers: set[str], net: str, ref: str):
        """Copper of other nets near `area`, but the part's own pads."""
        s = self.shapes
        hit = [k for k in s.tree.query(area) if s.layers[k] & layers and s.nets[k] != net and s.refs[k] != ref]
        return s.geoms[hit]

    def vias(self, ref: str, pads: list[Pad], side: str, partly: bool = False) -> tuple[list[Via], list[Track]] | None:
        """One or two vias beside each pad, the rail's and the ground's close to each other (their currents are opposite, so
        their fields cancel). None: a pad has no room for one
        (`partly`: neither has; a part that stays keeps the vias it has)."""
        vias: list[Via] = []
        tracks: list[Track] = []
        polys = {p.net: pad_polygon(p) for p in pads}
        by_net = {p.net: p for p in pads}
        first: dict[str, float] = {}
        gone: set[str] = set()
        spots = {}
        for p in pads:
            spots[p.net] = self._spots(ref, p, polys, side)
            if not len(spots[p.net][0]):
                if not partly:
                    return None
                gone.add(p.net)
        for turn in (0, 1):
            for net, p in by_net.items():
                if net in gone:
                    continue
                dia, drill, span = self.size[net]
                xy, esc, lines = spots[net]
                other = next(q for n, q in by_net.items() if n != net)
                ok = np.ones(len(xy), bool)
                for v in vias:  # copper to copper; two holes of one net keep it too
                    ok &= np.hypot(*(xy - v.center).T) >= (dia + v.diameter) / 2 + CLEARANCE
                for t in tracks:
                    if t.net != net:
                        g = LineString([t.start, t.end])
                        ok &= shapely.distance(shapely.points(xy), g) >= dia / 2 + t.width / 2 + CLEARANCE
                        ok &= shapely.distance(lines, g) >= t.width + CLEARANCE
                for v in vias:
                    if v.net != net:
                        ok &= shapely.distance(lines, Point(v.center)) >= (v.diameter + self._width(p, dia)) / 2 + CLEARANCE
                if turn:  # a second via far behind the first carries little, and the plane model leaves it out
                    ok &= esc <= first[net] + drill
                if not ok.any():
                    if not turn and not partly:
                        return None
                    gone.add(net)
                    continue
                near = np.hypot(*(xy - np.array(other.center)).T)
                k = int(np.where(ok, esc + 0.3 * near, np.inf).argmin())
                first.setdefault(net, float(esc[k]))
                at = (float(xy[k][0]), float(xy[k][1]))
                vias.append(Via(net, at, dia, drill, span))
                tracks.append(Track(side, net, p.center, at, self._width(p, dia)))
        return (vias, tracks) if vias else None

    @staticmethod
    def _width(p: Pad, dia: float) -> float:
        return min(dia, *p.size)

    def _spots(self, ref: str, p: Pad, polys: dict, side: str):
        """(places, pad edge to via centre, tracks' centre lines) for a new via of pad `p`."""
        dia, _, _ = self.size[p.net]
        own = polys[p.net]
        r = VIA_REACH + max(p.size) / 2
        g = np.arange(-r, r + VIA_STEP / 2, VIA_STEP)
        x, y = (a.ravel() for a in np.meshgrid(p.center[0] + g, p.center[1] + g))
        pts = shapely.points(x, y)
        esc = shapely.distance(pts, own)
        ok = (esc >= dia / 2 + PAD_GAP) & (esc <= VIA_REACH)
        for net, q in polys.items():
            if net != p.net:
                ok &= shapely.distance(pts, q) >= dia / 2 + CLEARANCE
        ok &= shapely.contains(self.lands[p.net], pts)
        x, y, pts, esc = x[ok], y[ok], pts[ok], esc[ok]
        ok = np.ones(len(x), bool)
        ok[self.no_fill.query(pts, predicate="dwithin", distance=dia / 2)[0]] = False
        if not ok.any():
            return np.empty((0, 2)), np.empty(0), np.array([], dtype=object)
        area = Point(p.center).buffer(r + dia)
        s = self.shapes
        hit = [k for k in s.tree.query(area) if k < s.first_pour and s.refs[k] != ref
               and (s.nets[k] != p.net or k >= s.first_hole)]
        for g in s.geoms[hit]:
            ok &= ~shapely.dwithin(g, pts, dia / 2 + CLEARANCE - 1e-9)
        x, y, esc = x[ok], y[ok], esc[ok]
        lines = shapely.linestrings([[p.center, (a, b)] for a, b in zip(x, y)]) if len(x) else np.array([], dtype=object)
        if len(x):
            free = np.ones(len(x), bool)
            for g in self._others(area, {side}, p.net, ref):
                free &= ~shapely.dwithin(g, lines, self._width(p, dia) / 2 + CLEARANCE - 1e-9)
            for net, q in polys.items():
                if net != p.net:
                    free &= shapely.distance(lines, q) >= self._width(p, dia) / 2 + CLEARANCE
            x, y, esc, lines = x[free], y[free], esc[free], lines[free]
        return np.column_stack([x, y]), esc, lines


def _side(board: Board, ref: str, pads: list[Pad]) -> str:
    fp = next((f for f in board.footprints if f.ref == ref), None)
    return fp.layer if fp is not None and fp.layer in pads[0].layers else pads[0].layers[0]


def _placed(pads: list[Pad], to: tuple[float, float], turn: int) -> list[Pad]:
    """The pads with the part's middle at `to`, turned by `turn` quarter turns."""
    cx, cy = np.mean([p.center for p in pads], axis=0)
    c, s = round(math.cos(turn * math.pi / 2)), round(math.sin(turn * math.pi / 2))
    return [replace(p, center=(float(to[0] + c * (p.center[0] - cx) + s * (p.center[1] - cy)),
                               float(to[1] - s * (p.center[0] - cx) + c * (p.center[1] - cy))),
                    angle_deg=p.angle_deg + 90 * turn) for p in pads]


def _stays(board: Board, spec: RailSpec, caps: set[str], ref: str, at) -> bool:
    """Whether the part serves someone else where it is (module docstring)."""
    counts: dict[str, int] = {}
    for p in board.pads:
        counts[p.ref] = counts.get(p.ref, 0) + 1
    for p in board.pads:
        if p.net != spec.net or p.ref in caps or p.ref in (ref, spec.port_ref):
            continue
        reach = SOURCE_NEAR if p.ref == spec.source_ref else PART_NEAR if counts[p.ref] > 2 else 0.0
        if math.dist(p.center, at) <= reach:
            return True
    return False


def _change(room: _Room, ref: str, kind: str, load: tuple[float, float], planes) -> CapFix | None:
    board, spec = room.board, room.spec
    pads = room.by_ref.get(ref, [])
    if len(pads) != 2 or {p.net for p in pads} != {spec.net, spec.ref_net} or any(p.drill for p in pads):
        return None
    side = _side(board, ref, pads)
    old = mount_record(board, ref, spec.net, spec.ref_net, planes)["mount_h"]
    rail = next(p for p in pads if p.net == spec.net)
    d0 = math.dist(rail.center, load)

    def made(new: list[Pad], got) -> CapFix | None:
        f = CapFix(kind, ref, side, new, *got, (d0, math.dist(next(p for p in new if p.net == spec.net).center, load)), (old, 0.0))
        m = mount_record(with_changes(board, [f]), ref, spec.net, spec.ref_net, planes)["mount_h"]
        if m is None or (kind == "mount" and old is not None and m > 0.9 * old):
            return None
        f.mount = (old, m)
        return f
    if kind == "mount":
        got = room.vias(ref, pads, side, partly=True)
        return made(pads, got) if got else None
    r = CLOSER * d0
    n = int(min(r, 20e-3) / MOVE_STEP)
    g = np.arange(-n, n + 1) * MOVE_STEP
    x, y = (a.ravel() for a in np.meshgrid(load[0] + g, load[1] + g))
    d = np.hypot(x - load[0], y - load[1])
    refs, tree, hulls = room.bodies(side)
    thin = min(min(p.size) for p in pads) / 2 + BODY_GAP  # no closer to another part, however it is turned
    pts = shapely.points(x, y)
    others = unary_union([h for q, h in zip(refs, hulls) if q != ref and h.distance(Point(load)) <= n * MOVE_STEP * 1.5])
    ok = (d <= r) & ((shapely.distance(others, pts) >= thin) if not others.is_empty else True)
    if room.shapes.inside is not None:
        ok &= shapely.contains(room.shapes.inside, pts)
    idx = np.flatnonzero(ok)
    rel = tuple((p.net, p.size, p.shape, *(round((a - b) * 1e6) for a, b in zip(p.center, pads[0].center))) for p in pads)
    tried = 0
    for k in idx[np.argsort(d[idx], kind="stable")]:
        for turn in (0, 1, 2, 3):
            place = (rel, side, round(x[k] * 1e6), round(y[k] * 1e6), turn)
            if place in room.full:
                continue
            new = _placed(pads, (x[k], y[k]), turn)
            room.full.add(place)
            if not room.fits(ref, new, side):
                continue
            tried += 1
            got = room.vias(ref, new, side)
            if got and (f := made(new, got)):
                room.full.discard(place)  # free for the next one of its shape: each is judged alone
                return f
        if tried >= MOVE_TRIES:
            break
    return None


def _guess(curve, r: PdnResult, spec: RailSpec, loop: Loop, f: CapFix) -> float:
    """The worst impedance with the part's loop shortened to its new mounting plus its way through the planes, scaled by the
    distance. On the solved port matrix, so only to choose what to solve."""
    fr = r.f[(r.f <= r.f_max * (1 + 1e-9)) & curve.at_hand(r.f)]
    if loop.total is None or not len(fr):
        return -math.inf  # it does nothing now: worth a look
    planes = (loop.planes or 0.0) * (min(1.0, f.dist[1] / f.dist[0]) if f.dist[0] else 1.0)
    with capped():
        zb = curve.zb(fr, 1.0)
    el = z_elements(fr, curve.ports, curve.decaps, curve.vrm)
    p = next(k for k, q in enumerate(curve.ports) if q.kind == "decap" and q.ref == f.ref)
    el[:, p] += 2j * math.pi * fr * min(0.0, f.mount[1] + planes - loop.total)
    return float(np.abs(z_in(zb, el, curve.load)).max())


def _judge(f: CapFix, before: PdnResult, after: PdnResult) -> None:
    f.worst = (worst_z(before), worst_z(after))
    for ref, z in before.other_loads.items():
        if ref in after.other_loads:
            a, b = worst_z(before, z), worst_z(after, after.other_loads[ref])
            if b > a * (1 + MIN_GAIN):
                f.others.append((ref, a, b))


def suggest(board: Board, spec: RailSpec, r: PdnResult, solve: Callable[[Board], PdnResult],
            tell: Callable[[int, int, str], None] = lambda *_: None
            ) -> tuple[list[CapFix], tuple[float, float] | None, dict[str, str]]:
    """The changes that lower the worst impedance at the load, the best first, each solved alone; the worst impedance before and
    after with all of them, None with fewer than two; and for every other capacitor why it has none: "stays" (it serves another part
    where it is, and has no room for more vias or no gain from them), "no room", "no gain" or "not solved" (others promise more)."""
    with pinned(r.z_board_key):  # the solves of the changes must not push the shown result out of the cache
        return _suggest(board, spec, r, solve, tell)


def _suggest(board, spec, r, solve, tell):
    curve = curve_for(r, spec.port_ref)
    if curve is None:
        raise ValueError("the plane model of this result is no longer held: run again")
    planes = r.plane_layers
    if planes is None:
        return [], None, {}
    load, room = curve.ports[curve.load].xy, _Room(board, spec, planes)
    caps = {ref for d in r.decaps for ref in d.refs}
    best: list[CapFix] = []
    why: dict[str, str] = {}
    found = loops(board, spec, r)
    for loop in found:
        tell(0, MAX_SOLVES, f"looking for room for {loop.ref}")
        pads = room.by_ref.get(loop.ref)
        if not pads or not any(q.ref == loop.ref for q in curve.ports):
            continue
        stays = _stays(board, spec, caps, loop.ref, pads[0].center)
        made = [f for k in (("mount",) if stays else ("mount", "move")) if (f := _change(room, loop.ref, k, load, planes)) is not None]
        for f in made:
            f.guess = _guess(curve, r, spec, loop, f)
        why[loop.ref] = "stays" if stays else "no gain" if made else "no room"
        if made:
            best.append(min(made, key=lambda f: f.guess))
    z0 = worst_z(r)
    best = sorted((f for f in best if f.guess < z0 * (1 - MIN_GAIN)), key=lambda f: f.guess)
    why.update((f.ref, "not solved") for f in best[MAX_SOLVES:])
    tried: list[CapFix] = []
    for f in best[:MAX_SOLVES]:  # each gets a place of its own: two parts of one shape find the same free one
        g = _change(_Room(_taken(board, tried), spec, planes), f.ref, f.kind, load, planes) if tried else f
        if g is None:
            why[f.ref] = "no room"
            continue
        tried.append(g)
    for k, f in enumerate(tried, start=1):
        tell(k, len(tried) + 1, f"{f.ref} {'moved' if f.kind == 'move' else 'with more vias'}")
        _judge(f, r, solve(with_changes(board, [f])))
    good = sorted((f for f in tried if f.worst[1] < z0 * (1 - MIN_GAIN)), key=lambda f: f.worst[1])
    why.update((f.ref, "no gain") for f in tried if f not in good)
    for f in good:
        del why[f.ref]
    if len(good) < 2:
        return good, None, why
    tell(len(tried) + 1, len(tried) + 1, "all of them together")
    return good, (z0, worst_z(solve(with_changes(board, good)))), why
