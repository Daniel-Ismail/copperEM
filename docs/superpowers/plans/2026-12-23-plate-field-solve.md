# Local Field Solve for Pads on Their Plate Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every plane-model port with a pad of the rail or its reference lying on that net's plate on its mounting layer gets a series correction ΔL = L_field(W) − L_2D(W). This covers the relief form, the multi-pin plate-pad form and two-pad decaps. ΔL comes from our own quasi-static PEEC solve of a window W round the part. It is applied, and the relief and plate-pad flags stop holding the rail, only where the recorded FastHenry gates pass and the port lies in the validated envelope.

**Architecture:**
- A new package `engine/src/emsolver/pdn/plane/local/` holds three modules:
  - `window.py`: the window Board and its WindowSpec;
  - `peec.py`: uniform-grid PEEC with FFT-applied kernels and a tree–cotree mesh solve;
  - `correct.py`: ΔL, the envelope, the cache and the recorded gate.
- `run.py` corrects the ports in the set after the mesh size h is known and before meshing. The correction rides on `Branches.local_h`, placed exactly as `body_h` is.
- The gate reads rows that the validation suite records (`local_cases.json`), stamped with a hash of the package's source.
- The FastHenry references come from new decks of `tools/fasthenry/make_cases.py`, run offline: body decks, held-out decks and Kria windows.

**Tech Stack:**
- Python engine: numpy and scipy (scipy.fft, scipy.sparse, scipy.sparse.linalg), with shapely used as the engine already uses it;
- pytest;
- FastHenry 3.0.1 under tools/fasthenry, for validation only;
- the TypeScript app: two optional fields and one tooltip line.

**Spec:** docs/superpowers/specs/2026-12-23-plate-field-solve-design.md (binding; § numbers below are its sections). This branch is stacked on plate-pad-flag (PR 9: `Port.plate_pads`, `paths.find_plate_pads`, `PLATE_PAD_MISS`).

## Measured (spec §2)

FastHenry, 100 MHz, pH. The 2D values come from `validated.path_l` (no body) and `path_l_with_body`.

| Case | FastHenry no body | 2D no body | FastHenry with body | 2D with body |
|---|---|---|---|---|
| path_plate_pad_p112 | 384.24 | 327.4 (−14.8 %) | 388.65 | 511.8 (+31.7 %) |
| path_plate_pad_p2 | 462.39 | 327.4 (−29.2 %) | not run | 656.6 |
| path_plate_pad_p3 | 588.20 | 327.4 (−44.3 %) | not run | 821.2 |
| path_plate_pad_p4 | 729.21 | 327.4 (−55.1 %) | 419.64 | 985.7 (+134.9 %) |
| path_plate_pad_p4_via_in2 | 522.01 | 293.9 (−43.7 %) | not run | 952.2 |
| path_mixed_rail_spokes (relief) | 474.2 | 325.3 (−31.4 %) | not run | |

The two "with body" values came from a throwaway generator (/tmp/body/mk.py, which may be gone).
- **How it drew the body:** it replaced the deck's `.external NpC1_1 NpC1_2 C1` line with the body lines that Task 2 fixes:
  - a strip on top of the F.Cu copper at z = 0.0525 mm, h = 0.035 mm, 1 mm wide, `nhinc=3 rh=2 rw=2 nwinc=7`;
  - node names that differ case-insensitively;
  - the port across a cut at the strip's middle.
- **How it solved:** with `make_cases.solve`, that is FastHenry's default options, not `PATH_FH_OPTS`.
- **Recording:** Task 2 records both as real decks through the normal tool.

## Global Constraints

- Every commit is authored and committed as Daniel-Ismail <57634463+Daniel-Ismail@users.noreply.github.com> (the repo config sets it). Commits carry no Co-Authored-By, Claude-Session or any other trailer. Claude, Anthropic and AI are not mentioned in code, docs or commits.
- Never widen a validation tolerance. A known-optimistic model must never yield PASS. The tolerances, as the spec fixes them:
  - the field solver alone vs FastHenry: 5 % per deck;
  - the deck's own convergence: 2 % (fh_scale 0.5);
  - the corrected 2D: TOL_CASE 15 % per case and TOL_MEAN 8 % mean;
  - Kria windows: 15 %;
  - convergence: 3 % of L_2D(W);
  - unit checks: 1e-6 relative for partial inductances, 2 % for the loop, 3 % for the microstrip, 2 % for the via pair.
- numpy and scipy only: no new dependency. shapely stays as the engine already uses it.
- FastHenry is MIT-licensed for internal noncommercial use only. It stays a validation tool under tools/. Its source, binary and output matrices (Zc.mat) are never committed or shipped. Nothing in engine/ calls it or imports tools/. make_cases.py still imports nothing from emsolver: it reads window JSON files.
- openEMS is untouched.
- The legacy model is untouched.
- Existing decks and their 2D results stay bit-identical:
  - no existing entry of mount_l_cases.json and no existing tools/fasthenry/cases/*.inp changes;
  - `validated.path_l` and `path_l_with_body` of every existing path case are unchanged to the last bit;
  - validation/test_path_cases.py keeps its gated and known-limit rows as they are.
- An unvalidated or out-of-envelope correction is never applied: `local_h = 0` and the port reads exactly as today.
- Held-out decks are written, run and recorded (committed) before any 2D or field-solver scoring of them, and they are scored once.
- After Task 7's scoring commit the local package is frozen: any later edit of `local/*.py` changes the stamp, and the gate then fails closed.
- FastHenry runs:
  - in the background;
  - at most 2 at once (this machine: 4 cores, 15 GB);
  - one `make_cases.py` invocation at a time, because each one writes mount_l_cases.json once, at its end;
  - logs go to `out/fasthenry/` (gitignored).
- Frequency FREQ_HZ = F_FASTHENRY = 1e8 Hz, σ = 5.8e7 S/m (the decks' SIGMA_PER_MM).
- Every builder's constant (§11) is recorded, in a comment beside it, with the measurement that set it.
- Target per corrected port: 5 s and 400 MB on 4 cores (the field solve and its 2D side). At most 60 s added to a Kria rail. The 8-layer 30 s perf gate holds.
- Every code and test change is test-first. Run `ruff check` on changed Python files: no new findings.

## Review Focus

1. **A part rotated off the grid axes** (a decap at 90° or 45°, common on real boards). The spec rasterises the body on the axis-aligned grid, but no gate deck is rotated. Expected: a 90° rotation reads the same ΔL as 0°, and 45° reads within 3 %. Test: Task 5, `test_rotated_decap`.
2. **A strongly negative ΔL** (a two-pad decap whose 2D body strip overstates it by more than the branch can lose) would make the branch non-passive. Expected: not applied; the row says `local: "not corrected: the correction would make its branch non-passive"` and the port reads as today. Test: Task 6, `test_non_passive_correction_is_refused`.
3. **A local solve that fails or does not converge** (a degenerate window, a stray island). Expected: the run still completes and the port reads as today with the reason; nothing raises out of `run_pdn_plane`. Test: Task 6, `test_failed_local_solve_reads_as_today`.
4. **The shipped sidecar, or a stale local_cases.json.** The sources may not be readable as data, or the file may have been recorded by other code. Expected: `local_validated` fails closed with its reason, and nothing is corrected. Tests: Task 5, `test_local_validated_fails_closed` and `test_packaging_ships_the_local_sources`.
5. **A project with `[pdn] local_two_pad = false`** that is opened and saved through the RPC, with rails passed back as project.open returned them. Expected: the switch survives the round trip, and a PDN run on those rails honours it. Test: Task 6, `test_local_two_pad_round_trips_through_the_rpc`.

## Files

- Create `engine/src/emsolver/pdn/plane/local/__init__.py`: the package docstring (method, references, conventions) and `LOCAL_SOURCES`.
- Create `engine/src/emsolver/pdn/plane/local/window.py`: the window Board, WindowSpec, ring shorts and window JSON.
- Create `engine/src/emsolver/pdn/plane/local/peec.py`: kernels (Task 3), then the grid, links, loop basis and solve (Task 4).
- Create `engine/src/emsolver/pdn/plane/local/correct.py`: ΔL, the 2D side, the envelope, the cache, the gate and `correct_ports`.
- Create `engine/src/emsolver/pdn/local_cases.json`, written by validation/make_local_cases.py.
- Modify `engine/src/emsolver/pdn/plane/`:
  - `paths.py` (`local_ports`);
  - `validated.py` (`chain_z`, `short_port`);
  - `branch.py` (`Branches.local_h`, `local_branch`);
  - `network.py` (the tie);
  - `run.py`.
- Modify `engine/src/emsolver/`: `project.py`, `results.py`, `report.py`, `rpc.py` (the wire).
- Modify packaging: `engine/pyproject.toml` and `engine/packaging/build_sidecar.py` (DATA).
- Modify FastHenry tools:
  - `tools/fasthenry/make_cases.py` (the body option, the window kind, `LOCAL_CASES`, `PENDING`);
  - create `tools/fasthenry/windows/*.json`;
  - `tools/fasthenry/README.md`.
- Validation:
  - create `validation/local_boards.py`, `validation/make_local_windows.py`, `validation/local_harness.py`, `validation/make_local_cases.py`, `validation/test_local_decks.py`, `validation/test_local_cases.py`;
  - modify `validation/test_plane_mount.py` (drift test: PENDING) and `validation/README.md`.
- Engine tests:
  - create `engine/tests/test_local_window.py`, `test_local_peec.py`, `test_local_correct.py`;
  - modify `test_plane_run.py`, `test_kria_k26.py`, `test_perf.py`, `test_project_io.py`, `test_rpc.py`, `test_results.py`, `test_report.py`, `test_packaging.py`.
- App:
  - `app/src/engine/types.ts` (PdnPort `local_h?`, `local?`; Rail `local_two_pad?`);
  - `app/src/nets/connection.ts` and `connection.test.ts`.
- Docs: `docs/rpc.md`, `README.md` (Project file), `docs/kria-k26-plane-model.md`, and the goldens doc if goldens move.

## FastHenry schedule

Decks are defined and their inputs committed in Task 2. Batches run back to back in the background from there, while Tasks 3 to 6 go on.

| Batch | Decks (run order) | Starts | Expected | Peak RAM |
|---|---|---|---|---|
| A, body | `path_plate_pad_p4_via_in2_body`, `path_plate_pad_p112_body`, `_p2_body`, `_p3_body`, `_p4_body`, `path_mixed_rail_spokes_body` | Task 2 Step 8 | about 60 min at `--jobs 2` (the three-plate deck about 50 min, the rest a few min each) | about 5 GB for the three-plate deck, ≤ 3.5 GB for the others |
| B, held-out path | `local_p2_gap0p1`, `local_p2_gap0p4`, `local_p6`, their `_body` forms, `local_0402_relief_body` | after A, same chain | about 30 min | ≤ 3.5 GB |
| C, window | `local_kria_c115`, `local_qfn16_ep`, `local_th_connector`, `local_three_pad_via_in2`, `local_kria_j_som240_1` | after B and the memory probe (Task 2 Step 9) | measured | ≤ 12 GB a deck; pairs only where the two estimates sum to ≤ 13 GB |
| D, finer (on demand) | `<case>_fine` | Task 4 or 7, on a 5 % miss | 4 to 8 × the base | must fit 15 GB |

**Recording a batch** (whatever task is in progress when the batch ends):
- read its log: no `FAILED`;
- for batch A, the solved L of `path_plate_pad_p112_body` and `path_plate_pad_p4_body` must be within 0.5 % of 388.65 and 419.64 pH. The throwaway runs used FastHenry's default options; the tool uses `PATH_FH_OPTS`. Outside 0.5 %, stop and report both numbers;
- take the batch's names out of `PENDING`;
- run `python -m pytest -q validation/test_plane_mount.py -k drift validation/test_local_decks.py`: PASS;
- commit only mount_l_cases.json, make_cases.py and the README rows: `git commit -m "fasthenry: record the <batch> local decks" -- <those paths>`. A recording commit never holds scoring code.

---

### Task 1: The window Board

**Files:**
- Create: `engine/src/emsolver/pdn/plane/local/__init__.py`, `engine/src/emsolver/pdn/plane/local/window.py`
- Modify: `engine/src/emsolver/pdn/plane/paths.py` (`local_ports`, after find_plate_pads; module docstring section "Local correction set")
- Test: `engine/tests/test_local_window.py`, `engine/tests/test_kria_k26.py`

**Interfaces:**
- Consumes:
  - `paths._Ctx(board, spec, cavities, ports).plate(layer, net)`;
  - `branch.is_two_pad(pads, net, ref_net)`;
  - `geometry.pad_polygon`, `ports.PAD_ON_PLATE_TOL_M`, `Port.relief`, `PathIsland.entries` / `.ports`, `Cavity`;
  - in tests: `validated._path_ports(case)` and `mounting.load_cases()["path_cases"]`.
- Produces:
  - `paths.local_ports(board: Board, spec: RailSpec, cavities: list[Cavity], ports: list[Port], two_pad: bool = True) -> dict[str, str]`. It maps port name to `"multi_pin"` or `"two_pad"`, in port order. The set is the find_plate_pads rule without its two-pad exemption, with relief pads counted, plus every port with `Port.relief`:
    - the part has pads on both spec.net and spec.ref_net;
    - a pad of either net on port.layer lies within PAD_ON_PLATE_TOL_M of `ctx.plate(port.layer, net)`.
    
    The kind is `"two_pad"` when `is_two_pad`. With `two_pad=False`, a two-pad port stays in the set only if it has `Port.relief`.
  - `window.R_RET_M = 3e-3`, `MARGIN_MIN_M = 2e-3`, `MARGIN_PER_D = 10.0`, `RING_PITCH_M = 0.5e-3`, `RING_DRILL_M = 0.3e-3`.
  - `@dataclass(frozen=True) class Short`: `xy: tuple[float, float]`, `cavity: int` (Cavity.index), `r: float` (barrel radius = drill / 2 + PLATING_DEFAULT_M).
  - `@dataclass(frozen=True) class WindowSpec`, with fields:
    - `port: str`;
    - `kind: str`: `"two_pad"` when `body`, else `"multi_pin"`;
    - `bbox: tuple[float, float, float, float]` (m);
    - `layers: tuple[str, ...]`: the mounting layer down to the deepest plate, in stack order;
    - `plus: tuple[str, ...]` and `minus: tuple[str, ...]`: the `"ref:number"` keys of the part's spec.net and spec.ref_net pads in W;
    - `body: tuple[tuple[float, float], tuple[float, float], float] | None`: pad centre, pad centre, width;
    - `shorts: tuple[Short, ...]`;
    - `cavities: tuple[Cavity, ...]`: the run's, clipped to bbox;
    - `d_max: float`, `margin: float`, `r_ret: float`.
  - `window_board(board, spec, cavities, port, body: bool, *, islands: Sequence[PathIsland] = (), r_ret: float = R_RET_M, margin: float | None = None) -> tuple[Board, WindowSpec]`. A margin of None means `max(MARGIN_MIN_M, MARGIN_PER_D * d_max)`.
  - `whole_board(board, spec, cavities, port, body: bool, shorts: Sequence[Short]) -> tuple[Board, WindowSpec]`: a deck solved whole. The copper is not clipped, bbox is the outline's bounding box, and the closure is the deck's own shorts.
  - `window_digest(wboard: Board, wspec: WindowSpec) -> str`: sha256 of the stackup, outline, pads, tracks, arcs, vias, zones and every WindowSpec field but `port`. It is the cache key (§7).
  - `window_json(wboard: Board, wspec: WindowSpec, name: str, what: str) -> dict`: the deck writer's input, in mm, in the board's frame. Schema 1:
    - `name`, `what`, `port`;
    - `layers` `[{name, z_mm, t_mm}]` (z_mm the copper's bottom);
    - `copper` `[{layer, net, polygons: [[exterior, *holes], ...]}]`;
    - `vias` `[{net, x, y, drill, from, to}]` (vias and plated holes alike);
    - `pads` `[{key, net, layer, polygon}]`;
    - `plus`, `minus`;
    - `body` `{from, to, w} | null`;
    - `shorts` `[{x, y, upper, lower, drill}]`.

Rules the spec leaves to the builder are bounded by the tests:
- how copper is clipped: the copper area of each (layer, net) in W equals the board's copper ∩ W;
- the ring: each short is inset by its r so that its barrel lies in the copper.

The family pads, the R_RET search, path islands (their entries' xy in W), d_max, layers, contents, pads outside W and the ring are as §5 states them.

- [ ] **Step 1: Write the failing tests** in `engine/tests/test_local_window.py`:
  - `test_window_of_the_p4_deck` (board, spec, cavities and ports from `_path_ports` of path_plate_pad_p4; `window_board(..., ports[0], body=True)`):
    - `bbox == approx((-7.5e-3, -2.5e-3, 1.5e-3, 2.5e-3), abs=1e-9)`;
    - `layers == ("F.Cu", "In1.Cu")`, `kind == "two_pad"`, `plus == ("C1:1",)`, `minus == ("C1:2",)`;
    - `body[0] == approx((-5e-3, 0.0))`, `body[1] == approx((-1e-3, 0.0))`, `body[2] == approx(1e-3)`;
    - `d_max == approx(0.2e-3)`, `margin == 2e-3`;
    - both GND vias are in the window board.
  - `test_window_ring`: on that window, every short:
    - lies in its clipped cavity poly;
    - lies at distance `approx(s.r)` from the bbox boundary;
    - is within `RING_PITCH_M + 1e-12` of the next along the perimeter.
    
    On the p4 copper with a 1 mm slot cut in the F.Cu plate across W's top edge at x = −3 mm, no short lies in the slot.
  - `test_window_margin_follows_d`: the p2 copper at gap 0.4 mm (a copy of the case geometry with `gaps_mm[0] = 0.4`) has `margin == approx(4e-3)`.
  - `test_window_holds_the_islands`: on path_mixed_rail_spokes (C1 relief, a path port, with islands from `_path_ports`), every entry xy of C1's islands lies in bbox and the relief spokes are in the window's F.Cu copper.
  - `test_window_clips_copper`: for each (layer, net), the window board's copper area equals `area(board copper ∩ box(bbox))` within 1e-12 m². `[c.index for c in wspec.cavities]` equals the run's, and each poly lies within bbox.
  - `test_local_ports`:
    - the p4 deck gives `{"C1": "two_pad"}`, and `{}` with `two_pad=False`;
    - path_mixed_rail_spokes with `two_pad=False` gives `{"C1": "two_pad"}`;
    - the p4 copper with a third C1 pad on SW gives `{"C1": "multi_pin"}`;
    - a 0R link with pads of one net on its plate is not in the set, and neither is path_strip_w0.2_h0.1.
  - `test_whole_board_is_the_deck`: the copper of `whole_board(path_board(p4), ..., shorts)` equals the board's, and bbox is the outline's bounding box.
  - `test_window_json_round_trip`: `json.dumps` succeeds, and each (layer, net) polygon area read back from the JSON equals the window board's within 1e-9 mm².
  - `test_window_digest`: the same window twice gives one digest; moving one via by 1 µm gives another.
  
  In `engine/tests/test_kria_k26.py`, `test_som_connector_window` (J_SOM240_1 on SOM_5V0; ports and islands found as `run._build` finds them: find_cavities, find_ports, `run._paths`):
  - plus ⊇ {"J_SOM240_1:C59", "J_SOM240_1:C60", "J_SOM240_1:D60"};
  - `len(plus) + len(minus) < 240`;
  - every listed pad's centre lies in bbox;
  - `kind == "multi_pin"`;
  - `layers[0]` is the port's layer.
- [ ] **Step 2: Run them to see them fail.** Run `python -m pytest -q engine/tests/test_local_window.py`. Expected: FAIL (`emsolver.pdn.plane.local` does not exist).
- [ ] **Step 3: Implement `paths.local_ports`** and its docstring section.
- [ ] **Step 4: Implement `window.py`.**
  - Write the package docstring in `__init__.py`: PEEC after FastHenry (Kamon, Tsuk, White 1994); Hoer and Love 1965; Ruehli 1972; the decks' conventions.
  - Define `LOCAL_SOURCES = ("__init__.py", "window.py", "peec.py", "correct.py")`.
- [ ] **Step 5: Run the tests to see them pass.** Run `python -m pytest -q engine/tests/test_local_window.py engine/tests/test_kria_k26.py -k "window or local"` and `python -m pytest -q engine/tests -k "plane or paths"`. Expected: PASS. Run ruff.
- [ ] **Step 6: Commit.** `git add` the files above, then `git commit -m "local: the window board of a port on its plate"`.

### Task 2: Deck writers, the new decks and their FastHenry runs

**Files:**
- Modify: `tools/fasthenry/make_cases.py`, `tools/fasthenry/README.md`, `validation/test_plane_mount.py` (drift test), `engine/src/emsolver/pdn/mount_l_cases.json` (recording commits only)
- Create: `validation/local_boards.py`, `validation/make_local_windows.py`, `tools/fasthenry/windows/<name>.json` (written by it), `tools/fasthenry/cases/<name>.inp` (written by make_cases), `validation/test_local_decks.py`

**Interfaces:**
- Consumes: Task 1's `window_board`, `whole_board`, `window_json`, `Short`, `WindowSpec`; `run._paths`, `find_cavities` and `find_ports` for the Kria windows.
- Produces:
  - In path cases, an optional key `"body": "<ref>"`. The deck's port of that ref (terminals `["pad", ref, n1]`, `["pad", ref, n2]`) is across the body's cut. No existing case has the key, so no existing deck changes.
  - `make_cases.body_lines(c: dict, pad_name: dict) -> list[str]`.
  - `make_cases.WINDOW = "window"`. A window case is `{"name", "kind": "window", "what", "window": "tools/fasthenry/windows/<name>.json", "sha256": <hex of that file>, "lattice_mm": 0.05}`.
  - `make_cases.inp_window(c: dict, scale: float = 1.0) -> str`; `case_inp` dispatches to it; `derived()` returns `{}` for it.
  - `make_cases.LOCAL_BODY`, `LOCAL_HELD_OUT`, `LOCAL_KRIA` (lists of case dicts) and `LOCAL_CASES = LOCAL_BODY + LOCAL_HELD_OUT + LOCAL_KRIA`. `SECTIONS` gains `("local_cases", LOCAL_CASES)` last.
  - `make_cases.PENDING: tuple[str, ...]`: defined decks whose references are not recorded yet.
  - `validation.local_boards`: `qfn16_board()`, `th_connector_board()`, `three_pad_board()`, each `-> tuple[Board, RailSpec, list[Short]]` (rail VDD over GND; the deck's shorts).
  - `validation.make_local_windows`: `WINDOWS: dict[str, Callable[[], tuple[Board, WindowSpec, str]]]` (name to (window board, spec, description)), `write(name: str) -> Path`, `main()`.

**Body lines** (exact copy; one deck's body; `xv, yv` / `xg, yg` are the spec.net and spec.ref_net pad centres, `(xm, ym)` their midpoint):
- `z` is the top of the mounting copper plus t/2, which is 0.0525 mm on these stacks;
- `w` is the narrower pad's size across the pad-to-pad axis;
- the lines replace that port's `.external` line:

```
* body strip at pad level on top of the F.Cu copper, port across a cut at its middle
NbodyV x={xv:g} y={yv:g} z={z:g}
NbodyG x={xg:g} y={yg:g} z={z:g}
NcutR x={xm:g} y={ym:g} z={z:g}
NcutG x={xm:g} y={ym:g} z={z:g}
Ebodyr NbodyV NcutR w={w:g} h={t:g} nhinc=3 rh=2 rw=2 nwinc=7
Ebodyg NcutG NbodyG w={w:g} h={t:g} nhinc=3 rh=2 rw=2 nwinc=7
.equiv NbodyV {pad_name[(ref, n1)]}
.equiv NbodyG {pad_name[(ref, n2)]}
.external NcutR NcutG {port}
```

**Window writer:**
- Each (layer, net) copper of the JSON is rasterised with `_Lattice` at `lattice_mm × scale`.
- Adjacent kept nodes are joined by segments with `nhinc=3 rh=2`.
- Each pad's lattice nodes on its layer are `.equiv`'d to one pad node (an equipotential contact). The `plus` pads are `.equiv`'d together, and so are the `minus` pads.
- Each via is a barrel by `_barrel` (NSTRIP strips, PLATING_MM), tied at each layer of its span to that layer's nearest kept node of its net.
- Each short is a barrel between its two plates.
- The body is drawn as in the body lines, on the outer face of the mounting copper (below it for a B.Cu part).
- The deck ends with `.external <plus> <minus> <port>` and runs with FastHenry's default options, like the phys lattices.
- `_entry` records the options and the lattice pitch in `"reference"`.
- `_merge`'s `note` names local_cases.

**The decks.** Every held-out description ends with "(held out)".
- **LOCAL_BODY:** `f"{base}_body"` for base in the five PATH_PLATE_PAD and PATH_PLATE_PAD_VIA decks and `path_mixed_rail_spokes`. Each is the base's copper with `"body": "C1"`.
- **LOCAL_HELD_OUT, path format:**
  - `local_p2_gap0p1` and `local_p2_gap0p4`: path_plate_pad_p2's copper at cavity gap 0.1 and 0.4 mm;
  - `local_p6`: the p-series copper at pitch 6 (VDD pad at (−7, 0));
  - `local_p2_gap0p1_body`, `local_p2_gap0p4_body`, `local_p6_body`: the same with `"body": "C1"`;
  - `local_0402_relief_body`:
    - plates: VDD on F.Cu and GND on In1, both (−10, −5, 10, 5);
    - C1 pads 0.59 × 0.64 mm, VDD at (−2, 0), GND at (−1, 0);
    - the VDD pad sits in the F.Cu hole (−2.415, −0.44, −1.585, 0.44), joined by four 0.2 mm spokes (tracks) on ±x and ±y from the pad edge to the hole edge;
    - the GND pad sits in the clearance (−1.415, −0.44, −0.585, 0.44), with one GND via in the pad (drill 0.2, pad 0.4) into In1;
    - `"body": "C1"`.
- **LOCAL_HELD_OUT, window writer on a whole synthetic board.** All three boards (in `local_boards.py`) share:
  - the path stack (F.Cu | 0.2 | In1 | 0.2 | In2 | 0.2 | B.Cu, 35 µm, εr 4.3);
  - the outline x −7..3, y −3..3 mm;
  - plates over the whole outline less their clearances;
  - a far short of drill 0.3 at (2, 0) across the F.Cu/In1 cavity.
  
  The boards:
  - `local_qfn16_ep`:
    - U1 is centred at (−3, 0) with a GND EP 1.6 × 1.6 mm lying on an F.Cu GND plate (no hole round it);
    - 16 pins 0.25 × 0.7 mm at 0.5 mm pitch, 4 per side, their centres 1.45 mm from the part centre, each in a 0.12 mm clearance of that plate;
    - pins 2 and 10 are VDD, each on a 0.25 mm F.Cu track to a VDD via (drill 0.2, pad 0.4) 0.5 mm outward into an In1 VDD plate, with the clearance 0.12 mm round track and via pad;
    - the other 14 pins are on SW.
  - `local_th_connector`:
    - J1 is a 1 × 3 header at 2.54 mm pitch with pins at (−5.54, 0), (−3, 0), (−0.46, 0); round pads 1.7 mm and plated holes drill 1.0 mm through all four layers;
    - pin 1 is VDD, joined solid to an F.Cu VDD plate, with a 0.3 mm antipad in the In1 GND plate;
    - pins 2 and 3 are GND, each in a 0.3 mm clearance of the F.Cu plate and joined solid to In1.
  - `local_three_pad_via_in2`:
    - U2 has three 1 × 1 mm pads: pad 1 VDD at (−5, 0) lying on the F.Cu VDD plate, with a via in it (drill 0.2, pad 0.4) into an In2 VDD plate through a 0.6 mm In1 clearance; pad 2 GND at (−1, 0) in the 0.12 mm clearance, with two GND vias at (−1, ±0.25) into In1; pad 3 SW at (−3, 1.5) in a 0.12 mm clearance;
    - a second VDD via at (2, 1) runs F.Cu to In2 through a 0.6 mm In1 clearance.
  
  Each deck's JSON is `window_json(*whole_board(board, spec, cavities, port, body=False, shorts), name, what)`.
- **LOCAL_KRIA:** `local_kria_j_som240_1` and `local_kria_c115`, each `window_json(*window_board(...))` of that port on SOM_5V0 as the plane run finds it. J_SOM240_1 has `body=False`. C115 has `body=True` and its islands.

- [ ] **Step 1: Write the failing tests** in `validation/test_local_decks.py`:
  - `test_body_deck_is_the_measured_one`: for p112 and p4, every line but the first of `inp_path(full(<name>_body))` equals the base deck's with `.external NpC1_1 NpC1_2 C1` replaced by the body lines, written out as literals. For p4: `xv=-5 xg=-1 xm=-3`; for p112: `xv=-2.12 xg=-1 xm=-1.56`; `y=0 z=0.0525 w=1 h=0.035`.
  - `test_body_decks_cover_the_family`: the LOCAL_BODY names are as above, and each has its base's copper.
  - `test_node_names_differ_case_insensitively`: across every committed `tools/fasthenry/cases/*.inp` and every new deck's text, no two node definitions (`N…` lines and plane `+ N…` points) are equal after `.lower()`.
  - `test_window_deck_from_json`: a hand-written JSON (two 2 × 2 mm plates, one pad of each net, one via, two shorts) gives:
    - exactly one `.external` line;
    - NSTRIP strip segments per via and per short;
    - `40 × 40` kept nodes per plate at 0.05 mm;
    - each pad's nodes in one `.equiv` group.
  - `test_window_jsons_are_the_engines`: for each window deck, the committed JSON equals `make_local_windows.WINDOWS[name]` serialised now, and `c["sha256"]` is its sha256.
  - `test_held_out_says_so`: the names whose description ends "(held out)" are exactly LOCAL_HELD_OUT's.
  
  Change `test_fasthenry_cases_json_no_drift`:
  - the shipped names equal the defined names less `mc.PENDING`;
  - every defined deck's committed `.inp` equals `case_inp` now, pending decks included;
  - the geometry and derived checks are unchanged for recorded decks.
- [ ] **Step 2: Run them to see them fail.** Run `python -m pytest -q validation/test_local_decks.py`. Expected: FAIL (no `body_lines`, no `LOCAL_CASES`).
- [ ] **Step 3: Implement the body option** in `inp_path` (`body_lines`). Run `test_body_deck_is_the_measured_one`: PASS. Run the drift test: every existing deck is byte-identical.
- [ ] **Step 4: Implement the window kind** (`inp_window`, case_inp dispatch, `derived`, `_entry`, `_merge` note).
- [ ] **Step 5: Write the synthetic boards and the windows.** Write `validation/local_boards.py` and `validation/make_local_windows.py`, then run `python validation/make_local_windows.py`. Expected: five JSON files under tools/fasthenry/windows/, whose sha256s go into the case dicts.
- [ ] **Step 6: Add the decks.** Add `LOCAL_CASES` to SECTIONS and set `PENDING` to every LOCAL name. Write the inputs with `python3 tools/fasthenry/make_cases.py --only <every LOCAL name>`; without `--run` this writes cases/ only. Run the Step 1 tests and the drift test: PASS. README: a "Local field-solve decks" section with the deck table, the body convention, the window writer and the regeneration commands.
- [ ] **Step 7: Commit the definitions and inputs.** Commit before any run: `git commit -m "fasthenry: body, held-out and Kria window decks for the local field solve"`. This commit is the held-out decks' provenance.
- [ ] **Step 8: Start batches A then B** as one background chain, each `python3 tools/fasthenry/make_cases.py --run --only <batch names> --jobs 2 > out/fasthenry/local_<a|b>.log 2>&1`. Go on with Task 3. Record each batch as the schedule says when it ends.
- [ ] **Step 9: Probe batch C's memory before running it.**
  - Print each window deck's segment count.
  - Run `local_kria_c115` alone (its recording run, `--run --only local_kria_c115`) under `/usr/bin/time -v` and scale its peak RSS by segment count to the others.
  - A deck estimated above 12 GB is not run: stop and report the estimates (BLOCKED for that deck). Do not coarsen the lattice on your own.
  - Otherwise start batch C after B, as one invocation with `--jobs` 1 or 2 by the schedule's rule.

### Task 3: PEEC kernels and unit checks

**Files:**
- Modify: `engine/src/emsolver/pdn/plane/local/peec.py` (kernels and the FFT operator)
- Test: `engine/tests/test_local_peec.py`

**Interfaces:**
- Consumes: `constants.MU0`.
- Produces:
  - `peec.SIGMA_CU = 5.8e7`;
  - `filament_split(t: float) -> tuple[np.ndarray, np.ndarray]`: (centre offsets from the copper's mid-plane, thicknesses), FastHenry's `nhinc=3 rh=2` (t/4, t/2, t/4);
  - `filament_mutual(l: float, dx: float, rho: float) -> float`: two parallel filaments of length l, axial offset dx, distance rho (Grover's exact form);
  - `bar_self(l: float, w: float, t: float) -> float`;
  - `bar_mutual(l: float, w1: float, t1: float, w2: float, t2: float, dx: float, dy: float, dz: float) -> float`: parallel rectangular bars, Hoer and Love;
  - `K_NEAR: int`;
  - `kernel_table(g: float, shape: tuple[int, int], fil_z: np.ndarray, fil_t: np.ndarray) -> np.ndarray`: the partial inductances of g-long, g-wide bars along x over every cell offset, `(F, F, 2·nx−1, 2·ny−1)` for F filament planes. The y direction uses the transposed offsets;
  - `class Convolver`, built as `Convolver(table, shape)`, with `.matvec(i: np.ndarray) -> np.ndarray` (zero-padded FFT, scipy.fft). The x and y directions have their own Convolver, and x and y filaments do not couple: orthogonal pairs couple by zero (§6);
  - `dense(table, shape) -> np.ndarray` (tests only).

K_NEAR is the smallest offset in cells at which `filament_mutual` is within 1e-4 of `bar_mutual` for every filament-plane pair of a 0.05 mm grid with 35 µm copper. Tabulate Hoer–Love below it and the filament formula from it. The test pins the value and the comment records it.

- [ ] **Step 1: Write the failing tests** in `engine/tests/test_local_peec.py`:
  - `test_filament_split_is_fasthenrys`: thicknesses `[t/4, t/2, t/4]`, offsets `[-3t/8, 0, 3t/8]`.
  - `test_bar_mutual_filament_limit`: 1 mm bars of cross-section 1e-4 mm at rho 0.1 mm and dx in {0, 0.5, 2} mm, against `filament_mutual`, ≤ 1e-6 relative.
  - `test_bar_mutual_against_quadrature`: grid bars (g = 0.05 mm, t 35 µm / 4) at cell offsets (1, 0, 0), (0, 1, 0), (3, 2, 0) and dz = 0.2 mm, against a Gauss–Legendre integral over both cross-sections of `filament_mutual` (scipy.special.roots_legendre, enough points for 1e-9), ≤ 1e-6 relative.
  - `test_bar_self_additivity`: `bar_self(2l) == approx(2·bar_self(l) + 2·bar_mutual(l, …, dx=l, 0, 0), rel=1e-10)`.
  - `test_k_near_switch`: at `K_NEAR` cells the two formulas agree to 1e-4, and at `K_NEAR − 1` they do not.
  - `test_fft_matvec_equals_dense`: on a random 20 × 15 grid with two layers, `Convolver.matvec(i)` equals `dense(...) @ i` within 1e-10 relative.
  - `test_kernel_symmetry`: `table[a, b, +k] == table[b, a, −k]`.
- [ ] **Step 2: Run them to see them fail.** Run `python -m pytest -q engine/tests/test_local_peec.py`. Expected: FAIL (names not defined).
- [ ] **Step 3: Implement the kernels.** Docstrings cite Hoer and Love (J. Res. NBS 69C, 1965) and Grover (Inductance Calculations, 1946).
- [ ] **Step 4: Run the tests to see them pass.** Run the Step 2 command: PASS. Run ruff.
- [ ] **Step 5: Commit.** `git commit -m "local: PEEC partial-inductance kernels and their FFT operator"`.

### Task 4: The solve, its timing, and agreement with the decks

**Files:**
- Modify: `engine/src/emsolver/pdn/plane/local/peec.py` (grid, links, loop basis, solve)
- Test: `engine/tests/test_local_peec.py`, `engine/tests/test_perf.py`, `engine/tests/test_kria_k26.py`, `validation/test_local_cases.py` (create)

**Interfaces:**
- Consumes: Task 1's `WindowSpec`, `Short` and `whole_board`; Task 3's kernels; `validated.path_board`, `validated._path_ports`.
- Produces:
  - `peec.G_DEFAULT_M = 0.05e-3`, `G_MIN_M = 0.0125e-3`, `G_STEPS = (0.05e-3, 0.025e-3, 0.0125e-3)`, `RESID_TOL = 1e-6`;
  - `MAX_CELLS: int`: the cell budget, set in Step 6 from the measurements;
  - `class NotConverged(RuntimeError)`;
  - `grid_pitch(wboard: Board, wspec: WindowSpec) -> float | None`: the largest of G_STEPS that is at most half the smallest copper feature or gap in W; None below G_MIN_M;
  - `cells(wboard, wspec, g: float) -> int`: copper cells over all layers;
  - `field_l(wboard: Board, wspec: WindowSpec, g: float | None = None, f: float = F_FASTHENRY) -> float`: imag Z_port / ω. It raises NotConverged when the iterative solve misses RESID_TOL.

The method is §6, verbatim:
- cells by `shapely.contains_xy`, x- and y-links per net, a pad on its plate merged with the plate's cells;
- one filament across g, `filament_split` in thickness;
- vias, plated holes and shorts as NSTRIP strips like make_cases' `_barrel`, coupled directly among themselves and not to horizontal filaments;
- the port open-gap across `plus`/`minus` (each net's pads one node), or across the body's cut;
- a tree–cotree loop basis (scipy.sparse.csgraph);
- (Mᵀ(R + jωL)M) J = Mᵀv by COCG or GMRES with a near-field block preconditioner.

The method choice and the threading are the builder's. `field_l` never calls `threads.pmap`, because Task 6 runs it inside pmap.

- [ ] **Step 1: Write the failing unit checks** in `engine/tests/test_local_peec.py`. Each builds a Board and WindowSpec by hand:
  - `test_rectangular_loop`: a 10 × 5 mm loop of 0.2 mm × 35 µm trace in air at 1 kHz, the port across a 0.1 mm gap. Compare with Grover's rectangle formula with GMD 0.2235 (w + t): within 2 %.
  - `test_microstrip_over_a_plane`: w/h in {0.5, 1, 2, 5} at h = 0.2 mm over a plane extending ≥ 10 h each side. L' = (L(20 mm) − L(10 mm)) / 10 mm, against Hammerstad–Jensen (1980) Z0 at εr 1 with its thickness correction Δu₁, divided by c0 (a helper in the test, not mounting.microstrip_l_per_m). Within 3 %.
  - `test_via_pair_in_a_plate_pair`: make_cases' PAIR_COMMON geometry, written into the test (drill 0.25 mm, plating 0.025 mm, s/r 2.5 and 5), in 10 × 10 mm plates, against (µ0 d / π) acosh(s / 2r): within 2 %.
  - `test_grid_pitch`: 0.3 mm spokes with 0.12 mm gaps give 0.05 mm. A 0.04 mm gap gives 0.0125 mm. A 0.02 mm gap gives None.
  - `test_not_converged_raises`: with RESID_TOL monkeypatched to 1e-30 and an iteration cap of 3, it raises NotConverged.
- [ ] **Step 2: Run them to see them fail.** Run `python -m pytest -q engine/tests/test_local_peec.py`. Expected: FAIL (`field_l` not defined).
- [ ] **Step 3: Implement the grid, links, loop basis and solve.**
- [ ] **Step 4: Run the unit checks to see them pass.** Run the Step 2 command: PASS. A miss is fixed in the solver, never in a tolerance.
- [ ] **Step 5: Write the timing tests.**
  - `engine/tests/test_perf.py::test_local_p4_window_under_budget`:
    - the setup: the p4 deck's `window_board(body=True)` and `field_l` at its `grid_pitch` (Task 5 adds the 2D side to the same test);
    - the setup and timing wrapper: `threads.WORKERS = 4`, `tracemalloc` started;
    - asserts wall ≤ 5.0 s and peak ≤ 400e6 B;
    - prints cells, filaments, iterations, seconds and peak MB.
  - `engine/tests/test_kria_k26.py::test_local_som_connector_window_under_budget`: the same on J_SOM240_1's window.
- [ ] **Step 6: STOP check: measure and gate.** Run both timing tests.
  - If either misses 5 s or 400 MB, stop. Report each window's cells, filaments, iterations, seconds and peak MB to Daniel. Do not optimise past this plan's method, and go no further in this plan until he answers.
  - If both pass, set `MAX_CELLS` to the largest cell count at which the measured time and memory, scaled linearly from these two windows, stay within the target. Record the measurement in its comment.
- [ ] **Step 7: Write the deck agreement test.** Create `validation/test_local_cases.py` with `test_field_solver_on_the_decks`, parametrised over:
  - FAMILY = path_mixed_rail_spokes, path_mixed_rail_spokes_far, path_rail_spokes_in_fill, path_rail_spokes_far_in_fill, the five plate-pad decks, path_on_plate_gnd_vias, path_on_plate_via_in_pad;
  - the LOCAL_BODY decks not in `mc.PENDING`.
  
  Each deck is `whole_board(path_board(case), spec, cavities, C1's port, body="body" in case, its shorts)`. `field_l` must be within 5 % of the FastHenry reference.
  
  Held-out and Kria decks are not named in this task: they are scored once, in Task 7.
- [ ] **Step 8: Run it and handle misses.** Run `python -m pytest -q -s validation/test_local_cases.py -k field_solver`. On a miss:
  - Check the deck's convergence first: add `<case>_fine` (fh_scale 0.5) to LOCAL_CASES and PENDING, run it (batch D), and record it.
  - If FastHenry moved by more than 2 %, the finer value is that case's reference (the test reads `_fine` when present).
  - If the solver still misses, look for a bug or a convention mismatch with the decks (pad contacts, filament split, barrel drawing). Never change a tolerance or a deck.
  - If nothing physical fixes it, stop and report BLOCKED with the table.
- [ ] **Step 9: Commit.** `git commit -m "local: the PEEC solve, its budget, and agreement with the FastHenry decks"`.

### Task 5: ΔL of a port: the 2D side, envelope, cache and the recorded gate

**Files:**
- Modify: `engine/src/emsolver/pdn/plane/local/correct.py` (create), `engine/src/emsolver/pdn/plane/validated.py` (`chain_z`, `short_port`), `engine/pyproject.toml`, `engine/packaging/build_sidecar.py`
- Test: `engine/tests/test_local_correct.py`, `engine/tests/test_packaging.py`

**Interfaces:**
- Consumes: Tasks 1 and 4 (`window_board`, `window_digest`, `field_l`, `grid_pitch`, `cells`, `MAX_CELLS`, `NotConverged`); `validated._deck_branch`; `port_branches`, `build_system`, `near_correction`, `z_vias_direct`, `z_board`, `find_bridges`, `find_islands`, `find_ports`.
- Produces:
  - `validated.short_port(k: int, s: Short) -> Port`: as `_path_short`, from a Short.
  - `validated.chain_z(board, spec, cavities, ports, shorts: list[Port], stitches, islands, f, h, branch) -> tuple[np.ndarray, list[PathIsland]]`: `_path_chain`'s body after `_path_ports`; `_path_chain` calls it.
  - `correct.H_W_MAX_M = 0.25e-3`, `LOCAL_CASES_FILE = "local_cases.json"`, `CACHE_SIZE = 256`, `clear_cache()`.
  - `@dataclass(frozen=True) class LocalResult`, with fields:
    - `port: str`, `kind: str`;
    - `local_h: float` (H; 0.0 unless corrected);
    - `local: str` (`"corrected"` or `"not corrected: <reason>"`);
    - `field_h: float | None`, `l2d_h: float | None`;
    - `seconds: float`.
  - `l2d(wboard: Board, wspec: WindowSpec, h_w: float, body: bool) -> float`: the 2D chain on the window, at F_FASTHENRY:
    - the port found on the window board by `find_ports(..., [port's ref])`;
    - `wspec.cavities` (not found again);
    - the run's fringing (`cavities.FRINGING`);
    - the ring as `short_port`s;
    - branch `_deck_branch` unless `body`.
  - `solve_window(board, spec, cavities, port, *, kind: str, h: float, islands=(), g: float | None = None, r_ret: float = R_RET_M, margin: float | None = None, h_w: float | None = None) -> tuple[float, float, Board, WindowSpec]`:
    - returns (L_field, L_2D, window board, spec);
    - body = (kind == "two_pad"), h_w defaults to `min(h, H_W_MAX_M)`;
    - cached by `(window_digest, g, h_w, body)`.
  - `local_version() -> str | None`: sha256 over each `LOCAL_SOURCES` file read with `importlib.resources.files("emsolver.pdn.plane.local")`, followed by `repr((F_FASTHENRY, SIGMA_CU, PLATING_DEFAULT_M, MU0, paths.PATH_MODEL_VERSION))`. None when a source cannot be read.
  - `local_validated(kind: str) -> tuple[bool, str]` (functools.cache). It reads `emsolver.pdn/local_cases.json`, schema below, and fails closed.
  - `envelope(wboard: Board, wspec: WindowSpec, g: float | None, kind: str) -> str | None`: None when inside, else the reason.

**local_cases.json:**

```json
{"schema": 1, "version": "<local_version()>",
 "tolerances": {"field": 0.05, "case": 0.15, "mean": 0.08, "kria": 0.15, "convergence": 0.03},
 "rows": [{"case": "...", "kind": "multi_pin|two_pad", "held_out": false, "kria": false,
           "reference": "<deck whose FastHenry value is used>", "fasthenry_h": 0.0, "field_h": 0.0,
           "field_error": 0.0, "l2d_h": 0.0, "dl_h": 0.0, "corrected_h": 0.0, "error": 0.0,
           "conv": {"g": 0.0, "m": 0.0, "r_ret": 0.0, "h_w": 0.0},
           "layers": 2, "d_m": [0.0], "min_feature_m": 0.0, "g_m": 0.0, "cells": 0}],
 "envelope": {"multi_pin": {"layers": [2, 3], "d_m": [0.0, 0.0]}, "two_pad": {"layers": [2, 3], "d_m": [0.0, 0.0]}}}
```

`local_validated(kind)` passes when all of these hold:
- the file parses;
- `version == local_version()`;
- the kind has at least one row;
- every row of the kind has `conv` values ≤ 0.03 and `|error|` ≤ `kria` (Kria rows) or `case` (the others);
- every non-Kria row has `field_error` ≤ 0.05;
- the mean `|error|` over the kind's rows is ≤ 0.08.

The two kinds pass or fail independently.

Reasons (exact copy):
- `"local_cases.json is missing"`
- `"local_cases.json was recorded by another version of the local solver"`
- `f"the local solver's version stamp cannot be computed: {why}"`
- `f"no recorded case of the {kind} correction"`
- `f"{case}: corrected 2D {100 * error:+.1f} % vs FastHenry, tolerance {100 * tol:g} %"`
- `f"{case}: field solve {100 * err:+.1f} % vs FastHenry, tolerance 5 %"`
- `f"{case}: ΔL moves {100 * c:.1f} % of L_2D(W) under {what}, tolerance 3 %"`
- `f"mean |error| {100 * mean:.2f} % over the {n} {kind} cases, tolerance 8 %"`

Envelope reasons (exact copy):
- `"window too large for the local solve"` (cells > MAX_CELLS)
- `f"outside the validated envelope: its smallest copper feature is {x_mm:.3g} mm, below 2 x {G_MIN_M * 1e3:g} mm"`
- `f"outside the validated envelope: {n} copper layers (validated {lo} to {hi})"`
- `f"outside the validated envelope: cavity separation {d_mm:.3g} mm (validated {lo_mm:.3g} to {hi_mm:.3g} mm)"`

- [ ] **Step 1: Capture the bit-identity values** before touching validated.py. Print `float.hex` of `path_l(PATHS[n])[0, 0]` for path_plate_pad_p4, path_mixed_rail_spokes, path_bridge_two_nets and path_on_plate_via_in_pad, and of `path_l_with_body` of path_plate_pad_p4. Paste them into the test as literals.
- [ ] **Step 2: Write the failing tests** in `engine/tests/test_local_correct.py`:
  - `test_chain_refactor_is_bit_identical`: the five values equal `float.fromhex(<literal>)` exactly.
  - `test_l2d_uses_the_runs_cavities`: with `find_cavities` monkeypatched to raise, `l2d` still returns.
  - `test_h_w`: a spy on `build_system` sees h 0.25e-3 for run h 0.5e-3, and 0.1e-3 for 0.1e-3.
  - `test_l2d_body_follows_the_run`: `l2d(body=True) − l2d(body=False) == approx(port_branches(window port).body_h, rel=1e-9)`.
  - `test_delta_l_signs_on_the_p4_deck`: kind multi_pin gives ΔL > 0; kind two_pad gives ΔL < 0.
  - `test_rotated_decap` (Review Focus 1): the p2 deck's copper built as a Board in the test (plates, clearance, pads with `angle_deg`, vias), and the same board with every coordinate rotated about C1's centre by 90° and by 45°. ΔL at 90° is within 1e-4 relative of 0°; at 45°, within 3 %.
  - `test_envelope_reasons`: each reason above, from a fixture local_cases.json monkeypatched into the loader, plus `MAX_CELLS` monkeypatched low.
  - `test_local_validated_fails_closed` (Review Focus 4): missing file; stamp mismatch; `local_version()` None (`importlib.resources.files` monkeypatched to raise); a row past 15 %; a mean past 8 %; no rows of the kind. Each gives `(False, <exact reason>)`. A failing two_pad row leaves multi_pin `(True, "")`.
  - `test_cache_reuses_the_window`: two `solve_window` calls on the same window call `field_l` once; moving a via calls it again.
  
  In `engine/tests/test_packaging.py`, `test_packaging_ships_the_local_sources`: `build_sidecar.DATA` holds each `local/<LOCAL_SOURCES>` file. Task 7 extends it to local_cases.json.
- [ ] **Step 3: Run them to see them fail.** Run `python -m pytest -q engine/tests/test_local_correct.py engine/tests/test_packaging.py`. Expected: FAIL.
- [ ] **Step 4: Implement the 2D side.** Factor `chain_z` out of `_path_chain` and add `short_port`. Run `test_chain_refactor_is_bit_identical`: PASS. If it fails, restore the operation order; do not round.
- [ ] **Step 5: Implement `correct.py`** (all but `correct_ports`, which is Task 6). Add a DATA entry `("emsolver/pdn/plane/local/<f>", "emsolver/pdn/plane/local")` for each LOCAL_SOURCES file. local_cases.json goes into DATA and package-data in Task 7, which creates it.
- [ ] **Step 6: Run the tests to see them pass.** Run the Step 3 command and `python -m pytest -q validation/test_path_cases.py` (rows unchanged). Run ruff.
- [ ] **Step 7: Extend the two Task 4 timing tests to `solve_window`** (the field solve and its 2D side), keeping 5 s and 400 MB. On a miss, stop and report exactly as Task 4 Step 6 says.
- [ ] **Step 8: Commit.** `git commit -m "local: ΔL of a port, its envelope, cache and recorded gate"`.

### Task 6: ΔL in the plane run: branches, flags, rows and `[pdn] local_two_pad`

**Files:**
- Modify: `engine/src/emsolver/pdn/plane/branch.py`, `network.py`, `run.py`, `local/correct.py` (`correct_ports`); `engine/src/emsolver/project.py`, `results.py`, `report.py`, `rpc.py`; `docs/rpc.md`
- Test: `engine/tests/test_plane_run.py` (beside its `_in_fill_rail`, `_plate_pad_rail` and `demo_dc`), `test_project_io.py`, `test_rpc.py`, `test_results.py`, `test_report.py`

**Interfaces:**
- Consumes: Task 5's `solve_window`, `envelope`, `local_validated`, `LocalResult`; `paths.local_ports`; `threads.pmap`.
- Produces:
  - `Branches.local_h: float = 0.0` (H, the last field). It is in every entry of `l` for a port with nodes (as `_block` puts body_h) and on the tie for a port with no node.
  - `branch.local_branch(br: Branches | None, port: Port, local_h: float) -> tuple[Branches | None, str | None]`: (corrected Branches, None), or (br unchanged, reason). It refuses:
    - None: `"the port has no branch network"`;
    - a fallback: `"its branch fell back to the flat mounting L"`;
    - non-passive: `"the correction would make its branch non-passive"`. With nodes, that is when the smallest eigenvalue of `l + local_h + diag(plate_l)` is below `-SPD_RTOL ×` its largest |entry|. With no node, when `body_h + local_h < 0`.
  - network.py: the no-node tie block is `np.full((1, 1), 0.0 if br is None else br.body_h + br.local_h)`.
  - `correct.correct_ports(board, spec, cavities, ports, islands, branches, h) -> tuple[list[Branches | None], dict[str, LocalResult], list[Note]]`:
    - runs `pmap` over the ports in `local_ports(..., two_pad=spec.local_two_pad)`;
    - a port's reason is the first that holds, in this order:
      1. for a two-pad relief port with the switch off, `"the decap correction is off ([pdn] local_two_pad = false)"`;
      2. its kind's gate (`f"the local gate has not passed ({why})"`);
      3. `envelope`;
      4. `NotConverged` (`"the local solve did not converge"`);
      5. any other exception (`f"the local solve failed: {e}"`);
      6. `local_branch`'s refusal.
    - It never raises.
  - Notes (exact copy, INFO):
    - `f"{p.name} ({p.kind}): its pad on the plate is corrected by a local field solve: {local_h * 1e12:+.1f} pH"`;
    - `f"{p.name} ({p.kind}): its pad on the plate is not corrected by a local field solve: {reason}"`.
  - run.py:
    - `_build` calls `correct_ports` right after `h = plan.h`, before `_mesh`/`_pair_mesh`;
    - `_flag_notes(ports, notes) -> dict[str, list[Note]]`: a port's relief and plate-pad CAUTIONs, matched by the prefix `f"{p.name} ({p.kind}): "`, severity CAUTION, and "through a thermal relief" or "the part has no body strip". A corrected port's CAUTIONs are dropped;
    - `_Plane.local: dict[str, LocalResult]`;
    - `_port_rows(ports, islands, cols, local=None)` adds `"local_h"` and `"local"` for ports in `local`;
    - `_key` includes `spec.local_two_pad`.
  - results.py / report.py: a row holds the rail for relief or plate pads only when `p.get("local") != "corrected"`. The copy is unchanged.
  - rpc.py `_pdn_wire`: `local_h` and `local` when present.
  - project.py:
    - `RailSpec.local_two_pad: bool = True`;
    - `settings()` includes `"local_two_pad": False` only when it is off;
    - `rail_spec_from_dict` accepts a bool `local_two_pad` (the RPC shape);
    - `_rail_to_dict` writes `local_two_pad: False` only when it is off;
    - `load_project` reads the `[pdn]` table (the only key `local_two_pad`, a bool) into every rail. It refuses a `[[rail]]` table holding the key: `f"{where}: 'local_two_pad' is a project setting: put it in the [pdn] table"`. Other errors: `f"[pdn]: unknown setting {k!r}"`, `f"[pdn]: 'local_two_pad' must be true or false, got {v!r}"`;
    - `save_project` writes `[pdn]\nlocal_two_pad = false` after `[classify.overrides]` when any rail is off, and no `[pdn]` otherwise.

- [ ] **Step 1: Write the failing tests** in `engine/tests/test_plane_run.py`, using its `_in_fill_rail`, `_plate_pad_rail` and `demo_dc`. `local_validated` is monkeypatched to `(True, "")` unless a test says otherwise:
  - `test_local_h_is_placed_as_body_h`:
    - for a vias port, `branches[i].l == l_before + local_h` in every entry;
    - for a no-node path port, the tie block is `body_h + local_h`;
    - Z_board equals a hand stamp of the same series inductor.
  - `test_corrected_port_lifts_its_flag`:
    - `_plate_pad_rail(third=True)`: U1's row (three pads, multi_pin) keeps `plate_pads`, with `local == "corrected"` and `local_h > 0`;
    - the INFO note matches the exact copy, and the CAUTION is gone;
    - `report.verdict` no longer names it, and `validation_status` holds no reason for it.
  - `test_unvalidated_correction_is_never_applied`:
    - with `local_validated` `(False, "x")`, every Z, curve and verdict equals the run with `correct_ports` monkeypatched to return the branches unchanged (`np.array_equal`);
    - rows say `"not corrected: the local gate has not passed (x)"`, and the CAUTION and NOT SIGNED OFF stand.
  - `test_two_pad_decap_reads_lower_when_corrected`: in `_plate_pad_rail(third=True)`, C1 (two-pad, on its plate, not flagged) gets `local_h < 0`, and its loop L is lower than uncorrected.
  - `test_local_two_pad_off_reads_as_today`:
    - with `spec.local_two_pad False`, the two-pad decap's Z equals the gate-off run exactly, and its row has no `local` key;
    - `_in_fill_rail()` (two-pad relief) keeps its flag with `"not corrected: the decap correction is off ([pdn] local_two_pad = false)"`.
  - `test_non_passive_correction_is_refused` (Review Focus 2): with `solve_window` monkeypatched to a ΔL of −10 × the largest entry of the port's l, the row reads `"not corrected: the correction would make its branch non-passive"` and Z equals the gate-off run.
  - `test_failed_local_solve_reads_as_today` (Review Focus 3): `field_l` raises NotConverged for one port and ValueError("x") for another. The run completes, the reasons are exact, and Z equals the gate-off run.
  - `test_element_only_rerun_solves_no_window`: a second run with a changed decap value calls `field_l` zero times.
  - `test_ports_are_corrected_on_the_pool`: a spy on `threads.pmap` sees one call over the set.
  
  In `test_project_io.py`:
  - `test_pdn_local_two_pad`: load, settings and save; the refusals with exact messages; a default project's saved bytes are unchanged.
  - `test_local_two_pad_round_trips_through_the_rpc` (Review Focus 5): `project.open` on a file with `[pdn] local_two_pad = false` returns rails carrying `local_two_pad: false`. `project.save` with those rails writes `[pdn]`. Reopened, every rail is off, and `pdn.run` on such a rail reads its two-pad decap as today.
  
  In `test_results.py` / `test_report.py`: a corrected row holds nothing; a not-corrected row holds as before.
- [ ] **Step 2: Run them to see them fail.** Run `python -m pytest -q engine/tests/test_plane_run.py engine/tests/test_project_io.py -k "local or pdn"`. Expected: FAIL.
- [ ] **Step 3: Implement the engine side:** `branch.py`, `network.py`, `correct_ports`, `run.py`.
- [ ] **Step 4: Implement the rest:** `project.py`, `results.py`, `report.py` and `rpc.py`. In docs/rpc.md:
  - the `local_h` and `local` row fields;
  - `local_two_pad` on rails: project.open, project.save and pdn.run;
  - the hold rule.
- [ ] **Step 5: Run the tests to see them pass.**
  - Run the new tests, `python -m pytest -q engine/tests` (goldens unchanged: no demo port is in the set) and `python -m pytest -q validation`.
  - Run `python -m pytest -q engine/tests/test_perf.py` (the 30 s gate) and `python -m pytest -q engine/tests/test_kria_k26.py`. Until Task 7 the gate is closed, so Kria gains only "not corrected" INFO notes. If its reference test compares notes, regenerate it in Task 8, not here.
  - Run ruff.
- [ ] **Step 6: Commit.** `git commit -m "plane: local correction on the port's tie, its flags, rows and [pdn] local_two_pad"`.

### Task 7: The gates: held-out and body decks scored, local_cases.json

**Files:**
- Create: `validation/local_harness.py`, `validation/make_local_cases.py`, `engine/src/emsolver/pdn/local_cases.json` (written by it)
- Modify: `validation/test_local_cases.py`, `validation/README.md`, `tools/fasthenry/README.md`, `engine/pyproject.toml` and `engine/packaging/build_sidecar.py` (local_cases.json in package-data and DATA), `engine/tests/test_packaging.py` (`test_packaging_ships_the_local_sources` asserts local_cases.json too)

**Interfaces:**
- Consumes: Tasks 1, 2, 4 and 5; `make_cases.LOCAL_*` and `PENDING`; `validation.local_boards`; `validated.path_l`, `path_l_with_body`, `chain_z`.
- Produces:
  - `local_harness.CASES: dict[str, str]`: case name to kind, the multi_pin and two_pad table below;
  - `local_harness.l2d_whole(case: dict) -> float | None`: path_l or path_l_with_body for path decks; `chain_z` on the synthetic board with its far short for whole-board window decks; None for Kria windows;
  - `local_harness.row(name: str) -> dict`: one local_cases.json row;
  - `make_local_cases.rows() -> list[dict]`, `envelope(rows) -> dict`, `main()`.

| kind | non held out | held out | Kria |
|---|---|---|---|
| multi_pin | FAMILY (Task 4) | local_p2_gap0p1, local_p2_gap0p4, local_p6, local_qfn16_ep, local_th_connector, local_three_pad_via_in2 | local_kria_j_som240_1 |
| two_pad | LOCAL_BODY | local_p2_gap0p1_body, local_p2_gap0p4_body, local_p6_body, local_0402_relief_body | local_kria_c115 |

The corrected row's fields:
- `corrected_h = l2d_whole + dl_h` for decks solved whole;
- `corrected_h = l2d_h + dl_h = field_h` on W for a Kria window, whose deck is W itself;
- `error = corrected_h / fasthenry_h − 1`;
- `field_error = field_l(whole deck) / fasthenry_h − 1`.

`conv` is |ΔL(variant) − ΔL| / L_2D(W) for g/2, 1.5 m, 1.5 R_RET and h_W/2.

- [ ] **Step 1: Check provenance before any scoring.**
  - `mc.PENDING == ()`.
  - `git log --oneline -- engine/src/emsolver/pdn/mount_l_cases.json` shows the recording commits of batches A to C. None of them holds scoring code.
  - If a batch is not recorded, wait. Do not score anything held out until it is.
- [ ] **Step 2: Write the failing tests** in `validation/test_local_cases.py`:
  - `test_local_decks_recorded`: PENDING is empty and every LOCAL case is in the JSON. `test_field_solver_on_the_decks` keeps FAMILY and LOCAL_BODY. The held-out decks' field errors are rows of `test_local_gate`, so a held-out miss fails that kind's gate and does not turn the suite red.
  - `test_local_gate`, against a literal `GATE_OUTCOME = {"multi_pin": ..., "two_pad": ...}` that Step 5 fills from the scoring:
    - it prints case, kind, held out, FastHenry, field, 2D, ΔL, corrected, error and conv;
    - per kind, `local_validated(kind)[0] == GATE_OUTCOME[kind]`;
    - for a kind recorded True, every non-Kria row has `|field_error|` ≤ 0.05, every row has `|error|` ≤ 0.15 (Kria rows too), the mean `|error|` is ≤ 0.08 and every `conv` value is ≤ 0.03. The tolerances are literals in the test;
    - for a kind recorded False, at least one row breaks one of them, and `local_validated(kind)` gives that row's exact reason.
  - `test_envelope_covers_the_rows`: per kind, the envelope's ranges are the rows' min and max.
  - `test_local_cases_json_no_drift`: `rows()` equals the recorded rows within 1e-6 relative per number, and `version == local_version()`.
- [ ] **Step 3: Run them to see them fail.** Run `python -m pytest -q validation/test_local_cases.py`. Expected: FAIL (no harness, no local_cases.json).
- [ ] **Step 4: Implement the harness and `make_local_cases.py`.** Add `("emsolver/pdn/local_cases.json", "emsolver/pdn")` to DATA and `local_cases.json` to the `emsolver.pdn` package-data.
- [ ] **Step 5: Score once.** Run `python validation/make_local_cases.py` once, in the background, logging to `out/local_cases.log`. This is the held-out decks' one scoring.
  - Fill `GATE_OUTCOME` from the scored rows.
  - If a row fails, do not tune and do not change the local package. Record the rows as they are and set that kind False: `local_validated` then fails closed for it, and its flags stay.
  - A field-alone miss on a held-out deck is checked for the deck's own convergence (batch D, `_fine`) exactly as in Task 4.
- [ ] **Step 6: Run the tests.** Run `python -m pytest -q validation/test_local_cases.py validation/test_path_cases.py validation/test_plane_mount.py` and `python -m pytest -q engine/tests/test_packaging.py`. Expected: PASS, with gate outcomes as recorded.
- [ ] **Step 7: Update the READMEs.**
  - validation/README.md: the local gate, its tolerances, its rows and how to regenerate them. The relief and plate-pad rows of test_path_cases stay known limits of the uncorrected 2D, and their corrected rows are gated here.
  - tools/fasthenry/README.md: the reference values of the new decks.
- [ ] **Step 8: Commit.** `git commit -m "validation: the local field solve against FastHenry, held-out decks scored once"`. Report each kind's gate outcome and the full table.

### Task 8: Kria, the goldens, the app fields and the docs

**Files:**
- Modify: `engine/tests/test_kria_k26.py`, `engine/tests/data/kria_k26_reference.json` (regenerated), the demo goldens under `engine/tests/data/` (recaptured if they move), `docs/kria-k26-plane-model.md`, `README.md` (Project file), the goldens doc (docs/superpowers/plans/2026-12-18-pdn-plane-solver-goldens.md, if goldens move), `app/src/engine/types.ts`, `app/src/nets/connection.ts`, `app/src/nets/connection.test.ts`

**Interfaces:**
- Consumes: Task 6's rows and notes; Task 7's local_cases.json.
- Produces:
  - `PdnPort.local_h?: number` and `local?: string`; `Rail.local_two_pad?: boolean` (absent means on).
  - `connectionText` appends one clause when `p.local` is present: `; corrected by a local field solve: ${sign}${oneDecimal(|local_h|, 'H')}` (e.g. `through vias; corrected by a local field solve: +92.3 pH`), else `; ${p.local}`.

- [ ] **Step 1: Write the failing tests.**
  - test_kria_k26.py, `test_every_regulator_and_decap_is_in_the_plane_model` gains:
    - the set is J_SOM240_1 plus 15 two-pad decaps: 5 on SOM_5V0, 4 on PS_3V3 and 6 on PS_1V2. That is 16 rows with `local`;
    - each row is `"corrected"` exactly when its kind's gate passes and the port is in the envelope; otherwise it carries its exact reason;
    - the relief classification is unchanged (`{"SOM_5V0": {"J_SOM240_1": ["C59", "C60", "D60"]}}`).
  - `test_local_correction_time_per_rail`: `correct_ports`' wall time is ≤ 60 s on each Kria rail. The test prints seconds per corrected port and the peak MB of the slowest (tracemalloc).
  - `test_decap_correction_verdicts`: runs every Kria rail with `local_two_pad` on and off and asserts that the set of rails whose verdict goes FAIL → PASS only with it on equals the literal `DECAP_FAIL_TO_PASS` (filled in Step 3).
  - connection.test.ts: the corrected and not-corrected clauses, exact.
- [ ] **Step 2: Run them to see them fail.** Run `python -m pytest -q engine/tests/test_kria_k26.py -k "plane_model or local or decap"` and `cd app && npx vitest run src/nets/connection.test.ts`. Expected: FAIL.
- [ ] **Step 3: Implement and measure.**
  - Implement the app fields and the clause.
  - Run the Kria rails and the two demos (examples/demo, examples/demo-kicad10) with the switch on and off. Fill `DECAP_FAIL_TO_PASS` and write the list into docs/kria-k26-plane-model.md. That list (Kria and demos) goes in the PR description.
  - Regenerate the Kria reference: `EMSOLVER_REGEN_KRIA=1 python -m pytest engine/tests/test_kria_k26.py -k reference`.
  - Recapture the demo goldens: `EMSOLVER_RECAPTURE_GOLDENS=1 python -m pytest -q engine/tests -k golden`. Expected: no change, because no demo port is in the set. If any moves, add its before/after rows to the goldens doc.
- [ ] **Step 4: Update the docs.**
  - docs/kria-k26-plane-model.md gains a before/after table per corrected port (ΔL, the rail's worst |Z|, its verdict, before and after), the corrected-port times and memory, and the FAIL → PASS list.
  - The README "Project file" section gets `[pdn] local_two_pad` (default true; what turning it off does; the decap correction has its own gate).
- [ ] **Step 5: Run everything.**
  - `python -m pytest -q engine/tests validation`;
  - `python -m pytest -q engine/tests/test_perf.py` (the 8-layer 30 s gate);
  - `cd app && npm run typecheck && npm test`;
  - ruff.
  
  Expected: PASS.
- [ ] **Step 6: Commit.** `git commit -m "Kria and demos on the local correction; app port tooltip; docs"`. The report carries:
  - the before/after tables;
  - the per-port times and memory;
  - both gates' outcomes;
  - the FAIL → PASS list for the PR.

## Decisions where the spec is silent

- **Deck order.** The spec's task 5 writes the held-out and body decks. Here they are defined and started in Task 2, so that FastHenry runs during Tasks 3 to 6, and they are scored in Task 7. The order "written, run, recorded, then scored" is kept.
- **Pending decks.** The drift test needs every defined deck recorded. `PENDING` lets definitions and inputs be committed first, as provenance, and Task 7 asserts it is empty.
- **The body runs' options.** §2's body values were solved without `PATH_FH_OPTS`. Recording through the tool uses them, so agreement is checked within 0.5 %, not 0.01 pH.
- **Formats.** The path format cannot hold multi-pad terminals or plated holes. The QFN, TH and three-pad held-out decks are small whole synthetic boards (10 × 6 mm, sized for the uniform lattice's memory) written by the window writer. They get a real corrected-2D test (2D of the whole board + ΔL(W) vs FastHenry).
- **Kria windows.** On a Kria window the corrected 2D is L_field(W) by construction. The deck is W, so 15 % (§8.6) and 5 % (§8.2) measure the same number. The plan keeps §8.6's 15 % for Kria and records the field error.
- **The Kria gates.** §8.6 says the Kria decks gate "Kria's" flags, but the engine has no notion of a board. Each Kria row joins its kind's gate, so a miss holds that correction everywhere (conservative).
- **Held-out body decks.** §10 needs "the held-out body decks" (plural), and only the 0402 is named with a body. The p2 separations and the 6 mm pitch are written in both forms, so both gates have held-out evidence.
- **Finer references.** A finer FastHenry reference is a new deck `<case>_fine`. The existing deck stays bit-identical.
- **`window_board`'s signature.** It gains a keyword `islands=()`, because the spec's signature has no way to hold a path port's islands. `whole_board` is the "solved whole" counterpart.
- **Carrying the switch.** `[pdn] local_two_pad` is a project table, but the RPC and the app carry rails only. The setting travels on each rail dict (`local_two_pad: false`), and save writes `[pdn]` when any rail is off (the conservative reading). A project with no rail keeps no `[pdn]` table on save.
- **The stamp in the sidecar.** The stamp needs the package's source: the sources ship as sidecar data, and an unreadable source fails closed.
- **Passivity.** A negative ΔL can make a branch non-passive. Such a correction is refused with its reason.
- **Where times are logged.** §8.7's "logged in the report" is read as the implementation report and the Kria doc. The ports rows carry only `local_h` and `local` (§7).
