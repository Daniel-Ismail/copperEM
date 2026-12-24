"""The local field solve on the FastHenry decks (plate-field-solve plan Task 4 Step 7; design
2026-12-23-plate-field-solve §8.2): peec.field_l alone, each deck of the family solved whole (its own copper, its far
shorts, no window: window.whole_board), within 5 % of FastHenry.

- The family: every relief and fill deck (path_mixed_rail_spokes, its far variant and the two fill decks), the five
  plate-pad decks, path_on_plate_gnd_vias and path_on_plate_via_in_pad, at their grid_pitch, no body strip; and the
  body decks (make_cases LOCAL_BODY, "body": C1) whose reference is recorded (not in make_cases.PENDING), with it.
- The two do not share a discretisation (the decks' non-uniform planes against a uniform grid), so a miss is first
  checked against the deck's own convergence (Step 8): the deck is defined again at fh_scale 0.5 (<case>_fine, make_cases
  LOCAL_FINE). Once that is recorded and FastHenry moved by more than 2 % (deck_references.FINE_MOVE), the finer value
  is the case's reference. The 5 % is not widened.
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
BODY = [c["name"] for c in mc.LOCAL_BODY if c["name"] not in mc.PENDING]

# Step 8, the decks' convergence first: the field solve (g 0.05 mm, 4 cores; Task 4 report, round 2) missed these by
# more than 5 %; each has its <case>_fine deck (make_cases LOCAL_FINE) defined and pending. A case's mark comes off by
# itself once its _fine deck is recorded: the case then passes or fails the gate. Its own grid's convergence:
# path_plate_pad_p4 929.97 pH at g 0.1 mm, 909.58 at 0.05 (-2.2 %); p4_via_in2 847.29 and 830.09 (-2.0 %).
MISSED = {
    "path_mixed_rail_spokes": "+6.32 % (504.17 against 474.20 pH)",
    "path_mixed_rail_spokes_far": "+8.88 % (1190.68 against 1093.58 pH)",
    "path_rail_spokes_in_fill": "+6.32 % (504.17 against 474.20 pH)",
    "path_rail_spokes_far_in_fill": "+8.88 % (1190.68 against 1093.58 pH)",
    "path_plate_pad_p3": "+14.82 % (675.35 against 588.20 pH)",
    "path_plate_pad_p4": "+24.74 % (909.58 against 729.21 pH)",
    "path_plate_pad_p4_via_in2": "+59.02 % (830.09 against 522.01 pH)",
}


def _param(name: str):
    if name not in MISSED:
        return name
    fine = f"{name}_fine"
    return pytest.param(name, marks=pytest.mark.xfail(
        fine not in REFS, strict=True, reason=f"Step 8: {MISSED[name]} (5 % allowed); the deck's convergence awaits "
                                              f"{fine}"))


def _reference(name: str) -> tuple[float, str]:
    """(FastHenry's L (H), the deck it is from): the case's own, or its _fine deck's where that is recorded and moved
    FastHenry by more than FINE_MOVE (deck_references.reference)."""
    return reference({n: c["reference_h"] for n, c in REFS.items()}, name)


def _deck(case: dict):
    """The deck solved whole: whole_board(path_board(case)) over its spec and cavities, its first port (C1's, as the
    plane run classifies it: _path_ports, find_reliefs), the body strip where the deck draws one, its far shorts."""
    board, spec, cavs, every, _, islands = _path_ports(case)
    ports, _ = paths.find_reliefs(board, spec, cavs, every[:len(case["geometry"]["ports"])], islands)
    shorts = tuple(window.Short((x * MM, y * MM), next(c.index for c in cavs if {c.upper, c.lower} == {la, lb}),
                                drill / 2 * MM + PLATING_DEFAULT_M)
                   for x, y, drill, la, lb in case["geometry"]["shorts"])
    return window.whole_board(path_board(case), spec, cavs, ports[0], "body" in case["geometry"], shorts)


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
    drew them as AUDIT_TRACKS lists. At 0.05 mm, every track of the deck is within the pitch rule's WIDTH_TOL."""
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
    assert all(abs(d.error) <= peec.WIDTH_TOL for d in peec.drawn_widths(wboard, wspec, peec.G_DEFAULT_M)), key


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
    """Every family deck and body deck scored here is a recorded reference, and every missed deck's _fine deck is
    defined in make_cases (LOCAL_FINE, fh_scale 0.5, the same copper)."""
    assert set(FAMILY) <= set(REFS) and set(BODY) <= set(REFS)
    defs = {c["name"]: c for _, cs in mc.SECTIONS for c in cs}
    for name in MISSED:
        fine = defs[f"{name}_fine"]
        assert fine["fh_scale"] == 0.5
        assert {k: v for k, v in fine.items() if k not in ("name", "what", "fh_scale", "same_deck")} == \
            {k: v for k, v in defs[name].items() if k not in ("name", "what", "same_deck")}, name


@pytest.mark.parametrize("name", [_param(n) for n in FAMILY + BODY])
def test_field_solver_on_the_decks(name):
    """field_l on the deck solved whole (_deck), at its grid_pitch, within TOL of FastHenry (_reference)."""
    case = REFS[name]
    wboard, wspec = _deck(case)
    want, ref = _reference(name)
    got = peec.field_l(wboard, wspec)
    print(f"{name}: field {got * 1e12:.2f} pH, FastHenry ({ref}) {want * 1e12:.2f} pH, {(got / want - 1) * 100:+.2f} %")
    assert abs(got / want - 1) <= TOL, (name, got, want)
