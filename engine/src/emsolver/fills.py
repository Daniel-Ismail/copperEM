"""Stale zone fills: a fill stored in the file that overlaps another net's copper.

KiCad stores each zone's filled polygons in the board file. After an edit (a track moved, a via added) the stored
fill is out of date until the zones are refilled, and the solver would quietly trust it. A fresh fill keeps its
clearance from other nets' pads, tracks, arcs and vias, so any real overlap with them means the fill is older than
the last edit. Zone fills of other nets are not considered (two fills may touch in a stale file for the same reason,
but it is the copper they cross that shows the edit).
"""

from __future__ import annotations

import numpy as np
import shapely
from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from .arcs import arc_points
from .geometry import QUAD_SEGS, _in_span, _pad_poly, _shapes
from .model import Board
from .notes import UNVALIDATED, Note

MM = 1e3
M2_TO_MM2 = 1e6


def _other_copper(board: Board, layer: str) -> tuple[list[str], list]:
    """(net, shape) of every pad, track, arc and via disc of a named net on the layer, without zone fills."""
    idx = _shapes(board)
    nets: list[str] = []
    geoms: list = []
    tracks = [t for (lay, net), ts in idx.tracks.items() if lay == layer and net for t in ts]
    if tracks:
        lines = np.empty(len(tracks), dtype=object)
        lines[:] = [LineString([t.start, t.end]) if t.start != t.end else Point(t.start) for t in tracks]
        polys = shapely.buffer(lines, np.array([t.width / 2 for t in tracks]), quad_segs=QUAD_SEGS)
        nets += [t.net for t in tracks]
        geoms += list(polys)
    for (lay, net), arcs in idx.arcs.items():
        if lay == layer and net:
            for a in arcs:
                nets.append(net)
                geoms.append(LineString(arc_points(a.start, a.mid, a.end)).buffer(a.width / 2, quad_segs=QUAD_SEGS))
    for (lay, net), pads in idx.pads.items():
        if lay == layer and net:
            for p in pads:
                nets.append(net)
                geoms.append(_pad_poly(idx, p))
    vias = [v for net, vs in idx.vias.items() if net for v in vs if _in_span(board, layer, v.layers)]
    if vias:
        pts = np.empty(len(vias), dtype=object)
        pts[:] = [Point(v.center) for v in vias]
        nets += [v.net for v in vias]
        geoms += list(shapely.buffer(pts, np.array([v.diameter / 2 for v in vias]), quad_segs=QUAD_SEGS))
    return nets, geoms


def fill_notes(board: Board, tol_mm2: float = 0.01) -> list[Note]:
    """One ZONE-STALE note (severity unvalidated) per (zone net, layer) whose stored fill overlaps other nets' copper
    by more than tol_mm2 in total. The text names the other net with the largest overlap; the note's at_mm is the
    centroid of the overlap with that net. Several zones of one net on one layer count together."""
    idx = _shapes(board)
    by_layer: dict[str, list[str]] = {}
    for (net, layer) in {(z.net, z.layer) for z in board.zones}:
        if net:
            by_layer.setdefault(layer, []).append(net)
    out: list[Note] = []
    for layer in sorted(by_layer):
        nets, geoms = _other_copper(board, layer)
        if not geoms:
            continue
        tree = STRtree(geoms)
        for zone_net in sorted(by_layer[layer]):
            rings = []
            for z in idx.zones.get((layer, zone_net), ()):
                for ring in z.filled:
                    poly = Polygon(ring)
                    rings.append(poly if poly.is_valid else poly.buffer(0))
            if not rings:
                continue
            fills = np.empty(len(rings), dtype=object)
            fills[:] = rings
            fi, gi = tree.query(fills, predicate="intersects")
            pieces: dict[str, list] = {}
            for i, j in zip(fi, gi):
                if nets[j] == zone_net:
                    continue
                hit = rings[i].intersection(geoms[j])
                if not hit.is_empty and hit.area > 0:
                    pieces.setdefault(nets[j], []).append(hit)
            area = {n: unary_union(p) for n, p in pieces.items()}
            total = sum(g.area for g in area.values()) * M2_TO_MM2
            if total <= tol_mm2:
                continue
            worst = max(area, key=lambda n: area[n].area)
            c = area[worst].centroid
            out.append(Note(
                f"zone {zone_net}/{layer} overlaps {worst} copper by {area[worst].area * M2_TO_MM2:.2f} mm²: the fill "
                "is older than the last edit; refill zones in KiCad (B) and save before solving",
                UNVALIDATED, zone_net, "ZONE-STALE", layer, (c.x * MM, c.y * MM)))
    return out
