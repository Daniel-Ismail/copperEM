"""Validation of the copper-path ports (copper-path plan Task 5; spec "Validation", rulings R2.5, R3.8-R3.15, R3b.7,
R4.1, R4.4): path islands, bridges and pads on plates against FastHenry, closed-form R, and a regulator fed through a
trace end to end.

FastHenry. The references are FastHenry 3.0.1 solves at 100 MHz of the whole chain (tools/fasthenry/make_cases.py
PATH_CASES, recorded in engine/src/emsolver/pdn/mount_l_cases.json "path_cases"): the plates, the path copper, its
vias and the part's pads drawn as copper, the loop closed across the cavity by a short at one point of the plates (case
5's far closure, R20.5). The 2D side is validated.path_l on validated.path_board, the same copper as a board: the plane
model's own chain (find_cavities, find_ports, find_islands, find_bridges, build_system, near_correction,
z_vias_direct, z_board), the short a zero-impedance via node of its barrel's radius, at h = 0.5 mm (H_FASTHENRY); the
compared quantity is the loop L at the part's pads, Im Z / w (both pads' loops and their transfer term for the two
decaps on one trace). Every case within 15 %, the mean |error| within 8 % (test_path_l_against_fasthenry; a table is
printed). path_bridge_two_nets is informational and one-sided (R3b.7 (c): the plane model sums the two crossings in
series, high by design): the model at least 0.95 x FastHenry, its ratio printed, not in the mean.

R. The strips' and the L-shaped trace's island R (PathIsland.port_r_ohm: the island's DC network, entries shorted)
against rho l / (w t) within 2 %, the L counting its corner square as 0.56 squares and adding the via's barrel (the DC
solver's via_segment_conductance); the pour fed at one end and leaving through four vias against FastHenry's DC R of
the same copper (path_pour_4via_dc, 1 Hz, the barrels' far ends tied) within 2 %.

End to end (P2: the lower-level pipeline, as run_pdn_plane will wire it in Task 6): a 40 x 30 mm plane pair (GND In1,
VDD In2, 0.2 mm), the VRM's 0R link reaching the VDD plate through a 20 mm, 0.5 mm F.Cu trace and a via, two 10 uF
and four 100 nF decaps and the load with a via in each pad. Check 1: |Z_in| at the load at 100 kHz is R_vrm + the DC
solver's R from the link's pad to the load (the trace, its via, the VDD plate) and back on the GND plate to the entry
(barrels of the load and of the test point the DC solve needs taken out: the plane model's port branches carry no R)
within 5 %. Check 2: |Z_in| from 100 kHz to 1 MHz within 10 % of a lumped chain built by hand: the VRM branch R_vrm +
jw L_vrm + R_path s(f) + jw L_path + R_plate in parallel with each decap's ESR + jw (ESL + its mounting L) + 1 /
(jw C), the plane capacitance at the load; R_path the island's, s(f) its skin rule (paths.z_island), R_plate the DC
solver's rest, L_path and each decap's mounting L the loop L between its pads and the load's at 1 MHz (network's
l_eff_h: the bare Z_board, the plane's share between them included).

Pads on plates (rule A): test_pad_on_plate_case_1 stays in validation/test_plane_rect.py (ruling P1).
"""

from __future__ import annotations

import functools
import math

import numpy as np
import shapely
from emsolver.constants import EPS0, PLATING_DEFAULT_M, RHO_CU_20
from emsolver.dc import Rail, Terminal, run_dc
from emsolver.dc.vias import via_segment_conductance
from emsolver.model import (
    Board,
    CopperLayer,
    Dielectric,
    Footprint,
    Pad,
    Stackup,
    Track,
    Via,
    Zone,
)
from emsolver.pdn.elements import Decap, Vrm
from emsolver.pdn.mounting import load_cases
from emsolver.pdn.plane import validated
from emsolver.pdn.plane.branch import port_branches
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.direct import z_vias_direct
from emsolver.pdn.plane.mesh import auto_h, build_system
from emsolver.pdn.plane.nearfield import near_correction
from emsolver.pdn.plane.network import port_columns, z_board, z_elements, z_in
from emsolver.pdn.plane.paths import find_bridges, find_islands
from emsolver.pdn.plane.physics import z_surface
from emsolver.pdn.plane.ports import find_ports
from emsolver.pdn.plane.run import _element_decaps
from emsolver.project import RailSpec
from shapely.geometry import Point, box

MM = 1e-3
PATHS = {c["geometry"]["name"]: c for c in load_cases().get(validated.PATH_SECTION, [])}
INFO = "path_bridge_two_nets"  # controller addition 2: one-sided, not in the mean
DC_DECK = "path_pour_4via_dc"  # FastHenry's DC R of path_pour_4via's copper (no L compared)
GATED = [n for n in PATHS if n not in (INFO, DC_DECK)]
TOL_CASE, TOL_MEAN, INFO_FLOOR = 0.15, 0.08, 0.95  # spec "Validation"; controller addition 2
TOL_R = 0.02
TOL_E2E_DC, TOL_E2E_CHAIN = 0.05, 0.10


@functools.cache
def _rows() -> list[tuple[float, str, float, float]]:
    """validated.path_rows of every gated case and of the informational one, at H_FASTHENRY."""
    return [r for name in [*GATED, INFO] for r in validated.path_rows(PATHS[name])]


def test_path_cases_recorded():
    """Every case of make_cases.py's PATH_CASES is in the JSON with its FastHenry value (the drift of geometry and
    inputs: test_plane_mount.test_fasthenry_cases_json_no_drift), the gate's required ones among them."""
    assert set(validated.REQUIRED_PATHS) <= set(GATED)
    assert INFO in PATHS and DC_DECK in PATHS and PATHS[DC_DECK]["reference_r_ohm"] > 0
    assert len(GATED) == 9 + 4 + 7


def test_path_l_against_fasthenry():
    """Each path case's loop L (each pad's, and the two decaps' transfer term) within 15 % of FastHenry, the mean
    |error| over them within 8 %; path_bridge_two_nets at least 0.95 x FastHenry (one-sided, its ratio printed)."""
    rows = _rows()
    print(f"\n{'case':44s} {'2D pH':>10s} {'FastHenry pH':>13s} {'error':>8s}")
    for _, what, l2d, ref in rows:
        print(f"{what:44s} {l2d * 1e12:10.1f} {ref * 1e12:13.1f} {100 * (l2d / ref - 1):+7.2f} %")
    gated = [r for r in rows if not r[1].startswith(INFO)]
    mean = float(np.mean([r[0] for r in gated]))
    worst = max(gated)
    print(f"mean |error| {100 * mean:.2f} % over {len(gated)}; worst {worst[1]} {100 * worst[0]:.2f} %")
    info = [r for r in rows if r[1].startswith(INFO)]
    print("informational " + ", ".join(f"{w}: 2D / FastHenry {l2d / ref:.3f}" for _, w, l2d, ref in info))
    assert all(err <= TOL_CASE for err, *_ in gated), [r for r in gated if r[0] > TOL_CASE]
    assert mean <= TOL_MEAN
    assert all(l2d >= INFO_FLOOR * ref for _, _, l2d, ref in info), info


def _island(case: dict):
    """The rail island of a path case's first port (validated.path_z's islands)."""
    _, islands = validated.path_z(case, [validated.F_FASTHENRY])
    port = case["geometry"]["ports"][0][0]
    return next(i for i in islands if i.net == "VDD" and port in i.ports)


def _barrel_r(drill: float, layer_a: str, layer_b: str, board: Board) -> float:
    """The DC solver's barrel R between two layers (the drill read as the barrel's outer diameter)."""
    z = board.stackup.z_center(layer_a, layer_b)
    return 1.0 / via_segment_conductance(drill, PLATING_DEFAULT_M, z, RHO_CU_20)


def test_path_r_closed_form_and_fasthenry_dc():
    """The island's DC R: each strip rho l / (w t) (l = 20 mm, the pad's inner edge to the plate edge); the L-shaped
    trace rho / t (9.85 / w + 0.56 + 9.55 / w squares: its arms from the pad to the corner square and from it to the
    via's pad) plus the via's barrel to the In2 plate; each within 2 %. The pour leaving through four vias: its island
    R (entries shorted) against FastHenry's DC R of the same copper, within 2 %."""
    t = 35e-6
    rows = []
    for name in [n for n in GATED if n.startswith("path_strip_")]:
        w = PATHS[name]["geometry"]["tracks"][0][6] * MM
        rows.append((name, _island(PATHS[name]).port_r_ohm[0], RHO_CU_20 * 20 * MM / (w * t)))
    case = PATHS["path_l_via"]
    w = case["geometry"]["tracks"][0][6] * MM
    squares = 9.85 * MM / w + 0.56 + 9.55 * MM / w
    barrel = _barrel_r(0.3 * MM, "F.Cu", "In2.Cu", validated.path_board(case))
    rows.append(("path_l_via", _island(case).port_r_ohm[0], RHO_CU_20 / t * squares + barrel))
    rows.append(("path_pour_4via", _island(PATHS["path_pour_4via"]).port_r_ohm[0], PATHS[DC_DECK]["reference_r_ohm"]))
    for name, got, want in rows:
        print(f"{name:24s} island {got * 1e3:8.4f} mOhm, reference {want * 1e3:8.4f} mOhm, "
              f"{100 * (got / want - 1):+.2f} %")
    assert all(abs(got / want - 1) <= TOL_R for _, got, want in rows), rows


# ---- a regulator fed through a trace, end to end -------------------------------------------------------------------

E2E_A, E2E_B = 40.0, 30.0  # mm, the plane pair
E2E_DECAPS = {"C1": (31, 10), "C2": (31, 20), "C3": (37, 10), "C4": (37, 20), "C5": (37, 13), "C6": (37, 17)}
E2E_ENTRY = (28.4, 15.0)  # the trace's via into the VDD plate (the trace runs 20 mm from R1's pad edge at x 8.4)
E2E_TP = (28.4, 16.4)  # the DC solve's GND test point beside the entry


def _e2e_board(test_point: bool = False) -> Board:
    """The end-to-end board (module docstring): F.Cu | 0.2 | In1 GND | 0.2 | In2 VDD | 0.2 | B.Cu, the planes 40 x 30
    mm with a 0.8 mm antipad round every via of the other net; R1 (0R link, VDD pad 0.8 x 0.95 mm at (8, 15), SW pad
    beside it), its 0.5 mm trace to the via at E2E_ENTRY (F.Cu-In2); U1 (load) at (34, 15) and the six decaps (0402,
    0.6 x 0.5 mm pads 1 mm apart) with a via in each pad (VDD F.Cu-In2, GND F.Cu-In1). test_point: TP1, a GND pad with
    a via to In1 at E2E_TP, for the DC solve of the GND plate only."""
    copper = [CopperLayer(n, k, 35e-6) for k, n in enumerate(("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"))]
    stack = Stackup(copper, [Dielectric(0.2 * MM, 4.3, 0.02) for _ in range(3)])
    pads, vias, fps = [], [], []

    def part(ref: str, items) -> None:
        ps = [Pad(ref, num, net, ("F.Cu",), "rect", (x * MM, y * MM), (w * MM, h * MM), 0.0)
              for num, net, x, y, w, h in items]
        pads.extend(ps)
        fps.append(Footprint(ref, "", "", "F.Cu", (sum(p.center[0] for p in ps) / len(ps),
                                                   sum(p.center[1] for p in ps) / len(ps)), 0.0))

    def via(net: str, x: float, y: float) -> None:
        vias.append(Via(net, (x * MM, y * MM), 0.6 * MM, 0.3 * MM, ("F.Cu", "In2.Cu" if net == "VDD" else "In1.Cu")))

    part("R1", [("1", "SW", 6.35, 15, 0.8, 0.95), ("2", "VDD", 8, 15, 0.8, 0.95)])
    via("VDD", *E2E_ENTRY)
    part("U1", [("1", "VDD", 34, 14.5, 0.6, 0.6), ("2", "GND", 34, 15.5, 0.6, 0.6)])
    via("VDD", 34, 14.5)
    via("GND", 34, 15.5)
    for ref, (x, y) in E2E_DECAPS.items():
        part(ref, [("1", "VDD", x - 0.5, y, 0.6, 0.5), ("2", "GND", x + 0.5, y, 0.6, 0.5)])
        via("VDD", x - 0.5, y)
        via("GND", x + 0.5, y)
    if test_point:
        part("TP1", [("1", "GND", *E2E_TP, 0.6, 0.6)])
        via("GND", *E2E_TP)
    plane = box(0, 0, E2E_A * MM, E2E_B * MM)
    zones = [Zone(net, layer, validated._fractured(plane.difference(shapely.union_all(
        [Point(v.center).buffer(0.4 * MM, quad_segs=16) for v in vias if v.net != net]))))
             for net, layer in (("GND", "In1.Cu"), ("VDD", "In2.Cu"))]
    tracks = [Track("F.Cu", "VDD", (8 * MM, 15 * MM), (E2E_ENTRY[0] * MM, E2E_ENTRY[1] * MM), 0.5 * MM)]
    outline = [(0.0, 0.0), (E2E_A * MM, 0.0), (E2E_A * MM, E2E_B * MM), (0.0, E2E_B * MM)]
    return Board("<trace-fed regulator>", "0" * 64, outline, stack, ["VDD", "GND", "SW"], pads, tracks, [], vias,
                 zones, fps, [])


def test_trace_fed_regulator_end_to_end():
    """Module docstring, End to end: the pipeline below is run_pdn_plane's with islands (ruling P2); Check 1 within
    5 %, Check 2 within 10 % over 100 kHz - 1 MHz."""
    board = _e2e_board()
    spec = RailSpec("VDD", 1.0, "R1", [("U1", 1.0)], port_ref="U1")
    cavs, _ = find_cavities(board, "VDD", "GND")
    ports, stitches, _ = find_ports(board, spec, cavs, list(E2E_DECAPS))
    branches = [port_branches(board, p, "VDD", "GND", cavs) for p in ports]
    islands, _ = find_islands(board, spec, cavs, ports)
    bridges, _ = find_bridges(board, spec, cavs, ports, stitches, islands)
    assert [i.ports for i in islands] == [("R1",)] and not bridges
    every = [*islands, *bridges]
    sys = build_system(cavs, ports, stitches, auto_h(cavs, ports, stitches, 1e9), islands=every)
    dl, _ = near_correction(sys)
    f = np.geomspace(1e5, 1e6, 11)
    zv = np.stack([z_vias_direct(sys, x, dl=dl) for x in f])
    zb, kept, notes = z_board(zv, f, ports, branches, port_columns(sys), every)
    assert kept == list(range(len(ports))) and not notes
    decaps = _element_decaps(board, spec, [
        Decap("10u", 2, 10e-6, 0.005, 0.0, 1.0, "datasheet", True, ("C1", "C2"), esl_body=0.4e-9),
        Decap("100n", 4, 100e-9, 0.02, 0.0, 1.0, "datasheet", True, ("C3", "C4", "C5", "C6"), esl_body=0.3e-9)])
    vrm = Vrm(1e-3, 1e-9, "default")
    names = [p.ref for p in ports]
    load = names.index("U1")
    zin = z_in(zb, z_elements(f, ports, decaps, vrm), load)

    # Check 1: the DC solver's R, the load's barrels and the test point's taken out (the port branches carry no R)
    vdd = run_dc(board, Rail("VDD", Terminal("R1", voltage=1.0), [Terminal("U1", current=1.0)]))
    gnd = run_dc(_e2e_board(test_point=True), Rail("GND", Terminal("TP1", voltage=1.0), [Terminal("U1", current=1.0)]))
    assert vdd.converged and gnd.converged
    r_dc = (vdd.solution.max_drop - _barrel_r(0.3 * MM, "F.Cu", "In2.Cu", board) + gnd.solution.max_drop
            - 2 * _barrel_r(0.3 * MM, "F.Cu", "In1.Cu", board))
    dc_err = abs(zin[0]) / (vrm.r + r_dc) - 1
    print(f"\nCheck 1: |Z_in| at 100 kHz {abs(zin[0]) * 1e3:.3f} mOhm vs R_vrm + DC {(vrm.r + r_dc) * 1e3:.3f} mOhm "
          f"({100 * dc_err:+.2f} %)")
    assert abs(dc_err) <= TOL_E2E_DC

    # Check 2: the lumped chain
    zb1 = z_board(np.stack([z_vias_direct(sys, 1e6, dl=dl)]), np.array([1e6]), ports, branches, port_columns(sys),
                  every)[0][0]

    def loop_l(k: int) -> float:  # network.effectiveness's l_eff_h: the loop between port k's pads and the load's
        return float((zb1[load, load] - zb1[load, k] - zb1[k, load] + zb1[k, k]).imag / (2 * math.pi * 1e6))

    isl = islands[0]
    w = 2 * np.pi * f
    s = z_surface(f, RHO_CU_20, isl.t_eff).real / (RHO_CU_20 / isl.t_eff)
    r_path = isl.port_r_ohm[0]
    y = 1 / (vrm.r + 1j * w * vrm.l + r_path * s + 1j * w * loop_l(names.index("R1")) + (r_dc - r_path))
    for d in decaps:
        for ref in d.refs:
            y = y + 1 / (d.esr + 1j * w * (d.esl_body + loop_l(names.index(ref))) + 1 / (1j * w * d.c * d.derate))
    y = y + 1j * w * EPS0 * 4.3 * E2E_A * E2E_B * MM * MM / (0.2 * MM)
    chain = 1 / y
    err = np.abs(zin) / np.abs(chain) - 1
    for fk, a, b, e in zip(f, zin, chain, err):
        print(f"  {fk / 1e3:8.1f} kHz |Z_in| {abs(a) * 1e3:7.3f} mOhm, chain {abs(b) * 1e3:7.3f} mOhm, "
              f"{100 * e:+.2f} %")
    assert np.all(np.abs(err) <= TOL_E2E_CHAIN)
