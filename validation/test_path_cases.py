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
decaps on one trace). Every gated case within 15 %, the mean |error| within 8 % (test_path_l_against_fasthenry; a table
is printed). The 2D side leaves the part's two-pad body strip out for every port of a deck (ruling R8.6 (a): the decks
draw no body copper, their port is across the pad gap; validated._deck_branch). Gated: the 23 rows of Task 5's cases
(path_bridge_two_nets among them, ruling R10.1) and Task 8b's path_mixed_gnd_trace (a mixed port: vias on one net, a
path island on the other), path_on_plate_gnd_vias and path_on_plate_via_in_pad (held out, ruling R8.5 and R8.6):
measured -14.31 ... +12.26 %, mean 5.68 % over 26 rows.
Known limits (rulings R8.7, R10.2; printed, not gated, test_relief_form_is_a_known_limit): a part whose rail pad joins
its plate through a thermal relief. path_mixed_rail_spokes and path_mixed_rail_spokes_far (held out) draw the spokes
as tracks (C1 a mixed port), path_rail_spokes_in_fill and path_rail_spokes_far_in_fill the same copper with the
spokes in the plate's fill, as KiCad stores a relief (C1 a vias port on its near plate; FastHenry's deck is the
same): they read -31.41, -30.11, -30.72 and -31.22 %. The 2D model reads that form low and no physical fix was found,
so the plane run flags such a port (paths.find_reliefs) and its rail is never signed off on it.
Known limits too (printed, not gated, test_plate_pad_form_is_a_known_limit): the plate-pad form, a rail pad lying on
its plate, the return entering the planes at the other pad's vias. path_plate_pad_p112, _p2,
_p3 and _p4 draw C1's VDD pad 1.12, 2, 3 and 4 mm from its GND pad: FastHenry's L grows with the pitch, the 2D chain
with no body strip reads the same at every pitch (no term for the plate copper between the pad and the return's
entry), -14.8, -29.2, -44.3 and -55.1 %. A two-pad part carries its body strip in every run, which more than covers it
(validated.path_l_with_body: above FastHenry on each), so it is not flagged; a part with no body strip reads low, so
the plane run flags such a port (paths.find_plate_pads) and its rail is never signed off on it.
A via in the pad does not clear the form: path_plate_pad_p4_via_in2 (held out), p4 with a via in C1's VDD pad into an
In2 VDD plate and a second one by the far short, reads -43.7 % (293.9 against 522.0 pH).
path_bridge_two_nets (R3b.7 (c): the plane model sums the two crossings in series) is an ordinary gated row (ruling
R10.1): measured -6.0 %, the model low.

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
import pytest
from cases import E2E_A, E2E_B, E2E_DECAPS, E2E_DRILL, E2E_VIAS
from cases import trace_fed_vrm_board as _e2e_board
from emsolver.constants import PLATING_DEFAULT_M, RHO_CU_20
from emsolver.dc import Rail, Terminal, run_dc
from emsolver.dc.vias import via_segment_conductance
from emsolver.model import Board
from emsolver.pdn.elements import Decap, Vrm
from emsolver.pdn.mounting import load_cases, microstrip_l_per_m
from emsolver.pdn.plane import paths, validated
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

MM = 1e-3
PATHS = {c["geometry"]["name"]: c for c in load_cases().get(validated.PATH_SECTION, [])}
DC_DECK = "path_pour_4via_dc"  # FastHenry's DC R of path_pour_4via's copper (no L compared)
RELIEF = tuple(paths.RELIEF_MISS)  # rulings R8.7, R10.2: the relief form (flagged in the run)
PLATE_PAD = tuple(paths.PLATE_PAD_MISS)  # the plate-pad form
PLATE_PAD_IN_BAND = ("path_plate_pad_p112",)  # the closest pitch reads -14.8 %, just inside 15 %: a known limit all
# the same (the form reads low at every pitch, more so as the pitch grows), and no plate-pad row is gated
KNOWN_LIMIT = (*RELIEF, *PLATE_PAD)  # printed, not gated
HELD_OUT = ("path_mixed_rail_spokes_far", "path_on_plate_gnd_vias", "path_on_plate_via_in_pad",  # R8.5, R8.6
            "path_plate_pad_p4_via_in2")
GATED = [n for n in PATHS if n not in (DC_DECK, *KNOWN_LIMIT)]
TOL_CASE, TOL_MEAN = 0.15, 0.08  # spec "Validation"
TOL_RELIEF_MISS = 5e-4  # the known-limit rows against paths.RELIEF_MISS and PLATE_PAD_MISS, the miss the notes and
# the verdict quote
TOL_R = 0.02
TOL_E2E_DC, TOL_E2E_CHAIN = 0.05, 0.10


@functools.cache
def _rows() -> list[tuple[float, str, float, float]]:
    """validated.path_rows of every gated case and the known-limit ones, at H_FASTHENRY."""
    return [r for name in [*GATED, *KNOWN_LIMIT] for r in validated.path_rows(PATHS[name])]


def _of(rows, names) -> list[tuple[float, str, float, float]]:
    return [r for r in rows if r[1].split(" ")[0] in names]


def test_path_cases_recorded():
    """Every case of make_cases.py's PATH_CASES is in the JSON with its FastHenry value (the drift of geometry and
    inputs: test_plane_mount.test_fasthenry_cases_json_no_drift), the gate's required ones among them: Task 5's 21
    gated cases (path_bridge_two_nets among them, ruling R10.1), Task 8b's 3 (path_mixed_gnd_trace, and
    path_on_plate_gnd_vias and path_on_plate_via_in_pad held out), the 9 known-limit ones (the relief form's 4,
    rulings R8.7, R10.2; the plate-pad form's 5, its held-out copper with a via into a deeper plate among them) and the
    DC deck. The held-out cases (written and solved before the
    fixes they test were scored: rulings R8.5, R8.6) say so in their description, the plate-pad form's
    cases that they are a known limit of that form."""
    assert set(validated.REQUIRED_PATHS) <= set(GATED) and validated.TOL_MEAN["9"] == TOL_MEAN  # the gate's mean
    assert validated.ON_PLATE_PATHS == ("path_on_plate_gnd_vias",) and set(validated.ON_PLATE_PATHS) <= set(GATED)
    assert "path_bridge_two_nets" in GATED and DC_DECK in PATHS and PATHS[DC_DECK]["reference_r_ohm"] > 0
    assert set(KNOWN_LIMIT) <= set(PATHS) and set(HELD_OUT) <= set(PATHS)
    assert len(GATED) == 9 + 4 + 8 + 3 and len(RELIEF) == 4 and len(PLATE_PAD) == 5 and len(KNOWN_LIMIT) == 9
    assert [n for n in PATHS if "(held out)" in PATHS[n]["geometry"]["what"]] == list(HELD_OUT)
    assert [n for n in PATHS if "known limit of the plate-pad form" in PATHS[n]["geometry"]["what"]] == list(PLATE_PAD)


def test_path_l_against_fasthenry():
    """Each gated path case's loop L (each pad's, and the two decaps' transfer term) within 15 % of FastHenry, the mean
    |error| over them within 8 %; the known-limit rows printed (test_relief_form_is_a_known_limit and
    test_plate_pad_form_is_a_known_limit pin them).
    path_bridge_two_nets is gated like every other row (ruling R10.1; it reads 0.940 x FastHenry, the model low)."""
    rows = _rows()
    print(f"\n{'case':44s} {'2D pH':>10s} {'FastHenry pH':>13s} {'error':>8s}")
    for _, what, l2d, ref in rows:
        tag = " (known limit)" if what.split(" ")[0] in KNOWN_LIMIT else ""
        print(f"{what:44s} {l2d * 1e12:10.1f} {ref * 1e12:13.1f} {100 * (l2d / ref - 1):+7.2f} %{tag}")
    gated = _of(rows, GATED)
    mean = float(np.mean([r[0] for r in gated]))
    worst = max(gated)
    print(f"mean |error| {100 * mean:.2f} % over {len(gated)}; worst {worst[1]} {100 * worst[0]:.2f} %")
    assert len(gated) == len(rows) - len(KNOWN_LIMIT) == 26
    assert all(err <= TOL_CASE for err, *_ in gated), [r for r in gated if r[0] > TOL_CASE]
    assert mean <= TOL_MEAN


def test_relief_form_is_a_known_limit():
    """Rulings R8.7, R10.2: the relief form (a part whose rail pad joins its plate through a thermal relief: C1 of
    path_mixed_rail_spokes and of the held-out path_mixed_rail_spokes_far, spokes drawn as tracks, a mixed port; and of
    path_rail_spokes_in_fill and path_rail_spokes_far_in_fill, the same copper and FastHenry deck with the spokes in
    the plate's fill, a vias port on its near plate) is a known limit, not gated. Each of its rows stays outside the
    gate on the low (optimistic) side, at the miss paths.RELIEF_MISS records (the plane run's CAUTION and the verdict
    quote it); a fix that brings them within 15 % fails this test, which then moves them into GATED and lifts the
    rule. The plane run's classifier (paths.find_reliefs) flags exactly these four decks' C1 among every path deck: it
    flags exactly the relief rows that miss, and no gated row."""
    rows = {r[1].split(" ")[0]: r for r in _of(_rows(), RELIEF)}
    assert sorted(rows) == sorted(RELIEF)
    for name, (err, what, l2d, ref) in rows.items():
        assert err > TOL_CASE and l2d < ref, what
        assert l2d / ref - 1 == pytest.approx(paths.RELIEF_MISS[name], abs=TOL_RELIEF_MISS), what
    flagged = {name: validated.path_reliefs(PATHS[name]) for name in PATHS if name != DC_DECK}
    assert {name: got for name, got in flagged.items() if got} == {name: {"C1": ("1",)} for name in RELIEF}


def test_plate_pad_form_is_a_known_limit():
    """The plate-pad form (a rail pad lying on its plate, the return entering the planes at the other pad's vias: C1 of
    path_plate_pad_p112, _p2, _p3 and _p4, its VDD pad in the F.Cu VDD plate 1.12, 2, 3 and 4 mm from its GND pad,
    whose two vias enter the In1 GND plate; and of the held-out path_plate_pad_p4_via_in2, p4 with a via in the VDD pad
    into an In2 VDD plate) is a known limit, not gated. The deck's chain
    (no body strip, validated._deck_branch) has no term for the plate copper between the pad and where the return
    enters the planes: each row reads low (the optimistic side), at the miss paths.PLATE_PAD_MISS records, every one
    but the closest pitch's (PLATE_PAD_IN_BAND) outside the gate. A fix that moves them fails this test. A two-pad
    part carries its body strip in every run (branch.py _body_h), which more than covers the form: with the strip kept
    (validated.path_l_with_body) the 2D chain is at or above FastHenry on each, so such a part is not flagged: the
    plane run's classifier of the form (paths.find_plate_pads, run after find_reliefs as the plane run runs them)
    flags no port of any path deck, every deck's C1 being a two-pad part (nor does the relief classifier flag these
    decks: test_relief_form_is_a_known_limit)."""
    rows = {r[1].split(" ")[0]: r for r in _of(_rows(), PLATE_PAD)}
    assert sorted(rows) == sorted(PLATE_PAD)
    print()
    for name, (err, what, l2d, ref) in rows.items():
        kept = validated.path_l_with_body(PATHS[name])[0, 0]
        print(f"{what:44s} 2D {l2d * 1e12:7.1f} pH ({100 * (l2d / ref - 1):+.2f} %), body strip kept "
              f"{kept * 1e12:7.1f} pH ({100 * (kept / ref - 1):+.2f} %), FastHenry {ref * 1e12:7.1f} pH")
        assert l2d < ref and (err > TOL_CASE) == (name not in PLATE_PAD_IN_BAND), what
        assert l2d / ref - 1 == pytest.approx(paths.PLATE_PAD_MISS[name], abs=TOL_RELIEF_MISS), what
        assert kept >= ref, what
    flagged = {name: validated.path_plate_pads(PATHS[name]) for name in PATHS if name != DC_DECK}
    assert {name: got for name, got in flagged.items() if got} == {}


def test_plate_pad_dead_end_via_is_still_flagged():
    """A via in the pad that reaches no other plate of its net carries no loop current: path_plate_pad_p4 with a VDD
    via in C1's VDD pad, F.Cu to B.Cu through a clearance of the In1 GND plate (no VDD plate but F.Cu's), reads what
    path_plate_pad_p4 does and is still in the form. The classifier leaves a two-pad part out, so the flag is read with
    a third pad on C1 (SW, undrawn: C1 then has no body strip)."""
    base = PATHS["path_plate_pad_p4"]
    geo = base["geometry"]
    (x, y), = [(p[4], p[5]) for p in geo["pads"] if p[1] == "1"]
    via = {**geo, "holes": [*geo["holes"], ["In1.Cu", x - 0.3, y - 0.3, x + 0.3, y + 0.3]],
           "vias": [*geo["vias"], ["VDD", x, y, 0.2, 0.4, "F.Cu", "B.Cu"]]}
    case = {**base, "geometry": via}
    assert validated.path_l(case)[0, 0] == pytest.approx(validated.path_l(base)[0, 0], rel=1e-2)
    pads = [*geo["pads"], ["C1", "3", "SW", "F.Cu", x, y + 2, 1.0, 1.0]]
    assert validated.path_plate_pads({**base, "geometry": {**via, "pads": pads}}) == {"C1": ("1",)}


def test_plate_pad_small_pad_dead_end_via_is_still_flagged():
    """A pad smaller than the antipad of its own via is on its plate all the same: path_plate_pad_p4 with C1's VDD pad
    0.5 mm and a third pad on C1 (SW, undrawn), with a dead-end VDD via in the pad (F.Cu to B.Cu) through a 0.8 mm
    antipad of the In1 GND plate, reads what it does with no via and is in the form as it is with none."""
    base = PATHS["path_plate_pad_p4"]
    geo = base["geometry"]
    (x, y), = [(p[4], p[5]) for p in geo["pads"] if p[1] == "1"]
    pads = [[*p[:6], 0.5, 0.5] if p[1] == "1" else p for p in geo["pads"]]
    bare = {**geo, "pads": [*pads, ["C1", "3", "SW", "F.Cu", x, y + 2, 1.0, 1.0]]}
    via = {**bare, "holes": [*geo["holes"], ["In1.Cu", x - 0.4, y - 0.4, x + 0.4, y + 0.4]],
           "vias": [*geo["vias"], ["VDD", x, y, 0.2, 0.4, "F.Cu", "B.Cu"]]}
    none, dead = ({**base, "geometry": g} for g in (bare, via))
    assert validated.path_l(dead)[0, 0] == pytest.approx(validated.path_l(none)[0, 0], rel=1e-2)
    assert validated.path_plate_pads(none) == {"C1": ("1",)}
    assert validated.path_plate_pads(dead) == {"C1": ("1",)}


def _strip(name: str) -> float:
    """The two-pad body strip of a path case's C1 (mounting.mount_inductance's): L'(w, h_s) x pitch, w the narrower
    pad's width across the pad-to-pad axis (along x in these decks: the pads' y size), h_s 0.2 mm (F.Cu to the In1
    plane under the pads)."""
    pads = [p for p in PATHS[name]["geometry"]["pads"] if p[0] == "C1"]
    (xa, ya), (xb, yb) = ((p[4], p[5]) for p in pads)
    assert ya == yb and all(p[3] == "F.Cu" for p in pads)
    return microstrip_l_per_m(min(p[7] for p in pads) * MM, 0.2 * MM) * abs(xb - xa) * MM


def test_path_decks_leave_the_body_strip_out(monkeypatch):
    """Ruling R8.6 (a): the 2D chain compared with a path deck (validated.path_z) is the plane run's less the two-pad
    body strip, for every port of the deck alike (validated._deck_branch): the decks draw no body copper, their port
    being across the gap between the part's pads. Against the run's chain (port_branches as the plane run builds them,
    the strip on every port, R8.6 (b)), C1's loop L at its pads is lower by its strip exactly, for a vias port
    (path_bridge_split_plane), a mixed port (path_mixed_gnd_trace) and a port on islands of both nets
    (path_both_nets)."""
    for name in ("path_bridge_split_plane", "path_mixed_gnd_trace", "path_both_nets"):
        deck = validated.path_l(PATHS[name])[0, 0]
        with monkeypatch.context() as m:
            m.setattr(validated, "_deck_branch", lambda br: br)
            run = validated.path_l(PATHS[name])[0, 0]
        assert run - deck == pytest.approx(_strip(name), rel=1e-6), name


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
