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
- in the pad plane when one axis separates the two nets' pads (a two-pad part, a part with its rail pins on one side):
  the straps are the bounding boxes of each net's pads on their outer face, and the port spans the gap between them
  along that axis, where the part's body is;
- otherwise (the nets' pads interleave, e.g. a BGA): the rail strap is a sheet STRAP_GAP_M off the pads with a hole
  STRAP_HOLE_M around each reference pad, the reference strap a sheet 2 STRAP_GAP_M off, both over the footprint, each
  tied to its pads by square posts (in `vias`); the port is between the sheets (along z) above a rail post. The
  straps add their own small loop and plate capacitance (noted).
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
from ...constants import PLATING_DEFAULT_M
from ...geometry import QUAD_SEGS, _shapes, pad_polygon
from ...model import Board, Pad, Stackup
from ...project import RailSpec
from ..mounting import SNAP_M, _pad_mount
from ..plane.cavities import _fill, _polygons
from ..plane.ports import ANTIPAD_FALLBACK_M, Port, _axis_pad
from . import FullwaveError

STRAP_GAP_M = 50e-6  # interleaved pads: the rail strap this far off the pads, the reference strap twice as far
STRAP_HOLE_M = 0.1e-3  # interleaved pads: clearance between a reference post and the rail strap around it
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


def build_fw_model(board: Board, spec: RailSpec, ports: list[Port], region=None) -> FwModel:
    """The full-wave model of rail spec.net over spec.ref_net with the 2D model's `ports` (find_ports, in its order);
    `region` (x0, y0, x1, y1) in m crops the copper and the outline to that box, and ports not wholly inside it are
    left out (noted). Raises FullwaveError when a port has no pads of both nets on its mounting layer, when the two
    nets' copper touch on a layer (a short), or when nothing is left to simulate."""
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

    port_pads: dict[str, tuple[list[Pad], list[Pad]]] = {}
    for p in ports:
        pads = [q for q in board.pads if q.ref == p.ref]
        mine = [q for q in pads if p.layer in q.layers and q.net in (net, ref_net)]
        rail, ref = [q for q in mine if q.net == net], [q for q in mine if q.net == ref_net]
        if not rail or not ref:
            raise FullwaveError(f"{p.name} has no {net} and {ref_net} pads on {p.layer}: no full-wave port for it")
        port_pads[p.name] = (rail, ref)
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

    fw_ports, straps = [], []
    n_layers = len(st.copper)
    for p in ports:
        rail, ref = port_pads[p.name]
        rail_polys, ref_polys = [pad_polygon(q) for q in rail], [pad_polygon(q) for q in ref]
        if clip is not None and not all(clip.covers(g) for g in (*rail_polys, *ref_polys)):
            notes.append(f"{p.name} is not wholly inside the region: no full-wave port for it")
            continue
        li = st.index(p.layer)
        u = -1.0 if li == n_layers - 1 else 1.0  # outward from the mounting face: down from the bottom layer
        z_s = faces[p.layer][0] if u < 0 else faces[p.layer][1]
        sep = _in_plane(rail_polys, ref_polys)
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
            posts.append((q, s))
            vias.append((q.center[0], q.center[1], s, min(z_s, z), max(z_s, z)))
        foot = box(*unary_union([_square(q.center[0], q.center[1], s / 2) for q, s in posts]).bounds)
        holes = unary_union([_square(q.center[0], q.center[1], s / 2 + STRAP_HOLE_M) for q, s in posts
                             if q.net == ref_net])
        straps.append((f"{p.name}.rail", _multi(foot.difference(holes)), z_r))
        straps.append((f"{p.name}.ref", MultiPolygon([foot]), z_g))
        q0, s0 = min(((q, s) for q, s in posts if q.net == net),
                     key=lambda qs: (math.hypot(qs[0].center[0] - p.xy[0], qs[0].center[1] - p.xy[1]),
                                     qs[0].center[0], qs[0].center[1]))
        cx, cy = q0.center
        fw_ports.append((p.name, (cx - s0 / 2, cy - s0 / 2, z_g, cx + s0 / 2, cy + s0 / 2, z_r), 2))
        notes.append(f"{p.name}: its {net} and {ref_net} pads interleave, so they are tied by straps "
                     f"{g * 1e6:.0f} and {2 * g * 1e6:.0f} um off the pads with the port between them; the straps add "
                     "a small loop and plate capacitance of their own")

    dielectrics = [(faces[st.copper[k + 1].name][1], faces[st.copper[k].name][0], d.eps_r, d.loss_tangent)
                   for k, d in enumerate(st.dielectrics)]
    return FwModel(metals, vias, dielectrics, fw_ports, straps, tuple(region) if region is not None else None, notes,
                   outline)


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
