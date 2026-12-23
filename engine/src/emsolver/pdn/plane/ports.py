"""Ports of the plane model, and the vias that tie them and the stitching vias to the cavities (spec §4.2, §4.3).

Ports (§4.2): one per decap part (decap_refs order), one per load (spec.sinks, the sign-off port spec.port_ref
first), one for the VRM (spec.source_ref); each at the centroid of the part's rail pads, on its mounting layer. A ref
not on the board is noted and gets no port.

Plates and attachment (§4.2). The plates are the rail fill on each cavity's rail layer and the reference fill on its
reference layer.
- Connected: a via or plated hole is connected to a plate where the fill of its net on that layer reaches its pad
  (solid, or thermal spokes).
- The cavity is there: its copper comes within the via's pad radius + ANTIPAD_REACH_M of the via centre (the via sits
  in its antipad in the other plate, or in a notch where that antipad meets the plate edge). A part over no overlap
  of the two planes attaches nowhere (noted); it is not moved to the nearest island.

Port nodes: a port's current enters the planes in the first cavity it crosses, and only there.
- A port's vias are the ones the mounting search finds from its pads (mounting._pad_mount: per pad the nearest via or
  plated hole reaching the plate and every one within one diameter of it; the legacy mounting model's cap of 4 is
  lifted, so each via of a via-in-pad field is its own node).
- A port via has a node in cavity c where it crosses c from the port's mounting layer to c's far plate, is connected
  to that far plate (so the far plate is of the via's own net), the cavity is there, and no plate of its net from the
  mounting layer (included) up to c's far plate is connected to it: c's far plate is the first plate of its net it
  reaches. A rail via on a top-mounted part enters where the rail plate is the far plate, a reference via where the
  reference plate is. A through via that stops on the near plate and passes the far plate (the other net, through an
  antipad) has no node there.
- Below its first connected plate a port via joins plates of its net: a stitch (next), not part of the port. With GND
  In1, VDD In2, GND In3 a top decap's only node is its VDD via in In1/In2; its GND via, connected to In1 and In3, is
  a stitch over both cavities.

Pads on a plate (rule A of the 2026-12-21 design addendum on copper-path ports; rulings R2.1-R2.4). A port whose
vias give it no node and whose part has no pad on ref_net (a regulator's 0R link, its rail pad soldered onto an
outer-layer rail pour: Kria's R161, R162, R156) enters the planes at its pads:
- Each pad of `net` on the mounting layer whose copper (geometry.pad_polygon) comes within PAD_ON_PLATE_TOL_M of a
  cavity's poly, the cavity's rail layer being the mounting layer (the pad lies on that cavity's rail plate), is a
  node of that cavity: key "P<ref>.<pad number>", ViaNode.pad True (is_pad_node), at the pad's centre, sign +1 as
  every port node (R2.4).
- Its radius is the pad's equivalent radius for a uniform current, PAD_R_FACTOR (w + h) for the w x h pad
  (Pad.size, whatever its shape; ruling R2.1): the geometric mean distance of a uniformly loaded rectangle (0.447 a
  for an a x a square; Rosa's closed form within 0.1 % up to 10:1), the port model of pdn/cavity.py, so the column's
  near-field self term is that pad's (validation case 1 with 2 x 2 mm pad ports, validation/test_plane_rect.py: the
  self |Z| within 0.12 %, where min(w, h) / 2 gave -2.2 %).
- Port.plate_l is 0 (no barrel through a near plate), Port.connection is "on_plate", and there is no note. Its branch
  is zero (branch.py); its near field is a pad's, not a barrel's (nearfield.py, R2.2, R2.3), and it does not set the
  mesh's floor (mesh.py, R2.2).
A part with a pad on ref_net (a decap) keeps the handling above, and its note, whatever its rail pad lies on.

Stitches: any via or plated hole of the rail or the reference net, a port's included, connected to two or more plates
of its net. Its current comes from its outermost connected plates, so it is attached to each cavity between them
whose plate of its own net it is connected to and that is there; with two or more such cavities it is a Stitch (a GND
via joining GND In1 and GND In3 through the VDD In2 plate couples the two cavities of In2). A port via's node lies on
the mounting side of its first connected plate and its stitch cavities lie beyond it, so one via never has a port
node and a stitch node in the same cavity: (key, cavity) names one node.

Sign is physical. The cavity voltage is V = V(rail plate) - V(reference plate). ViaNode.sign is +1 when +1 A into
the via's port (for a stitch: +1 A flowing along it from its first node, stackup order, to its last) crosses that
cavity from the reference-plate side toward the rail-plate side, -1 otherwise. Every port via is +1 (top or bottom
mounted). A stitch node is +1 where the reference plate is above the rail plate in the stackup, -1 where below, so
a GND stitch In1 -> In3 through a VDD In2 plate gets (+1, -1). `sign` is the incidence sign directly.

Stitch.plate_l (§4.3): the series element between two consecutive cavities of a stitch is the barrel through the
plate thickness, mu0 t / (2 pi) ln(r_antipad / r), t the plate thickness, r the barrel radius, r_antipad the distance
from the via centre to that plate's fill (the antipad around the via), r + ANTIPAD_FALLBACK_M where the fill reaches
the barrel. Between two cavities that share no plate it is the sum over both inner plates (the barrel through the
dielectric between them is in neither cavity, not modelled).

Stitch.run: the via is tied to each plate of its own net it is connected to, so its current I_k changes between
those plates and KVL holds between consecutive ones only. The via segment between its k-th and (k+1)-th connected
plates of its own net (from the top: run 0 lies below its topmost connected plate) is run k; Stitch.run gives each
node's run (non-decreasing in stackup order: a run's nodes are consecutive). With s_k the signs of run k's nodes and
V their cavity voltages, s_k^T V = -j w L_k I_k, L_k the sum of the plate_l entries between consecutive nodes of run
k (plates the via passes unconnected). A plate_l entry between nodes of two runs (the segment through the connected
plate between them) is in series with nothing and is not in any L_k. A GND via connected to In1, In3 and B.Cu with
VDD on In2 and In4 has runs (0, 0, 1, 1): In1 -> In3 over In1/In2 and In2/In3 with In2's segment, In3 -> B.Cu over
In3/In4 and In4/B.Cu with In4's; it ties the GND plates and never VDD In2 to VDD In4. A run with one node (its other
cavity not there) relates no two cavity voltages and couples nothing (mesh.build_system).

Port.plate_l (§4.3): per port node, the same term for its barrel through the near plate of its cavity (the plate on
the mounting side, which the via passes in its antipad before it enters the cavity); it is in series with the node's
branch. To it is added the strip over the antipad (Task 20d, rulings R20.10, R20.11; _strip_over_antipad_l), one
function of the via's escape e (PadMount.escapes_m: from the pad's edge to the via centre, 0 for a via in its pad).
The branch network (branch.py) returns every surface strip on the near plate at h_s = z_between(mounting layer,
near), but over the antipad there is no near plate under it. With L' mounting.microstrip_l_per_m (Hammerstad's
microstrip form), h_far = z_between(mounting layer, far), r_a the antipad radius (as the barrel term), r_pad the via's
own pad radius and dL'(w) = L'(w, min(h_far, h_s + r_a)) - L'(w, h_s):
- Escape (item 1): an escape's run over the antipad returns on the plates beyond, about h_s + r_a below it (the
  antipad's rim is r_a away) and no farther than the far plate: dL'(w_esc) * max(0, min(e, r_a) - r_pad), w_esc the
  escape width (PadMount.escape_width_m). FastHenry, physical copper, tied: short_escape -6.1 % -> -2.3 %,
  long_escape -1.8 % -> -0.3 %, two_vias_short_escape -9.4 % -> -7.1 %.
- Via in the pad of a two-pad part: EMPIRICAL (FITTED), not a derived mechanism (fix round 1, ruling R20.11).
  dL'(w_pad) * (VIP_RESIDUAL_M + VIP_HOLE_FRACTION * max(0, r_a - r_pad)), w_pad the pad width across the part's axis
  (PadMount.pad_w_m): an antipad-independent residual plus a fifth of the strip over the antipad. Its form was chosen
  and its two constants fitted on the cavity parts (tied less near: the branch network cancels) of FastHenry's
  physical copper, on a fit set declared before the fit: via_in_pad, via_in_pad_thick, validation case 7's 0402 and
  four one-parameter variants of the 0402 (cavity 0.4 mm, depth 0.05 and 0.2 mm, pads 0.35 mm), every one within
  1.7 %; the hole share on FastHenry's hole on/off decks (case 7's 0402 with its antipad filled keeps 22.6 pH of the
  ~26 pH the 2D lacked without the term: only ~4 pH sits on the antipad; here 4.4 of 27.4 pH scale with it). Its
  antipad sensitivity, case 7's 0402 from 0.65 to 1.0 mm: +6.1 pH (FastHenry +10.4; the first form added 32).
  Held out (never scored in the fit), cavity part / tied total at h = 0.5 mm: antipad 1.0 mm -1.3 / -1.7 %, cavity
  0.1 mm -2.2 / -2.2 %, drill 0.3 mm +2.2 / +8.0 %, the via half out of its pad (e = r_pad / 2) -2.0 / -5.9 %,
  abutting it (e = r_pad) -3.4 / -4.6 %, an 0603 with a via in each pad +1.2 / -4.3 %, and (final review I2) the
  0402's vias in the ramp below (e = 0.25 mm) -4.0 / -4.5 %, the 0603's vias abutting (e = r_pad) -4.7 / -5.8 %; the
  tied totals carry the near closure's own error (drill 0.3 +14.8 %, half out -9.5 %, abutting -5.7 %, 0603 -11.0 %,
  ramp -5.0 %, 0603 abutting -6.7 %), the branch network's (mounting.py's escape width at the tangency). Envelope
  (fitted and validated on): pad width 0.35-0.95 mm, r_a - r_pad 0.075-0.3 mm, cavity 0.075-1.0 mm, mounting layer to
  near plate 0.05-0.2 mm, drill 0.2-0.3 mm, e 0-r_pad (and 0.25 mm in the ramp on the 0402); outside it the term is
  an extrapolation. Where it sits: FastHenry's two
  closures put the ~25 pH in the cavity part (tied less near), openEMS on case 7 more in the near closure; plate_l
  and the branch are in series per node, so Z_in is the same whichever holds it and board Z does not depend on the
  split, only on the form (validation/README.md, "The via-in-pad term").
- One function of e: the via-in-pad term alone while the via's pad touches the pad (e <= r_pad), handed over
  linearly to the escape term by e = r_pad + max(r_a - r_pad, STRIP_RAMP_MIN_M), the escape term alone beyond: no
  step as a via moves out of its pad (case 7's 0402: under 0.2 pH per 50 um).
- A multi-pin part's pads are tied (§4.2): no strip leaves a via in its pad, and it gets no via-in-pad term (w_pad 0).
  Its escapes keep the escape term (ruling R20.12): on bga_2x2_dogbone the term adds 11.6 pH, and FastHenry's deck
  with the near plane's antipad holes drawn reads 12.7 pH above the same deck without them (227.17 against 214.48 pH;
  9.8 pH beyond the barrel's own 2.9 pH through the hole).

Units: m, H.
"""

from __future__ import annotations

import bisect
import itertools
import math
from dataclasses import dataclass

import numpy as np
import shapely

from ...constants import MU0, PLATING_DEFAULT_M
from ...geometry import pad_polygon
from ...model import Board, Pad, Stackup
from ...notes import CAUTION, UNVALIDATED, Note
from ...project import RailSpec
from ..mounting import SNAP_M, _fills, _pad_mount, microstrip_l_per_m
from .cavities import Cavity

ANTIPAD_REACH_M = 1e-3  # cavity copper up to this far beyond a via's pad still surrounds it (antipad, edge notch)
ANTIPAD_FALLBACK_M = 0.2e-3  # r_antipad = r + this where the plate's fill reaches the barrel (no antipad)
# The via-in-pad term (module docstring: empirical, fitted on FastHenry's physical copper; validation/README.md, "The
# via-in-pad term"): its antipad-independent length and the share of the full strip over the antipad it adds
VIP_RESIDUAL_M = 0.125e-3
VIP_HOLE_FRACTION = 0.19
STRIP_RAMP_MIN_M = 0.1e-3  # the via-in-pad term hands over to the escape term over r_a - r_pad, at least this
PAD_ON_PLATE_TOL_M = 0.05e-3  # rule A: a pad whose copper comes this close to a cavity's poly lies on its plate
PAD_R_FACTOR = 0.2235  # rule A (ruling R2.1): a w x h pad's equivalent radius for uniform current, this x (w + h)
PAD_KEY = "P"  # the key prefix of a pad node, "P<ref>.<pad number>"


@dataclass(frozen=True)
class ViaNode:
    key: str  # "V<board via index>", "H<ref>.<pad number>" (plated hole) or "P<ref>.<pad number>" (pad on a plate);
    # a path island's plate-edge entry "E<island key>.<k>" (paths.py)
    net: str
    cavity: int  # Cavity.index
    xy: tuple[float, float]
    r: float  # barrel radius: drill / 2 + PLATING_DEFAULT_M; a pad node's equivalent radius (module docstring); a
    # plate-edge entry's contact length / 4
    sign: int  # physical: +1 if +1 A into the port (stitch: along it, first to last) crosses the cavity ref -> rail
    pad: bool = False  # a pad lying on a plate (rule A, key "P<ref>.<pad number>"), not a via or plated hole
    edge: bool = False  # a path island's plate-edge entry (paths.py: a contact strip), not a via (ruling R4.4)


@dataclass(frozen=True)
class Port:
    name: str  # ref, e.g. "C30", "U1", "U5"
    kind: str  # "decap" | "load" | "vrm"
    ref: str
    xy: tuple[float, float]  # centroid of its rail pads, m
    layer: str  # mounting layer
    nodes: tuple[ViaNode, ...]  # its vias where they enter their first cavity (cavity order; per pad, nearest first)
    plate_l: tuple[float, ...]  # per node: its barrel through the cavity's near plate, H (module docstring)
    notes: tuple[str, ...]  # why it has no node, if so
    connection: str = "vias"  # how it reaches the planes: "vias", "on_plate" (its nodes are its pads: rule A), "path"
    relief: tuple[str, ...] = ()  # a port's pads (numbers) on a thermal relief of their plate (any connection form):
    # the relief form, not signed off (paths.find_reliefs, rulings R8.7, R8.11, R10.2)
    plate_pads: tuple[str, ...] = ()  # a part with no body strip: its pads (numbers) lying on their plate on its
    # mounting layer with no via of their own, not in `relief`: the plate-pad form, not signed off
    # (paths.find_plate_pads)


@dataclass(frozen=True)
class Stitch:  # a via (a port's too) joining plates of its net, attached to >= 2 cavities between them
    key: str
    nodes: tuple[ViaNode, ...]  # one per cavity, stackup order
    plate_l: tuple[float, ...]  # plate-thickness segment inductances between consecutive cavities, H
    run: tuple[int, ...] = ()  # per node: its run between connected plates of its own net (docstring); () = one run


def is_pad_node(node: ViaNode) -> bool:
    """Whether `node` is a pad lying on a plate (rule A, module docstring: ViaNode.pad), not a via or plated hole."""
    return node.pad


class _Copper:
    """Distances from points to a net's fill on a layer (each fill collected once)."""

    def __init__(self, board: Board):
        self._board = board
        self._fill: dict[tuple[str, str], object] = {}

    def to_fill(self, layer: str, net: str, xy) -> np.ndarray:
        """Distance from each point to the fill (0 inside; NaN where the net has no fill on the layer)."""
        g = self._fill.get((layer, net))
        if g is None:
            g = self._fill[(layer, net)] = shapely.geometrycollections(_fills(self._board, layer, net))
        return shapely.distance(g, shapely.points(np.asarray(xy, dtype=float).reshape(-1, 2)))


def _to_cavity(c: Cavity, xy) -> np.ndarray:
    return shapely.distance(c.poly, shapely.points(np.asarray(xy, dtype=float).reshape(-1, 2)))


def _plate_net(c: Cavity, layer: str, net: str, ref_net: str) -> str:
    return net if layer == c.rail_layer else ref_net


def _plates(cavities: list[Cavity], net: str, ref_net: str) -> dict[str, set[str]]:
    """The plate layers of each net: the rail layers of `cavities` for net, their reference layers for ref_net."""
    return {net: {c.rail_layer for c in cavities}, ref_net: {c.ref_layer for c in cavities}}


def _far_plate(st: Stackup, c: Cavity, layer: str) -> str:
    """The plate of cavity c away from `layer` (the lower plate for a layer above the cavity)."""
    m = st.index(layer)
    return c.lower if abs(st.index(c.lower) - m) >= abs(st.index(c.upper) - m) else c.upper


def _axis_pad(pads: list[Pad], pad: Pad, net: str, ref_net: str) -> Pad:
    """The pad whose direction from `pad` sets its width in the mounting search: the other pad of a two-pad part with
    one pad on each net (as mount_geometry), else the pad itself. The port search here and branch.py's both pass it,
    so they share one search per pad and plane (mounting._pad_mount caches it); the vias found do not depend on it."""
    if len(pads) == 2 and {p.net for p in pads} == {net, ref_net}:
        return next(p for p in pads if p is not pad)
    return pad


def _roles(spec: RailSpec, decap_refs: list[str]) -> list[tuple[str, str]]:
    """(ref, kind) of every port in port order: decaps, loads (the sign-off port spec.port_ref first, also when it
    is not among the sinks: Z_target applies there), the VRM; each ref once (its first role)."""
    loads = [ref for ref, _ in spec.sinks]
    if spec.port_ref:
        loads = [spec.port_ref, *(ref for ref in loads if ref != spec.port_ref)]
    out: dict[str, str] = {}
    for ref, kind in [*((r, "decap") for r in decap_refs), *((r, "load") for r in loads), (spec.source_ref, "vrm")]:
        if ref:
            out.setdefault(ref, kind)
    return list(out.items())


def _port(board: Board, net: str, ref_net: str, ref: str, kind: str, cavities: list[Cavity], copper: _Copper,
          holes: dict) -> tuple[Port | None, Note | None]:
    severity = CAUTION if kind == "decap" else UNVALIDATED  # a decap left out is conservative; a load or VRM is not
    st = board.stackup
    pads = [p for p in board.pads if p.ref == ref]
    if not pads:
        return None, Note(f"{ref} ({kind}) is not on the board: no port", severity)
    rail = [p for p in pads if p.net == net] or pads
    xy = (float(sum(p.center[0] for p in rail) / len(rail)), float(sum(p.center[1] for p in rail) / len(rail)))
    fp = next((f for f in board.footprints if f.ref == ref), None)
    side = fp.layer if fp is not None and any(fp.layer in p.layers for p in pads) else rail[0].layers[0]
    nodes: list[ViaNode] = []
    plate_l: list[float] = []
    found = False
    plates = _plates(cavities, net, ref_net)
    two_pad = len(pads) == 2 and {p.net for p in pads} == {net, ref_net}
    for c in cavities:
        far = _far_plate(st, c, side)
        far_net = _plate_net(c, far, net, ref_net)
        near = c.upper if far == c.lower else c.lower
        lo, hi = sorted((st.index(side), st.index(far)))
        # plates of far_net from the mounting layer (included) up to the far plate: a via connected to one enters there
        before = [layer for layer in plates[far_net] if lo <= st.index(layer) <= hi and layer != far]
        seen: set[str] = set()
        for pad in pads:
            if pad.net != far_net:
                continue
            m, _ = _pad_mount(board, pad, _axis_pad(pads, pad, net, ref_net),
                              side if side in pad.layers else pad.layers[0], far, group_max=None)
            if m is None:
                continue
            keys = [f"V{k}" for k in m.vias] + [f"H{h}" for h in m.holes]
            pad_r = [board.vias[k].diameter / 2 for k in m.vias] + [max(holes[h].size) / 2 for h in m.holes]
            mount = side if side in pad.layers else pad.layers[0]
            for key, rp, e, (x, y, r) in zip(keys, pad_r, m.escapes_m, m.targets_m):
                found = True
                if (key in seen or not copper.to_fill(far, far_net, (x, y))[0] <= rp + SNAP_M
                        or not _to_cavity(c, (x, y))[0] <= rp + ANTIPAD_REACH_M
                        or any(copper.to_fill(layer, far_net, (x, y))[0] <= rp + SNAP_M for layer in before)):
                    continue
                seen.add(key)
                nodes.append(ViaNode(key, far_net, c.index, (float(x), float(y)), r, 1))
                near_net = _plate_net(c, near, net, ref_net)
                r_a = _antipad_r(copper, near, near_net, (x, y), r)
                # a multi-pin part's pads are tied (§4.2): no via-in-pad term (w_pad 0)
                w_pad = (m.pad_w_m or m.escape_width_m) if two_pad else 0.0
                plate_l.append(_plate_segment_l(st, copper, near, near_net, (x, y), r)
                               + _strip_over_antipad_l(st.z_between(mount, near), st.z_between(mount, far), r_a, rp,
                                                       e, m.escape_width_m, w_pad))
    connection = "vias"
    if not nodes and not any(p.net == ref_net for p in pads):  # rule A (module docstring)
        nodes = _pads_on_plates(pads, net, side, cavities)
        plate_l = [0.0] * len(nodes)
        connection = "on_plate" if nodes else connection
    note = None
    if not nodes:
        if found:
            text = (f"{ref} ({kind}) is not over a {net}/{ref_net} cavity: its vias meet the planes where they do "
                    "not overlap; not in the plane model")
        else:
            text = (f"{ref} ({kind}) is not locally connected: no via from its pads reaches a {net}/{ref_net} "
                    "cavity within 10 mm")
        note = Note(text, severity)
    return Port(ref, kind, ref, xy, side, tuple(nodes), tuple(plate_l), (note,) if note else (), connection), note


def _pads_on_plates(pads: list[Pad], net: str, side: str, cavities: list[Cavity]) -> list[ViaNode]:
    """Rule A (module docstring): per cavity whose rail plate is the mounting layer `side` (cavity order), a node for
    each pad of `net` on `side` whose copper comes within PAD_ON_PLATE_TOL_M of the cavity's poly."""
    on = [(p, pad_polygon(p)) for p in pads if p.net == net and side in p.layers]
    return [ViaNode(f"{PAD_KEY}{p.ref}.{p.number}", net, c.index, (float(p.center[0]), float(p.center[1])),
                    PAD_R_FACTOR * (p.size[0] + p.size[1]), 1, pad=True)
            for c in cavities if c.rail_layer == side
            for p, copper in on if shapely.distance(c.poly, copper) <= PAD_ON_PLATE_TOL_M]


def _antipad_r(copper: _Copper, layer: str, pnet: str, xy: tuple[float, float], r: float) -> float:
    """The antipad radius of a barrel of radius r at xy in the plate on `layer` (the fill of pnet): the distance to
    the fill, r + ANTIPAD_FALLBACK_M where it reaches the barrel."""
    d = float(copper.to_fill(layer, pnet, xy)[0])
    return d if d > r else r + ANTIPAD_FALLBACK_M


def _plate_segment_l(st: Stackup, copper: _Copper, layer: str, pnet: str, xy: tuple[float, float], r: float) -> float:
    """Inductance of a barrel of radius r at xy through the thickness of the plate on `layer` (the fill of pnet),
    mu0 t / (2 pi) ln(r_antipad / r), r_antipad as _antipad_r."""
    return MU0 * st.layer(layer).thickness / (2 * math.pi) * math.log(_antipad_r(copper, layer, pnet, xy, r) / r)


def _strip_over_antipad_l(h_s: float, h_far: float, r_a: float, r_pad: float, e: float, w_esc: float,
                          w_pad: float) -> float:
    """The strip over the antipad (Task 20d items 1 and 3, one function of the escape e; module docstring). With
    dL(w) = L'(w, min(h_far, h_s + r_a)) - L'(w, h_s) (L' mounting.microstrip_l_per_m) and a = max(0, r_a - r_pad):
    the escape term dL(w_esc) max(0, min(e, r_a) - r_pad) (item 1) plus (1 - u) times the via-in-pad term
    dL(w_pad) (VIP_RESIDUAL_M + VIP_HOLE_FRACTION a) (empirical, fitted), u = (e - r_pad) / max(a, STRIP_RAMP_MIN_M)
    clipped to [0, 1]: the via-in-pad term alone while the via's pad touches the pad (e <= r_pad), the escape term
    alone once the escape has crossed the antipad (e >= r_a), linear in between. w_pad 0: no via-in-pad term (a
    multi-pin part). 0 for a part mounted on the near plate (h_s = 0)."""
    if h_s <= 0:
        return 0.0
    hc = min(h_far, h_s + r_a)
    a = max(0.0, r_a - r_pad)
    escape = (microstrip_l_per_m(w_esc, hc) - microstrip_l_per_m(w_esc, h_s)) * max(0.0, min(e, r_a) - r_pad)
    if w_pad <= 0:
        return escape
    in_pad = (microstrip_l_per_m(w_pad, hc) - microstrip_l_per_m(w_pad, h_s)) * (VIP_RESIDUAL_M + VIP_HOLE_FRACTION * a)
    u = min(1.0, max(0.0, (e - r_pad) / max(a, STRIP_RAMP_MIN_M)))
    return (1.0 - u) * in_pad + escape


def _segment_l(st: Stackup, copper: _Copper, a: Cavity, b: Cavity, net: str, ref_net: str,
               xy: tuple[float, float], r: float) -> float:
    """Series inductance of the barrel between consecutive cavities a (upper) and b: the plate-thickness segment of
    the plate they share, or of both inner plates when they share none."""
    plates = {a.lower: _plate_net(a, a.lower, net, ref_net)}
    plates.setdefault(b.upper, _plate_net(b, b.upper, net, ref_net))
    return sum(_plate_segment_l(st, copper, layer, pnet, xy, r) for layer, pnet in plates.items())


def _stitches(board: Board, net: str, ref_net: str, cavities: list[Cavity], copper: _Copper) -> list[Stitch]:
    st = board.stackup
    if len(cavities) < 2:
        return []
    cand = []  # (key, net, xy, pad radius, barrel radius, span top index, span bottom index)
    for k, v in enumerate(board.vias):
        if v.net in (net, ref_net):
            lo, hi = sorted((st.index(v.layers[0]), st.index(v.layers[1])))
            cand.append((f"V{k}", v.net, v.center, v.diameter / 2, v.drill / 2 + PLATING_DEFAULT_M, lo, hi))
    for p in board.pads:
        key = f"H{p.ref}.{p.number}"
        if p.net in (net, ref_net) and p.drill > 0 and len(p.layers) >= 2:
            span = [st.index(layer) for layer in p.layers]
            cand.append((key, p.net, p.center, max(p.size) / 2, p.drill / 2 + PLATING_DEFAULT_M, min(span), max(span)))
    if not cand:
        return []
    nets = np.array([c[1] for c in cand])
    xy = np.array([c[2] for c in cand], dtype=float)
    pad_r = np.array([c[3] for c in cand])
    lo = np.array([c[5] for c in cand])
    hi = np.array([c[6] for c in cand])
    # connected[(layer, net)]: the candidate (of that net, spanning the layer) reaches that plate's fill
    connected: dict[tuple[str, str], np.ndarray] = {}
    for layer, pnet in {*((c.rail_layer, net) for c in cavities), *((c.ref_layer, ref_net) for c in cavities)}:
        li = st.index(layer)
        sel = np.flatnonzero((nets == pnet) & (lo <= li) & (li <= hi))
        mask = np.zeros(len(cand), dtype=bool)
        if sel.size:
            mask[sel] = copper.to_fill(layer, pnet, xy[sel]) <= pad_r[sel] + SNAP_M
        connected[(layer, pnet)] = mask
    top = np.full(len(cand), len(st.copper))
    bottom = np.full(len(cand), -1)
    for (layer, _), mask in connected.items():
        li = st.index(layer)
        top = np.where(mask, np.minimum(top, li), top)
        bottom = np.where(mask, np.maximum(bottom, li), bottom)
    order = sorted(cavities, key=lambda c: (st.index(c.upper), st.index(c.lower)))
    attached = np.zeros((len(cand), len(order)), dtype=bool)
    for j, c in enumerate(order):
        own = np.where(nets == net, connected[(c.rail_layer, net)], connected[(c.ref_layer, ref_net)])
        sel = np.flatnonzero(own & (top <= st.index(c.upper)) & (bottom >= st.index(c.lower)))
        if sel.size:
            attached[sel, j] = _to_cavity(c, xy[sel]) <= pad_r[sel] + ANTIPAD_REACH_M
    out = []
    for i in np.flatnonzero(attached.sum(axis=1) >= 2):
        key, vnet, _, _, r, _, _ = cand[i]
        at = (float(xy[i, 0]), float(xy[i, 1]))
        cs = [c for j, c in enumerate(order) if attached[i, j]]
        tied = sorted(st.index(layer) for (layer, pnet), mask in connected.items() if pnet == vnet and mask[i])
        out.append(Stitch(key, tuple(ViaNode(key, vnet, c.index, at, r, _crossing_sign(st, c)) for c in cs),
                          tuple(_segment_l(st, copper, a, b, net, ref_net, at, r) for a, b in itertools.pairwise(cs)),
                          tuple(bisect.bisect_right(tied, st.index(c.upper)) - 1 for c in cs)))
    return out


def _crossing_sign(st: Stackup, c: Cavity) -> int:
    """+1 if a current flowing down the stackup crosses cavity c from its reference plate to its rail plate."""
    return 1 if st.index(c.ref_layer) < st.index(c.rail_layer) else -1


def find_ports(board: Board, spec: RailSpec, cavities: list[Cavity], decap_refs: list[str]
               ) -> tuple[list[Port], list[Stitch], list[Note]]:
    """Ports of rail spec.net over spec.ref_net (decaps in decap_refs order, loads, VRM), each with its vias where
    they enter their first cavity of `cavities` (find_cavities), the stitching vias that couple cavities (ports' vias
    included), and notes: a port with no node (not over a cavity, or not locally connected) and a ref not on the
    board are noted, never attached elsewhere (module docstring)."""
    net, ref_net = spec.net, spec.ref_net
    copper = _Copper(board)
    holes = {f"{p.ref}.{p.number}": p for p in board.pads if p.drill > 0}
    ports: list[Port] = []
    notes: list[Note] = []
    for ref, kind in _roles(spec, decap_refs):
        port, note = _port(board, net, ref_net, ref, kind, cavities, copper, holes)
        if port is not None:
            ports.append(port)
        if note is not None:
            notes.append(note)
    return ports, _stitches(board, net, ref_net, cavities, copper), notes
