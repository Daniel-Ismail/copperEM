# Ports Fed Through Copper Outside the Plane Model: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every regulator, decap and load of a rail reaches the 2D plane model through its real copper. A pad on a
plate becomes a plate node. Traces, pours and vias outside the plates become jointly reduced R+L path islands. All of
it is gated against closed forms and FastHenry, and the Kria K26 board runs on the plane model with nothing dropped.

**Architecture:**
- **Pads on a plate.** `pdn/plane/ports.py` gives a pad lying on a plate of its net a node ("P" key) with a zero
  branch.
- **Path islands.** A new module `pdn/plane/paths.py` builds a cut-cell R network and L network on each island: the
  rail-net or reference-net copper that the plates do not hold, reachable from a port's pads. It reduces both onto the
  island's terminals (the port ties plus up to 8 entry columns) by a Schur complement. `z_island` gives the
  terminal-referenced Z_R·s(f) + jωL.
- **Plane solve.** `mesh.build_system` adds the entries as port columns. `network.z_board` generalises its
  `[W −T; Tᵀ 0]` system to branches that start at a column (incidence A, W = AᵀZ_vA + Z_branch), so an island is a
  block of branches from its ties and entries to its reference entry.
- **Integration and outputs.** `plane/run.py` wires it in. Results, RPC, report and app show each port's connection.

**Tech Stack:** Python 3.11-3.13, NumPy, SciPy (sparse), Shapely; FastHenry 3.0.1 (references only, tools/fasthenry);
React 19 + TypeScript + Vitest + Playwright.

**Spec:** `docs/superpowers/specs/2026-12-21-copper-path-ports-design.md` (the addendum, approved by Daniel 2026-12-21
23:58Z), on top of `docs/superpowers/specs/2026-12-18-pdn-plane-solver-design.md` (§4 ports and branches, §5 solver,
§8 validation).

## Global Constraints

- **Authorship.** Commits are authored and committed as `Daniel-Ismail <57634463+Daniel-Ismail@users.noreply.github.com>`.
  No co-author or tool attribution trailers. No mention of AI tools in code, docs or commit messages.
- **Dependencies.** No new runtime dependency (numpy, scipy, shapely only).
- **Legacy model untouched.** `plane_model = "cavity"` and `pdn/cavity.py` stay numerically unchanged, and the DC
  solver's results stay bit-identical (DC goldens and validation unchanged). The R-CI.6 legacy fallback stays for a
  regulator this design still cannot connect.
- **Spec values, verbatim:**
  - `PAD_ON_PLATE_TOL = 0.05 mm` (to `Cavity.poly`).
  - `PATH_MIN_SHARE = 5 %`, `PATH_MAX_NODES = 8` (per island).
  - CAUTION when a path is longer than λ/10 at f_max.
  - FastHenry path gate: each case within 15 %, mean |error| within 8 %.
  - Path R within 2 %.
  - End to end: |Z_in| at 100 kHz within 5 %; lumped chain below 1 MHz within 10 %.
  - Kria cost ≤ 1.3× today's plane-model times (31 s, 64 s, 2 s).
- **Island physics** (spec, "Approach B"):
  - Both networks:
    - Islands are reduced jointly (all of an island's ports at once), never one port at a time.
    - R from σt per layer plus via-barrel conductances, as the DC solver.
  - L weights:
    - **Per cell:** μ0·h_ret·F. h_ret is the stackup distance to the nearest other layer holding copper of the rail or
      the reference net at the cell's XY. F is the Hammerstad microstrip factor of the local width at h_ret
      (`mounting.microstrip_l_per_m(w, h) · w / (μ0 h)`).
    - **No copper facing a cell:** h_ret is the distance to the farthest copper layer, and the island gets a CAUTION.
    - **Via barrels:** the mounting model's barrel formula.
- **The 8-layer perf test still passes:** 30 s on 4 physical cores, ruling R-CI card.
- **Code style:** ruff clean, 120 columns, docstrings in the house style (module docstring states the model, function
  docstrings state contracts).

## Review Focus

1. **A port with islands on both nets.** For example, rail pad on a trace and GND pad on a pour island: both islands
   in series in its loop, and Z_in finite. Test in Task 4.
2. **An island whose copper never meets a plate inside PATH_WINDOW_MAX_M.** The port is left out with a note naming
   the copper searched, with no exception. For the VRM, the R-CI.6 legacy fallback applies. Test in Task 3 and Task 6.
3. **An island carrying a port whose element is open.** For example, a load, or a decap port with no group. The
   system stays non-singular and Z_in matches the island-free case when the island is a short. Test in Task 4.
4. **A reference-net island on a board where GND is everywhere.** The window doubling stops at PATH_WINDOW_MAX_M. The
   island build for one port stays under 2 s on Kria. Test in Task 8.
5. **An entry on a plate that two cavities share.** For example, In1 GND bounding F.Cu/In1 and In1/In2. It attaches
   in the cavity facing the island's port pads, never in both. Test in Task 4.

---

### Task 1: Cache key with the source, and wave-4 review minors

**Files:**
- Modify: `engine/src/emsolver/pdn/plane/run.py` (`_key`, ~408)
- Modify: `engine/src/emsolver/rpc.py` (legacy-job refusal wording)
- Modify: `engine/src/emsolver/pdn/plane/run.py` or `engine/src/emsolver/findings.py` (warning for l_eff None)
- Test: `engine/tests/test_plane_run.py`, `engine/tests/test_rpc_pdn.py` (or the file holding the refusal tests)

**Interfaces:**
- Produces: `_key(board, spec, decap_refs, f_top)`, unchanged signature, now also hashes `spec.source_ref`.

- [ ] **Step 1: Failing test `test_vrm_note_survives_a_cached_entry_of_another_source`.** Run a spec with
      `source_ref=None`, then the same rail with `source_ref` set to the load's ref, back to back without clearing
      the plane cache. Assert the second result's warnings contain the `_vrm_note` text, and that the first result's
      do not. Remove the cache clearing in `test_vrm_rule_only_for_a_vrm_role` that hid this.
- [ ] **Step 2: Failing test `test_capacitive_loop_decaps_are_named_in_one_caution`.** On the synthetic board of
      `test_effectiveness_none_for_a_capacitive_loop` (7a03e5e), assert exactly one CAUTION warning naming every ref
      whose `l_eff_h` is None. The text: `"<refs> reach the load only capacitively in the plane model (no conductive
      path to it on the planes): no loop inductance"`.
- [ ] **Step 3: Failing test.** The refusal text of `pdn.effectiveness`, `pdn.touchstone` and `fullwave.*` on a
      legacy-model job ends with `"or a fallback to the legacy model (see the job's warnings)"`.
- [ ] **Step 4: Implement.**
  - Add `spec.source_ref` to the `_key` tuple.
  - Emit the CAUTION from `plane/run.py` where the effectiveness rows are made.
  - Fix the RPC wording.
  - Update docs/rpc.md wherever it quotes that text.
- [ ] **Step 5: Run the tests.** `python -m pytest engine/tests/test_plane_run.py engine/tests -k "rpc or plane_run" -q`
      passes. Run `ruff check engine`.
- [ ] **Step 6: Commit.** `pdn: cache key holds the source; name capacitive-loop decaps; legacy refusal wording`

### Task 2: A pad on a plate is a node of the plate

**Files:**
- Modify: `engine/src/emsolver/pdn/plane/ports.py` (Port, `_port`)
- Modify: `engine/src/emsolver/pdn/plane/branch.py` (`port_branches`)
- Modify: `engine/src/emsolver/pdn/plane/mesh.py` (columns accept "P" nodes; no change expected beyond docs)
- Test: `engine/tests/test_plane_ports.py`, `engine/tests/test_plane_branch.py`, `validation/test_plane_rect.py`

**Interfaces:**
- Produces:
  - `PAD_ON_PLATE_TOL_M = 0.05e-3` (ports.py).
  - `Port.connection: str = "vias"`, a new last field with a default: `"vias" | "on_plate" | "path"`.
  - Pad nodes: `ViaNode(key=f"P{ref}.{number}", net, cavity, xy=pad centre, r=min(pad w, h)/2, sign)` with
    `plate_l = 0.0`.
  - `Branches` for such a port: `l = zeros((k, k))`, `fallback=False`, `tied=False`, `note=None`. `_checked` is
    skipped for it.

- [ ] **Step 1: Failing tests in test_plane_ports.py.**
  - `test_link_pad_on_the_rail_plate_is_a_node`: a two-layer board. Rail fill on F.Cu, GND fill on In1. A 0R link
    "R1" with pad 1 on net "SW" and pad 2 on the rail, lying on the F.Cu rail fill. The VRM `source_ref="R1"`. Assert:
    - its Port has `connection == "on_plate"`;
    - one node `key == "PR1.2"` in that cavity, at the pad centre;
    - `r == min(w, h)/2`;
    - `plate_l == (0.0,)`;
    - no "not locally connected" note.
  - `test_pad_off_the_plate_by_more_than_the_tolerance_is_not_a_node`: the same pad moved 0.06 mm outside the fill
    gives no node, with today's note.
  - `test_decap_with_a_via_node_is_unchanged`: the demo board's ports are identical to before. Compare to a frozen
    copy of `find_ports` on the demo board.
- [ ] **Step 2: Failing test in test_plane_branch.py.**
  - `test_on_plate_port_has_a_zero_branch`: `port_branches` gives `l` all zeros, shape (k, k), not tied, no note.
- [ ] **Step 3: Failing validation test in validation/test_plane_rect.py.**
  - `test_case_1_with_pad_ports_on_the_plate`: validation case 1's rectangle, with both ports as 2 × 2 mm pads lying
    on the upper plate (no vias). Z11 and Z21 come out of `z_board` with `z_vias_direct`, at case 1's frequencies.
  - Compare against the analytic modal sum (`pdn/cavity.py`'s, with the port as the pad's square), at case 1's own
    tolerance.
- [ ] **Step 4: Implement rule A in `_port`.** It applies only when the port gets no node from its vias (`nodes` empty
      after the cavity loop) and the part has no pad on the other net of the pair, as in the regulator 0R link:
  - Each pad of the port's own net on its mounting layer whose distance to a cavity's `poly` is ≤
    `PAD_ON_PLATE_TOL_M` gives a node in that cavity, and that layer is that cavity's plate of the pad's net.
  - The sign is that of a via of the pad's net entering that cavity.
  - `connection = "on_plate"`, and no "not locally connected" note.
  - Decaps with a reference pad keep today's handling; Task 3's islands cover them.
- [ ] **Step 5: Run the tests.** The three test files pass, and so does
      `python -m pytest engine/tests -q -k "plane"`.
- [ ] **Step 6: Commit.** `pdn: a pad lying on a plate of its net is a node of that plate`

### Task 3: Path islands: extraction and joint R+L reduction

**Files:**
- Create: `engine/src/emsolver/pdn/plane/paths.py`
- Modify (only if a helper must be shared): `engine/src/emsolver/dc/network.py`, `engine/src/emsolver/dc/vias.py`.
  Extract the cut-cell link builder into a function, with DC results bit-identical.
- Test: `engine/tests/test_plane_paths.py`

**Interfaces:**
- Consumes: `Port`, `ViaNode`, `PAD_ON_PLATE_TOL_M` (Task 2); `Cavity`; `dc.grid.rasterize`; `dc.vias` barrel helpers;
  `mounting.microstrip_l_per_m`; `physics.z_surface`; `constants.RHO_CU_20`, `MU0`.
- Produces, in `paths.py`:

```python
PATH_H_M = 0.1e-3           # cut-cell size of path networks (faces carry narrow tracks exactly, as the DC solver)
PATH_WINDOW0_M = 4e-3       # first window: this far beyond the island's port pads' bounding box
PATH_WINDOW_MAX_M = 32e-3   # the window doubles up to this
PATH_WINDOW_RTOL = 0.02     # doubling stops when every port's path L changes by less than this
PATH_EDGE_SEG_M = 1e-3      # a run of plate-edge contact is split into entries at most this long
PATH_MIN_SHARE = 0.05
PATH_MAX_NODES = 8

@dataclass(frozen=True)
class PathIsland:
    key: str                         # f"I{net}.{n}"
    net: str                         # spec.net or spec.ref_net
    ports: tuple[str, ...]           # Port.name of each port whose pads of `net` sit on it (ports order)
    entries: tuple[ViaNode, ...]     # entry columns; entries[0] is the reference terminal
    plate_l: tuple[float, ...]       # per entry: its barrel through the near plate (as Port.plate_l); 0 at a plate edge
    r_dc: np.ndarray                 # (T, T) ohm, T = len(ports) + len(entries) - 1: terminals = ports, then entries[1:],
                                     # referenced to entries[0]; symmetric positive definite, read-only
    l: np.ndarray                    # (T, T) H, same terminals; symmetric positive definite, read-only
    t_eff: float                     # m, current-weighted copper thickness of the inductive solve (skin scaling)
    port_r_ohm: tuple[float, ...]    # per port: its own path, the others open, all entries shorted together
    port_l_h: tuple[float, ...]
    port_mm: tuple[float, ...]       # per port: inductive-current-weighted path length
    notes: tuple[Note, ...]

def find_islands(board: Board, spec: RailSpec, cavities: list[Cavity], ports: list[Port]
                 ) -> tuple[list[PathIsland], list[Note]]: ...
def z_island(isl: PathIsland, f: np.ndarray) -> np.ndarray:  # (F, T, T): r_dc * s(f) + j w l,
    # s(f) = Re z_surface(f, RHO_CU_20, t_eff) / (RHO_CU_20 / t_eff)
```

**Approach (decided here; the builder writes the code):**
- **Which ports get islands.** A port with no node after Task 2 gets one island search per net of the pair it has
  pads on. The exception is pads on a plate of their own net (they are the plate; no series term). Ports whose
  islands on one net touch share one island (union by copper connectivity).
- **Copper.** The island's net on every layer (tracks, arcs, pads, fills, vias) minus each cavity's `poly` on that
  cavity's plate layer of that net. Keep only the connected part reachable from the ports' pads, inside the window.
- **Window.**
  - Start at `PATH_WINDOW0_M`. Double while no entry is reached, or while any port's L changes by more than
    `PATH_WINDOW_RTOL`, up to `PATH_WINDOW_MAX_M`.
  - At the cap with no entry, there is no island: a note for each port, naming its net, the layers searched and the
    window.
- **Entries.**
  - Island cells adjacent to a plate's `poly` on that plate's layer, plus island via barrels connected to a plate of
    the net inside an overlap.
  - A plate-edge contact run is split into segments ≤ `PATH_EDGE_SEG_M`. Each segment is one entry at its
    current-weighted centre, just inside the poly, with `r = segment length / 4` (a strip's equivalent radius) and key
    `f"E{island key}.{k}"`. A via entry keeps the via's key.
  - Each entry attaches in the cavity whose plate it touches on the side facing the island's port pads' mounting
    layer (Review Focus 5).
  - Shares come from the inductive solve with every port tie held at 1 and every entry at 0. Fold entries below
    `PATH_MIN_SHARE` into the nearest kept one (merge their cells into its terminal). Then keep at most
    `PATH_MAX_NODES`, the largest, and fold the rest the same way.
  - entries[0] is the largest share.
- **Weights.**
  - **R link:** σt·face/h, as the DC solver, plus via-segment conductances (`dc.vias`).
  - **L link:** inverse inductance face/h / (μ0·h_ret·F), using Global Constraints' h_ret. Where the facing copper is
    copper of the same island (a pair carrying the loop's out and back currents), each of the two cells gets half the
    weight, μ0·h_ret·F/2: the pair's loop energy is split between its two conductors.
  - **Local width w:** the source track's width for a track cell, else w ≥ 10·h_ret (F = 1).
  - **Via barrel:** the mounting model's barrel term over its span.
- **Reduction.** A terminal is a group of cells held equipotential (a port's pads, an entry's cells). Take the Schur
  complement of each Laplacian onto the terminals, drop entries[0]'s row and column, then invert. That gives r_dc and
  l. Notes, all CAUTION:
  - a singular network, with today's port note;
  - no copper facing a cell;
  - path longer than λ/10 at f_max. Task 6 makes this note, since it needs f_max.

- [ ] **Step 1: Failing tests in `test_plane_paths.py`, all on small synthetic boards built in the test.**
  - `test_strip_r_matches_closed_form`: a 20 mm × 0.5 mm × 35 µm trace from a pad to a plate edge. Assert
    `port_r_ohm[0] == approx(RHO_CU_20 * 20e-3 / (0.5e-3 * 35e-6), rel=0.02)`.
  - `test_l_corner_r_matches_counted_squares`: an L of two 10 mm arms. Assert R within 2 % of ρ/t × (squares,
    with 0.56 for the corner square).
  - `test_wide_strip_l_is_mu0_h_l_over_w`: a 10 mm wide, 20 mm long strip at h = 0.2 mm over a full GND fill on the
    next layer. Assert `port_l_h[0] == approx(MU0 * 0.2e-3 * 20e-3 / 10e-3, rel=0.03)`.
  - `test_narrow_strip_l_is_microstrip`: w = 0.2 mm, h = 0.2 mm, 20 mm. Assert within 5 % of
    `microstrip_l_per_m(0.2e-3, 0.2e-3) * 20e-3`.
  - `test_two_ports_on_one_trace_are_solved_jointly`: two pads 1 mm apart at the far end of one 20 mm trace. Assert:
    - `isl.ports` holds both;
    - the off-diagonal `l[0, 1]` ≥ 0.9 × the trace's L;
    - `r_dc[0, 1]` ≥ 0.9 × its R (the shared copper appears in both).
  - `test_entries_are_folded_and_capped`: a pour island meeting the plate along 30 mm of edge. Assert:
    - `len(entries) <= 8`;
    - every kept share ≥ 5 %;
    - entries[0] has the largest share.
  - `test_no_plate_in_reach_gives_a_note_not_an_island`: a trace that never meets a plate within 32 mm gives no
    island, and a note naming the net and "32 mm".
  - `test_shared_plate_entry_attaches_in_the_cavity_facing_the_parts`: Review Focus 5.
  - `test_z_island_skin_scaling`: s(f) = 1 at 1 kHz. At 1 GHz, s equals Re z_surface / (ρ/t) within 1e-12.
  - `test_dc_results_unchanged`: if dc/ was touched, `run_dc` on the demo board is bit-identical to the pre-change
    golden (the existing DC golden test covers this; name it in the report).
- [ ] **Step 2: Run the tests.** They fail with ImportError.
- [ ] **Step 3: Implement** paths.py as above.
- [ ] **Step 4: Run the tests.** `python -m pytest engine/tests/test_plane_paths.py engine/tests -k "dc" -q`
      passes.
- [ ] **Step 5: Commit.** `pdn: path islands: copper outside the plates reduced jointly to R and L at its terminals`

### Task 4: Islands in the plane solve

**Files:**
- Modify: `engine/src/emsolver/pdn/plane/mesh.py` (`build_system(..., islands=())`)
- Modify: `engine/src/emsolver/pdn/plane/network.py` (`port_columns`, `_lift`, `_system`, `z_board`,
  `column_currents`)
- Modify: `engine/src/emsolver/pdn/plane/modal.py`, `direct.py` (only if Vp must count the new columns: they are port
  columns)
- Test: `engine/tests/test_plane_network.py`, `engine/tests/test_plane_mesh.py`

**Interfaces:**
- Consumes: `PathIsland`, `z_island` (Task 3).
- Produces:
  - `build_system(cavities, ports, stitches, h, islands: list[PathIsland] = ())`. The island entries are port
    columns with `port_of = len(ports) + island index` (≥ 0, so every `port_of >= 0` consumer counts them) and
    `port_plate_l` = the island's `plate_l`.
  - `z_board(z_vias, f, ports, branches, cols, islands: list[PathIsland] = ())`, same return. A port on an island is
    kept even with no node.
  - `column_currents(..., islands=())`.

**System (decided here):**
- Every branch b runs from a "from" (a port tie, or a column) to a column. Its incidence column A_b has +1 at its
  to-column and −1 at its from-column, if that is a column.
- W(f) = AᵀZ_v(f)A + Z_br(f). Z_br is the block diagonal of the ports' jω(l_p + diag(plate_l)), as today, and of
  each island's `z_island(f)` (+ jω diag(plate_l) on its entry rows).
- An island contributes one branch per terminal:
  - port k's tie to entries[0]'s column;
  - entry e's column to entries[0]'s column.
- T keeps one +1 per tie branch and 0 on entry branches.
- Z_board = (TᵀW⁻¹T)⁻¹, as today. For selection-only incidence this reduces exactly to today's system: today's tests
  must pass unchanged.

- [ ] **Step 1: Failing tests in test_plane_network.py.**
  - `test_no_islands_is_bit_identical`: the demo board's `z_board` with `islands=()` equals today's to 0 ulp.
  - `test_single_entry_island_adds_its_impedance`: one port on an island with one entry. Assert
    `Z_board[f, 0, 0] == Z_v[f, e, e] + z_island(isl, f)[0, 0]` within 1e-12 relative.
  - `test_two_ports_share_their_trace`: two decap ports on one trace island, single entry, with the elements
    attached. Assert `z_in` equals the hand-built lumped circuit Z_v,ee + Z_shared + (Z_1‖Z_2 with their own legs)
    within 1e-9.
  - `test_open_port_on_an_island_keeps_the_system_regular`: Review Focus 3. A load-only port on the island; Z_in is
    finite. With z_island set to 1e-9·I it matches the island-free board's Z_in within 1e-6.
  - `test_port_with_islands_on_both_nets`: Review Focus 1. A decap whose rail pad sits on a rail trace island and
    whose GND pad sits on a GND pour island: both island blocks are in its loop, and Re Z_in at 100 kHz ≥
    r_rail + r_gnd.
  - `test_column_currents_with_islands`: the per-column currents sum to the port current.
- [ ] **Step 2: Failing test in test_plane_mesh.py.** `test_island_entries_are_port_columns`: `port_of`, `node_of` and
      `port_plate_l` include the entries; `port_columns` maps them.
- [ ] **Step 3: Implement.** Keep `_system`'s dense per-frequency solve and its RHS blocking (`_blocks`).
- [ ] **Step 4: Run the tests.** `python -m pytest engine/tests -q -k "plane"` passes, and so does
      `python -m pytest validation -q -k "plane"`. Every existing case is unchanged.
- [ ] **Step 5: Commit.** `pdn: the plane solve takes path islands as branches between their ties and entry columns`

### Task 5: Validation of pads on plates and paths (FastHenry, closed forms, end to end)

**Files:**
- Modify: `tools/fasthenry/make_cases.py` (a new `path_cases` set), with its run outputs recorded into
  `engine/src/emsolver/pdn/mount_l_cases.json` under `"path_cases"`
- Create: `validation/test_plane_paths.py`
- Modify: `engine/src/emsolver/pdn/plane/validated.py` (case "9": reduced path gate), `validation/make_plane_cases.py`,
  `engine/src/emsolver/pdn/plane_cases.json` (regenerated), `validation/README.md`, `tools/fasthenry/README.md`

**Interfaces:**
- Consumes: Tasks 2-4. FastHenry2 as built by tools/fasthenry (build it from its README if the binary is missing).
- Produces:
  - `validated.TOL["9"] = 0.15`.
  - `REQUIRED_PATHS`: the case names below.
  - `plane_model_validated()` fails closed if case 9 fails.

**Cases** (spec, "Validation"). FastHenry draws the whole chain: plates as meshed planes, path copper, vias, the
part's pads. The compared quantity is the loop L at the part's pads at `F_FASTHENRY`, with the far closure as case 5
(R20.5):
- `path_strip_w{0.2,0.5,2}_h{0.1,0.2,0.4}`: 20 mm traces over a plane, from the pad to a plate edge (9 cases).
- `path_l_via`: an L-shaped trace ending on a via into an inner plate.
- `path_pour_4via`: a 5 × 10 mm pour island fed at one end, leaving through 4 vias.
- `path_far_ref`: a trace whose reference is two layers away.
- `path_two_decaps`: two decaps sharing one trace (joint island); both pads' loop L, and their transfer term.

- [ ] **Step 1: Generate and run the cases.**
  - Write the generator.
  - Run FastHenry (background, about a minute each).
  - Record the results with the provenance fields mount_l_cases.json already uses.
- [ ] **Step 2: Failing tests in validation/test_plane_paths.py.**
  - `test_path_l_against_fasthenry`: each case within 15 %, and the mean |error| within 8 %. Print a table.
  - `test_path_r_closed_form_and_fasthenry_dc`:
    - the strip and the L against ρl/(wt), within 2 %;
    - the pour with 4 vias against FastHenry's DC R, within 2 %.
  - `test_pad_on_plate_case_1`: move Task 2's test here if it belongs with the validation cases, keeping one copy.
  - `test_trace_fed_regulator_end_to_end`:
    - **Board:** a synthetic 40 × 30 mm plane pair. The VRM 0R link reaches the plate through a 20 mm, 0.5 mm trace;
      two 10 µF and four 100 nF decaps have vias into the plane.
    - **Check 1:** |Z_in| at 100 kHz == R_vrm + R_path + the plate's DC R between the entry and the load (from the DC
      solver), within 5 %.
    - **Check 2:** below 1 MHz, Z_in within 10 % of a hand-built lumped chain. The chain is
      `(R_vrm + jωL_vrm + R_path·s(f) + jωL_path + R_plate)`, in parallel with each decap's
      `ESR + jω(ESL + its mounting L) + 1/(jωC)`. The plane capacitance sits in parallel at the load.
- [ ] **Step 3: Add reduced case "9" to `validated.py`.**
  - Contents: the 9 strips at one h, `path_pour_4via` and `path_two_decaps` against `path_cases`, tolerance 15 %
    each.
  - Regenerate `plane_cases.json` with `validation/make_plane_cases.py`.
  - The gate's total time must stay under 10 s (P5): measure it and record the time.
- [ ] **Step 4: If a FastHenry gate fails.**
  - Find the cause: check h_ret, F, the half-weight rule and the barrel term against the failing case.
  - Fix the formula in paths.py, not the tolerance.
  - Record what changed in the report, with each case's error before and after.
  - If no physical fix brings a case inside 15 %, stop and report it as BLOCKED with the table. Do not widen any
    tolerance.
- [ ] **Step 5: Docs.** In the READMEs, add the new cases, their errors, and how to regenerate them.
- [ ] **Step 6: Run the tests.** `python -m pytest validation -q` and `python -m pytest engine/tests -q -k "validated or plane"`
      pass.
- [ ] **Step 7: Commit.** `validation: path islands and pads on plates against FastHenry, closed forms and a trace-fed VRM`

### Task 6: Run integration, notes and outputs

**Files:**
- Modify: `engine/src/emsolver/pdn/plane/run.py` (`_build`, `_Plane`, `_kept`, `_run`, the R-CI.6 note, the element-only
  rerun path), `engine/src/emsolver/pdn/run.py` (`PdnResult` port rows), `engine/src/emsolver/results.py`,
  `engine/src/emsolver/report.py`, `engine/src/emsolver/rpc.py`
- Modify: `engine/tests/test_plane_run.py`, `engine/tests/golden*` (recapture only if a golden changes; the demo board
  has no path, so none should)
- Test: `engine/tests/test_plane_run.py`, `engine/tests/test_rpc_pdn.py`, `engine/tests/test_report.py`

**Interfaces:**
- Consumes: Tasks 2-4.
- Produces: per port row in `PdnResult` / RPC `pdn.result` `ports[]` / report:
  - `connection` (`"vias" | "on_plate" | "path"`);
  - for a path: `path_mm`, `path_r_ohm`, `path_l_h`, `entries`, `shared_with` (list of refs).

- [ ] **Step 1: Failing tests.**
  - `test_trace_fed_vrm_runs_on_the_plane_model`: Task 5's end-to-end board through `run_pdn_plane`. Assert:
    - `model == "2d"`;
    - the VRM port row `connection == "path"`, with `path_r_ohm` and `path_l_h` equal to the island's;
    - one INFO note in the form `"R1 reaches the F.Cu/In1.Cu plate through 20.0 mm of copper: 22.1 mΩ, 9.4 nH"`, its
      numbers formatted from the island.
  - `test_on_plate_vrm_note`: Task 2's board. The INFO note reads `"R1 reaches the F.Cu/In1.Cu plate on its pad"`.
  - `test_long_path_caution`: a path with `path_mm` > λ/10 at f_max (λ = c0 / sqrt(εr of the dielectric under the
    island's main layer)) gets a CAUTION naming the length and λ/10.
  - `test_vrm_with_no_reachable_plate_still_falls_back`: an R-CI.6 board whose link trace meets no plate. The note
    text is now `"<ref>, the VRM, is not connected to the planes in the plane model (see the notes before): legacy
    lumped model used"`.
  - `test_element_only_rerun_reuses_islands`: as R12.7. A second run with other decap values builds no new island
    (count the `find_islands` calls).
  - The RPC and report tests show the new fields. The report's port table gets a "Connection" column, with path R/L
    in the existing number formats.
- [ ] **Step 2: Implement.**
  - `_build` calls `find_islands` after `find_ports`. The islands go into `_mesh`/`build_system` and `z_board`, and are
    cached in `_Plane`. Bump the plane cache key with a path-model version string.
  - Port rows get the fields; the notes are made from each island.
  - The R-CI.6 note text changes as tested.
  - docs/rpc.md documents the fields.
- [ ] **Step 3: Run the tests.**
  - `python -m pytest engine/tests -q` passes in full: this task touches the run path.
  - Run `ruff check engine`.
  - Run the 8-layer perf test: `python -m pytest engine/tests -q -k "eight_layer or perf"` still passes. Report the
    time.
- [ ] **Step 4: Commit.** `pdn: run the plane model with path islands; port connection in results, RPC and report`

### Task 7: App: show each port's connection

**Files:**
- Modify: `app/src/` types for `pdn.result` ports, the port selector's tooltip component, `DecapEffectiveness.tsx`,
  the fake transport (`app/src/**/fakeTransport*`), docs strings
- Test: the Vitest files beside those components; one Playwright e2e assertion in the existing PDN e2e spec

**Interfaces:**
- Consumes: Task 6's RPC fields.

- [ ] **Step 1: Failing Vitest tests.**
  - The port selector tooltip reads "on its pad", "through vias", or "through 20.0 mm of copper (22.1 mΩ, 9.4 nH),
    shared with C116, C117" for a path.
  - The decap table has a "Connection" column with the same short text ("vias", "on plate", "path 20.0 mm"), and
    full text in its title.
- [ ] **Step 2: Implement.** Use the app's existing number formatters. No new panel. Follow the UI rules: the docked
      shell, nothing that wraps, and the table scrolls inside its panel.
- [ ] **Step 3: Run the checks.** `npm --prefix app run test`, `npm --prefix app run typecheck` and the PDN e2e spec
      pass. Take one screenshot of the decap table for the report.
- [ ] **Step 4: Commit.** `app: show how each PDN port reaches the planes`

### Task 8: Kria K26 on the plane model, reference regenerated with a before/after table

**Files:**
- Modify: `engine/tests/test_kria_k26.py`, `engine/tests/data/kria_k26_reference.json` (regenerated)
- Create: `docs/kria-k26-plane-model.md` (the before/after table and its explanation)
- Modify: `examples/kria-k26/` README if it states the model

**Interfaces:**
- Consumes: everything above. The board fixture `board`/`project` in test_kria_k26.py.

- [ ] **Step 1: Replace `test_rails_fed_through_traces_run_on_the_legacy_model`** with failing
      `test_every_regulator_and_decap_is_in_the_plane_model`. For each of the three rails, assert:
  - `r.model == "2d"`;
  - every decap ref and `spec.source_ref` is in the kept ports;
  - R161, R162 and R156 have `connection in ("on_plate", "path")`;
  - no note contains "is left out of the plane model's port matrix".
- [ ] **Step 2: Add `test_island_build_time`.** Every island of the three rails builds in under 2 s each (Review
      Focus 4). Time the slowest; the assert holds on 4 cores.
- [ ] **Step 3: Implement fixes the board reveals.** Each is a test-first fix in the owning module, with a synthetic
      test reproducing the board feature. Record each in the report.
- [ ] **Step 4: Regenerate the reference.**
  - Run `EMSOLVER_REGEN_KRIA=1 python -m pytest engine/tests/test_kria_k26.py -k reference`, then review the diff.
  - Write `docs/kria-k26-plane-model.md`. For each rail it has:
    - |Z| at 100 kHz, 1, 10, 50 and 100 MHz, legacy against the plane model;
    - each regulator's connection, path R and path L;
    - the dropped-before / connected-now list;
    - for each difference > 10 %, the reason: path and plate R at low frequency; placement and spreading above a few
      MHz.
- [ ] **Step 5: Measure cost.**
  - Time each rail's plane run against today's 31 s, 64 s and 2 s (`run_pdn_rail`, warm process, plane cache
    cleared, 4 threads). Each must be ≤ 1.3× that.
  - Over that, profile it, fix it, and record before/after.
- [ ] **Step 6: Run the tests.** `python -m pytest engine/tests/test_kria_k26.py -q` passes. Run the Kria CLI line
      from CI: `python -m emsolver run examples/kria-k26/kria-k26.project.toml -o out/kria || test $? -eq 1`.
- [ ] **Step 7: Commit.** `kria: every regulator and decap on the plane model; reference regenerated`

### Task 9: Kria convergence check (stitch runs' inductance not positive definite)

**Files:**
- Modify: the module where the h/2 mesh's stitch-run inductance is formed. Start from the note's source (grep "not
  positive definite" under `engine/src/emsolver/pdn/plane/`), plus `nearfield.py`.
- Test: `engine/tests/test_plane_nearfield.py` or `test_plane_mesh.py`, plus a Kria assertion

**Interfaces:**
- Consumes: Task 8's board state.

- [ ] **Step 1: Reproduce.**
  - On Kria, find which stitch run and which correction make `run_l` non-positive.
  - Build the smallest synthetic case that does the same: for example, two stitches closer than the h/2 floor, or a
    run across cavities of very different d.
  - Write it as a failing test asserting the convergence pair runs, with no "not positive definite" note.
- [ ] **Step 2: Fix the cause in the near-field correction or the run construction.** Do not clip eigenvalues to
      hide it. Validation cases 2 and 4 must stay inside their tolerances.
- [ ] **Step 3: Kria assertion.** For each rail, `quality.converged is not None` (the check ran). Record max Δ|Z_in| and
      the peak shift for each rail.
- [ ] **Step 4: If no physical fix is found in a bounded effort** (two hypotheses tested), leave the "convergence not
      checked" note as it is. Report the evidence so the PR can say why.
- [ ] **Step 5: Run the tests.** `python -m pytest engine/tests -q -k "plane or kria"` and `python -m pytest validation -q -k "plane"`
      pass.
- [ ] **Step 6: Commit.** `pdn: convergence check runs on boards with closely spaced stitches`
