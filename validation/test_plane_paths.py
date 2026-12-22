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
series; ruling R5.2): the model at least 0.95 x FastHenry (the floor), its ratio printed, not in the mean. Measured
0.975 x: 2.5 % below FastHenry, inside the floor.

R. The strips' and the L-shaped trace's island R (PathIsland.port_r_ohm: the island's DC network, entries shorted)
against rho l / (w t) within 2 %, the L counting its corner square as 0.56 squares and adding the via's barrel (the DC
solver's via_segment_conductance); the pour fed at one end and leaving through four vias against FastHenry's DC R of
the same copper (path_pour_4via_dc, 1 Hz, the barrels' far ends tied) within 2 %.

End to end (P2: the lower-level pipeline, as run_pdn_plane will wire it in Task 6): a 40 x 30 mm plane pair (GND In1,
VDD In2, 0.2 mm), the VRM's 0R link reaching the VDD plate through a 20 mm, 0.5 mm F.Cu trace and a via, two 10 uF
and four 100 nF decaps and the load with a via in each pad. Check 1: |Z_in| at the load at 100 kHz is R_vrm + the DC
solver's R from the link's pad to the load (the trace, its via, the VDD plate) and back on the GND plate to the entry
(barrels of the load and of the test point the DC solve needs taken out: the plane model's port branches carry no R)
within 5 %. Check 2 (ruling R5.5): |Z_in| from 100 kHz to 1 MHz within 10 % of a lumped chain built by hand from
references outside the plane solve, none read from its Z_board:
- the plane: the analytic rectangular cavity Z matrix (validation/segmentation.py RectModel, the multi-port form of
  pdn/cavity.py's modal sum that cases 1 and 4 compare against) of the 40 x 30 mm pair as drawn, full Z' (both plates'
  surface impedance: their R) and its (0, 0) term (the plane capacitance), a square port of side via_square(r) (ruling
  R10.1) at each port's rail via (E2E_VIAS: the ports' true positions, r the barrel's);
- in series at each port, its branch to its pads: R1's path R_path s(f) + jw L_path from its PathIsland (r_dc, l and
  the skin rule of paths.z_island; gated by FastHenry, test_path_l_against_fasthenry) plus the entry's barrel through
  the near plate (PathIsland.plate_l); each decap's and the load's mounting L, its Branches' l plus its barrel and the
  strip over the antipad (Port.plate_l; gated by validation cases 5 and 5b);
- the elements as given: the VRM's R_vrm + jw L_vrm, each decap's ESR + jw ESL + 1 / (jw C), the load open;
  Z_in = Z_LL - Z_LE (Z_EE + Z_el)^-1 Z_EL over that network (E: the VRM and the decaps).
Before ruling R5.5 the chain took L_path and each decap's mounting L from the Z_board under test (a loop L read off
it), so it could not fail on an error of the island's or the plane's inductance; it read -1.86 ... +1.29 %. The chain
moves by -17 % at 1 MHz with the plane's inductance left out, and by about 6 % with the island's L 15 % off or the
mounting L 20 % off.

Pads on plates (rule A): test_pad_on_plate_case_1 stays in validation/test_plane_rect.py (ruling P1).
"""

from __future__ import annotations

import functools
import time

import numpy as np
import shapely
from emsolver.constants import PLATING_DEFAULT_M, RHO_CU_20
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
from segmentation import Material, RectModel, via_square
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


def test_paths_validated_true():
    """The path gate (case 9, paths_validated; ruling R5.3) passes on the shipped model and references, runs in under
    10 s in a fresh cache (P5), and is cached per process."""
    validated.paths_validated.cache_clear()
    t0 = time.perf_counter()
    ok, why = validated.paths_validated()
    elapsed = time.perf_counter() - t0
    print(f"\npaths_validated {elapsed:.2f} s: {why}")
    assert ok and why.startswith("case 9 within tolerance"), why
    assert elapsed < 10.0, elapsed
    t1 = time.perf_counter()
    assert validated.paths_validated() == (ok, why)
    assert time.perf_counter() - t1 < 0.01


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
E2E_LOAD = (34.0, 14.5)  # U1's VDD pad and via
# each port's rail via into the cavity, mm (R1's: its trace's entry): where Check 2's analytic plane takes its current
E2E_VIAS = {"R1": E2E_ENTRY, "U1": E2E_LOAD, **{ref: (x - 0.5, y) for ref, (x, y) in E2E_DECAPS.items()}}
E2E_DRILL = 0.3  # mm, every via's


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
        vias.append(Via(net, (x * MM, y * MM), 0.6 * MM, E2E_DRILL * MM,
                        ("F.Cu", "In2.Cu" if net == "VDD" else "In1.Cu")))

    part("R1", [("1", "SW", 6.35, 15, 0.8, 0.95), ("2", "VDD", 8, 15, 0.8, 0.95)])
    via("VDD", *E2E_ENTRY)
    part("U1", [("1", "VDD", *E2E_LOAD, 0.6, 0.6), ("2", "GND", 34, 15.5, 0.6, 0.6)])
    via("VDD", *E2E_LOAD)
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


def _e2e_chain(f: np.ndarray, ports: list, branches: list, isl, decaps: list[Decap], vrm: Vrm) -> np.ndarray:
    """Check 2's lumped chain (module docstring): Z_in (F,) at U1's pads from references outside the plane solve. The
    plane: RectModel of the 40 x 30 mm pair (the board's stack: d 0.2 mm, eps_r 4.3, tan_d 0.02, 35 um plates, full
    Z'), a square port of side via_square(r) at each port's E2E_VIAS via, r the barrel's (drill / 2 + plating). In
    series at each port: R1's island (R_path s(f) + jw (L_path + its entry's barrel)), every other port's mounting
    (jw (Branches.l + Port.plate_l)). Attached: the VRM at R1, each decap (ESR + jw esl_body + 1 / (jw C derate)) at
    its ref, the load open."""
    w = 2 * np.pi * f
    r = E2E_DRILL / 2 * MM + PLATING_DEFAULT_M
    side = via_square(r)
    boxes = [[x * MM - side / 2, x * MM + side / 2, y * MM - side / 2, y * MM + side / 2]
             for x, y in (E2E_VIAS[p.ref] for p in ports)]
    z = RectModel(E2E_A * MM, E2E_B * MM, boxes, Material(0.2 * MM, 4.3, 0.02, 35e-6, full_zs=True)).z(f)
    s = z_surface(f, RHO_CU_20, isl.t_eff).real / (RHO_CU_20 / isl.t_eff)  # paths.z_island's skin rule
    (r_path,), (l_path,) = isl.r_dc[0], isl.l[0]
    element = {ref: d for d in decaps for ref in d.refs}
    names = [p.ref for p in ports]
    for k, (p, br) in enumerate(zip(ports, branches)):
        at = (p.nodes or isl.entries)[0]  # the model's column for the port: the via the reference puts its port on
        assert np.allclose(at.xy, np.array(E2E_VIAS[p.ref]) * MM, atol=1e-9) and np.isclose(at.r, r, rtol=1e-9, atol=0)
        if p.ref == "R1":  # its path: the island, then its entry's barrel through the near plate
            assert isl.ports == ("R1",) and len(isl.entries) == 1 and not p.nodes
            z[:, k, k] += r_path * s + 1j * w * (l_path + isl.plate_l[0])
        else:  # its mounting: the branch network and the barrel (one via: one branch)
            assert br.l.shape == (1, 1) and not br.fallback
            z[:, k, k] += 1j * w * (br.l[0, 0] + p.plate_l[0])
    el = {"R1": vrm.r + 1j * w * vrm.l}
    for ref, d in element.items():
        el[ref] = d.esr + 1j * w * d.esl_body + 1 / (1j * w * d.c * d.derate)
    load = names.index("U1")
    e = [k for k, n in enumerate(names) if n in el]  # the ports with an element: the VRM and the decaps
    z_ee = z[:, e][:, :, e] + np.stack([np.diag([el[names[k]][i] for k in e]) for i in range(len(f))])
    z_le, z_el = z[:, load, e], z[:, e, load]
    return z[:, load, load] - np.einsum("fi,fi->f", z_le, np.linalg.solve(z_ee, z_el[:, :, None])[:, :, 0])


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
    given = [Decap("10u", 2, 10e-6, 0.005, 0.0, 1.0, "datasheet", True, ("C1", "C2"), esl_body=0.4e-9),
             Decap("100n", 4, 100e-9, 0.02, 0.0, 1.0, "datasheet", True, ("C3", "C4", "C5", "C6"), esl_body=0.3e-9)]
    decaps = _element_decaps(board, spec, given)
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

    # Check 2: the lumped chain from references outside the solve (ruling R5.5)
    chain = _e2e_chain(f, ports, branches, islands[0], given, vrm)
    err = np.abs(zin) / np.abs(chain) - 1
    for fk, a, b, e in zip(f, zin, chain, err):
        print(f"  {fk / 1e3:8.1f} kHz |Z_in| {abs(a) * 1e3:7.3f} mOhm, chain {abs(b) * 1e3:7.3f} mOhm, "
              f"{100 * e:+.2f} %")
    assert np.all(np.abs(err) <= TOL_E2E_CHAIN)
