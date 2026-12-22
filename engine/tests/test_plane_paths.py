"""Path islands (pdn/plane/paths.py): the copper outside the plates between a port's pads and the plane model,
reduced jointly to R and L at its terminals (design addendum 2026-12-21, "B. A copper-path branch for the rest").

Synthetic boards built here, 4 layers F.Cu / In1 / In2 / B.Cu, copper 35 um, F.Cu to In1 h (0.2 mm unless given),
In1 to In2 and In2 to B.Cu 0.2 mm. Coordinates in mm below, metres in the board.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest
from cases import board_with
from emsolver.constants import MU0, PLATING_DEFAULT_M, RHO_CU_20
from emsolver.model import (
    CopperLayer,
    Dielectric,
    Footprint,
    Pad,
    Stackup,
    Track,
    Via,
    Zone,
)
from emsolver.notes import INFO
from emsolver.pdn.mounting import microstrip_l_per_m
from emsolver.pdn.plane import paths
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.paths import (
    PATH_MAX_NODES,
    PATH_MIN_SHARE,
    PATH_WINDOW_ATOL_H,
    PATH_WINDOW_MAX_M,
    PATH_WINDOW_RTOL,
    find_islands,
    z_island,
)
from emsolver.pdn.plane.physics import z_surface
from emsolver.pdn.plane.ports import _Copper, _plate_segment_l, find_ports
from emsolver.project import RailSpec
from golden import assert_same_numbers

MM = 1e-3
T_CU = 35e-6
ROOT = Path(__file__).resolve().parents[2]


def _stackup(h: float = 0.2 * MM) -> Stackup:
    copper = [CopperLayer(n, k, T_CU) for k, n in enumerate(("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"))]
    return Stackup(copper, [Dielectric(h, 4.3, 0.02), Dielectric(0.2 * MM, 4.3, 0.02), Dielectric(0.2 * MM, 4.3, 0.02)])


def _zone(net: str, layer: str, x0: float, y0: float, x1: float, y1: float) -> Zone:
    return Zone(net, layer, [[(x0 * MM, y0 * MM), (x1 * MM, y0 * MM), (x1 * MM, y1 * MM), (x0 * MM, y1 * MM)]])


def _track(net: str, layer: str, a: tuple[float, float], b: tuple[float, float], w: float) -> Track:
    return Track(layer, net, (a[0] * MM, a[1] * MM), (b[0] * MM, b[1] * MM), w * MM)


def _part(ref: str, layer: str, pads: list[tuple[str, str, float, float, float, float]]):
    """Pads (number, net, x, y, w, h) of part `ref` on `layer`, and its footprint."""
    out = [Pad(ref, num, net, (layer,), "rect", (x * MM, y * MM), (w * MM, hh * MM), 0.0)
           for num, net, x, y, w, hh in pads]
    cx = sum(p.center[0] for p in out) / len(out)
    cy = sum(p.center[1] for p in out) / len(out)
    return out, Footprint(ref, "", "", layer, (cx, cy), 0.0)


def _board(zones, tracks=(), parts=(), vias=(), h: float = 0.2 * MM):
    pads = [p for ps, _ in parts for p in ps]
    return board_with(pads=pads, tracks=list(tracks), vias=list(vias), zones=list(zones),
                      footprints=[fp for _, fp in parts], stackup=_stackup(h), nets=["VDD", "GND", "SW"])


def _islands(board, spec: RailSpec, decap_refs=()):
    cavities, _ = find_cavities(board, spec.net, spec.ref_net)
    ports, _, _ = find_ports(board, spec, cavities, list(decap_refs))
    islands, notes = find_islands(board, spec, cavities, ports)
    return islands, notes, cavities


def _link(ref: str, x: float, y: float = 0.0, w: float = 0.8, hh: float = 0.95, sw_dy: float = 0.0):
    """A 0R link (a regulator's output link): its VDD pad at (x, y), its other pad on SW 1.65 mm to the left (or
    sw_dy away across the trace when given), no vias."""
    sw = (x, y + sw_dy) if sw_dy else (x - 1.65, y)
    return _part(ref, "F.Cu", [("1", "SW", *sw, w, hh), ("2", "VDD", x, y, w, hh)])


def _trace_board(w: float, length: float = 20.0, h: float = 0.2 * MM):
    """A VDD plate on F.Cu (x 0..10, y -5..5) over GND on In1 (under everything); a VDD trace of width w on F.Cu from
    inside the plate to the VDD pad of the 0R link R1, whose inner pad edge is `length` from the plate edge."""
    xp = -length - 0.4  # the pad is 0.8 mm along x: its inner edge at -length
    zones = [_zone("VDD", "F.Cu", 0, -5, 10, 5), _zone("GND", "In1.Cu", xp - 5, -5, 10, 5)]
    return _board(zones, [_track("VDD", "F.Cu", (xp, 0), (1, 0), w)], [_link("R1", xp)], h=h)


SPEC_R1 = RailSpec("VDD", 1.0, "R1", [])


def _gnd_strip_board(width: float, length: float, pad: tuple[float, float]):
    """A GND pour strip on F.Cu (x -length-1..0, |y| <= width / 2) meeting the GND plate of the F.Cu/In1 cavity (F.Cu
    GND over In1 VDD, x 0..15) along x = 0; GND on In1 under the strip up to 0.1 mm short of the VDD plate, GND on
    In2 under everything. J1's GND pad (pad = (w, h)) sits on the strip's far end, its inner edge `length` from the
    plate; its other pad is on SW."""
    half = max(width / 2 + 5, 10)
    zones = [_zone("GND", "F.Cu", -length - 1, -width / 2, 0, width / 2), _zone("GND", "F.Cu", 0, -half, 15, half),
             _zone("VDD", "In1.Cu", 0, -half, 15, half), _zone("GND", "In1.Cu", -length - 5, -half, -0.1, half),
             _zone("GND", "In2.Cu", -length - 5, -half, 15, half)]
    x = -length - pad[0] / 2
    part = _part("J1", "F.Cu", [("1", "GND", x, 0, *pad), ("2", "SW", -length - 3, 0, 1, 1)])
    return _board(zones, parts=[part])


SPEC_J1 = RailSpec("VDD", 1.0, "J1", [])


def test_strip_r_matches_closed_form():
    islands, _, _ = _islands(_trace_board(0.5), SPEC_R1)
    assert [i.net for i in islands] == ["VDD"] and islands[0].ports == ("R1",)
    isl = islands[0]
    assert isl.port_r_ohm[0] == pytest.approx(RHO_CU_20 * 20e-3 / (0.5e-3 * 35e-6), rel=0.02)
    assert len(isl.entries) == 1 and isl.entries[0].key.startswith("E") and isl.plate_l == (0.0,)
    assert isl.r_dc.shape == isl.l.shape == (1, 1) and isl.port_mm[0] == pytest.approx(20.0, rel=0.05)


def test_l_corner_r_matches_counted_squares():
    """Arms of 10 mm on the centre line, 1 mm wide: 9.5 squares each outside the corner square, which counts 0.56."""
    xp = -10.4
    zones = [_zone("VDD", "F.Cu", -5, 10, 5, 20), _zone("GND", "In1.Cu", -20, -5, 10, 20)]
    tracks = [_track("VDD", "F.Cu", (xp, 0), (0, 0), 1.0), _track("VDD", "F.Cu", (0, 0), (0, 11), 1.0)]
    board = _board(zones, tracks, [_link("R1", xp, hh=1.0)])
    islands, _, _ = _islands(board, SPEC_R1)
    squares = 9.5 + 0.56 + 9.5
    assert islands[0].port_r_ohm[0] == pytest.approx(RHO_CU_20 / T_CU * squares, rel=0.02)


def test_wide_strip_l_is_mu0_h_l_over_w():
    """A 10 mm wide, 20 mm long GND pour at h = 0.2 mm over GND on In1, fed across its width by J1's 10 mm pad."""
    islands, _, _ = _islands(_gnd_strip_board(10.0, 20.0, (1.0, 10.0)), SPEC_J1)
    assert [i.net for i in islands] == ["GND"] and islands[0].ports == ("J1",)
    assert islands[0].port_l_h[0] == pytest.approx(MU0 * 0.2e-3 * 20e-3 / 10e-3, rel=0.03)


def test_narrow_strip_l_is_microstrip():
    islands, _, _ = _islands(_trace_board(0.2), SPEC_R1)
    assert islands[0].port_l_h[0] == pytest.approx(microstrip_l_per_m(0.2e-3, 0.2e-3) * 20e-3, rel=0.05)


def test_two_ports_on_one_trace_are_solved_jointly():
    """R1's and R2's VDD pads 1 mm apart at the far end of one 20 mm trace (R1 the nearer): one island, and the
    trace both carry is in both rows."""
    zones = [_zone("VDD", "F.Cu", 0, -5, 10, 5), _zone("GND", "In1.Cu", -30, -5, 10, 5)]
    board = _board(zones, [_track("VDD", "F.Cu", (-21.4, 0), (1, 0), 0.5)],
                   [_link("R1", -20.4, sw_dy=-1.65), _link("R2", -21.4, sw_dy=1.65)])
    islands, _, _ = _islands(board, RailSpec("VDD", 1.0, "R1", [("R2", 1.0)]))
    assert len(islands) == 1
    isl = islands[0]
    assert set(isl.ports) == {"R1", "R2"} and isl.l.shape == (2, 2)
    l_trace = microstrip_l_per_m(0.5e-3, 0.2e-3) * 20e-3
    r_trace = RHO_CU_20 * 20e-3 / (0.5e-3 * 35e-6)
    assert isl.l[0, 1] >= 0.9 * l_trace and isl.r_dc[0, 1] >= 0.9 * r_trace
    assert np.allclose(isl.l, isl.l.T) and np.all(np.linalg.eigvalsh(isl.l) > 0)
    assert np.allclose(isl.r_dc, isl.r_dc.T) and np.all(np.linalg.eigvalsh(isl.r_dc) > 0)


def test_entries_are_folded_and_capped():
    """A 30 mm wide GND pour meeting the plate along 30 mm of edge, fed from a 1 mm pad at its far end."""
    islands, _, _ = _islands(_gnd_strip_board(30.0, 10.0, (1.0, 1.0)), SPEC_J1)
    isl = islands[0]
    assert 1 < len(isl.entries) <= PATH_MAX_NODES
    assert len(isl.shares) == len(isl.entries) and sum(isl.shares) == pytest.approx(1.0)
    assert all(s >= PATH_MIN_SHARE for s in isl.shares)
    assert isl.shares[0] == max(isl.shares)
    assert isl.r_dc.shape == isl.l.shape == (len(isl.entries),) * 2  # 1 port + entries[1:]
    assert all(e.key == f"E{isl.key}.{k}" and e.r > 0 for k, e in enumerate(isl.entries))


def test_no_plate_in_reach_gives_a_note_not_an_island():
    islands, notes, _ = _islands(_trace_board(0.5, length=40.0), SPEC_R1)
    assert islands == []
    mine = [n for n in notes if "R1" in n]
    assert PATH_WINDOW_MAX_M == 32e-3
    assert len(mine) == 1 and "VDD" in mine[0] and "32 mm" in mine[0] and "F.Cu" in mine[0]  # net, window, layers


@pytest.mark.parametrize("side", ["F.Cu", "B.Cu"])
def test_shared_plate_entry_attaches_in_the_cavity_facing_the_parts(side):
    """VDD plates on F.Cu and In2 (x 0..15) around the GND plate In1 (x -10..15), which bounds both cavities. C1's
    GND pad sits 2 mm outside the plates with a through via down to the In1 GND beyond the overlap: its GND island
    enters In1 at the overlap's edge, in the cavity on C1's side (F.Cu/In1 for a top part, In1/In2 for a bottom one).
    """
    zones = [_zone("VDD", "F.Cu", 0, -10, 15, 10), _zone("VDD", "In2.Cu", 0, -10, 15, 10),
             _zone("GND", "In1.Cu", -10, -10, 15, 10)]
    vias = [Via("GND", (-2 * MM, 0.0), 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu"))]
    if side == "B.Cu":
        vias.append(Via("VDD", (1 * MM, 0.0), 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu")))
    board = _board(zones, parts=[_part("C1", side, [("1", "VDD", 1, 0, 0.5, 0.5), ("2", "GND", -2, 0, 0.5, 0.5)])],
                   vias=vias)
    islands, _, cavities = _islands(board, RailSpec("VDD", 1.0, "", []), decap_refs=["C1"])
    want = next(c.index for c in cavities if {c.upper, c.lower} == ({"F.Cu", "In1.Cu"} if side == "F.Cu"
                                                                    else {"In1.Cu", "In2.Cu"}))
    gnd = [i for i in islands if i.net == "GND"]
    assert len(gnd) == 1 and gnd[0].ports == ("C1",)
    assert {e.cavity for e in gnd[0].entries} == {want} and all(e.key.startswith("E") for e in gnd[0].entries)
    assert all(i.t_eff > 0 for i in islands)
    if side == "F.Cu":  # its VDD pad lies on the F.Cu plate: plate copper, no island
        assert [i.net for i in islands] == ["GND"]
    else:  # its VDD via enters the In2 plate from below: it crosses no near plate (In1) on the way, plate_l 0
        vdd = next(i for i in islands if i.net == "VDD")
        assert [(e.key, e.cavity) for e in vdd.entries] == [("V1", want)] and vdd.plate_l == (0.0,)


def test_via_entry_through_the_near_plate_carries_its_segment():
    """R1's VDD pad on F.Cu feeds a 14 mm trace (beyond find_ports' 10 mm via search: R1 has no node) to a through
    via into the VDD plate on In2 (GND on In1 above it): the via entry attaches in the In1/In2 cavity, and its plate_l
    is the barrel's segment through In1 (ports.py's _plate_segment_l, as a via node's), which the island's own
    barrels leave out."""
    zones = [_zone("VDD", "In2.Cu", 0, -10, 15, 10), _zone("GND", "In1.Cu", -20, -10, 15, 10)]
    vias = [Via("VDD", (2 * MM, 0.0), 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu"))]
    board = _board(zones, [_track("VDD", "F.Cu", (-12, 0), (2, 0), 0.3)], [_link("R1", -12)], vias=vias)
    islands, _, cavities = _islands(board, SPEC_R1)
    want = next(c.index for c in cavities if {c.upper, c.lower} == {"In1.Cu", "In2.Cu"})
    assert [i.net for i in islands] == ["VDD"]
    isl = islands[0]
    assert [(e.key, e.cavity) for e in isl.entries] == [("V0", want)]
    copper = _Copper(board)
    r = isl.entries[0].r
    assert isl.plate_l[0] == pytest.approx(_plate_segment_l(board.stackup, copper, "In1.Cu", "GND", (2 * MM, 0.0), r),
                                           rel=1e-12)
    assert isl.plate_l[0] > 0


def test_z_island_skin_scaling():
    isl = _islands(_trace_board(0.5), SPEC_R1)[0][0]
    f = np.array([1e3, 1e9])
    z = z_island(isl, f)
    assert z.shape == (2, 1, 1)
    s = z.real[:, 0, 0] / isl.r_dc[0, 0]
    assert s[0] == pytest.approx(1.0, rel=1e-6)
    zs = z_surface(np.array([1e9]), RHO_CU_20, isl.t_eff)[0].real / (RHO_CU_20 / isl.t_eff)
    assert s[1] == pytest.approx(zs, rel=1e-12) and zs > 10
    assert z.imag[:, 0, 0] == pytest.approx(2 * math.pi * f * isl.l[0, 0], rel=1e-12)
    assert isl.t_eff == pytest.approx(T_CU)


def test_dc_results_unchanged():
    """paths.py shares the DC solver's grid, link and via code without changing it: the demo rail's DC drops are
    still the golden's (engine/tests/data/demo_dc_switch_off.golden.json, test_rpc.py
    test_switch_off_keeps_todays_numbers)."""
    from emsolver.dc.run import run_dc
    from emsolver.io.kicad import load_kicad_pcb
    from emsolver.pipeline import rail_of
    from emsolver.project import load_project

    golden = json.loads((ROOT / "engine" / "tests" / "data" / "demo_dc_switch_off.golden.json").read_text())
    p = load_project(ROOT / "examples" / "demo" / "demo.project.toml")
    spec = p.rails[0]
    r = run_dc(load_kicad_pcb(p.board_path), rail_of(spec), budget_v=spec.voltage * spec.budget_pct / 100)
    got = {"max_drop_v": r.solution.max_drop, "load_drops": r.solution.load_drops, "pad_drops": r.solution.pad_drops,
           "h_mm": r.h_used * 1e3, "delta": r.delta}
    assert_same_numbers(got, {k: golden[k] for k in got}, "dc")


def test_window_stops_when_l_changes_by_under_the_absolute_tolerance(monkeypatch):
    """R3.1: J1's GND pad 2.2 mm from the plate edge of a 20 mm wide GND pour. Its L falls by about 3.9 pH (3 %) from
    the 4 mm window to the 8 mm one: over PATH_WINDOW_RTOL, under PATH_WINDOW_ATOL_H. The search stops at 8 mm (the
    2 % rule alone doubled on to 16 mm)."""
    board = _gnd_strip_board(20.0, 2.2, (1.0, 1.0))
    l_at = {}
    for w in (4e-3, 8e-3):  # the island of each window: the search capped there
        monkeypatch.setattr(paths, "PATH_WINDOW_MAX_M", w)
        l_at[w] = _islands(board, SPEC_J1)[0][0].port_l_h[0]
    monkeypatch.undo()
    assert PATH_WINDOW_RTOL * l_at[4e-3] < abs(l_at[8e-3] - l_at[4e-3]) < PATH_WINDOW_ATOL_H  # the case
    isl = _islands(board, SPEC_J1)[0][0]
    assert isl.window_m == pytest.approx(8e-3)
    assert isl.port_l_h[0] == pytest.approx(l_at[8e-3], rel=1e-12)


def _shared_plate_board(side: str, zones=()):
    """The board of test_shared_plate_entry_attaches_in_the_cavity_facing_the_parts, plus `zones`."""
    zones = [_zone("VDD", "F.Cu", 0, -10, 15, 10), _zone("VDD", "In2.Cu", 0, -10, 15, 10),
             _zone("GND", "In1.Cu", -10, -10, 15, 10), *zones]
    vias = [Via("GND", (-2 * MM, 0.0), 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu"))]
    return _board(zones, parts=[_part("C1", side, [("1", "VDD", 1, 0, 0.5, 0.5), ("2", "GND", -2, 0, 0.5, 0.5)])],
                  vias=vias)


def test_reference_island_ends_at_its_first_plate():
    """R3.2: C1 (top) of the shared-plate board. A GND fill on B.Cu under everything, reached by C1's GND through via,
    lies beyond In1, the first GND plate from F.Cu (and makes an In2/B.Cu cavity, which the island would enter too).
    The GND island (its cells, its entries) is the one without that fill."""
    spec = RailSpec("VDD", 1.0, "", [])
    got = []
    for zones in ((), (_zone("GND", "B.Cu", -10, -10, 15, 10),)):
        islands, _, cavities = _islands(_shared_plate_board("F.Cu", zones), spec, decap_refs=["C1"])
        gnd = [i for i in islands if i.net == "GND"]
        assert len(gnd) == 1 and gnd[0].ports == ("C1",)
        layers = {c.index: (c.upper, c.lower) for c in cavities}
        got.append((gnd[0].cells, [(e.key, layers[e.cavity], e.xy, e.r) for e in gnd[0].entries]))
    assert got[1] == got[0] and got[0][0] > 0


def test_rail_island_over_its_own_gnd_island_takes_half_weight():
    """R3.3: C1's VDD pad (F.Cu) and GND pad (In1, under it) feed 10 mm wide, 20 mm long traces, the VDD one on F.Cu
    directly over the GND one on In1 (h = 0.03 mm), to the plates of the F.Cu/In1 cavity. The two islands are one loop,
    each trace carrying half its energy: the port's L (its two islands in series) is mu0 h l / w within 3 % (Hammerstad
    F at w / h = 333 is 0.985), each island's half of it; full weight on both gave 2x."""
    length, w, h = 20.0, 10.0, 0.03
    zones = [_zone("VDD", "F.Cu", 0, -10, 15, 10), _zone("GND", "In1.Cu", 0, -10, 15, 10)]
    tracks = [_track("VDD", "F.Cu", (-length, 0), (1, 0), w), _track("GND", "In1.Cu", (-length, 0), (1, 0), w)]
    x = (-length - 0.5) * MM
    pads = [Pad("C1", "1", "VDD", ("F.Cu",), "rect", (x, 0.0), (1 * MM, w * MM), 0.0),
            Pad("C1", "2", "GND", ("In1.Cu",), "rect", (x, 0.0), (1 * MM, w * MM), 0.0)]
    board = _board(zones, tracks, [(pads, Footprint("C1", "", "", "F.Cu", (x, 0.0), 0.0))], h=h * MM)
    islands, _, _ = _islands(board, RailSpec("VDD", 1.0, "", []), decap_refs=["C1"])
    assert [(i.net, i.ports) for i in islands] == [("VDD", ("C1",)), ("GND", ("C1",))]
    want = MU0 * h * length * MM / w
    assert sum(i.port_l_h[0] for i in islands) == pytest.approx(want, rel=0.03)
    assert all(i.port_l_h[0] == pytest.approx(want / 2, rel=0.03) for i in islands)


def _via_board(scraps: bool):
    """R1's VDD pad (F.Cu, x -12) feeds a 0.3 mm trace to a through via at x 2 (0.45 mm pad), whose B.Cu trace runs
    back under it into the VDD plate on B.Cu (x -10..-4). GND on In1 and In2 under everything, each with a 0.55 mm
    square antipad around the via. With `scraps`, VDD copper far away on In1 and In2 gives the via a pad on both,
    alone in its antipad."""
    a = 0.275
    rings = [(-20, -10, 2 - a, 10), (2 + a, -10, 15, 10), (2 - a, -10, 2 + a, -a), (2 - a, a, 2 + a, 10)]
    gnd = [Zone("GND", layer, [[(x0 * MM, y0 * MM), (x1 * MM, y0 * MM), (x1 * MM, y1 * MM), (x0 * MM, y1 * MM)]
                               for x0, y0, x1, y1 in rings]) for layer in ("In1.Cu", "In2.Cu")]
    zones = [_zone("VDD", "B.Cu", -10, -10, -4, 10), *gnd]
    if scraps:
        zones += [_zone("VDD", "In1.Cu", 60, 0, 61, 1), _zone("VDD", "In2.Cu", 60, 0, 61, 1)]
    tracks = [_track("VDD", "F.Cu", (-12, 0), (2, 0), 0.3), _track("VDD", "B.Cu", (2, 0), (-5, 0), 0.3)]
    vias = [Via("VDD", (2 * MM, 0.0), 0.45 * MM, 0.2 * MM, ("F.Cu", "B.Cu"))]
    return _board(zones, tracks, [_link("R1", -12)], vias=vias)


def test_via_through_stacked_antipads_is_no_sheet_and_no_caution():
    """R3.4: the via's pads alone in their antipads (In1, In2) are not sheet cells: the island is the same with or
    without them. The cells with no copper facing them (the rims of the via's pads) carry under 1 % of the island's
    inductive energy: no CAUTION."""
    got = []
    for scraps in (False, True):
        islands, notes, _ = _islands(_via_board(scraps), SPEC_R1)
        assert [i.ports for i in islands] == [("R1",)]
        assert not [n for n in notes if "no plane facing" in n]
        got.append(islands[0])
    assert got[1].cells == got[0].cells
    assert got[1].port_l_h[0] == pytest.approx(got[0].port_l_h[0], rel=1e-9)


def test_barrel_term_holds_where_the_via_net_has_no_copper_on_the_layer():
    """R3.4 leaves the via of _via_board no pad on In1 and In2, where VDD has no other copper: its F.Cu-B.Cu segment
    still passes the GND plates of both in their antipads, each adding mu0 t / (2 pi) ln(r_a / r) (module docstring:
    via barrels), r_a the 0.275 mm to the GND copper, held at r + 0.2 mm at least."""
    board = _via_board(False)
    cavities, _ = find_cavities(board, "VDD", "GND")
    ports, _, _ = find_ports(board, SPEC_R1, cavities, [])
    ctx = paths._Ctx(board, SPEC_R1, cavities, ports)
    r1 = next(p for p in ports if p.name == "R1")
    b = paths._Build(ctx, "VDD", [(r1, ctx.pads_off_plate(r1, "VDD"))], 16e-3)
    assert b.layers == ["F.Cu", "B.Cu"]
    r = 0.1 * MM + PLATING_DEFAULT_M
    one = MU0 * T_CU / (2 * math.pi) * math.log(max(0.275 * MM, r + 0.2 * MM) / r)
    floor = MU0 * board.stackup.z_center("F.Cu", "B.Cu") / (2 * math.pi) * paths.PATH_BARREL_LN_MIN
    assert b._barrel_l((2 * MM, 0.0), 0.2 * MM, "F.Cu", "B.Cu", None) == pytest.approx(floor + 2 * one, rel=1e-9)


def test_trace_with_no_plane_under_it_keeps_the_caution():
    """R3.4: R1's 20 mm trace with GND only under the plate: the cells carrying the current face no copper, so the
    island keeps its CAUTION."""
    zones = [_zone("VDD", "F.Cu", 0, -5, 10, 5), _zone("GND", "In1.Cu", 0, -5, 10, 5)]
    board = _board(zones, [_track("VDD", "F.Cu", (-20.4, 0), (1, 0), 0.5)], [_link("R1", -20.4)])
    islands, notes, _ = _islands(board, SPEC_R1)
    caution = [n for n in islands[0].notes if "no plane facing" in n]
    assert len(caution) == 1 and caution[0].severity == "caution" and "F.Cu" in caution[0] and caution[0] in notes


def test_cell_budget_stops_the_doubling(monkeypatch):
    """R3.5: with a budget of one cell no doubling is taken: the R3.1 board's island keeps its first window, 4 mm,
    with an INFO note; a trace that reaches no plate there is left out with a note naming the window and the
    budget."""
    monkeypatch.setattr(paths, "PATH_MAX_CELLS", 1)
    islands, notes, _ = _islands(_gnd_strip_board(20.0, 2.2, (1.0, 1.0)), SPEC_J1)
    isl = islands[0]
    assert isl.window_m == pytest.approx(4e-3) and isl.cells > 1
    info = [n for n in isl.notes if "cell budget" in n]
    assert len(info) == 1 and info[0].severity == INFO and "search stopped at 4 mm: cell budget" in info[0]
    assert info[0] in notes
    islands, notes, _ = _islands(_trace_board(0.5), SPEC_R1)
    assert islands == []
    mine = [n for n in notes if "R1" in n]
    assert len(mine) == 1 and "4 mm" in mine[0] and "cell budget" in mine[0]
