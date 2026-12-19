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
  (build_mesh meshes at it). The sheets add a residual loop of their own, about mu0 STRAP_GAP_M per square between
  the port and the nearest reference post: FwModel.strap_l[port] = mu0 STRAP_GAP_M d / w (d that distance, w the
  footprint's narrower side), noted per part with the sheets' plate capacitance (FwModel.notes); the comparison with
  the 2D model adds it to the 2D port (it is the full-wave port's, not the board's).
A port whose rail pads, or whose reference pads, reach no plate of their net (no via from them to a cavity plate
layer within 10 mm and no fill under them there: the mounting search of the 2D ports; the demo's U5, whose GND pad
reaches nothing) would be an open port, a singular column of V I^-1: it is left out of the full-wave ports, noted, and
its pads stay as copper. The 2D model keeps it with its flat mounting L (branch.py's fallback); the comparison runs on
the ports both models have (compare.py).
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
from dataclasses import dataclass, field

from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
from shapely.ops import unary_union

from ...arcs import arc_points
from ...constants import MU0, PLATING_DEFAULT_M
from ...geometry import QUAD_SEGS, _shapes, pad_polygon
from ...model import Board, Pad, Stackup
from ...project import RailSpec
from ..mounting import SNAP_M, _pad_mount
from ..plane.cavities import _fill, _polygons, find_cavities
from ..plane.ports import ANTIPAD_FALLBACK_M, Port, _axis_pad
from . import FullwaveError

STRAP_GAP_M = 50e-6  # stacked straps: the rail strap this far off the pads, the reference strap twice as far
STRAP_HOLE_M = 0.1e-3  # stacked straps: clearance between a reference post and the rail strap around it
MIN_SPACE_M = 20e-6  # the mesh's default min_space (mesh.build_mesh): lines closer than this are merged
_SHORT_M = 1e-9  # rail and reference copper closer than this on one layer: a short in the full-wave model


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
             ) -> list:
    """The tracks and arcs of the pad's net on `layer` along the escape paths the mounting search finds from the pad
    to each plane layer of its net (each search cached on the board and shared with the plane model's ports)."""
    paths = []
    for plane in planes:
        found, _ = _pad_mount(board, pad, _axis_pad(pads, pad, net, ref_net), layer, plane, group_max=None)
        if found is None:
            continue
        xy = [(x * 1e-3, y * 1e-3) for x, y, _ in found.path_mm[:-1]]  # the last point is the drop to the plane
        if len(xy) >= 2 and LineString(xy).length > SNAP_M:
            paths.append(LineString(xy))
    if not paths:
        return []
    route = unary_union(paths)
    idx = _shapes(board)
    out = []

    def on_route(pts, width) -> bool:
        tol = max(2 * SNAP_M, 0.1 * width)
        return all(route.distance(Point(p)) <= tol for p in pts)

    for t in idx.tracks.get((layer, pad.net), ()):
        mid = ((t.start[0] + t.end[0]) / 2, (t.start[1] + t.end[1]) / 2)
        if t.start != t.end and on_route((t.start, mid, t.end), t.width):
            out.append(LineString([t.start, t.end]).buffer(t.width / 2, quad_segs=QUAD_SEGS))
    for a in idx.arcs.get((layer, pad.net), ()):
        if on_route((a.start, a.mid, a.end), a.width):
            out.append(LineString(arc_points(a.start, a.mid, a.end)).buffer(a.width / 2, quad_segs=QUAD_SEGS))
    return out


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


def build_fw_model(board: Board, spec: RailSpec, ports: list[Port], region=None, *, min_space: float = MIN_SPACE_M
                   ) -> FwModel:
    """The full-wave model of rail spec.net over spec.ref_net with the 2D model's `ports` (find_ports, in its order);
    `region` (x0, y0, x1, y1) in m crops the copper and the outline to that box, and ports not wholly inside it are
    left out (noted). min_space is the mesh's (build_mesh): the stacked straps are checked at that resolution. Raises
    FullwaveError when a port has no pads of both nets on its mounting layer, when the two nets' copper touch on a
    layer (a short), when a port's stacked strap does not tie its pads at the mesh's resolution, or when nothing is
    left to simulate."""
    net, ref_net = spec.net, spec.ref_net
    st = board.stackup
    faces = _faces(st)
    clip = box(*region) if region is not None else None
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
    for p in ports:
        pads = [q for q in board.pads if q.ref == p.ref]
        mine = [q for q in pads if p.layer in q.layers and q.net in (net, ref_net)]
        rail, ref = [q for q in mine if q.net == net], [q for q in mine if q.net == ref_net]
        if not rail or not ref:
            raise FullwaveError(f"{p.name} has no {net} and {ref_net} pads on {p.layer}: no full-wave port for it")
        port_pads[p.name] = (rail, ref, _two_pad(pads, net, ref_net))
        off = [n for n, side in ((net, rail), (ref_net, ref)) if not _reaches_plate(board, pads, side, p.layer,
                                                                                  plates[n], net, ref_net)]
        if off:
            floating.add(p.name)
            notes.append(f"{p.name}: its " + " and ".join(f"{n} pads reach no {n} plate ({', '.join(plates[n])})"
                                                          for n in off)
                         + " through a via within 10 mm (the 2D model's mounting search): an open port, a singular "
                         "column of V I^-1; left out of the full-wave ports, its pads kept as copper (the 2D model "
                         "keeps it, with its flat mounting L)")
        for q in mine:
            planes = [layer for layer in fills[q.net] if layer != p.layer]
            cu.setdefault((p.layer, q.net), []).extend([pad_polygon(q), *_escapes(board, pads, q, p.layer, planes,
                                                                                    net, ref_net)])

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

    vias = []
    squares: dict[str, list[tuple[Polygon, int, int]]] = {net: [], ref_net: []}
    for vn, x, y, r, lo, hi in barrels:
        if clip is not None and not clip.covers(Point(x, y)):
            continue
        s = via_side(r)
        vias.append((x, y, s, faces[st.copper[hi].name][0], faces[st.copper[lo].name][1]))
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
        if clip is not None and not all(clip.covers(g) for g in (*rail_polys, *ref_polys)):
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
        d = to_ref(q0)
        x0, y0, x1, y1 = foot.bounds
        w = min(x1 - x0, y1 - y0)
        strap_l[p.name] = MU0 * g * d / w
        why = ("a multi-pin part" if not two_pad else "a two-pad part whose pad-plane straps would touch other copper")
        notes.append(f"{p.name}: {why} ({len(rail)} {net}, {len(ref)} {ref_net} pads), tied by stacked straps on "
                     f"posts on its pads (its escapes kept), the {net} sheet {g * 1e6:.0f} um and the {ref_net} sheet "
                     f"{2 * g * 1e6:.0f} um off them, with the port between the sheets above pad {q0.number}; the "
                     f"sheets add a residual loop the 2D model has not (mu0 x {g * 1e6:.0f} um = "
                     f"{MU0 * g * 1e12:.0f} pH per square, {d * 1e3:.2f} mm to the nearest {ref_net} post across "
                     f"{w * 1e3:.2f} mm: roughly {strap_l[p.name] * 1e12:.0f} pH) and some plate capacitance")

    dielectrics = [(faces[st.copper[k + 1].name][1], faces[st.copper[k].name][0], d.eps_r, d.loss_tangent)
                   for k, d in enumerate(st.dielectrics)]
    spans = sorted({(faces[c.lower][1], faces[c.upper][0]) for c in cavities})
    return FwModel(metals, vias, dielectrics, fw_ports, straps, tuple(region) if region is not None else None, notes,
                   outline, strap_l, min_space, spans)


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
