"""Copper polygons per (layer, net), built with Shapely. Units: metres; KiCad axes (y down)."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
from shapely.ops import unary_union

from .arcs import arc_points
from .model import Board, Pad

QUAD_SEGS = 16  # 64 segments per full circle: <0.2 % area error on round caps and pads
HAIRLINE = 0.5e-6  # copper gaps narrower than 2 x this (fracture slits of zone fills) are closed


def _as_multi(g) -> MultiPolygon:
    if g.is_empty:
        return MultiPolygon()
    if g.geom_type == "Polygon":
        return MultiPolygon([g])
    if g.geom_type == "MultiPolygon":
        return g
    polys = [p for p in getattr(g, "geoms", []) if p.geom_type in ("Polygon", "MultiPolygon")]
    return _as_multi(unary_union(polys)) if polys else MultiPolygon()


def pad_polygon(p: Pad) -> Polygon:
    """Pad outline in board coordinates, rotated with KiCad's convention (positive = CCW on screen)."""
    w, h = p.size
    if p.custom:
        g = unary_union([Polygon(rings[0], rings[1:]) for rings in p.custom])
    elif p.shape == "circle" or (p.shape == "oval" and abs(w - h) < 1e-12):
        g = Point(0, 0).buffer(w / 2, quad_segs=QUAD_SEGS)
    elif p.shape == "oval":
        if w > h:
            g = LineString([(-(w - h) / 2, 0), ((w - h) / 2, 0)]).buffer(h / 2, quad_segs=QUAD_SEGS)
        else:
            g = LineString([(0, -(h - w) / 2), (0, (h - w) / 2)]).buffer(w / 2, quad_segs=QUAD_SEGS)
    elif p.shape == "roundrect" and p.roundrect_ratio > 0:
        r = min(p.roundrect_ratio, 0.5) * min(w, h)
        g = box(-w / 2 + r, -h / 2 + r, w / 2 - r, h / 2 - r).buffer(r, quad_segs=QUAD_SEGS)
    else:  # rect, trapezoid, chamfered: rectangle
        g = box(-w / 2, -h / 2, w / 2, h / 2)
    if p.angle_deg:
        # KiCad RotatePoint(+a) == mathematical rotation by -a in these y-down coordinates.
        g = affinity.rotate(g, -p.angle_deg, origin=(0, 0))
    return affinity.translate(g, p.center[0], p.center[1])


@dataclass
class _Shapes:
    """A board's shapes grouped by (layer, net), each list in board order; vias by net. Built once per board."""
    tracks: dict[tuple[str, str], list] = field(default_factory=dict)
    arcs: dict[tuple[str, str], list] = field(default_factory=dict)
    pads: dict[tuple[str, str], list] = field(default_factory=dict)  # a pad is listed under each of its layers
    zones: dict[tuple[str, str], list] = field(default_factory=dict)
    vias: dict[str, list] = field(default_factory=dict)
    # shapes every layer of a via or plated pad repeats, made once (shapely geometries are immutable: safe to share)
    discs: dict = field(default_factory=dict)  # Via -> its disc
    pad_polys: dict = field(default_factory=dict)  # Pad -> pad_polygon(pad)


def _pad_poly(idx: _Shapes, p: Pad):
    g = idx.pad_polys.get(p)
    if g is None:
        g = idx.pad_polys.setdefault(p, pad_polygon(p))
    return g


def _disc(idx: _Shapes, v):
    g = idx.discs.get(v)
    if g is None:
        g = idx.discs.setdefault(v, Point(v.center).buffer(v.diameter / 2, quad_segs=QUAD_SEGS))
    return g


_SHAPES_KEY = "_emsolver_shapes"
_shapes_lock = threading.Lock()


def _shapes(board: Board) -> _Shapes:
    """The shape index of `board`, cached on it (Board is frozen and never changed after it is built, so the index stays
    valid; it lives in the instance's __dict__ and goes with the board). Without it every net's copper scanned every
    shape of the board: quadratic in board size (minutes for 4000 nets and 50 000 tracks on 8 layers)."""
    got = board.__dict__.get(_SHAPES_KEY)
    if got is not None:
        return got
    with _shapes_lock:
        got = board.__dict__.get(_SHAPES_KEY)
        if got is None:
            got = _Shapes()
            for t in board.tracks:
                got.tracks.setdefault((t.layer, t.net), []).append(t)
            for a in board.arcs:
                got.arcs.setdefault((a.layer, a.net), []).append(a)
            for p in board.pads:
                for layer in p.layers:
                    got.pads.setdefault((layer, p.net), []).append(p)
            for z in board.zones:
                got.zones.setdefault((z.layer, z.net), []).append(z)
            for v in board.vias:
                got.vias.setdefault(v.net, []).append(v)
            board.__dict__[_SHAPES_KEY] = got
    return got


def _base_copper(board: Board, layer: str, net: str, track_polys: dict | None = None):
    """Tracks, arcs, pads and zone fills of the net on the layer, unioned. The parts are the ones a scan of the whole
    board would find, in the same order, so the union is the same to the bit. track_polys: the buffered tracks of the
    layer (Track -> polygon), when the caller made them in one vectorised call."""
    idx, key = _shapes(board), (layer, net)
    parts = []
    for t in idx.tracks.get(key, ()):
        if track_polys is not None:
            parts.append(track_polys[t])
        else:
            line = LineString([t.start, t.end]) if t.start != t.end else Point(t.start)
            parts.append(line.buffer(t.width / 2, quad_segs=QUAD_SEGS))
    for a in idx.arcs.get(key, ()):
        parts.append(LineString(arc_points(a.start, a.mid, a.end)).buffer(a.width / 2, quad_segs=QUAD_SEGS))
    for p in idx.pads.get(key, ()):
        parts.append(_pad_poly(idx, p))
    for z in idx.zones.get(key, ()):
        for ring in z.filled:
            poly = Polygon(ring)
            parts.append(poly if poly.is_valid else poly.buffer(0))
    return unary_union(parts) if parts else MultiPolygon()


def _in_span(board: Board, layer: str, span: tuple[str, str]) -> bool:
    i = board.stackup.index(layer)
    a, b = sorted((board.stackup.index(span[0]), board.stackup.index(span[1])))
    return a <= i <= b


def _with_discs(board: Board, layer: str, net: str, base):
    """`base` plus the discs of the net's vias whose span includes the layer."""
    idx = _shapes(board)
    discs = [_disc(idx, v) for v in idx.vias.get(net, ()) if _in_span(board, layer, v.layers)]
    return base.union(unary_union(discs)) if discs else base  # discs first: 4x faster on a perforated plane


def _close_hairlines(geoms: np.ndarray) -> np.ndarray:
    """Dilate then erode by HAIRLINE (mitred), element-wise: the same GEOS call per geometry as geom.buffer(...), in one
    vectorised call that releases the GIL."""
    return shapely.buffer(shapely.buffer(geoms, HAIRLINE, join_style="mitre"), -HAIRLINE, join_style="mitre")


def copper(board: Board, layer: str, net: str, base=None) -> MultiPolygon:
    """Union of the net's copper on one layer: tracks (round caps), arcs, pads, zone fills,
    plus via discs where the net already has copper on that layer.

    Gaps narrower than 1 um are closed (dilate then erode by HAIRLINE, mitred so corners keep
    their shape): KiCad stores zone fills with holes "fractured" into one outline joined by
    (near) zero-width slits. They are not cuts in the copper, but a solver that measures copper
    on exact cell faces would see one wherever a face line runs along a slit.
    base: _base_copper(board, layer, net) if the caller already has it."""
    base = _base_copper(board, layer, net) if base is None else base
    if base.is_empty:
        return MultiPolygon()
    merged = _with_discs(board, layer, net, base)
    return _as_multi(merged.buffer(HAIRLINE, join_style="mitre").buffer(-HAIRLINE, join_style="mitre"))


def layer_copper(board: Board, layer: str) -> dict[str, MultiPolygon]:
    """copper(board, layer, net) of every net with copper on the layer, in board.nets order: the board view's geometry.
    The same operations on the same parts as copper(), so the same polygons to the bit, but the track buffers and the
    hairline closing run as one vectorised call each per layer (GEOS releases the GIL: the layers of one open, asked
    for at once, compute in parallel)."""
    idx = _shapes(board)
    tracks = [t for (lay, _), ts in idx.tracks.items() if lay == layer for t in ts]
    lines = np.empty(len(tracks), dtype=object)
    lines[:] = [LineString([t.start, t.end]) if t.start != t.end else Point(t.start) for t in tracks]
    polys = shapely.buffer(lines, np.array([t.width / 2 for t in tracks]), quad_segs=QUAD_SEGS)
    track_polys = dict(zip(tracks, polys))
    names, merged = [], []
    for net in board.nets:
        base = _base_copper(board, layer, net, track_polys)
        if not base.is_empty:
            names.append(net)
            merged.append(_with_discs(board, layer, net, base))
    arr = np.empty(len(merged), dtype=object)
    arr[:] = merged
    return {n: _as_multi(g) for n, g in zip(names, _close_hairlines(arr))}


def net_layers(board: Board, net: str) -> list[str]:
    """Copper layers on which the net has tracks, arcs, pads or zone fill, in stackup order."""
    return [c.name for c in board.stackup.copper if not _base_copper(board, c.name, net).is_empty]


def net_copper(board: Board, net: str) -> dict[str, MultiPolygon]:
    """copper() of the net on every layer where it has copper, in stackup order: the geometry a
    DC run needs, built once (each layer's union is the expensive part on real boards)."""
    out = {}
    for c in board.stackup.copper:
        base = _base_copper(board, c.name, net)
        if not base.is_empty:
            out[c.name] = copper(board, c.name, net, base)
    return out
