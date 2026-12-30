# Power tree and shared ground: implementation plan

**Goal:** solve a board's whole power chain over one shared ground and sign each rail off at its worst load combination.

**Architecture:** a new package `emsolver/power/` (tree model, detection, solve, findings) on top of the present DC network solver.
A tree run gives every rail in it a normal DC result (map, vias, warnings) plus a `tree` block, so the board view, the 3D view and
the report keep working. The app gets a Power tree window and runs the tree instead of the single-rail DC for rails in it.

**Tech stack:** Python 3.11+ (numpy, scipy, pyamg), JSON-RPC, React + zustand.

**Spec:** `docs/superpowers/specs/2026-12-29-power-tree-design.md`

## Global constraints

- Projects without a tree: byte-identical files (version 1) and identical results.
- A current, efficiency or resistance is never guessed: the field stays empty and the run names what is missing.
- Mesh rule: per load, |change of the rail part| + |change of the ground part| <= 2 % of the load's total drop.
- Negative ground rise is shown, never credited. A load more than the budget above its set voltage fails.
- Loads are the sinks of the project's rails (one place for a current); an optional `min_a` per sink, default 0.
- One copper temperature for the tree: the highest of its rails.

## Review focus

1. A part on two rails (U17): one ground terminal, both currents, no double count.
2. A regulator entered as a sink of its input rail with a typed current: the calculated current replaces it.
3. Supply path too resistive for the power: a named error, no voltages, no hang.
4. Parts whose ground pads touch on the coarse mesh: joined with a caution, not a refusal of the whole board.
5. A stale tree after a rail or board edit: every rail of the tree reads stale, not only the edited one.

## Tasks

### 1. Network solver: many right-hand sides
`dc/network.py`: `Terminal.tied: bool = False`; `solve_dc_once(..., columns: list[dict[str, float]] | None, merge: bool = False)`;
`DcSolution.pad_rows: list[tuple[str, str]]`, `DcSolution.column_drops: ndarray (rows, columns)`. Matrix set-up is made once.
Tests: a column equals the single solve; a tied terminal has one potential; overlapping pads join with `merge`; goldens unchanged.

### 2. Tree model and project file
`power/tree.py`: `Supply`, `Converter`, `Link`, `PowerTree`, `tree_from_dict`, `tree_to_dict`, `missing(tree)`, `check_tree(board, tree, rails)`.
`project.py`: `Project.tree`, `RailSpec.sink_min`, version 2 only with a tree. Tests: round trip; version 1 bytes unchanged; loops, two feeds
and unknown parts refused by name.

### 3. Solve
`power/solve.py`: `run_tree(board, tree, rails, progress) -> TreeResult`. Tests on a strip: LDO, buck, boost, inverting within 1 %;
current balance 1e-4; own rail with I_in = 0 equals `run_return`; random load sweep never above the bound; constant-power formula;
collapse; efficiency end; sense point; links; band.

### 4. Findings, sign-off, report, CLI
`power/findings.py`; `DcResult.tree`; `load_totals` / `budget_passed` read it; report section; `emsolver run` runs the tree.

### 5. Detection
`power/detect.py`: `detect_tree(board, overrides, netclasses) -> TreeProposal`, `open_parts(...)`. Tests: Kria's nine bucks, their links, feedback
points, three feeds of the bus; PoE isolated; boost, inverting and LDO on the made-up boards.

### 6. RPC
`tree.detect`, `tree.run`, `tree.result`; `project.open/save` carry `tree`; `dc.gnd_combined` never adds the shared ground twice. `docs/rpc.md`.

### 7. App
`PowerTreeDialog.tsx` + `powerTree.ts` (pure logic), store slice, run routing, status, Loads table, menu entry. Vitest + e2e.

### 8. Kria example, docs, whole-branch review, PR
