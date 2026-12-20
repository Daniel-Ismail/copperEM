"""Rectilinear graded FDTD mesh for the full-wave model (spec §6.3).

Fixed lines first, then graded filling:
- x, y: the board outline's extent and its long axis-parallel edges; the same for every copper polygon (plate edges,
  slots, a region's cut: edges of MIN_EDGE_M or more, and the extent of each polygon that large); both faces of every
  via prism, and of its square antipad when it runs through the stack (geometry.py: with lines on both, no staircase
  of a plane can touch the via); every strap edge; every port box face.
- z: every copper face and dielectric interface, the strap levels and port box faces.
- an air margin of max(AIR_MARGIN_M, lambda0 / 20 at f_top) on every side, closed by the writer's MUR boundaries.
x and y lines closer than min_space are merged into their mean (each via would otherwise add lines across the whole
board, §6.3), so no two x or y lines end up closer than min_space. The stack's z lines are never merged: a 17 um inner
layer merged into one line would move a plate and change a 75 um cavity by over 10 %.

Refinement (x, y) where a plate's field is singular, before the grading: the base cell h (below) is too coarse there.
The plates are the cavity plates (the metals whose face bounds a cavity span, FwModel.cavities); refinement_zones
finds, on their outlines and holes:
- concave (re-entrant) corners: the outline turns inwards by CORNER_TURN_DEG or more between two edges of MIN_EDGE_M
  or more (so not the vertices of an arc or a jagged pour), not on a via's square antipad (those holes are the vias'
  own lines, above): CORNER_CELLS cells of h / CORNER_DIV on each side of the corner, in x and in y (ruling R19.6: the
  corner's cell sets the result, not the zone's width, so the zone is those few cells);
- narrow features: two parallel axis-parallel plate edges (each MIN_EDGE_M or more, overlapping by MIN_EDGE_M, not
  antipad sides) less than CELLS_ACROSS h apart, a slot or a neck: at least CELLS_ACROSS cells across; a feature
  less than CELLS_ACROSS min_space wide gets as many cells of at least min_space as fit (none below 2 min_space): its
  edges stay lines (split finer, the merge below would fold them into one line at its middle).
Each zone's ends become fixed lines (or the fixed line within half its cell, if one is that close) and each gap of
fixed lines in it is split evenly into cells within its cap; the grading below then takes the cells back to h by at
most RATIO. Measured on validation case 7 (Task 19's fix, the mesh study; h 1.81 mm at its f_top 4 GHz): the L's
resonance at 2.07 GHz (a peak of the terminated Z_in), the one its corner sets, read +4.3 % against the 2D model with
1.5-1.8 mm cells at the corner, +2.6 % with h / 4 (0.45 mm) within h, +2.3 % with h / 8 (0.23 mm) within h (+2.7 % with
0.5 mm within 5 mm: the corner's cell counts, not the zone), converging (about +1.9 % at zero cell, extrapolated); the
L's other two resonances read +2.0 % and +2.4 % at every corner cell, so what is left is common to the three and not
the corner's. (The analytic segmentation, validation/segmentation.py, puts the L's two open-port modes, the poles of
|Z21|, within 0.5 % of the 2D model's: 1.863 and 2.880 GHz against 1.853 and 2.871 GHz.) The slot board's open-port
mode at 3 GHz read +6.8 % with the 1 mm slot one cell wide, +4.5 % with three cells across and h / 4 at its ends,
+3.9 % with h / 8. CORNER_DIV 8; CORNER_CELLS 2 (Task 19's follow-up, re-review N3: h / 8 within h added about 25
board-wide lines per axis at every sharp corner, x 10-38 the cells on a via-sparse board with tens of notches or
cutouts; the README has the measurements). A plate without concave corners or narrow features (a rectangle: case 6)
has no zones, and its mesh is the plain graded one.
The budget (ruling R19.6): build_mesh builds the plain graded mesh too, and where the refinement with every corner
would add more than BUDGET (50 %) of its cells, it refines only the corners within PORT_NEAR_M (5 mm) of a port's box
(in x, y), and says so. It limits the corners only: the narrow features are all refined, so a plate with many of them
(small cutouts, rounded clearances, track channels: each hole, and each neck between two, under CELLS_ACROSS h) can
stay over it. Either way build_mesh records in FwModel.notes (one entry, starting NOTE, replaced when the mesh is
built again) the corners and narrow features refined, the cells the refinement added over the plain mesh, and that it
is over the budget if it is.
openEMS's "thirds rule" (a metal edge 1/3 of a cell inside the metal's last line, 2/3 from the next) was measured on
case 6 and not taken: it moved every resonance down by 0.4-1.2 % and took the first terminated peak from -1.4 % to
-1.9 % against the 2 % limit (the edges stay on lines, as above).

The short check (check_shorts, the last step of build_mesh): the model snapped to the mesh's lines, where openEMS
puts each metal's edges, must have no contact between the rail and the reference conductors that the model has not.
The merge above can put two edges on one line that lie two or three min_space apart (a chain of lines each under
min_space from the next), and on Standard and Fast that is 150-300 um: pad-to-pad and pad-to-pour gaps, a via's
antipad, a strap's hole round a post (the demo's U1 port on Fast, shorted that way until those lines were kept,
Task 20a). Such a mesh is refused (FullwaveError, naming the conductors and the places: pick a finer preset).

Then every cell is split until it is at most lambda / 20 at f_top in the highest eps_r (all axes), a dielectric layer's
cells at most a third of its thickness (>= 3 cells across it), and neighbouring cells differ by at most RATIO: the
largest offending cell is filled first with cells growing geometrically from its neighbours, the number of cells
chosen to keep every ratio as small as it can be. New cells are never below min_space (x, y) or below a third of the
thinnest dielectric (z), so where fixed lines sit closer than that a ratio above RATIO can remain. Deterministic: the
same model gives the same lines to the bit.

Units: m (the model's)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely
from shapely.geometry import box
from shapely.geometry.polygon import orient

from ...constants import C0
from . import FullwaveError
from .geometry import FwModel, antipad_half
from .presets import get_preset

RATIO = 1.5  # max ratio of neighbouring cells
LAMBDA_DIV = 20  # max cell: lambda / 20 at f_top in the highest eps_r
MIN_EDGE_M = 1e-3  # copper edges (axis-parallel) at least this long, and polygons at least this large, set lines
AIR_MARGIN_M = 10e-3  # air around the board, at least (lambda0 / 20 at f_top when larger)
CELLS_PER_DIELECTRIC = 3
_GROWTH = RATIO ** 0.75  # growth of a filled run: leaves room (RATIO / _GROWTH) to fit it to its gap
_AXIS_TOL = 1e-9  # an edge whose ends differ by less than this in x (y) is parallel to y (x)
_Z_MERGE = 1e-9  # z lines this close are one line (only coincident faces)
_MAX_SPLITS = 200_000
CORNER_DIV = 8.0  # cells at a concave plate corner: at most h / CORNER_DIV ...
CORNER_CELLS = 2  # ... CORNER_CELLS of them on each side of the corner (x and y), then graded back by RATIO
CORNER_TURN_DEG = 30.0  # a concave corner: the plate's outline turns inwards by at least this
CELLS_ACROSS = 3  # narrow plate features (facing plate edges closer than CELLS_ACROSS h): at least this many cells
BUDGET = 0.5  # the refinement may add this share of the plain mesh's cells; past it only the corners near a port ...
PORT_NEAR_M = 5e-3  # ... those within this of a port's box (in x, y)
ESCAPE_INSET_M = 1e-6  # the lines of an escape's long edges lie this far inside them (_escape_edges)
NOTE = "mesh refinement"  # FwModel.notes: build_mesh's note on the refinement starts with this
_ROUND = 12  # corners closer than 1e-12 m are one corner


@dataclass(frozen=True)
class FwMesh:
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray

    @property
    def cells(self) -> int:
        """FDTD cells as openEMS counts them ("FDTD simulation size: nx x ny x nz --> cells"): one per mesh node."""
        return len(self.x) * len(self.y) * len(self.z)


def _polygon_lines(geom, min_len: float, xs: list, ys: list, all_edges: bool = False) -> None:
    """Lines at the axis-parallel edges of every polygon of `geom` (exterior and holes) at least min_len long (every
    one with all_edges), and at the extent of each polygon at least min_len across (each one with all_edges)."""
    for poly in getattr(geom, "geoms", [geom]):
        if poly.is_empty:
            continue
        x0, y0, x1, y1 = poly.bounds
        if all_edges or max(x1 - x0, y1 - y0) >= min_len:
            xs += [x0, x1]
            ys += [y0, y1]
        for ring in (poly.exterior, *poly.interiors):
            c = np.asarray(ring.coords)
            dx, dy = np.abs(np.diff(c[:, 0])), np.abs(np.diff(c[:, 1]))
            lim = 0.0 if all_edges else min_len
            vert = (dx <= _AXIS_TOL) & (dy >= lim) & (dy > 0)
            horz = (dy <= _AXIS_TOL) & (dx >= lim) & (dx > 0)
            xs += list((c[:-1, 0][vert] + c[1:, 0][vert]) / 2)
            ys += list((c[:-1, 1][horz] + c[1:, 1][horz]) / 2)


def _fixed_lines(m: FwModel) -> tuple[list[float], list[float], list[float]]:
    xs: list[float] = []
    ys: list[float] = []
    zs: list[float] = []
    _polygon_lines(m.outline, MIN_EDGE_M, xs, ys)
    for _, g, z0, z1 in m.metals:
        _polygon_lines(g, MIN_EDGE_M, xs, ys)
        zs += [z0, z1]
    for z0, z1, _, _ in m.dielectrics:
        zs += [z0, z1]
    through = _through(m)
    for (x, y, s, z0, z1), barrel in zip(m.vias, through, strict=True):
        halves = [s / 2]
        if barrel:  # a barrel through the stack, not a strap post
            halves.append(antipad_half(s))
        for h in halves:
            xs += [x - h, x + h]
            ys += [y - h, y + h]
        zs += [z0, z1]
    for _, g, z in m.straps:
        _polygon_lines(g, 0.0, xs, ys, all_edges=True)
        zs.append(z)
    ex, ey = _escape_edges(m)
    xs += [v for e in ex for v in e]
    ys += [v for e in ey for v in e]
    for _, (x0, y0, z0, x1, y1, z1), _ in m.ports:
        xs += [x0, x1]
        ys += [y0, y1]
        zs += [z0, z1]
    return xs, ys, zs


def _escape_edges(m: FwModel) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """(lo, hi) in x and in y of the lines at the two long edges of every axis-parallel escape track
    (FwModel.escapes), ESCAPE_INSET_M inside each edge: an escape's edges are under MIN_EDGE_M long and set no line of
    their own (_polygon_lines), so an escape narrower than the via prism at its end had one line across it, between
    the prism's faces outside it, and openEMS drew it as a thin wire (the demo's 0201 C30 read its mounting loop
    +14..+20 % against FastHenry; +6 / +1 % with lines 1 um inside the escape's edges, Task 20a's FastHenry
    arbitration). Inside, no line lies on the strip's boundary, and an escape 2 min_space wide is one cell under
    2 min_space across, which _graded leaves whole: on its edges, C30's 0.2 mm cell on Fast was split into two
    100 um cells and the cells graded back from them cost the demo's Fast mesh 8 % (771,552 against 712,896 cells).
    Diagonal tracks and arcs have none."""
    xs: list[tuple[float, float]] = []
    ys: list[tuple[float, float]] = []
    d = ESCAPE_INSET_M
    for _, x0, y0, x1, y1, w in m.escapes:
        if w <= 2 * d:
            continue
        if abs(x1 - x0) <= _AXIS_TOL < abs(y1 - y0):
            xs.append((x0 - w / 2 + d, x0 + w / 2 - d))
        elif abs(y1 - y0) <= _AXIS_TOL < abs(x1 - x0):
            ys.append((y0 - w / 2 + d, y0 + w / 2 - d))
    return sorted(set(xs)), sorted(set(ys))


def _through(m: FwModel) -> list[bool]:
    """Per FwModel.vias entry, in its order: whether it is a barrel through the stack (its copper and dielectrics),
    not a strap post above it (geometry.py)."""
    zs = [z for _, _, z0, z1 in m.metals for z in (z0, z1)] + [z for d in m.dielectrics for z in d[:2]]
    lo, hi = (min(zs), max(zs)) if zs else (0.0, 0.0)
    return [min(z1, hi) - max(z0, lo) > _AXIS_TOL for _, _, _, z0, z1 in m.vias]


def _plates(m: FwModel) -> list:
    """The cavity plates: the metals whose face bounds a cavity span (FwModel.cavities)."""
    return [g for _, g, z0, z1 in m.metals
            if any(abs(z1 - c0) < _AXIS_TOL or abs(z0 - c1) < _AXIS_TOL for c0, c1 in m.cavities)]


def _antipads(m: FwModel) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(x, y, half-width) of every via's square antipad (geometry.antipad_half)."""
    v = np.array([(x, y, antipad_half(s)) for x, y, s, _, _ in m.vias], dtype=float).reshape(-1, 3)
    return v[:, 0], v[:, 1], v[:, 2]


def _on_antipad(x: float, y: float, pads: tuple[np.ndarray, np.ndarray, np.ndarray]) -> bool:
    """Whether (x, y) lies on the outline of a via's square antipad."""
    vx, vy, a = pads
    dx, dy = np.abs(x - vx), np.abs(y - vy)
    return bool(np.any(((np.abs(dx - a) < _AXIS_TOL) & (dy <= a + _AXIS_TOL))
                       | ((np.abs(dy - a) < _AXIS_TOL) & (dx <= a + _AXIS_TOL))))


def _rings(g):
    """Every ring of `g`'s polygons, oriented so that the metal lies on the left (exterior CCW, holes CW)."""
    for poly in getattr(g, "geoms", [g]):
        if not poly.is_empty:
            poly = orient(poly, 1.0)
            yield from (poly.exterior, *poly.interiors)


def _concave_corners(m: FwModel) -> list[tuple[float, float]]:
    """The concave corners of the cavity plates (module docstring), sorted."""
    pads = _antipads(m)
    lim = MIN_EDGE_M * (1 - 1e-6)
    pts = set()
    for g in _plates(m):
        for ring in _rings(g):
            c = np.asarray(ring.coords)[:-1]
            n = len(c)
            for i in range(n):
                p0, p1, p2 = c[i - 1], c[i], c[(i + 1) % n]
                e1, e2 = p1 - p0, p2 - p1
                l1, l2 = math.hypot(*e1), math.hypot(*e2)
                if l1 < lim or l2 < lim:
                    continue
                turn = math.degrees(math.asin(max(-1.0, min(1.0, (e1[0] * e2[1] - e1[1] * e2[0]) / (l1 * l2)))))
                if e1 @ e2 < 0:
                    turn = math.copysign(180 - abs(turn), turn)
                if turn <= -CORNER_TURN_DEG and not _on_antipad(p1[0], p1[1], pads):  # right turn: into the metal
                    pts.add((round(float(p1[0]), _ROUND), round(float(p1[1]), _ROUND)))
    return sorted(pts)


def _narrow(m: FwModel, h: float) -> list[tuple[int, float, float]]:
    """(axis, lo, hi) of every narrow feature of the cavity plates (module docstring): axis 0 a gap in x between two
    edges parallel to y, 1 in y; sorted."""
    pads = _antipads(m)
    lim = MIN_EDGE_M * (1 - 1e-6)
    out = set()
    for g in _plates(m):
        edges: dict[int, list[tuple[float, float, float]]] = {0: [], 1: []}  # axis -> (position, from, to)
        for ring in _rings(g):
            c = np.asarray(ring.coords)
            for p, q in pairwise(c):
                mid = (p + q) / 2
                if _on_antipad(mid[0], mid[1], pads):
                    continue
                if abs(p[0] - q[0]) <= _AXIS_TOL and abs(p[1] - q[1]) >= lim:
                    edges[0].append((float(p[0]), float(min(p[1], q[1])), float(max(p[1], q[1]))))
                if abs(p[1] - q[1]) <= _AXIS_TOL and abs(p[0] - q[0]) >= lim:
                    edges[1].append((float(p[1]), float(min(p[0], q[0])), float(max(p[0], q[0]))))
        for axis, es in edges.items():
            es.sort()
            pos = np.array([e[0] for e in es])
            for i, (u, a0, a1) in enumerate(es):
                for v, b0, b1 in es[i + 1:int(np.searchsorted(pos, u + CELLS_ACROSS * h, side="left"))]:
                    if v - u > 2 * _AXIS_TOL and min(a1, b1) - max(a0, b0) >= lim:
                        out.add((axis, u, v))
    return sorted(out)


def _near_port(m: FwModel, x: float, y: float) -> bool:
    """Whether (x, y) lies within PORT_NEAR_M of a port's box (in x, y)."""
    for _, (x0, y0, _, x1, y1, _), _ in m.ports:
        dx = max(min(x0, x1) - x, 0.0, x - max(x0, x1))
        dy = max(min(y0, y1) - y, 0.0, y - max(y0, y1))
        if math.hypot(dx, dy) <= PORT_NEAR_M * (1 + 1e-9):
            return True
    return False


def _pinned(m: FwModel) -> tuple[list[float], list[float]]:
    """The x and the y lines the mesh keeps (never merged away: build_mesh, _merge's pins), by the model's preset.
    On Standard and Fast (Preset.pin_ports), exactly: every port box's faces (a 0.18 mm pad gap merged at their
    min_space moves its port), and wherever a post passes through a rail strap (geometry.py: a reference post through
    its hole, STRAP_HOLE_M clear) the strap's edges and the post's: merged into one line, the strap touched the post
    and shorted the port (the demo's U1 on Fast, Task 20a). Then, in this order of priority:
    - on every preset, both long edges of every axis-parallel escape (_escape_edges), so that it keeps its width: each
      edge (ESCAPE_INSET_M inside it), or where an exact line above is closer than min_space the nearest place inside
      the escape that is not (_inside: the demo's U1 GND escape, 0.25 mm wide between its post's edges 52 um outside
      it, keeps two lines 0.154 mm apart on Fast rather than one);
    - on Standard and Fast, thinned (_thin), both faces of every barrel's prism and of its square antipad, in x and
      in y: a chain of lines under min_space apart, merged into its mean, folded a via's face onto its antipad's
      (they are r (1 - pi / 4) + ANTIPAD_FALLBACK_M, over 200 um, apart) and the via touched the other net's plane:
      check_shorts refused 8 of 8 irregular two-net fields of 60 vias on Fast and Standard (Task 20a re-review 1).
    No two of those lines are closer than min_space to each other or to the exact ones (the time step is not cut),
    and every via face left out lies within min_space of a line kept: two faces more than 2 min_space apart (a via's
    and its antipad's, on Fast's 100 um too) never snap to one line. Fine keeps only the escapes' lines (its meshes
    are otherwise Task 19's)."""
    xs: list[float] = []
    ys: list[float] = []
    coarse = get_preset(m.preset).pin_ports
    if coarse:
        xs += [v for _, b, _ in m.ports for v in (b[0], b[3])]
        ys += [v for _, b, _ in m.ports for v in (b[1], b[4])]
        for name, g, z in m.straps:
            through = [(x, y, s) for x, y, s, z0, z1 in m.vias if z0 < z < z1]
            if not name.endswith(".rail") or not through:
                continue
            _polygon_lines(g, 0.0, xs, ys, all_edges=True)
            for x, y, s in through:
                xs += [x - s / 2, x + s / 2]
                ys += [y - s / 2, y + s / 2]
    ex, ey = _escape_edges(m)
    xs += _inside(ex, xs, m.min_space)
    ys += _inside(ey, ys, m.min_space)
    if coarse:
        faces_x: list[float] = []
        faces_y: list[float] = []
        for (x, y, s, _, _), barrel in zip(m.vias, _through(m), strict=True):
            if barrel:
                for h in (s / 2, antipad_half(s)):
                    faces_x += [x - h, x + h]
                    faces_y += [y - h, y + h]
        xs += _thin(faces_x, xs, m.min_space)
        ys += _thin(faces_y, ys, m.min_space)
    return xs, ys


def _inside(strips: list[tuple[float, float]], kept: list[float], space: float) -> list[float]:
    """Two lines in each strip (lo, hi), at its edges or as near them inside it as they can be while at least `space`
    from every line of `kept` and every line taken before: its lo edge moved up past any such line closer than
    `space`, then its hi edge down, each taken if it is still in the strip (none taken for a strip that has no room)."""
    out: list[float] = []

    def clear(v: float, step: float) -> float:
        taken = np.asarray([*kept, *out], dtype=float)
        while taken.size:
            close = taken[np.abs(taken - v) < space]
            if not close.size:
                break
            v = float(close.max() + space) if step > 0 else float(close.min() - space)
        return v

    for lo, hi in strips:
        a = clear(lo, 1.0)
        if a <= hi + _AXIS_TOL:
            out.append(a)
        b = clear(hi, -1.0)
        if b >= lo - _AXIS_TOL:
            out.append(b)
    return out


def _thin(values: list[float], kept: list[float], space: float) -> list[float]:
    """Of `values` (lines to keep, by priority: sorted, the lowest first), those at least `space` from every line of
    `kept` and from every value taken before: no two lines taken closer than `space`, and every value left out
    within `space` of a line taken or of `kept`."""
    fixed = np.unique(np.asarray(kept, dtype=float))
    out: list[float] = []
    for v in np.unique(np.asarray(values, dtype=float)):
        if out and v - out[-1] < space:
            continue
        if fixed.size and float(np.min(np.abs(fixed - v))) < space:
            continue
        out.append(float(v))
    return out


def _across(gap: float, min_space: float) -> int:
    """Cells across a narrow feature `gap` wide: CELLS_ACROSS, or as many of at least min_space as fit (re-review
    N2: split finer, its lines would be merged into one and its edges lost); below 2, none added."""
    n = min(CELLS_ACROSS, math.floor(gap / min_space * (1 - 1e-9)))
    return n if n >= 2 else 0


def refinement_zones(m: FwModel, h: float, corners: list[tuple[float, float]] | None = None
                     ) -> tuple[list[tuple[float, float, float]], list[tuple[float, float, float]]]:
    """(x zones, y zones), each (lo, hi, largest cell): CORNER_CELLS cells of h / CORNER_DIV on each side of every
    concave plate corner (`corners`, by default all of them: _concave_corners), and every narrow plate feature with
    CELLS_ACROSS cells across it (as many of at least m.min_space as fit: _across) (module docstring), for a base
    cell h."""
    zones: dict[int, list[tuple[float, float, float]]] = {0: [], 1: []}
    cap = h / CORNER_DIV
    r = CORNER_CELLS * cap
    for x, y in _concave_corners(m) if corners is None else corners:
        zones[0].append((x - r, x + r, cap))
        zones[1].append((y - r, y + r, cap))
    for axis, lo, hi in _narrow(m, h):
        n = _across(hi - lo, m.min_space)
        if n:
            zones[axis].append((lo, hi, (hi - lo) / n))
    return zones[0], zones[1]


def _zoned(lines: np.ndarray, zones: list[tuple[float, float, float]], min_space: float, pins=()) -> np.ndarray:
    """`lines` (merged, sorted) with every zone (lo, hi, cap) split into cells of at most cap: its ends fixed lines
    (or the line within cap / 2 of an end, if one is that close), each gap between fixed lines in it split evenly;
    merged again (_merge, `pins` kept)."""
    for a, b, cap in zones:
        near_a = lines[np.abs(lines - a) < cap / 2]
        near_b = lines[np.abs(lines - b) < cap / 2]
        a = float(near_a[0]) if near_a.size else a
        b = float(near_b[-1]) if near_b.size else b
        lines = np.unique(np.concatenate([lines, [a, b]]))
        inner = lines[(lines >= a) & (lines <= b)]
        add = []
        for lo, hi in pairwise(inner):
            n = math.ceil((hi - lo) / cap - 1e-9)
            add += list(lo + (hi - lo) * np.arange(1, n) / n)
        lines = _merge(list(lines) + add, min_space, pins)
    return lines


def _merge(values: list[float], min_space: float, pins=()) -> np.ndarray:
    """Sorted lines with every run of lines less than min_space apart (chained) replaced by its mean: the means of
    two runs are at least min_space apart. A run holding any of `pins` (lines to keep exactly: the Standard and Fast
    presets' port faces) is replaced by those instead: they lie within the run, so they too are at least min_space
    from the other runs' lines (two pins of one run may be closer)."""
    v = np.unique(np.asarray(values, dtype=float))
    if v.size < 2:
        return v
    breaks = np.flatnonzero(np.diff(v) >= min_space) + 1
    if not len(pins):
        return np.array([run.mean() for run in np.split(v, breaks)])
    pv = np.unique(np.asarray(pins, dtype=float))
    out = []
    for run in np.split(v, breaks):
        inside = pv[(pv >= run[0] - _AXIS_TOL) & (pv <= run[-1] + _AXIS_TOL)]
        out += list(inside) if inside.size else [run.mean()]
    return np.unique(np.asarray(out))


def _fill(d: float, a: float, b: float, cap: float, floor: float) -> np.ndarray:
    """Sizes (summing to d, each in [floor, cap]) of the cells that replace a cell of size d between neighbour cells
    a (left) and b (right) (math.inf at the domain's ends): runs growing by _GROWTH from both neighbours, capped,
    scaled to fit, with the number of cells that keeps the largest neighbour ratio lowest."""
    n_lo = max(2, math.ceil(d / cap - 1e-9))
    n_hi = max(2, math.floor(d / floor + 1e-9))
    best, best_cost = None, math.inf
    for n in range(n_lo, n_hi + 1):
        k = np.arange(1, n + 1, dtype=float)
        with np.errstate(over="ignore"):
            u = np.minimum(cap, np.minimum(a * _GROWTH ** k, b * _GROWTH ** (n + 1 - k)))
        total = u.sum()
        c = u * (d / total)
        if c.max() <= cap * (1 + 1e-9) and c.min() >= floor * (1 - 1e-9):
            seq = np.array([v for v in (a, *c, b) if math.isfinite(v)])
            cost = float(np.max(np.maximum(seq[1:] / seq[:-1], seq[:-1] / seq[1:])))
            if cost < best_cost - 1e-12:
                best, best_cost = c, cost
        if total >= 2 * d:  # more cells only shrink them further
            break
    if best is None:
        n = min(max(n_lo, 2), n_hi)
        best = np.full(n, d / n)
    return best


def _graded(fixed: np.ndarray, caps, floor: float) -> np.ndarray:
    """Split cells of `fixed` (sorted lines) until each is within its cap (caps(lo, hi) -> per-cell max size) and at
    most RATIO times each neighbour, largest offending cell first; cells below 2 floor are left as they are."""
    lines = np.asarray(fixed, dtype=float)
    for _ in range(_MAX_SPLITS):
        d = np.diff(lines)
        if d.size == 0:
            break
        cap = caps(lines[:-1], lines[1:])
        lim = cap.copy()
        lim[1:] = np.minimum(lim[1:], RATIO * d[:-1])
        lim[:-1] = np.minimum(lim[:-1], RATIO * d[1:])
        bad = (d > lim * (1 + 1e-9)) & (d >= 2 * floor)
        if not bad.any():
            break
        i = int(np.argmax(np.where(bad, d, -1.0)))
        a = d[i - 1] if i > 0 else math.inf
        b = d[i + 1] if i + 1 < d.size else math.inf
        cells = _fill(float(d[i]), float(a), float(b), float(cap[i]), floor)
        inner = lines[i] + np.cumsum(cells)[:-1]
        lines = np.concatenate([lines[: i + 1], inner, lines[i + 1:]])
    return lines


def build_mesh(m: FwModel, f_top: float, cell_cap: int = 20_000_000, min_space: float | None = None) -> FwMesh:
    """The mesh of `m` for a run up to f_top (Hz) (module docstring: refined at concave plate corners and narrow plate
    features, refinement_zones), its lines merged at m.min_space (the resolution build_fw_model checked the stacked
    straps at; MIN_SPACE_M, 20 um, by default), by the model's mesh preset (m.preset, presets.py: its cells across
    each dielectric, its port faces, strap clearances and via faces kept as lines, and on every preset the escapes'
    edges (_pinned); every preset refines its corners
    within the budget). Raises FullwaveError when it has more than cell_cap cells (FwMesh.cells), when a min_space
    other than the model's is asked for (build the model at that min_space instead), for an unknown preset, or when
    the model snapped to its lines has a short the merge made (check_shorts: pick a finer preset)."""
    preset = get_preset(m.preset)
    per_layer = preset.cells_per_dielectric
    if min_space is None:
        min_space = m.min_space
    elif not math.isclose(min_space, m.min_space, rel_tol=1e-9, abs_tol=0.0):
        raise FullwaveError(f"a mesh at a min_space of {min_space * 1e6:.3g} um for a model whose straps were checked "
                            f"at {m.min_space * 1e6:.3g} um: build the model at the mesh's min_space")
    eps_max = max([1.0, *(e for _, _, e, _ in m.dielectrics)])
    h = C0 / (f_top * math.sqrt(eps_max)) / LAMBDA_DIV
    margin = max(AIR_MARGIN_M, C0 / f_top / LAMBDA_DIV)
    xs, ys, zs = _fixed_lines(m)
    xs += [min(xs) - margin, max(xs) + margin]
    ys += [min(ys) - margin, max(ys) + margin]
    zs += [min(zs) - margin, max(zs) + margin]

    def flat(lo, hi):
        return np.full(lo.shape, h)

    px_, py_ = _pinned(m)
    mx, my = _merge([*xs, *px_], min_space, px_), _merge([*ys, *py_], min_space, py_)  # every pin a line

    def xy(zones):
        zx, zy = zones
        return (_graded(_zoned(mx, zx, min_space, px_), flat, min_space),
                _graded(_zoned(my, zy, min_space, py_), flat, min_space))

    corners = _concave_corners(m)
    zones = refinement_zones(m, h, corners)
    x, y = xy(zones)
    plain = over = None
    if zones[0] or zones[1]:  # the refinement's cost against the plain graded mesh: the budget, the note
        px, py = xy(([], []))
        plain = len(px) * len(py)
        if corners and len(x) * len(y) > (1 + BUDGET) * plain:
            over = (len(corners), len(x) * len(y) / plain - 1)  # the budget limits the corners (ruling R19.6)
            corners = [c for c in corners if _near_port(m, *c)]
            x, y = xy(refinement_zones(m, h, corners))

    layers = sorted((z0, z1) for z0, z1, _, _ in m.dielectrics if z1 > z0)

    def z_caps(lo, hi):
        mid = (lo + hi) / 2
        cap = np.full(lo.shape, h)
        for z0, z1 in layers:
            inside = (mid > z0) & (mid < z1)
            cap[inside] = np.minimum(cap[inside], (z1 - z0) / per_layer)
        return cap

    thinnest = min((z1 - z0 for z0, z1 in layers), default=math.inf)
    z = _graded(_merge(zs, _Z_MERGE), z_caps, min(min_space, 0.999 * thinnest / per_layer))
    mesh = FwMesh(x, y, z)
    if mesh.cells > cell_cap:
        raise FullwaveError(f"the full-wave mesh would have {len(x)} x {len(y)} x {len(z)} lines = {mesh.cells:,} "
                            f"cells, over the cap of {cell_cap:,} cells: pick a region or a coarser mesh")
    check_shorts(m, mesh)
    m.notes[:] = [n for n in m.notes if not n.startswith(NOTE)]
    if plain is not None:
        narrow = len({(a, lo, hi) for a, lo, hi in _narrow(m, h) if _across(hi - lo, min_space)})
        m.notes.append(_note(mesh, plain * len(z), len(corners), narrow, h, over))
    return mesh


def _snap(geom, xs: np.ndarray, ys: np.ndarray):
    """geom with every vertex moved to the nearest mesh line in x and in y (where openEMS puts a metal's edges), made
    valid with what collapsed kept (a sheet narrower than a cell becomes a line of metal, not nothing)."""

    def nearest(lines: np.ndarray, v: np.ndarray) -> np.ndarray:
        k = np.clip(np.searchsorted(lines, v), 1, len(lines) - 1)
        lo, hi = lines[k - 1], lines[k]
        return np.where(v - lo <= hi - v, lo, hi)

    def move(c: np.ndarray) -> np.ndarray:
        return np.column_stack([nearest(xs, c[:, 0]), nearest(ys, c[:, 1])])

    return shapely.make_valid(shapely.transform(geom, move))


def _conductors(m: FwModel) -> list[tuple[int, object, float, float, str, str | None]]:
    """(net 0 rail / 1 reference, xy shape, z0, z1, what, copper layer or None) of every conductor of a model with
    FwModel.nets: each layer's copper of each net, each via and strap post (geometry.py: posts stand on the pads,
    outside the stack), each strap."""
    names = m.nets.names
    out = []
    for layer, _, z0, z1 in m.metals:
        for n, g in enumerate(m.nets.metals.get(layer, ())):
            if not g.is_empty:
                out.append((n, g, z0, z1, f"{names[n]} copper on {layer}", layer))
    for (x, y, s, z0, z1), n, barrel in zip(m.vias, m.nets.vias, _through(m), strict=True):
        kind = "via" if barrel else "post"
        out.append((n, box(x - s / 2, y - s / 2, x + s / 2, y + s / 2), z0, z1,
                    f"a {names[n]} {kind} at ({x * 1e3:.3f}, {y * 1e3:.3f}) mm", None))
    for strap, g, z in m.straps:
        out.append((0 if strap.endswith(".rail") else 1, g, z, z, f"the {strap} strap", None))
    return out


SHORTS_NAMED = 4  # check_shorts names at most this many contacts


def check_shorts(m: FwModel, mesh: FwMesh) -> None:
    """Raise FullwaveError if the model snapped to the mesh's lines (_snap: where openEMS puts each metal's edges) has
    rail and reference conductors touching that overlap in z: each layer's copper of the two nets, the vias through
    it, the straps and the posts through them. The model itself has no such contact (build_fw_model refuses copper of
    the two nets closer than 1 nm, cuts an antipad round every via in the other net's fills and keeps the straps
    min_space clear), so one here is a short the mesh made: its x and y lines closer than min_space are merged
    (chained: edges two or three min_space apart can end up on one line, the demo's U1 strap on Fast, Task 20a),
    and the run would be of another board. The error names the conductors and the places (the first SHORTS_NAMED, in
    the model's order, each at the lowest x, y of the contact) and asks for a finer preset. A model built by hand
    (FwModel.nets None) is not checked."""
    if m.nets is None:
        return
    xs, ys = np.sort(np.asarray(mesh.x, dtype=float)), np.sort(np.asarray(mesh.y, dtype=float))
    parts = _conductors(m)
    snapped = [_snap(g, xs, ys) for _, g, *_ in parts]
    tree = shapely.STRtree(snapped)
    rail, ref = m.nets.names
    found = []
    for i, (n, _, z0, z1, what, layer) in enumerate(parts):
        for j in sorted(int(k) for k in tree.query(snapped[i], predicate="intersects")):
            nj, _, w0, w1, other, layer_j = parts[j]
            if j <= i or nj == n or min(z1, w1) - max(z0, w0) < -_AXIS_TOL:
                continue
            at = shapely.get_coordinates(snapped[i].intersection(snapped[j]))
            x, y = min(map(tuple, at)) if len(at) else (math.nan, math.nan)
            pair = (f"{rail} and {ref} copper on {layer}" if layer is not None and layer == layer_j
                    else f"{what} and {other}")
            found.append(f"{pair} touch at ({x * 1e3:.3f}, {y * 1e3:.3f}) mm")
    if found:
        more = f" (and {len(found) - SHORTS_NAMED} more)" if len(found) > SHORTS_NAMED else ""
        raise FullwaveError(
            f"the {m.preset} mesh shorts {rail} to {ref}: " + "; ".join(found[:SHORTS_NAMED]) + more +
            f", once snapped to its lines (x and y lines closer than its min_space of {m.min_space * 1e6:.0f} um are "
            "merged, and the merge put both edges on one line; the board has no contact there): pick a finer preset"
            + (" (Fine is the finest: report the board)" if m.preset == "fine" else ""))


def _count(n: int, what: str) -> str:
    return f"{n} {what}{'' if n == 1 else 's'}"


def _note(mesh: FwMesh, plain: int, corners: int, narrow: int, h: float, over: tuple[int, float] | None) -> str:
    """build_mesh's FwModel.notes entry: what the refinement refined and what it cost over the plain graded mesh of
    `plain` cells; `over` (every concave corner, the share of cells refining them all would add) when that was over
    BUDGET and only the corners near a port were refined; and whether the mesh is over BUDGET even so (the narrow
    features, which the budget does not limit)."""
    added = mesh.cells - plain
    out = f"{NOTE} (mesh.py): "
    if over is not None:
        out += (f"over its budget: refining all {_count(over[0], 'concave plate corner')} would add "
                f"+{100 * over[1]:.1f} % cells (the budget: +{100 * BUDGET:g} %), so only the {corners} of the "
                f"{over[0]} concave plate corners within {PORT_NEAR_M * 1e3:g} mm of a port are refined (a resonance "
                "a far corner sets may read high: validation case 7's L read +4.3 % with 1.8 mm cells at its "
                "corner); ")
    out += (f"{_count(corners, 'concave plate corner')} and {_count(narrow, 'narrow plate feature')} refined (at a "
            f"corner, {CORNER_CELLS} cells of {h / CORNER_DIV * 1e3:.3g} mm on each side, h / {CORNER_DIV:g} of the "
            f"base cell h {h * 1e3:.3g} mm): {len(mesh.x)} x {len(mesh.y)} x {len(mesh.z)} = {mesh.cells:,} cells, "
            f"{added:+,} cells ({100 * added / plain:+.1f} %) over the plain graded mesh's {plain:,}")
    if mesh.cells > (1 + BUDGET) * plain:
        rest = "the narrow plate features' cells" + (" and those of the corners near a port" if corners else "")
        out += f"; over the budget of +{100 * BUDGET:g} % even so: it limits only the corners, the rest is {rest}"
    return out
