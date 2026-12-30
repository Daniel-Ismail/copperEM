# Basic signal integrity: implementation plan

**Goal:** calculate the impedance and delay of the board's signal traces from the real copper, and check them against limits
the user confirms: impedance, reference plane, delay and length matching.

**Architecture:** a new package `emsolver/si/`. `field.py` solves one cross-section (2D quasi-static FEM). `cuts.py` cuts the
board across a trace into cross-sections. `paths.py` turns a net into a graph and finds pin-to-pin paths. `run.py` puts them
together into an `SiResult`; `judge.py` applies the sign-off rules; `report.py` writes the page. The app gets one tab.

**Tech stack:** Python 3.11+ (numpy, scipy, shapely), JSON-RPC, React + zustand.

**Spec:** `docs/superpowers/specs/2026-12-30-signal-integrity-design.md`

## Global constraints

- No target, tolerance, rise time or matching limit is ever filled in without the user's confirmation. A suggestion carries
  its reason.
- Projects without an `[si]` table: byte-identical files (version 1 or 2) and identical results. With one: version 3.
- Mesh rule: each cross-section settles within 0.5 % between two meshes, one twice as fine, or is marked not converged.
- A live board, an unconfirmed entry, an assumed stackup or a broken reference plane is never signed off.
- No new dependency.

## Decisions the spec leaves open

- Solder mask without a dielectric constant in the file: 3.3, not 3.5. KiCad leaves the value out of the file exactly when it
  is its own default of 3.3, so 3.3 is what the user sees in Board Setup.
- Copper level between two dielectrics: filled with the prepreg side's material (KiCad says which side is core); the mean of
  both when the file does not say.
- Reference copper: nets named as ground, nets of class power, and nets with a plane-sized pour, except switch nodes.
- Reference missing: no reference within 2 x the usual distance above or below the centre line, and none within 0.5 mm to
  either side. The antipad of the net's own pads and vias does not count.
- Plane change at a via: a shared plane needs nothing; the same net on another layer needs a via of that net within 2 mm; two
  different nets always warn.
- Fab variation: dielectric thickness +-10 %, trace width +-10 %, dielectric constant +-5 %, combined as root sum of squares.
- A neighbour warns below one trace width of gap; a fold below 3 x the distance to the plane, for more than 1 mm.

## Review focus

1. A net routed partly through a pour, or not routed: named as not calculated, never a pass.
2. A pair whose halves run apart, or on different layers: counted as uncoupled there, not skipped.
3. A branch, a loop, or a track ending in the middle of another: right length, no crash.
4. A board edit after a run: every signal result reads stale.
5. A 2-layer board with no plane under the trace: broken reference, not an impedance that looks fine.

## Tasks

### 1. Solver, mask and the exact cases
`model.py`: `Dielectric.kind: str = ""`, `SolderMask(thickness, eps_r, assumed)`, `Stackup.mask_top / mask_bottom`,
`Pad.die_length`, `Pad.die_delay_ps`. `io/kicad.py` reads them.
`si/field.py`: `Section(signals, refs, slabs, floor, roof)`, `solve_section(section) -> Solved(c, c_air, delta, converged)`,
`Solved.single()`, `Solved.differential()`.
Tests (`validation/test_si_field.py`): stripline, coupled stripline, coax, within 0.5 %; microstrip within 0.5 % of
Hammerstad-Jensen; a homogeneous section's delay is sqrt(eps)/c; floating and asymmetric pairs.

### 2. Paths, cuts and run
`si/paths.py`: `net_graph(board, nets, series) -> Graph`, `Graph.path(a, b) -> Path(steps, length, stubs)`.
`si/cuts.py`: `Cutter(board, refs)`, `.section(layer, point, direction, width, partner) -> Section`, `.reference(...)`.
`si/run.py`: `run_si(board, spec, progress) -> SiResult`.
Tests: hand-worked boards with a branch, arc, via, series part, T joint, loop; a slot in the plane; an antipad; a pour.

### 3. Project file, sign-off, report, CLI
`si/spec.py`: `SiSpec`, `si_from_dict`, `si_to_dict`. `project.py` version 3. `si/judge.py`, `si/report.py`. `emsolver run`.

### 4. Suggestions and RPC
`si/suggest.py` (pairs, buses, class names with a value, series parts; `.kicad_pro` classes). `si.suggest`, `si.run`,
`si.result`, `si.progress`, `si.report`. `docs/rpc.md`.

### 5. App
Tab, setup window, results table, cross-section panel, board colouring, stale and status rules, report export. Vitest + e2e.

### 6. openEMS comparison, Kria example, documentation

### 7. Full tests, whole-branch review, pull request
