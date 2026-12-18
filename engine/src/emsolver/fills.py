"""Stale zone fills: a fill stored in the file that a refill would change.

KiCad stores each zone's filled polygons in the board file. After an edit the stored fill is out of date until the
zones are refilled, and the solver would quietly trust it. Three kinds of stale fill are detected, each a ZONE-STALE
note:

* the fill overlaps another net's pads, tracks, arcs or vias (a fresh fill keeps its clearance from them, so a real
  overlap means copper was added or moved after the last fill);
* the fill reaches past its zone's outline (the outline was shrunk or moved, or a cutout added, after the last fill);
* the fill lies inside a rule area (keepout) that forbids zone fills on that layer (the keepout was added later).

The last two leave more copper than the real board has, so the result would be optimistic. Tolerances: overlaps and
excess area count above tol_mm2 (0.01 mm²) in total per (zone net, layer); the outline is grown and keepouts shrunk by
EDGE_TOL_M (5 um) first, so a fill that meets its outline or a keepout edge exactly (as KiCad's are) is not flagged.
Not detected: a fill that is stale only because a clearance grew (a larger clearance rule or net class), or because
copper of its own net changed. Zone fills of other nets are not compared with each other.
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
EDGE_TOL_M = 5e-6  # a fill edge within 5 um outside its outline, or inside a keepout, is the same edge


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


def _failure_note(what: str, exc: Exception, zone_net: str = "", layer: str = "") -> Note:
    """An unvalidated ZONE-STALE note for a fill check that could not run: the fill is not shown fresh.

    The note stays within 200 characters. The exception type is kept whole; only the message is cut.
    """
    head = f"zone fill check failed{what}: {type(exc).__name__}: "
    msg = " ".join(str(exc).split())[: max(200 - len(head), 0)]
    return Note((head + msg)[:200].rstrip(), UNVALIDATED, zone_net, "ZONE-STALE", layer)


def _fill_rings(idx, zone_net: str, layer: str) -> list:
    """The stored fill of (zone net, layer) as valid polygons, one per filled_polygon ring (built in one vectorised call:
    a Python loop over every point was most of the check's time on large boards)."""
    raw = [ring for z in idx.zones.get((layer, zone_net), ()) for ring in z.filled if len(ring) >= 3]
    if not raw:
        return []
    polys = np.empty(len(raw), dtype=object)
    polys[:] = [shapely.polygons(np.asarray(ring, dtype=float)) for ring in raw]
    bad = ~shapely.is_valid(polys)
    if bad.any():
        polys[bad] = shapely.buffer(polys[bad], 0)
    return list(polys)


def _area_poly(rings: list) -> Polygon:
    """[outer, cutouts...] as one valid polygon."""
    poly = Polygon(rings[0], rings[1:])
    return poly if poly.is_valid else poly.buffer(0)


def _zone_note(zone_net: str, layer: str, idx, nets: list[str], geoms: list, tree, tol_mm2: float,
               rings: list | None = None) -> Note | None:
    """The ZONE-STALE note for one (zone net, layer) whose fill overlaps other nets' copper, or None when it does not
    (more than tol_mm2). `rings`: its fill polygons when the caller has them."""
    rings = _fill_rings(idx, zone_net, layer) if rings is None else rings
    if not rings or tree is None:
        return None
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
        return None
    worst = max(area, key=lambda n: area[n].area)
    c = area[worst].centroid
    return Note(
        f"zone {zone_net}/{layer} overlaps {worst} copper by {area[worst].area * M2_TO_MM2:.2f} mm²: the fill "
        "is older than the last edit; refill zones in KiCad (B) and save before solving",
        UNVALIDATED, zone_net, "ZONE-STALE", layer, (c.x * MM, c.y * MM))


def _where(g) -> tuple[float, float]:
    """at_mm of an excess area: the centroid of its largest piece (inside it for a convex piece)."""
    parts = list(getattr(g, "geoms", [g]))
    c = max(parts, key=lambda x: x.area).centroid
    return (c.x * MM, c.y * MM)


def _extent_notes(zone_net: str, layer: str, idx, keepout, tol_mm2: float, rings: list | None = None) -> list[Note]:
    """ZONE-STALE notes for one (zone net, layer) whose stored fill reaches past its zone outline, or lies inside a
    rule area that forbids fills on the layer (`keepout`: their union, or None), by more than tol_mm2 each. The edge
    tolerance (outline grown, keepout shrunk by EDGE_TOL_M) is applied only when the plain excess is over tol_mm2: it
    can only make the excess smaller, and a fresh fill's is about 0."""
    zones = idx.zones.get((layer, zone_net), ())
    rings = _fill_rings(idx, zone_net, layer) if rings is None else rings
    if not rings:
        return []
    fill = unary_union(rings)
    out = []
    outlines = [o for z in zones for o in z.outlines]
    if outlines and all(z.outlines for z in zones):  # a zone without a known outline (built in code): not checked
        inside = unary_union([_area_poly(o) for o in outlines])
        past = fill.difference(inside)
        if past.area * M2_TO_MM2 > tol_mm2:
            past = past.difference(inside.buffer(EDGE_TOL_M, quad_segs=QUAD_SEGS))
        if past.area * M2_TO_MM2 > tol_mm2:
            out.append(Note(
                f"zone {zone_net}/{layer} fill reaches past its outline by {past.area * M2_TO_MM2:.2f} mm²: the outline "
                "changed after the last fill; refill zones in KiCad (B) and save before solving",
                UNVALIDATED, zone_net, "ZONE-STALE", layer, _where(past)))
    if keepout is not None:
        hit = fill.intersection(keepout)
        if hit.area * M2_TO_MM2 > tol_mm2:
            hit = hit.intersection(keepout.buffer(-EDGE_TOL_M, quad_segs=QUAD_SEGS))
        if hit.area * M2_TO_MM2 > tol_mm2:
            out.append(Note(
                f"zone {zone_net}/{layer} fill lies inside a keepout area by {hit.area * M2_TO_MM2:.2f} mm²: the keepout "
                "was added after the last fill; refill zones in KiCad (B) and save before solving",
                UNVALIDATED, zone_net, "ZONE-STALE", layer, _where(hit)))
    return out


def _keepout_area(board: Board, layer: str):
    """The union of the rule areas that forbid fills on the layer, or None when there are none."""
    polys = [_area_poly(k.rings) for k in board.keepouts if layer in k.layers]
    return unary_union(polys) if polys else None


def fill_notes(board: Board, tol_mm2: float = 0.01) -> list[Note]:
    """ZONE-STALE notes (severity unvalidated) per (zone net, layer): one when its stored fill overlaps other nets'
    copper by more than tol_mm2 in total (the text names the other net with the largest overlap; at_mm is the centroid
    of the overlap with that net), one when it reaches past its outline and one when it lies inside a fill keepout, each
    by more than tol_mm2 (at_mm: the centroid of the largest excess piece). Several zones of one net on one layer count
    together.

    The check is advisory and never breaks loading: a failure in the shared setup gives one unvalidated note with no
    net; a failure building one layer's copper or keepouts gives an unvalidated note per zone net on that layer; a
    failure for one (zone net, layer) gives an unvalidated note for that pair. The other layers and zones are still
    checked.
    """
    try:
        idx = _shapes(board)
        by_layer: dict[str, list[str]] = {}
        for (net, layer) in {(z.net, z.layer) for z in board.zones}:
            if net:
                by_layer.setdefault(layer, []).append(net)
    except Exception as exc:  # noqa: BLE001 - advisory check: report, never fail the load
        return [_failure_note("", exc)]
    out: list[Note] = []
    for layer in sorted(by_layer):
        try:
            nets, geoms = _other_copper(board, layer)
            tree = STRtree(geoms) if geoms else None
            keepout = _keepout_area(board, layer)
        except Exception as exc:  # noqa: BLE001 - one bad layer must not stop the others
            out.extend(_failure_note(f" for {zone_net}/{layer}", exc, zone_net, layer)
                       for zone_net in sorted(by_layer[layer]))
            continue
        for zone_net in sorted(by_layer[layer]):
            try:
                rings = _fill_rings(idx, zone_net, layer)
                note = _zone_note(zone_net, layer, idx, nets, geoms, tree, tol_mm2, rings=rings)
                notes = ([note] if note is not None else []) + _extent_notes(zone_net, layer, idx, keepout, tol_mm2,
                                                                              rings=rings)
            except Exception as exc:  # noqa: BLE001 - one bad zone must not stop the others
                out.append(_failure_note(f" for {zone_net}/{layer}", exc, zone_net, layer))
                continue
            out.extend(notes)
    return out
