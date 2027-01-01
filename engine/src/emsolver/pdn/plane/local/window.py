"""The window problem W of a port on its plate (design 2026-12-23-plate-field-solve §5): a clipped Board and its
WindowSpec, read alike by the field solver (peec.py) and by the 2D chain (correct.py), and the deck writer's JSON.

Window (window_board). W is axis-aligned: the bounding box of
- the port's family pads: its relief pads (Port.relief), its pads of spec.net or spec.ref_net on its mounting layer
  that lie on their net's plate there (paths._on_its_plate, the rule of paths.local_ports), and both pads of a
  two-pad part;
- the return's entry: the part's pads of the other net and the vias of the other net within r_ret (R_RET_M) of a
  family pad (the distance from the family pad's copper to the pad's or to the via's pad);
- the port's path islands (those whose ports hold it): their port ties (the part's pads of the island's net off the
  plates, _Ctx.pads_off_plate) and their entries' xy, without which the 2D on W would drop the port (paths.path_nets);
grown by the margin m = max(MARGIN_MIN_M, MARGIN_PER_D d_max) (or the margin given) and clipped to the bounding box of
the board's outline. d_max is the largest Cavity.d of the cavities the port's current enters (ruling R1.4): its nodes'
cavities, its islands' entries', and every cavity between the mounting layer and each plate entered by a via in a
family pad (Layers).

Layers. Every copper layer from the mounting layer to the farthest plate of those cavities and of the plates entered
by the vias in the family pads, in stack order (ruling R1.1: such a via is where the port's current enters, a port
node or not; path_plate_pad_p4_via_in2's via in C1's VDD pad, to the In2 VDD plate, is a stitch). A via in a pad: one
of spec.net or spec.ref_net whose centre comes within PAD_ON_PLATE_TOL_M of the pad's polygon (geometry.pad_polygon);
it enters each plate of its net (_Ctx.plate) on a layer of its span that its pad comes within PAD_ON_PLATE_TOL_M of.
A family pad's own plated hole (a through-hole part's barrel) counts as a via in the pad (ruling R1.4): its span the
pad's layers', its pad the pad's polygon on each layer of that span (ports._stitches likewise takes a plated hole's
pad on every layer of its span).

Contents (the window Board). The copper of spec.net and spec.ref_net on those layers, clipped to W: for each such
(layer, net), geometry.copper of the window Board is the board's geometry.copper inside W (the area test of
engine/tests/test_local_window.py bounds this), and nothing of the window Board lies outside W:
- zones: a zone inside W is kept as it is; any other is its fill inside W (as hole-free rings, as KiCad stores fills:
  Zone.filled) and its outlines inside W with their pad connections (find_reliefs reads them);
- tracks and arcs inside W are kept; the part inside W of one across W's edge is edge copper (below);
- pads: a pad whose centre lies in W is kept with its layers among W's (the part's are the window problem's port,
  WindowSpec.plus and minus; any other part's are copper); one that crosses W's edge is clipped (a custom pad, its
  polygon inside W in its own frame; its size, angle and drill kept). A pad whose centre lies outside W is edge
  copper, no pad: a multi-pin part's pads outside W are left out of the window problem, so its pads in W carry all
  of the port's current there (§5: the conservative side where ΔL > 0). A window that holds none of the part's pads
  of spec.net, or none of spec.ref_net, is refused (ruling R1.2: a part with pads of one net alone, a 0R link in the
  relief form);
- vias and plated holes (pads with a drill) of the two nets whose centres lie in W and whose span meets W's layers,
  with their real spans (geometry.copper draws a via's pad only on a layer where its net has copper, so a span past
  W's layers draws nothing there). A via whose pad crosses W's edge keeps its centre, drill and span; its pad shrinks
  to the largest disc about its centre inside W, and its pad inside W is edge copper of the layers where the board
  draws it. A via whose centre lies outside W is edge copper only, no barrel;
- edge copper: one zone per (layer, net) with no outline, the union of those parts. On a layer where the net has
  copper on the board but none in W but via pads, the pads of its vias in W are edge copper too (the board draws
  them there; a window with no other copper of the net on that layer would not);
- no other net's copper; the stackup whole; the outline W's rectangle; the footprints of the parts with a pad kept;
  nets (spec.net, spec.ref_net); Board.sha256 a hash of the window's content (not the board file's).

Body (body set: a two-pad part alone). (the spec.net pad's centre, the spec.ref_net pad's centre, the narrower pad's
width across the pad-to-pad axis: branch._body_h's strip), the project convention (§5).

Cavities. The run's, every one at its position in the run's list and with its index (Cavity.index: run.py and mesh.py
index cavities by position), d, eps_r and edge_m (the run's fringing) as they are (ruling R1.5):
- a cavity both of whose plates are layers of W is clipped to W: poly inside W, its area, and the drilled holes the
  clip leaves whole;
- any other is empty: an empty poly (MultiPolygon(), Cavity.poly's type), area 0, no drilled holes. The window Board
  has no copper of its plates, so W's problem has no plate pair there, in either solver.

Closure (the ring, §5). On each cavity both of whose plates are layers of W: shorts of radius r = RING_DRILL_M / 2 +
PLATING_DEFAULT_M along W's rectangle inset by r (each side cut into equal steps of at most RING_PITCH_M, its corners
included), so that a barrel lies in the copper; a short is kept where the cavity's clipped poly covers its barrel's
disc, so only where both plates are present (a slot or an antipad at W's edge has none). Shorts in cavity order, each
ring in perimeter order from the corner at (x0 + r, y0 + r).

whole_board: a deck solved whole. Its copper is not clipped: every layer from the mounting layer to the farthest
cavity plate or copper of the two nets; bbox the outline's bounding box; the closure the deck's own shorts; margin
and r_ret 0 (no search).

window_digest: the cache key (§7). window_json: the deck writer's input (schema SCHEMA, mm, the board's frame).

Units: m.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass, fields, is_dataclass, replace

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from ....arcs import arc_points
from ....constants import PLATING_DEFAULT_M
from ....geometry import QUAD_SEGS, _as_multi, _shapes, copper, pad_polygon
from ....model import Board, Pad, Stackup, Zone
from ....project import RailSpec
from ...mounting import _width_across
from ..branch import is_two_pad
from ..cavities import Cavity, _polygons, hole_key
from ..paths import PathIsland, _Ctx, _on_its_plate
from ..ports import PAD_ON_PLATE_TOL_M, Port

# The window's constants (§5, §11). They are the design's values; the convergence gate (§8.5: ΔL's change with m and
# R_RET each grown by half, within 3 % of L_2D(W)) is the measurement that holds them, recorded with its rows
# (emsolver/pdn/local_cases.json, each row's conv "m" and "r_ret": validation/make_local_cases.py).
R_RET_M = 3e-3  # the return's entry: the other net's pads and vias this close to a family pad (§5)
MARGIN_MIN_M = 2e-3  # the margin round W's contents: at least this (§5)
MARGIN_PER_D = 10.0  # and this many times the largest separation d of the cavities the port's current enters (§5)
RING_PITCH_M = 0.5e-3  # the closure's shorts are at most this far apart along W's edge (§5)
RING_DRILL_M = 0.3e-3  # a closure short's drill: the path decks' far short (tools/fasthenry/make_cases.py, 0.3 mm)
SCHEMA = 1  # window_json's schema
MM = 1e-3


@dataclass(frozen=True)
class Short:
    """A closure short: a barrel of radius r joining the two plates of cavity `cavity` (Cavity.index) at xy."""
    xy: tuple[float, float]
    cavity: int
    r: float  # barrel radius: drill / 2 + PLATING_DEFAULT_M


@dataclass(frozen=True)
class WindowSpec:
    port: str  # Port.name
    kind: str  # "two_pad" when body, else "multi_pin"
    bbox: tuple[float, float, float, float]  # W: (x0, y0, x1, y1), m
    layers: tuple[str, ...]  # the mounting layer to the farthest plate, in stack order
    plus: tuple[str, ...]  # "ref:number" of the part's spec.net pads in W (board order)
    minus: tuple[str, ...]  # the same for spec.ref_net
    body: tuple[tuple[float, float], tuple[float, float], float] | None  # pad centre, pad centre, width
    shorts: tuple[Short, ...]
    # the run's, each at its position with its index: clipped to bbox where both its plates are in layers, else empty
    # (MultiPolygon(), area 0; ruling R1.5, module docstring: Cavities)
    cavities: tuple[Cavity, ...]
    d_max: float
    margin: float
    r_ret: float
    mount: str  # the port's mounting layer (Port.layer): an end of layers, which stay in stack order (ruling R1.6)


def window_board(board: Board, spec: RailSpec, cavities: list[Cavity], port: Port, body: bool, *,
                 islands: Sequence[PathIsland] = (), r_ret: float = R_RET_M, margin: float | None = None
                 ) -> tuple[Board, WindowSpec]:
    """The window problem of `port` (a kept port of the plane run in the local correction set, as find_reliefs
    returns it) on `board` (module docstring): its window Board and WindowSpec. islands: the run's path islands (the
    port's own are found among them); margin None: max(MARGIN_MIN_M, MARGIN_PER_D d_max). ValueError where body is
    set and the part is no two-pad part, where the port has no family pad, where it enters no cavity, or where W
    holds none of the part's pads of spec.net or none of spec.ref_net."""
    ctx = _Ctx(board, spec, cavities, [port])
    pads = [q for q in board.pads if q.ref == port.ref]
    two = _two_pad(port, pads, spec, body)
    on = [] if two else _on_its_plate(ctx, port, pads)
    family = pads if two else [q for q in pads if q.net in (spec.net, spec.ref_net)
                                and (q.number in port.relief or q in on)]
    if not family:
        raise ValueError(f"{port.name}: no pad of {spec.net} or {spec.ref_net} on its plate on {port.layer} and no "
                         "relief pad: not in the local correction set (paths.local_ports)")
    mine = [isl for isl in islands if port.name in isl.ports]
    by = {c.index: c for c in cavities}
    keys = dict.fromkeys([*(n.cavity for n in port.nodes), *(e.cavity for isl in mine for e in isl.entries)])
    if not keys:
        raise ValueError(f"{port.name} enters no cavity: it has no node and no path island")
    st = board.stackup
    plates = _via_plates(ctx, family)
    for n in plates:  # the cavities between the mounting layer and a plate a via in a family pad enters (R1.4)
        lo, hi = sorted((st.index(port.layer), st.index(n)))
        keys.update(dict.fromkeys(c.index for c in cavities if lo <= st.index(c.upper) and st.index(c.lower) <= hi))
    entered = [by[k] for k in keys]
    d_max = max(c.d for c in entered)
    m = max(MARGIN_MIN_M, MARGIN_PER_D * d_max) if margin is None else float(margin)
    x0, y0, x1, y1 = shapely.total_bounds(_held(ctx, board, port, pads, family, mine, r_ret))
    bbox = (float(x0) - m, float(y0) - m, float(x1) + m, float(y1) + m)
    if board.outline:
        ox, oy = np.asarray(board.outline, dtype=np.float64).T
        bbox = (max(bbox[0], float(ox.min())), max(bbox[1], float(oy.min())),
                min(bbox[2], float(ox.max())), min(bbox[3], float(oy.max())))
    layers = _span(st, [port.layer, *(n for c in entered for n in (c.upper, c.lower)), *plates])
    return _window(board, spec, cavities, port, pads, body, bbox, layers, None, d_max, m, r_ret, clip=True)


def whole_board(board: Board, spec: RailSpec, cavities: list[Cavity], port: Port, body: bool,
                shorts: Sequence[Short]) -> tuple[Board, WindowSpec]:
    """A deck solved whole (module docstring): `board`'s copper of the two nets on every layer from the port's
    mounting layer to the farthest cavity plate or copper of them, not clipped; bbox the outline's bounding box; the
    closure `shorts`, the deck's own. d_max is the largest Cavity.d of the cavities in those layers. ValueError
    where it holds none of the part's pads of spec.net or none of spec.ref_net (window_board's refusal)."""
    pads = [q for q in board.pads if q.ref == port.ref]
    _two_pad(port, pads, spec, body)
    st = board.stackup
    layers = _span(st, [port.layer, *(n for c in cavities for n in (c.upper, c.lower)),
                        *(c.name for c in st.copper if any(_has_copper(board, c.name, net)
                                                           for net in (spec.net, spec.ref_net)))])
    d_max = max((c.d for c in cavities if c.upper in layers and c.lower in layers), default=0.0)
    ox, oy = np.asarray(board.outline, dtype=np.float64).T
    bbox = (float(ox.min()), float(oy.min()), float(ox.max()), float(oy.max()))
    return _window(board, spec, cavities, port, pads, body, bbox, layers, tuple(shorts), d_max, 0.0, 0.0, clip=False)


def window_digest(wboard: Board, wspec: WindowSpec) -> str:
    """sha256 of the window: the window Board's stackup, outline, pads, tracks, arcs, vias and zones, and every field
    of its WindowSpec but the port's name (§7: the cache key, so an element-only rerun and the convergence pair reuse
    a solve)."""
    return _sha([_board_part(wboard), [(f.name, getattr(wspec, f.name)) for f in fields(wspec) if f.name != "port"]])


def window_json(wboard: Board, wspec: WindowSpec, name: str, what: str) -> dict:
    """The deck writer's input for the window (tools/fasthenry/make_cases.py, run offline; it reads no emsolver), in
    mm, in the board's frame (x, y as the board's; z up, the bottom of the top copper layer at 0). Schema 1:
    - name, what, port, mount (WindowSpec.mount: the port's mounting layer, an end of layers);
    - layers [{name, z_mm, t_mm}]: W's layers, z_mm the copper's bottom;
    - copper [{layer, net, polygons: [[exterior, *holes], ...]}]: geometry.copper of each (layer, net) of W with any;
    - vias [{net, x, y, drill, from, to}]: vias and plated holes alike, each span clamped to W's layers (past them its
      barrel carries no current), one that meets W's layers on one layer alone left out;
    - pads [{key, net, layer, polygon: [exterior, *holes]}]: each pad of the window Board on each of its layers (one
      entry per polygon of a pad clipped into several), the part's named in plus and minus;
    - plus, minus (WindowSpec's), body {from, to, w} or null, shorts [{x, y, upper, lower, drill}]."""
    st = wboard.stackup
    top = st.copper[0].thickness
    lo, hi = min(st.index(n) for n in wspec.layers), max(st.index(n) for n in wspec.layers)

    def span(a: str, b: str) -> tuple[str, str] | None:
        i, j = sorted((st.index(a), st.index(b)))
        i, j = max(i, lo), min(j, hi)
        return (st.copper[i].name, st.copper[j].name) if i < j else None

    vias = [{"net": v.net, "x": v.center[0] / MM, "y": v.center[1] / MM, "drill": v.drill / MM, "from": s[0],
             "to": s[1]} for v in wboard.vias if (s := span(*v.layers))]
    vias += [{"net": q.net, "x": q.center[0] / MM, "y": q.center[1] / MM, "drill": q.drill / MM, "from": s[0],
              "to": s[1]} for q in wboard.pads if q.drill > 0 and (s := span(q.layers[0], q.layers[-1]))]
    cav = {c.index: c for c in wspec.cavities}
    return {
        "schema": SCHEMA, "name": name, "what": what, "port": wspec.port, "mount": wspec.mount,
        "layers": [{"name": n, "z_mm": (top - st.z_top(n) - st.layer(n).thickness) / MM,
                    "t_mm": st.layer(n).thickness / MM} for n in wspec.layers],
        "copper": [{"layer": n, "net": net, "polygons": _mm(g)} for n in wspec.layers for net in wboard.nets
                   if not (g := copper(wboard, n, net)).is_empty],
        "vias": vias,
        "pads": [{"key": f"{q.ref}:{q.number}", "net": q.net, "layer": n, "polygon": rings}
                 for q in wboard.pads for n in q.layers if n in wspec.layers for rings in _mm(pad_polygon(q))],
        "plus": list(wspec.plus), "minus": list(wspec.minus),
        "body": None if wspec.body is None else {"from": [c / MM for c in wspec.body[0]],
                                                 "to": [c / MM for c in wspec.body[1]], "w": wspec.body[2] / MM},
        "shorts": [{"x": s.xy[0] / MM, "y": s.xy[1] / MM, "upper": cav[s.cavity].upper, "lower": cav[s.cavity].lower,
                    "drill": 2 * (s.r - PLATING_DEFAULT_M) / MM} for s in wspec.shorts],
    }


# ---- the builders' parts ---------------------------------------------------------------------------------------------

def _two_pad(port: Port, pads: list[Pad], spec: RailSpec, body: bool) -> bool:
    """Whether the part is a two-pad part (branch.is_two_pad); ValueError where body is set and it is not."""
    two = is_two_pad(pads, spec.net, spec.ref_net)
    if body and not two:
        raise ValueError(f"{port.name}: a body strip needs a two-pad part (one pad on {spec.net}, one on "
                         f"{spec.ref_net})")
    return two


def _held(ctx: _Ctx, board: Board, port: Port, pads: list[Pad], family: list[Pad], mine: list[PathIsland],
          r_ret: float) -> list:
    """The geometries W's box holds (module docstring: Window): the family pads, the part's pads and the vias of the
    other net within r_ret of one, and the port's islands' port ties and entries."""
    held: list = []
    for q in family:
        g = pad_polygon(q)
        held.append(g)
        other = ctx.other(q.net)
        held += [h for p in pads if p.net == other and shapely.distance(g, h := pad_polygon(p)) <= r_ret]
        vias = ctx.idx.vias.get(other, ())
        if vias:
            xy = np.asarray([v.center for v in vias], dtype=np.float64)
            r = np.asarray([v.diameter / 2 for v in vias], dtype=np.float64)
            near = shapely.distance(g, shapely.points(xy)) - r <= r_ret
            held += [box(x - s, y - s, x + s, y + s) for (x, y), s in zip(xy[near], r[near])]
    for isl in mine:
        held += [pad_polygon(p) for p in ctx.pads_off_plate(port, isl.net)]
        held += [Point(e.xy) for e in isl.entries]
    return held


def _via_plates(ctx: _Ctx, family: list[Pad]) -> list[str]:
    """The plate layers entered by the vias in the family pads and by the family pads' own plated holes (module
    docstring: Layers; rulings R1.1, R1.4)."""
    st = ctx.st
    polys = [pad_polygon(q) for q in family]
    out: list[str] = []
    for q, g in zip(family, polys):  # a family pad's plated hole: a via in the pad, its pad the pad's polygon (R1.4)
        if q.drill > 0:
            span = [st.index(n) for n in q.layers]
            out += [n for n in dict.fromkeys(ctx.plate_layer(c, q.net) for c in ctx.cavities)
                    if min(span) <= st.index(n) <= max(span) and n not in out
                    and shapely.distance(ctx.plate(n, q.net), g) <= PAD_ON_PLATE_TOL_M]
    for net in dict.fromkeys((ctx.net, ctx.ref_net)):
        vias = ctx.idx.vias.get(net, ())
        if not vias:
            continue
        xy = shapely.points(np.asarray([v.center for v in vias], dtype=np.float64))
        held = np.zeros(len(vias), dtype=bool)
        for g in polys:
            held |= shapely.distance(g, xy) <= PAD_ON_PLATE_TOL_M
        plates = dict.fromkeys(ctx.plate_layer(c, net) for c in ctx.cavities)
        for k in np.flatnonzero(held):
            lo, hi = sorted(st.index(n) for n in vias[k].layers)
            out += [n for n in plates if lo <= st.index(n) <= hi and n not in out
                    and shapely.distance(ctx.plate(n, net), xy[k]) <= vias[k].diameter / 2 + PAD_ON_PLATE_TOL_M]
    return out


def _span(st: Stackup, names: list[str]) -> tuple[str, ...]:
    """Every copper layer from the nearest to the farthest of `names` (stackup indices), in stack order."""
    k = [st.index(n) for n in names]
    return tuple(c.name for c in st.copper[min(k):max(k) + 1])


def _window(board: Board, spec: RailSpec, cavities: list[Cavity], port: Port, pads: list[Pad], body: bool,
            bbox: tuple[float, float, float, float], layers: tuple[str, ...], closure: tuple[Short, ...] | None,
            d_max: float, margin: float, r_ret: float, *, clip: bool) -> tuple[Board, WindowSpec]:
    """The window Board and WindowSpec of W = bbox on `layers` (module docstring); clip False keeps the copper as the
    board has it (whole_board). closure None: the ring."""
    nets = (spec.net, spec.ref_net)
    zones, tracks, arcs, wpads, vias = _contents(board, nets, layers, bbox, clip)
    refs = {q.ref for q in wpads}
    x0, y0, x1, y1 = bbox
    wboard = Board(board.source_path, "", [(x0, y0), (x1, y0), (x1, y1), (x0, y1)] if clip else list(board.outline),
                   board.stackup, [n for n in board.nets if n in nets] or list(nets), wpads, tracks, arcs, vias, zones,
                   [f for f in board.footprints if f.ref in refs], [], board.live, [])
    wboard = replace(wboard, sha256=_sha(_board_part(wboard)))
    keys = {net: tuple(dict.fromkeys(f"{q.ref}:{q.number}" for q in wpads if q.ref == port.ref and q.net == net))
            for net in nets}
    for net in nets:
        if not keys[net]:
            raise ValueError(f"{port.ref}: the window holds no {net} pad")
    strip = None
    if body:
        a, b = (next(q for q in pads if q.net == net) for net in nets)
        axis = (b.center[0] - a.center[0], b.center[1] - a.center[1])
        strip = (tuple(a.center), tuple(b.center), min(_width_across(pad_polygon(q), axis) for q in (a, b)))
    bx = box(*bbox)
    cavs = tuple(((_cut_cavity(c, bx) if clip else c) if c.upper in layers and c.lower in layers
                  else replace(c, poly=MultiPolygon(), area=0.0, drilled_holes=frozenset())) for c in cavities)
    shorts = _ring(cavs, layers, bbox) if closure is None else closure
    return wboard, WindowSpec(port.name, "two_pad" if body else "multi_pin", tuple(float(v) for v in bbox), layers,
                              keys[spec.net], keys[spec.ref_net], strip, shorts, cavs, float(d_max), float(margin),
                              float(r_ret), port.layer)


def _inside(b, bbox) -> bool:
    return b[0] >= bbox[0] and b[1] >= bbox[1] and b[2] <= bbox[2] and b[3] <= bbox[3]


def _meets(b, bbox) -> bool:
    return b[0] <= bbox[2] and b[2] >= bbox[0] and b[1] <= bbox[3] and b[3] >= bbox[1]


def _has_copper(board: Board, layer: str, net: str) -> bool:
    """Whether the board has tracks, arcs, pads or zone fill of `net` on `layer`: where geometry.copper draws its
    vias' pads."""
    idx, key = _shapes(board), (layer, net)
    return bool(idx.tracks.get(key) or idx.arcs.get(key) or idx.pads.get(key)
                or any(len(r) >= 3 for z in idx.zones.get(key, ()) for r in z.filled))


def _contents(board: Board, nets: tuple[str, str], layers: tuple[str, ...], bbox, clip: bool):
    """(zones, tracks, arcs, pads, vias) of the window Board (module docstring: Contents)."""
    st = board.stackup
    wl = set(layers)
    lo, hi = min(st.index(n) for n in layers), max(st.index(n) for n in layers)
    bx = box(*bbox)
    edge: dict[tuple[str, str], list] = {}

    def cut(layer: str, net: str, g) -> None:
        got = _polygons(g.intersection(bx))
        if not got.is_empty:
            edge.setdefault((layer, net), []).append(got)

    zones = []
    for z in board.zones:
        if z.net not in nets or z.layer not in wl:
            continue
        pts = [p for r in z.filled for p in r] + [p for rings in z.outlines for r in rings for p in r]
        b = (*np.min(pts, axis=0), *np.max(pts, axis=0)) if pts else None
        if not clip or (b is not None and _inside(b, bbox)):
            zones.append(z)
        elif b is not None and _meets(b, bbox):
            polys = [Polygon(r) for r in z.filled if len(r) >= 3]
            fill = unary_union([p if p.is_valid else p.buffer(0) for p in polys]) if polys else Polygon()
            outlines, connects = _cut_outlines(z, bx)
            rings = _rings(fill.intersection(bx))
            pour = unary_union([Polygon(r).buffer(0) for r in z.pours if len(r) >= 3]) if z.teardrops else None
            alone = [k for k, r in enumerate(rings) if pour is not None and not Polygon(r).intersects(pour)]
            if rings or outlines:
                zones.append(Zone(z.net, z.layer, rings, outlines, connects, frozenset(alone)))
    tracks, arcs = [], []
    for t in board.tracks:
        if t.net not in nets or t.layer not in wl:
            continue
        r = t.width / 2
        b = (min(t.start[0], t.end[0]) - r, min(t.start[1], t.end[1]) - r, max(t.start[0], t.end[0]) + r,
             max(t.start[1], t.end[1]) + r)
        if not clip or _inside(b, bbox):
            tracks.append(t)
        elif _meets(b, bbox):
            line = LineString([t.start, t.end]) if t.start != t.end else Point(t.start)
            cut(t.layer, t.net, line.buffer(r, quad_segs=QUAD_SEGS))
    for a in board.arcs:
        if a.net not in nets or a.layer not in wl:
            continue
        pts = np.asarray(arc_points(a.start, a.mid, a.end), dtype=np.float64)
        r = a.width / 2
        b = (*(pts.min(axis=0) - r), *(pts.max(axis=0) + r))
        if not clip or _inside(b, bbox):
            arcs.append(a)
        elif _meets(b, bbox):
            cut(a.layer, a.net, LineString(pts).buffer(r, quad_segs=QUAD_SEGS))
    pads = []
    for q in board.pads:
        lay = tuple(n for n in q.layers if n in wl)
        if q.net not in nets or not lay:
            continue
        own = q if lay == q.layers else replace(q, layers=lay)
        g = pad_polygon(q)
        if not clip or _inside(g.bounds, bbox):
            pads.append(own)
        elif bbox[0] <= q.center[0] <= bbox[2] and bbox[1] <= q.center[1] <= bbox[3]:
            pads.append(_clipped_pad(own, g, bx))
        elif _meets(g.bounds, bbox):
            for n in lay:
                cut(n, q.net, g)
    vias, kept = [], []  # kept: (the board's via, its layers in W) of each via kept
    for v in board.vias:
        if v.net not in nets:
            continue
        a, b = sorted((st.index(v.layers[0]), st.index(v.layers[1])))
        if b < lo or a > hi:
            continue
        if not clip:
            vias.append(v)
            continue
        (x, y), r = v.center, v.diameter / 2
        span = [n for n in layers if a <= st.index(n) <= b]
        db = (x - r, y - r, x + r, y + r)
        if _inside(db, bbox):
            vias.append(v)
            kept.append((v, span))
            continue
        if not _meets(db, bbox):
            continue
        disc = Point(v.center).buffer(r, quad_segs=QUAD_SEGS)
        for n in span:
            if _has_copper(board, n, v.net):
                cut(n, v.net, disc)
        if bbox[0] <= x <= bbox[2] and bbox[1] <= y <= bbox[3]:
            vias.append(replace(v, diameter=2 * min(x - bbox[0], bbox[2] - x, y - bbox[1], bbox[3] - y)))
    if clip:  # a layer where the net has copper on the board, but none in W but its vias' pads
        drawn = {(z.layer, z.net) for z in zones if z.filled} | {(t.layer, t.net) for t in (*tracks, *arcs)}
        drawn |= {(n, q.net) for q in pads for n in q.layers} | set(edge)
        for v, span in kept:
            for n in span:
                if (n, v.net) not in drawn and _has_copper(board, n, v.net):
                    cut(n, v.net, Point(v.center).buffer(v.diameter / 2, quad_segs=QUAD_SEGS))
    for (layer, net), parts in edge.items():
        zones.append(Zone(net, layer, _rings(unary_union(parts))))
    return zones, tracks, arcs, pads, vias


def _clipped_pad(q: Pad, g, bx) -> Pad:
    """`q` (its copper g) clipped to the box bx: a custom pad of its polygon inside bx in its own frame (unrotated,
    origin at its centre: Pad.custom), the rest of it as it is."""
    local = affinity.translate(_polygons(g.intersection(bx)), -q.center[0], -q.center[1])
    if q.angle_deg:
        local = affinity.rotate(local, q.angle_deg, origin=(0, 0))  # pad_polygon turns it back by -angle_deg
    return replace(q, shape="custom", custom=tuple((tuple(p.exterior.coords), *(tuple(r.coords) for r in p.interiors))
                                                    for p in local.geoms))


def _cut_outlines(z: Zone, bx) -> tuple[list, list]:
    """(outlines, connects) of zone z inside the box bx: each outline polygon's parts inside it, each with its pad
    connection (connects only where the zone gives one per outline)."""
    outs, conns = [], []
    aligned = len(z.connects) == len(z.outlines)
    for k, rings in enumerate(z.outlines):
        if not rings or len(rings[0]) < 3:
            continue
        p = Polygon(rings[0], [r for r in rings[1:] if len(r) >= 3])
        for part in _polygons((p if p.is_valid else p.buffer(0)).intersection(bx)).geoms:
            outs.append([_pts(part.exterior), *(_pts(r) for r in part.interiors)])
            if aligned:
                conns.append(z.connects[k])
    return outs, conns


def _pts(ring) -> list[tuple[float, float]]:
    return [(float(x), float(y)) for x, y in list(ring.coords)[:-1]]


def _rings(geom) -> list[list[tuple[float, float]]]:
    """Zone.filled of the areal part of geom: hole-free rings, as KiCad stores a fill. A polygon with holes is cut
    into slabs at the x of an inner point of each hole, so that every hole opens onto a slab's side."""
    out = []
    for p in _polygons(geom).geoms:
        if not p.interiors:
            out.append(_pts(p.exterior))
            continue
        cuts = sorted({Polygon(h).point_on_surface().x for h in p.interiors})
        x0, y0, x1, y1 = p.bounds
        edges = [x0 - 1.0, *cuts, x1 + 1.0]
        for a, b in itertools.pairwise(edges):
            out += _rings(p.intersection(box(a, y0 - 1.0, b, y1 + 1.0)))
    return out


def _cut_cavity(c: Cavity, bx) -> Cavity:
    """Cavity c clipped to the box bx: its poly inside bx, its area, its drilled holes that the clip leaves whole."""
    if bx.covers(c.poly):
        return c
    poly = _polygons(c.poly.intersection(bx))
    whole = {hole_key(r) for p in poly.geoms for r in p.interiors}
    return replace(c, poly=poly, area=float(poly.area), drilled_holes=frozenset(c.drilled_holes & whole))


def _ring(cavities: tuple[Cavity, ...], layers: tuple[str, ...], bbox) -> tuple[Short, ...]:
    """The closure (module docstring: Closure)."""
    r = RING_DRILL_M / 2 + PLATING_DEFAULT_M
    a0, b0, a1, b1 = bbox[0] + r, bbox[1] + r, bbox[2] - r, bbox[3] - r
    if a1 <= a0 or b1 <= b0:
        return ()
    corners = [(a0, b0), (a1, b0), (a1, b1), (a0, b1)]
    pts = []
    for p, q in zip(corners, corners[1:] + corners[:1]):
        n = max(1, math.ceil(math.dist(p, q) / RING_PITCH_M))
        pts += [(p[0] + (q[0] - p[0]) * k / n, p[1] + (q[1] - p[1]) * k / n) for k in range(n)]
    discs = shapely.buffer(shapely.points(np.asarray(pts)), r, quad_segs=QUAD_SEGS)
    out: list[Short] = []
    for c in cavities:
        if c.upper in layers and c.lower in layers and not c.poly.is_empty:
            out += [Short(pts[k], c.index, r) for k in np.flatnonzero(shapely.covers(c.poly, discs))]
    return tuple(out)


def _mm(g) -> list:
    """[[exterior, *holes], ...] of each polygon of g, in mm."""
    return [[[[x / MM, y / MM] for x, y in ring.coords] for ring in (p.exterior, *p.interiors)]
            for p in _as_multi(g).geoms]


def _board_part(b: Board) -> list:
    return [b.stackup, b.outline, b.pads, b.tracks, b.arcs, b.vias, b.zones]


def _plain(x):
    """x as plain JSON values: a dataclass as [its type, *its fields], a geometry as its WKB (hex), a set sorted."""
    if is_dataclass(x) and not isinstance(x, type):
        return [type(x).__name__, *(_plain(getattr(x, f.name)) for f in fields(x))]
    if isinstance(x, BaseGeometry):
        return shapely.to_wkb(x, hex=True, byte_order=1)
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    if isinstance(x, (set, frozenset)):
        return sorted((_plain(v) for v in x), key=repr)
    if isinstance(x, (np.floating, np.integer)):
        return x.item()
    return x


def _sha(x) -> str:
    return hashlib.sha256(json.dumps(_plain(x), separators=(",", ":"), allow_nan=False).encode()).hexdigest()
