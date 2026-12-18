# Focused 3D Net View Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A "3D view" tab that shows one rail (optionally a board region) as exploded copper sheets, vias and decap
loops coloured by solved results, backed by two engine additions: a DC solve of the return net and a
geometry-computed decap mounting inductance.

**Architecture:** The engine gains `dc/return_net.py` (return solve, run inside the existing DC job),
`pdn/mounting.py` (mounting geometry + closed-form L, self-validating against a reference table) and `view3d.py`
(one compact, clipped, capped scene payload per call). The app gains `src/view3d/` (three.js scene built by pure,
GPU-free functions, plus the tab component), a Board-tab Region tool, and two per-rail switches in setup.

**Tech Stack:** Python 3 (numpy, scipy, shapely) engine sidecar; Tauri 2 + React 19 + TypeScript + zustand app;
three.js (new, exact-pinned); pytest, vitest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-14-focused-3d-view-design.md` (approved by Daniel 2026-12-16). Read it
before any task; section numbers below (§) refer to it.

## Global Constraints

- Branch `view3d` from main (365c56b). Do not touch `kicad-plugin/` or the launcher (PR #4 owns them).
- Anti-goal (§1): nothing in the 3D view that the engine did not compute. Unvalidated / stale states shown exactly as
  in the Board tab.
- Sign-off rulings (§6.2, §6.4): a rail's budget = rail drop + GND rise from **its own** return only. ESL = body ESL
  (confirmed as today) + computed mounting L, which counts as confirmed only while the mounting-L validation cases
  pass.
- If "Include GND return in budget" is on and the return solve cannot run: verdict NOT SIGNED OFF with the reason.
  Never fall back silently.
- Old projects: both switches absent in the TOML = off, and results are bit-for-bit today's. New projects are
  written with both on.
- Scene payload cap: 25 MB encoded; J grids at most 512 x 512 per layer; simplification tolerance never coarser than
  0.05 mm.
- Performance: DC job with the return solve at most 2x today's on `examples/demo` 8-layer board; 3D scene under
  300 k triangles typical, 60 fps orbit at 1920x1080, first frame under 1.5 s after the payload arrives.
- Decap loop search stops at 10 mm; beyond it: "not locally connected", flat default ESL with a warning.
- Mounting-L validation target: within 20 % of the reference on every case.
- UI rules (project memory em-solver-ui.md): fixed docked shell, no page scroll, KiCad layer colours from
  `theme/layers.ts`, background `#001023`, existing theme tokens only.
- `three` pinned to an exact version, added to THIRD_PARTY_NOTICES with its MIT licence text.
- Units on the wire: mm, A, V, H; arrays base64 float32 as `j_a_per_mm` today (`rpc._b64`).
- Every new finding has a "why" and a "fix" (existing `findings._make`).

## Review Focus

1. A load or source with **no pad on the reference net** (returns through a connector or a different GND name): the
   return solve is skipped with a warning naming the part; with the budget switch on, NOT SIGNED OFF. (Task 3)
2. **Odd decap mounts**: via-in-pad, a via shared by two decaps, a decap on the bottom side, a decap whose via is
   11 mm away: each gets a sensible L or the named "not locally connected" fallback, never a crash or 0 pH. (Task 5)
3. **A region with no rail copper** (or zero area, or off the board): the scene call answers with an empty-scene
   reason and the tab shows a message, not a blank canvas. (Tasks 8, 11)
4. **A rail with no plane pair** (rail only on tracks): mounting L unavailable with the reason, PDN unchanged,
   3D view still shows copper, vias and current. (Tasks 5, 7, 8)
5. **Stale or evicted DC result / WebGL context lost**: current colouring greyed with "re-run to update" when stale;
   an evicted job (RESULT_GONE 1004) shows "run DC again"; a lost GL context rebuilds the scene on restore. (Tasks 11, 12)

---

## File structure

Engine (`engine/src/emsolver/`):
- `project.py` (modify): two rail switches and the `[view3d]` table.
- `dc/return_net.py` (create): return rail construction and solve.
- `dc/combined.py` (create): combined GND rise from several rails' return results.
- `pdn/mounting.py` (create): mounting geometry, closed-form L, validation self-check.
- `pdn/elements.py`, `pdn/decap_detect.py`, `pdn/run.py` (modify): per-part L, split ESL.
- `findings.py`, `report.py` (modify): new findings, verdict rule, report lines.
- `view3d.py` (create): scene payload.
- `rpc.py` (modify) and `docs/rpc.md`: `dc.result.return`, `dc.gnd_combined`, `view3d.scene`, decap mount fields.
Validation: `validation/mount_l_cases.json`, `validation/test_mount_l.py`, `tools/fasthenry/` (reference generator).

App (`app/src/`):
- `engine/types.ts`, `engine/rpc.ts`, `engine/fakeTransport.ts`, `engine/decode.ts` (modify): new wire types/calls.
- `store/store.ts` (modify): `view3d` slice, rail switches, `'view3d'` tab, `'region'` tool.
- `view3d/scene.ts`, `view3d/colors.ts`, `view3d/controls.ts`, `view3d/pick.ts` (create, pure, unit-tested).
- `view3d/Scene3D.tsx`, `view3d/Toolbar3D.tsx`, `view3d/Layers3D.tsx` (create): the tab.
- `shell/Tabs.tsx` (modify): replace the disabled `fields` tab with `view3d` "3D view".
- `board/BoardView.tsx`, `board/overlays/ContextMenu.tsx`, `shell/Toolbar.tsx` (modify): Region tool.
- `panels/AnalysisSetup.tsx`, `views/PdnView.tsx`, `panels/RunQuality.tsx`, `panels/SelectionPanel.tsx` (modify).

---

### Task 1: Project settings for the rail switches and the 3D view

**Files:**
- Modify: `engine/src/emsolver/project.py`
- Test: `engine/tests/test_project_io.py`

**Interfaces:**
- Produces: `RailSpec.gnd_in_budget: bool = False`, `RailSpec.computed_mount_l: bool = False` (TOML keys
  `gnd_in_budget`, `computed_mount_l`, written only when true); both in `RailSpec.settings()`.
  `Project.view3d: dict` from an optional `[view3d]` table with keys `rail: str`, `region_mm: [x0,y0,x1,y1] | absent`,
  `z_scale: float`, `show: {current, return, loops: bool}`, `return_mode: "rail" | "all"`, `peeled: [str]`;
  `save_project(..., view3d: dict | None = None)` writes it. Unknown keys in `[view3d]` are ignored (the app owns it).
  Project `version` stays 1.

- [ ] **Step 1: Failing tests** `test_old_project_switches_default_off` (load a version-1 file without the keys:
  both False, `settings()` has `"gnd_in_budget": False, "computed_mount_l": False`),
  `test_switches_round_trip` (save with True, reload, True; saved TOML contains `gnd_in_budget = true`),
  `test_view3d_round_trip` (dict above survives save/load), `test_view3d_bad_types_rejected` (`z_scale = "x"` raises
  `ProjectError` naming `view3d.z_scale`), `test_old_project_saves_byte_identical` (load + save of an existing fixture
  without the new keys writes the same bytes).
- [ ] **Step 2:** `pytest engine/tests/test_project_io.py -k "switch or view3d or byte_identical"`: FAIL.
- [ ] **Step 3:** Implement in `project.py` (parse with `_num`-style checks; `rail_spec_from_dict` reads the booleans,
  rejecting non-bool with a message naming the rail).
- [ ] **Step 4:** Same command: PASS; then `pytest engine/tests/test_project_io.py engine/tests/test_rpc.py`: PASS.
- [ ] **Step 5:** Commit `engine: rail switches gnd_in_budget / computed_mount_l and [view3d] project table`.

### Task 2: Return-net DC solve

**Files:**
- Create: `engine/src/emsolver/dc/return_net.py`
- Test: `engine/tests/test_return_net.py`, `validation/test_dc_closed_form.py` (add one case)

**Interfaces:**
- Consumes: `run_dc(board, rail, h0, budget_v, progress) -> DcResult`, `Rail`, `Terminal` (dc/network.py, dc/run.py).
- Produces:
  ```python
  @dataclass(frozen=True)
  class ReturnResult:
      net: str                      # the reference net solved
      dc: DcResult                  # solved as a rail on the reference net (see sign note)
      load_rise_v: dict[str, float] # per sink ref: worst GND rise at its reference pads, V (>= 0)
      pad_rise_v: dict[str, float]  # "U1.B2" -> V
  def return_rail(board: Board, spec: RailSpec) -> tuple[Rail | None, str | None]  # (rail, reason if impossible)
  def run_return(board: Board, spec: RailSpec, h0: float | None = None,
                 progress: Callable[[dict], None] | None = None) -> tuple[ReturnResult | None, str | None]
  ```
- Sign note (decided): the return network is linear and symmetric, so solving `Rail(net=ref_net,
  source=Terminal(source_ref, voltage=0.0), sinks=[same refs, same currents])` gives potentials of opposite sign to
  the physical return. Report `load_rise_v = dc.solution.load_drops` (magnitudes) and **negate** every
  `ViaSegment.current` and every `j` sign convention where a direction is exposed, so arrows show physical return
  flow (load to source). `j` grids are magnitudes already; leave them.
- `return_rail` reason text: `"{ref} has no pad on net '{ref_net}': the return path cannot be solved"` (first
  offending part, source checked first).

- [ ] **Step 1: Failing tests**
  - `test_strip_return_rise_matches_ir` (fixture: one GND strip 50 mm x 5 mm, 35 um Cu, source pad one end, load the
    other, 2 A: `load_rise_v["U1"] == pytest.approx(2 * rho * L / (w * t), rel=0.01)` using `rho_at(20)`).
  - `test_return_via_currents_point_load_to_source` (2-layer fixture with one GND via between load and source:
    via current sign is from the load's layer toward the source's layer).
  - `test_missing_reference_pad_names_part` (load with no GND pad: `run_return` returns `(None, reason)` with the ref
    and net in `reason`).
  - `test_return_converges_like_rail` (`ReturnResult.dc.converged` True on the demo board's +3V3 rail).
  - validation case `test_return_strip_closed_form` mirroring the strip test in `validation/`.
- [ ] **Step 2:** `pytest engine/tests/test_return_net.py`: FAIL (module missing).
- [ ] **Step 3:** Implement `dc/return_net.py` reusing `run_dc` unchanged.
- [ ] **Step 4:** `pytest engine/tests/test_return_net.py validation/test_dc_closed_form.py`: PASS.
- [ ] **Step 5:** Commit `engine: DC solve of the return (reference) net`.

### Task 3: Return in the DC job, budget rule, findings, report

**Files:**
- Modify: `engine/src/emsolver/rpc.py` (`m_dc_run`, `m_dc_result`, `m_report_export`), `findings.py`, `report.py`,
  `docs/rpc.md`
- Test: `engine/tests/test_rpc.py`, `engine/tests/test_findings.py`, `engine/tests/test_report.py`,
  `engine/tests/test_perf.py`

**Interfaces:**
- Consumes: Task 1 switches, Task 2 `run_return`.
- Produces:
  - The DC job always runs the return solve after the rail solve (progress steps continue: `"phase": "return"`). Its
    failure never loses the rail result.
  - `dc.result` adds `"return": null | {"net", "converged", "delta", "h_mm", "grid": {...same shape as rail...},
    "j_a_per_mm": [b64], "load_rise_v", "pad_rise_v", "vias": [same shape as rail vias, physical direction],
    "warnings"}` and `"return_error": null | str`, and `"budget_mode": "rail" | "rail+return"`,
    `"load_total_v": {ref: rail drop + own rise}` (only when the switch is on and the return solved).
  - `passed` with the switch on = every load's `load_total_v` <= budget; with the switch on and `return_error`:
    `passed = None` (not evaluated).
  - `report.verdict(..., return_error: str | None, budget_mode: str)`: NOT SIGNED OFF reason
    `"GND return not solved: {return_error}"` when the switch is on and the return failed.
  - Findings: `GND-RISE` (fail) for each load that passes on rail drop alone but fails with its own rise; why names the
    two parts in mV; fix: "add GND vias near {load} / widen the GND path / move the load's GND pins onto the plane".
    Existing `VIA-CURRENT` also runs on return vias with "(return)" in the title. Rule ids follow the existing
    upper-case dash style (the spec's `GND_RISE` etc. are written `GND-RISE`, `GND-RISE-COMBINED`, `DECAP-LOOP-HIGH`,
    `PLANE-NOT-ADJACENT`).
  - `report.export`'s rail-settings check now includes the two switches, so a DC job run with one setting is rejected
    for a report with the other (message names the key).
  - Report: drop table gets "GND rise" and "Total" columns; header line states the budget mode.

- [ ] **Step 1: Failing tests**: `test_dc_result_has_return_block` (demo board: `return` not null, `return_error`
  null, return vias count > 0), `test_switch_off_keeps_todays_numbers` (switch off: `max_drop_v`, `passed`,
  `load_drops`, findings list equal to a pre-change golden captured from main for the demo project, stored as a
  fixture JSON in this step), `test_switch_on_budget_uses_total` (fixture where rail drop 2.5 % + rise 1 % with a 3 %
  budget: `passed` False and one `GND-RISE` finding), `test_switch_on_return_missing_not_signed_off` (verdict word
  `"NOT SIGNED OFF"`, reason contains `"GND return not solved"`), `test_return_failure_keeps_rail_result`
  (monkeypatch `run_return` to raise: `dc.result` still returns rail data, `return_error` set),
  `test_dc_job_with_return_time` in `test_perf.py` (8-layer demo: job time <= 2 x the rail-only time measured in the
  same test).
- [ ] **Step 2:** Run those tests: FAIL.
- [ ] **Step 3:** Implement. If the perf test fails, factorize once per mesh size (scipy `splu`/`factorized` on the
  reduced matrix in `network._solve_spd`'s direct branch) and reuse it for the return solves of later rails on the
  same board; keep the iterative branch as is.
- [ ] **Step 4:** `pytest engine/tests validation`: PASS (full engine suite: this task touches the DC job everyone
  uses).
- [ ] **Step 5:** Update `docs/rpc.md` for `dc.result`; commit `engine: return solve in the DC job, GND-in-budget rule, GND-RISE`.

### Task 4: Combined GND rise across rails

**Files:**
- Create: `engine/src/emsolver/dc/combined.py`
- Modify: `rpc.py` (`m_dc_gnd_combined`), `findings.py`, `docs/rpc.md`
- Test: `engine/tests/test_combined.py`

**Interfaces:**
- Consumes: kept DC jobs (Task 3) by id.
- Produces: `combine_returns(results: dict[str, ReturnResult]) -> Combined` with `load_rise_v: dict[str, float]`
  (per load ref of every included rail), `grid`, `j: list[np.ndarray]` on the **finest** grid among inputs
  (others resampled by bilinear interpolation of potential, then J recomputed from the summed potential),
  `included: list[str]`. RPC `dc.gnd_combined {board_id, job_ids: [str]} -> {"included", "skipped":
  [{"rail", "reason"}], "load_rise_v", "grid", "j_a_per_mm", "findings"}`; jobs with no return or another board go
  in `skipped`. Finding `GND-RISE-COMBINED` (warning, info only, never in any verdict) when a load's combined rise
  > 50 % of its rail's budget.

- [ ] **Step 1: Failing tests**: `test_superposition_equals_joint_solve` (two rails on one GND fixture: combined
  rise at each load within 1 % of a single solve with both rails' sinks), `test_finest_grid_wins`,
  `test_skipped_rail_named` (a job without a return lands in `skipped` with reason), `test_combined_never_in_verdict`
  (verdict unchanged by a `GND-RISE-COMBINED` finding).
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** `pytest engine/tests/test_combined.py engine/tests/test_report.py`: PASS.
- [ ] **Step 5:** Commit `engine: combined GND rise across rails (info finding)`.

### Task 5: Decap mounting geometry

**Files:**
- Create: `engine/src/emsolver/pdn/mounting.py` (geometry half)
- Test: `engine/tests/test_mounting_geometry.py`, fixtures in `engine/tests/data/mount_*.kicad_pcb`

**Interfaces:**
- Produces:
  ```python
  @dataclass(frozen=True)
  class PadMount:
      pad: str                         # "C12.1"
      net: str
      escape_m: float                  # copper path length pad edge -> via centre (0 for via-in-pad)
      escape_width_m: float            # narrowest track width on the path (pad width if 0 length)
      vias: tuple[int, ...]            # board.vias indices reaching the target plane layer
      path_mm: tuple[tuple[float, float, float], ...]  # 3D polyline for the view: pad centre -> via -> plane z
  @dataclass(frozen=True)
  class MountGeometry:
      ref: str
      side_layer: str                  # mounting copper layer
      rail: PadMount; ret: PadMount
      plane_layers: tuple[str, str]    # (rail plane, reference plane) as used by pdn.find_plane
      depth_m: float                   # mounting layer to the nearer plane (Stackup.z_between)
      pair_h_m: float                  # mounting layer to the farther plane of the pair
  def mount_geometry(board: Board, ref: str, net: str, ref_net: str,
                     plane_layers: tuple[str, str] | None) -> tuple[MountGeometry | None, str | None]
  ```
- Search rule (§6.4): from each pad, walk tracks/arcs of that net touching it (graph on shared endpoints within
  1 um or inside the pad polygon), stop at the first via (or plated hole) whose layers include the target plane
  layer; vias whose centre lies inside the pad polygon are via-in-pad (escape 0). Search cut at 10 mm path length:
  reason `"not locally connected: no via to {layer} within 10 mm of {pad}"`. A via shared with another decap is
  allowed (both use it). `plane_layers is None` -> `(None, "no plane pair for this rail")`.

- [ ] **Step 1: Failing tests** with small hand-written board fixtures: `test_via_in_pad_zero_escape`,
  `test_short_escape_length` (1.0 mm track: `escape_m == approx(1.0e-3 - pad_half_len, abs=1e-5)`),
  `test_bottom_side_decap_uses_bottom_depth` (depth from B.Cu), `test_far_via_not_locally_connected` (11 mm),
  `test_shared_via_both_decaps`, `test_no_plane_pair_reason`, `test_two_vias_per_pad_listed`.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** `pytest engine/tests/test_mounting_geometry.py`: PASS.
- [ ] **Step 5:** Commit `engine: decap mounting geometry (pad, escape, vias, plane pair)`.

### Task 6: Mounting inductance model and its validation

**Files:**
- Modify: `engine/src/emsolver/pdn/mounting.py` (model half)
- Create: `validation/mount_l_cases.json`, `validation/test_mount_l.py`, `tools/fasthenry/README.md`,
  `tools/fasthenry/make_cases.py`
- Test: `engine/tests/test_mounting_l.py`

**Interfaces:**
- Consumes: Task 5 `MountGeometry`, `Board.stackup`.
- Produces:
  ```python
  @dataclass(frozen=True)
  class MountL:
      total_h: float
      surface_h: float     # loop above the nearer plane: pads + escapes + body
      via_h: float         # via pair(s) down to the far plane, mutuals included
      dominant: str        # "escape length" | "via count" | "depth" (largest contributor, for the fix text)
      formula: str         # one-line formula + source citation, shown in "why"
  def mount_inductance(g: MountGeometry, body_len_m: float) -> MountL
  def mount_l_validated() -> tuple[bool, str]   # cached; runs the model on validation/mount_l_cases.json
  ```
- Model (§6.4): surface loop as a rectangular loop (length = rail escape + body + return escape, height =
  `depth_m`, width = escape width) via the partial-inductance / parallel-plate approximation; via pair
  `L = (mu0 * h / pi) * ln(s / r)` with `h = pair_h_m`, `s` = rail-to-return via pitch, `r` = drill/2 + plating;
  n vias per pad combined in parallel with mutual terms. Cite Novak (bypass capacitor mounting inductance,
  DesignCon) and Swaminathan & Engin, *Power Integrity Modeling and Design*, ch. on decap mounting, in `formula` and
  in a module docstring. The implementer chooses the exact partial-inductance expressions and documents each with
  its source.
- Reference values: build FastHenry2 from source (github.com/ediloren/FastHenry2, allowed host) in
  `tools/fasthenry/`, generate the canonical geometries with `make_cases.py`, record the solved L in
  `mount_l_cases.json` with the FastHenry version and input files committed. If FastHenry cannot be built here,
  use published solved/measured values with full citations instead and say so in the JSON (`"source"` per case).
  `mount_l_validated()` loads the JSON shipped in the sidecar (add it to `engine/packaging/build_sidecar.py` data
  files), recomputes each case with the current model and returns `(False, "case X: model 412 pH vs reference 310 pH
  (+33 %)")` if any case is off by more than 20 %.

- [ ] **Step 1: Failing tests**: `test_monotonic_escape`, `test_monotonic_depth`, `test_monotonic_via_pitch` (each
  raises `total_h`), `test_more_vias_lower_l`, `test_via_in_pad_less_than_escape`, `test_dominant_named`;
  in `validation/test_mount_l.py`: at least 3 cases (via-in-pad, short escape, long escape; one via per pad) each
  `abs(model - ref) / ref <= 0.20`, and `test_validated_flag_true`.
- [ ] **Step 2:** FAIL. **Step 3:** Build references, then implement the model. **Step 4:**
  `pytest engine/tests/test_mounting_l.py validation/test_mount_l.py`: PASS. Record the per-case error table in
  `validation/README.md`.
- [ ] **Step 5:** Commit `engine: decap mounting inductance from geometry, validated against references`.

### Task 7: Split ESL in the PDN model, per-part L, new PDN findings

**Files:**
- Modify: `engine/src/emsolver/pdn/elements.py`, `pdn/decap_detect.py`, `pdn/run.py`, `rpc.py` (`_pdn_models`,
  `m_pdn_run`), `findings.py`, `report.py`, `docs/rpc.md`
- Test: `engine/tests/test_pdn.py`, `engine/tests/test_findings.py`

**Interfaces:**
- Consumes: Task 5/6 `mount_geometry`, `mount_inductance`, `mount_l_validated`; Task 1 `computed_mount_l`.
- Produces:
  - `Decap` gains `esl_body: float | None = None`, `mounts: tuple[float, ...] = ()` (per-part mounting L, one per ref,
    in `refs` order). When `mounts` is non-empty, `z_decap` evaluates the n parts exactly in parallel, each
    `ESR + jw(esl_body + mounts[i]) + 1/(jwC*derate)`; otherwise unchanged (old path, bit-for-bit).
  - `decaps_with_mounting(board, spec, decaps) -> tuple[list[Decap], list[dict], list[str]]`: applies only when
    `spec.computed_mount_l`; per-ref dict `{"ref", "mount_h", "surface_h", "via_h", "dominant", "formula",
    "path_mm": {"rail": [...], "ret": [...]}, "error": str | None}`; warnings for fallbacks. A user override with
    a total `esl` wins (mounts cleared, computed values still reported for comparison).
  - Confirmation: `unconfirmed_fields` uses `"esl_body"` and `"mount"` in place of `"esl"` when split. `"mount"` is
    unconfirmed when `mount_l_validated()` is False or any part fell back to `MOUNTING_L`. The package-table body is
    unconfirmed (as today's default).
  - `pdn.run` adds `"mounts": [per-ref dicts]` and `"mount_validated": [bool, str]`.
  - Findings: `DECAP-LOOP-HIGH` (warning) when a part's mount L > 2 x the best in its group, why names
    `dominant`, fix from §6.5; `PLANE-NOT-ADJACENT` (warning) when the rail plane and reference plane are not
    adjacent copper layers, why gives the dielectric thickness between them (`Stackup.z_between`).

- [ ] **Step 1: Failing tests**: `test_switch_off_pdn_bit_identical` (demo project, switch off: `z` array equal to a
  golden from main), `test_parallel_parts_equal_identical_when_same_l` (n equal mounts == old formula within 1e-12),
  `test_override_total_esl_wins`, `test_mount_unconfirmed_when_validation_fails` (monkeypatch
  `mount_l_validated` -> False: `"mount"` in `unconfirmed_fields`), `test_decap_loop_high_finding`,
  `test_plane_not_adjacent_finding`, `test_no_plane_pair_falls_back_with_warning`.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** `pytest engine/tests validation`: PASS.
- [ ] **Step 5:** Commit `engine: split ESL (body + computed mounting L), per-part decap L, loop and plane findings`.

### Task 8: `view3d.scene` RPC

**Files:**
- Create: `engine/src/emsolver/view3d.py`
- Modify: `rpc.py` (`m_view3d_scene`), `docs/rpc.md`
- Test: `engine/tests/test_view3d.py`

**Interfaces:**
- Consumes: board, `RailSpec`, kept DC job (rail + return), Task 7 mount dicts.
- Produces: `build_scene(board, spec, dc: DcResult | None, ret: ReturnResult | None, mounts: list[dict] | None,
  region_m: tuple[float, float, float, float] | None) -> dict` and RPC
  `view3d.scene {board_id, rail, region_mm?, dc_job_id?}` returning exactly the §5.1 shape:
  `{"stackup": {"copper": [{"name", "z_top_mm", "thickness_mm"}], "dielectrics": [{"thickness_mm", "material",
  "eps_r"}]}, "region_mm", "layers": [{"name", "nets": {net: {"rings": [[[x, y], ...], ...], "j": {"grid": {...},
  "a_per_mm": b64} | null}}}], "vias": [{"net", "at_mm", "drill_mm", "segments": [{"from", "to", "z0_mm", "z1_mm",
  "current_a" | null, "limit_a" | null}]}], "decaps": [{"ref", "pads": {...rings}, "mount": dict | null}],
  "findings": [...], "empty_reason": null | str, "stale_keys": {"dc_job_id"}, "bytes": int}`.
  Over the cap: `RpcError(SCENE_TOO_LARGE = 1006, "scene is {n} MB, over the 25 MB limit: pick a smaller region")`
  (add the code to rpc.md's code table; check 1006 is free first).
- Clip with shapely `intersection` against the region box, then `simplify(tol, preserve_topology=True)` with
  `tol = min(0.05 mm, region_diag / 4000)`; J grids cropped to the region then block-averaged to <= 512 per axis.
- Default region (none given): bounding box of the rail net's copper.

- [ ] **Step 1: Failing tests**: `test_scene_only_rail_and_ref_nets`, `test_region_clips_rings`,
  `test_simplify_tolerance_bound`, `test_j_grid_at_most_512`, `test_scene_cap_error_1006` (monkeypatch cap to 1 kB),
  `test_scene_deterministic_bytes` (two calls, identical JSON), `test_empty_region_reason`,
  `test_no_dc_job_geometry_only` (currents null), `test_8layer_demo_scene_size` (< 25 MB and built < 3 s).
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** `pytest engine/tests/test_view3d.py engine/tests/test_rpc.py`: PASS.
- [ ] **Step 5:** Commit `engine: view3d.scene, a clipped and capped focused 3D scene`.

### Task 9: App wire types, client calls, fake transport, store slice

**Files:**
- Modify: `app/src/engine/types.ts`, `engine/rpc.ts`, `engine/decode.ts`, `engine/fakeTransport.ts`,
  `store/store.ts`, `store/fakeClient.ts`
- Test: `app/src/engine/*.test.ts`, `app/src/store/store.test.ts`

**Interfaces:**
- Consumes: wire shapes of Tasks 1, 3, 4, 7, 8.
- Produces: `EngineClient.view3dScene(p: {board_id: string; rail: RailWire; region_mm?: Box; dc_job_id?: string}):
  Promise<Scene3D>` (decoded: `j` as `Float32Array`), `EngineClient.gndCombined(board_id, job_ids)`;
  `DcResult.return?: ReturnBlock | null` (decoded J), `returnError`, `budgetMode`, `loadTotal`;
  `RailSettings.gnd_in_budget`, `computed_mount_l` (new projects created by the app set both true; projects loaded
  without them stay false). Store: `Tab` adds `'view3d'`; `Tool` adds `'region'`; slice
  `view3d: {rail: string | null; region: Box | null; zScale: number; show: {current: boolean; return: boolean;
  loops: boolean}; returnMode: 'rail' | 'all'; peeled: string[]; scene: Scene3D | null; status: 'idle' | 'loading' |
  'ready' | 'error'; error?: string}` with actions `setView3d(patch)`, `loadScene()`, `openRegionIn3d(box: Box)`;
  `view3d` (minus `scene`/`status`) saved/loaded with the project via Task 1's table. `region` and `rail` changes
  reload the scene; a DC run of that rail reloads it; board change marks it stale exactly like `dc` results.
- Fake transport: deterministic scene for the demo board used by unit and e2e tests.

- [ ] **Step 1: Failing tests**: decode round trip of a scene with J, `loadScene` sets `ready`, error code 1006 sets
  `error` text, region change reloads, stale on board change, project save/load keeps `view3d`, new project switches
  true / loaded old project false.
- [ ] **Step 2:** `npm --prefix app test -- engine store`: FAIL. **Step 3:** Implement. **Step 4:** same: PASS.
- [ ] **Step 5:** Commit `app: wire types, client calls and store slice for the 3D view and return results`.

### Task 10: three.js scene builder (pure)

**Files:**
- Modify: `app/package.json` (add `three` exact version, `@types/three` dev), `THIRD_PARTY_NOTICES` (wherever the app's
  notices live: `grep -rn THIRD_PARTY app/src-tauri` shows the file), `app/src/platform/capabilities.test.ts` if it
  checks notices
- Create: `app/src/view3d/scene.ts`, `app/src/view3d/colors.ts`
- Test: `app/src/view3d/scene.test.ts`, `app/src/view3d/colors.test.ts`

**Interfaces:**
- Consumes: Task 9 `Scene3D`, `board/colormaps.ts`, `theme/layers.ts`, `board/heat.ts` (nonlinear % mapping).
- Produces: `buildScene(s: Scene3D, o: {zScale: number; show: {...}; returnMode; peeled: string[]; jMax: number}):
  { root: THREE.Group; stats: {triangles: number; viaInstances: number; sheets: string[]}; pickables: Pickable[] }`,
  `viaColor(pct: number): string` (bands <50 %, 50-80 %, 80-100 %, >100 % using existing theme tokens),
  `loopColor(l: number, groupBest: number): 'good' | 'warn' | 'bad'` (<=1.25x, <=2x, >2x), `defaultZScale(s): number`
  (stack height about a quarter of the region width, clamped 1..50).
- Sheets: earcut per ring set, positioned at `z_top_mm * zScale` (copper drawn at least 2 px thick on screen via a
  minimum world thickness passed in `o`), J texture from the shared colormap with the same nonlinear % mapping as 2D,
  one `jMax` for rail and return. Edges in the KiCad layer colour. Translucent sheets sorted by z, `depthWrite=false`.
  Vias: one `InstancedMesh` of cylinders, one instance per segment. Loops: `TubeGeometry` along `path_mm`.

- [ ] **Step 1: Failing tests** (no GPU, inspect the group): triangle count matches earcut of the fixture rings;
  via instance count == segment count; peeled layer absent; `zScale` doubles sheet z; rail and return share `jMax`;
  `viaColor(0.95)` is the 80-100 band; `defaultZScale` within 1..50; colours come from `theme/layers.ts`.
- [ ] **Step 2:** `npm --prefix app test -- view3d`: FAIL. **Step 3:** Implement. **Step 4:** PASS; `npm --prefix app run build`
  succeeds and the bundle-size delta is printed in the commit message.
- [ ] **Step 5:** Commit `app: three.js focused scene builder`.

### Task 11: The 3D view tab

**Files:**
- Create: `app/src/view3d/Scene3D.tsx`, `view3d/Toolbar3D.tsx`, `view3d/Layers3D.tsx`, `view3d/controls.ts`
- Modify: `app/src/shell/Tabs.tsx` (replace `fields` with `{ id: 'view3d', label: '3D view', withNet: true }`),
  `app/src/App.tsx`
- Test: `app/src/view3d/controls.test.ts`, `app/src/view3d/Scene3D.test.tsx`

**Interfaces:**
- Consumes: Tasks 9, 10; `board/overlays/Legend.tsx`, `shell/StaleBanner.tsx`.
- Produces: the tab per §4: toolbar (rail picker of rails with a DC setup, Region `Whole rail | Region` with the stored
  box, Z slider 1-50, toggles Current / Return / Decap loops, Return `this rail | all rails` using
  `gndCombined`), Layers panel with checkboxes and "Peel from top / bottom", legend overlay (nonlinear %), via %
  legend, preset views Top / Front / Iso and Home, Save PNG (canvas + legend composited), dielectric gap labels
  (thickness, material; amber when `PLANE-NOT-ADJACENT`), top-5 via labels. States: no DC result -> geometry only
  with "Run DC to see current" and a Run DC button; stale -> current greyed with "re-run to update"; `error` -> the
  message (1006 text suggests the Region tool); `empty_reason` -> that text; WebGL unavailable -> message.
  `controls.ts`: `orbit(cam, dx, dy)`, `pan`, `zoomAt(cam, cursorNdc, factor)`, `fit(cam, bbox)`, `preset(name)`;
  left drag orbit, middle/Shift drag pan, wheel zoom at cursor, same zoom step as `board/camera.ts`.
- Render loop renders only on change (no continuous animation), resizes with the panel, disposes geometry on unmount,
  handles `webglcontextlost`/`restored` by rebuilding.

- [ ] **Step 1: Failing tests**: controls math (zoom at cursor keeps the point under the cursor fixed, fit contains
  bbox, orbit clamps elevation to ±89°); component (with three's renderer mocked): tab renders states above,
  toggles update store, peel buttons step one layer, Save PNG calls the platform save with a PNG blob.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** `npm --prefix app test`: PASS (full vitest: shell/Tabs changed).
- [ ] **Step 5:** Commit `app: 3D view tab`.

### Task 12: Picking, hover, selection and cross-probe

**Files:**
- Create: `app/src/view3d/pick.ts`
- Modify: `view3d/Scene3D.tsx`, `panels/SelectionPanel.tsx`, `store/store.ts`
- Test: `app/src/view3d/pick.test.ts`, `panels/SelectionPanel.test.tsx`

**Interfaces:**
- Consumes: `pickables` from Task 10; existing selection model and cross-probe action (the one Board tab uses for
  KiCad via the bridge).
- Produces: `pick(ray, pickables): Pickable | null` (via instance id -> segment; sheet -> layer/net and J at the hit
  point by grid lookup; decap tube -> ref). Hover tooltip with value under cursor; double-click selects; right panel
  shows: via (each segment's current, limit, %), decap (body ESL, mount L split surface/via, dominant, formula),
  sheet (layer, net, max J). Selecting a via or decap selects it in the Board tab and cross-probes like 2D.

- [ ] **Step 1: Failing tests**: ray through a known via instance returns it; through a sheet returns J equal to the
  grid cell value; selection panel renders the decap breakdown from a fake mount dict; selecting sets the shared
  selection the Board tab reads.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** `npm --prefix app test -- view3d panels`: PASS.
- [ ] **Step 5:** Commit `app: 3D picking, hover and cross-probe`.

### Task 13: Board-tab Region tool

**Files:**
- Modify: `app/src/board/BoardView.tsx`, `board/overlays/ContextMenu.tsx`, `shell/Toolbar.tsx`, `shell/commands.ts`,
  `store/store.ts`
- Test: `app/src/board/*.test.ts(x)` matching the files touched

**Interfaces:**
- Consumes: Task 9 `openRegionIn3d(box)`, existing `Tag` overlay.
- Produces: Region tool (toolbar button, key `R`, Esc cancels): drag draws a dashed box in board mm; on release a tag
  "Open in 3D" calls `openRegionIn3d(box)` (sets `view3d.region`, switches to `'view3d'`). Context menu item
  "3D view of selection" on a selection: bounding box of the selection + 2 mm.

- [ ] **Step 1: Failing tests**: R selects the tool; drag produces the box in board coordinates (through the existing
  camera transform); Open in 3D sets region and tab; context-menu box = selection bbox ± 2 mm.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** `npm --prefix app test -- board shell`: PASS.
- [ ] **Step 5:** Commit `app: Region tool and 3D view of selection`.

### Task 14: Setup switches, decap mount display, run quality, old-project note

**Files:**
- Modify: `app/src/panels/AnalysisSetup.tsx`, `views/PdnView.tsx`, `panels/RunQuality.tsx`, `views/BoardTab.tsx`
  (drop table columns), `nets/status.ts`
- Test: matching `*.test.tsx`

**Interfaces:**
- Consumes: Tasks 3, 7, 9.
- Produces: per-rail switches "Include GND return in budget" and "Use computed mounting L" in setup (help text says
  what each changes). Opening a project where a rail has either switch off shows a one-time note per project
  (dismiss stored in the project's `[view3d]`-adjacent app state, not in engine settings) with both numbers once both
  runs exist: "+3V3: worst drop 41 mV (rail only) vs 58 mV (with GND return)" and "Z peak 82 mΩ (flat 0.3 nH) vs
  96 mΩ (computed mounts)". PDN decap table: columns Body ESL, Mount L (computed / fallback / override), with the
  unconfirmed marking per field. Run quality: a "Return (GND)" convergence line. Board tab load table: GND rise and
  Total columns when present. `railStatus` counts `GND-RISE` like other fails.

- [ ] **Step 1: Failing tests**: switches write rail settings and mark the rail's results stale; note appears once
  and not after dismiss; decap table shows "fallback" with the reason tooltip; run quality line present only with a
  return block; status counts GND-RISE.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** `npm --prefix app test`: PASS.
- [ ] **Step 5:** Commit `app: GND-in-budget and computed mounting L in setup, PDN and run quality`.

### Task 15: End-to-end, desktop acceptance, performance, notices

**Files:**
- Create: `app/e2e/view3d.spec.ts`
- Modify: `app/e2e/shots.ts`, the desktop e2e script (one step), `README.md` (feature list), `docs/rpc.md` final pass
- Test: the specs themselves

- [ ] **Step 1:** Playwright (fake transport): open 3D tab, toggles, peel, Region tool round trip from Board, selection
  cross-probe back to Board, stale banner after a board change, 1006 message; screenshots at 1920x1080 into
  `e2e` shots and copied to `/mnt/project-files/em-solver/screens/view3d-*.png`.
- [ ] **Step 2:** Desktop e2e step: open the demo project, run DC on +3V3, open 3D view, assert the canvas is
  non-blank (pixel variance) and no console errors.
- [ ] **Step 3:** Performance on the 8-layer demo in the desktop build: record scene payload size and time, first frame
  time, and frame time over a scripted 360° orbit (60 frames) in the task report; must meet Global Constraints.
- [ ] **Step 4:** Full suites: `pytest engine/tests validation`, `cargo test` in `app/src-tauri`,
  `npm --prefix app test`, `npm --prefix app run e2e`, `npm --prefix app run e2e:desktop`: all PASS.
- [ ] **Step 5:** Commit `app: 3D view e2e, desktop acceptance and perf record`.
