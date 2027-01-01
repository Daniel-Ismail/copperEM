"""Cavities of the plane model: every overlap of a rail fill with the nearest reference fill above and below (§4.1).

Fringing (§4.1, amended by Task 20d, ruling R20.10). The field of a plate pair does not stop at the copper's edge: it
fringes out, which adds plane capacitance (the full-wave check sees it: case 6's 20 x 20 x 0.2 mm pair has 1.8 % more
than its plates' area gives). The plane model keeps magnetic (PMC) walls but puts them on each cavity's outline grown
by Hammerstad's edge extension (hammerstad_dl, the one fringing model of the engine: validation case 6 and the
full-wave comparison's causes use it too), with h the cavity's d and eps_r its own: find_cavities records it as
Cavity.edge_m and mesh.build_system grows the outline by it at every free edge, the outer outline of each part and
the edges of the holes that stay holes and no drill passes through (cut-outs, slots, splits: the antipads of attached
vias are filled back first, §4.1), so those holes shrink by it. A hole a via or plated hole passes through (the
clearance of a via the cavity does not attach) is not a free edge: its field ends on the barrel, not in open space,
and the mesh keeps it as drawn (Cavity.drilled_holes; shrinking the demo's 19 via clearances by 0.035 mm took its
h -> h/2 check from 0.7 % to 3.2 % and failed it). Cavity.poly stays the copper's overlap (the full-wave model, the
plane maps' outline and board_facts read it). One extension per cavity: the edge's
length enters Hammerstad's formula only through W / h and e_reff, under 0.5 % for edges past 50 d, so it is taken at
the shorter side of the cavity's equivalent rectangle (plane_rect: the outer outline's area and perimeter).
find_cavities(..., fringing=False) gives edge_m = 0: the cavity as drawn, for checks against references with walls at
the copper's edge (the analytic rectangle and segmentation cases, the DC solver, FastHenry: see validation/README.md).
The switch's default is FRINGING (on); plane/run.py keys its cache on it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry import MultiPolygon, Polygon
from shapely.ops import unary_union

from ...geometry import HAIRLINE
from ...model import Board
from ...notes import UNVALIDATED, Note

# a rail layer's uncovered share below this (in %) is not worth a note
_MIN_UNCOVERED_PCT = 0.5
FRINGING = True  # the fringing switch's default (find_cavities' fringing=None): on (module docstring)


@dataclass(frozen=True)
class Cavity:
    index: int
    upper: str  # copper layer nearer F.Cu
    lower: str
    rail_layer: str  # one of upper/lower
    ref_layer: str
    d: float  # Stackup.z_between(upper, lower), m
    eps_r: float  # series average of the dielectrics between
    tan_d: float  # thickness-weighted
    t_upper: float  # plate thicknesses, m
    t_lower: float
    poly: MultiPolygon  # overlap of the rail fill (rail_layer) and ref fill (ref_layer), board coords, m
    area: float
    between_copper: tuple[str, ...]  # copper layers between upper and lower (ignored; noted)
    edge_m: float = 0.0  # fringing: the mesh grows the outline by this at its free edges (module docstring), m
    drilled_holes: frozenset = frozenset()  # hole_key of each hole of poly a drill passes through: not a free edge


def hammerstad_dl(w: float, h: float, eps_r: float) -> float:
    """The edge extension (m) of a plate of width w (m) at height h (m) over its ground in eps_r: Hammerstad's
    microstrip-patch formula (E. O. Hammerstad, "Equations for microstrip circuit design", Proc. 5th European
    Microwave Conference, 1975, pp. 268-272; as given in C. A. Balanis, "Antenna Theory", 3rd ed., Wiley 2005, eqs.
    14-1 and 14-2): dL = 0.412 h (e_reff + 0.3) (w / h + 0.264) / ((e_reff - 0.258) (w / h + 0.8)), e_reff =
    (eps_r + 1) / 2 + (eps_r - 1) / 2 (1 + 12 h / w)^-1/2. The one fringing model of the engine: the plane model's
    cavities (find_cavities, Cavity.edge_m), validation case 6 (validation/test_fullwave_rect.py compares on these
    effective dimensions, h = d: 0.0935 mm per edge on its 20 x 20 x 0.2 mm pair, where the full-wave's plane
    capacitance is 1.8 % above the plates') and the full-wave comparison's causes (fullwave.compare.board_facts)."""
    e = (eps_r + 1) / 2 + (eps_r - 1) / 2 / math.sqrt(1 + 12 * h / w)
    return 0.412 * h * (e + 0.3) * (w / h + 0.264) / ((e - 0.258) * (w / h + 0.8))


def plane_rect(poly: MultiPolygon) -> tuple[float, float]:
    """(a, b), a >= b: the rectangle with the area and perimeter of poly's outer outlines (holes are not plate edge
    for this; a square where none fits)."""
    outer = [Polygon(g.exterior) for g in poly.geoms]
    s, p = sum(g.area for g in outer), sum(g.length for g in outer)
    disc = (p / 4) ** 2 - s
    return (p / 4 + math.sqrt(disc), p / 4 - math.sqrt(disc)) if disc > 0 else (math.sqrt(s), math.sqrt(s))


def edge_extension(poly: MultiPolygon, d: float, eps_r: float) -> float:
    """Cavity.edge_m of a cavity of overlap poly, spacing d and eps_r: hammerstad_dl at the shorter side of its
    equivalent rectangle (plane_rect), h = d (module docstring)."""
    return hammerstad_dl(plane_rect(poly)[1], d, eps_r)


def _fill(board: Board, net: str) -> dict[str, object]:
    """Union of the net's filled rings per copper layer (layers without a fill are absent), gaps narrower than
    2 x HAIRLINE closed as geometry.copper closes them: KiCad stores a fill's holes fractured into its outline by
    slits about 0.1 um wide, which would leave every antipad a notch open to the plate edge instead of a hole (and the
    mesh fills back only holes). A piece made of teardrops alone is no plane and is left out: it would stand in for the
    real plane behind it, or make a plate of a trace's end. A teardrop that joins a pour stays part of it."""
    rings: dict[str, list[Polygon]] = {}
    pours: dict[str, list[Polygon]] = {}
    mixed: set[str] = set()  # the layers that hold teardrops
    for z in board.zones:
        if z.net == net and z.filled:
            rings.setdefault(z.layer, []).extend(Polygon(r).buffer(0) for r in z.filled if len(r) >= 3)
            pours.setdefault(z.layer, []).extend(Polygon(r).buffer(0) for r in z.pours if len(r) >= 3)
            if z.teardrops:
                mixed.add(z.layer)
    out = {layer: unary_union(polys).buffer(HAIRLINE, join_style="mitre").buffer(-HAIRLINE, join_style="mitre")
           for layer, polys in rings.items()}
    for layer in mixed:
        keep = unary_union(pours[layer])
        out[layer] = unary_union([p for p in _polygons(out[layer]).geoms if p.intersects(keep)])
    return {layer: g for layer, g in out.items() if not g.is_empty and g.area > 0}


def _polygons(geom) -> MultiPolygon:
    """The areal part of an intersection result as a MultiPolygon (lines and points dropped)."""
    if geom.is_empty:
        return MultiPolygon()
    parts = [geom] if geom.geom_type == "Polygon" else list(getattr(geom, "geoms", ()))
    polys: list[Polygon] = []
    for g in parts:
        if g.geom_type == "Polygon":
            if g.area > 0:
                polys.append(g)
        elif g.geom_type == "MultiPolygon":
            polys.extend(p for p in g.geoms if p.area > 0)
    return MultiPolygon(polys)


def hole_key(ring) -> tuple[int, int]:
    """A hole's key: its centroid in units of 0.1 um (independent of the ring's start point and orientation)."""
    x, y = Polygon(ring).centroid.coords[0]
    return round(x * 1e7), round(y * 1e7)


def _drilled_holes(board: Board, poly: MultiPolygon) -> frozenset:
    """hole_key of every hole of poly that holds the centre of a via or a plated hole (any net). Every pad with a drill
    is plated: the board model has no plated flag, but the KiCad importer leaves non-plated holes (np_thru_hole) out
    of Board.pads (io/kicad.py), so a mounting hole without plating is a free edge here, as it should be."""
    holes = [Polygon(ring) for part in poly.geoms for ring in part.interiors]
    pts = [v.center for v in board.vias] + [p.center for p in board.pads if p.drill > 0]
    if not holes or not pts:
        return frozenset()
    _, hit = shapely.STRtree(holes).query(shapely.points(np.asarray(pts, dtype=float)), predicate="within")
    return frozenset(hole_key(holes[k].exterior) for k in set(hit.tolist()))


def find_cavities(board: Board, net: str, ref_net: str, fringing: bool | None = None
                  ) -> tuple[list[Cavity], list[Note]]:
    """Cavities of `net` over `ref_net`: for every layer holding a fill of `net`, the nearest reference-fill layer
    above and the nearest below each give a cavity with the overlap polygon (empty overlap: none). fringing (None:
    FRINGING): each cavity's edge_m is its Hammerstad edge extension (edge_extension), else 0 (module docstring)."""
    fringing = FRINGING if fringing is None else fringing
    st = board.stackup
    rail = _fill(board, net)
    ref = _fill(board, ref_net)
    notes: list[Note] = []
    found: list[tuple[int, int, str, str, MultiPolygon]] = []
    for rl in sorted(rail, key=st.index):
        ri = st.index(rl)
        above = [layer for layer in ref if layer != rl and st.index(layer) < ri]
        below = [layer for layer in ref if layer != rl and st.index(layer) > ri]
        for cand in (max(above, key=st.index) if above else None, min(below, key=st.index) if below else None):
            if cand is None:
                continue
            poly = _polygons(rail[rl].intersection(ref[cand]))
            if poly.is_empty:
                continue
            lo, hi = sorted((ri, st.index(cand)))
            found.append((lo, hi, rl, cand, poly))
    found.sort(key=lambda f: (f[0], f[1]))
    cavities: list[Cavity] = []
    for k, (lo, hi, rl, cand, poly) in enumerate(found):
        upper, lower = st.copper[lo].name, st.copper[hi].name
        diel = st.dielectrics[lo:hi]
        t_d = sum(x.thickness for x in diel)
        between = tuple(c.name for c in st.copper[lo + 1:hi])
        d, eps_r = st.z_between(upper, lower), t_d / sum(x.thickness / x.eps_r for x in diel)
        tan_d = sum(x.thickness * x.loss_tangent for x in diel) / t_d
        cavities.append(Cavity(k, upper, lower, rl, cand, d, eps_r, tan_d, st.copper[lo].thickness,
                               st.copper[hi].thickness, poly, float(poly.area), between,
                               edge_extension(poly, d, eps_r) if fringing else 0.0,
                               _drilled_holes(board, poly) if fringing else frozenset()))
        if between:
            notes.append(Note(f"cavity {upper}/{lower}: {', '.join(between)} between the plates is ignored "
                              "(not in the plane model)", UNVALIDATED))
    if not cavities:
        return [], [Note(f"no plane pair for {net} over {ref_net}: lumped model", UNVALIDATED)]
    for rl in sorted(rail, key=st.index):
        mine = [c for c in cavities if c.rail_layer == rl]
        covered = unary_union([c.poly for c in mine]).area if mine else 0.0
        pct = (1 - min(covered / rail[rl].area, 1.0)) * 100
        if pct >= _MIN_UNCOVERED_PCT:
            notes.append(Note(f"{pct:.0f} % of {net} copper on {rl} has no {ref_net} plane facing it: "
                              "not in the plane model", UNVALIDATED))
        if len(mine) > 1:
            notes.append(Note(f"plate resistance below ~15 MHz is overestimated up to 1.5× where {net} {rl} is "
                              "shared by two cavities", UNVALIDATED))
    return cavities, notes
