"""The local field solve on the FastHenry decks (plate-field-solve plan Task 4 Step 7; design
2026-12-23-plate-field-solve §8.2; ruling R4.9): peec.field_l alone, each deck solved whole (its own copper, its far
shorts, no window: window.whole_board), within 5 % of FastHenry.

The gate set (rulings R4.9 and R4.14):
- the conforming cases of solver studies 1 and 2 (study-1-report.md, study-2-report.md; tools/fasthenry/solver_study.json):
  study_p4, study_p4_via_in2, study_spokes and study_bridge. The field solver's two coarser levels (0.1, 0.05 mm)
  are solved here and must reproduce the study's record to DRIFT; its extrapolation from those two and the recorded
  finest level (0.025 mm) is then held within 5 % of FastHenry's from its conforming decks;
- every family deck the harness builds: the far relief and fill decks (path_mixed_rail_spokes_far,
  path_rail_spokes_far_in_fill), path_plate_pad_p112 and p2, path_on_plate_gnd_vias and path_on_plate_via_in_pad, at
  their grid_pitch, no body strip; the body decks (make_cases LOCAL_BODY, "body": C1) whose reference is recorded
  (not in make_cases.PENDING, nor in make_cases.SUPERSEDED: ruling R4.17 replaced the others by conforming decks),
  with it; and the path cases audit 1 solved (PATHS, by port).
- Reference-limited, informative (REFERENCE_LIMITED), each with the study that shows it: path_plate_pad_p3, p4 and
  p4_via_in2 (study 1: the family decks' drawing reads 12 to 36 % low where a pad sits far along its plate);
  path_mixed_rail_spokes, path_rail_spokes_in_fill and path_bridge_two_nets (study 2: the two solvers agree on the
  conforming redraw, and the deck style reads 3.6 to 5.9 % low on it). They gate nothing.
- Not built (UNBUILT): the path cases whose port the harness cannot build, each with why.

The two solvers do not share a discretisation on the family decks (the decks' non-uniform planes against a uniform
grid), so a miss is first checked against the deck's own convergence (Step 8): the deck is defined again at fh_scale
0.5 (<case>_fine, make_cases LOCAL_FINE). Once that is recorded and FastHenry moved by more than 2 %
(deck_references.FINE_MOVE), the finer value is the case's reference. The 5 % is not widened.

Ruling R4.14 retires R4.13's strict xfails: solver study 2 agrees under its fixed rule, so the three rows they held
are reference-limited.
"""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path

import numpy as np
import pytest
from deck_references import FINE_MOVE, reference
from emsolver.constants import PLATING_DEFAULT_M
from emsolver.pdn import mounting
from emsolver.pdn.plane import paths
from emsolver.pdn.plane.local import peec, window
from emsolver.pdn.plane.validated import _path_ports, path_board
from solver_study import board as study_board
from solver_study import study

ROOT = Path(__file__).resolve().parents[1]
MAKE_CASES = ROOT / "tools" / "fasthenry" / "make_cases.py"
MM = 1e-3
TOL = 0.05  # design §8.2


def _make_cases():
    spec = importlib.util.spec_from_file_location("fasthenry_make_cases_field", MAKE_CASES)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mc = _make_cases()
DOC = mounting.load_cases()
REFS = {c["geometry"]["name"]: c for key in ("path_cases", "local_cases") for c in DOC.get(key, [])}
FAMILY = ["path_mixed_rail_spokes", "path_mixed_rail_spokes_far", "path_rail_spokes_in_fill",
          "path_rail_spokes_far_in_fill", "path_plate_pad_p112", "path_plate_pad_p2", "path_plate_pad_p3",
          "path_plate_pad_p4", "path_plate_pad_p4_via_in2", "path_on_plate_gnd_vias", "path_on_plate_via_in_pad"]
BODY = [c["name"] for c in mc.LOCAL_BODY  # recorded: neither pending nor superseded (ruling R4.17)
        if c["name"] not in mc.PENDING and c["name"] not in {n for n, _ in mc.SUPERSEDED}]

# Informative, reference-limited, each with the solver study that shows it. Field at 0.05 mm against the deck's own
# FastHenry (fix rounds 2 and 3).
# - Ruling R4.9, solver study 1 (study-1-report.md section 5: the family decks' drawing reads 12 to 36 % low where a
#   pad sits far along its plate): p3 +14.82 % (675.35 against 588.20 pH), p4 +24.73 % (909.58 against 729.21),
#   p4_via_in2 +59.02 % (830.09 against 522.01).
# - Ruling R4.14, solver study 2 (study-2-report.md sections 3 to 6: on the conforming redraw the two solvers'
#   extrapolations agree within 2.64 and 0.19 %, the deck style reads 3.6 to 5.9 % below FastHenry's, and the family
#   references about 4.3 % below the trend): path_mixed_rail_spokes and path_rail_spokes_in_fill (one deck,
#   same_deck) +6.32 % (504.17 against 474.20 pH), path_bridge_two_nets +5.50 % (7961.57 against 7546.36).
STUDY_1 = "solver study 1, study-1-report.md section 5"
STUDY_2 = "solver study 2, study-2-report.md sections 3 to 6"
REFERENCE_LIMITED = {"path_plate_pad_p3": STUDY_1, "path_plate_pad_p4": STUDY_1, "path_plate_pad_p4_via_in2": STUDY_1,
                     "path_mixed_rail_spokes": STUDY_2, "path_rail_spokes_in_fill": STUDY_2,
                     "path_bridge_two_nets": STUDY_2}
GATED_FAMILY = [n for n in FAMILY if n not in REFERENCE_LIMITED]

# The solver studies' conforming cases (rulings R4.9 and R4.14), gated: study 1's and study 2's.
STUDY_GATED = tuple(c for n in sorted(study.STUDIES) for c in study.STUDIES[n])
LIVE_MM = study.FIELD_MM[:2]  # the field levels solved here, 0.1 and 0.05 mm (about 70 s for the four cases on 4
#   cores, fix round 4); the finest, 0.025 mm, is read from the record (re-solving it takes the four about 17 min)
DRIFT = 1e-6  # each level solved here against the study's record, relative: a solver change that moves L fails here
#   (fix round 4 measured 5e-14 to 2.2e-12 on all eight levels)

# The path cases audit 1 solved with this harness (audit-1-report.md), by (case, port index): gated (R4.9). The
# second port of path_two_decaps is C2's, the other decap's pads left open; its reference is the deck's L matrix's
# second diagonal entry.
PATHS = [("path_two_decaps", 0), ("path_two_decaps", 1), ("path_trace_over_own_gnd", 0),
         ("path_stacked_parallel", 0), ("path_out_and_back", 0), ("path_pad_over_own_pour", 0),
         ("path_bridge_split_plane", 0), ("path_both_nets", 0), ("path_mixed_gnd_trace", 0)]

# The path cases this harness does not build, and why (audit 1, checked again in fix round 2).
_NO_GND_PAD = ("its port is R1's pad against the plane under it ([\"under\", ...]); window.whole_board needs a part pad "
               "on each net: ValueError R1: the window holds no GND pad")
UNBUILT = {**{f"path_strip_w{w}_h{h}": _NO_GND_PAD for w in ("0.2", "0.5", "2") for h in ("0.1", "0.2", "0.4")},
           "path_l_via": _NO_GND_PAD, "path_pour_4via": _NO_GND_PAD, "path_far_ref": _NO_GND_PAD,
           "path_pour_4via_dc": "a DC resistance deck: no L reference",
           "path_twin_narrow": "validated.path_board takes the outline from the zones (x 0 to 10 mm) and C1's pads and "
                               "traces lie at x < 0, off the grid: ValueError the port's plus pads hold no copper cell"}


def _param(name: str, port: int = 0):
    return pytest.param(name, port, id=name if not port else f"{name}[{port}]")


def _reference(name: str, port: int = 0) -> tuple[float, str]:
    """(FastHenry's L (H), the deck it is from): the case's own, or its _fine deck's where that is recorded and moved
    FastHenry by more than FINE_MOVE (deck_references.reference); a second port's, the deck's L matrix's diagonal."""
    if port:
        return REFS[name]["reference_matrix_h"][port][port], f"{name} L[{port}][{port}]"
    return reference({n: c["reference_h"] for n, c in REFS.items()}, name)


def _deck(case: dict, port: int = 0):
    """The deck solved whole: whole_board(path_board(case)) over its spec and cavities, its port `port` (the first,
    C1's, by default, as the plane run classifies it: _path_ports, find_reliefs; the other decaps' pads left open), the
    body strip where the deck draws one, its far shorts."""
    board, spec, cavs, every, _, islands = _path_ports(case)
    ports, _ = paths.find_reliefs(board, spec, cavs, every[:len(case["geometry"]["ports"])], islands)
    shorts = tuple(window.Short((x * MM, y * MM), next(c.index for c in cavs if {c.upper, c.lower} == {la, lb}),
                                drill / 2 * MM + PLATING_DEFAULT_M)
                   for x, y, drill, la, lb in case["geometry"]["shorts"])
    return window.whole_board(path_board(case), spec, cavs, ports[port], "body" in case["geometry"], shorts)


# Audit 1's table (fix round 2, F1): the decks' tracks as the strict centre rule drew them, mm across at 0.1, 0.05 and
# 0.025 mm; each deck's track named by its case, net and width (mm)
AUDIT_TRACKS = {
    ("path_mixed_gnd_trace", "GND", 0.25): (0.20, 0.20, 0.25),
    ("path_mixed_rail_spokes_far", "GND", 0.25): (0.20, 0.20, 0.25),
    ("path_two_decaps", "VDD", 0.5): (0.40, 0.50, 0.50),
    ("path_bridge_split_plane", "VDD", 0.5): (0.40, 0.50, 0.50),
    ("path_both_nets", "VDD", 0.3): (0.40, 0.30, 0.30),
}
AUDIT_PITCHES_MM = (0.1, 0.05, 0.025)


def _across(wboard, wspec, net: str, x: float, y: float, along_x: bool, g: float) -> float:
    """The width (m) of `net`'s copper drawn on F.Cu across the lattice line through (x, y): its run of cells there."""
    grid = peec._grid(wboard, wspec, g)
    m, k = grid.nets.index(net), grid.names.index("F.Cu")
    xc, yc = (o + (np.arange(n) + 0.5) * g for o, n in ((grid.x0, grid.nx), (grid.y0, grid.ny)))
    if along_x:
        line, at = grid.lab[k, int(np.argmin(np.abs(xc - x))), :] == m, int(np.argmin(np.abs(yc - y)))
    else:
        line, at = grid.lab[k, :, int(np.argmin(np.abs(yc - y)))] == m, int(np.argmin(np.abs(xc - x)))
    lo = hi = at
    while lo > 0 and line[lo - 1]:
        lo -= 1
    while hi + 1 < line.size and line[hi + 1]:
        hi += 1
    return (hi - lo + 1) * g if line[at] else 0.0


@pytest.mark.parametrize("key", list(AUDIT_TRACKS))
def test_the_audit_tracks_are_drawn_at_their_width(key):
    """Audit 1's tracks, drawn on their decks (_deck) at 0.1, 0.05 and 0.025 mm and read across their middle: a width
    of n g (0.25 mm at 0.05 and 0.025, 0.5 and 0.3 mm at all three) is drawn n cells wide; 0.25 mm at 0.1 mm (2.5
    cells), off that lattice, is drawn 2 cells (its centres at +-0.05 mm; the half-open count). The strict centre rule
    drew them as AUDIT_TRACKS lists. Off the lattice a width is drawn under one cell, g, off (ruling R4.12: grid_pitch
    holds no width; what it costs is the offline convergence gate's, design §8.5)."""
    name, net, w = key
    case = REFS[name]
    wboard, wspec = _deck(case)
    tracks = [t for t in case["geometry"]["tracks"] if t[0] == net and t[1] == "F.Cu" and t[6] == w]
    assert tracks, key
    for g_mm, was in zip(AUDIT_PITCHES_MM, AUDIT_TRACKS[key]):
        for _, _, x0, y0, x1, y1, _ in tracks:
            if math.hypot(x1 - x0, y1 - y0) < 1.0:
                continue  # a stub (the T's short leg): no cross-section clear of its ends
            got = _across(wboard, wspec, net, (x0 + x1) / 2 * MM, (y0 + y1) / 2 * MM, y0 == y1, g_mm * MM)
            k = w / g_mm
            want = w if abs(k - round(k)) < 1e-9 else math.floor(k) * g_mm
            print(f"{name} {net} {w} mm at {g_mm} mm: drawn {got / MM:.3f} mm (strict rule {was} mm)")
            assert got == pytest.approx(want * MM, rel=1e-9), (key, g_mm, got)


def test_pad_over_own_pour_coarse_functions_depend():
    """Fix round 2, F2: path_pad_over_own_pour at 0.05 mm raised NotConverged (the true residual 1e9 after 400
    iterations) because two of its coarse functions coincide: hats on the one plaquette of the GND via disc's sliver
    past C1:2's left edge (F.Cu, x -1.475 mm, y -0.2 mm) carry the same three link currents, so the Galerkin A_c of
    the functions is singular (krylov._basis: the correction is taken on a basis of their span)."""
    from emsolver.pdn.plane.local import krylov

    wboard, wspec = _deck(REFS["path_pad_over_own_pour"])
    grid = peec._grid(wboard, wspec, peec.G_DEFAULT_M)
    sysm = peec._System(grid, peec._network(wboard, wspec, grid), 2 * math.pi * peec.F_FASTHENRY)
    cx, cy, lay, _ = krylov._coarse_space(sysm)
    ev = np.linalg.eigvalsh((cx.T @ cx + cy.T @ cy).toarray())
    assert ev[0] < 1e-12 * ev[-1] < ev[1]
    assert krylov._basis(cx, cy).shape[1] == lay.size - 1


def test_the_reference_rule():
    """design §8.2 (deck_references.reference): a case's reference is its _fine deck's value only where that is
    recorded and moved FastHenry by more than FINE_MOVE against the deck's own, the deck's own otherwise."""
    assert FINE_MOVE == 0.02
    assert reference({"a": 100.0}, "a") == (100.0, "a")
    assert reference({"a": 100.0, "a_fine": 101.9}, "a") == (100.0, "a")
    assert reference({"a": 100.0, "a_fine": 98.1}, "a") == (100.0, "a")
    assert reference({"a": 100.0, "a_fine": 102.1}, "a") == (102.1, "a_fine")
    assert reference({"a": 100.0, "a_fine": 97.9}, "a") == (97.9, "a_fine")
    assert reference({"a": 100.0, "b_fine": 50.0}, "a") == (100.0, "a")


def test_the_family_is_defined():
    """Every family deck and body deck scored here is a recorded reference, and every _fine deck defined in
    make_cases (LOCAL_FINE: Step 8's decks for the misses of round 2, the near spokes decks' among them) is its case's
    copper at fh_scale 0.5."""
    assert set(FAMILY) <= set(REFS) and set(BODY) <= set(REFS)
    defs = {c["name"]: c for _, cs in mc.SECTIONS for c in cs}
    assert {"path_mixed_rail_spokes_fine", "path_rail_spokes_in_fill_fine"} <= {c["name"] for c in mc.LOCAL_FINE}
    for name in (c["name"].removesuffix("_fine") for c in mc.LOCAL_FINE):
        fine = defs[f"{name}_fine"]
        assert fine["fh_scale"] == 0.5
        assert {k: v for k, v in fine.items() if k not in ("name", "what", "fh_scale", "same_deck")} == \
            {k: v for k, v in defs[name].items() if k not in ("name", "what", "same_deck")}, name


@pytest.mark.parametrize(("name", "port"), [_param(n) for n in GATED_FAMILY + BODY] + [_param(n, p) for n, p in PATHS])
def test_field_solver_on_the_decks(name, port):
    """field_l on the deck solved whole (_deck, at the port), at its grid_pitch, within TOL of FastHenry
    (_reference)."""
    case = REFS[name]
    wboard, wspec = _deck(case, port)
    want, ref = _reference(name, port)
    got = peec.field_l(wboard, wspec)
    print(f"{name} [{port}]: field {got * 1e12:.2f} pH, FastHenry ({ref}) {want * 1e12:.2f} pH, "
          f"{(got / want - 1) * 100:+.2f} %")
    assert abs(got / want - 1) <= TOL, (name, port, got, want)


@pytest.mark.parametrize("name", list(REFERENCE_LIMITED))
def test_reference_limited_decks(name):
    """Informative (R4.9, R4.14): the deck solved as test_field_solver_on_the_decks solves it and printed against the
    deck's own FastHenry and the reference rule's (_reference); reference-limited (REFERENCE_LIMITED names the solver
    study that shows it), so nothing is gated but the solve itself."""
    wboard, wspec = _deck(REFS[name])
    got = peec.field_solve(wboard, wspec)
    own = REFS[name]["reference_h"]
    want, ref = _reference(name)
    print(f"{name} (reference-limited, {REFERENCE_LIMITED[name]}): field {got.l * 1e12:.2f} pH in {got.iterations} "
          "iterations; "
          f"FastHenry {own * 1e12:.2f} pH ({(got.l / own - 1) * 100:+.2f} %), the rule's ({ref}) {want * 1e12:.2f} pH "
          f"({(got.l / want - 1) * 100:+.2f} %)")
    assert got.residual <= peec.RESID_TOL


@pytest.mark.parametrize("case", STUDY_GATED)
def test_solver_study_cases(case):
    """R4.9, R4.14: the solver studies' conforming cases. The case is built as the study built it
    (validation/solver_study.board) and field_l solved at LIVE_MM (0.1 and 0.05 mm); each level must reproduce the
    study's record (tools/fasthenry/solver_study.json, "field") to DRIFT, so a solver change that moves L fails here.
    The field solver's Richardson extrapolation (solver_study.verdict) from those two levels and the recorded finest
    (0.025 mm) must then be within TOL of FastHenry's from its conforming decks. The field's levels are this solver's
    drawing to the cell (test_solver_study: the conforming decks are the field grid)."""
    doc = study.recorded()
    for g_mm in LIVE_MM:
        entry = doc["field"][f"{case}_g{study._tag(g_mm)}"]
        got = peec.field_l(*study_board(case), g_mm * MM) * 1e12
        print(f"{case} at {g_mm:g} mm: field {got:.6f} pH, recorded {entry['l_ph']:.6f} pH "
              f"({got / entry['l_ph'] - 1:+.1e})")
        assert abs(got / entry["l_ph"] - 1) <= DRIFT, (case, g_mm, got, entry["l_ph"])
        entry["l_ph"] = got
    row = study.verdict(doc)[case]
    fh, field = row["fasthenry"]["value"], row["field"]["value"]
    assert fh is not None and field is not None, row
    levels = ", ".join(f"{v:.2f}" for v in row["field"]["levels"])
    print(f"{case}: field {field:.2f} pH (levels {levels} at {', '.join(f'{v:g}' for v in study.FIELD_MM)} mm, the "
          f"last recorded), FastHenry {fh:.2f} pH (extrapolated), {(field / fh - 1) * 100:+.2f} %")
    assert abs(field / fh - 1) <= TOL, (case, field, fh)


@pytest.mark.parametrize("name", list(UNBUILT))
def test_unbuilt_cases_say_why(name):
    """The path cases not built here (UNBUILT) fail as UNBUILT says, and no other path case with an L reference is
    left out of the gate set."""
    case = REFS[name]
    if name == "path_pour_4via_dc":
        assert case["reference_h"] is None and case["reference_r_ohm"] > 0
    elif name == "path_twin_narrow":
        wboard, wspec = _deck(case)
        x0 = wspec.bbox[0]
        assert max(p[4] for p in case["geometry"]["pads"] if p[0] == "C1") * MM < x0
        grid = peec._grid(wboard, wspec, peec.grid_pitch(wboard, wspec))
        with pytest.raises(ValueError, match="hold no copper cell"):
            peec._network(wboard, wspec, grid)
    else:
        with pytest.raises(ValueError, match="R1: the window holds no GND pad"):
            _deck(case)
    paths_with_l = {c["geometry"]["name"] for c in DOC["path_cases"] if c.get("reference_h") is not None}
    assert paths_with_l <= set(FAMILY) | {n for n, _ in PATHS} | set(REFERENCE_LIMITED) | set(UNBUILT)
