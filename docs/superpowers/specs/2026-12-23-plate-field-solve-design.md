# Local field solve for pads on their plate: design

Date: 2026-12-23. Status: draft for review.
Builds on: the plane-pair solver (2026-12-18-pdn-plane-solver-design.md), the copper-path ports
(2026-12-21-copper-path-ports-design.md) and the plate-pad flag (branch plate-pad-flag, PR 9).

## 1. Intent

The 2D plane-pair model reads one family of layouts low against FastHenry: a part that has a pad of the rail or of
its reference lying on that net's plate on its mounting layer. The model takes the port's voltage at its via columns
and leaves out the plate copper between such a pad and the point where the return current enters the planes.

Today that family is handled by flags, not physics:
- **Thermal-relief form:** a pad joined to its plate through spokes. CAUTION, and the rail is never signed off.
- **Plate-pad form:** a part with more than two pads, with a pad lying on its plate whatever its vias. CAUTION, never
  signed off (PR 9).
- **Two-pad parts on their plate** (decaps): not flagged, because they read high, which is safe. But they read far
  too high (+32 % to +135 %, §2), so a good layout can look like a FAIL.

The goal is to make these ports read right, ADS-like, without FastHenry at run time (its licence forbids
distribution, and it takes 11 to 48 minutes per deck). Each such port gets a local correction ΔL from our own
quasi-static field solve of a small window round its part, added in series on the port's tie. Where the correction is
validated, the flags no longer hold the rail.

## 2. What is measured (FastHenry, 100 MHz)

All cases are path decks in tools/fasthenry/cases. The 2D values come from validated.path_l (no body strip) or
path_l_with_body. The FastHenry "with body" runs draw a pad-level body strip on top of the mounting copper, insulated
from the plate, with the port across a cut at its middle, as the mount-L decks draw a two-pad body (measured 2026-12-23,
not yet recorded as decks).

| Case | FastHenry no body | 2D no body | FastHenry with body | 2D with body |
|---|---|---|---|---|
| path_plate_pad_p112 | 384.24 | 327.4 (−14.8 %) | 388.65 | 511.8 (+31.7 %) |
| path_plate_pad_p2 | 462.39 | 327.4 (−29.2 %) | not run | 656.6 |
| path_plate_pad_p3 | 588.20 | 327.4 (−44.3 %) | not run | 821.2 |
| path_plate_pad_p4 | 729.21 | 327.4 (−55.1 %) | 419.64 | 985.7 (+134.9 %) |
| path_plate_pad_p4_via_in2 | 522.01 | 293.9 (−43.7 %) | not run | 952.2 |
| path_mixed_rail_spokes (relief) | 474.2 | 325.3 (−31.4 %) | not run | |

All values are pH. Two consequences:
- **The 2D gets the cavity right but not the attachment.** The 2D value does not move with pitch (327.4 pH at every
  pitch), while FastHenry grows 89 to 141 pH per mm. The miss is local to the part.
- **The 2D body strip is wrong in this form.** It assumes the body's return is the facing plate at the cavity
  separation. On its own plate, the body's return is the plate copper right under it, so the body cancels most of the
  missing plate term. Both errors are local to the same window.

## 3. Goals, non-goals, anti-goals

Goals:
- **A local correction for every port in the family.** Each such port gets ΔL = L_field(W) − L_2D(W): two solves of
  the same window problem W (§5), one by a new quasi-static solver (§6) and one by the existing 2D chain. ΔL is added
  in series on the port's tie, like the body strip.
- **Validated against FastHenry:** on every existing deck of the family, on new decks with a body, and on held-out
  decks written and run before scoring (§8), using the existing path gates.
- **Flags lifted only on evidence.** A corrected port's relief or plate-pad flag stops holding the rail only when every
  gate passes and the port lies in the validated envelope (§8.5). Otherwise the flag stays, with the reason.
- **Fast enough to run on every solve:** a target of 5 s and 400 MB per corrected port on 4 cores (the field solve and
  its 2D side), and at most 60 s added to a Kria rail. The cache works as for other per-port results. The 8-layer 30 s
  gate still holds. Task 3 measures a p4 window and Kria J_SOM240_1's. If either misses the target, the work
  stops there and the numbers go to Daniel before any further optimisation, as with the 8-layer gate.
- **No new dependency:** numpy and scipy only.

Non-goals:
- Replacing the 2D cavity model, or correcting ports that have no pad on a plate (their forms are gated already).
- A frequency-dependent ΔL. It is one inductance at 100 MHz, as the body strip and the FastHenry references are.
- Capacitance, radiation, or anything full-wave. The openEMS check is untouched.
- The legacy cavity model.

Anti-goals (failure even if it runs):
- A correction that lowers any reading before the gates pass.
- FastHenry at run time, or any FastHenry code in CopperEM.
- A solver that only matches the decks it was tuned on. The held-out decks are scored once, after they are recorded.

## 4. Approaches

Approach (Daniel, card 2026-12-23 12:03Z): **local field solve with our own solver**. The alternatives on the card:
- **A closed-form plate-loop term.** Rejected, because the miss depends on the layout (89 to 141 pH per mm, and
  reliefs, IC pins and via-in-pad all differ). Parts it missed would have kept the never-PASS.
- **Flag only.** Done as PR 9. It makes nothing more accurate.

The solver method is my call:
- **A. FFT-accelerated PEEC on uniform per-layer grids, iterative solve (chosen).** This is the method FastHenry
  itself uses (partial-element equivalent circuit, filaments, mesh analysis), with FFT in place of its multipole. Its
  convention (open-gap ports, filaments in thickness, skin by subdivision) is the one our references use. It does
  not solve the decks' exact discretised problem, though: the decks use FastHenry's non-uniform planes, equipotential
  pad contacts and one-segment tracks. So agreement is a gate, not a given (§8.2). Uniform grids make every partial-inductance kernel translation-invariant, so each
  iteration is a few FFTs: about 10^5 filaments in a few hundred MB.
- **B. Dense PEEC on a graded mesh.** Rejected: about 10^4 bars means more than 1 GB of matrix and an O(n³) solve per
  part.
- **C. Perfect-conductor surface-current integral equation.** Rejected: thickness, skin and the open-gap convention
  are hard to match to FastHenry, and the numerics are newer to this code base.

## 5. The window problem

**Input.** The window is a clipped Board (the engine's own model), not a path-case dict. The dict format is a fixed
four-layer stack of boxes with one copper thickness and εr 4.3, so it cannot hold a real board: N layers, per-layer
copper thickness and εr, polygon fills, round and rotated pads, plated holes, multi-pad terminals.
- `window_board(board, spec, cavities, port, body) -> (Board, WindowSpec)` clips the board. The field solver and the
  2D side both read the result.
- The FastHenry path decks enter through validated.path_board(case), so every existing deck and its 2D result stay
  bit-identical.
- For offline FastHenry checks of real-board windows (§8.6), make_cases gains a writer for an arbitrary window Board.
  It rasterises each layer's copper to a uniform lattice of segments (as inp_phys's _Lattice does), with pads as
  equipotential contacts. It runs offline only.

**Window W.** W is axis-aligned. It is the bounding box of:
- the port's pads in the family: its relief pads and plate pads, and both pads of a two-pad part;
- the pads and vias of the other net within R_RET = 3 mm of them, where the return current enters;
- the port's path islands and their plate entries, if it reaches the planes through islands. W must hold them, or
  the 2D on W drops the port (paths.path_nets).

That box is grown by a margin m = max(2 mm, 10 d) and clipped to the board outline. d is the largest separation of
the cavities the port's current enters. The convergence gate (§8.5) checks m and R_RET.

A multi-pin part's pads outside W are left out of the window problem. The window's pads of each net then carry all of
the port's current there, so ΔL is the largest the local miss can be. That is conservative where ΔL > 0, which is the
relief and plate-pad forms. J_SOM240_1's W is its 3 relief pins and their nearest GND pins and vias, not all 240
pins.

**Contents.**
- The copper of spec.net and spec.ref_net clipped to W: fills, tracks, pads, reliefs, and holes as the board has them.
  It covers every copper layer from the mounting layer down to the deepest cavity plate the port's current enters
  (its nodes' cavities and its islands' entries).
- The vias and plated holes of those nets whose centres lie in W, with their real spans.
- The body, when `body` is set:
  - the project convention: a strip of the narrower pad's width, along the pad-to-pad axis, from pad centre to pad
    centre;
  - on its own grid layer, one copper thickness thick, lying on top of the mounting copper and insulated from it;
  - joined to the pads at its ends, with the port across a cut at its middle;
  - this is the geometry measured in §2. A rotated part's strip is rasterised on that layer's axis-aligned grid.
  - In real runs `body` is set for a two-pad part. On validation decks it follows the deck: the existing no-body decks
    stand for the ideal-strap convention of multi-pin parts, and the new body decks for two-pad parts.

**Port.**
- A two-pad part's port is across the body's cut (with `body`) or across its two pads.
- Any other part's port is across its pads in W, open-gap: every pad of one net is tied ideally (one node), as the
  2D's ties and the FastHenry path decks are.

**Closure.** On each cavity in W, a ring of shorts joins its two plates along W's boundary. The shorts are at most
0.5 mm apart, placed only where both plates are present, and are identical in both solvers. They generalise the far
short of the FastHenry decks.

ΔL = L_field(W) − L_2D(W), both at FREQ_HZ (100 MHz):
- L_2D(W) is the 2D chain on the window Board, in the run's own configuration:
  - the run's cavities clipped to W, not found again;
  - the run's fringing setting;
  - the body strip exactly when the run would carry it;
  - mesh h_W = min(run h, 0.25 mm), so that W is resolved. ΔL's independence of h_W is part of the convergence gate
    (§8.5).
- So for a two-pad part, ΔL also replaces the body-strip error.

## 6. The field solver

FastHenry-equivalent PEEC.

**Grid.** Each copper layer in W gets a uniform grid of pitch g:
- g defaults to 0.05 mm; the convergence run uses g/2;
- g is never more than half the smallest copper feature or gap in W (a relief gap, a clearance, a spoke);
- g refines down to 0.0125 mm, beyond which the port is out of envelope.

**Nodes and links.**
- A cell is copper of a net when its centre lies in that net's copper on that layer (shapely.contains_xy).
- Adjacent copper cells of one net are joined by an x-link or y-link. Nets never join.
- A pad that lies on its plate merges with the plate's cells, as FastHenry's contact regions do.

**Filaments.**
- Each link is a bar of length g and width g, its thickness split into filaments the way the decks split theirs
  (nhinc 3, ratio 2 toward the faces).
- Skin is captured by that subdivision, at FREQ_HZ, with σ = 5.8e7 S/m.
- Vias and plated holes are vertical bars between the cells at their centre on each layer they join, drawn the way
  make_cases draws a barrel. The builder matches that representation exactly.
- (as built) Barrels: each via or short barrel strip is tied at its own position to the nearest kept cell of its net
  on each layer, as the decks tie it (R2.6). This supersedes "between the cells at their centre" for barrels.

**Partial inductances.**
- Parallel filaments within K_NEAR cells (builder's constant, about 4) use the exact rectangular-bar formula (Hoer and
  Love); beyond that, the filament formula.
- (as built) K_NEAR = 41 cells, not about 4: the smallest offset from which the filament formula was measured within
  1e-4 of the bar formula (on a g = 0.05 mm grid with 35 um copper).
- Orthogonal pairs couple by zero.
- On a uniform grid each kernel depends only on the cell offset and the (layer, filament, direction) pair. So it is
  tabulated once per window and applied by zero-padded FFT convolution.
- Vias, which are few, couple to each other directly, and to the grid's vertical currents if any. Horizontal grid
  filaments do not couple to vertical bars.

**Solve.**
- Mesh (loop) analysis, as FastHenry does it: a tree–cotree loop basis of the link graph, and the complex symmetric
  system (Mᵀ (R + jωL) M) J = Mᵀ v.
- Solved by an iterative method for complex symmetric matrices (COCG or GMRES, builder's choice) with a near-field
  block preconditioner, to a relative residual of 1e-6.
- L_field = imag(Z_port) / ω.

**Budget.** The target of §3: 5 s and 400 MB per port, for the field solve and its 2D side. No refinement runs at
run time. A window that would exceed a cell budget (builder's number,
set from measurements and recorded) is out of envelope: the flag stays, with the reason "window too large for the
local solve".

**Module.** `engine/src/emsolver/pdn/plane/local/`:
- `window.py`: the window Board and its spec;
- `peec.py`: the grid, kernels and solve;
- `correct.py`: ΔL, the envelope and the cache.

Docstrings carry the references and conventions, as the rest of the plane package does.

## 7. Integration

- **Which ports.** run.py runs the correction, after find_reliefs and find_plate_pads, on every kept port that has a
  pad of spec.net or spec.ref_net lying on its plate on its mounting layer. That set is the plate-pad rule without its
  two-pad exemption (§10, behind `local_two_pad`), plus every relief port. Its own-net via holes are filled back, as PR 9's rule
  has them.
- **Branches.** Branches gains `local_h: float = 0.0` (H), in series on the port's tie, placed exactly as body_h is:
  in every entry of Branches.l for a port with nodes (branch.py, _block), and on the tie for a port with no node
  (network.py).
- **Port rows.**
  - Rows gain `local_h` (H) and `local` ("corrected" or "not corrected: <reason>"), present only for ports in the set.
  - docs/rpc.md documents both fields.
  - The app's PdnPort gains both optional fields and shows them in the port table's tooltip. No new panel.
- **Flags.**
  - When the local gate passes (`local_validated()`, as `paths_validated()` gates path islands: every recorded case
    within its tolerance) and a port lies in the validated envelope (§8.5), its relief and plate_pads entries stay as
    classification. Its note becomes INFO ("its pad on the plate is corrected by a local field solve: +X pH"), and it
    no longer holds the rail.
  - Otherwise ΔL is not applied (local_h = 0, so the port reads exactly as today), and the CAUTION, the NOT SIGNED OFF
    and the reason stand. An unvalidated correction never appears in the curves, in either direction.
  - report.verdict and results.validation_status read the new status. The note says which happened.
- **local_validated().** It reads recorded results; it does not re-solve.
  - engine/src/emsolver/pdn/local_cases.json holds each gate row: the case, FastHenry, 2D, ΔL and the corrected error.
  - Each row carries a version stamp of the local package, a hash of its source and constants.
  - The gate passes when every row is within tolerance and the stamp matches the running code.
  - The validation suite recomputes every row and fails on drift from the record, following the plane_cases.json
    pattern.
- **Cache.** The cache is keyed by a hash of the window Board (copper and stack only), so element-only reruns and the
  convergence pair reuse it. Ports are corrected in parallel on the plane run's worker pool (threads.py).
- **Sweeps.** ΔL is constant over frequency, like body_h. The modal and direct sweeps need no change beyond the tie.

## 8. Validation (gates)

1. **Solver unit checks** (engine/tests/test_local_peec.py):
   - partial self and mutual inductances of bars against closed forms, to 1e-6 relative;
   - a rectangular wire loop against its closed form, to 2 %;
   - a microstrip over a plane (w/h from 0.5 to 5) against Hammerstad–Jensen L', to 3 %;
   - a via pair in a plate pair against the two-cylinder formula (µ0 d / π) acosh(s / 2r), to 2 %.
2. **The solver on the decks** (validation/test_local_cases.py, offline in the validation suite).
   - The field solver alone, on each deck of the family solved whole (the deck's own copper and far short, no window),
     must match FastHenry within 5 % per case.
   - The two do not share a discretisation, so a miss is first checked against the deck's own convergence. The deck is
     re-run finer (fh_scale 0.5). If FastHenry moves by more than 2 %, the finer value becomes the reference.
   - If the solver still misses, the gate fails. The 5 % is not widened.
   - The decks: every relief and fill deck (path_mixed_rail_spokes, its far variant H1 and the fill decks), the five
     plate-pad decks, path_on_plate_gnd_vias (H2, already gated as case 9a) and path_on_plate_via_in_pad (H3).
   - New body decks, recorded first: the five plate-pad decks and path_mixed_rail_spokes, each with the §2 body.
3. **The corrected 2D.**
   - 2D plus ΔL against FastHenry on the same decks: within TOL_CASE 15 % per case and TOL_MEAN 8 % mean, the path
     gates.
   - The decks move from known-limit rows to gated rows only when they pass.
   - No tolerance is widened.
4. **Held-out decks, written, run and recorded before any scoring:**
   - a 16-pin QFN-like part with its GND exposed pad on an F.Cu GND plate over In1 VDD (the nets mirrored);
   - a through-hole connector power pin on an F.Cu VDD plate, with through-hole GND pins;
   - path_plate_pad_p2 at cavity separations 0.1 mm and 0.4 mm;
   - a 6 mm pitch;
   - an 0402 with a relief and its body;
   - a three-pad part with one pin's via into an In2 plate.

   They are scored once. A failing deck means the gate fails and the flags stay. It does not mean tuning.
5. **Convergence and the envelope.**
   - On every validation case (offline), ΔL changes by at most 3 % of L_2D(W) under each of these: g to g/2, m to 1.5 m,
     R_RET to 1.5 R_RET, and h_W to h_W / 2.
   - No refinement runs at run time. A port is corrected only inside the validated envelope:
     - its smallest copper feature is at least 2 g;
     - its window is within the cell budget;
     - its layer count and cavity separations are within the range of the validated cases.
   - A port outside the envelope keeps its flag, with the reason.
6. **A real board.** Write Kria J_SOM240_1's window (its relief pins, SOM_5V0) as a deck with the new writer, run
   FastHenry offline and record it. It must be within 15 % before Kria's relief flag is lifted. Add the same for one
   Kria two-pad decap in the form (C115, a path-island port), which gates the decap correction on Kria.
7. **Boards.**
   - Regenerate the Kria reference and the demo goldens, with a before/after table per corrected port (ΔL, the rail's
     worst |Z| and its verdict).
   - The 8-layer perf gate (30 s) holds.
   - Corrected-port times and memory are logged in the report.

## 9. What changes for users

- **Relief and multi-pin plate-pad ports** read higher (they were low) and stop blocking sign-off, once validated.
- **Two-pad decaps on their plate** read lower (they were up to 2.3× too high), unless `local_two_pad` is off (§10).
  A rail can then move from FAIL to PASS on real evidence, and the PR lists every such rail.
- **Kria** has J_SOM240_1 (relief) and 15 two-pad decaps in the family: 5 on SOM_5V0, 4 on PS_3V3 and 6 on PS_1V2.

## 10. Two-pad decaps on their plate

Decided provisionally on 2026-12-23 while Daniel was away. It can be reversed before anything merges.

**They are corrected.** This includes two-pad parts in the relief form. Today they read 32 % to 135 % high. That is
safe, but it hides real margin. Correcting them is the accurate answer.

**What makes it safe to undo.** The correction stays easy to undo:
- **A separate switch.** A project override, `[pdn] local_two_pad` (default true), turns the decap correction off
  without touching the multi-pin correction. With it off, two-pad parts read exactly as today, and two-pad relief
  parts keep their flag. docs/rpc.md and the project file docs describe it.
- **Evidence first.** A two-pad reading is lowered only where the decap correction passes its gates, including the
  held-out body decks of §8.4. This is a separate gate from the multi-pin one, so either can pass alone.
- **Listed in the PR.** The PR lists every rail whose verdict moves from FAIL to PASS because of the decap correction,
  on Kria and the demos, so Daniel can judge them before merging. On Kria, 16 ports are corrected instead of 1.

## 11. Left to the builder

- The kernel formulas and their tables.
- The iterative method and preconditioner.
- The filament split (matched to the decks).
- K_NEAR.
- The cell budget, R_RET and the margin constants, within the convergence gate.
- The via drawing (matched to make_cases).
- How the window builder clips copper, and the deck writer's lattice pitch.
- The threading.

Every constant is recorded with the measurement that set it.

## 12. Size

About 6 tasks:
1. the window Board and the deck writer for windows;
2. the PEEC kernels and unit checks;
3. the solve, its timing on a p4 window and on J_SOM240_1 (stop if over target), and agreement with the decks;
4. ΔL in the plane run, the flags and the rows;
5. the held-out and body decks with the gates;
6. Kria, the goldens, the app fields and the docs.

Expect 4 to 6 working days, most of it FastHenry runs (11 to 48 min each) and the solver's numerics.
