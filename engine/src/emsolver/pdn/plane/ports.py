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
branch. The strip that leaves the via over that antipad (Task 20d, ruling R20.10) is added to it: the branch network
(branch.py) returns every surface strip on the near plate at the surface height h_s = z_between(mounting layer,
near), but over the antipad there is no near plate under it and the strip's return is on the plates beyond, about
h_s + r_a below it (the antipad's rim is r_a away) and no farther than the far plate h_far = z_between(mounting layer,
far): [L'(w, min(h_far, h_s + r_a)) - L'(w, h_s)] * l, L' mounting.microstrip_l_per_m (Hammerstad's microstrip form),
r_a the antipad radius (as the barrel term), r_pad the via's own pad radius (its pad covers the antipad's middle,
where the current turns down the barrel).
- An escaped via (item 1): w the escape width (PadMount.escape_width_m), l = max(0, min(e, r_a) - r_pad), e the
  escape from the pad's edge to the via centre (PadMount.escapes_m). FastHenry, physical copper, tied: short_escape
  -6.1 % -> -2.3 %, long_escape -1.8 % -> -0.3 %, two_vias_short_escape -9.3 % -> -7.1 %.
- A via in the pad of a two-pad part (item 3): the body strip leaves it toward the other pad, w the pad width across
  the part's axis (PadMount.pad_w_m), l = max(0, r_a - r_pad). The cavity part (tied less near, FastHenry's two
  closures of the same copper) of via_in_pad -20.7 % -> +0.5 %, via_in_pad_thick -2.7 % -> +1.8 %, validation case
  7's 0402 -12.6 % -> -1.5 %; case 7's 0402 tied 345.6 -> 368.5 pH (FastHenry 375.4, openEMS 373.9). A multi-pin
  part's pads are tied (§4.2): no strip leaves a via in its pad, and it adds nothing.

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
from ...model import Board, Pad, Stackup
from ...notes import CAUTION, UNVALIDATED, Note
from ...project import RailSpec
from ..mounting import SNAP_M, _fills, _pad_mount, microstrip_l_per_m
from .cavities import Cavity

ANTIPAD_REACH_M = 1e-3  # cavity copper up to this far beyond a via's pad still surrounds it (antipad, edge notch)
ANTIPAD_FALLBACK_M = 0.2e-3  # r_antipad = r + this where the plate's fill reaches the barrel (no antipad)


@dataclass(frozen=True)
class ViaNode:
    key: str  # "V<board via index>" or "H<ref>.<pad number>" (plated hole)
    net: str
    cavity: int  # Cavity.index
    xy: tuple[float, float]
    r: float  # barrel radius: drill / 2 + PLATING_DEFAULT_M
    sign: int  # physical: +1 if +1 A into the port (stitch: along it, first to last) crosses the cavity ref -> rail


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


@dataclass(frozen=True)
class Stitch:  # a via (a port's too) joining plates of its net, attached to >= 2 cavities between them
    key: str
    nodes: tuple[ViaNode, ...]  # one per cavity, stackup order
    plate_l: tuple[float, ...]  # plate-thickness segment inductances between consecutive cavities, H
    run: tuple[int, ...] = ()  # per node: its run between connected plates of its own net (docstring); () = one run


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
                if e > 0:  # an escape leaves the via (item 1)
                    w, ell = m.escape_width_m, min(e, r_a) - rp
                else:  # a via in its pad: a two-pad part's body strip leaves it (item 3); a multi-pin pad is tied
                    w, ell = m.pad_w_m or m.escape_width_m, (r_a - rp) if two_pad else 0.0
                plate_l.append(_plate_segment_l(st, copper, near, near_net, (x, y), r)
                               + _strip_over_antipad_l(st.z_between(mount, near), st.z_between(mount, far), r_a, w,
                                                       ell))
    note = None
    if not nodes:
        if found:
            text = (f"{ref} ({kind}) is not over a {net}/{ref_net} cavity: its vias meet the planes where they do "
                    "not overlap; not in the plane model")
        else:
            text = (f"{ref} ({kind}) is not locally connected: no via from its pads reaches a {net}/{ref_net} "
                    "cavity within 10 mm")
        note = Note(text, severity)
    return Port(ref, kind, ref, xy, side, tuple(nodes), tuple(plate_l), (note,) if note else ()), note


def _antipad_r(copper: _Copper, layer: str, pnet: str, xy: tuple[float, float], r: float) -> float:
    """The antipad radius of a barrel of radius r at xy in the plate on `layer` (the fill of pnet): the distance to
    the fill, r + ANTIPAD_FALLBACK_M where it reaches the barrel."""
    d = float(copper.to_fill(layer, pnet, xy)[0])
    return d if d > r else r + ANTIPAD_FALLBACK_M


def _plate_segment_l(st: Stackup, copper: _Copper, layer: str, pnet: str, xy: tuple[float, float], r: float) -> float:
    """Inductance of a barrel of radius r at xy through the thickness of the plate on `layer` (the fill of pnet),
    mu0 t / (2 pi) ln(r_antipad / r), r_antipad as _antipad_r."""
    return MU0 * st.layer(layer).thickness / (2 * math.pi) * math.log(_antipad_r(copper, layer, pnet, xy, r) / r)


def _strip_over_antipad_l(h_s: float, h_far: float, r_a: float, w: float, ell: float) -> float:
    """The strip over the antipad (Task 20d items 1 and 3, module docstring): a strip of width w that leaves a port
    via and runs ell over the near plate's antipad (radius r_a) returns on the plates beyond it, not on the near plate
    h_s under it: [L'(w, min(h_far, h_s + r_a)) - L'(w, h_s)] * ell, L' mounting.microstrip_l_per_m. The return
    height is capped at h_s + r_a (the antipad's rim is r_a away). 0 for ell <= 0 or a part mounted on the near plate
    (h_s = 0)."""
    if ell <= 0 or h_s <= 0:
        return 0.0
    return (microstrip_l_per_m(w, min(h_far, h_s + r_a)) - microstrip_l_per_m(w, h_s)) * ell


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
