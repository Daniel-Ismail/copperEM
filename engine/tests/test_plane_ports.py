"""Ports, attached vias and stitching couplings of the plane model (spec §4.2, §4.3).

Boards from validation/cases.py: 4-layer GND In1 / VDD In2 0.2 mm apart (plane_pair_board), 6-layer GND In1 / VDD In2
/ GND In3 (six_layer_gnd_vdd_gnd), GND split under VDD (split_gnd_board). Every pin is a 0.5 mm square pad with a
through via in the pad (0.4 mm via pad, 0.2 mm drill: barrel radius 0.1 mm + plating). Copper 35 um.
"""

from __future__ import annotations

import itertools
import json
import math
from dataclasses import replace
from pathlib import Path

import pytest
from cases import fill_around, plane_pair_board, six_layer_gnd_vdd_gnd, split_gnd_board, zero_ohm_link

from emsolver.constants import MU0, PLATING_DEFAULT_M
from emsolver.io.kicad import load_kicad_pcb
from emsolver.model import Footprint, Pad, Track, Via, Zone
from emsolver.notes import CAUTION, UNVALIDATED
from emsolver.pdn.decap_detect import detect_decaps
from emsolver.pdn.mounting import microstrip_l_per_m
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.ports import find_ports
from emsolver.project import RailSpec, load_project

MM = 1e-3
R_BARREL = 0.1 * MM + PLATING_DEFAULT_M
T_CU = 35e-6


def _decap(ref, x, y, layer="F.Cu", via=True):  # 0402-like: VDD pad left, GND pad right, 1 mm apart
    return {"ref": ref, "kind": "decap", "at": (x * MM, y * MM), "pkg": "Capacitor_SMD:C_0402_1005Metric",
            "value": "100n", "layer": layer, "pins": [(-0.5 * MM, 0.0, "VDD", via), (0.5 * MM, 0.0, "GND", via)]}


def _ic(ref, x, y, kind="load"):  # 2 x 2 pins at 1 mm pitch: VDD on one diagonal, GND on the other
    pins = [(-0.5 * MM, -0.5 * MM, "VDD", True), (0.5 * MM, -0.5 * MM, "GND", True),
            (-0.5 * MM, 0.5 * MM, "GND", True), (0.5 * MM, 0.5 * MM, "VDD", True)]
    return {"ref": ref, "kind": kind, "at": (x * MM, y * MM), "pkg": "QFN", "pins": pins}


def _vrm(ref, x, y):
    return {"ref": ref, "kind": "vrm", "at": (x * MM, y * MM), "pkg": "SOT",
            "pins": [(-0.5 * MM, 0.0, "VDD", True), (0.5 * MM, 0.0, "GND", True)]}


SPEC = RailSpec("VDD", 1.0, "U2", [("U1", 2.0)], port_ref="U1")
PARTS = [_ic("U1", 30, 20), _vrm("U2", 5, 5)]
B2 = plane_pair_board(a=0.05, b=0.04, d=0.2e-3, parts=[_decap("C1", 10, 20), _decap("C2", 14, 20), *PARTS,
                                                         _ic("U3", 40, 30)])
CAV, _ = find_cavities(B2, "VDD", "GND")
B_TOP = plane_pair_board(a=0.05, b=0.04, d=0.2e-3, parts=[_decap("C1", 20, 20), *PARTS])
B_BOT = plane_pair_board(a=0.05, b=0.04, d=0.2e-3, parts=[_decap("C1", 20, 20, layer="B.Cu"), *PARTS])


def _find(board, spec=SPEC, decap_refs=("C1",)):
    cavities, _ = find_cavities(board, spec.net, spec.ref_net)
    return find_ports(board, spec, cavities, list(decap_refs))


def port(board, ref, **kw):
    return {p.name: p for p in _find(board, **kw)[0]}[ref]


def _plate_l(r_antipad):
    return MU0 * T_CU / (2 * math.pi) * math.log(r_antipad / R_BARREL)


def test_decap_ports_one_per_part():  # two 0402 caps in one group -> two ports
    groups = detect_decaps(B2, "VDD", "GND")
    assert len(groups) == 1 and groups[0].refs == ("C1", "C2")
    ports, _, _ = find_ports(B2, SPEC, CAV, list(groups[0].refs))
    assert [p.name for p in ports if p.kind == "decap"] == ["C1", "C2"]


def test_load_and_vrm_ports():  # decaps, then the loads (sign-off port first), then the VRM
    spec = RailSpec("VDD", 1.0, "U2", [("U3", 1.0), ("U1", 2.0)], port_ref="U1")
    ports, _, notes = find_ports(B2, spec, CAV, ["C1", "C2"])
    assert [(p.name, p.kind) for p in ports] == [("C1", "decap"), ("C2", "decap"), ("U1", "load"), ("U3", "load"),
                                                 ("U2", "vrm")]
    assert all(p.ref == p.name and p.layer == "F.Cu" and p.notes == () for p in ports) and notes == []
    u1 = ports[2]
    assert u1.xy == pytest.approx((30 * MM, 20 * MM))  # centroid of its two VDD pads
    assert [(n.net, n.cavity, n.sign) for n in u1.nodes] == [("VDD", 0, 1), ("VDD", 0, 1)]
    other = RailSpec("VDD", 1.0, "U2", [("U3", 1.0)], port_ref="U1")  # sign-off at a part that is not a sink
    assert [p.name for p in find_ports(B2, other, CAV, [])[0]] == ["U1", "U3", "U2"]


def test_top_decap_attaches_rail_via_only():  # GND In1 near, VDD In2 far
    p = port(B_TOP, "C1")
    assert [n.net for n in p.nodes] == ["VDD"]
    n = p.nodes[0]
    assert (n.key, n.net, n.cavity, n.sign) == ("V0", "VDD", 0, 1)
    assert n.xy == pytest.approx((19.5 * MM, 20 * MM)) and n.r == pytest.approx(R_BARREL)
    assert p.xy == pytest.approx((19.5 * MM, 20 * MM)) and p.layer == "F.Cu" and p.kind == "decap"


def test_bottom_decap_attaches_gnd_via_same_sign():  # mirrored to B.Cu: GND via attached, still +1 (ref -> rail)
    p = port(B_BOT, "C1")
    assert [n.net for n in p.nodes] == ["GND"] and p.nodes[0].sign == 1 == port(B_TOP, "C1").nodes[0].sign
    assert p.nodes[0].key == "V1" and p.layer == "B.Cu"


def test_gnd_stitch_through_rail_plate_couples_two_cavities():
    board = six_layer_gnd_vdd_gnd(stitch=[(0.01, 0.01)], parts=PARTS)
    board = replace(board, vias=[*board.vias, Via("VDD", (0.02, 0.01), 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu"))])
    cav6, _ = find_cavities(board, "VDD", "GND")
    _, st, _ = find_ports(board, SPEC, cav6, [])
    # every GND through via joins In1 and In3, the ports' (U1, U2) too; the VDD vias touch In2 only
    assert sorted(s.key for s in st) == sorted(f"V{k}" for k, v in enumerate(board.vias) if v.net == "GND")
    k = next(i for i, v in enumerate(board.vias) if v.center == (0.01, 0.01))
    s = {s.key: s for s in st}[f"V{k}"]
    assert len(s.nodes) == 2 and s.plate_l[0] > 0
    assert [n.sign for n in s.nodes] == [1, -1]  # In1 -> In3: ref -> rail in cavity 0, rail -> ref in cavity 1
    assert [(n.key, n.cavity, n.net) for n in s.nodes] == [(s.key, 0, "GND"), (s.key, 1, "GND")]
    # the synthetic VDD plate has no antipad around the stitch: fallback r_antipad = r + 0.2 mm
    assert s.plate_l == pytest.approx((_plate_l(R_BARREL + 0.2 * MM),), rel=1e-9)


def test_stitch_plate_l_from_the_antipad():  # 0.8 mm square hole in the VDD plate around the stitch
    x, y, h, a, b = 0.01, 0.01, 0.4 * MM, 0.05, 0.04
    board = six_layer_gnd_vdd_gnd(stitch=[(x, y)], parts=PARTS)
    vdd = Zone("VDD", "In2.Cu", fill_around(x - h, y - h, x + h, y + h, a, b))
    board = replace(board, zones=[vdd if z.net == "VDD" else z for z in board.zones])
    cav6, _ = find_cavities(board, "VDD", "GND")
    _, st, _ = find_ports(board, SPEC, cav6, [])
    k = next(i for i, v in enumerate(board.vias) if v.center == (x, y))
    assert {s.key: s for s in st}[f"V{k}"].plate_l == pytest.approx((_plate_l(h),), rel=1e-6)


# The via-in-pad term's fitted constants (ports.py, Task 20d fix round 1: empirical, fitted on FastHenry's physical
# copper; validation/README.md, "The via-in-pad term"): its hole-independent length and the antipad's share.
VIP_RESIDUAL_M, VIP_HOLE_FRACTION, RAMP_MIN_M = 0.125 * MM, 0.19, 0.1 * MM


def _strip(e, w_esc, w_pad, r_a=0.4 * MM, r_pad=0.2 * MM, h_s=0.1 * MM, h_far=0.335 * MM):
    """The strip term of ports.py written out (module docstring there): with dL(w) = L'(w, min(h_far, h_s + r_a)) -
    L'(w, h_s) and a = r_a - r_pad, the escape term dL(w_esc) max(0, min(e, r_a) - r_pad) plus (1 - u) times the
    via-in-pad term dL(w_pad) (VIP_RESIDUAL_M + VIP_HOLE_FRACTION a), u = (e - r_pad) / max(a, RAMP_MIN_M) in [0, 1]
    (w_pad 0: no via-in-pad term)."""
    hc = min(h_far, h_s + r_a)

    def dl(w):
        return microstrip_l_per_m(w, hc) - microstrip_l_per_m(w, h_s)

    a = max(0.0, r_a - r_pad)
    vip = dl(w_pad) * (VIP_RESIDUAL_M + VIP_HOLE_FRACTION * a) if w_pad > 0 else 0.0
    u = min(1.0, max(0.0, (e - r_pad) / max(a, RAMP_MIN_M)))
    return (1 - u) * vip + dl(w_esc) * max(0.0, min(e, r_a) - r_pad)


def _unit_board(offset):
    """C1 (0402 at (20, 20) mm: VDD pad, 0.5 mm square, at (19.5, 20) mm) with its VDD via (0.4 mm pad, 0.2 mm drill)
    `offset` above the pad centre (0: in the pad), a 0.2 mm track from the pad centre to it, in a 0.8 mm square
    antipad of GND In1 (its near plate; VDD In2 the far plate): the unit geometry of the strip term."""
    x, y, r_a = 19.5 * MM, 20 * MM, 0.4 * MM
    vx, vy = x, y + offset
    part = {"ref": "C1", "kind": "decap", "at": (20 * MM, 20 * MM), "pkg": "Capacitor_SMD:C_0402_1005Metric",
            "value": "100n", "pins": [(-0.5 * MM, 0.0, "VDD", False), (0.5 * MM, 0.0, "GND", True)]}
    board = plane_pair_board(a=0.05, b=0.04, d=0.2e-3, parts=[part, *PARTS])
    vias = [*board.vias, Via("VDD", (vx, vy), 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu"))]
    tracks = [Track("F.Cu", "VDD", (x, y), (vx, vy), 0.2 * MM)] if offset > 0 else []
    gnd = Zone("GND", "In1.Cu", fill_around(vx - r_a, vy - r_a, vx + r_a, vy + r_a))
    return replace(board, vias=vias, tracks=tracks, zones=[gnd if z.net == "GND" else z for z in board.zones])


@pytest.mark.parametrize("escape_mm", [0.0, 0.1, 0.2, 0.3, 0.95])
def test_port_plate_l_adds_the_strip_over_the_antipad(escape_mm):
    """Task 20d items 1 and 3 as one term of the via's escape e (fix round 1, review Important 1): on the unit
    geometry (_unit_board: h_s = 0.1 mm F.Cu to In1, h_far = 0.335 mm F.Cu to In2, r_a = 0.4 mm, r_pad = 0.2 mm) the
    port node's plate_l is the barrel term plus _strip: the via-in-pad term (empirical, w_pad = 0.5 mm the pad across
    the body) up to e = r_pad (the via's pad touching the pad), item 1's escape term (w_esc = 0.2 mm, the track) from
    e = r_a on, the one handing over to the other linearly in between."""
    e = escape_mm * MM
    board = _unit_board(0.25 * MM + e if e > 0 else 0.0)  # the via centre e beyond the pad's edge (in the pad: e = 0)
    st = board.stackup
    assert (st.z_between("F.Cu", "In1.Cu"), st.z_between("F.Cu", "In2.Cu")) == pytest.approx((0.1 * MM, 0.335 * MM))
    p = port(board, "C1")
    assert len(p.nodes) == 1
    strip = _strip(e, 0.2 * MM if e > 0.2 * MM else 0.5 * MM, 0.5 * MM)
    assert p.plate_l == pytest.approx((_plate_l(0.4 * MM) + strip,), rel=1e-9)
    assert strip > 0


def test_strip_term_continuous_in_the_escape():
    """Review Important 1 (ruling R20.11 a): moving the via out of its pad in 50 um steps, from the pad centre to
    0.6 mm beyond the pad's edge (through e = r_pad, where its pad stops touching the pad, and r_a, where the escape
    has crossed the antipad), changes plate_l by no more than 5 pH a step (before: 36.8 pH in the pad, 0 for
    0 < e <= r_pad, 22.3 and 44.7 pH at e = 0.3 and 0.4 mm)."""
    offsets = [k * 0.05 * MM for k in range(18)]  # 0 .. 0.85 mm above the pad centre: e = 0 .. 0.6 mm
    plate = [port(_unit_board(s), "C1").plate_l[0] for s in offsets]
    steps = [abs(b - a) for a, b in itertools.pairwise(plate)]
    assert max(steps) <= 5e-12, [round(d * 1e12, 2) for d in steps]
    assert plate[0] - _plate_l(0.4 * MM) == pytest.approx(_strip(0.0, 0.5 * MM, 0.5 * MM), rel=1e-9)
    assert plate[-1] - _plate_l(0.4 * MM) == pytest.approx(_strip(0.6 * MM, 0.2 * MM, 0.5 * MM), rel=1e-9)


def test_strip_term_constants_are_the_fitted_ones():
    """The via-in-pad term's constants are the fitted ones this module writes out (validation/README.md)."""
    from emsolver.pdn.plane import ports

    assert (ports.VIP_RESIDUAL_M, ports.VIP_HOLE_FRACTION, ports.STRIP_RAMP_MIN_M) == \
        (VIP_RESIDUAL_M, VIP_HOLE_FRACTION, RAMP_MIN_M)


def test_multi_pin_via_in_pad_has_no_pad_strip():
    """The via-in-pad term (Task 20d item 3, empirical since fix round 1) is a two-pad part's. A multi-pin part's pads
    are tied (its package, §4.2): no strip leaves a via in its pad, and its nodes keep the barrel term alone."""
    p = port(B2, "U1")
    assert p.nodes and p.plate_l == pytest.approx([_plate_l(R_BARREL + 0.2 * MM)] * len(p.nodes), rel=1e-9)


@pytest.mark.parametrize("side", ["F.Cu", "B.Cu"])
def test_six_layer_port_node_in_first_cavity_its_gnd_via_a_stitch(side):
    """GND In1 / VDD In2 / GND In3. C1's current enters the planes in the cavity next to its side only: its VDD via
    crosses In1/In2 (top) or In3/In2 (bottom) to VDD In2. Its GND via meets a GND plate first (In1 or In3), so it has no
    port node; it joins In1 and In3, a stitch over both cavities like any GND through via."""
    board = six_layer_gnd_vdd_gnd(parts=[_decap("C1", 20, 20, layer=side), *PARTS])
    ports, st, _ = _find(board)
    first = 0 if side == "F.Cu" else 1
    assert [(n.key, n.net, n.cavity, n.sign) for n in ports[0].nodes] == [("V0", "VDD", first, 1)]
    gnd = {s.key: s for s in st}["V1"]
    assert [(n.key, n.net, n.cavity, n.sign) for n in gnd.nodes] == [("V1", "GND", 0, 1), ("V1", "GND", 1, -1)]
    assert len(gnd.plate_l) == 1 and gnd.plate_l[0] > 0
    assert "V0" not in {s.key for s in st}  # the VDD via meets one VDD plate


def test_rail_via_port_node_above_stitch_below():  # GND In1 / VDD In2 / GND In3 / VDD In4: three cavities
    board = six_layer_gnd_vdd_gnd(parts=[_decap("C1", 20, 20), *PARTS])
    board = replace(board, zones=[*board.zones, Zone("VDD", "In4.Cu", board.zones[0].filled)])
    cavities, _ = find_cavities(board, "VDD", "GND")
    assert [(c.upper, c.lower) for c in cavities] == [("In1.Cu", "In2.Cu"), ("In2.Cu", "In3.Cu"), ("In3.Cu", "In4.Cu")]
    ports, st, _ = find_ports(board, SPEC, cavities, ["C1"])
    assert [(n.key, n.cavity, n.sign) for n in ports[0].nodes] == [("V0", 0, 1)]  # into VDD In2 only
    by_key = {s.key: s for s in st}
    # the VDD via goes on from In2 to In4: a stitch In2 -> In4 (rail -> ref in In2/In3, ref -> rail in In3/In4)
    assert [(n.cavity, n.net, n.sign) for n in by_key["V0"].nodes] == [(1, "VDD", -1), (2, "VDD", 1)]
    assert [(n.cavity, n.net, n.sign) for n in by_key["V1"].nodes] == [(0, "GND", 1), (1, "GND", -1)]
    pairs = [(n.key, n.cavity) for p in ports for n in p.nodes] + [(n.key, n.cavity) for s in st for n in s.nodes]
    assert len(pairs) == len(set(pairs))  # a via's port segment and its stitch segments never share a cavity


def test_via_connected_to_its_plate_on_the_mounting_layer_enters_there():
    """A VDD pour on F.Cu over GND In1 (cavity F.Cu/In1), cleared 1 mm around C1's GND pad. C1's VDD pad and via sit
    in that pour: its current enters the F.Cu plate at the pad, so the VDD via has no port node in In1/In2; it is a
    stitch F.Cu -> In2. The port's node is its GND via, crossing F.Cu/In1 from the rail plate's side to GND In1."""
    board = plane_pair_board(a=0.05, b=0.04, d=0.2e-3, parts=[_decap("C1", 20, 20)])
    pour = Zone("VDD", "F.Cu", fill_around(20 * MM, 19.5 * MM, 21 * MM, 20.5 * MM))
    board = replace(board, zones=[*board.zones, pour])
    spec = RailSpec("VDD", 1.0, "", [])
    cavities, _ = find_cavities(board, "VDD", "GND")
    assert [(c.upper, c.lower, c.rail_layer) for c in cavities] == [("F.Cu", "In1.Cu", "F.Cu"),
                                                                    ("In1.Cu", "In2.Cu", "In2.Cu")]
    ports, st, _ = find_ports(board, spec, cavities, ["C1"])
    assert [(n.key, n.net, n.cavity, n.sign) for n in ports[0].nodes] == [("V1", "GND", 0, 1)]
    assert [(s.key, [(n.cavity, n.sign) for n in s.nodes]) for s in st] == [("V0", [(0, -1), (1, 1)])]


def test_port_outside_cavity_noted():  # decap and a load placed in the gap of the split GND (no overlap there)
    parts = [_decap("C1", 5, 20), _decap("C9", 25, 20), _ic("U1", 8, 10), _vrm("U2", 45, 20), _ic("U3", 25, 30)]
    board = split_gnd_board(parts=parts)
    spec = RailSpec("VDD", 1.0, "U2", [("U1", 1.0), ("U3", 0.5)], port_ref="U1")
    ports, _, notes = _find(board, spec=spec, decap_refs=("C1", "C9"))
    by_name = {p.name: p for p in ports}
    assert by_name["C9"].nodes == () and any("C9" in n for n in notes)
    assert [(n.net, n.cavity) for n in by_name["C1"].nodes] == [("VDD", 0)]  # over the left island
    c9 = next(n for n in notes if "C9" in n)
    assert c9.severity == CAUTION and "not over" in c9 and by_name["C9"].notes == (c9,)
    u3 = next(n for n in notes if "U3" in n)
    assert by_name["U3"].nodes == () and u3.severity == UNVALIDATED  # a load out of the model: the result is not held
    assert len(notes) == 2


def test_not_locally_connected_noted():  # pads only, no via reaches the planes
    board = plane_pair_board(a=0.05, b=0.04, d=0.2e-3, parts=[_decap("C4", 20, 20, via=False), *PARTS])
    ports, _, notes = _find(board, decap_refs=("C4",))
    assert ports[0].nodes == () and len(notes) == 1 and "C4" in notes[0] and "not locally connected" in notes[0]


def test_plated_hole_is_a_node():  # a through-hole cap: its VDD hole is the attached "via"
    board = plane_pair_board(a=0.05, b=0.04, d=0.2e-3, parts=PARTS)
    every = tuple(c.name for c in board.stackup.copper)
    pads = [Pad("C5", "1", "VDD", every, "circle", (20 * MM, 20 * MM), (1.6 * MM, 1.6 * MM), 0.0, drill=0.8 * MM),
            Pad("C5", "2", "GND", every, "circle", (22.5 * MM, 20 * MM), (1.6 * MM, 1.6 * MM), 0.0, drill=0.8 * MM)]
    fp = Footprint("C5", "100u", "Capacitor_THT:CP_Radial_D5.0mm_P2.50mm", "F.Cu", (21.25 * MM, 20 * MM), 0.0)
    board = replace(board, pads=[*board.pads, *pads], footprints=[*board.footprints, fp])
    p = port(board, "C5", decap_refs=("C5",))
    assert [(n.key, n.net, n.sign) for n in p.nodes] == [("HC5.1", "VDD", 1)]
    assert p.nodes[0].r == pytest.approx(0.4 * MM + PLATING_DEFAULT_M)


def test_missing_ref_noted_not_crashed():
    spec = RailSpec("VDD", 1.0, "U2", [("U7", 1.0), ("U1", 2.0)], port_ref="U1")
    ports, _, notes = _find(B_TOP, spec=spec)
    assert [p.name for p in ports] == ["C1", "U1", "U2"] and any("U7" in n and "not on the board" in n for n in notes)


def test_via_in_pad_field_every_via_a_node():  # a 3 x 3 mm VRM output pad with 3 x 3 vias in it: 9 nodes, no cap
    board = plane_pair_board(a=0.05, b=0.04, d=0.2e-3, parts=[_ic("U1", 30, 20)])
    pads = [Pad("U2", "1", "VDD", ("F.Cu",), "rect", (10 * MM, 10 * MM), (3 * MM, 3 * MM), 0.0),
            Pad("U2", "2", "GND", ("F.Cu",), "rect", (14 * MM, 10 * MM), (1 * MM, 1 * MM), 0.0)]
    field = [Via("VDD", ((9 + i) * MM, (9 + j) * MM), 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu"))
             for i in range(3) for j in range(3)]
    gnd = Via("GND", (14 * MM, 10 * MM), 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu"))
    fp = Footprint("U2", "VRM", "Package_TO_SOT_SMD:TO-252-2", "F.Cu", (12 * MM, 10 * MM), 0.0)
    board = replace(board, pads=[*board.pads, *pads], vias=[*board.vias, *field, gnd],
                    footprints=[*board.footprints, fp])
    u2 = port(board, "U2", decap_refs=())
    first = len(board.vias) - 10
    assert sorted(n.key for n in u2.nodes) == sorted(f"V{first + k}" for k in range(9))
    assert u2.xy == pytest.approx((10 * MM, 10 * MM)) and {n.net for n in u2.nodes} == {"VDD"}


# ---- Rule A (design addendum A; rulings R2.1-R2.4): a pad lying on a plate of its net is a node of that plate -------

ROOT = Path(__file__).resolve().parents[2]
DEMO_PORTS = Path(__file__).parent / "data" / "demo_plane_ports.json"  # find_ports on the demo, frozen at b01d5e7
LINK_PAD = (0.8 * MM, 0.95 * MM)  # zero_ohm_link's pads (R_0603_1608Metric), 1.65 mm apart
LINK_SPEC = RailSpec("VDD", 1.0, "R1", [])


def _link_board(x_mm=20.0, parts=()):
    """The rail on F.Cu over GND In1 (one cavity, F.Cu/In1.Cu, d 0.2 mm, over the 50 x 40 mm board) and the VRM R1, a
    0R link centred at (x_mm, 20) mm: pad 1 on SW, pad 2 on VDD, no vias (Kria's R161, R162, R156)."""
    return plane_pair_board(a=0.05, b=0.04, d=0.2e-3, rail_layer="F.Cu", ref_layer="In1.Cu",
                            parts=[zero_ohm_link("R1", (x_mm * MM, 20 * MM)), *parts])


def test_link_pad_on_the_rail_plate_is_a_node():
    """R1 gets no node from vias (it has none) and has no GND pad: its VDD pad, on F.Cu and on the F.Cu rail plate, is
    a node of the F.Cu/In1.Cu cavity at the pad's centre, of the pad's equivalent radius for uniform current (ruling
    R2.1: 0.2235 (w + h)), sign +1 as every port node (R2.4), with a zero plate segment and no note."""
    board = _link_board()
    cavities, _ = find_cavities(board, "VDD", "GND")
    assert [(c.index, c.upper, c.lower, c.rail_layer) for c in cavities] == [(0, "F.Cu", "In1.Cu", "F.Cu")]
    ports, _, notes = find_ports(board, LINK_SPEC, cavities, [])
    r1 = {p.name: p for p in ports}["R1"]
    pad = next(p for p in board.pads if p.ref == "R1" and p.number == "2")
    assert r1.kind == "vrm" and r1.connection == "on_plate"
    assert [(n.key, n.net, n.cavity, n.sign, n.pad) for n in r1.nodes] == [("PR1.2", "VDD", 0, 1, True)]
    assert r1.nodes[0].xy == pad.center
    assert r1.nodes[0].r == pytest.approx(0.2235 * (LINK_PAD[0] + LINK_PAD[1]), rel=1e-12)
    assert r1.plate_l == (0.0,)
    assert r1.notes == () and notes == []  # no "not locally connected" note


@pytest.mark.parametrize("gap_mm", [0.04, 0.06])
def test_pad_off_the_plate_by_more_than_the_tolerance_is_not_a_node(gap_mm):
    """R1 moved right until its VDD pad's copper is gap_mm beyond the plates' edge (x = 50 mm): measured from the
    pad's copper to the cavity (ruling R2.4), within PAD_ON_PLATE_TOL (0.05 mm) it is still a node; 0.06 mm out it
    is not, and the port keeps today's note."""
    from emsolver.pdn.plane.ports import PAD_ON_PLATE_TOL_M

    assert PAD_ON_PLATE_TOL_M == 0.05e-3
    board = _link_board(50 + gap_mm - (1.65 - LINK_PAD[0] / MM) / 2)  # pad 2's left edge at 50 mm + gap_mm
    pad = next(p for p in board.pads if p.ref == "R1" and p.number == "2")
    assert pad.center[0] - LINK_PAD[0] / 2 == pytest.approx((50 + gap_mm) * MM, rel=1e-12)
    cavities, _ = find_cavities(board, "VDD", "GND")
    ports, _, notes = find_ports(board, LINK_SPEC, cavities, [])
    r1 = ports[0]
    if gap_mm < 0.05:
        assert [n.key for n in r1.nodes] == ["PR1.2"] and r1.connection == "on_plate" and notes == []
        return
    assert r1.nodes == () and r1.plate_l == () and r1.connection == "vias"
    assert notes == [("R1 (vrm) is not locally connected: no via from its pads reaches a VDD/GND cavity within 10 "
                      "mm")]
    assert notes[0].severity == UNVALIDATED and r1.notes == tuple(notes)


def test_part_with_a_reference_pad_keeps_todays_handling():
    """Rule A is only for a part with no pad on the reference net (the regulator's 0R link): a decap with no via whose
    VDD pad lies on the F.Cu rail plate, but which has a GND pad, still has no node and today's note (Task 3's copper
    paths connect it)."""
    board = _link_board(parts=[_decap("C4", 30, 20, via=False)])
    cavities, _ = find_cavities(board, "VDD", "GND")
    ports, _, notes = find_ports(board, LINK_SPEC, cavities, ["C4"])
    c4 = {p.name: p for p in ports}["C4"]
    assert c4.nodes == () and c4.connection == "vias"
    assert [str(n) for n in notes] == [("C4 (decap) is not locally connected: no via from its pads reaches a VDD/GND "
                                        "cavity within 10 mm")]


def _frozen(ports, stitches, notes) -> dict:
    """find_ports' result as JSON data: every field of every port (but connection, new with rule A), stitch and note."""
    def nodes(ns):
        return [[n.key, n.net, n.cavity, list(n.xy), n.r, n.sign] for n in ns]

    return {"ports": [{"name": p.name, "kind": p.kind, "ref": p.ref, "xy": list(p.xy), "layer": p.layer,
                       "nodes": nodes(p.nodes), "plate_l": list(p.plate_l),
                       "notes": [[str(n), n.severity] for n in p.notes]} for p in ports],
            "stitches": [{"key": s.key, "nodes": nodes(s.nodes), "plate_l": list(s.plate_l), "run": list(s.run)}
                         for s in stitches],
            "notes": [[str(n), n.severity] for n in notes]}


def _same(got, want, path="$"):
    """got == want, floats to 1e-12 relative (the last digits of a log or a distance may move between platforms)."""
    if isinstance(want, float):
        assert isinstance(got, float) and math.isclose(got, want, rel_tol=1e-12, abs_tol=1e-18), (path, got, want)
    elif isinstance(want, dict):
        assert isinstance(got, dict) and list(got) == list(want), (path, list(got), list(want))
        for k in want:
            _same(got[k], want[k], f"{path}.{k}")
    elif isinstance(want, list):
        assert isinstance(got, list) and len(got) == len(want), (path, len(got), len(want))
        for i, (g, w) in enumerate(zip(got, want)):
            _same(g, w, f"{path}[{i}]")
    else:
        assert got == want, (path, got, want)


def _demo_find_ports(decap_refs):
    project = load_project(ROOT / "examples" / "demo" / "demo.project.toml")
    board = load_kicad_pcb(project.board_path)
    spec = project.rails[0]
    cavities, _ = find_cavities(board, spec.net, spec.ref_net)
    return find_ports(board, spec, cavities, decap_refs)


def test_decap_with_a_via_node_is_unchanged():
    """Rule A leaves a port that gets nodes from its vias as it was, and a port with a reference pad: on the demo
    board (its decaps, U1 and the VRM U3 through vias; U5 on B.Cu with a GND pad and no via) find_ports gives what it
    gave before rule A (DEMO_PORTS, frozen at b01d5e7 with the same decap refs), every port by its vias."""
    frozen = json.loads(DEMO_PORTS.read_text())
    ports, stitches, notes = _demo_find_ports(frozen["decap_refs"])
    _same(_frozen(ports, stitches, notes), {k: frozen[k] for k in ("ports", "stitches", "notes")})
    assert [p.connection for p in ports] == ["vias"] * len(ports)
    assert not any(n.pad for p in ports for n in p.nodes)
