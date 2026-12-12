"""Copper polygons per (layer, net), built with Shapely. Units: metres; KiCad axes (y down)."""

from __future__ import annotations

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


def _base_copper(board: Board, layer: str, net: str):
    parts = []
    for t in board.tracks:
        if t.layer == layer and t.net == net:
            line = LineString([t.start, t.end]) if t.start != t.end else Point(t.start)
            parts.append(line.buffer(t.width / 2, quad_segs=QUAD_SEGS))
    for a in board.arcs:
        if a.layer == layer and a.net == net:
            parts.append(LineString(arc_points(a.start, a.mid, a.end)).buffer(a.width / 2, quad_segs=QUAD_SEGS))
    for p in board.pads:
        if p.net == net and layer in p.layers:
            parts.append(pad_polygon(p))
    for z in board.zones:
        if z.net == net and z.layer == layer:
            for ring in z.filled:
                poly = Polygon(ring)
                parts.append(poly if poly.is_valid else poly.buffer(0))
    return unary_union(parts) if parts else MultiPolygon()


def _in_span(board: Board, layer: str, span: tuple[str, str]) -> bool:
    i = board.stackup.index(layer)
    a, b = sorted((board.stackup.index(span[0]), board.stackup.index(span[1])))
    return a <= i <= b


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
    discs = [Point(v.center).buffer(v.diameter / 2, quad_segs=QUAD_SEGS)
             for v in board.vias if v.net == net and _in_span(board, layer, v.layers)]
    merged = base.union(unary_union(discs)) if discs else base  # discs first: 4x faster on a perforated plane
    return _as_multi(merged.buffer(HAIRLINE, join_style="mitre").buffer(-HAIRLINE, join_style="mitre"))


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
