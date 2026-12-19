"""Cavities of the plane model: every overlap of a rail fill with the nearest reference fill above and below (§4.1)."""

from __future__ import annotations

from dataclasses import dataclass

from shapely.geometry import MultiPolygon, Polygon
from shapely.ops import unary_union

from ...geometry import HAIRLINE
from ...model import Board
from ...notes import UNVALIDATED, Note

# a rail layer's uncovered share below this (in %) is not worth a note
_MIN_UNCOVERED_PCT = 0.5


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


def _fill(board: Board, net: str) -> dict[str, object]:
    """Union of the net's filled rings per copper layer (layers without a fill are absent), gaps narrower than
    2 x HAIRLINE closed as geometry.copper closes them: KiCad stores a fill's holes fractured into its outline by
    slits about 0.1 um wide, which would leave every antipad a notch open to the plate edge instead of a hole (and the
    mesh fills back only holes)."""
    rings: dict[str, list[Polygon]] = {}
    for z in board.zones:
        if z.net == net and z.filled:
            rings.setdefault(z.layer, []).extend(Polygon(r).buffer(0) for r in z.filled if len(r) >= 3)
    out = {layer: unary_union(polys).buffer(HAIRLINE, join_style="mitre").buffer(-HAIRLINE, join_style="mitre")
           for layer, polys in rings.items()}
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


def find_cavities(board: Board, net: str, ref_net: str) -> tuple[list[Cavity], list[Note]]:
    """Cavities of `net` over `ref_net`: for every layer holding a fill of `net`, the nearest reference-fill layer
    above and the nearest below each give a cavity with the overlap polygon (empty overlap: none)."""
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
        cavities.append(Cavity(k, upper, lower, rl, cand, st.z_between(upper, lower),
                               t_d / sum(x.thickness / x.eps_r for x in diel),
                               sum(x.thickness * x.loss_tangent for x in diel) / t_d,
                               st.copper[lo].thickness, st.copper[hi].thickness, poly, float(poly.area), between))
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
