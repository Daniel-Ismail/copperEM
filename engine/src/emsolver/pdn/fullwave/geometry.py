"""Full-wave geometry of one rail (spec §6.2): what openEMS simulates, in plain shapes for mesh.py and csx.py.

Modelled, all as perfect conductors (PEC):
- the rail and reference nets' fills on every copper layer (KiCad's 0.1 um fracture slits closed, as the plane
  model's cavities take them: cavities._fill);
- their vias and plated holes, each a square prism of the barrel's perimeter (side pi r / 2, r = drill / 2 +
  PLATING_DEFAULT_M as the plane model) through the layers it spans. A barrel crossing the other net's fill gets a
  square antipad there (half-width r + ANTIPAD_FALLBACK_M, the plane model's r_antipad where a fill reaches the
  barrel; on a KiCad board it falls inside the fill's own clearance hole, give or take its corners). A square, so the
  mesh can put lines on its faces: no staircase of the plane can then touch the via (mesh.py);
- the pads of every port component on its mounting layer, and their escape tracks: the tracks and arcs on the path the
  mounting search (mounting._pad_mount, as the plane model's ports) finds from each pad to its vias.
Other nets' copper is left out (noted). The dielectric stack is the board's, bounded by the board outline; air around.

Ports (§4.2): the same ports as the 2D model, in its order, at the component pads. A port's rail pads are tied by one
PEC strap, its reference pads by another, and the lumped port is the box between the two straps:
- in the pad plane for a two-pad part (one pad on each net: the parts the 2D branch network gives a body term,
  branch.py), when one axis separates the two pads and the straps and the gap clear all other copper: the straps are
  the pads' bounding boxes on their outer face, and the port spans the gap between them along that axis, where the
  part's body is;
- otherwise, and for every multi-pin part (an IC, a VRM: more than two pads, so pin to pin is its package, a short at
  board level, branch.py), stacked straps: a square post on every pad (so each pad's escapes and vias stay as the 2D
  branches have them), the rail strap a sheet STRAP_GAP_M off the pads over the footprint with a hole STRAP_HOLE_M
  around each reference post, the reference strap a sheet 2 STRAP_GAP_M off; the posts are in `vias`, and the port
  is between the sheets (along z) above the rail post nearest a reference post (the shortest loop through the
  sheets; ties to the one nearest the rail pads' centroid, then the lowest x, y). Each sheet must stay one piece that
  holds all its posts at the mesh's resolution (eroded by min_space, the mesh's line merge distance, as merging can
  move each edge of a neck in by up to half of it), else FullwaveError naming the part; FwModel.min_space records it
  (build_mesh meshes at it). The straps add a residual loop of their own: the port spans the rail post under it, so
  its current runs down that post, and the reference current up the nearest reference post to the reference sheet
  2 STRAP_GAP_M over the pads and across to the port: FwModel.strap_l[port] = mu0 2 STRAP_GAP_M e / w (e the gap
  between the port's post and the nearest reference post, edge to edge; w the footprint's narrower side). Measured
  as the full-wave's port on the part's isolated footprint (Fine) less FastHenry's loop of the same copper between
  ideal pad ties: on the demo's U3 (2.4 mm posts 3.2 mm apart: w is also the post's side) the rule gives 41.9 pH and
  the straps add 41.9 pH (Task 20a's FastHenry arbitration; 41.5 pH on Task 20a fix round 2's mesh); on U1 (0.354 mm
  posts 1 mm apart in a 2.354 mm footprint, w 6.6 times the post's side) the rule gives 34.5 pH and the straps add
  37.4 pH (follow-up R20.8; w the port post's side would give 229 pH). A mesh denser than Fine over the footprint
  reads 1.5-2.6 pH more (U1 38.9, U3 44.0 pH), and Fast's straps add more (U1 55.2, U3 51.8 pH): the rule is Fine's.
  The rule before (mu0 STRAP_GAP_M per square over the centre distance, 83.8 pH on U3) doubled it. Noted per part
  with the sheets' plate capacitance (FwModel.notes); the comparison with the 2D model adds it to the 2D port (it is
  the full-wave port's, not the board's).
A port the full-wave model cannot draw refuses the whole check (FullwaveError, one reason naming every such part and
saying that the sign-off uses the 2D result; _refusal), rather than a check without it beside a 2D model with it:
- a port with no pad of one of the two nets on its mounting layer, so no full-wave port: a regulator fed through a 0R
  link has no ground pad (the Kria K26's R161, R162, R156);
- a port the 2D model reaches through traces or pours (Port.connection "path": its path islands, plane/paths.py),
  which the full-wave model does not draw (it draws the two nets' fills, their vias, and the ports' pads and escapes).
Only the ports a region holds count (_inside: a port not wholly inside it gets no full-wave port and is noted), so a
region that leaves every such part out runs the check on the ports it holds.
A port whose rail pads, or whose reference pads, reach no plate of their net (no via from them to a cavity plate
layer within 10 mm and no fill under them there: the mounting search of the 2D ports; the demo's U5, whose GND pad
reaches nothing) would be an open port, a singular column of V I^-1: it is left out of the full-wave ports, noted, and
its pads stay as copper. The 2D model leaves such a part out too (no copper of it reaches a plate: the plane run's
ruling R4.8; one it reaches through traces or pours is a path port, refused above), and the comparison runs on the
ports both models have (compare.py).
FwModel.cavities are the z spans of the rail/reference cavities (plane.cavities.find_cavities: between the facing
plate faces), where the 2D model has its dielectrics (csx.write_xml's debye="cavity").
A port box is (x_start, y_start, z_start, x_stop, y_stop, z_stop) with start on the reference strap and stop on the rail
strap along the port's axis (0 x, 1 y, 2 z): as openEMS's LumpedPort, the stop side is driven positive, so the port
voltage is V(rail) - V(reference) and its current the current into the rail.

Units: m. x, y are the board's (KiCad axes, y down); z is up, 0 at the bottom face of the bottom copper layer. That
frame is left-handed: openEMS (right-handed) sees the board's mirror image, whose port impedances are the same.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
from shapely.ops import unary_union

from ...arcs import arc_points
from ...constants import MU0, PLATING_DEFAULT_M
from ...geometry import QUAD_SEGS, _shapes, pad_polygon
from ...model import Board, Pad, Stackup
from ...project import RailSpec
from ..decap_detect import _natural
from ..mounting import SNAP_M, _pad_mount
from ..plane.cavities import _fill, _polygons, find_cavities
from ..plane.ports import ANTIPAD_FALLBACK_M, Port, _axis_pad
from . import FullwaveError
from .presets import DEFAULT_PRESET, PRESETS, get_preset

STRAP_GAP_M = 50e-6  # stacked straps: the rail strap this far off the pads, the reference strap twice as far
STRAP_HOLE_M = 0.1e-3  # stacked straps: clearance between a reference post and the rail strap around it
MIN_SPACE_M = PRESETS["fine"].min_space  # the mesh's default min_space (20 um): lines closer than this are merged
_SHORT_M = 1e-9  # rail and reference copper closer than this on one layer: a short in the full-wave model


@dataclass(frozen=True)
class FwNets:
    """Which net each conductor of a FwModel is on, for the check of the model snapped to its mesh (mesh.check_shorts:
    a short the mesh's line merge makes). Not in the run cache's key, which hashes the conductors themselves."""

    names: tuple[str, str]  # (rail net, reference net)
    metals: dict[str, tuple[MultiPolygon, MultiPolygon]]  # copper layer -> (its rail copper, its reference copper)
    vias: tuple[int, ...]  # per FwModel.vias entry, in its order: 0 rail, 1 reference


@dataclass
class FwModel:
    metals: list[tuple[str, MultiPolygon, float, float]]  # (layer, copper polygon of net ∪ ref_net, z0, z1), m
    vias: list[tuple[float, float, float, float, float]]  # x, y, side (square of equal perimeter), z0, z1
    dielectrics: list[tuple[float, float, float, float]]  # z0, z1, eps_r, tan_d (board outline extent)
    ports: list[tuple[str, tuple[float, float, float, float, float, float], int]]  # name, box between PEC straps, axis
    straps: list[tuple[str, MultiPolygon, float]]  # PEC straps tying each port's rail / ref pads
    region: tuple[float, float, float, float] | None
    notes: list[str]
    # the dielectrics' xy extent: the board outline (cut to the region); not in the plan's interface, which says "board
    # outline extent" but gives the writer no outline
    outline: MultiPolygon = field(default_factory=MultiPolygon)
    strap_l: dict[str, float] = field(default_factory=dict)  # stacked-strap ports: their straps' residual loop, H
    min_space: float = MIN_SPACE_M  # the mesh resolution the stacked straps were checked at (build_mesh uses it), m
    cavities: list[tuple[float, float]] = field(default_factory=list)  # z spans of the rail/reference cavities, m
    preset: str = DEFAULT_PRESET  # the mesh preset it is built for (presets.py; build_mesh meshes it by that preset)
    nets: FwNets | None = None  # each conductor's net (build_fw_model; None for a model built by hand: not checked)
    # the straight escape tracks of the ports' pads (layer, x0, y0, x1, y1, width), in their copper already: mesh.py
    # keeps the long edges of the axis-parallel ones as lines; not in the run cache's key (the mesh's lines are)
    escapes: list[tuple[str, float, float, float, float, float]] = field(default_factory=list)


def via_side(r: float) -> float:
    """Side of the square prism with the perimeter of a barrel of radius r (spec §6.3): 4 s = 2 pi r."""
    return math.pi * r / 2


def antipad_half(side: float) -> float:
    """Half-width of the square antipad around a via prism of side `side` in the other net's fills: its barrel radius
    (2 side / pi) + ANTIPAD_FALLBACK_M."""
    return 2 * side / math.pi + ANTIPAD_FALLBACK_M


def _faces(st: Stackup) -> dict[str, tuple[float, float]]:
    """(bottom, top) z of every copper layer, z up from the bottom face of the bottom layer."""
    total = sum(c.thickness for c in st.copper) + sum(d.thickness for d in st.dielectrics)
    return {c.name: (total - st.z_top(c.name) - c.thickness, total - st.z_top(c.name)) for c in st.copper}


def _multi(g) -> MultiPolygon:
    return _polygons(g)


def _barrels(board: Board, net: str, ref_net: str) -> list[tuple[str, float, float, float, int, int]]:
    """(net, x, y, barrel radius, top layer index, bottom layer index) of every via and plated hole of the two nets."""
    st = board.stackup
    out = []
    for v in board.vias:
        if v.net in (net, ref_net):
            lo, hi = sorted((st.index(v.layers[0]), st.index(v.layers[1])))
            out.append((v.net, v.center[0], v.center[1], v.drill / 2 + PLATING_DEFAULT_M, lo, hi))
    for p in board.pads:
        if p.net in (net, ref_net) and p.drill > 0 and len(p.layers) >= 2:
            idx = [st.index(layer) for layer in p.layers]
            out.append((p.net, p.center[0], p.center[1], p.drill / 2 + PLATING_DEFAULT_M, min(idx), max(idx)))
    return out


def _square(x: float, y: float, half: float) -> Polygon:
    return box(x - half, y - half, x + half, y + half)


def _escapes(board: Board, pads: list[Pad], pad: Pad, layer: str, planes: list[str], net: str, ref_net: str
             ) -> tuple[list, list[tuple[float, float, float, float, float]]]:
    """(their copper, the tracks among them as (x0, y0, x1, y1, width)): the tracks and arcs of the pad's net on
    `layer` along the escape paths the mounting search finds from the pad to each plane layer of its net (each
    search cached on the board and shared with the plane model's ports)."""
    paths = []
    for plane in planes:
        found, _ = _pad_mount(board, pad, _axis_pad(pads, pad, net, ref_net), layer, plane, group_max=None)
        if found is None:
            continue
        xy = [(x * 1e-3, y * 1e-3) for x, y, _ in found.path_mm[:-1]]  # the last point is the drop to the plane
        if len(xy) >= 2 and LineString(xy).length > SNAP_M:
            paths.append(LineString(xy))
    if not paths:
        return [], []
    route = unary_union(paths)
    idx = _shapes(board)
    out, segs = [], []

    def on_route(pts, width) -> bool:
        tol = max(2 * SNAP_M, 0.1 * width)
        return all(route.distance(Point(p)) <= tol for p in pts)

    for t in idx.tracks.get((layer, pad.net), ()):
        mid = ((t.start[0] + t.end[0]) / 2, (t.start[1] + t.end[1]) / 2)
        if t.start != t.end and on_route((t.start, mid, t.end), t.width):
            out.append(LineString([t.start, t.end]).buffer(t.width / 2, quad_segs=QUAD_SEGS))
            segs.append((*t.start, *t.end, t.width))
    for a in idx.arcs.get((layer, pad.net), ()):
        if on_route((a.start, a.mid, a.end), a.width):
            out.append(LineString(arc_points(a.start, a.mid, a.end)).buffer(a.width / 2, quad_segs=QUAD_SEGS))
    return out, segs


def _post_side(pad: Pad) -> float:
    """Side of the square post on a pad, centred on it: the pad's narrower bounding-box side if the pad holds that
    square, else the square inscribed in it."""
    poly = pad_polygon(pad)
    x0, y0, x1, y1 = poly.bounds
    s = min(x1 - x0, y1 - y0)
    cx, cy = pad.center
    for side in (s, s / math.sqrt(2), s / 2):
        if poly.buffer(1e-9).covers(_square(cx, cy, side / 2)):
            return side
    return s / 2


def _in_plane(rail: list[Polygon], ref: list[Polygon]) -> tuple[int, float, float, float, float] | None:
    """(axis, start, stop, lo, hi): the axis along which the bounding boxes of the two nets' pads are apart, the
    reference and rail faces facing each other on it, and the range both boxes cover across it (the widest of x and
    y); None when no axis separates them."""
    rb, gb = unary_union(rail).bounds, unary_union(ref).bounds
    best = None
    for k in (0, 1):
        j = 1 - k
        lo, hi = max(rb[j], gb[j]), min(rb[j + 2], gb[j + 2])
        if hi - lo <= 0:
            continue
        if rb[k + 2] < gb[k]:
            start, stop = gb[k], rb[k + 2]
        elif gb[k + 2] < rb[k]:
            start, stop = gb[k + 2], rb[k]
        else:
            continue
        if best is None or hi - lo > best[4] - best[3]:
            best = (k, start, stop, lo, hi)
    return best


def _two_pad(pads: list[Pad], net: str, ref_net: str) -> bool:
    """A part with exactly two pads, one on each net: branch.py's rule for the parts with a body term."""
    return len(pads) == 2 and {q.net for q in pads} == {net, ref_net}


def _check_strap(part: str, net: str, sheet: MultiPolygon, posts: list[Polygon], min_space: float) -> None:
    """Raise FullwaveError unless `sheet`, eroded by min_space (module docstring), is one piece over all `posts`."""
    pieces = list(_polygons(sheet.buffer(-min_space, join_style="mitre")).geoms)
    held = {i for post in posts for i, g in enumerate(pieces) if g.intersection(post).area > 0}
    loose = [post for post in posts if not any(g.intersection(post).area > 0 for g in pieces)]
    if len(held) <= 1 and not loose:
        return
    if not held:
        what = f"holds none of its {len(posts)} posts"
    else:
        what = f"falls into {len(held)} pieces" if len(held) > 1 else "is one piece"
        if loose:
            what += f" that miss{'es' if len(held) == 1 else ''} {len(loose)} of its {len(posts)} posts"
    raise FullwaveError(f"{part}: its {net} strap does not tie its pads at the mesh's resolution: with every neck "
                        f"narrower than 2 x min_space = {2 * min_space * 1e6:.0f} um cut (between the holes for the "
                        f"other net's posts), it {what}; pick a region without {part} or a finer mesh (a smaller "
                        "min_space)")


def _names(names: list[str]) -> str:
    """'A', 'A and B', 'A, B and C'."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _inside(board: Board, p: Port, net: str, ref_net: str, clip: Polygon) -> bool:
    """Whether port p is wholly inside the region `clip`: its pads of the two nets on its mounting layer (those it is
    drawn with) all in it; its location (Port.xy) when it has none there."""
    polys = [pad_polygon(q) for q in board.pads if q.ref == p.ref and p.layer in q.layers and q.net in (net, ref_net)]
    return all(clip.covers(g) for g in polys) if polys else clip.covers(Point(p.xy))


def _refusal(board: Board, ports: list[Port], net: str, ref_net: str) -> str | None:
    """Why the check of rail `net` is refused (module docstring), or None when the full-wave model can draw every port:
    the ports with no pad of one of the two nets on their mounting layer ("no ground pad"), then those the 2D model
    reaches through traces or pours (connection "path"), each named once, in natural order, and that the sign-off uses
    the 2D result."""
    nets: dict[tuple[str, str], set[str]] = {}  # (ref, layer) -> the nets of its pads there
    for q in board.pads:
        for layer in q.layers:
            nets.setdefault((q.ref, layer), set()).add(q.net)
    lacking: dict[tuple[str, str], list[str]] = {}  # (what is missing, layer) -> port names
    for p in ports:
        gone = [n for n in (net, ref_net) if n not in nets.get((p.ref, p.layer), ())]
        if gone:
            what = f"no ground pad ({ref_net})" if gone == [ref_net] else f"no {' or '.join(gone)} pad"
            lacking.setdefault((what, p.layer), []).append(p.name)
    named = {name for names in lacking.values() for name in names}
    path = sorted((p.name for p in ports if p.connection == "path" and p.name not in named), key=_natural)
    why = []
    for (what, layer), names in sorted(lacking.items(), key=lambda kv: _natural(min(kv[1], key=_natural))):
        names = sorted(names, key=_natural)
        one = len(names) == 1
        why.append(f"{_names(names)} {'has' if one else 'have'} {what} on {layer}: no full-wave port for "
                   f"{'it' if one else 'them'}")
    if path:
        why.append(f"{_names(path)} {'reaches' if len(path) == 1 else 'reach'} the planes through traces or pours, "
                   "which the full-wave model does not draw")
    if not why:
        return None
    return f"no full-wave check of {net}: {'; '.join(why)}; the sign-off uses the 2D result"


def build_fw_model(board: Board, spec: RailSpec, ports: list[Port], region=None, *, preset: str = DEFAULT_PRESET,
                   min_space: float | None = None) -> FwModel:
    """The full-wave model of rail spec.net over spec.ref_net with the 2D model's `ports` (find_ports, in its order);
    `region` (x0, y0, x1, y1) in m crops the copper and the outline to that box, and ports not wholly inside it are
    left out (noted). preset: the mesh preset (presets.py) it is built for: its min_space (the mesh's line merge
    distance, build_mesh: the stacked straps are checked at that resolution; min_space given overrides it) and, on
    Standard and Fast, the copper as zero-thickness sheets (_sheets). Raises FullwaveError when a port inside the
    region cannot be drawn (no pad of one of the two nets on its mounting layer, or reached through traces or pours:
    _refusal, naming every such port), when the two nets' copper touch on a layer (a short), when a port's stacked
    strap does not tie its pads at the mesh's resolution, or when nothing is left to simulate."""
    pre = get_preset(preset)
    if min_space is None:
        min_space = pre.min_space
    net, ref_net = spec.net, spec.ref_net
    clip = box(*region) if region is not None else None
    outside = {p.name for p in ports if clip is not None and not _inside(board, p, net, ref_net, clip)}
    why = _refusal(board, [p for p in ports if p.name not in outside], net, ref_net)  # the ports the region holds
    if why:
        raise FullwaveError(why)
    st = board.stackup
    faces = _faces(st)
    notes = [(f"other nets' copper is left out: only the {net} and {ref_net} fills on every layer, their vias and "
              "plated holes, and the pads and escape tracks of the ports are simulated, as perfect conductors")]

    fills = {n: _fill(board, n) for n in (net, ref_net)}
    barrels = _barrels(board, net, ref_net)
    cu: dict[tuple[str, str], list] = {}
    for n, other in ((net, ref_net), (ref_net, net)):
        for layer, g in fills[n].items():
            li = st.index(layer)
            holes = [_square(x, y, antipad_half(via_side(r))) for vn, x, y, r, lo, hi in barrels
                     if vn == other and lo <= li <= hi]
            cu.setdefault((layer, n), []).append(g.difference(unary_union(holes)) if holes else g)

    cavities = find_cavities(board, net, ref_net)[0]
    plates = {net: sorted({c.rail_layer for c in cavities}) or sorted(fills[net]),
              ref_net: sorted({c.ref_layer for c in cavities}) or sorted(fills[ref_net])}
    port_pads: dict[str, tuple[list[Pad], list[Pad], bool]] = {}
    floating: set[str] = set()
    escapes: dict[tuple[str, float, float, float, float, float], None] = {}  # in the order found, once each
    for p in ports:
        pads = [q for q in board.pads if q.ref == p.ref]
        mine = [q for q in pads if p.layer in q.layers and q.net in (net, ref_net)]
        rail, ref = [q for q in mine if q.net == net], [q for q in mine if q.net == ref_net]  # both, inside: _refusal
        port_pads[p.name] = (rail, ref, _two_pad(pads, net, ref_net))
        off = [] if p.name in outside else [
            n for n, side in ((net, rail), (ref_net, ref))
            if not _reaches_plate(board, pads, side, p.layer, plates[n], net, ref_net)]
        if off:
            floating.add(p.name)
            notes.append(f"{p.name}: its " + " and ".join(f"{n} pads reach no {n} plate ({', '.join(plates[n])})"
                                                          for n in off)
                         + " through a via within 10 mm (the 2D model's mounting search): an open port, a singular "
                         "column of V I^-1; left out of the full-wave ports, its pads kept as copper (the 2D model "
                         "leaves it out too: no copper of it reaches a plate)")
        for q in mine:
            planes = [layer for layer in fills[q.net] if layer != p.layer]
            polys, segs = _escapes(board, pads, q, p.layer, planes, net, ref_net)
            cu.setdefault((p.layer, q.net), []).extend([pad_polygon(q), *polys])
            escapes.update({(p.layer, *seg): None for seg in segs
                            if clip is None or clip.intersects(LineString([seg[:2], seg[2:4]]))})

    layer_cu: dict[tuple[str, str], MultiPolygon] = {}
    metals = []
    for c in st.copper:
        for n in (net, ref_net):
            g = unary_union(cu.get((c.name, n), []))
            layer_cu[(c.name, n)] = _multi(g.intersection(clip) if clip is not None else g)
        rail_g, ref_g = layer_cu[(c.name, net)], layer_cu[(c.name, ref_net)]
        if not rail_g.is_empty and not ref_g.is_empty and rail_g.distance(ref_g) < _SHORT_M:
            at = rail_g.buffer(_SHORT_M).intersection(ref_g.buffer(_SHORT_M)).representative_point()
            raise FullwaveError(f"{net} and {ref_net} copper touch on {c.name} at ({at.x * 1e3:.3f}, "
                                f"{at.y * 1e3:.3f}) mm: a short in the full-wave model")
        g = _multi(unary_union([rail_g, ref_g]))
        if not g.is_empty:
            metals.append((c.name, g, *faces[c.name]))
    if not metals:
        where = "in the region" if clip is not None else "on the board"
        raise FullwaveError(f"no {net} or {ref_net} copper {where}: nothing to simulate")

    vias, via_nets = [], []
    squares: dict[str, list[tuple[Polygon, int, int]]] = {net: [], ref_net: []}
    for vn, x, y, r, lo, hi in barrels:
        if clip is not None and not clip.covers(Point(x, y)):
            continue
        s = via_side(r)
        vias.append((x, y, s, faces[st.copper[hi].name][0], faces[st.copper[lo].name][1]))
        via_nets.append(0 if vn == net else 1)
        squares[vn].append((_square(x, y, s / 2), lo, hi))

    if len(board.outline) >= 3:
        outline = Polygon(board.outline).buffer(0)
    else:
        outline = box(*unary_union([g for _, g, _, _ in metals]).bounds)
    outline = _multi(outline.intersection(clip) if clip is not None else outline)

    fw_ports, straps, strap_l = [], [], {}
    n_layers = len(st.copper)
    for p in ports:
        if p.name in floating:
            continue
        rail, ref, two_pad = port_pads[p.name]
        rail_polys, ref_polys = [pad_polygon(q) for q in rail], [pad_polygon(q) for q in ref]
        if p.name in outside:
            notes.append(f"{p.name} is not wholly inside the region: no full-wave port for it")
            continue
        li = st.index(p.layer)
        u = -1.0 if li == n_layers - 1 else 1.0  # outward from the mounting face: down from the bottom layer
        z_s = faces[p.layer][0] if u < 0 else faces[p.layer][1]
        sep = _in_plane(rail_polys, ref_polys) if two_pad else None
        if sep is not None and _plane_clear(sep, rail_polys, ref_polys, layer_cu, squares, p.layer, li, net, ref_net):
            k, start, stop, lo, hi = sep
            a, b = [0.0, 0.0, z_s], [0.0, 0.0, z_s]
            a[k], b[k], a[1 - k], b[1 - k] = start, stop, lo, hi
            fw_ports.append((p.name, (a[0], a[1], a[2], b[0], b[1], b[2]), k))
            straps.append((f"{p.name}.rail", MultiPolygon([box(*unary_union(rail_polys).bounds)]), z_s))
            straps.append((f"{p.name}.ref", MultiPolygon([box(*unary_union(ref_polys).bounds)]), z_s))
            continue
        g = STRAP_GAP_M
        z_r, z_g = z_s + u * g, z_s + 2 * u * g
        posts = []
        for q, z in [*((q, z_r) for q in rail), *((q, z_g) for q in ref)]:
            s = _post_side(q)
            posts.append((q, s, _square(q.center[0], q.center[1], s / 2)))
            vias.append((q.center[0], q.center[1], s, min(z_s, z), max(z_s, z)))
            via_nets.append(0 if q.net == net else 1)
        foot = box(*unary_union([sq for _, _, sq in posts]).bounds)
        holes = unary_union([_square(q.center[0], q.center[1], s / 2 + STRAP_HOLE_M) for q, s, _ in posts
                             if q.net == ref_net])
        rail_sheet, ref_sheet = _multi(foot.difference(holes)), MultiPolygon([foot])
        for sheet, n in ((rail_sheet, net), (ref_sheet, ref_net)):
            _check_strap(p.name, n, sheet, [sq for q, _, sq in posts if q.net == n], min_space)
        straps.append((f"{p.name}.rail", rail_sheet, z_r))
        straps.append((f"{p.name}.ref", ref_sheet, z_g))

        def to_ref(q: Pad, ref: list[Pad] = ref) -> float:
            return min(math.hypot(r.center[0] - q.center[0], r.center[1] - q.center[1]) for r in ref)

        q0, s0, _ = min((qs for qs in posts if qs[0].net == net),
                        key=lambda qs: (round(to_ref(qs[0]), 9),
                                        round(math.hypot(qs[0].center[0] - p.xy[0], qs[0].center[1] - p.xy[1]), 9),
                                        qs[0].center[0], qs[0].center[1]))
        cx, cy = q0.center
        fw_ports.append((p.name, (cx - s0 / 2, cy - s0 / 2, z_g, cx + s0 / 2, cy + s0 / 2, z_r), 2))
        e = min(_square(cx, cy, s0 / 2).distance(sq) for q, _, sq in posts if q.net == ref_net)
        x0, y0, x1, y1 = foot.bounds
        w = min(x1 - x0, y1 - y0)
        strap_l[p.name] = MU0 * 2 * g * e / w
        why = ("a multi-pin part" if not two_pad else "a two-pad part whose pad-plane straps would touch other copper")
        notes.append(f"{p.name}: {why} ({len(rail)} {net}, {len(ref)} {ref_net} pads), tied by stacked straps on "
                     f"posts on its pads (its escapes kept), the {net} sheet {g * 1e6:.0f} um and the {ref_net} sheet "
                     f"{2 * g * 1e6:.0f} um off them, with the port between the sheets above pad {q0.number}; the "
                     f"straps add a residual loop the 2D model has not (from the pads up to the {ref_net} sheet, "
                     f"mu0 x {2 * g * 1e6:.0f} um = {MU0 * 2 * g * 1e12:.0f} pH per square, "
                     f"{e * 1e3:.2f} mm from its post to the nearest {ref_net} post across {w * 1e3:.2f} mm: roughly "
                     f"{strap_l[p.name] * 1e12:.0f} pH) and some plate capacitance")

    dielectrics = [(faces[st.copper[k + 1].name][1], faces[st.copper[k].name][0], d.eps_r, d.loss_tangent)
                   for k, d in enumerate(st.dielectrics)]
    spans = sorted({(faces[c.lower][1], faces[c.upper][0]) for c in cavities})
    dielectrics, filled = _fill_pairs(dielectrics, spans)
    by_face = {faces[c.name]: c.name for c in st.copper}
    for z0, z1, e, t in filled:
        notes.append(f"{by_face.get((z0, z1), 'a copper layer')} lies inside a {net}/{ref_net} plane pair: its "
                     f"{(z1 - z0) * 1e6:.0f} um are filled with the pair's dielectric as the 2D cavity has it (eps_r "
                     f"{e:.4g}, the series average of the pair's dielectrics; tan_d {t:.4g}, thickness-weighted), so "
                     "the pair keeps the 2D model's d and capacitance on every mesh preset")
    nets = FwNets((net, ref_net), {layer: (layer_cu[(layer, net)], layer_cu[(layer, ref_net)])
                                   for layer, _, _, _ in metals}, tuple(via_nets))
    m = FwModel(metals, vias, dielectrics, fw_ports, straps, tuple(region) if region is not None else None, notes,
                outline, strap_l, min_space, spans, pre.name, nets, list(escapes))
    return _sheets(m) if pre.sheets else m


def apply_preset(m: FwModel, preset: str) -> FwModel:
    """A model built by hand (validation case 6: plates, dielectrics and ports, no straps) for `preset`: its name, its
    min_space and, with sheets, the copper as zero-thickness sheets (_sheets); `m` itself for its own preset. A model
    with straps is refused (they are checked at min_space: build it with build_fw_model(..., preset=...)), and so is
    one of another coarse preset."""
    p = get_preset(preset)
    if p.name == m.preset:
        return m
    if m.preset != DEFAULT_PRESET or m.straps:
        raise FullwaveError(f"cannot re-preset a {m.preset} model with {len(m.straps)} straps to {p.name}: build it "
                            f"with build_fw_model(..., preset={p.name!r})")
    dielectrics, _ = _fill_pairs(m.dielectrics, m.cavities)
    out = replace(m, notes=list(m.notes), strap_l=dict(m.strap_l), preset=p.name, min_space=p.min_space,
                  dielectrics=dielectrics)
    return _sheets(out) if p.sheets else out


def _fill_pairs(dielectrics: list[tuple[float, float, float, float]], spans: list[tuple[float, float]]
                ) -> tuple[list[tuple[float, float, float, float]], list[tuple[float, float, float, float]]]:
    """(the dielectrics with every gap inside a cavity span filled, the fillers): a copper layer inside a plane pair
    (a signal layer between the two planes) leaves a gap of its thickness between the pair's dielectrics, which the
    2D model counts in the pair's d (Stackup.z_between) at the pair's own eps_r and tan_d (find_cavities: the series
    average of the dielectrics between, their thickness-weighted tan_d). Each gap gets a dielectric of that eps_r and
    tan_d, so the pair's span is the 2D model's d and its capacitance and loss the 2D model's (the series of the
    slabs: d / (sum t / eps + t_gap / eps_pair) = eps_pair / d exactly). The fillers come after the stack's
    dielectrics (a model without such a gap keeps its list, and its cache key, as it was); _sheets then keeps the
    pair whole on Standard and Fast."""
    out, filled = list(dielectrics), []
    for lo, hi in spans:
        inside = sorted(d for d in dielectrics if d[1] > d[0] and d[0] >= lo - _SHORT_M and d[1] <= hi + _SHORT_M)
        t_d = sum(z1 - z0 for z0, z1, _, _ in inside)
        if not inside or t_d <= 0:
            continue
        eps = t_d / sum((z1 - z0) / e for z0, z1, e, _ in inside)
        tan = sum((z1 - z0) * t for z0, z1, _, t in inside) / t_d
        at = lo
        for z0, z1, _, _ in [*inside, (hi, hi, 0.0, 0.0)]:
            if z0 > at + _SHORT_M:
                filled.append((at, z0, eps, tan))
            at = max(at, z1)
    return out + filled, filled


def _copper_spans(m: FwModel) -> list[tuple[float, float]]:
    """The z spans of the stack's copper layers: the stack (its dielectrics and metals, down and up to the ends of the
    barrels through it) less its dielectrics, merged and sorted."""
    diel = sorted((z0, z1) for z0, z1, _, _ in m.dielectrics if z1 > z0)
    zs = [z for d in diel for z in d] + [z for _, _, z0, z1 in m.metals for z in (z0, z1)]
    if not zs:
        return []
    lo, hi = min(zs), max(zs)
    for _, _, _, z0, z1 in m.vias:  # a barrel through the stack ends on the outer copper's outer face
        if min(z1, hi) - max(z0, lo) > _SHORT_M:
            lo, hi = min(lo, z0), max(hi, z1)
    spans, at = [], lo
    for z0, z1 in diel:
        if z0 > at + _SHORT_M:
            spans.append((at, z0))
        at = max(at, z1)
    if hi > at + _SHORT_M:
        spans.append((at, hi))
    return spans


def _sheets(m: FwModel) -> FwModel:
    """The model with its copper as zero-thickness sheets (Standard and Fast, presets.py). Every inner copper layer's
    thickness, and an outer layer's that bounds a cavity, is taken out of the stack (z' = z less that copper below z):
    the layer becomes a sheet at its bottom face's new z, the dielectrics abut and each keeps its own thickness. A
    copper layer inside a plane pair is no gap to take out: _fill_pairs (build_fw_model, apply_preset) has filled its
    thickness with the pair's dielectric, so it stays (taking it out thinned a 235 um pair to 200 um, C +17.5 %, Task
    20a's review), and its metal goes on the face that bounds a cavity: its top face when a cavity's span starts
    there (it is that cavity's lower plate), else its bottom face; when both faces bound one (the inner layer of a
    doubled plane: the plate of the adjacent cavity above and of the spanning one below) it stays solid, its
    thickness being in the stack anyway (the filler's faces are mesh lines already). So every cavity keeps the 2D
    model's d exactly, metal to metal (at its bottom face, a doubled plane's In1/In2 cavity grew from 100 to 135 um,
    C -26 %, Task 20a re-review 1). An outer layer that bounds no cavity (the
    pads over the outer dielectric) keeps its height: its sheet sits at its outer face and its thickness is added to
    the dielectric next to it, so a pad's loop to the nearest plane keeps its height (taking it out shortened that
    loop by 26 % on case 7's L and read the first peak 5.6 % high, Task 20a). The vias run sheet to sheet, and what
    is above the stack (stacked straps, their posts and ports) keeps its height over the top copper. The time step is
    then set by the dielectrics' cells, not by a 17 um copper layer (presets.py). Noted."""
    spans = _copper_spans(m)
    if not spans:
        return m
    diel = sorted((z0, z1) for z0, z1, _, _ in m.dielectrics if z1 > z0)
    lo, hi = (diel[0][0], diel[-1][1]) if diel else (math.inf, -math.inf)
    removed, bot, top = [], None, None
    for a, b in spans:
        if b <= lo + _SHORT_M and not any(abs(c0 - b) <= _SHORT_M for c0, _ in m.cavities):
            bot = (a, b)
        elif a >= hi - _SHORT_M and not any(abs(c1 - a) <= _SHORT_M for _, c1 in m.cavities):
            top = (a, b)
        else:
            removed.append((a, b))

    def z_(z: float) -> float:
        return z - sum(max(0.0, min(z, b) - a) for a, b in removed)

    def sheet(z0: float, z1: float) -> tuple[float, float]:
        on_top = top is not None and z0 >= top[0] - _SHORT_M and z1 <= top[1] + _SHORT_M
        if on_top or any(a - _SHORT_M <= z0 and z1 <= b + _SHORT_M for a, b in (*removed, *filter(None, [bot]))):
            return (z_(z1),) * 2 if on_top else (z_(z0),) * 2
        up = any(abs(c0 - z1) <= _SHORT_M for c0, _ in m.cavities)  # filled (_fill_pairs): a plate of the cavity above
        down = any(abs(c1 - z0) <= _SHORT_M for _, c1 in m.cavities)  # ... of the cavity below
        if up and down:
            return z_(z0), z_(z1)
        return (z_(z1),) * 2 if up else (z_(z0),) * 2

    def dielectric(z0: float, z1: float, e: float, t: float) -> tuple[float, float, float, float]:
        if bot is not None and abs(z0 - bot[1]) <= _SHORT_M:
            z0 = bot[0]
        if top is not None and abs(z1 - top[0]) <= _SHORT_M:
            z1 = top[1]
        return (z_(z0), z_(z1), e, t)

    kept = [f"{name} {(ab[1] - ab[0]) * 1e6:.0f} um" for name, ab in (("bottom", bot), ("top", top)) if ab]
    notes = [*m.notes, (f"copper as zero-thickness sheets ({m.preset} mesh preset): the thickness of "
                        f"{len(removed)} copper layer(s) ({', '.join(f'{(b - a) * 1e6:.0f}' for a, b in removed)} um)"
                        " is taken out of the stack, so every dielectric keeps its own thickness and every cavity "
                        "the 2D model's d"
                        + (f"; the outer layer(s) bounding no cavity ({', '.join(kept)}) keep their height, their "
                           "sheet at the outer face and their thickness added to the dielectric next to it"
                           if kept else "") + " (spec §6.7)")]
    return replace(m, metals=[(layer, g, *sheet(z0, z1)) for layer, g, z0, z1 in m.metals],
                   vias=[(x, y, s, z_(z0), z_(z1)) for x, y, s, z0, z1 in m.vias],
                   dielectrics=[dielectric(*d) for d in m.dielectrics],
                   ports=[(n, (b[0], b[1], z_(b[2]), b[3], b[4], z_(b[5])), ax) for n, b, ax in m.ports],
                   straps=[(n, g, z_(z)) for n, g, z in m.straps], notes=notes, strap_l=dict(m.strap_l),
                   cavities=[(z_(a), z_(b)) for a, b in m.cavities])


def _reaches_plate(board: Board, pads: list[Pad], side: list[Pad], layer: str, plates: list[str], net: str,
                   ref_net: str) -> bool:
    """Whether any of a port's pads in `side` (one net's) reaches a plate of its net on one of `plates`: a via the
    mounting search finds from it to that layer within 10 mm, or the pad on a fill of its net there (the search the
    2D ports use, mounting._pad_mount, cached on the board)."""
    return any(_pad_mount(board, q, _axis_pad(pads, q, net, ref_net), layer, plate, group_max=None)[0] is not None
               for q in side for plate in plates)


def _plane_clear(sep, rail_polys, ref_polys, layer_cu, squares, layer, li, net, ref_net) -> bool:
    """True if the pad-plane straps and port of `sep` (_in_plane) touch no copper of the other net on the mounting
    layer (nor a via of it reaching that layer), and the port's gap holds no copper at all."""
    k, start, stop, lo, hi = sep
    rail_box, ref_box = box(*unary_union(rail_polys).bounds), box(*unary_union(ref_polys).bounds)
    a, b = [0.0, 0.0], [0.0, 0.0]
    a[k], b[k], a[1 - k], b[1 - k] = min(start, stop), max(start, stop), lo, hi
    gap = box(a[0], a[1], b[0], b[1])
    inner = gap.buffer(-_SHORT_M, join_style="mitre")

    def other_copper(n):
        parts = [layer_cu[(layer, n)], *(sq for sq, top, bottom in squares[n] if top <= li <= bottom)]
        return unary_union(parts)

    rail_cu, ref_cu = other_copper(net), other_copper(ref_net)
    if rail_box.distance(ref_cu) < _SHORT_M or ref_box.distance(rail_cu) < _SHORT_M:
        return False
    return inner.is_empty or not (inner.intersects(rail_cu) or inner.intersects(ref_cu))
