# Plate-pad flag Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Flag, with a CAUTION and never PASS, every plane-model port of a part with no body strip (more than two pads, an IC, a connector, a regulator with GND pins) that has a rail or reference pad lying on its plate on the mounting layer with no via of its own: the 2D model reads that form low.

Superseded in part by rulings T2.1-T2.6 (fix rounds): a pad on its plate is flagged whatever its vias; the Goal's, Review Focus 2's and Task 2's via exception no longer holds.

**Architecture:** A classifier like paths.find_reliefs (no node, branch or island changes): Port.plate_pads, a CAUTION note, a ports-row field, a NOT SIGNED OFF reason in report.verdict and a not-validated reason in results.validation_status, exactly as the relief form does. Four new FastHenry path decks record the miss as known-limit rows.

**Tech Stack:** Python engine (emsolver), shapely, pytest; FastHenry 3.0.1 (tools/fasthenry, validation only, never shipped).

**Spec:** this plan (small change; the diagnosis below is the design). Background: docs/superpowers/specs/2026-12-21-copper-path-ports-design.md (rule A, relief form) and the module docstring of engine/src/emsolver/pdn/plane/paths.py (Relief form).

## Diagnosis (measured 2026-12-23, FastHenry 3.0.1 at 100 MHz, path-deck generator, port across the pads)

A decap-like deck: F.Cu VDD plate and In1 GND plate 20 x 10 mm (gap 0.2 mm, the _path defaults, far short at (5, 0)); the
VDD pad 1 x 1 mm lying in the plate (no hole), its centre `pitch` mm left of the GND pad; the GND pad 1 x 1 mm at
(-1, 0) in a 0.12 mm clearance of the plate (hole (-1.62, -0.62, -0.38, 0.62)), two GND vias (drill 0.2, pad 0.4) at
(-1, +-0.25) into In1. 2D = validated.path_l (no body strip, validated._deck_branch):

| pitch (mm) | FastHenry (pH) | 2D (pH) | 2D error |
|---|---|---|---|
| 1.12 | 384.24 | 327.4 | -14.8 % |
| 2 | 462.39 | 327.4 | -29.2 % |
| 3 | 588.20 | 327.4 | -44.3 % |
| 4 | 729.21 | 327.4 | -55.1 % |

The 2D reads the same at every pitch: it has no term for the plate copper between a pad lying on its plate and where
the return current enters the planes. The thermal spokes are not the cause: path_mixed_rail_spokes with its relief
removed (pad solid in the plate) is the pitch-2 row, FastHenry 462.39 against the relief's 474.20.
A two-pad part carries its body strip (branch.py _body_h: L'(w, h_s) x pad pitch) in every real run, which more than
covers it: 2D with the strip 511.7 / 656.5 / 821.1 / 985.7 pH, +33 to +42 % above FastHenry. A part with more than two
pads has no body strip (its pins are tied ideally, the FastHenry multi-pin convention), so it reads low and nothing
flags it today unless the pad is on a thermal relief.

## Global Constraints

- Every commit authored and committed as Daniel-Ismail <57634463+Daniel-Ismail@users.noreply.github.com>; no Co-Authored-By, Claude-Session or any other trailer; no mention of Claude, Anthropic or AI anywhere (code, docs, commits).
- Never widen a validation tolerance; a known-optimistic model never yields PASS.
- The classifier changes no port's nodes, branches or islands: every Z, golden and number stays as it is except the new fields, notes and verdict reasons.
- Two-pad parts (exactly two pads, one on spec.net and one on spec.ref_net: _body_h's rule) are never flagged by this rule. The relief rule (find_reliefs) is unchanged.
- FastHenry is MIT-licensed for internal noncommercial use only: it stays a validation tool under tools/, its source and binary never committed or shipped.

## Review Focus

1. A part with pads only on the rail (a 0R link, rule A, Kria's R161/R162/R156): its return enters under its pad, so it is not flagged.
2. A multi-pin part whose rail pins all have vias in their pads: not flagged (the multi-pin FastHenry cases gate that form).
3. A multi-pin part with one rail pin on the plate without a via and other rail pins with vias: flagged (conservative).
4. A pad already flagged as a relief: named once, as a relief only (no second note for the same pad).
5. A reference-net pad of a multi-pin part lying on a reference plate on the mounting layer with no via: flagged like a rail pad.

---

### Task 1: FastHenry known-limit decks for the plate-pad form

**Files:**
- Modify: `tools/fasthenry/make_cases.py` (a list PATH_PLATE_PAD of four `_path` cases, appended to PATH_CASES)
- Modify: `engine/src/emsolver/pdn/mount_l_cases.json` (their solved entries, written by the generator)
- Modify: `tools/fasthenry/README.md`, `validation/README.md` (their rows, known limit)
- Modify: `engine/src/emsolver/pdn/plane/paths.py` (PLATE_PAD_MISS, plate_pad_miss())
- Test: `validation/test_path_cases.py`

**Interfaces:**
- Produces: `paths.PLATE_PAD_MISS: dict[str, float]` (case name -> 2D error, the measured value to 4 decimals), `paths.plate_pad_miss() -> str` ("path_plate_pad_p112 -14.8 %, ..." as relief_miss formats it).

- [ ] **Step 1:** Add the four cases, names and pitches exactly: `path_plate_pad_p112` (1.12), `path_plate_pad_p2` (2.0), `path_plate_pad_p3` (3.0), `path_plate_pad_p4` (4.0); copper as the Diagnosis deck: zones `[["VDD", "F.Cu", -10, -5, 10, 5], ["GND", "In1.Cu", -10, -5, 10, 5]]`, holes `[["F.Cu", -1.62, -0.62, -0.38, 0.62]]`, no tracks, pads `_decap("C1", (-1 - pitch, 0), (-1, 0), (1.0, 1.0))`, vias `[["GND", -1, y, 0.2, 0.4, "F.Cu", "In1.Cu"] for y in (-0.25, 0.25)]`, `**C1`; each description says it is a known limit of the plate-pad form. The comment above the list carries the Diagnosis table's meaning in two or three lines.
- [ ] **Step 2:** Record them: `python3 tools/fasthenry/make_cases.py --run --only path_plate_pad_p112 path_plate_pad_p2 path_plate_pad_p3 path_plate_pad_p4 --jobs 4` (about 12 minutes; run it in the background while doing Step 3). Expected solved L within 0.01 pH of 384.24, 462.39, 588.20, 729.21 pH (the Diagnosis runs used the same generator code; a different value means the deck differs: stop and report).
- [ ] **Step 3:** In validation/test_path_cases.py make them known limits beside the relief rows: `KNOWN_LIMIT` holds both forms; a new `test_plate_pad_form_is_a_known_limit` asserts for each of the four: err > TOL_CASE, l2d < ref, l2d / ref - 1 == approx(paths.PLATE_PAD_MISS[name], abs=TOL_RELIEF_MISS); and, with the body strip kept (path_z's chain without validated._deck_branch, a helper in validated.py), 2D >= FastHenry on each (the two-pad rationale: they are not flagged). test_relief_form_is_a_known_limit keeps asserting the relief classifier flags exactly the four relief decks (the new decks' C1 is a two-pad part: neither rule flags it). Gated rows, counts and means unchanged.
- [ ] **Step 4:** Fill PLATE_PAD_MISS from the measured rows; README rows (tools/fasthenry/README.md table and its known-limit sentence; validation/README.md path section). Regenerate any derived file the drift tests compare (plane_cases.json generator) if they cover path rows.
- [ ] **Step 5:** Run `pytest -q validation/test_path_cases.py` (PASS) and commit.

### Task 2: The classifier, notes, rows and verdict

**Files:**
- Modify: `engine/src/emsolver/pdn/plane/ports.py` (Port.plate_pads)
- Modify: `engine/src/emsolver/pdn/plane/paths.py` (find_plate_pads; module docstring section "Plate-pad form")
- Modify: `engine/src/emsolver/pdn/plane/run.py` (call after find_reliefs; _port_rows "plate_pads")
- Modify: `engine/src/emsolver/results.py` (PORT_FIELDS, plate_pad_held, validation_status), `engine/src/emsolver/report.py` (verdict reasons)
- Modify: `docs/rpc.md` (ports row field, hold reason)
- Test: `engine/tests/test_plane_paths.py` (or the file holding find_reliefs' tests), `engine/tests/test_report.py` / the verdict tests, `engine/tests/test_results.py`

**Interfaces:**
- Consumes: paths._Ctx, paths._plate_at (as find_reliefs uses them), Port.relief.
- Produces: `Port.plate_pads: tuple[str, ...] = ()` (pad numbers); `paths.find_plate_pads(board: Board, spec: RailSpec, cavities: list[Cavity], ports: list[Port]) -> tuple[list[Port], list[Note]]`; ports row key `"plate_pads"` (list of pad numbers, present only when non-empty, like "relief"); `results.plate_pad_held(refs) -> str`.

Rule: a port is in the plate-pad form when its part (board.pads of port.ref) has at least one pad on spec.net and one on spec.ref_net, is not a two-pad part (exactly two such pads, one per net: _body_h's rule), and has a pad q of spec.net or spec.ref_net with port.layer in q.layers that lies on a plate of its net on that layer (_plate_at) with no via of q's net whose centre lies inside q's copper (geometry.pad_polygon), q not already in Port.relief.

Copy (exact):
- note (CAUTION): `f"{port.name} ({port.kind}): its {net} {'pad' if one else 'pads'} {nums} {'lies' if one else 'lie'} on the {net} plate on {layer} with no via of {'its' if one else 'their'} own and the part has no body strip: the 2D model leaves out the plate copper from such a pad to where the return current enters the planes and reads that form low against FastHenry ({plate_pad_miss()}), so the rail is not signed off on it"` (one clause per net, joined with " and " as find_reliefs does).
- `plate_pad_held(["U1"])` -> `"U1 has a pad on its plate with no via of its own"`; two or more refs -> `"U1, J2 have pads on their plates with no via of their own"`.
- verdict NOT SIGNED OFF reason, after the relief reason: `f"{plate_pad_held(refs)}, a form the 2D model reads low against FastHenry ({plate_pad_miss()})"`; validation_status reason `f"PDN {net}: {plate_pad_held(refs)}"`. FAIL stays FAIL.

- [ ] **Step 1: Write the failing tests** (names and assertions): `test_plate_pad_multi_pin_rail_pin_on_plate_flagged` (a 3-pad part: VDD pin on the F.Cu VDD plate with no via, two GND pins with vias into In1: plate_pads == ("<vdd pin number>",), one CAUTION note containing "no body strip" and plate_pad_miss()); `test_plate_pad_two_pad_part_not_flagged` (the same copper as a two-pad decap: no flag, no note); `test_plate_pad_link_not_flagged` (a 0R link, pads only on the rail: no flag); `test_plate_pad_pin_with_via_in_pad_not_flagged`; `test_plate_pad_mixed_pins_flagged` (Review Focus 3); `test_plate_pad_relief_pad_named_once` (Review Focus 4: the relief note only); `test_plate_pad_ref_pin_on_ref_plate_flagged` (Review Focus 5); `test_plate_pad_row_and_verdict` (a PdnResult ports row with "plate_pads" -> verdict NOT SIGNED OFF with the exact reason when it would pass, FAIL when it fails; validation_status not validated with the exact reason); `test_plate_pad_changes_no_z` (Z_board of a flagged board identical before and after the classifier).
- [ ] **Step 2:** Run them: FAIL (find_plate_pads not defined).
- [ ] **Step 3:** Implement as the Interfaces and Rule say; module docstring section in paths.py citing the Diagnosis numbers and that two-pad parts carry the body strip; docs/rpc.md.
- [ ] **Step 4:** Run the new tests, then `pytest -q engine/tests` and `pytest -q validation` (all PASS; goldens unchanged). Run the Kria tests (`pytest -q engine/tests/test_kria_k26.py`); if a Kria port is flagged, regenerate with `EMSOLVER_REGEN_KRIA=1`, report which port and pad, and update docs/kria-k26-plane-model.md where it lists flagged ports. Run `ruff check` on changed files (no new findings).
- [ ] **Step 5:** Commit.
