"""Path islands (pdn/plane/paths.py): the copper outside the plates between a port's pads and the plane model,
reduced jointly to R and L at its terminals (design addendum 2026-12-21, "B. A copper-path branch for the rest").

Synthetic boards built here, 4 layers F.Cu / In1 / In2 / B.Cu, copper 35 um, F.Cu to In1 h (0.2 mm unless given),
In1 to In2 and In2 to B.Cu 0.2 mm. Coordinates in mm below, metres in the board.
"""

from __future__ import annotations

import itertools
import math
import re
import time
from dataclasses import replace

import numpy as np
import pytest
import shapely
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
    ZoneConnect,
)
from emsolver.notes import CAUTION, INFO
from emsolver.pdn.mounting import microstrip_l_per_m
from emsolver.pdn.plane import mesh, paths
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

MM = 1e-3
T_CU = 35e-6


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


@pytest.mark.parametrize("width", [10.0, 5.0, 2.5])
def test_wide_strip_l_is_microstrip_at_its_width(width):
    """A `width` wide, 20 mm long GND pour at h = 0.2 mm over GND on In1, fed across its width by J1's pad: the
    microstrip L of its width, as a track of that width (the pour's local width is its copper's chord; Task 5's
    path_pour_4via). F = 1 (mu0 h l / w) is 8 %, 14 % and 25 % over it at w / h = 50, 25 and 12.5."""
    islands, _, _ = _islands(_gnd_strip_board(width, 20.0, (1.0, width)), SPEC_J1)
    assert [i.net for i in islands] == ["GND"] and islands[0].ports == ("J1",)
    assert islands[0].port_l_h[0] == pytest.approx(microstrip_l_per_m(width * MM, 0.2e-3) * 20e-3, rel=0.03)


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


def test_rail_island_over_its_own_gnd_island_takes_the_loop_on_one_side():
    """R3.3 and R3.8: C1's VDD pad (F.Cu) and GND pad (In1, under it) feed 10 mm wide, 20 mm long traces, the VDD one on
    F.Cu directly over the GND one on In1 (h = 0.03 mm), to the plates of the F.Cu/In1 cavity. The two islands are one
    loop, a facing pair of equal widths: the cell on the layer nearer the part (F.Cu, the VDD island) takes the loop's
    energy, mu0 h F_pair (the twin-strip factor 2 L'(w, h / 2) w / (mu0 h) = 0.991 at w / h = 333), the GND one none.
    The port's L (its two islands in series) is mu0 h l / w within 3 %, all of it in the VDD island; full weight on
    both gave 2x, R3.3's half weight half in each."""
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
    assert islands[0].port_l_h[0] == pytest.approx(want, rel=0.03) and islands[1].port_l_h[0] < 0.01 * want


def _decap_over_own_gnd_board(length: float = 10.0, w: float = 0.2):
    """R3.8, the reviewer's probe: C1 (0.5 x 0.6 mm pads 1 mm apart on F.Cu) with its VDD pad (inner edge at x =
    -length) feeding a w wide VDD trace on F.Cu to the VDD plate (F.Cu, x 0..10); its GND pad, 1 mm further out, has a
    via to GND on In1 (x -16..10, h = 0.2 mm under F.Cu), whose part outside the cavity's plate is the port's own GND
    pour island under the trace. GND on In2 under everything faces the pour where F.Cu holds nothing (under the gap
    between C1's pads): without it those cells face no copper, and the GND island's L is mostly theirs."""
    xv = -length - 0.25
    zones = [_zone("VDD", "F.Cu", 0, -5, 10, 5), _zone("GND", "In1.Cu", -16, -5, 10, 5),
             _zone("GND", "In2.Cu", -16, -5, 10, 5)]
    vias = [Via("GND", ((xv - 1) * MM, 0.0), 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu"))]
    part = _part("C1", "F.Cu", [("1", "VDD", xv, 0, 0.5, 0.6), ("2", "GND", xv - 1, 0, 0.5, 0.6)])
    return _board(zones, [_track("VDD", "F.Cu", (xv, 0), (1, 0), w)], [part], vias=vias)


def test_rail_trace_over_its_own_gnd_pour_is_microstrip():
    """R3.8: a 0.2 mm, 10 mm VDD trace at h = 0.2 mm over its port's own GND pour island. The narrow trace takes the
    loop's whole energy (microstrip, the pour >= 3 w wide), the pour under it none: the port's L (its VDD and GND
    islands in series) is the microstrip's within 5 %. R3.3's half weight on both gave 40 % less."""
    islands, _, _ = _islands(_decap_over_own_gnd_board(), RailSpec("VDD", 1.0, "", []), decap_refs=["C1"])
    assert sorted((i.net, i.ports) for i in islands) == [("GND", ("C1",)), ("VDD", ("C1",))]
    assert sum(i.port_l_h[0] for i in islands) == pytest.approx(microstrip_l_per_m(0.2e-3, 0.2e-3) * 10e-3, rel=0.05)


def _hairpin_board(w: float, length: float = 20.0, h: float = 0.2 * MM, pour: bool = False, ret: bool = False):
    """R3.8, R3.11: one GND island that is a loop of its own. J1's GND pad (F.Cu, x -p..0, p = 0.5 mm, or 1 mm for a
    pour) feeds GND copper A on F.Cu `length` out from the pad to a via (a row of vias across a pour) down to GND copper
    B on In1, which runs back under A into the GND plate of the In1/In2 cavity (x 0..15): A and B, w wide, carry the
    loop's out and back currents. A and B are tracks, or pours with `pour`. With `ret`, a GND plane on In2 under the
    hairpin (up to 0.1 mm short of the cavity's VDD plate), and the vias blind (F.Cu-In1)."""
    p = 1.0 if pour else 0.5
    far = -p - length
    zones = [_zone("GND", "In1.Cu", 0, -10, 15, 10), _zone("VDD", "In2.Cu", 0, -10, 15, 10)]
    if ret:
        zones.append(_zone("GND", "In2.Cu", far - 5, -10, -0.1, 10))
    tracks = []
    if pour:
        zones += [_zone("GND", "F.Cu", far - 0.5, -w / 2, -p / 2, w / 2),
                  _zone("GND", "In1.Cu", far - 0.5, -w / 2, 0, w / 2)]
        ys = np.arange(-w / 2 + 0.25, w / 2, 0.5)
    else:
        tracks = [_track("GND", "F.Cu", (-p / 2, 0), (far, 0), w), _track("GND", "In1.Cu", (far, 0), (1, 0), w)]
        ys = [0.0]
    span = ("F.Cu", "In1.Cu") if ret else ("F.Cu", "B.Cu")
    vias = [Via("GND", ((far - 0.25 if pour else far) * MM, y * MM), 0.4 * MM, 0.2 * MM, span) for y in ys]
    part = _part("J1", "F.Cu", [("1", "GND", -p / 2, 0, p, w if pour else 0.6), ("2", "SW", -p / 2, w / 2 + 3, 1, 1)])
    return _board(zones, tracks, [part], vias=vias, h=h)


def test_twin_narrow_strips_of_one_island_are_image_theory():
    """R3.11: A and B 0.2 mm tracks at h = 0.2 mm, one island's loop. At each edge position along them A and B are one
    column, carrying I and -I: the gap between them holds the loop's energy, at the twin strip's factor (equal widths;
    image theory, L' = 2 L'_ms(w, h / 2)), and the gap to their return none (no copper faces the hairpin: the
    farthest layer, which holds no energy, so no CAUTION). R3.3's half weight gave L'_ms(w, h), 29 % less."""
    islands, notes, _ = _islands(_hairpin_board(0.2), SPEC_J1)
    assert [(i.net, i.ports) for i in islands] == [("GND", ("J1",))]
    assert islands[0].port_l_h[0] == pytest.approx(2 * microstrip_l_per_m(0.2e-3, 0.1e-3) * 20e-3, rel=0.05)
    assert not [n for n in notes if "no plane facing" in n]


def test_wide_twin_pair_of_one_island_is_the_twin_strip():
    """R3.11: A and B 10 mm wide pours at h = 0.2 mm, one island's loop: the column's energy once, in the gap between
    them, at the twin strip's factor (equal widths: L' = 2 L'_ms(w, h / 2), 0.957 mu0 h / w here), within 3 %; full
    weight on both gives 2x. Under J1's pad (x -1..0) B faces the pad, its port's tie: a pair (R3.8), B taking the
    energy (a port on an island has no mounting branch to hold it: Task 5's path_pad_over_own_pour, 29 % low with the
    pad's side taking it), so the loop runs 21 mm, from the via row to the plate."""
    islands, _, _ = _islands(_hairpin_board(10.0, pour=True), SPEC_J1)
    assert [(i.net, i.ports) for i in islands] == [("GND", ("J1",))]
    assert islands[0].port_l_h[0] == pytest.approx(2 * microstrip_l_per_m(10e-3, 0.1e-3) * 21e-3, rel=0.03)


def test_out_and_back_pair_over_a_nearer_return_plane_is_the_twin_strip():
    """R3.11: the hairpin of 10 mm pours, A and B g = 0.3 mm apart, over a GND plane on In2 h2 = 0.2 mm under B:
    nearer to B than A is. At every edge position A and B form one column; its net current is 0 (out and back), so the
    gap to the plane holds none of its energy: all of it is in the gap between A and B, at the twin strip's factor
    (equal widths: L' = 2 L'_ms(w, g / 2)) over the out-and-back length l = 20.25 mm (from J1's pad to the via row).
    The exact 1D value adds B's run under J1's pad (x -1..0), where A is the pad: B closes on In2 (h2 < g) for 0.9 mm
    (microstrip L'_ms(w, h2)), and pairs with the pad, its port's tie, for the last 0.1 mm, where In2 stops short of
    the cavity's VDD plate (B taking it: a port on an island has no mounting branch to hold it), within 5 %. R3.8
    paired only mutually nearest cells: B faced In2, so A and B each took their own full weight, (g + h2) / g = 1.67
    times mu0 g l / w."""
    g, h2, w = 0.3 * MM, 0.2 * MM, 10.0 * MM
    islands, _, _ = _islands(_hairpin_board(10.0, h=g, pour=True, ret=True), SPEC_J1)
    assert [(i.net, i.ports) for i in islands] == [("GND", ("J1",))]
    want = 2 * microstrip_l_per_m(w, g / 2) * 20.35 * MM + microstrip_l_per_m(w, h2) * 0.9 * MM
    assert islands[0].port_l_h[0] == pytest.approx(want, rel=0.05)


def _stacked_board(top: bool = True, length: float = 20.0, w: float = 10.0):
    """R3.11: J1's GND pad (F.Cu, 1 mm x w, its inner edge at x = -length) on GND pour A (F.Cu, x -length-1..-0.5),
    stacked g = 0.2 mm over GND pour B (In1, x -length-1..0, w wide), which runs into the GND plate of the In1/In2
    cavity (In1 GND over In2 VDD, x 0..15). Rows of blind vias (F.Cu-In1, 0.5 mm pitch) stitch A to B at the pad's
    inner edge and at x = -1: both can carry the current toward the plate, the same way. GND on B.Cu under everything
    is the return plane, h_below = z(In1, B.Cu) = 0.435 mm under B. Without `top`: B alone (no A, no plate-end row)."""
    zones = [_zone("GND", "In1.Cu", 0, -10, 15, 10), _zone("VDD", "In2.Cu", 0, -10, 15, 10),
             _zone("GND", "In1.Cu", -length - 1, -w / 2, 0, w / 2), _zone("GND", "B.Cu", -length - 5, -10, 15, 10)]
    if top:
        zones.append(_zone("GND", "F.Cu", -length - 1, -w / 2, -0.5, w / 2))
    ys = np.arange(-w / 2 + 0.25, w / 2, 0.5)
    xs = (-length - 0.25, -1.0) if top else (-length - 0.25,)
    vias = [Via("GND", (x * MM, y * MM), 0.4 * MM, 0.2 * MM, ("F.Cu", "In1.Cu")) for x in xs for y in ys]
    part = _part("J1", "F.Cu", [("1", "GND", -length - 0.5, 0, 1, w), ("2", "SW", -length - 0.5, w / 2 + 3, 1, 1)])
    return _board(zones, parts=[part], vias=vias)


def test_stacked_stitched_pours_carry_their_sum_to_the_return():
    """R3.11: two stitched pours of one island carrying the current the same way (_stacked_board), over a return plane.
    The exact 1D value: per unit length and width, currents I_A (A, the far pour) and I_B (B, the near one), the stack's
    energy is mu0 / 2 [h_below (I_A + I_B)^2 + g I_A^2] (the field under B carries both currents, the field between A
    and B only A's). The inductive solve takes the split of least energy, I_A = 0 (B shields A): L = mu0 h_below l / w,
    one pour's value (l = 20 mm, from the pad's inner edge to the plate), with the microstrip factor of the pour's width
    at h_below (its fringing: L'_ms(w, h_below) l), within 5 %. The equal split (I_A = I_B),
    mu0 l / w (h_below + g / 4), 11 % more here, is the resistive split, not the inductive one: a current A and B can
    carry, so L is at most that (Thomson). The bound: the energy is at least h_below (I_A + I_B)^2, one pour's energy
    of the same total current, so L is never below B's alone (0.95 of it); and A, copper added, cannot raise it
    (Thomson) but for the one row of cells at the pad's inner edge, where A's link from the pad joins B's column and
    B's half there is charged in place of pairing with the pad: equal to B's alone within 1 %. R3.8 made the pair's
    near pour (B) the side with no energy: 27 pH of 1093."""
    h_below, g = _stackup().z_between("In1.Cu", "B.Cu"), 0.2 * MM
    want = microstrip_l_per_m(10e-3, h_below) * 20e-3
    one = _islands(_stacked_board(top=False), SPEC_J1)[0]
    two = _islands(_stacked_board(), SPEC_J1)[0]
    assert [(i.net, i.ports) for i in one + two] == [("GND", ("J1",))] * 2
    l_one, l_two = one[0].port_l_h[0], two[0].port_l_h[0]
    assert l_one == pytest.approx(want, rel=0.05)
    assert l_two == pytest.approx(want, rel=0.05)
    assert l_two >= 0.95 * l_one and l_two == pytest.approx(l_one, rel=0.01)
    assert l_two <= MU0 * (h_below + g / 4) * 20e-3 / 10e-3


def _stacked_pair_board(top: bool):
    """Task 5's path_stacked_parallel: J1's GND current through GND pour B (In1, x -21..0, |y| <= 2.5) into the GND
    plate of the In1/In2 cavity (In1 GND over In2 VDD, x 0..10), and with `top` through GND pour A (F.Cu, x -21..-1)
    stitched to B at both ends as well; J1's VDD current back on a VDD pour on B.Cu under them (x -23.5..1.5, |y| <=
    3.5), from J1's VDD pad's vias (F.Cu-B.Cu) to the In2 VDD plate's (In2-B.Cu, x = 1). The two islands of J1's port
    face each other across In1-B.Cu; A, with `top`, lies beyond B. A GND fill on In2 beside the plates (x 12..14) makes
    In2 B.Cu's nearest reference layer: the B.Cu pour is no plate."""
    zones = [_zone("GND", "In1.Cu", -21, -2.5, 0, 2.5), _zone("GND", "In1.Cu", 0, -5, 10, 5),
             _zone("VDD", "In2.Cu", 0, -5, 10, 5), _zone("VDD", "B.Cu", -23.5, -3.5, 1.5, 3.5),
             _zone("GND", "In2.Cu", 12, -5, 14, 5)]
    vias = ([Via("VDD", (-22.5 * MM, y * MM), 0.6 * MM, 0.3 * MM, ("F.Cu", "B.Cu")) for y in (-2, 0, 2)]
            + [Via("VDD", (1 * MM, y * MM), 0.6 * MM, 0.3 * MM, ("In2.Cu", "B.Cu")) for y in (-2, 0, 2)]
            + [Via("GND", (-20.5 * MM, y * MM), 0.4 * MM, 0.2 * MM, ("F.Cu", "In1.Cu")) for y in (-2, 0, 2)])
    if top:
        zones.append(_zone("GND", "F.Cu", -21, -2.5, -1, 2.5))
        vias += [Via("GND", (-1.5 * MM, y * MM), 0.4 * MM, 0.2 * MM, ("F.Cu", "In1.Cu")) for y in (-2, 0, 2)]
    part = _part("J1", "F.Cu", [("1", "GND", -20.5, 0, 1, 5), ("2", "VDD", -22.5, 0, 1, 5)])
    return _board(zones, parts=[part], vias=vias)


def test_stacked_pours_over_their_partner_island_charge_the_pair_once():
    """R3.8 with R3.11's runs: J1's GND island (B, with A stacked over it) and its VDD island (the B.Cu pour) face each
    other: their gap holds the loop's energy once. B's run is A and B (no return copper between them), so its return is
    the VDD pour below B, not A: the pair is mutual. A, copper added beyond B (B shields it), leaves the port's L as it
    is without A, within 2 % (and never raises it: Thomson). Facing taken cell by cell (B facing A, its own island's
    copper) left the VDD island unpaired: both islands charged the gap, the VDD island 83 % of the GND one's L."""
    def total(top: bool) -> float:
        islands, _, _ = _islands(_stacked_pair_board(top), SPEC_J1)
        assert sorted((i.net, i.ports) for i in islands) == [("GND", ("J1",)), ("VDD", ("J1",))]
        return sum(i.port_l_h[0] for i in islands)

    with_a, without_a = total(True), total(False)
    assert with_a == pytest.approx(without_a, rel=0.02) and with_a <= without_a * 1.005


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


def _spy_builds(monkeypatch) -> list:
    """Every network build of the search, recorded as it is made (its window w, ports, budget, over_budget)."""
    built = []

    class Spy(paths._Build):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            built.append(self)

    monkeypatch.setattr(paths, "_Build", Spy)
    return built


def test_fold_keeps_the_largest_entries():
    """R3.10 (M3a.2): ten entries all over PATH_MIN_SHARE; the PATH_MAX_NODES largest are kept and the two smallest
    folded into their nearest kept one. Folding the smallest into its nearest one at a time merged entries 0 and 1
    (0.13), which then outgrew entry 2 (0.08) and kept the pair in place of entry 2."""
    shares = np.array([0.06, 0.07, 0.08] + [0.79 / 7] * 7)
    xyz = np.array([[0, 0, 0], [0.5, 0, 0], [20, 0, 0]] + [[3 + 2 * k, 5, 0] for k in range(7)], dtype=float) * MM
    folds = paths._fold(shares, xyz)
    assert PATH_MAX_NODES == 8 and sorted(q for q, _, _ in folds) == list(range(2, 10))
    assert sum(s for _, _, s in folds) == pytest.approx(1.0)
    into = {m: q for q, members, _ in folds for m in members}
    assert into[0] == into[1] == 3  # their nearest kept entry
    assert [s for _, _, s in folds] == sorted((s for _, _, s in folds), reverse=True)


def test_pad_overlap_stops_the_search_at_the_first_window(monkeypatch):
    """R3.10 (M3a.5): R1's and R2's VDD pads lie on one another: their island's network cannot be built (the pads
    overlap at the path grid), at any window. The search stops at the first one, with a CAUTION note for each port."""
    built = _spy_builds(monkeypatch)
    zones = [_zone("VDD", "F.Cu", 0, -5, 10, 5), _zone("GND", "In1.Cu", -60, -5, 10, 5)]
    board = _board(zones, [_track("VDD", "F.Cu", (-40.4, 0), (1, 0), 0.5)],
                   [_link("R1", -40.4), _link("R2", -40.4, sw_dy=1.65)])
    islands, notes, _ = _islands(board, RailSpec("VDD", 1.0, "R1", [("R2", 1.0)]))
    assert islands == []
    both = [b for b in built if len(b.group) == 2]
    assert both and all(b.error is not None for b in both)
    assert [b.w for b in both] == [paths.PATH_WINDOW0_M]
    for ref in ("R1", "R2"):
        mine = [n for n in notes if n.startswith(ref)]
        assert len(mine) == 1 and "overlap" in mine[0] and mine[0].severity == "caution"


def _loop_board():
    """R2's VDD pad (-2, 0) feeds a trace into the VDD plate (F.Cu, x 0..3, |y| <= 2; GND on In1 under all); R1's VDD
    pad, 7.9 mm below it, joins R2's trace by a loop out to x = -7.5. VDD scraps on F.Cu and B.Cu next to R1 (x -6..2,
    y -12..-9). R2's search meets R1's pads at 8 mm; their joint search reaches the plate from R2 alone at 4 mm, and
    joins R1 to it only at 8 mm."""
    zones = [_zone("VDD", "F.Cu", 0, -2, 3, 2), _zone("GND", "In1.Cu", -20, -20, 3, 5),
             _zone("VDD", "F.Cu", -6, -12, 2, -9), _zone("VDD", "B.Cu", -6, -12, 2, -9)]
    pts = [(-2, -7.9), (-7.5, -7.9), (-7.5, 0), (-2, 0), (1, 0)]
    tracks = [_track("VDD", "F.Cu", a, b, 0.5) for a, b in itertools.pairwise(pts)]
    return _board(zones, tracks, [_link("R2", -2, sw_dy=1.65), _link("R1", -2, -7.9, sw_dy=1.65)])


def test_partner_and_lone_builds_obey_the_cell_budget(monkeypatch):
    """R3.10 (M3a.10). The partner island's build (R3.3, R3.8): with a budget of one cell it stops over the budget, so
    a pair with it is not known and the GND pour under the trace takes its own weight (conservative): the GND island's
    L is the one with no partner at all (to 1e-9), above the paired one's. The lone builds
    of a joint search that a budget stopped before all its ports reached a plate (_loop_board, 4000 cells: R2's
    search takes its 8 mm window, 2570 cells; the joint one does not, 7530): R2's alone (1400 cells) runs and reaches
    the plate, R1's (5280) stops over the budget, and R1 is left out with a note naming it."""
    spec = RailSpec("VDD", 1.0, "", [])
    monkeypatch.setattr(paths, "PATH_WINDOW_MAX_M", paths.PATH_WINDOW0_M)
    board = _decap_over_own_gnd_board(length=2.0)
    l_free = {i.net: i.port_l_h[0] for i in _islands(board, spec, decap_refs=["C1"])[0]}
    with monkeypatch.context() as m:
        m.setattr(paths._Build, "_partner", lambda self: {})
        l_alone = {i.net: i.port_l_h[0] for i in _islands(board, spec, decap_refs=["C1"])[0]}
    monkeypatch.setattr(paths, "PATH_MAX_CELLS", 1)
    built = _spy_builds(monkeypatch)
    l_budget = {i.net: i.port_l_h[0] for i in _islands(board, spec, decap_refs=["C1"])[0]}
    partners = [b for b in built if b.component_only]
    assert partners and all(b.over_budget for b in partners)
    assert l_budget["VDD"] == pytest.approx(l_free["VDD"], rel=0.02)
    assert l_budget["GND"] == pytest.approx(l_alone["GND"], rel=1e-9) and l_budget["GND"] > l_free["GND"]
    monkeypatch.undo()
    monkeypatch.setattr(paths, "PATH_MAX_CELLS", 4000)
    built = _spy_builds(monkeypatch)
    islands, notes, _ = _islands(_loop_board(), RailSpec("VDD", 1.0, "R1", [("R2", 1.0)]))
    assert [i.ports for i in islands] == [("R2",)]
    joint = [k for k, b in enumerate(built) if len(b.group) == 2]
    assert [built[k].w for k in joint] == [4e-3, 8e-3] and built[joint[0]].budget_stop
    lone = built[joint[-1] + 1:joint[-1] + 3]
    assert [b.group[0][0].name for b in lone] == ["R2", "R1"]
    assert lone[0].reached and not lone[0].over_budget and lone[1].over_budget
    mine = [n for n in notes if n.startswith("R1")]
    assert len(mine) == 1 and "cell budget" in mine[0]


def _two_sided_pair_board(w: float = 0.3):
    """R3.15: C1 on B.Cu and C2 on F.Cu on one VDD island, C1's GND island its own. C1's loop runs in a GND track on
    In1 over a VDD track on In2, both w wide, for 10.5 mm from C1 to the plates of the In1/In2 cavity (x 0..15): a
    partner pair of equal widths."""
    zones = [_zone("GND", "In1.Cu", 0, -10, 15, 10), _zone("VDD", "In2.Cu", 0, -10, 15, 10)]
    tracks = [_track("VDD", "In2.Cu", (-11, 0), (1, 0), w), _track("VDD", "In2.Cu", (-5, 3), (-5, 0), w),
              _track("GND", "In1.Cu", (-10.5, -1.5), (-10.5, 0), w), _track("GND", "In1.Cu", (-10.5, 0), (1, 0), w)]
    vias = [Via(net, (x * MM, y * MM), 0.4 * MM, 0.2 * MM, layers) for net, x, y, layers in
            (("VDD", -11, 0, ("In2.Cu", "B.Cu")), ("VDD", -5, 3, ("F.Cu", "In2.Cu")),
             ("GND", -10.5, -1.5, ("In1.Cu", "B.Cu")))]
    c1 = _part("C1", "B.Cu", [("1", "VDD", -11, 0, 0.5, 0.5), ("2", "GND", -10.5, -1.5, 0.5, 0.5)])
    c2 = _part("C2", "F.Cu", [("1", "VDD", -5, 3, 0.5, 0.5), ("2", "GND", -6.5, 3, 0.5, 0.5)])
    return _board(zones, tracks, [c1, c2], vias=vias)


def test_equal_width_partner_pair_is_the_same_for_either_port_order():
    """R3.15: the two partner islands of a pair are separate builds whose first ports may be mounted on opposite
    sides (_two_sided_pair_board: the VDD island's is C1 or C2 by the decap order, the GND island's C1). The
    equal-width tie-break is the pair's own, so C1's loop (its VDD and GND islands) does not depend on the order, and
    one of the two tracks takes the pair's energy (with PATH_PAIR_FLOOR on both, the loop was 833 pH). Closed form,
    within 10 %: the twin strip L' = 2 L'_ms(w, g / 2) over the 10.5 mm the tracks share, plus microstrip to the
    farthest copper layer for the 2 mm with no copper facing it (the GND leg 1.5 mm, VDD past the pair 0.5 mm);
    barrels and pads left out."""
    st, w = _stackup(), 0.3 * MM
    paired = 2 * microstrip_l_per_m(w, st.z_between("In1.Cu", "In2.Cu") / 2) * 10.5 * MM
    alone = microstrip_l_per_m(w, st.z_between("In1.Cu", "B.Cu")) * 2.0 * MM  # = In2 to F.Cu
    loops = []
    for refs in (["C1", "C2"], ["C2", "C1"]):
        islands, _, _ = _islands(_two_sided_pair_board(), RailSpec("VDD", 1.0, "", []), decap_refs=refs)
        assert sorted((i.net, sorted(i.ports)) for i in islands) == [("GND", ["C1"]), ("VDD", ["C1", "C2"])]
        loops.append(sum(i.port_l_h[i.ports.index("C1")] for i in islands if "C1" in i.ports))
    assert loops[1] == pytest.approx(loops[0], rel=1e-9)
    assert loops[0] == pytest.approx(paired + alone, rel=0.10)


# ---- bridge islands (ruling R2.5): plate pieces joined only through copper outside the plates ----------------------

def _bridges(board, spec: RailSpec, decap_refs=()):
    cavities, _ = find_cavities(board, spec.net, spec.ref_net)
    ports, stitches, _ = find_ports(board, spec, cavities, list(decap_refs))
    islands, _ = find_islands(board, spec, cavities, ports)
    bridges, notes = paths.find_bridges(board, spec, cavities, ports, stitches, islands)
    return bridges, notes, cavities, islands


def _piece(cavities, node) -> tuple[int, int]:
    """(cavity index, polygon index) of the plate piece holding a node: the polygon of its cavity's poly that contains
    it, else the nearest."""
    geoms = list(cavities[node.cavity].poly.geoms)
    pt = shapely.Point(node.xy)
    return node.cavity, min(range(len(geoms)), key=lambda k: (geoms[k].distance(pt), k))


def _load(ref: str, x: float, y: float = 0.0, vdd_layers=("F.Cu", "B.Cu"), gnd_layers=("In1.Cu", "B.Cu"),
          more: tuple[tuple[float, float], ...] = ()):
    """A load on B.Cu: its VDD pad at (x, y) (and one more at each point of `more`) with a via (vdd_layers) up into the
    VDD plate above it (none for an empty vdd_layers), its GND pad 1.5 mm to the right with a via (gnd_layers) to the
    GND on In1."""
    pads = [("1", "VDD", x, y, 0.6, 0.6), ("2", "GND", x + 1.5, y, 0.6, 0.6)]
    pads += [(str(3 + k), "VDD", px, py, 0.6, 0.6) for k, (px, py) in enumerate(more)]
    vias = [Via("VDD", (px * MM, py * MM), 0.4 * MM, 0.2 * MM, vdd_layers) for px, py in ((x, y), *more)
            if vdd_layers]
    if gnd_layers:
        vias.append(Via("GND", ((x + 1.5) * MM, y * MM), 0.4 * MM, 0.2 * MM, gnd_layers))
    return _part(ref, "B.Cu", pads), vias


SPEC_U1 = RailSpec("VDD", 1.0, "R1", [("U1", 1.0)], port_ref="U1")


def _split_board(trace: bool = True, stitch: bool = False, c1: bool = False, u1_via: bool = True, s: float = 10.0):
    """A VDD plate on F.Cu split into A (x -20..-10) and B (x 0..10, both |y| <= 5) over one GND fill on In1 (x
    -25..15, |y| <= 10): the F.Cu/In1 cavity's two pieces. R1's VDD pad (the regulator's 0R link) lies on A, the load
    U1 (B.Cu) has its VDD via up into B. With `trace`, a 10 mm, 0.5 mm VDD trace on F.Cu joins A and B (x -10..0,
    y = 0). With `stitch`, a VDD plate on In2 under everything and a VDD via F.Cu-In2 in each piece (the In1/In2
    cavity: a stitch joins each piece to it). With `c1`, the decap C1 has its VDD pad on the trace (x -5) and its GND
    pad 1.5 mm off it, with a via to In1 5 mm from either piece (no node: its islands reach the plates). Without
    `u1_via`, U1's pads have no vias: no copper joins it to the planes. With `s`, pieces of s x s mm (A x -10-s..-10,
    B x 0..s, |y| <= s / 2; GND 5 mm beyond them), R1 and U1 at their centres (R1's pad 2 mm off the axis)."""
    zones = [_zone("VDD", "F.Cu", -10 - s, -s / 2, -10, s / 2), _zone("VDD", "F.Cu", 0, -s / 2, s, s / 2),
             _zone("GND", "In1.Cu", -15 - s, -s / 2 - 5, s + 5, s / 2 + 5)]
    tracks = [_track("VDD", "F.Cu", (-11, 0), (1, 0), 0.5)] if trace else []
    load, vias = _load("U1", s / 2) if u1_via else _load("U1", s / 2, vdd_layers=(), gnd_layers=())
    parts = [_link("R1", -10 - s / 2, 2), load]
    if stitch:
        zones.append(_zone("VDD", "In2.Cu", -25, -10, 15, 10))
        vias += [Via("VDD", (x * MM, -3 * MM), 0.4 * MM, 0.2 * MM, ("F.Cu", "In2.Cu")) for x in (-15, 5)]
    if c1:
        parts.append(_part("C1", "F.Cu", [("1", "VDD", -5, 0, 0.5, 0.5), ("2", "GND", -5, 1.5, 0.5, 0.5)]))
        vias.append(Via("GND", (-5 * MM, 1.5 * MM), 0.4 * MM, 0.2 * MM, ("F.Cu", "In1.Cu")))
    return _board(zones, tracks, parts, vias=vias)


def test_rail_plate_split_joined_by_a_trace_is_a_bridge():
    """R2.5: R1's piece A reaches U1's piece B only through the 10 mm, 0.5 mm F.Cu trace: one bridge, on VDD (the GND
    fill under both is one: its copper outside the plates is the trace's return, no bridge), with an entry where the
    trace meets each piece. The island is the trace between the pieces' edges: the current's spreading into each
    piece, at most (rho / (pi t)) ln(W / w) = 0.47 mOhm here, is the plane model's (the entries are the plates' edge
    cells), so the bridge's R is rho l / (w t) within 2 % (cut cells at the two edges: h / 2 each on 10 mm, 1 %). Its
    L is the trace's microstrip over the GND on In1 (h 0.2 mm) within 10 %. One INFO note names the piece and the
    path."""
    board = _split_board()
    bridges, notes, cavities, _ = _bridges(board, SPEC_U1)
    assert [(b.key, b.net, b.ports) for b in bridges] == [("BVDD.0", "VDD", ())]
    b = bridges[0]
    a_piece, b_piece = (_piece(cavities, _ports_of(board, ref)[0]) for ref in ("R1", "U1"))
    assert a_piece != b_piece and {_piece(cavities, e) for e in b.entries} == {a_piece, b_piece}
    assert len(b.entries) == 2 and b.r_dc.shape == b.l.shape == (1, 1) and b.port_r_ohm == b.port_l_h == ()
    assert b.r_dc[0, 0] == pytest.approx(RHO_CU_20 * 10e-3 / (0.5e-3 * 35e-6), rel=0.02)
    assert b.l[0, 0] == pytest.approx(microstrip_l_per_m(0.5e-3, 0.2e-3) * 10e-3, rel=0.10)
    info = [n for n in b.notes if n.severity == INFO]
    assert len(info) == 1 and info[0] in notes
    m = re.fullmatch(r"F\.Cu plate piece at \(-15, 0\) mm joins the rest of the VDD planes through (\S+) mm of "
                     r"copper: (\S+) mOhm, (\S+) nH", info[0])
    assert m is not None
    assert float(m[1]) == pytest.approx(10.0, rel=0.05)
    assert m[2] == f"{b.r_dc[0, 0] * 1e3:.3g}" and m[3] == f"{b.l[0, 0] * 1e9:.3g}"


def _ports_of(board, ref: str, spec: RailSpec = SPEC_U1):
    """The nodes of port `ref` of the board (find_ports)."""
    cavities, _ = find_cavities(board, spec.net, spec.ref_net)
    ports, _, _ = find_ports(board, spec, cavities, [])
    return next(p for p in ports if p.name == ref).nodes


def test_parts_joined_by_a_stitch_need_no_bridge():
    """R2.5: the pieces of _split_board each have a VDD stitch to the VDD plate on In2 (the In1/In2 cavity, where U1
    now enters): the plane model joins them, the trace too notwithstanding. No bridge, no note."""
    board = _split_board(stitch=True)
    cavities, _ = find_cavities(board, "VDD", "GND")
    _, stitches, _ = find_ports(board, SPEC_U1, cavities, [])
    assert len([s for s in stitches if s.nodes[0].net == "VDD"]) >= 2
    bridges, notes, _, _ = _bridges(board, SPEC_U1)
    assert bridges == [] and not [n for n in notes if "plate piece" in n]


def _far_piece_board():
    """R2.5: R1's piece A (x -12..-2) and U1's piece B (x 0..10) on F.Cu (|y| <= 5), and the piece C (x -12..10, y
    8..12) where U1's second VDD pad has its via (U1 joins B and C: main). A 2 mm wide trace joins A and B across their
    2 mm gap; a 0.2 mm trace branches off it at x = -1 up to C (7 mm outside the plates). GND on In1 under all."""
    zones = [_zone("VDD", "F.Cu", -12, -5, -2, 5), _zone("VDD", "F.Cu", 0, -5, 10, 5),
             _zone("VDD", "F.Cu", -12, 8, 10, 12), _zone("GND", "In1.Cu", -20, -10, 15, 15)]
    tracks = [_track("VDD", "F.Cu", (-3, 0), (1, 0), 2.0), _track("VDD", "F.Cu", (-1, 0), (-1, 9), 0.2)]
    load, vias = _load("U1", 5, more=((5, 10),))
    return _board(zones, tracks, [_link("R1", -7, 2), load], vias=vias)


def test_bridge_keeps_an_entry_on_every_part():
    """R2.5: the bridge from A reaches B through 1 mm of the wide trace and C through 7 mm of the narrow branch: C's
    entry carries under PATH_MIN_SHARE of the main side's current (the share solve: A at 1, B and C at 0), and is kept
    all the same (folding keeps each piece's largest entry), where it would have been folded into B's."""
    board = _far_piece_board()
    bridges, _, cavities, _ = _bridges(board, SPEC_U1)
    assert [b.net for b in bridges] == ["VDD"]
    b = bridges[0]
    a_piece = _piece(cavities, _ports_of(board, "R1")[0])
    u1 = {_piece(cavities, n) for n in _ports_of(board, "U1")}
    assert len(u1) == 2
    c_piece = next(p for p in u1 if cavities[0].poly.geoms[p[1]].bounds[1] > 7e-3)
    pieces = [_piece(cavities, e) for e in b.entries]
    assert set(pieces) == {a_piece, *u1}
    on_c = [s for p, s in zip(pieces, b.shares) if p == c_piece]
    assert len(on_c) == 1 and on_c[0] < PATH_MIN_SHARE


def test_floating_part_with_no_copper_in_reach_gets_the_caution():
    """R2.5: _split_board without its trace: no VDD copper outside the plates touches A, which no stitch joins to B
    either. No bridge, and A gets the CAUTION note."""
    bridges, notes, _, _ = _bridges(_split_board(trace=False), SPEC_U1)
    assert bridges == []
    mine = [n for n in notes if "plate piece" in n]
    assert mine == [("F.Cu plate piece at (-15, 0) mm of VDD reaches no other piece of its planes within 32 mm: its "
                     "ports couple to the rest only through the planes' capacitance")]
    assert mine[0].severity == "caution"


def _gnd_split_board():
    """R2.5: the VDD plate on F.Cu is whole (x -20..10, |y| <= 5); the GND on In1 under it is split at x -6..-4 (two
    fills), and a 0.5 mm GND trace on In1 crosses the split (x -7..-3, y = 0): the F.Cu/In1 cavity's pieces A (x
    -20..-6) and B (x -4..10). R1's VDD pad lies on A, U1's VDD via enters B."""
    zones = [_zone("VDD", "F.Cu", -20, -5, 10, 5), _zone("GND", "In1.Cu", -25, -10, -6, 10),
             _zone("GND", "In1.Cu", -4, -10, 15, 10)]
    load, vias = _load("U1", 5)
    return _board(zones, [_track("GND", "In1.Cu", (-7, 0), (-3, 0), 0.5)], [_link("R1", -15, 2), load], vias=vias)


def test_reference_net_bridge():
    """R2.5: the GND split is what parts A and B (the VDD over them is one fill, the trace's return): one bridge, on
    GND, the trace across the split, with an entry on each piece."""
    board = _gnd_split_board()
    bridges, _, cavities, _ = _bridges(board, SPEC_U1)
    assert [(b.net, b.ports) for b in bridges] == [("GND", ())]
    b = bridges[0]
    want = {_piece(cavities, _ports_of(board, ref)[0]) for ref in ("R1", "U1")}
    assert len(want) == 2 and {_piece(cavities, e) for e in b.entries} == want
    assert b.key == "BGND.0" and all(e.net == "GND" for e in b.entries)


def test_port_island_already_joining_parts_is_not_bridged_again():
    """R2.5: C1's VDD pad sits on the trace of _split_board, its GND via 5 mm from either piece: C1 has no node, and
    its VDD island (Task 3a) has entries on A and on B. That island joins the pieces in the plane model: no bridge."""
    spec = RailSpec("VDD", 1.0, "R1", [("U1", 1.0)], port_ref="U1")
    bridges, notes, cavities, islands = _bridges(_split_board(c1=True), spec, decap_refs=["C1"])
    vdd = [i for i in islands if i.net == "VDD"]
    assert [i.ports for i in vdd] == [("C1",)]
    assert len({_piece(cavities, e) for e in vdd[0].entries}) == 2
    assert bridges == [] and not [n for n in notes if "plate piece" in n]


def _shared_split_board():
    """The group[0][0] carry: the VDD plate on In2 split into A (x -20..-10) and B (x 0..10, |y| <= 5) between GND on
    In1 and on B.Cu (under everything): A and B each bound the In1/In2 cavity (pieces A0, B0) and the In2/B.Cu one
    (A1, B1), and a GND via In1-B.Cu in each piece (a stitch) joins A0 to A1 and B0 to B1. R1 and U1 sit on B.Cu, their
    VDD vias up into In2: their nodes are in A1 and B1. A 10 mm, 0.5 mm VDD trace on In2 joins A and B."""
    zones = [_zone("VDD", "In2.Cu", -20, -5, -10, 5), _zone("VDD", "In2.Cu", 0, -5, 10, 5),
             _zone("GND", "In1.Cu", -25, -10, 15, 10), _zone("GND", "B.Cu", -25, -10, 15, 10)]
    vias = [Via("GND", (x * MM, -3 * MM), 0.4 * MM, 0.2 * MM, ("In1.Cu", "B.Cu")) for x in (-15, 5)]
    vias += [Via("VDD", (x * MM, y * MM), 0.4 * MM, 0.2 * MM, ("In2.Cu", "B.Cu")) for x, y in ((-15, 2), (5, 0))]
    r1 = _part("R1", "B.Cu", [("1", "SW", -16.65, 2, 0.8, 0.95), ("2", "VDD", -15, 2, 0.8, 0.95)])
    u1 = _part("U1", "B.Cu", [("1", "VDD", 5, 0, 0.6, 0.6)])
    return _board(zones, [_track("VDD", "In2.Cu", (-11, 0), (1, 0), 0.5)], [r1, u1], vias=vias)


def test_portless_island_group_rule():
    """The group[0][0] carry (a port island attaches an entry on a plate two cavities share in the cavity facing its
    first port's mounting layer): a bridge has no port. Each of its entries attaches in the cavity of the plate piece
    it joins; where a shared plate holds its cells in a piece of each cavity (A0 and A1, B0 and B1 on In2), in the one
    holding its side's ports' nodes (A1: R1's, B1: U1's), here the In2/B.Cu cavity (the lower cavity index would give
    In1/In2)."""
    board = _shared_split_board()
    bridges, _, cavities, _ = _bridges(board, SPEC_U1)
    lower = next(c.index for c in cavities if (c.upper, c.lower) == ("In2.Cu", "B.Cu"))
    assert lower != min(c.index for c in cavities)
    want = {_piece(cavities, _ports_of(board, ref)[0]) for ref in ("R1", "U1")}
    assert {p[0] for p in want} == {lower}
    assert [b.net for b in bridges] == ["VDD"]
    b = bridges[0]
    assert {_piece(cavities, e) for e in b.entries} == want and b.t_eff == pytest.approx(T_CU)
    assert np.all(np.linalg.eigvalsh(b.l) > 0) and np.all(np.linalg.eigvalsh(b.r_dc) > 0)


def _slot_board():
    """A shared plate (module docstring: Bridges): the VDD plate on In2 is whole (x -20..10, |y| <= 5) over GND on In1
    (the In1/In2 cavity, one piece P), and over GND on B.Cu with a slot (x -6..-4, |y| < 7) splitting its overlap with
    the VDD in two (the In2/B.Cu cavity's pieces A and B); the B.Cu GND is one fill (around the slot's ends). R1 and U1
    sit on B.Cu with their VDD vias up into In2 (nodes in A and B); nothing stitches the cavities."""
    gnd_b = [(-25, -10, -6, 10), (-4, -10, 15, 10), (-6, 7, -4, 10), (-6, -10, -4, -7)]
    zones = [_zone("VDD", "In2.Cu", -20, -5, 10, 5), _zone("GND", "In1.Cu", -25, -10, 15, 10),
             *(_zone("GND", "B.Cu", *r) for r in gnd_b)]
    vias = [Via("VDD", (x * MM, y * MM), 0.4 * MM, 0.2 * MM, ("In2.Cu", "B.Cu")) for x, y in ((-15, 2), (5, 0))]
    r1 = _part("R1", "B.Cu", [("1", "SW", -16.65, 2, 0.8, 0.95), ("2", "VDD", -15, 2, 0.8, 0.95)])
    u1 = _part("U1", "B.Cu", [("1", "VDD", 5, 0, 0.6, 0.6)])
    return _board(zones, [], [r1, u1], vias=vias)


def test_piece_on_a_shared_plate_sums_both_crossings():
    """R3b.7 (c), on _slot_board: A and B lie on one In2 VDD polygon (the plate P, the other cavity's piece, holds it
    whole) and on one B.Cu GND polygon (the fill runs around the slot's ends): apart on neither net by their plates,
    yet apart in the plane model. Both crossings, in series: the B.Cu GND around the slot's ends (the larger L, the
    island stamped) and the In2 VDD over the slot (in P's region, which holds no node: copper a bridge may pass), with
    the series CAUTION."""
    board = _slot_board()
    bridges, notes, cavities, _ = _bridges(board, SPEC_U1)
    assert [b.net for b in bridges] == ["GND"]
    want = {_piece(cavities, _ports_of(board, ref)[0]) for ref in ("R1", "U1")}
    assert len(want) == 2 and {_piece(cavities, e) for e in bridges[0].entries} == want
    assert [n.severity for n in notes if "summed in series" in n] == ["caution"]
    assert [n for n in notes if "of VDD copper and" in n and "of GND copper in series" in n]


def test_pieces_place_nodes_by_the_mesh_rule():
    """R3b.8: the plate piece holding a node is the mesh's own choice (mesh._nearest_part: the part containing it, else
    the nearest, ties to the first), one function for both, so a change of the rule lands in both."""
    assert paths._nearest_part is mesh._nearest_part


def test_missing_sign_off_group_gives_the_caution():
    """R3b.8: the sign-off port U1 has no node (its pads have no vias) and no island (no copper of it reaches a plate):
    no group is the sign-off's, so no piece can be checked for a bridge. A CAUTION says so, where the search returned
    nothing and said nothing before."""
    bridges, notes, _, _ = _bridges(_split_board(u1_via=False), SPEC_U1)
    assert bridges == []
    mine = [n for n in notes if "sign-off" in n]
    assert mine == ["VDD sign-off port U1 has no node on the planes: plate pieces were not checked for bridges"]
    assert mine[0].severity == "caution"


def _edge_spans(build) -> list[float]:
    """The largest distance between two cell centres of each plate-edge entry of a build, before folding."""
    h, out = paths.PATH_H_M, []
    for e in build.entries:
        if e.key is None:
            xy = np.stack([build.c_i[e.cells], build.c_j[e.cells]], 1) * h
            out.append(float(np.sqrt(((xy[:, None] - xy[None]) ** 2).sum(-1)).max()))
    return out


def test_contact_run_is_split_into_chains_along_the_plate_edge(monkeypatch):
    """R3b.2: on _slot_board the free B.Cu GND wraps around piece A on three sides (y = 5, x = -20, y = -5): one contact
    run, U-shaped. Ordered along its principal axis (x), its segments tied cells of the two long sides (y = -4.95 and
    4.95 mm) into one entry, its node in the middle of the plate. Chains along the plate's edge first: no entry ties
    cells farther apart than PATH_EDGE_SEG_M plus one cell."""
    built = []

    class Spy(paths._BridgeBuild):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            built.append(self)

    monkeypatch.setattr(paths, "_BridgeBuild", Spy)
    _bridges(_slot_board(), SPEC_U1)
    gnd = [b for b in built if b.net == "GND" and b.reached]
    assert gnd
    for b in gnd:
        spans = _edge_spans(b)
        assert len(spans) > 20 and max(spans) <= paths.PATH_EDGE_SEG_M + paths.PATH_H_M + 1e-9


def _spy_bridge_builds(monkeypatch) -> list:
    """Every bridge build of the search, recorded as it is made."""
    built = []

    class Spy(paths._BridgeBuild):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            built.append(self)

    monkeypatch.setattr(paths, "_BridgeBuild", Spy)
    return built


def test_bridge_between_large_pieces_keeps_its_window_and_values():
    """R3b.6 (I1): _split_board with pieces of 60 x 60 mm: a bridge's plate cells are its terminals, not unknowns, so
    its window is the floating piece buffered by w (not its box), the pieces' interiors are left out of the raster and
    the budget counts the copper outside the plates. The bridge is found (it was not: the first window's plates alone
    filled PATH_MAX_CELLS from 50 mm pieces on), its R and L within 1 % of the 10 mm pieces' (the trace's), in under 5 s
    (ruling R3.6)."""
    small, _, _, _ = _bridges(_split_board(), SPEC_U1)
    t0 = time.perf_counter()
    large, notes, _, _ = _bridges(_split_board(s=60.0), SPEC_U1)
    dt = time.perf_counter() - t0
    assert [b.key for b in small] == [b.key for b in large] == ["BVDD.0"]
    assert large[0].r_dc.shape == (1, 1) and not [n for n in notes if n.severity == "caution"]
    assert large[0].r_dc[0, 0] == pytest.approx(small[0].r_dc[0, 0], rel=0.01)
    assert large[0].l[0, 0] == pytest.approx(small[0].l[0, 0], rel=0.01)
    assert dt < 5.0


def test_bridge_budget_counts_the_copper_outside_the_plates(monkeypatch):
    """R3b.6: on _split_board, a budget above the trace's cells but below the plates' rims and the trace together finds
    the bridge (the plate cells are not counted); a budget below the first window's own copper outside the plates
    (the trace's first 4 mm) stops the search there, first window included: no bridge, and A's CAUTION names the
    window and the budget."""
    built = _spy_bridge_builds(monkeypatch)
    monkeypatch.setattr(paths, "PATH_MAX_CELLS", 1000)
    bridges, _, _, _ = _bridges(_split_board(), SPEC_U1)
    assert [b.key for b in bridges] == ["BVDD.0"]
    last = built[-1]
    assert not last.over_budget and last.n_free <= 1000 < last.n_cells
    built.clear()
    monkeypatch.setattr(paths, "PATH_MAX_CELLS", 100)
    bridges, notes, _, _ = _bridges(_split_board(), SPEC_U1)
    assert bridges == [] and len(built) == 1 and built[0].over_budget and built[0].n_free > 100
    mine = [n for n in notes if "plate piece" in n]
    assert mine == [("F.Cu plate piece at (-15, 0) mm of VDD reaches no other piece of its planes within 4 mm "
                     "(search stopped at 4 mm: cell budget): its ports couple to the rest only through the planes' "
                     "capacitance")]
    assert mine[0].severity == "caution"


def _tied(isl, idx: list[int]) -> tuple[float, float]:
    """(R, L) of a bridge with its entries `idx` tied together and every other entry at 0: 1 / the sum of their block
    of the terminal admittance (the island's matrices are referenced to entries[0])."""
    out = []
    for z in (isl.r_dc, isl.l):
        y = np.linalg.inv(z)
        t = len(z) + 1
        full = np.zeros((t, t))
        full[1:, 1:], full[0, 1:], full[1:, 0], full[0, 0] = y, -y.sum(0), -y.sum(1), y.sum()
        out.append(1.0 / full[np.ix_(idx, idx)].sum())
    return out[0], out[1]


def _force(monkeypatch, net: str) -> None:
    """Every floating group's bridge on `net` alone (the net choice bypassed)."""
    monkeypatch.setattr(paths._Pieces, "choose", lambda self, spec: {g: (net,) for g in self.floating})


def _split_reference_board(half: float = 10.0, hy: float = 5.0):
    """R3b.7 (I2; the review's probe big_split2.py 10 5): a whole VDD plate on F.Cu (|x| <= half, |y| <= hy) over GND
    on In1 split at |x| < 1 (fills x <= -1 and >= 1, 5 mm beyond the VDD), GND planes on In2 and B.Cu under all; a GND
    via In1-B.Cu in each half (x = -/+ half / 2, y = -hy / 2) and U1's GND via join each In1 half to them. R1's VDD
    pad on the left piece, U1's vias into the right one."""
    zones = [_zone("VDD", "F.Cu", -half, -hy, half, hy), _zone("GND", "In1.Cu", -half - 5, -hy - 5, -1, hy + 5),
             _zone("GND", "In1.Cu", 1, -hy - 5, half + 5, hy + 5),
             _zone("GND", "In2.Cu", -half - 5, -hy - 5, half + 5, hy + 5),
             _zone("GND", "B.Cu", -half - 5, -hy - 5, half + 5, hy + 5)]
    load, vias = _load("U1", half / 2, gnd_layers=("In1.Cu", "B.Cu"))
    vias += [Via("GND", (x * MM, -hy / 2 * MM), 0.4 * MM, 0.2 * MM, ("In1.Cu", "B.Cu")) for x in (-half / 2, half / 2)]
    return _board(zones, [], [_link("R1", -half / 2, 2), load], vias=vias)


def test_split_reference_under_a_whole_rail_plate_bridges_on_its_net():
    """R3b.7 (a, b): the pieces lie on one VDD polygon (F.Cu), so they are joined on VDD; their GND plates (In1) are two
    polygons: apart on GND alone, the bridge is on GND (R3b.1's default put it on VDD: the VDD strip over the gap,
    0.0983 mOhm, 0.108 nH, which leaves out the GND path between the In1 halves). Its R and L, R1's piece's entries tied
    and the rest at 0, within 1 % of the review's probe with the net forced to GND at 6f12d00 (force_gnd.py 10 5:
    0.881997 mOhm; 0.406431 nH with every pour's F = 1, 0.38484 nH with their chord widths, Task 5): the In1 halves
    through the vias and the In2 and B.Cu planes. No series CAUTION."""
    board = _split_reference_board()
    bridges, notes, cavities, _ = _bridges(board, SPEC_U1)
    assert [(b.key, b.net) for b in bridges] == [("BGND.0", "GND")]
    a_piece = _piece(cavities, _ports_of(board, "R1")[0])
    idx = [q for q, e in enumerate(bridges[0].entries) if _piece(cavities, e) == a_piece]
    r, lh = _tied(bridges[0], idx)
    assert r == pytest.approx(0.881997e-3, rel=0.01) and lh == pytest.approx(0.38484e-9, rel=0.01)
    assert not [n for n in notes if "summed in series" in n]
    info = [n for n in notes if n.severity == INFO and "joins the rest" in n]
    m = re.fullmatch(r"In1\.Cu plate piece at \(-5\.5, 0\) mm joins the rest of the GND planes through (\S+) mm of "
                     r"copper: (\S+) mOhm, (\S+) nH", info[0])
    assert len(info) == 1 and m is not None and (m[2], m[3]) == (f"{r * 1e3:.3g}", f"{lh * 1e9:.3g}")


def _both_split_board(gnd_trace: bool = True):
    """R3b.7 (c): the VDD plate on F.Cu and the GND under it on In1 both split at x -10..0: VDD A (x -20..-10) and B (x
    0..10, |y| <= 5) over GND fills x -25..-10 and 0..15 (|y| <= 10), the F.Cu/In1 cavity's pieces A and B, apart on
    both nets; a GND plane on B.Cu under all (U1's GND via joins it to B). A 1 mm VDD trace on F.Cu (y = 0) crosses
    the gap, and, with `gnd_trace`, a 0.25 mm GND trace under its middle on In1. R1's VDD pad lies on A, U1's vias
    enter B."""
    zones = [_zone("VDD", "F.Cu", -20, -5, -10, 5), _zone("VDD", "F.Cu", 0, -5, 10, 5),
             _zone("GND", "In1.Cu", -25, -10, -10, 10), _zone("GND", "In1.Cu", 0, -10, 15, 10),
             _zone("GND", "B.Cu", -25, -10, 15, 10)]
    tracks = [_track("VDD", "F.Cu", (-11, 0), (1, 0), 1.0)]
    if gnd_trace:
        tracks.append(_track("GND", "In1.Cu", (-11, 0), (1, 0), 0.25))
    load, vias = _load("U1", 5)
    return _board(zones, tracks, [_link("R1", -15, 2), load], vias=vias)


def test_both_nets_split_sum_their_crossings_in_series(monkeypatch):
    """R3b.7 (c): A is apart from B on VDD and on GND: both crossings, in series. The bridge is the one of the larger L
    (A's entries tied, the rest at 0), re-referenced to an entry on B, with the other net's R and L added to A's block:
    its R and L, A tied, are the sums of the two one-net bridges' (each forced alone) within 1 %. The series INFO
    replaces the one-net INFO, and a CAUTION says the loop is approximate."""
    board = _both_split_board()
    one = {}
    for net in ("VDD", "GND"):
        with monkeypatch.context() as m:
            _force(m, net)
            got, _, cavities, _ = _bridges(board, SPEC_U1)
        assert [b.net for b in got] == [net]
        a_piece = _piece(cavities, _ports_of(board, "R1")[0])
        one[net] = (*_tied(got[0], [q for q, e in enumerate(got[0].entries) if _piece(cavities, e) == a_piece]),
                    got[0])
    stamped = max(("VDD", "GND"), key=lambda n: one[n][1])
    bridges, notes, cavities, _ = _bridges(board, SPEC_U1)
    assert [(b.key, b.net) for b in bridges] == [(f"B{stamped}.0", stamped)]
    b = bridges[0]
    a_piece = _piece(cavities, _ports_of(board, "R1")[0])
    b_piece = _piece(cavities, _ports_of(board, "U1")[0])
    assert _piece(cavities, b.entries[0]) == b_piece  # the reference: an entry on the sign-off's piece
    r, lh = _tied(b, [q for q, e in enumerate(b.entries) if _piece(cavities, e) == a_piece])
    assert r == pytest.approx(one["VDD"][0] + one["GND"][0], rel=0.01)
    assert lh == pytest.approx(one["VDD"][1] + one["GND"][1], rel=0.01)
    assert len(b.entries) == len(one[stamped][2].entries)
    layer = "F.Cu" if stamped == "VDD" else "In1.Cu"
    info = [n for n in b.notes if n.severity == INFO and "joins the rest" in n]
    m = re.fullmatch(rf"{re.escape(layer)} plate piece at \(-15, 0\) mm joins the rest of its planes through (\S+) mm "
                     r"of VDD copper and (\S+) mm of GND copper in series: (\S+) mOhm, (\S+) nH", info[0])
    assert len(info) == 1 and m is not None and info[0] in notes
    assert float(m[1]) == pytest.approx(10.0, rel=0.1) and float(m[2]) == pytest.approx(10.0, rel=0.1)
    assert m[3] == f"{r * 1e3:.3g}" and m[4] == f"{lh * 1e9:.3g}"
    caution = [n for n in notes if "summed in series" in n]
    assert caution == [(f"path island B{stamped}.0 ({layer} plate piece at (-15, 0) mm): its VDD and GND crossings are "
                        f"summed in series; their loop is approximate")]
    assert caution[0].severity == "caution" and caution[0] in b.notes


def _series_not_spd(monkeypatch):
    """_Made.select gives None inside _Made.in_series alone, as _ref_to does where the moved reference leaves a matrix
    that is not symmetric positive definite: the two-net group's series step meets such a reference."""
    select, in_series, inside = paths._Made.select, paths._Made.in_series, []

    def not_spd(self, keep):
        return None if inside else select(self, keep)

    def series(self, *args, **kw):
        inside.append(1)
        try:
            return in_series(self, *args, **kw)
        finally:
            inside.pop()

    monkeypatch.setattr(paths._Made, "select", not_spd)
    monkeypatch.setattr(paths._Made, "in_series", series)


def test_series_bridge_whose_moved_reference_is_not_spd_is_left_out(monkeypatch):
    """M3b.11: where the two-net group's series step cannot move the carrier's reference (the reduced matrix is not
    symmetric positive definite, _Made.select None), the group's bridge is left out with a CAUTION saying why, as a
    group that reaches no other piece is: no exception, no series bridge, its ports coupled to the rest only through
    the planes' capacitance; and the rail still runs on the plane model."""
    from emsolver.pdn.elements import Vrm
    from emsolver.pdn.plane import run as pr

    board = _joined_split_board()  # its carrier's reference moves to B: the series step selects
    assert len(_bridges(board, SPEC_U1)[0]) == 1
    _series_not_spd(monkeypatch)
    bridges, notes, _, _ = _bridges(board, SPEC_U1)
    assert bridges == []
    assert not [n for n in notes if "summed in series" in n or "in series:" in n or "reaches no other piece" in n]
    left = [n for n in notes if "series reduction" in n]
    assert len(left) == 1 and left[0].severity == CAUTION
    assert re.fullmatch(r"(F\.Cu|In1\.Cu) plate piece at \(-15, 0\) mm joins the rest of its planes through its VDD "
                        r"and GND crossings, but their series reduction is not positive definite: the bridge is left "
                        r"out, and its ports couple to the rest only through the planes' capacitance", left[0])
    r = pr.run_pdn_plane(board, SPEC_U1, [], Vrm(1e-3, 1e-9, "default"), 10.0, 100e6)
    assert r.model == "2d" and np.all(np.isfinite(r.z)) and any("series reduction" in w for w in r.warnings)


def test_series_bridge_keeps_the_notes_of_the_crossing_it_carries(monkeypatch):
    """R3b.7 (c): the island that carries the other net's crossing in series carries that crossing's build notes too:
    with the VDD search stopped by the cell budget (forced here), the GND bridge (the larger L, the one stamped) has
    the VDD build's budget INFO, under its own key."""
    grow = paths._grow_bridge

    def stopped(ctx, pieces, net, gids):
        b, w, hit = grow(ctx, pieces, net, gids)
        b.budget_stop = b.budget_stop or net == "VDD"
        return b, w, hit

    monkeypatch.setattr(paths, "_grow_bridge", stopped)
    bridges, notes, _, _ = _bridges(_both_split_board(), SPEC_U1)
    assert [b.key for b in bridges] == ["BGND.0"]
    stop = [n for n in notes if "cell budget" in n]
    assert len(stop) == 1 and stop[0].severity == INFO and stop[0] in bridges[0].notes
    assert re.fullmatch(r"path island BGND\.0 \(F\.Cu plate piece at \(-15, 0\) mm\): search stopped at \d+ mm: cell "
                        r"budget", stop[0])


def test_series_bridge_needs_both_nets():
    """R3b.7 (c): without the GND trace no GND copper joins A to B within the cap: no bridge at all (the VDD trace alone
    would leave the GND gap out of the loop), and the unreached CAUTION names GND."""
    bridges, notes, _, _ = _bridges(_both_split_board(gnd_trace=False), SPEC_U1)
    assert bridges == [] and not [n for n in notes if "joins the rest" in n]
    mine = [n for n in notes if "plate piece" in n]
    assert mine == [("In1.Cu plate piece at (-15, 0) mm of GND reaches no other piece of its planes within 32 mm: its "
                     "ports couple to the rest only through the planes' capacitance")]
    assert mine[0].severity == "caution"


def _ring_zone(net: str, layer: str, pts: list[tuple[float, float]]) -> Zone:
    return Zone(net, layer, [[(x * MM, y * MM) for x, y in pts]])


def _joined_split_board():
    """R3b.9 (a'): the F.Cu/In1 cavity's pieces A (x -20..-10) and B (x 0..10, |y| <= 5) of one VDD polygon on F.Cu
    (joined by its strip x -10..0, y 3..5, over a cut-out of the GND) and one GND polygon on In1 (x -25..15, |y| <= 10,
    joined by its strip x -10..0, y -10..-3, under a cut-out of the VDD): apart on neither net. A solid GND pour on
    B.Cu under all, a GND via In1-B.Cu in A (x -15, y -3) and U1's GND via in B join it to both GND plates. R1's VDD
    pad lies on A, U1's vias enter B."""
    zones = [_ring_zone("VDD", "F.Cu", [(-20, -5), (-10, -5), (-10, 3), (0, 3), (0, -5), (10, -5), (10, 5), (-20, 5)]),
             _ring_zone("GND", "In1.Cu", [(-25, -10), (15, -10), (15, 10), (0, 10), (0, -3), (-10, -3), (-10, 10),
                                          (-25, 10)]),
             _zone("GND", "B.Cu", -25, -10, 15, 10)]
    load, vias = _load("U1", 5)
    vias.append(Via("GND", (-15 * MM, -3 * MM), 0.4 * MM, 0.2 * MM, ("In1.Cu", "B.Cu")))
    return _board(zones, [], [_link("R1", -15, 2), load], vias=vias)


def test_shared_plate_polygon_crossing_uses_only_that_polygon(monkeypatch):
    """R3b.9 (a'), the fallback of R3b.10: A and B lie on one VDD polygon (F.Cu) and one GND polygon (In1). With
    PATH_MAX_CELLS below every layer's GND copper in the first window (In1 and the B.Cu pour, which the vias join to
    both pieces: 47,837 cells outside the plates) and above the In1 polygon's own in every window (47,000 at 32 mm),
    GND crosses on that polygon's copper alone: its cells all lie on In1 (the B.Cu pour is left out of it and faces it
    as return copper). VDD's first window fits (800 cells), so it crosses on every layer's copper, which is the F.Cu
    polygon's alone (U1's B.Cu pad, in its 16 mm window, joins no piece to another). Both crossings in series (R3b.7
    (c)): A's group-tied R and L are the sums of the two crossings (each net forced alone) within 1 %."""
    monkeypatch.setattr(paths, "PATH_MAX_CELLS", 47_400)
    board = _joined_split_board()
    one = {}
    for net, layer in (("VDD", "F.Cu"), ("GND", "In1.Cu")):
        with monkeypatch.context() as m:
            _force(m, net)
            built = _spy_bridge_builds(m)
            got, _, cavities, _ = _bridges(board, SPEC_U1)
        assert [b.net for b in got] == [net]
        reached = [b for b in built if b.reached]
        assert reached and all(b.island_layers == [layer] for b in reached)
        assert all((b.fallback is not None) == (net == "GND") for b in reached)
        assert all(b.layers == [layer] for b in reached if b.fallback is not None)
        a_piece = _piece(cavities, _ports_of(board, "R1")[0])
        one[net] = _tied(got[0], [q for q, e in enumerate(got[0].entries) if _piece(cavities, e) == a_piece])
    built = _spy_bridge_builds(monkeypatch)
    bridges, notes, cavities, _ = _bridges(board, SPEC_U1)
    gnd = [b for b in built if b.net == "GND" and b.reached]
    assert gnd and all(set(b.island_layers) == {"In1.Cu"} for b in gnd)
    cells = [b.c_li[b.cell_of[np.flatnonzero(b.g_island[b.grp])]] for b in gnd]
    assert all(len(c) and {b.layers[k] for k in c.tolist()} == {"In1.Cu"} for b, c in zip(gnd, cells))
    assert len(bridges) == 1
    a_piece = _piece(cavities, _ports_of(board, "R1")[0])
    r, lh = _tied(bridges[0], [q for q, e in enumerate(bridges[0].entries) if _piece(cavities, e) == a_piece])
    assert r == pytest.approx(one["VDD"][0] + one["GND"][0], rel=0.01)
    assert lh == pytest.approx(one["VDD"][1] + one["GND"][1], rel=0.01)
    assert [n.severity for n in notes if "summed in series" in n] == ["caution"]


def _overlap_board():
    """R3b.9 (b'): the VDD plate on In2 is whole (x -20..10, |y| <= 5) over GND on In1 (the In1/In2 cavity, one piece
    P), and over GND on B.Cu with a slot (x -6..-4, |y| < 7) splitting its overlap with the VDD in two (the In2/B.Cu
    cavity's pieces A and B; the B.Cu GND is one fill around the slot's ends). A GND via In1-B.Cu in B (a stitch)
    joins P to B; U1's VDD via enters B, R1's enters A. A's VDD plate lies on P's (the same In2 copper)."""
    vias = [Via("VDD", (x * MM, y * MM), 0.4 * MM, 0.2 * MM, ("In2.Cu", "B.Cu")) for x, y in ((-15, 2), (5, 0))]
    vias.append(Via("GND", (5 * MM, -3 * MM), 0.4 * MM, 0.2 * MM, ("In1.Cu", "B.Cu")))
    gnd_b = [(-25, -10, -6, 10), (-4, -10, 15, 10), (-6, 7, -4, 10), (-6, -10, -4, -7)]
    zones = [_zone("VDD", "In2.Cu", -20, -5, 10, 5), _zone("GND", "In1.Cu", -25, -10, 15, 10),
             *(_zone("GND", "B.Cu", *r) for r in gnd_b)]
    r1 = _part("R1", "B.Cu", [("1", "SW", -16.65, 2, 0.8, 0.95), ("2", "VDD", -15, 2, 0.8, 0.95)])
    u1 = _part("U1", "B.Cu", [("1", "VDD", 5, 0, 0.6, 0.6)])
    return _board(zones, [], [r1, u1], vias=vias)


def test_overlapping_plates_join_at_zero_length(monkeypatch):
    """R3b.9 (b', c'): A's VDD plate (In2) overlaps the sign-off piece P's VDD plate on In2 (one sheet): VDD joins them
    at zero length, no crossing and no CAUTION for it. A is apart from B on neither net, so its bridge is the GND
    crossing alone (around the slot's ends on B.Cu), with the one-net INFO: the same island as GND forced alone."""
    board = _overlap_board()
    cavities, _ = find_cavities(board, "VDD", "GND")
    _, stitches, _ = find_ports(board, SPEC_U1, cavities, [])
    assert [s for s in stitches if s.nodes[0].net == "GND" and len({n.cavity for n in s.nodes}) == 2]
    with monkeypatch.context() as m:
        _force(m, "GND")
        forced, _, _, _ = _bridges(board, SPEC_U1)
    bridges, notes, cavities, _ = _bridges(board, SPEC_U1)
    assert [(b.key, b.net) for b in bridges] == [("BGND.0", "GND")] == [(b.key, b.net) for b in forced]
    a_piece = _piece(cavities, _ports_of(board, "R1")[0])
    idx = [q for q, e in enumerate(bridges[0].entries) if _piece(cavities, e) == a_piece]
    r, lh = _tied(bridges[0], idx)
    r0, l0 = _tied(forced[0], [q for q, e in enumerate(forced[0].entries) if _piece(cavities, e) == a_piece])
    assert idx and r == pytest.approx(r0, rel=1e-6) and lh == pytest.approx(l0, rel=1e-6)
    assert not [n for n in notes if "of VDD reaches no other piece" in n or "summed in series" in n]
    info = [n for n in notes if n.severity == INFO and "joins the rest" in n]
    m = re.fullmatch(r"B\.Cu plate piece at \(-13, 0\) mm joins the rest of the GND planes through (\S+) mm of copper: "
                     r"(\S+) mOhm, (\S+) nH", info[0]) if len(info) == 1 else None
    assert m is not None and (m[2], m[3]) == (f"{r * 1e3:.3g}", f"{lh * 1e9:.3g}")


def test_group_at_zero_length_on_both_nets_is_joined(monkeypatch):
    """R3b.9 (c'): a group at zero length on both nets is joined, no bridge, and the others join through it. On
    _split_board with a third VDD piece D (x -40..-30, |y| <= 5) where the decap C2 sits, a 0.5 mm trace joining D to A
    alone, A's group taken at zero length on both nets: A gets no bridge and no note, and D's bridge lands on A (the
    sign-off's side), kept: where A counted as apart from the sign-off's group, D's bridge was dropped with A's and D
    got the unreached CAUTION."""
    board = _split_board()
    board.zones.append(_zone("VDD", "F.Cu", -40, -5, -30, 5))
    board.zones.append(_zone("GND", "In1.Cu", -45, -10, -25, 10))
    board.tracks.append(_track("VDD", "F.Cu", (-31, 0), (-19, 0), 0.5))
    c2, _ = _part("C2", "F.Cu", [("1", "VDD", -35, 0, 0.5, 0.5), ("2", "GND", -35, 1.5, 0.5, 0.5)])
    board.pads.extend(c2)
    board.vias.append(Via("GND", (-35 * MM, 1.5 * MM), 0.4 * MM, 0.2 * MM, ("F.Cu", "In1.Cu")))
    a_xy = shapely.Point(-15 * MM, 0)
    monkeypatch.setattr(paths._Pieces, "zero",
                        lambda self, g, net: any(self.parts[i][2].contains(a_xy) for i in self.members(g)))
    bridges, notes, cavities, _ = _bridges(board, SPEC_U1, decap_refs=["C2"])
    assert [(b.key, b.net) for b in bridges] == [("BVDD.0", "VDD")]
    a_piece = _piece(cavities, _ports_of(board, "R1")[0])
    ports, _, _ = find_ports(board, SPEC_U1, cavities, ["C2"])
    d_piece = _piece(cavities, next(p for p in ports if p.ref == "C2").nodes[0])
    assert {_piece(cavities, e) for e in bridges[0].entries} == {a_piece, d_piece}
    assert not [n for n in notes if n.severity == "caution"]
    assert [n for n in notes if "joins the rest" in n] == [n for n in bridges[0].notes if "joins the rest" in n]
    assert len([n for n in notes if "joins the rest" in n]) == 1


def _parallel_board():
    """R3b.10: the In1/In2 cavity's pieces A (x -12..-2) and B (x 0..10, |y| <= 5) of one VDD polygon on In2, joined by
    its strip x -2..0, y 4.6..5 (2 x 0.4 mm, under a notch of the In1 GND, x -2..0, y >= 3.6: outside the cavity), and
    of one GND polygon on In1 (x -17..15, |y| <= 10, less the notch): apart on neither net. A 0.5 mm VDD trace on F.Cu
    (y = -3, over the In1 GND) runs from a VDD via F.Cu-In2 in A (x -3) to one in B (x 1): a path in parallel with the
    strip, on another layer. R1's VDD pad (x -7) has a via into A; U1's vias enter B."""
    zones = [_ring_zone("VDD", "In2.Cu", [(-12, -5), (-2, -5), (-2, 4.6), (0, 4.6), (0, -5), (10, -5), (10, 5),
                                          (-12, 5)]),
             _ring_zone("GND", "In1.Cu", [(-17, -10), (15, -10), (15, 10), (0, 10), (0, 3.6), (-2, 3.6), (-2, 10),
                                          (-17, 10)])]
    vias = [Via("VDD", (x * MM, y * MM), 0.4 * MM, 0.2 * MM, ("F.Cu", "In2.Cu"))
            for x, y in ((-3, -3), (1, -3), (-7, 0))]
    load, more = _load("U1", 5)
    return _board(zones, [_track("VDD", "F.Cu", (-3, -3), (1, -3), 0.5)], [_link("R1", -7), load], vias=vias + more)


# _parallel_board's VDD crossing on the In2 polygon's copper alone, as the round-2 build (ruling R3b.9 (a'), 56615ce)
# gives it: (R, L) with R1's piece's entries tied and the rest at 0 (_tied); R is rho l / (w t) of the strip. L with
# the strip's chord (0.4 mm) as its width (Task 5): 2.696 nH at F = 1, the strip taken as a wide pour
PARALLEL_POLYGON_ONLY = (2.457142857142839e-3, 8.808296257636087e-10)


def test_polygon_joined_net_uses_every_layer_when_affordable(monkeypatch):
    """R3b.10: A and B are joined on VDD by their In2 polygon, and the F.Cu trace joins them in parallel. The
    every-layer build's first window fits PATH_MAX_CELLS (non-plate cells), so the VDD crossing (forced alone) is made
    of every layer's copper: its island holds the trace's F.Cu cells as well as the strip's In2 ones. The trace and its
    vias are a piece of copper apart from the strip, so a bridge of their own, in parallel with the strip's (which is
    the round-2 crossing unchanged, within 1e-9). Together, A's entries tied, their R and L are below the polygon-only
    crossing's (Thomson: copper added only lowers L). No fallback note."""
    built = _spy_bridge_builds(monkeypatch)
    _force(monkeypatch, "VDD")
    board = _parallel_board()
    bridges, notes, cavities, _ = _bridges(board, SPEC_U1)
    reached = [b for b in built if b.reached]
    cells = [b.c_li[b.cell_of[np.flatnonzero(b.g_island[b.grp])]] for b in reached]
    assert reached and all({b.layers[k] for k in c.tolist()} == {"F.Cu", "In2.Cu"} for b, c in zip(reached, cells))
    assert [b.net for b in bridges] == ["VDD", "VDD"]
    a_piece = _piece(cavities, _ports_of(board, "R1")[0])
    tied = [_tied(b, [q for q, e in enumerate(b.entries) if _piece(cavities, e) == a_piece]) for b in bridges]
    strip = [k for k, (_, lh) in enumerate(tied) if lh == pytest.approx(PARALLEL_POLYGON_ONLY[1], rel=1e-9)]
    assert len(strip) == 1 and tied[strip[0]][0] == pytest.approx(PARALLEL_POLYGON_ONLY[0], rel=1e-9)
    trace = bridges[1 - strip[0]]
    assert all(e.key.startswith("V") for e in trace.entries)  # it enters A and B through its vias
    r = 1.0 / sum(1.0 / x for x, _ in tied)
    lh = 1.0 / sum(1.0 / x for _, x in tied)
    assert r < PARALLEL_POLYGON_ONLY[0] and lh < PARALLEL_POLYGON_ONLY[1]
    assert not [n for n in notes if "plate copper" in n]


def test_polygon_joined_net_falls_back_over_budget(monkeypatch):
    """R3b.10: _parallel_board with PATH_MAX_CELLS below the every-layer build's first window (the trace, its vias,
    R1's pad and the strip outside the plates: 432 cells) and above every window of the strip alone (80): the VDD
    crossing (forced alone) falls back to the shared In2 polygon's own copper (ruling R3b.9 (a')). Its cells all lie on
    In2, its value is the round-2 build's (PARALLEL_POLYGON_ONLY) within 1e-9, and an INFO note on the bridge says
    the full copper was over the budget."""
    built = _spy_bridge_builds(monkeypatch)
    _force(monkeypatch, "VDD")
    monkeypatch.setattr(paths, "PATH_MAX_CELLS", 200)
    board = _parallel_board()
    bridges, notes, cavities, _ = _bridges(board, SPEC_U1)
    assert built[0].over_budget and built[0].w == paths.PATH_WINDOW0_M and built[0].n_free > 200
    reached = [b for b in built if b.reached]
    cells = [b.c_li[b.cell_of[np.flatnonzero(b.g_island[b.grp])]] for b in reached]
    assert reached and all(b.layers == b.island_layers == ["In2.Cu"] for b in reached)
    assert all(len(c) and {b.layers[k] for k in c.tolist()} == {"In2.Cu"} for b, c in zip(reached, cells))
    assert [(b.key, b.net) for b in bridges] == [("BVDD.0", "VDD")]
    a_piece = _piece(cavities, _ports_of(board, "R1")[0])
    r, lh = _tied(bridges[0], [q for q, e in enumerate(bridges[0].entries) if _piece(cavities, e) == a_piece])
    assert r == pytest.approx(PARALLEL_POLYGON_ONLY[0], rel=1e-9)
    assert lh == pytest.approx(PARALLEL_POLYGON_ONLY[1], rel=1e-9)
    mine = [n for n in notes if "plate copper" in n]
    assert mine == [("path island BVDD.0 (In2.Cu plate piece at (-7, 0) mm): its VDD crossing uses only the shared VDD "
                     "plate copper; the full VDD copper within 4 mm exceeds the cell budget")]
    assert mine[0].severity == INFO and mine[0] in bridges[0].notes


def test_plate_edge_entries_are_marked_as_strips():
    """R4.4: paths marks each plate-edge entry (key "E<island key>.<k>", a contact strip, r = contact length / 4)
    ViaNode.edge, which nearfield.near_correction reads (its own near-field class, as a pad node's); a via entry (the
    via's own key and barrel radius) is a barrel and is not marked. R1's trace island enters its plate at the edge,
    the trace of test_via_entry_through_the_near_plate_carries_its_segment through its via V0, and the split board's
    bridge enters both pieces at their edges."""
    (trace,), _, _ = _islands(_trace_board(0.5), SPEC_R1)
    assert [(e.key, e.edge) for e in trace.entries] == [(f"E{trace.key}.0", True)]
    zones = [_zone("VDD", "In2.Cu", 0, -10, 15, 10), _zone("GND", "In1.Cu", -20, -10, 15, 10)]
    vias = [Via("VDD", (2 * MM, 0.0), 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu"))]
    (through,), _, _ = _islands(_board(zones, [_track("VDD", "F.Cu", (-12, 0), (2, 0), 0.3)], [_link("R1", -12)],
                                       vias=vias), SPEC_R1)
    assert [(e.key, e.edge) for e in through.entries] == [("V0", False)]
    (bridge,), _, _, _ = _bridges(_split_board(), SPEC_U1)
    assert [(e.key, e.edge) for e in bridge.entries] == [(f"E{bridge.key}.{k}", True) for k in range(2)]


# ---- mixed ports (Task 8b, ruling R8.2) ---------------------------------------------------------------------------

def _mixed_board():
    """GND In1 over VDD In2 (x -16..10, y -6..5), 0402-like parts on F.Cu, every via F.Cu to its plate:
    - C1, mixed: its VDD pad holds a via to In2; its GND pad (left) runs a 0.25 mm GND trace 5 mm to two GND vias,
      through R2's GND pad (the mounting search stops at a pad, as Kria's C46 / C56 tracks through R51 / R50);
    - C2: a via in each pad, the plain mounting;
    - C3, no node: its VDD pad and its GND pad each reach a via of their net only through such a trace (R3, R4);
    - C4, mixed, its GND pad on a 1 mm stub that meets nothing."""
    zones = [_zone("GND", "In1.Cu", -16, -6, 10, 5), _zone("VDD", "In2.Cu", -16, -6, 10, 5)]
    tracks = [_track("GND", "F.Cu", (-7, 0), (-9.6, 0), 0.25), _track("GND", "F.Cu", (-9.9, 0), (-12, 0), 0.25),
              _track("GND", "F.Cu", (-12, 0), (-12, 0.8), 0.25),
              _track("VDD", "F.Cu", (-1, -3), (-3.6, -3), 0.25), _track("VDD", "F.Cu", (-3.9, -3), (-6, -3), 0.25),
              _track("GND", "F.Cu", (0, -3), (2.6, -3), 0.25), _track("GND", "F.Cu", (2.9, -3), (5, -3), 0.25),
              _track("GND", "F.Cu", (5, 3), (6, 3), 0.25)]
    pad = (0.59, 0.64)
    parts = [_part("C1", "F.Cu", [("1", "VDD", -6, 0, *pad), ("2", "GND", -7, 0, *pad)]),
             _part("R2", "F.Cu", [("1", "GND", -9.75, 0, *pad), ("2", "SW", -9.75, 1, *pad)]),
             _part("C2", "F.Cu", [("1", "VDD", 4, 0, *pad), ("2", "GND", 5, 0, *pad)]),
             _part("C3", "F.Cu", [("1", "VDD", -1, -3, *pad), ("2", "GND", 0, -3, *pad)]),
             _part("R3", "F.Cu", [("1", "VDD", -3.75, -3, *pad), ("2", "SW", -3.75, -4, *pad)]),
             _part("R4", "F.Cu", [("1", "GND", 2.75, -3, *pad), ("2", "SW", 2.75, -4, *pad)]),
             _part("C4", "F.Cu", [("1", "VDD", 4, 3, *pad), ("2", "GND", 5, 3, *pad)])]
    v = 0.4 * MM, 0.2 * MM
    vias = [Via("VDD", (-6 * MM, 0.0), *v, ("F.Cu", "In2.Cu")),
            *(Via("GND", (-12 * MM, y * MM), *v, ("F.Cu", "In1.Cu")) for y in (0, 0.8)),
            Via("VDD", (4 * MM, 0.0), *v, ("F.Cu", "In2.Cu")), Via("GND", (5 * MM, 0.0), *v, ("F.Cu", "In1.Cu")),
            Via("VDD", (-6 * MM, -3 * MM), *v, ("F.Cu", "In2.Cu")),
            Via("GND", (5 * MM, -3 * MM), *v, ("F.Cu", "In1.Cu")),
            Via("VDD", (4 * MM, 3 * MM), *v, ("F.Cu", "In2.Cu"))]
    return _board(zones, tracks, parts, vias)


MIXED_REFS = ("C1", "C2", "C3", "C4")


def test_port_with_vias_on_one_net_is_searched_on_the_other_only():
    """Task 8b item 1: a port with via nodes of one net (C1: VDD) whose pads of the other net (GND) reach no via
    toward its near plate (the mounting's "not locally connected") and lie off the GND plates gets an island search
    on GND alone, from its GND pads; a port whose mounting finds its return (C2) gets none; a port with no node (C3)
    keeps today's rule, a search on each net it has pads off the plates on. path_nets lists the nets searched. A mixed
    port whose search reaches no plate (C4) gets the search's note, and keeps today's flat branch (the addendum's
    "When it fails": its mounting fallback, noted), so the note says so instead of "not in the plane model"."""
    board = _mixed_board()
    spec = RailSpec("VDD", 1.0, "", [])
    islands, notes, cavities = _islands(board, spec, MIXED_REFS)
    ports, _, _ = find_ports(board, spec, cavities, list(MIXED_REFS))
    assert [(p.name, [n.net for n in p.nodes]) for p in ports] == [("C1", ["VDD"]), ("C2", ["VDD"]), ("C3", []),
                                                                     ("C4", ["VDD"])]
    assert sorted((isl.net, isl.ports) for isl in islands) == [("GND", ("C1",)), ("GND", ("C3",)), ("VDD", ("C3",))]
    c1 = next(isl for isl in islands if isl.ports == ("C1",))
    assert {e.net for e in c1.entries} == {"GND"} and c1.port_mm[0] == pytest.approx(5.4, abs=0.6)
    assert paths.path_nets(board, spec, cavities, ports) == {"C1": ("GND",), "C3": ("VDD", "GND"), "C4": ("GND",)}
    (c4,) = [n for n in notes if n.startswith("C4")]
    assert "its GND copper outside the plates" in c4 and c4.endswith("its flat mounting branch kept")
    assert not [n for n in notes if n.startswith(("C1", "C2", "C3"))]


# ---- the two-pad body strip on every port (ruling R8.6 (b)) ---------------------------------------------------------

def _mixed_ports(refs=MIXED_REFS):
    board = _mixed_board()
    spec = RailSpec("VDD", 1.0, "", [])
    cavities, _ = find_cavities(board, "VDD", "GND")
    ports, stitches, _ = find_ports(board, spec, cavities, list(refs))
    return board, cavities, ports, stitches


def test_body_strip_once_on_every_port_whatever_its_connection():
    """Ruling R8.6 (b): every port carries its part's two-pad body strip once, whatever its connection: the mounting
    model's L'(w, h_s) x pitch (mount_inductance: w the narrower pad's width across the pad-to-pad axis, h_s to the
    nearest plane facing the pads), Branches.body_h. _mixed_board's parts are alike (0402-like pads 1 mm apart, GND
    In1 0.2 mm below): C2 a vias port (a via in each pad: its branch is the strip alone), C1 mixed (its VDD via's leg,
    in series with its GND island, carries the strip) and C3 with no node (no leg: the strip is on its tie)."""
    from emsolver.pdn.plane.branch import port_branches
    board, cavities, ports, _ = _mixed_ports()
    by = {p.name: p for p in ports}
    strip = microstrip_l_per_m(0.64 * MM, 0.2 * MM) * 1.0 * MM
    c2 = port_branches(board, by["C2"], "VDD", "GND", cavities)
    c1 = port_branches(board, replace(by["C1"], connection="path"), "VDD", "GND", cavities)
    c3 = port_branches(board, replace(by["C3"], connection="path"), "VDD", "GND", cavities)
    assert c2.body_h == c1.body_h == c3.body_h == pytest.approx(strip, rel=1e-12)
    np.testing.assert_allclose(c2.l, [[strip]], rtol=1e-9)
    np.testing.assert_allclose(c1.l, [[strip]], rtol=1e-9)  # its VDD via in its pad: its leg is the strip
    assert c3.l.shape == (0, 0) and not c3.fallback and not c3.tied and c3.note is None


def test_island_port_of_zero_length_copper_is_its_vias_port():
    """Ruling R8.6 (b): one geometry, _mixed_board's C2, built as a vias port (its VDD via V3 in its pad, its GND via
    the return) and as an island port of zero-length copper (no node: a VDD island with no R and no L entered at V3,
    its barrel C2's): the body term is the same number in each (Branches.body_h) and the island port carries it in
    series on its tie, so the two give one Z_board."""
    from emsolver.pdn.plane.branch import port_branches
    from emsolver.pdn.plane.direct import z_vias_direct
    from emsolver.pdn.plane.mesh import build_system
    from emsolver.pdn.plane.network import port_columns, z_board
    board, cavities, (c2,), stitches = _mixed_ports(["C2"])
    via = port_branches(board, c2, "VDD", "GND", cavities)
    tie = replace(c2, nodes=(), plate_l=(), connection="path")
    bare = port_branches(board, tie, "VDD", "GND", cavities)
    assert bare.body_h == via.body_h > 0
    isl = paths.PathIsland("IVDD.0", "VDD", ("C2",), c2.nodes, c2.plate_l, np.zeros((1, 1)), np.zeros((1, 1)), T_CU,
                           (0.0,), (0.0,), (0.0,), ())
    sys = build_system(cavities, [c2], stitches, 0.5 * MM)
    f = np.array([1e6, 1e8])
    zv = np.stack([z_vias_direct(sys, x) for x in f])
    cols = port_columns(sys)
    want, kept, _ = z_board(zv, f, [c2], [via], cols)
    got, kept_i, notes = z_board(zv, f, [tie], [bare], cols, [isl])
    assert kept == kept_i == [0] and notes == []
    np.testing.assert_allclose(got, want, rtol=1e-12)


# ---- the relief form (ruling R8.7: rulings R8.5's C2 detection, kept as a classifier) --------------------------------

SPOKES = [["VDD", "F.Cu", -3, y0, -3, y1, 0.3] for y0, y1 in ((0.4, 0.75), (-0.4, -0.75))]
SPOKES += [["VDD", "F.Cu", x0, 0, x1, 0, 0.3] for x0, x1 in ((-3.4, -3.75), (-2.6, -2.25))]


def _spokes_board(**change):
    """The FastHenry case path_mixed_rail_spokes (tools/fasthenry/make_cases.py) as validated.path_board builds it: C1
    on the F.Cu VDD plate over the In1 GND plate, its GND pad (right) with two vias into In1 in a 0.12 mm clearance of
    the plate, its VDD pad (left) in a hole 0.12 mm wider than the pad all round, joined to the plate by four 0.3 mm
    spokes; `change` replaces entries of the geometry."""
    from emsolver.pdn.plane.validated import path_board
    geo = {"name": "spokes", "stack": {"t_mm": 0.035, "gaps_mm": [0.2, 0.2, 0.2]},
           "zones": [["VDD", "F.Cu", -10, -5, 10, 5], ["GND", "In1.Cu", -10, -5, 10, 5]], "steer": [],
           "holes": [["F.Cu", -3.62, -0.62, -2.38, 0.62], ["F.Cu", -1.62, -0.62, -0.38, 0.62]], "tracks": SPOKES,
           "pads": [["C1", "1", "VDD", "F.Cu", -3, 0, 1.0, 1.0], ["C1", "2", "GND", "F.Cu", -1, 0, 1.0, 1.0]],
           "vias": [["GND", -1, y, 0.2, 0.4, "F.Cu", "In1.Cu"] for y in (-0.25, 0.25)]}
    return path_board({"geometry": {**geo, **change}})


def _kept(board, spec, refs):
    """(cavities, ports, islands) as the plane run keeps them (plane/run.py _paths): find_ports, find_islands, a port
    on an island marked "path"."""
    cavities, _ = find_cavities(board, spec.net, spec.ref_net, fringing=False)
    ports, _, _ = find_ports(board, spec, cavities, list(refs))
    islands, _ = find_islands(board, spec, cavities, ports)
    on = {name for isl in islands for name in isl.ports}
    return cavities, [replace(p, connection="path") if p.name in on else p for p in ports], islands


# a second VDD pad of C1 above its first in a taller relief hole, joined to it by a VDD track and to the plate by a
# spoke of its own: one relief piece holding two pads, all of it within 0.62 mm of the plate
TWO_PADS = {"holes": [["F.Cu", -3.62, -0.62, -2.38, 1.32], ["F.Cu", -1.62, -0.62, -0.38, 0.62]],
            "tracks": [*(t for t in SPOKES if t[4] != 0.75), ["VDD", "F.Cu", -3, 0.4, -3, 0.85, 0.3],
                       ["VDD", "F.Cu", -3, 1.05, -3, 1.45, 0.3]],
            "pads": [["C1", "1", "VDD", "F.Cu", -3, 0, 1.0, 1.0], ["C1", "3", "VDD", "F.Cu", -3, 0.95, 0.6, 0.4],
                     ["C1", "2", "GND", "F.Cu", -1, 0, 1.0, 1.0]]}


@pytest.mark.parametrize("change, pads", [({}, ("1",)), (TWO_PADS, ("1", "3"))], ids=["spokes", "two-pads"])
def test_relief_form_is_flagged_on_its_mixed_port(change, pads):
    """Ruling R8.7: C1's VDD pads reach their F.Cu plate only through spokes (their off-plate copper touches the plate,
    lies wholly within RELIEF_MAX_M of it and holds no VDD via: paths._relief, ruling R8.5's C2 detection; as a
    classifier one relief piece may hold two pads), and C1 is a mixed port (its GND vias, its VDD island):
    paths.find_reliefs marks the port (Port.relief: the relief pads) and gives one CAUTION naming the pads, the two
    FastHenry cases of that form and the 2D model's measured miss on each (paths.RELIEF_MISS). The port is otherwise
    unchanged: its nodes, its island and connection "path" stay (a classifier only, no plate-node conversion)."""
    board = _spokes_board(**change)
    spec = RailSpec("VDD", 1.0, "", [])
    cavities, ports, islands = _kept(board, spec, ["C1"])
    assert [(isl.net, isl.ports) for isl in islands] == [("VDD", ("C1",))] and ports[0].connection == "path"
    kept, notes = paths.find_reliefs(board, spec, cavities, ports, islands)
    (c1,) = kept
    assert c1.relief == pads and c1 == replace(ports[0], relief=pads)
    (note,) = notes
    words = "pad 1 reaches" if len(pads) == 1 else "pads 1, 3 reach"
    assert note.severity == CAUTION
    assert note.startswith(f"C1 (decap): its VDD {words} the VDD plate on F.Cu only through a thermal relief")
    assert "not signed off" in note
    assert "(copper within 1 mm of the plate, no VDD via): the 2D model reads that form low against FastHenry (" in note
    assert "without a FastHenry case" not in note
    for case, err in paths.RELIEF_MISS.items():
        assert f"{case} {100 * err:+.1f} %" in note
    assert set(paths.RELIEF_MISS) == {"path_mixed_rail_spokes", "path_mixed_rail_spokes_far",
                                      "path_rail_spokes_in_fill", "path_rail_spokes_far_in_fill"}
    assert all(err < 0 for err in paths.RELIEF_MISS.values())  # 2D low: the optimistic side


@pytest.mark.parametrize("change", [
    # the pad in a hole 1.1 mm wider than it all round, joined by 1.25 mm spokes: its centre 1.6 mm from the plate
    {"holes": [["F.Cu", -4.6, -1.6, -1.4, 1.6], ["F.Cu", -1.4, -0.62, -0.38, 0.62]],
     "tracks": [["VDD", "F.Cu", -3, 0.4, -3, 1.75, 0.3], ["VDD", "F.Cu", -3, -0.4, -3, -1.75, 0.3]],
     "pads": [["C1", "1", "VDD", "F.Cu", -3, 0, 1.0, 1.0], ["C1", "2", "GND", "F.Cu", -0.9, 0, 0.8, 1.0]],
     "vias": [["GND", -0.9, y, 0.2, 0.4, "F.Cu", "In1.Cu"] for y in (-0.25, 0.25)]},
], ids=["beyond-relief-max"])
def test_mixed_port_beyond_a_relief_is_not_flagged(change):
    """Ruling R8.7: a mixed port whose island-net pads reach their plate through copper that lies farther than
    RELIEF_MAX_M from the plate is no relief form: on its island as before, no Port.relief, no note."""
    board = _spokes_board(**change)
    spec = RailSpec("VDD", 1.0, "", [])
    cavities, ports, islands = _kept(board, spec, ["C1"])
    assert [(isl.net, isl.ports) for isl in islands] == [("VDD", ("C1",))] and ports[0].nodes
    kept, notes = paths.find_reliefs(board, spec, cavities, ports, islands)
    assert kept == ports and kept[0].relief == () and notes == []


def test_via_on_the_relief_copper_is_no_relief():
    """C2's detection (paths._relief, ruling R8.5): a VDD via on the pad's copper (the pad's own via into B.Cu) means
    its copper reaches more than its plate through a relief: no relief. With nothing of VDD on B.Cu the island search
    fails, the port keeps its flat mounting fallback (noted) and find_reliefs marks nothing."""
    via = [["GND", -1, y, 0.2, 0.4, "F.Cu", "In1.Cu"] for y in (-0.25, 0.25)] + [["VDD", -3, 0, 0.2, 0.4, "F.Cu",
                                                                                   "B.Cu"]]
    spec = RailSpec("VDD", 1.0, "", [])
    for board, want in ((_spokes_board(), True), (_spokes_board(vias=via), False)):
        cavities, ports, islands = _kept(board, spec, ["C1"])
        ctx = paths._Ctx(board, spec, cavities, ports)
        (pad,) = ctx.pads_off_plate(ports[0], "VDD")
        assert paths._relief(ctx, pad, "VDD") == ("F.Cu" if want else None)
        kept, notes = paths.find_reliefs(board, spec, cavities, ports, islands)
        assert [p.relief for p in kept] == [("1",) if want else ()] and len(notes) == want


def test_gnd_trace_mixed_port_is_not_flagged():
    """Ruling R8.7: a mixed port of the gnd_trace form (_mixed_board's C1, as Kria's C46 and C56: its GND pad on a
    trace to two GND vias, no GND plate on the pad's layer) is no relief: on its GND island, no Port.relief, no
    note; nor is the port with no node (C3)."""
    board = _mixed_board()
    spec = RailSpec("VDD", 1.0, "", [])
    cavities, ports, islands = _kept(board, spec, MIXED_REFS)
    assert {p.name for p in ports if p.connection == "path"} == {"C1", "C3"}
    kept, notes = paths.find_reliefs(board, spec, cavities, ports, islands)
    assert kept == ports and all(p.relief == () for p in kept) and notes == []


# ---- coincident legs (ruling R8.6 (c)) -------------------------------------------------------------------------------

# the spokes case's GND pad clearance alone: its VDD pad on the plate
SPOKE_HOLE = [["F.Cu", -1.62, -0.62, -0.38, 0.62]]


def _relief_ports(board):
    spec = RailSpec("VDD", 1.0, "", [])
    cavities, _ = find_cavities(board, "VDD", "GND", fringing=False)
    ports, _, _ = find_ports(board, spec, cavities, ["C1"])
    return spec, cavities, ports


def test_coincident_legs_are_one_leg_ending_on_all_their_columns():
    """Ruling R8.6 (c): legs of one port whose rows of l coincide (relative 1e-9) are one leg ending on all their
    columns (the pad joins them), not the flat fallback. The spokes geometry (path_mixed_rail_spokes) with its VDD pad
    on the plate (no relief hole, no spokes): C1 on its near plate F.Cu (h_v = 0), its two GND vias in its GND pad
    with no escape, so the two legs from the pad to the plate are one conductor: l = L 1 1^T, L the same part's with
    one of the vias (the leg they make)."""
    from emsolver.pdn.plane.branch import port_branches
    one = _spokes_board(holes=SPOKE_HOLE, tracks=[], vias=[["GND", -1, 0.25, 0.2, 0.4, "F.Cu", "In1.Cu"]])
    _, cav, (p1,) = _relief_ports(one)
    leg = port_branches(one, p1, "VDD", "GND", cav)
    assert not leg.fallback and leg.l.shape == (1, 1) and leg.l[0, 0] > 0
    on = _spokes_board(holes=SPOKE_HOLE, tracks=[])
    _, cav_on, (p_on,) = _relief_ports(on)
    b = port_branches(on, p_on, "VDD", "GND", cav_on)
    assert not b.fallback and not b.tied and b.note is None and b.l.shape == (2, 2)
    np.testing.assert_allclose(b.l, np.full((2, 2), leg.l[0, 0]), rtol=1e-9)
    assert b.l[0, 0] == b.l[0, 1] == b.l[1, 0] == b.l[1, 1]  # exactly one leg: its rows equal


# ---- the relief form at a pad's joint to its plate (ruling R10.2) ---------------------------------------------------

# the spokes case with its spokes in the F.Cu VDD plate's fill, as KiCad stores a thermal relief (the FastHenry cases
# path_rail_spokes_in_fill and path_rail_spokes_far_in_fill draw the four): C1's VDD pad touches its plate, so C1 is a
# vias port on its near plate (its two GND vias), with no island
IN_FILL = {"tracks": [], "fill_tracks": SPOKES}
TWO_IN_FILL = {"tracks": [], "fill_tracks": SPOKES[:2]}  # the upper and lower spokes alone
SOLID_JOINT = {"holes": SPOKE_HOLE, "tracks": []}  # the VDD pad on solid plate copper
GND_IN1 = ["GND", "In1.Cu", -10, -5, 10, 5]
RELIEF_TAIL = "the 2D model reads that form low against FastHenry ({}){}, so the rail is not signed off on it"
NO_CASE = "; a part with no via is flagged by the same rules, without a FastHenry case of its own"


def _flagged(board, spec, refs):
    """(ports as kept, find_reliefs' ports, its notes)."""
    cavities, ports, islands = _kept(board, spec, refs)
    return (ports, *paths.find_reliefs(board, spec, cavities, ports, islands))


@pytest.mark.parametrize("change, ring", [(IN_FILL, 29), (TWO_IN_FILL, 14)], ids=["four-spokes", "two-spokes"])
def test_relief_in_the_fill_is_flagged_on_a_vias_port(change, ring):
    """Ruling R10.2: with the spokes in the plate's fill C1's VDD pad lies on its plate (a vias port: no island, so
    the island rule never sees it), but its joint to the plate is a relief: the plate covers `ring` % of a
    RELIEF_RING_M ring just outside the pad (the spokes' share of its edge), under RELIEF_COVER_MAX of the 88 % it
    covers RELIEF_MAX_M out. find_reliefs marks the port and gives the relief CAUTION with that reason; C1 has via
    nodes, so no "without a FastHenry case" clause (path_rail_spokes_in_fill is its case)."""
    board = _spokes_board(**change)
    spec = RailSpec("VDD", 1.0, "", [])
    ports, kept, notes = _flagged(board, spec, ["C1"])
    (c1,) = ports
    assert c1.connection == "vias" and [n.net for n in c1.nodes] == ["GND", "GND"]
    assert paths.RELIEF_RING_M == 0.05e-3 and paths.RELIEF_COVER_MAX == 0.5
    assert kept == [replace(c1, relief=("1",))]
    assert notes == [f"C1 (decap): its VDD pad 1 reaches the VDD plate on F.Cu only through a thermal relief (the "
                     f"plate covers {ring} % of a 0.05 mm ring round the pad, 88 % 1 mm out): "
                     + RELIEF_TAIL.format(paths.relief_miss(), "")]
    assert notes[0].severity == CAUTION


@pytest.mark.parametrize("change", [
    SOLID_JOINT,
    {**SOLID_JOINT, "zones": [["VDD", "F.Cu", -3, -5, 10, 5], GND_IN1]},  # the plate's edge through the pad's middle
    {**SOLID_JOINT, "zones": [["VDD", "F.Cu", -2.7, -5, 10, 5], GND_IN1]},  # a fifth of the pad on the plate
    {**SOLID_JOINT, "zones": [["VDD", "F.Cu", -3.2, -0.3, 10, 5], GND_IN1]},  # the plate's corner inside the pad
], ids=["solid", "edge-half", "edge-fifth", "corner"])
def test_solid_joint_or_pad_at_a_pour_edge_is_no_relief(change):
    """Ruling R10.2: a pad on solid plate copper, or at a pour's edge (the plate's edge or corner through the pad, as
    Kria's C245, R156, C122, C123 and C31 sit: the plate covers 0.22 to 0.64 of the ring round them, at least what it
    covers farther out), is on its plate with a solid joint: find_reliefs marks nothing."""
    board = _spokes_board(**change)
    spec = RailSpec("VDD", 1.0, "", [])
    cavities, ports, islands = _kept(board, spec, ["C1"])
    assert [p.connection for p in ports] == ["vias"] and islands == []
    ctx = paths._Ctx(board, spec, cavities, ports)
    pad = next(p for p in board.pads if p.number == "1")
    assert paths._plate_at(ctx, pad, "VDD", "F.Cu") and paths._joint(ctx, pad, "VDD", "F.Cu") is None
    assert paths.find_reliefs(board, spec, cavities, ports, islands) == (ports, [])


THERMAL = ZoneConnect("thermal", 0.5e-3, 0.5e-3)
SOLID = ZoneConnect("solid", 0.5e-3, 0.5e-3)
NO_PADS = ZoneConnect("none")
BY_FILE = "the board file's pad connection"


def _with_connect(board, connects, pad=""):
    """`board` with its F.Cu VDD plate drawn by one zone per entry of `connects` (each outline the plate's rectangle,
    with that pad connection: Zone.connects as a KiCad board gives it) and C1's VDD pad's own override `pad`."""
    ring = [(-10 * MM, -5 * MM), (10 * MM, -5 * MM), (10 * MM, 5 * MM), (-10 * MM, 5 * MM)]
    zones = [replace(z, outlines=[[ring]] * len(connects), connects=list(connects))
             if (z.net, z.layer) == ("VDD", "F.Cu") else z for z in board.zones]
    pads = [replace(p, zone_connect=pad) if (p.ref, p.number) == ("C1", "1") else p for p in board.pads]
    return replace(board, zones=zones, pads=pads)


@pytest.mark.parametrize("connects, pad, why", [
    ([THERMAL], "", f"{BY_FILE}: 0.5 mm gap, 0.5 mm spokes"),
    ([THERMAL, NO_PADS], "", f"{BY_FILE}: 0.5 mm gap, 0.5 mm spokes"),  # a zone that does not join the pad: no say
    ([ZoneConnect("solid")], "thermal", BY_FILE),  # the pad's override wins; that zone gives no gap or spokes
    ([SOLID], "", None),
    ([THERMAL, SOLID], "", None),  # a zone joining the pad solidly makes the joint solid
    ([THERMAL], "solid", None),
    ([ZoneConnect("thermal_tht", 0.5e-3, 0.5e-3)], "", None),  # reliefs for plated holes alone: C1's pad is SMD
    ([NO_PADS], "", None),
], ids=["thermal", "thermal-and-none", "pad-thermal", "solid", "thermal-and-solid", "pad-solid", "tht-only", "none"])
def test_board_files_pad_connection_flags_a_relief(connects, pad, why):
    """Ruling R10.2: on a KiCad board the file says how each zone joins each pad (model.ZoneConnect.for_pad: the pad's
    override first). With C1's VDD pad on solid copper (the copper check sees no relief), the joint is a relief
    exactly where every zone of the plate's net and layer over the pad that joins it at all joins it by a thermal
    relief; the note gives the zones' relief gap and spokes where the file has them."""
    board = _with_connect(_spokes_board(**SOLID_JOINT), connects, pad)
    spec = RailSpec("VDD", 1.0, "", [])
    ports, kept, notes = _flagged(board, spec, ["C1"])
    if why is None:
        assert kept == ports and notes == []
        return
    assert kept == [replace(ports[0], relief=("1",))]
    assert notes == [f"C1 (decap): its VDD pad 1 reaches the VDD plate on F.Cu only through a thermal relief ({why}): "
                     + RELIEF_TAIL.format(paths.relief_miss(), "")]


def test_relief_of_a_pad_node_is_flagged():
    """Ruling R10.2, rule A: R1 (a link: no via, no GND pad) enters the plate at its VDD pad (connection "on_plate",
    node PR1.1), and that pad's joint is the spokes in the fill: R1 is marked and its note says a part with no via
    has no FastHenry case of its own. The same part with its pad on solid copper is not."""
    spec = RailSpec("VDD", 1.0, "R1", [])
    link = {"vias": [],
            "pads": [["R1", "1", "VDD", "F.Cu", -3, 0, 1.0, 1.0], ["R1", "2", "VIN", "F.Cu", -1, 0, 1.0, 1.0]]}
    ports, kept, notes = _flagged(_spokes_board(**IN_FILL, **link), spec, [])
    (r1,) = ports
    assert (r1.kind, r1.connection, [n.key for n in r1.nodes]) == ("vrm", "on_plate", ["PR1.1"])
    assert kept == [replace(r1, relief=("1",))]
    assert notes == ["R1 (vrm): its VDD pad 1 reaches the VDD plate on F.Cu only through a thermal relief (the plate "
                     "covers 29 % of a 0.05 mm ring round the pad, 88 % 1 mm out): "
                     + RELIEF_TAIL.format(paths.relief_miss(), NO_CASE)]
    ports, kept, notes = _flagged(_spokes_board(**SOLID_JOINT, **link), spec, [])
    assert ports[0].connection == "on_plate" and kept == ports and notes == []


# path_both_nets (tools/fasthenry/make_cases.py) with C1's VDD pad on the plate through four spokes in its fill: its
# GND pad on a F.Cu GND pour island fed by two vias into In1, so C1 is a port with no node on a GND island
BOTH_SPOKES = [["VDD", "F.Cu", -6, y0, -6, y1, 0.3] for y0, y1 in ((0.4, 0.75), (-0.4, -0.75))]
BOTH_SPOKES += [["VDD", "F.Cu", x0, 0, x1, 0, 0.3] for x0, x1 in ((-6.4, -6.75), (-5.6, -5.25))]
BOTH_IN_FILL = {"zones": [["VDD", "F.Cu", -6.9, -5, 10, 5], ["GND", "F.Cu", -10, -2, -7.1, 2],
                          ["GND", "In1.Cu", -12, -5, 10, 5]],
                "holes": [["F.Cu", -6.57, -0.595, -5.43, 0.595]], "tracks": [], "fill_tracks": BOTH_SPOKES,
                "pads": [["C1", "1", "VDD", "F.Cu", -6, 0, 0.9, 0.95], ["C1", "2", "GND", "F.Cu", -7.55, 0, 0.9, 0.95]],
                "vias": [["GND", -9.5, y, 0.3, 0.6, "F.Cu", "In1.Cu"] for y in (-1, 1)]}


def test_relief_of_an_island_ports_plate_pad_is_flagged():
    """Ruling R10.2: C1 has no via node; its GND pad is on a GND island, its VDD pad on the VDD plate (no search on
    VDD: plate copper) through a relief in the fill. That pad's joint flags C1 (no via node: the "without a
    FastHenry case" clause); the same port with its VDD pad on solid copper is not flagged."""
    spec = RailSpec("VDD", 1.0, "", [])
    ports, kept, notes = _flagged(_spokes_board(**BOTH_IN_FILL), spec, ["C1"])
    (c1,) = ports
    assert c1.connection == "path" and c1.nodes == ()
    assert kept == [replace(c1, relief=("1",))]
    assert notes == ["C1 (decap): its VDD pad 1 reaches the VDD plate on F.Cu only through a thermal relief (the plate "
                     "covers 31 % of a 0.05 mm ring round the pad, 68 % 1 mm out): "
                     + RELIEF_TAIL.format(paths.relief_miss(), NO_CASE)]
    ports, kept, notes = _flagged(_spokes_board(**{**BOTH_IN_FILL, "holes": [], "fill_tracks": []}), spec, ["C1"])
    assert ports[0].connection == "path" and kept == ports and notes == []


# ---- the plate-pad form (a part with no body strip whose pad lies on its plate) ----------------------------------

# the plate-pad decks' copper (tools/fasthenry/make_cases.py PATH_PLATE_PAD, at pitch 2: path_plate_pad_p2) on the
# spokes board's F.Cu VDD plate over the In1 GND plate: a pad at (x, y) 1 x 1 mm, a pad of another net than the F.Cu
# plate's in a 0.12 mm clearance of it, a via of drill 0.2 and pad 0.4 mm
def _pin(ref, num, net, x, y):
    return [ref, num, net, "F.Cu", x, y, 1.0, 1.0]


def _clear(x, y):
    return ["F.Cu", x - 0.62, y - 0.62, x + 0.62, y + 0.62]


def _via(net, x, y, a="F.Cu", b="In1.Cu"):
    return [net, x, y, 0.2, 0.4, a, b]


# U1, a part with more than two pads: its VDD pin 1 in the F.Cu VDD plate (no hole, no via), its GND pins 2 and 3 each
# in a clearance of the plate with a GND via into In1 (the return enters the planes there); a VDD via goes on through
# an antipad of the In1 GND plate
U1_PINS = [_pin("U1", "1", "VDD", -3, 0), _pin("U1", "2", "GND", -1, 0), _pin("U1", "3", "GND", -1, 1.5)]
U1_HOLES = [_clear(-1, 0), _clear(-1, 1.5)]
U1_VIAS = [_via("GND", -1, 0), _via("GND", -1, 1.5)]
PINS_SPEC = RailSpec("VDD", 1.0, "", [("U1", 1.0)])
PLATE_TAIL = ("and the part has no body strip: the 2D model leaves out the plate copper from such a pad to where the "
              "return current enters the planes and reads that form low against FastHenry, with or without a via in "
              "the pad ({}), so the rail is not signed off on it")


def _antipad(x, y):
    return ["In1.Cu", x - 0.4, y - 0.4, x + 0.4, y + 0.4]


def _pins_board(pins=U1_PINS, holes=(), vias=(), **change):
    """The spokes board with no spokes and its pads `pins`, U1's GND clearances and vias first."""
    return _spokes_board(tracks=[], pads=pins, holes=[*U1_HOLES, *holes], vias=[*U1_VIAS, *vias], **change)


def _plate_flagged(board, spec, refs=()):
    """(ports as find_reliefs returns them from the kept ports, find_plate_pads' ports, its notes): the plane run's
    order (plane/run.py _paths)."""
    cavities, ports, islands = _kept(board, spec, refs)
    ports, _ = paths.find_reliefs(board, spec, cavities, ports, islands)
    return (ports, *paths.find_plate_pads(board, spec, cavities, ports))


def test_plate_pad_multi_pin_rail_pin_on_plate_flagged():
    """The plate-pad form: U1 (three pads, so no body strip: branch.is_two_pad, branch._body_h) has its VDD pin 1
    lying in the F.Cu VDD plate and its GND pins' vias into In1, where the return enters the
    planes. find_plate_pads marks the port (Port.plate_pads: the pad) and gives one CAUTION naming the pad, that the
    part has no body strip, the form's FastHenry cases and the 2D model's miss on each (paths.PLATE_PAD_MISS). The
    port is otherwise unchanged (a classifier only), and it is no relief (its pin sits on solid plate copper)."""
    board = _pins_board()
    ports, kept, notes = _plate_flagged(board, PINS_SPEC)
    (u1,) = ports
    assert (u1.kind, u1.connection, [n.net for n in u1.nodes], u1.relief) == ("load", "vias", ["GND", "GND"], ())
    assert kept == [replace(u1, plate_pads=("1",))]
    assert notes == ["U1 (load): its VDD pad 1 lies on the VDD plate on F.Cu "
                     + PLATE_TAIL.format(paths.plate_pad_miss())]
    (note,) = notes
    assert note.severity == CAUTION and "no body strip" in note
    for case, err in paths.PLATE_PAD_MISS.items():
        assert f"{case} {100 * err:+.1f} %" in note
    assert all(err < 0 for err in paths.PLATE_PAD_MISS.values())  # 2D low: the optimistic side


@pytest.mark.parametrize("third, flagged", [(None, False), (_pin("C1", "3", "SW", -3, 1.5), True)],
                         ids=["two-pad", "third-pad-on-sw"])
def test_plate_pad_two_pad_part_not_flagged(third, flagged):
    """The same copper as a two-pad decap (C1 of path_plate_pad_p2: its VDD pad on the plate with no via, its GND
    pad's two vias into In1) is never flagged: such a part carries its body strip in every run (branch._body_h: more
    than the form's miss, validated.path_l_with_body). The rule is _body_h's own (branch.is_two_pad, every pad of the
    part): with a third pad, on SW, C1 has no body strip and is flagged."""
    from emsolver.pdn.plane.branch import is_two_pad, port_branches
    pads = [_pin("C1", "1", "VDD", -3, 0), _pin("C1", "2", "GND", -1, 0), *([third] if third else [])]
    board = _spokes_board(tracks=[], pads=pads, holes=[_clear(-1, 0), *([_clear(-3, 1.5)] if third else [])],
                          vias=[_via("GND", -1, y) for y in (-0.25, 0.25)])
    spec = RailSpec("VDD", 1.0, "", [])
    ports, kept, notes = _plate_flagged(board, spec, ["C1"])
    (c1,) = ports
    cavities, _ = find_cavities(board, "VDD", "GND", fringing=False)
    assert is_two_pad([p for p in board.pads if p.ref == "C1"], "VDD", "GND") == (not flagged)
    assert (port_branches(board, c1, "VDD", "GND", cavities).body_h > 0) == (not flagged)
    if not flagged:
        assert kept == ports and notes == []
        return
    assert kept == [replace(c1, plate_pads=("1",))]
    assert notes == ["C1 (decap): its VDD pad 1 lies on the VDD plate on F.Cu "
                     + PLATE_TAIL.format(paths.plate_pad_miss())]


@pytest.mark.parametrize("third", [None, _pin("R1", "3", "VDD", -3, 1.5)], ids=["link", "three-pads"])
def test_plate_pad_link_not_flagged(third):
    """Review Focus 1: a part with pads on the rail alone (a 0R link, rule A: Kria's R161, R162, R156) has no pad on
    the reference net, so its return enters the planes under its pad: R1 (its VDD pad on the F.Cu VDD plate, no via,
    its other pad on SW) is not flagged, nor is the same link with a second VDD pad on the plate."""
    spec = RailSpec("VDD", 1.0, "R1", [])
    pins = [_pin("R1", "1", "VDD", -3, 0), _pin("R1", "2", "SW", -1, 0), *([third] if third else [])]
    ports, kept, notes = _plate_flagged(_spokes_board(tracks=[], pads=pins, holes=[_clear(-1, 0)], vias=[]), spec)
    (r1,) = ports
    assert (r1.kind, r1.connection) == ("vrm", "on_plate")
    assert kept == ports and notes == []


def _deep(x0=-10.0):
    """The spokes board's zones with a VDD plate on In2 too (x0..10): a second cavity, In1/In2."""
    return {"zones": [["VDD", "F.Cu", -10, -5, 10, 5], ["GND", "In1.Cu", -10, -5, 10, 5],
                      ["VDD", "In2.Cu", x0, -5, 10, 5]]}


_THT = {"drill": 0.3 * MM, "layers": ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")}


@pytest.mark.parametrize("vias, holes, pin, change", [
    ([_via("VDD", -3, 0, "F.Cu", "B.Cu")], [_antipad(-3, 0)], {}, {}),  # no other VDD plate: a dead end
    ([], [_antipad(-3, 0)], _THT, {}),  # the pin's own plated hole, a dead end too
    ([_via("VDD", -3, 0, "F.Cu", "In2.Cu")], [_antipad(-3, 0)], {}, _deep()),  # into a deeper VDD plate over it
    ([_via("VDD", -3, 0, "F.Cu", "In2.Cu")], [_antipad(-3, 0)], {}, _deep(0.0)),  # that plate not there
    ([_via("VDD", -3, 0.8, "F.Cu", "In2.Cu")], [_antipad(-3, 0.8)], {}, _deep()),  # beside the pin
    ([_via("VDD", -3, 0, "In2.Cu", "B.Cu")], [], {}, _deep()),  # under the pin, not reaching F.Cu
    # a 0.5 mm pin inside its own via's 0.8 mm antipad of the facing GND plate
    ([_via("VDD", -3, 0, "F.Cu", "In2.Cu")], [_antipad(-3, 0)], {"size": (0.5 * MM, 0.5 * MM)}, _deep()),
    # a through-hole pin, 1.7 mm pad and 1.0 mm drill, in a 2.1 mm antipad of the facing GND plate
    ([], [["In1.Cu", -4.05, -1.05, -1.95, 1.05]], {**_THT, "size": (1.7 * MM, 1.7 * MM), "drill": 1.0 * MM}, {}),
], ids=["via-in-pad", "plated-hole", "via-into-deeper-plate", "deeper-plate-elsewhere",
        "via-beside-pad", "via-below-its-layer", "pad-inside-its-antipad", "through-hole-in-wide-antipad"])
def test_plate_pad_pin_is_flagged_whatever_its_via(vias, holes, pin, change):
    """A pin of a multi-pin part lying on its plate is flagged whatever its vias or plated hole: a dead end, a via
    into a deeper plate of its net that covers it (a second cavity of that net: path_plate_pad_p4_via_in2 reads as
    low with one), a via beside the pin or one that does not pass its layer. No measured via clears the form. Nor does
    a pin smaller than the antipad the facing plate cuts round its own via or barrel: that antipad is no hole of the
    pin's plate."""
    board = _pins_board(holes=holes, vias=vias, **change)
    board = replace(board, pads=[replace(p, **pin) if p.number == "1" else p for p in board.pads])
    ports, kept, notes = _plate_flagged(board, PINS_SPEC)
    (u1,) = ports
    assert u1.kind == "load" and u1.nodes
    assert kept == [replace(u1, plate_pads=("1",))]
    assert notes == ["U1 (load): its VDD pad 1 lies on the VDD plate on F.Cu "
                     + PLATE_TAIL.format(paths.plate_pad_miss())]


def test_plate_pad_mixed_pins_flagged():
    """Review Focus 3, as it now stands: every rail pin of a multi-pin part lying on its plate is named, with a via or
    without. Pin 4's via goes into the In2 VDD plate and it is named with pins 1 and 5, which have none: a via does not
    clear the form."""
    pins = [*U1_PINS, _pin("U1", "4", "VDD", -3, 1.5), _pin("U1", "5", "VDD", -3, -1.5)]
    board = _pins_board(pins, holes=[_antipad(-3, 1.5)], vias=[_via("VDD", -3, 1.5, "F.Cu", "In2.Cu")], **_deep())
    ports, kept, notes = _plate_flagged(board, PINS_SPEC)
    (u1,) = ports
    assert kept == [replace(u1, plate_pads=("1", "4", "5"))]
    assert notes == ["U1 (load): its VDD pads 1, 4, 5 lie on the VDD plate on F.Cu "
                     + PLATE_TAIL.format(paths.plate_pad_miss())]


@pytest.mark.parametrize("other", [False, True], ids=["relief-pad-alone", "and-a-pad-on-solid-copper"])
def test_plate_pad_relief_pad_named_once(other):
    """Review Focus 4: a pad already in the relief form (U1's VDD pin 1 in a thermal relief stored in the plate's
    fill: it touches its plate) is named once, by the relief CAUTION alone: no plate-pad note
    for it. Another VDD pin of U1 on solid plate copper is the plate-pad form's, named by its note alone."""
    pins = [*U1_PINS, *([_pin("U1", "4", "VDD", -3, 2.0)] if other else [])]
    board = _pins_board(pins, holes=[["F.Cu", -3.62, -0.62, -2.38, 0.62]], fill_tracks=SPOKES)
    ports, kept, notes = _plate_flagged(board, PINS_SPEC)
    (u1,) = ports
    assert u1.relief == ("1",)
    if not other:
        assert kept == ports and notes == []
        return
    assert kept == [replace(u1, plate_pads=("4",))]
    assert notes == ["U1 (load): its VDD pad 4 lies on the VDD plate on F.Cu "
                     + PLATE_TAIL.format(paths.plate_pad_miss())]


def test_plate_pad_ref_pin_on_ref_plate_flagged():
    """Review Focus 5: a reference-net pin of a multi-pin part lying on a reference plate on its mounting layer is
    flagged like a rail pin. The F.Cu GND plate over the In1 VDD plate: U1's GND pin 1 lies in
    the GND plate, its VDD pins 2 and 3 each in a clearance of it with a VDD via into In1."""
    pins = [_pin("U1", "1", "GND", -3, 0), _pin("U1", "2", "VDD", -1, 0), _pin("U1", "3", "VDD", -1, 1.5)]
    board = _spokes_board(zones=[["GND", "F.Cu", -10, -5, 10, 5], ["VDD", "In1.Cu", -10, -5, 10, 5]], tracks=[],
                          pads=pins, holes=U1_HOLES, vias=[_via("VDD", -1, 0), _via("VDD", -1, 1.5)])
    ports, kept, notes = _plate_flagged(board, PINS_SPEC)
    (u1,) = ports
    assert u1.kind == "load" and [n.net for n in u1.nodes] == ["VDD", "VDD"]
    assert kept == [replace(u1, plate_pads=("1",))]
    assert notes == ["U1 (load): its GND pad 1 lies on the GND plate on F.Cu "
                     + PLATE_TAIL.format(paths.plate_pad_miss())]


def test_plate_pad_one_clause_per_net():
    """A port with pads of both nets in the form gets one CAUTION, one clause per net (spec.net first) joined with
    "and", as the relief form's: F.Cu holds a VDD plate (x < 0, over In1 GND) and a GND plate (x > 0.2 mm, over In1
    VDD); U1's VDD pin 1 lies on the first, its GND pin 2 on the second, and its GND pin
    3 (in a clearance of the VDD plate) has a GND via into In1."""
    zones = [["VDD", "F.Cu", -10, -5, 0, 5], ["GND", "F.Cu", 0.2, -5, 10, 5], ["GND", "In1.Cu", -10, -5, 0, 5],
             ["VDD", "In1.Cu", 0.2, -5, 10, 5]]
    pins = [_pin("U1", "1", "VDD", -3, 0), _pin("U1", "2", "GND", 3, 0), _pin("U1", "3", "GND", -1, 0)]
    board = _spokes_board(zones=zones, tracks=[], pads=pins, holes=[_clear(-1, 0)], vias=[_via("GND", -1, 0)])
    ports, kept, notes = _plate_flagged(board, PINS_SPEC)
    (u1,) = ports
    assert kept == [replace(u1, plate_pads=("1", "2"))]
    assert notes == ["U1 (load): its VDD pad 1 lies on the VDD plate on F.Cu and its GND pad 2 "
                     "lies on the GND plate on F.Cu "
                     + PLATE_TAIL.format(paths.plate_pad_miss())]


# ---- a mixed port's branch: the checks of every computed branch --------------------------------------------------

@pytest.mark.parametrize("bad, why", [
    (np.full((2, 2), np.nan), "not finite"),
    (np.array([[1.0, 2.0], [0.5, 4.0]]) * 1e-10, "not symmetric"),
    (np.array([[1.0, 2.0], [2.0, 4.0]]) * 1e-10, "singular"),
], ids=["not-finite", "not-symmetric", "singular"])
def test_mixed_port_branch_is_checked_as_every_branch(monkeypatch, bad, why):
    """The branch of a mixed port (its own net's vias alone, branch._own_side) goes through the checks of every
    computed branch (branch._checked): an l that is not finite, not symmetric, or singular once its coincident legs
    are one is the flat fallback (MOUNTING_L, tied) with its CAUTION naming the port and the reason, never a matrix
    passed on unchecked. The spokes case's C1 (its two GND vias in its GND pad on its near plate: h_v = 0, so _block
    is called once, with no common loop)."""
    from emsolver.pdn.decap_detect import MOUNTING_L
    from emsolver.pdn.plane import branch
    board = _spokes_board()
    cavities, ports, _ = _kept(board, RailSpec("VDD", 1.0, "", []), ["C1"])
    assert ports[0].connection == "path" and len(ports[0].nodes) == 2
    monkeypatch.setattr(branch, "_block", lambda *_a, **_k: bad.copy())
    b = branch.port_branches(board, ports[0], "VDD", "GND", cavities)
    assert b.fallback and b.tied and b.l.shape == (1, 1) and b.l[0, 0] == MOUNTING_L
    assert b.note.startswith("C1 (decap): branch to the planes not computed") and why in b.note
    assert b.note.severity == CAUTION


def test_mixed_port_coincident_legs_are_one_leg(monkeypatch):
    """A mixed port's legs whose rows of l coincide to TIE_RTOL are one leg (branch._one_leg, ruling R8.6 (c)), as on
    every computed branch: their rows and columns set to the group's mean, so the rows are equal. The spokes case's
    C1 as drawn (two GND vias in its GND pad on its near plate, no escape) has two equal rows and no fallback; rows
    apart by 1e-11 of l's scale are made one leg."""
    from emsolver.pdn.plane import branch
    board = _spokes_board()
    cavities, ports, _ = _kept(board, RailSpec("VDD", 1.0, "", []), ["C1"])
    drawn = branch.port_branches(board, ports[0], "VDD", "GND", cavities)
    assert not drawn.fallback and drawn.l.shape == (2, 2) and drawn.l[0, 0] > 0
    assert drawn.l[0, 0] == drawn.l[0, 1] == drawn.l[1, 0] == drawn.l[1, 1]
    near = 1e-10 * np.array([[1.0, 1.0 + 1e-11], [1.0 + 1e-11, 1.0 + 2e-11]])
    monkeypatch.setattr(branch, "_block", lambda *_a, **_k: near.copy())
    b = branch.port_branches(board, ports[0], "VDD", "GND", cavities)
    assert not b.fallback and not b.tied and b.note is None and not b.l.flags.writeable
    assert b.l[0, 0] == b.l[0, 1] == b.l[1, 0] == b.l[1, 1] == pytest.approx(1e-10, rel=1e-9)


# ---- a mixed port's branch of no inductance -----------------------------------------------------------------------

def _third_pad_mixed_c1():
    """_mixed_board with a third pad on C1 (no two-pad part: no body strip), C1 mixed: its one VDD via at its VDD
    pad's centre, F.Cu to its plate, its near plate In1 (h_v > 0), so its one leg is its via segment less the common
    loop of that segment."""
    board = _mixed_board()
    third = Pad("C1", "3", "SW", ("F.Cu",), "rect", (-6 * MM, 1.5 * MM), (0.4 * MM, 0.4 * MM), 0.0)
    board = replace(board, pads=[*board.pads, third])
    spec = RailSpec("VDD", 1.0, "", [])
    cavities, _ = find_cavities(board, "VDD", "GND")
    (c1,), _, _ = find_ports(board, spec, cavities, ["C1"])
    assert len(c1.nodes) == 1
    return board, cavities, replace(c1, connection="path")


@pytest.mark.parametrize("nudge", [0.0, 8e-16], ids=["as-computed", "rounds-negative"])
def test_mixed_one_leg_less_its_common_loop_is_zero(monkeypatch, nudge):
    """A one-leg block at h_v > 0 with no series term is 0: its via segment less the same segment's common loop. A
    difference that rounds to a tiny negative (here the common loop nudged up by 8e-16 of itself) is that 0, not a
    fallback (branch._own_side, ZERO_RTOL)."""
    from emsolver.pdn.plane import branch
    board, cavities, c1 = _third_pad_mixed_c1()
    common = branch._common_loop
    monkeypatch.setattr(branch, "_common_loop", lambda *a: common(*a) * (1.0 + nudge))
    b = branch.port_branches(board, c1, "VDD", "GND", cavities)
    assert not b.fallback and not b.tied and b.note is None and b.body_h == 0.0
    assert b.l.shape == (1, 1) and b.l[0, 0] == 0.0 and not b.l.flags.writeable


def test_mixed_one_leg_well_below_zero_falls_back(monkeypatch):
    """Only rounding is clamped: a one-leg block negative by 1e-9 of its common loop is no inductance."""
    from emsolver.pdn.plane import branch
    board, cavities, c1 = _third_pad_mixed_c1()
    common = branch._common_loop
    monkeypatch.setattr(branch, "_common_loop", lambda *a: common(*a) * (1.0 + 1e-9))
    b = branch.port_branches(board, c1, "VDD", "GND", cavities)
    assert b.fallback and b.tied and "singular" in b.note


def test_mixed_all_zero_block_of_two_legs_is_a_zero_branch(monkeypatch):
    """A block of two legs that is all zero is a zero branch, as a pad on a plate is; one with any entry is checked."""
    from emsolver.pdn.plane import branch
    board = _spokes_board()
    cavities, ports, _ = _kept(board, RailSpec("VDD", 1.0, "", []), ["C1"])
    monkeypatch.setattr(branch, "_block", lambda *_a, **_k: np.zeros((2, 2)))
    b = branch.port_branches(board, ports[0], "VDD", "GND", cavities)
    assert not b.fallback and not b.tied and b.note is None
    np.testing.assert_array_equal(b.l, np.zeros((2, 2)))


# ---- the relief form on a port with no node (ruling R8.11) ------------------------------------------------------

# the spokes case with C1's GND vias moved off its pad: its GND pad runs a 0.25 mm GND trace in a clearance channel
# of the F.Cu plate through R2's GND pad (the mounting search stops at a pad) to two GND vias into In1, so C1 has no
# node; its VDD pad stays in its thermal relief (four spokes)
NODELESS = {"holes": [["F.Cu", -3.62, -0.62, -2.38, 0.62], ["F.Cu", -1.62, -0.62, 5.0, 0.62],
                      ["F.Cu", 1.2, 0.62, 2.1, 1.9]],
            "tracks": [*SPOKES, ["GND", "F.Cu", -1, 0, 1.35, 0, 0.25], ["GND", "F.Cu", 1.95, 0, 4.5, 0, 0.25]],
            "pads": [["C1", "1", "VDD", "F.Cu", -3, 0, 1.0, 1.0], ["C1", "2", "GND", "F.Cu", -1, 0, 1.0, 1.0],
                     ["R2", "1", "GND", "F.Cu", 1.65, 0, 0.6, 0.6], ["R2", "2", "SW", "F.Cu", 1.65, 1.3, 0.6, 0.6]],
            "vias": [["GND", 4.5, y, 0.2, 0.4, "F.Cu", "In1.Cu"] for y in (-0.25, 0.25)]}


def test_relief_form_on_a_port_with_no_node_holds_the_rail(monkeypatch, demo_dc, demo_pdn):
    """Ruling R8.11: the relief rule covers every port with a relief island, not only a mixed one. C1 of NODELESS
    has no node and reaches the planes through two islands, its VDD pad's thermal relief and its GND trace: the plane
    run's _paths flags it (paths.find_reliefs: Port.relief, one CAUTION naming the pad, the FastHenry cases and the
    miss), its row carries "relief", and a rail that would otherwise pass is NOT SIGNED OFF (report.verdict)."""
    from emsolver.pdn.plane import run as pr
    from emsolver.report import verdict
    monkeypatch.setattr(pr, "start", lambda fn: None)  # no path gate beside the build
    board = _spokes_board(**NODELESS)
    spec = RailSpec("VDD", 1.0, "", [])
    cavities, _ = find_cavities(board, "VDD", "GND")
    ports, stitches, port_notes = find_ports(board, spec, cavities, ["C1"])
    assert [(p.name, p.nodes) for p in ports] == [("C1", ())]
    kept, islands, _, _, notes = pr._paths(board, spec, cavities, ports, stitches, port_notes)
    assert sorted((isl.net, isl.ports) for isl in islands) == [("GND", ("C1",)), ("VDD", ("C1",))]
    (c1,) = kept
    assert c1.connection == "path" and not c1.nodes and c1.relief == ("1",)
    (note,) = [n for n in notes if "thermal relief" in n]
    assert note.severity == CAUTION and note.endswith("so the rail is not signed off on it")
    assert note.startswith("C1 (decap): its VDD pad 1 reaches the VDD plate on F.Cu only through a thermal relief")
    assert paths.relief_miss() in note
    assert "low against FastHenry (" in note and NO_CASE in note
    (row,) = pr._port_rows(kept, islands, {})
    assert row["relief"] == ["1"] and row["connection"] == "path"
    dc = replace(demo_dc, passed=True)
    pdn = replace(demo_pdn, markers={**demo_pdn.markers, "M1": None}, unconfirmed=[], ports=[row])
    word, why = verdict([], dc, pdn, "validated", class_confirmed=True)
    assert word == "NOT SIGNED OFF" and why.startswith("Checks pass, but C1 reaches its plate through a thermal relief")
    plain = {k: v for k, v in row.items() if k != "relief"}
    assert verdict([], dc, replace(pdn, ports=[plain]), "validated", class_confirmed=True)[0] == "PASS"


def test_run_keeps_a_mixed_port_whose_island_search_failed(monkeypatch):
    """The plane run's _paths never drops a mixed port (via nodes; module docstring of plane/run.py, step 2): on
    _mixed_board, C4's GND stub meets no plate, so C4 has no island and stays a vias port with its flat mounting
    fallback (the addendum's "When it fails"), find_islands' note saying so and its branch's CAUTION naming the flat
    default; C1 and C3 are kept on their islands, C2 as it was."""
    from emsolver.pdn.plane import run as pr
    from emsolver.pdn.plane.branch import port_branches
    monkeypatch.setattr(pr, "start", lambda fn: None)  # no path gate beside the build
    board, cavities, ports, stitches = _mixed_ports()
    spec = RailSpec("VDD", 1.0, "", [])
    _, _, port_notes = find_ports(board, spec, cavities, list(MIXED_REFS))
    kept, islands, _, _, notes = pr._paths(board, spec, cavities, ports, stitches, port_notes)
    by = {p.name: p for p in kept}
    assert list(by) == list(MIXED_REFS)
    assert by["C4"].nodes and by["C4"].connection == "vias" and not any("C4" in isl.ports for isl in islands)
    assert by["C1"].connection == by["C3"].connection == "path" and by["C2"].connection == "vias"
    (c4,) = [n for n in notes if n.startswith("C4")]
    assert "its GND copper outside the plates" in c4 and c4.endswith("its flat mounting branch kept")
    b = port_branches(board, by["C4"], "VDD", "GND", cavities)
    assert b.fallback and b.note.startswith("C4 (decap): branch to the planes not computed (not locally connected")
    assert b.note.endswith("flat default 300 pH used") and b.note.severity == CAUTION
