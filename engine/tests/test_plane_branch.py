"""Branch inductance of the plane model's ports, from the pads down to the near plate (spec §4.3).

Boards from validation/cases.py: 4-layer F.Cu | 0.1 mm | GND In1 | cavity | VDD In2 | 0.1 mm | B.Cu
(plane_pair_board), 6-layer GND In1 / VDD In2 / GND In3 (six_layer_gnd_vdd_gnd), GND split under VDD
(split_gnd_board); copper 35 um. The mount-L reference cases (mount_l_cases.json) are drawn on the 4-layer stack as
tools/fasthenry/make_cases.py draws them: rail pad left, return pad right, escapes outward along x.
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import replace

import numpy as np
import pytest
from cases import fill_around, plane_pair_board, six_layer_gnd_vdd_gnd, split_gnd_board, zero_ohm_link

from emsolver.constants import PLATING_DEFAULT_M
from emsolver.model import Dielectric, Footprint, Pad, Stackup, Track, Via, Zone
from emsolver.notes import CAUTION
from emsolver.pdn.decap_detect import MOUNTING_L
from emsolver.pdn.mounting import (
    load_cases,
    microstrip_l_per_m,
    mount_geometry,
    mount_inductance,
    pad_pitch_m,
    reference_case,
)
from emsolver.pdn.plane.branch import Branches, port_branches
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.ports import find_ports
from emsolver.project import RailSpec

MM = 1e-3
T_CU = 35e-6
CASES = {c["geometry"]["name"]: c for c in load_cases()["cases"]}
ONE_VIA = sorted(n for n, c in CASES.items() if c["geometry"]["vias_per_pad"] == 1)
AT = (25 * MM, 20 * MM)  # part centre on the 50 x 40 mm board


def _decap(ref, x, y, layer="F.Cu", via=True, gnd_via=None):  # 0402-like: VDD pad left, GND pad right, 1 mm apart
    gnd_via = via if gnd_via is None else gnd_via
    return {"ref": ref, "kind": "decap", "at": (x * MM, y * MM), "pkg": "Capacitor_SMD:C_0402_1005Metric",
            "value": "100n", "layer": layer, "pins": [(-0.5 * MM, 0.0, "VDD", via), (0.5 * MM, 0.0, "GND", gnd_via)]}


def _ports(board, decap_refs=("C1",), sinks=()):
    spec = RailSpec("VDD", 1.0, "", list(sinks))
    cavities, _ = find_cavities(board, "VDD", "GND")
    ports, _, _ = find_ports(board, spec, cavities, list(decap_refs))
    return {p.name: p for p in ports}, cavities


def _branches(board, ref, **kw) -> Branches | None:
    ports, cavities = _ports(board, **kw)
    return port_branches(board, ports[ref], "VDD", "GND", cavities)


def _case_board(geo: dict):
    """C1 of one mount-L case at AT: 1 via per pad, via-in-pad or a straight escape trace from the middle of the outer
    pad edge to the via, on plane_pair_board's stack with the F.Cu-In1 dielectric set to the case's depth."""
    assert geo["plane_t_mm"] == pytest.approx(T_CU / MM) and geo["plating_mm"] == pytest.approx(PLATING_DEFAULT_M / MM)
    board = plane_pair_board(a=0.05, b=0.04, d=geo["cavity_mm"] * MM)
    st = board.stackup
    st = Stackup(st.copper, [Dielectric(geo["depth_mm"] * MM, 4.3, 0.02), *st.dielectrics[1:]])
    pitch, plen, pw = geo["pad_pitch_mm"] * MM, geo["pad_len_mm"] * MM, geo["pad_w_mm"] * MM
    esc, drill = geo["escape_mm"] * MM, geo["via_drill_mm"] * MM
    pads, vias, tracks = [], [], []
    for n, (sign, net) in enumerate(((-1, "VDD"), (1, "GND")), 1):
        cx = AT[0] + sign * pitch / 2
        pads.append(Pad("C1", str(n), net, ("F.Cu",), "rect", (cx, AT[1]), (plen, pw), 0.0))
        vx = cx + sign * (plen / 2 + esc if esc > 0 else 0.0)
        vias.append(Via(net, (vx, AT[1]), drill + 0.15 * MM, drill, ("F.Cu", "B.Cu")))
        if esc > 0:
            tracks.append(Track("F.Cu", net, (cx + sign * plen / 2, AT[1]), (vx, AT[1]), geo["escape_w_mm"] * MM))
    fp = Footprint("C1", "100n", "Capacitor_SMD:C_0402_1005Metric", "F.Cu", AT, 0.0)
    return replace(board, stackup=st, pads=pads, vias=vias, tracks=tracks, footprints=[fp])


def _bga(escapes: bool):
    """U1: 4 x 4 balls at 1 mm pitch, VDD and GND alternating (checkerboard), 0.5 mm square pads. escapes: a dogbone
    to a via 0.5 mm diagonally off each ball (0.15 mm trace); else via-in-pad."""
    pins, vias, tracks = [], [], []
    for i in range(4):
        for j in range(4):
            dx, dy = (i - 1.5) * MM, (j - 1.5) * MM
            net = "VDD" if (i + j) % 2 == 0 else "GND"
            pins.append((dx, dy, net, not escapes))
            if escapes:
                c, v = (AT[0] + dx, AT[1] + dy), (AT[0] + dx + 0.5 * MM, AT[1] + dy + 0.5 * MM)
                vias.append(Via(net, v, 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu")))
                tracks.append(Track("F.Cu", net, c, v, 0.15 * MM))
    part = {"ref": "U1", "kind": "load", "at": AT, "pkg": "BGA-16", "pins": pins}
    board = plane_pair_board(a=0.05, b=0.04, d=0.2e-3, parts=[part])
    return replace(board, vias=[*board.vias, *vias], tracks=[*board.tracks, *tracks])


def _ptied(b: Branches) -> float:
    """The port's inductance with every node at one voltage: 1 / (1^T l^-1 1)."""
    one = np.ones(b.l.shape[0])
    return 1.0 / float(one @ np.linalg.solve(b.l, one))


@pytest.mark.parametrize("case", ONE_VIA)
def test_two_pad_one_via_each_equals_mount_inductance_near(case):
    assert {"via_in_pad", "short_escape", "long_escape"} <= set(ONE_VIA)
    g, _ = reference_case(CASES[case]["geometry"])
    b = _branches(_case_board(CASES[case]["geometry"]), "C1")
    assert not b.fallback and not b.tied and b.note is None and b.port == "C1"
    assert b.l.shape == (1, 1)
    assert b.l[0, 0] == pytest.approx(mount_inductance(g, pad_pitch_m(g), closure="near").total_h, rel=1e-9)


def test_two_vias_per_pad_tied_equals_mount_inductance_near():  # k = 2: the Schur complement with mutuals
    geo = CASES["two_vias_short_escape"]["geometry"]
    board = _case_board(geo)  # one via per pad
    y = geo["via_pitch_mm"] / 2 * MM  # each pad's via moved to +-y, a second one at -+y, each with its own trace
    vias, tracks = [], []
    for v, t in zip(board.vias, board.tracks):
        for s in (-1, 1):
            vias.append(replace(v, center=(v.center[0], AT[1] + s * y)))
            tracks.append(replace(t, end=(t.end[0], AT[1] + s * y)))
    board = replace(board, vias=vias, tracks=tracks)
    b = _branches(board, "C1")
    assert b.l.shape == (2, 2) and not b.fallback
    g, why = mount_geometry(board, "C1", "VDD", "GND", ("In2.Cu", "In1.Cu"))
    assert why is None and len(g.rail.vias) == 2 and len(g.ret.vias) == 2
    assert _ptied(b) == pytest.approx(mount_inductance(g, pad_pitch_m(g), closure="near").total_h, rel=1e-9)
    assert b.l[0, 0] == pytest.approx(b.l[1, 1], rel=1e-12) and 0 < b.l[0, 1] < b.l[0, 0]


# mount_inductance(...).total_h of each reference case on main (f7aa82b, before the closure argument existed)
FAR_TOTAL_MAIN = {"via_in_pad": 2.9032209931301434e-10, "short_escape": 7.182826228179352e-10,
                  "long_escape": 1.5667819222226381e-09, "via_in_pad_thick": 1.0942614435376737e-09,
                  "short_escape_thick": 2.086561221589475e-09, "two_vias_short_escape": 5.490042621799195e-10}


def _strips(geo: dict, run_m: float, escape_m: float) -> float:
    """A two-pad part's surface loop over its near plate, h_s = depth (R20.5): the body (pad centre to pad centre)
    and both pads' runs beyond their centre at the pad width, both escapes at the trace width, each ending half a
    barrel radius short of its via's centre (the loop closes down the barrel's wall, not its axis)."""
    h = geo["depth_mm"] * MM
    r = geo["via_drill_mm"] / 2 * MM + PLATING_DEFAULT_M
    l_pad, l_esc = microstrip_l_per_m(geo["pad_w_mm"] * MM, h), microstrip_l_per_m(geo["escape_w_mm"] * MM, h)
    escape = max(0.0, escape_m - r / 2) if escape_m > 0 else 0.0
    return l_pad * geo["pad_pitch_mm"] * MM + 2 * l_pad * run_m + 2 * l_esc * escape


@pytest.mark.parametrize("case", ONE_VIA)
def test_two_pad_branch_is_its_surface_strips(case):
    """R20.5 (FastHenry on the physical copper, Task 20a): the strips already run to the via centres and hold the loop
    down to the near plate, so a two-pad part's branch has no via-pair term on top; the escape leaves from the outer
    pad edge, so the pad's run from its centre to that edge is real copper beyond the body."""
    geo = CASES[case]["geometry"]
    esc = geo["escape_mm"] * MM
    run = geo["pad_len_mm"] / 2 * MM if esc > 0 else 0.0
    b = _branches(_case_board(geo), "C1")
    assert not b.fallback and b.l.shape == (1, 1)
    assert b.l[0, 0] == pytest.approx(_strips(geo, run, esc), rel=1e-9)
    g, body = reference_case(geo)
    near = mount_inductance(g, body, closure="near")
    assert near.total_h == pytest.approx(_strips(geo, run, esc), rel=1e-9)
    assert near.via_h == 0 and near.total_h == near.surface_h


def _sideways_board(geo: dict):
    """C1 of a mount-L case with each escape leaving its pad sideways (+y), as KiCad draws a fan-out: the trace from
    the pad centre to a via pad_w / 2 + escape above it."""
    board = _case_board({**geo, "escape_mm": 0.0})
    pw, esc = geo["pad_w_mm"] * MM, geo["escape_mm"] * MM
    vias, tracks = [], []
    for pad, via in zip(board.pads, board.vias):
        top = (pad.center[0], pad.center[1] + pw / 2 + esc)
        vias.append(replace(via, center=top))
        tracks.append(Track("F.Cu", pad.net, pad.center, top, geo["escape_w_mm"] * MM))
    return replace(board, vias=vias, tracks=tracks)


def test_sideways_escape_has_no_pad_run():
    """R20.5: an escape that leaves the pad sideways starts at the pad edge; the run from the pad centre to that edge
    lies across the body strip (pad width, centre to centre), which already holds it: no pad run."""
    geo = CASES["short_escape"]["geometry"]
    board = _sideways_board(geo)
    b = _branches(board, "C1")
    assert not b.fallback and b.l.shape == (1, 1)
    assert b.l[0, 0] == pytest.approx(_strips(geo, 0.0, geo["escape_mm"] * MM), rel=1e-9)
    g, why = mount_geometry(board, "C1", "VDD", "GND", ("In2.Cu", "In1.Cu"))
    assert why is None
    assert mount_inductance(g, pad_pitch_m(g), closure="near").total_h == pytest.approx(b.l[0, 0], rel=1e-9)


def test_two_vias_in_one_pad_without_escape_is_not_singular():
    """Two vias in each pad, no escape (a common 0603 / 0805 fan-out): without the via-pair term the two branches of
    a pad would be one conductor (a singular l, the flat fallback). The common loop is dropped, the via-to-via
    partials kept: SPD, and with every node tied the L is the body alone (both vias sideways of the pad centre)."""
    geo = {**CASES["via_in_pad"]["geometry"], "pad_len_mm": 0.8, "pad_w_mm": 1.0}
    board = _case_board(geo)
    board = replace(board, vias=[replace(v, center=(v.center[0], AT[1] + s * 0.25 * MM)) for v in board.vias
                                 for s in (-1, 1)])
    b = _branches(board, "C1")
    assert not b.fallback and b.note is None and b.l.shape == (2, 2)
    assert np.all(np.linalg.eigvalsh(b.l) > 0) and b.l[0, 1] < b.l[0, 0]
    assert _ptied(b) == pytest.approx(_strips(geo, 0.0, 0.0), rel=1e-9)
    g, why = mount_geometry(board, "C1", "VDD", "GND", ("In2.Cu", "In1.Cu"))
    assert why is None and len(g.rail.vias) == 2
    assert mount_inductance(g, pad_pitch_m(g), closure="near").total_h == pytest.approx(_ptied(b), rel=1e-9)


def test_far_closure_default_unchanged():
    assert set(FAR_TOTAL_MAIN) == set(CASES)
    for name, case in CASES.items():
        g, body = reference_case(case["geometry"])
        far = mount_inductance(g, body)
        assert far.total_h == pytest.approx(FAR_TOTAL_MAIN[name], rel=1e-12), name  # main's legacy value
        assert far == mount_inductance(g, body, closure="far")  # every field, bit for bit
        near = mount_inductance(g, body, closure="near")
        assert near.via_h < far.via_h and near.total_h < far.total_h
    with pytest.raises(ValueError, match="closure"):
        mount_inductance(g, body, closure="mid")


def test_near_closure_on_the_near_plate_has_no_via_term():  # depth 0: nothing between the pads and the near plate
    geo = {**CASES["two_vias_short_escape"]["geometry"], "escape_mm": 0.0}  # 2 vias in each pad: no series L at all
    g, body = reference_case(geo)
    g0 = dataclasses.replace(g, depth_m=0.0)
    m = mount_inductance(g0, body, closure="near")
    assert m.via_h == 0 and m.total_h == m.surface_h and 0 < m.total_h < mount_inductance(g0, body).total_h


def _bga_args(escapes):
    board = _bga(escapes)
    ports, cavities = _ports(board, decap_refs=(), sinks=[("U1", 1.0)])
    return board, ports["U1"], "VDD", "GND", cavities


@pytest.mark.parametrize("escapes", [False, True])
def test_multi_pin_symmetric_pd(escapes):  # 4 x 4 BGA field: 8 VDD balls attached, 8 GND balls the return
    args = _bga_args(escapes)
    u1 = args[1]
    assert len(u1.nodes) == 8 and {n.net for n in u1.nodes} == {"VDD"}
    b = port_branches(*args)
    assert b.l.shape == (8, 8) and not b.fallback and not b.tied and b.note is None
    assert np.allclose(b.l, b.l.T, rtol=0, atol=0) and np.all(np.linalg.eigvalsh(b.l) > 0)
    off = b.l - np.diag(np.diag(b.l))
    assert np.all(np.diag(b.l)[:, None] > off)  # a branch's own loop exceeds its coupling to any other
    assert _ptied(b) < np.min(np.diag(b.l)) / 4  # 8 balls in parallel
    with pytest.raises(ValueError):
        b.l[0, 0] = 0.0  # read-only: Branches is frozen


def test_multi_pin_escape_adds_to_its_own_branch():  # the dogbone field is the via-in-pad field shifted, plus traces
    ia, ib = port_branches(*_bga_args(False)), port_branches(*_bga_args(True))
    assert np.all(np.diag(ib.l) > np.diag(ia.l))


def test_bottom_mounted_mirrors_top():  # B.Cu: GND via attached, VDD via the return; same depth, same L
    top = plane_pair_board(a=0.05, b=0.04, d=0.2e-3, parts=[_decap("C1", 20, 20)])
    bot = plane_pair_board(a=0.05, b=0.04, d=0.2e-3, parts=[_decap("C1", 20, 20, layer="B.Cu")])
    bt, bb = _branches(top, "C1"), _branches(bot, "C1")
    assert bt.l.shape == bb.l.shape == (1, 1)
    assert bb.l[0, 0] == pytest.approx(bt.l[0, 0], rel=1e-12)


def test_fallback_branch_flat_l():  # decap with no via reaching the pair
    board = plane_pair_board(a=0.05, b=0.04, d=0.2e-3, parts=[_decap("C4", 20, 20, via=False)])
    ports, _ = _ports(board, decap_refs=("C4",))
    assert ports["C4"].nodes == ()
    b = _branches(board, "C4", decap_refs=("C4",))
    assert b.fallback and b.tied and b.l.shape == (1, 1) and b.l[0, 0] == MOUNTING_L
    assert "not locally connected" in b.note and "C4" in b.note and b.note.severity == CAUTION


@pytest.mark.parametrize("rail_pads", [1, 2])
def test_on_plate_port_has_a_zero_branch(rail_pads):
    """A port whose rail pads lie on the rail plate (find_ports' rule A, connection "on_plate": a 0R link R1, the
    VRM; with two VDD pads, k = 2) enters the plate at its pads: no escape, via or strip between the pads and the
    plate, so its branch matrix is all zeros, (k, k), one branch per node (not tied), no fallback, no note."""
    link = zero_ohm_link("R1", (20 * MM, 20 * MM))
    if rail_pads == 2:
        link["pins"].append((2 * 1.65 * MM, 0.0, "VDD", False))
    board = plane_pair_board(a=0.05, b=0.04, d=0.2e-3, rail_layer="F.Cu", ref_layer="In1.Cu", parts=[link])
    cavities, _ = find_cavities(board, "VDD", "GND")
    (port,), _, _ = find_ports(board, RailSpec("VDD", 1.0, "R1", []), cavities, [])
    assert port.connection == "on_plate" and len(port.nodes) == rail_pads
    b = port_branches(board, port, "VDD", "GND", cavities)
    assert b.port == "R1" and b.l.shape == (rail_pads, rail_pads) and not b.l.any()
    assert not b.fallback and not b.tied and b.note is None and not b.l.flags.writeable


def test_return_not_locally_connected_falls_back():  # VDD via attached, but no GND via from the GND pad
    board = plane_pair_board(a=0.05, b=0.04, d=0.2e-3, parts=[_decap("C1", 20, 20, gnd_via=False)])
    ports, _ = _ports(board)
    assert len(ports["C1"].nodes) == 1
    b = _branches(board, "C1")
    assert b.fallback and b.tied and b.l.shape == (1, 1) and b.l[0, 0] == MOUNTING_L  # on the VDD node
    assert "not locally connected" in b.note and "C1.2" in b.note and b.note.severity == CAUTION


def test_coincident_rail_and_return_vias_fall_back():  # a GND via touching the VDD via: a short, no real loop
    board = plane_pair_board(a=0.05, b=0.04, d=0.2e-3, parts=[_decap("C1", 20, 20, gnd_via=False)])
    gnd = Via("GND", (19.7 * MM, 20 * MM), 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu"))
    trace = Track("F.Cu", "GND", (20.5 * MM, 20 * MM), (19.7 * MM, 20 * MM), 0.15 * MM)
    board = replace(board, vias=[*board.vias, gnd], tracks=[*board.tracks, trace])
    b = _branches(board, "C1")
    assert b.fallback and b.tied and b.l[0, 0] == MOUNTING_L and "coincide" in b.note and b.note.severity == CAUTION


def test_port_outside_cavity_has_no_branches():  # C9 in the gap of the split GND: dropped from Z_board (Task 3 note)
    board = split_gnd_board(parts=[_decap("C1", 5, 20), _decap("C9", 25, 20)])
    ports, cavities = _ports(board, decap_refs=("C1", "C9"))
    assert ports["C9"].nodes == () and any("not over" in n for n in ports["C9"].notes)
    assert port_branches(board, ports["C9"], "VDD", "GND", cavities) is None
    assert port_branches(board, ports["C1"], "VDD", "GND", cavities).l.shape == (1, 1)


def test_six_layer_port_is_one_branch_into_the_first_cavity():
    """GND In1 / VDD In2 / GND In3, top decap: the port's only node is its VDD via in In1/In2; its GND via is a
    stitch In1 -> In3, the return to In1 here, not a second branch. Same l as on the 4-layer board (same pads, vias,
    depth to GND In1): no second block, pads and body counted once."""
    board = six_layer_gnd_vdd_gnd(parts=[_decap("C1", 20, 20)])
    ports, cavities = _ports(board)
    assert [(n.key, n.cavity, n.sign) for n in ports["C1"].nodes] == [("V0", 0, 1)]
    b = port_branches(board, ports["C1"], "VDD", "GND", cavities)
    assert b.l.shape == (1, 1) and not b.fallback and not b.tied and b.note is None
    four = _branches(plane_pair_board(a=0.05, b=0.04, d=0.2e-3, parts=[_decap("C1", 20, 20)]), "C1")
    assert b.l[0, 0] == pytest.approx(four.l[0, 0], rel=1e-12)


def test_nodes_in_two_cavities_fall_back_tied():
    """GND In1 cleared around C1's GND via (it passes In1 in an antipad): the GND via's first GND plate is In3, so it
    is a node in In2/In3 while the VDD via is one in In1/In2. No common near plate: the flat branch on both nodes."""
    board = six_layer_gnd_vdd_gnd(parts=[_decap("C1", 20, 20)])
    hole = fill_around(20.1 * MM, 19.6 * MM, 20.9 * MM, 20.4 * MM)
    board = replace(board, zones=[Zone("GND", "In1.Cu", hole) if z.layer == "In1.Cu" else z for z in board.zones])
    ports, cavities = _ports(board)
    assert [(n.key, n.cavity) for n in ports["C1"].nodes] == [("V0", 0), ("V1", 1)]
    b = port_branches(board, ports["C1"], "VDD", "GND", cavities)
    assert b.fallback and b.tied and b.l.shape == (1, 1) and b.l[0, 0] == MOUNTING_L
    assert "C1" in b.note and "In1.Cu/In2.Cu" in b.note and "In2.Cu/In3.Cu" in b.note and b.note.severity == CAUTION


def _same_spot():  # two VDD vias drilled at one spot: one conductor, two nodes
    board = plane_pair_board(a=0.05, b=0.04, d=0.2e-3, parts=[_decap("C1", 20, 20)])
    return replace(board, vias=[*board.vias, board.vias[0]])


def _on_its_near_plate():
    """GND plate on F.Cu (cleared 1 mm around C1's VDD pad) over VDD In1: C1 sits on its near plate (h_v = 0). Its
    VDD pad is 1 x 0.5 mm with two vias in it and no escape: two nodes with the same pad-to-plate path."""
    board = plane_pair_board(a=0.05, b=0.04, d=0.2e-3, rail_layer="In1.Cu", ref_layer="F.Cu")
    gnd = Zone("GND", "F.Cu", fill_around(18.8 * MM, 19.5 * MM, 20.1 * MM, 20.5 * MM))
    pads = [Pad("C1", "1", "VDD", ("F.Cu",), "rect", (19.5 * MM, 20 * MM), (1.0 * MM, 0.5 * MM), 0.0),
            Pad("C1", "2", "GND", ("F.Cu",), "rect", (20.5 * MM, 20 * MM), (0.5 * MM, 0.5 * MM), 0.0)]
    vias = [Via("VDD", ((19.5 + dx) * MM, 20 * MM), 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu")) for dx in (-0.25, 0.25)]
    fp = Footprint("C1", "100n", "Capacitor_SMD:C_0402_1005Metric", "F.Cu", (20 * MM, 20 * MM), 0.0)
    zones = [gnd if z.net == "GND" else z for z in board.zones]
    return replace(board, zones=zones, pads=pads, vias=vias, footprints=[fp])


@pytest.mark.parametrize("make", [_same_spot, _on_its_near_plate])
def test_coincident_legs_are_one_leg_not_a_fallback(make):  # ruling R8.6 (c)
    """Two nodes on one conductor (two vias drilled at one spot; two vias in one pad on the near plate, no escape):
    their rows of l coincide, so they are one leg ending on both columns (equal rows), not the flat fallback."""
    board = make()
    ports, _ = _ports(board)
    assert len(ports["C1"].nodes) == 2 and {n.cavity for n in ports["C1"].nodes} == {0}
    b = _branches(board, "C1")
    assert not b.fallback and not b.tied and b.note is None and b.l.shape == (2, 2) and b.l[0, 0] > 0
    assert b.l[0, 0] == b.l[0, 1] == b.l[1, 0] == b.l[1, 1]


def test_singular_matrix_falls_back_naming_the_port(monkeypatch):  # never a ValueError that stops the rail
    """An l that stays singular once coincident legs are one (no two rows alike, R8.6 (c)): the flat fallback."""
    from emsolver.pdn.plane import branch
    board = _on_its_near_plate()
    monkeypatch.setattr(branch, "_block", lambda *_a, **_k: np.array([[1.0, 2.0], [2.0, 4.0]]) * 1e-10)
    b = _branches(board, "C1")
    assert b.fallback and b.tied and b.l.shape == (1, 1) and b.l[0, 0] == MOUNTING_L
    assert "C1" in b.note and "singular" in b.note and b.note.severity == CAUTION


def _via_field_part(order: list[int] | None = None):
    """U3 as the demo's VRM: a 1.6 x 2.6 mm VDD pad and a GND pad 3.2 mm apart, each with a 2 x 3 field of vias in it
    (1 mm pitch, the pad centre between the columns: two vias 0.5 mm from it, four 1.12 mm). `order`: the board's
    via list permuted (board.vias[i] = the unpermuted list's [order[i]])."""
    board = plane_pair_board(a=0.05, b=0.04, d=0.2e-3)
    cx, cy = AT
    pads, vias = [], []
    for n, (sign, net) in enumerate(((-1, "VDD"), (1, "GND")), 1):
        px = cx + sign * 1.6 * MM
        pads.append(Pad("U3", str(n), net, ("F.Cu",), "rect", (px, cy), (1.6 * MM, 2.6 * MM), 0.0))
        vias += [Via(net, (px + dx * MM, cy + dy * MM), 0.6 * MM, 0.3 * MM, ("F.Cu", "B.Cu"))
                 for dx in (-0.5, 0.5) for dy in (-1.0, 0.0, 1.0)]
    if order is not None:
        vias = [vias[i] for i in order]
    fp = Footprint("U3", "VRM", "Package_TO_SOT_SMD:VRM", "F.Cu", AT, 0.0)
    return replace(board, pads=pads, vias=vias, footprints=[fp])


VIA_ORDERS = [[1, 0, 2, 3, 4, 5, 7, 6, 8, 9, 10, 11],  # a middle via first in each pad (the demo-kicad10 case)
              list(range(11, -1, -1)), *([int(i) for i in np.random.default_rng(s).permutation(12)] for s in range(3))]


@pytest.mark.parametrize("order", VIA_ORDERS)
def test_branches_do_not_depend_on_the_via_order(order):  # R12.5: the same vias listed in another order
    out = []
    for listed in (None, order):
        board = _via_field_part(listed)
        ports, cavities = _ports(board, decap_refs=(), sinks=[("U3", 1.0)])
        b = port_branches(board, ports["U3"], "VDD", "GND", cavities)
        assert not b.fallback and b.l.shape == (6, 6)
        out.append(([n.xy for n in ports["U3"].nodes], b))
    (xy0, b0), (xy1, b1) = out
    perm = [xy1.index(p) for p in xy0]  # node i of the first is node perm[i] of the second
    assert sorted(perm) == list(range(6))
    assert np.allclose(b1.l[np.ix_(perm, perm)], b0.l, rtol=1e-12, atol=0)
    assert _ptied(b1) == pytest.approx(_ptied(b0), rel=1e-12)


def _rotated_part(angle_deg: float):
    """C1, a two-pad part rotated by angle_deg (KiCad's convention: pad_polygon turns each pad by -angle_deg) at AT on
    plane_pair_board: its pads asymmetric (VDD 0.5 x 0.64 mm, GND 0.6 x 0.5 mm, the first size along the pad-to-pad
    axis), 1 mm apart along the rotated axis, a via in the centre of each."""
    board = plane_pair_board(a=0.05, b=0.04, d=0.2e-3)
    t = math.radians(-angle_deg)
    ux, uy = math.cos(t), math.sin(t)
    pads, vias = [], []
    for n, (sign, net, size) in enumerate(((-1, "VDD", (0.5, 0.64)), (1, "GND", (0.6, 0.5))), 1):
        c = (AT[0] + sign * 0.5 * MM * ux, AT[1] + sign * 0.5 * MM * uy)
        pads.append(Pad("C1", str(n), net, ("F.Cu",), "rect", c, (size[0] * MM, size[1] * MM), angle_deg))
        vias.append(Via(net, c, 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu")))
    fp = Footprint("C1", "100n", "Capacitor_SMD:C_0402_1005Metric", "F.Cu", AT, angle_deg)
    return replace(board, pads=pads, vias=vias, footprints=[fp])


@pytest.mark.parametrize("angle", [0.0, 30.0, 90.0])
def test_body_strip_is_one_number_in_every_port_form(angle):
    """Ruling R8.6 (b): the two-pad body strip (Branches.body_h) is computed one way whatever the port's connection:
    L'(w, h_s) x pad pitch, w the narrower pad's width across the pad-to-pad axis (here 0.5 mm, the GND pad's: the
    VDD pad's is 0.64 mm, wider than its 0.5 mm along the axis), h_s to the nearest plane facing the pads (In1, 0.1
    mm). One rotated, asymmetric part read as a vias port (a via in each pad), as a mixed port (its VDD via's leg, in
    series with an island of GND) and as a port with no node on islands: the same number in each, to the bit."""
    board = _rotated_part(angle)
    ports, cavities = _ports(board)
    c1 = ports["C1"]
    h_s = board.stackup.z_between("F.Cu", "In1.Cu")
    strip = microstrip_l_per_m(0.5 * MM, h_s) * 1.0 * MM
    vias = port_branches(board, c1, "VDD", "GND", cavities)
    mixed = port_branches(board, replace(c1, connection="path"), "VDD", "GND", cavities)
    island = port_branches(board, replace(c1, nodes=(), plate_l=(), connection="path"), "VDD", "GND", cavities)
    assert not vias.fallback and not mixed.fallback and island.l.shape == (0, 0)
    assert vias.body_h == mixed.body_h == island.body_h
    assert vias.body_h == pytest.approx(strip, rel=1e-9)
