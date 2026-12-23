# PDN plane solver: goldens recaptured on the plane model

The plane model (rail `plane_model` `"2d"`) is the default since plan Task 12: a rail saved without the key runs on
it. Plan Task 15 recaptured the goldens on purpose, after the new code passed, through the repo's golden helper
(`engine/tests/golden.py`: `write_golden`, run with `EMSOLVER_RECAPTURE_GOLDENS=1`). This page lists what changed and
compares the legacy model with the plane model on every golden board.

The only golden board is `examples/demo` (`demo.kicad_pcb`), rail `+0V85_CORE` as saved in `demo.project.toml`:
port U1, source U3, the project's decap overrides, Z_target 8.50 mΩ (3 % ripple of 0.85 V over a 3 A step), f_max
100 MHz. `examples/demo-kicad10` is the same board in the KiCad 10 format and has no golden of its own.

## Golden files

| File | Model | Change | Why |
|---|---|---|---|
| `engine/tests/data/demo_pdn_2d.golden.json` | plane model | new | `pdn.run` on the rail as saved (`plane_model` absent: `"2d"`), every field of the result, the plane model's included (`model`, `ports`, `effectiveness`, `quality`, `legacy_z`, `other_loads`, `plane_validated`, `fullwave`). `quality.solve_s` is a wall time and is left out. Compared per field (`test_pdn.py` `PDN_2D_TOL`): the closed-form fields to 1e-9 as every golden, the plane model's numbers (`z`, `z_lo`, `z_hi`, `share`, `other_loads`, `effectiveness` but `dist_mm`, `markers`) to 1e-6, `quality.guard_err` within the guard's 0.5 %, `delta` to 1 %, `peak_shift` within 2 × PEAK_RTOL absolute (final review M15.11; it was 1 %): the modal sweep's last digits follow the BLAS/LAPACK build. Test: `test_pdn.py::test_pdn_run_2d_golden` |
| `engine/tests/data/demo_pdn_switch_off.golden.json` | legacy | unchanged | `test_pdn.py::test_switch_off_pdn_bit_identical` now pins the rail to `plane_model` `"cavity"`: the legacy model is numerically unchanged |
| `engine/tests/data/demo_pdn_cavity.golden.json` | legacy | unchanged | `test_plane_run.py::test_legacy_switch_bit_identical` (pinned to `"cavity"`, switch `computed_mount_l` off and on) |
| `engine/tests/data/demo_dc_switch_off.golden.json` | DC and report | unchanged | the DC numbers do not depend on the PDN model. Its report fields (`report.export` verdict `FAIL`, 11 `warn` findings) were checked with the rail's PDN on the plane model and come out the same, so the file was not rewritten |

## Before and after: examples/demo, rail +0V85_CORE

| | Legacy model (`"cavity"`) | Plane model (`"2d"`) |
|---|---|---|
| M1: worst point of the first band over target | 990 kHz, 13.9 mΩ | 851 kHz, 14.4 mΩ |
| M2: \|Z\| at f_max | 100 MHz, 102 mΩ | 100 MHz, 259 mΩ |
| M3 | 786 MHz, 2.38 Ω (first mode of the bounding rectangle) | 711 MHz, 1.46 Ω (first resonance of Z_board at U1) |
| Plane/decap anti-resonance (above f_max, not a marker) | 427 MHz, **26.3 Ω** (legacy limitation, see below) | 345 MHz, 8.70 Ω |
| \|Z\| over target (PDN findings) | 841 kHz to 1.12 MHz; 4.10 to 17.3 MHz; 20.5 MHz to f_max | 501 kHz to 1.09 MHz; 1.68 MHz to f_max |
| PDN check | fails (PDN-TARGET, PDN-FMAX) | fails (PDN-TARGET, PDN-FMAX) |
| Report verdict | FAIL: DC drop 35.5 mV over the 25.5 mV budget; \|Z\| over the 8.50 mΩ target | FAIL: the same two reasons |
| `warn` findings in the report | 11 (8 VIA-CURRENT, ZONE-FILL, 2 MODEL-UNCONFIRMED) | 11, the same |

Why the numbers move:

- M1 and below: the plane model puts the plates' resistance and the loop between the VRM (U3) and U1 in series with
  the VRM; the legacy model joins every element at one node. At 100 kHz the plane model gives 6.2 mΩ, the legacy
  model 0.74 mΩ.
- M2: at 100 MHz the board alone between the capacitors and U1 (their pads and vias and the plane spreading: Z_in
  with every element shorted) is 222 mΩ (about 353 pH) in the plane model. The legacy model has only a 41.8 mΩ
  (66.5 pH) spreading term in series with its lumped node.
- M3: two definitions on two geometries. The legacy model takes the first mode of the 93 x 34 mm bounding rectangle
  of the largest fill. The plane model takes the first resonance of Z_board's U1 self term on the real outline.

**Known limitation of the legacy model.** The legacy lumped plane capacitance is lossless, so it overstates the
plane/decap anti-resonance. On the case-8 validation board it overstated it about 10 times: 29.4 Ω against 2.8 Ω at
0.59 GHz. On the demo it shows above f_max: the legacy model reads 26.3 Ω at 427 MHz. The same legacy model, with its
plane capacitance given the loss that its own modal sum carries (`tan δ + δs / d`: the case-8 reference,
`validation/plane_references.legacy_reference`), reads 3.48 Ω at 426 MHz, 7.6 times lower. Away from the
anti-resonance the two agree: within 0.4 % at 300 MHz. The plane model's anti-resonance is 8.70 Ω at 345 MHz: its
loops to the capacitors are larger, so it sits lower. Because it is above f_max, this limitation changes no
finding or verdict on the demo. It does show in the legacy curve (`legacy_z`, the A/B comparison) and in the legacy
`share` panel: there `Plane C` carries 92 times the port current at 427 MHz.

**Verdicts that flip between legacy and plane model:** none. The report fails on the DC drop under both models.
|Z| is over target under both, in bands from below 1 MHz up to f_max. The plane model is higher at the top of the band
because of the board's own loop to U1.

## Test expectations that changed with the default (not goldens)

- `test_rpc.py::test_pdn_run_and_geometry` and `test_pdn_run_with_computed_mount_l_reports_mounts` now pin
  `plane_model` `"cavity"`. They check the legacy model's numbers (M3 786.5 MHz, the switch's mounts).
- `test_rpc.py::test_results_carry_findings_and_via_limits` (the tests' rail, without the project's decap overrides).
  - On the plane model, |Z| is over target in one interval, from below 1 MHz to f_max. PDN-FMAX reports that
    interval alone.
  - The rule set it expects is therefore `{PDN-FMAX, MODEL-UNCONFIRMED}`. PDN-TARGET is no longer in it.

## Task 20c (ruling R20.5): the decap mounting L without the doubled surface loop

The plane model's two-pad ports (decaps) now draw their surface loop as the copper is
(`engine/src/emsolver/pdn/plane/branch.py`, `mount_inductance(..., closure="near")`):

- No via-pair term on top of the strips. The strips already run to the via centres and hold the loop down to the near
  plane.
- A pad's run counts only beyond the body. An escape that leaves the pad sideways has none.
- Each escape ends half a barrel radius short of its via's centre.

Gated by the FastHenry references on the physical copper (`validation/README.md`, case 5). Multi-pin ports (U1, U3)
and the legacy model are unchanged. The goldens were recaptured with `EMSOLVER_RECAPTURE_GOLDENS=1`.

| File | Model | Change | Why |
|---|---|---|---|
| `engine/tests/data/demo_pdn_2d.golden.json` | plane model | rewritten | the decap ports' branch L moved: every field that follows Z_in moved with it. `plane_validated` names a new closest case: case 5, demo_U1_near, 19.89 % (was case 5b, bga_2x2, 16.53 %). `quality.delta` 0.89 → 0.91 %. Test: `test_pdn.py::test_pdn_run_2d_golden` |
| `engine/tests/data/demo_pdn_switch_off.golden.json`, `demo_pdn_cavity.golden.json` | legacy | unchanged | the far closure (legacy) is bit for bit the same (`test_plane_branch.py::test_far_closure_default_unchanged`) |
| `engine/tests/data/demo_dc_switch_off.golden.json` | DC and report | unchanged | the report fields (verdict `FAIL`, 11 `warn` findings) come out the same: the PDN findings are PDN-TARGET and PDN-FMAX (`fail`) and 2 MODEL-UNCONFIRMED (`warn`) before and after |
| `engine/src/emsolver/pdn/plane_cases.json` | gate references | unchanged | cases 1, 3, 4, 4b and 8 have no decap mounting (`test_plane_cases_json_no_drift`) |

### Before and after: examples/demo, rail +0V85_CORE, plane model

| | Before (ce0b2da) | After |
|---|---|---|
| Decap branch, all nodes tied (FastHenry on the physical copper) | C10 583.7 pH, C30 520.7 pH (FastHenry 409.4, 286.0) | C10 360.0 pH, C30 309.5 pH |
| L_eff to U1 (effectiveness table) | C10 1089 pH, C11 1094 pH, C30-C33 833-842 pH | C10 866 pH, C11 870 pH, C30-C33 622-631 pH |
| M1: worst point of the first band over target | 851 kHz, 14.4 mΩ | 884 kHz, 15.0 mΩ |
| M2: \|Z\| at f_max | 100 MHz, 259 mΩ | 100 MHz, 236 mΩ |
| M3: first resonance of Z_board at U1 | 711 MHz, 1.46 Ω | 711 MHz, 1.40 Ω |
| Plane/decap anti-resonance (above f_max, not a marker) | 345 MHz, 8.70 Ω | 383 MHz, 6.79 Ω |
| Board alone between the capacitors and U1 at f_max | 222 mΩ (≈ 353 pH) | 204 mΩ (≈ 324 pH) |
| \|Z\| over target (PDN findings) | 501 kHz to 1.09 MHz; 1.68 MHz to f_max | 501 kHz to 1.19 MHz; 1.78 MHz to f_max |
| PDN check | fails (PDN-TARGET, PDN-FMAX) | fails (PDN-TARGET, PDN-FMAX) |
| Report verdict | FAIL: DC drop, and \|Z\| over target | FAIL: the same two reasons |
| `warn` findings in the report | 11 | 11, the same |

Why the numbers move:

- The six decap ports lose 211-224 pH each: the via-pair term (82-87 pH), the sideways pad runs (77-96 pH) and the
  escape ends (35-52 pH).
- The capacitors' loops to U1 are shorter, so the plane/decap anti-resonance moves up (345 → 383 MHz) and down in
  height (8.70 → 6.79 Ω). Above the capacitors' series resonances |Z| is lower: M2 −9 %.
- M1 moves up a little: the band over target below 1 MHz ends later.
- M3 is Z_board's own first resonance. It keeps its frequency; its height moves through the ports' branch L.
- The legacy curve (`legacy_z`) is unchanged.

**Verdicts that flip:** none.

### Test expectations that changed (not goldens)

- `test_findings.py`: the strip that the findings tests use (`_strip_board`, d 0.1 mm, 50 MHz). Its |Z_in| at 50 MHz
  fell from over 80 mΩ to 75.4 mΩ. With an 80 mΩ target it no longer has a PDN-FMAX finding.
  - `test_2d_board_alone_on_the_reviewed_case` and `test_2d_findings_after_a_direct_solve_sign_off_run_no_plane_solve`
    need that finding, so they run at `FMAX_TARGET` = 70 mΩ.
  - `test_add_parts_uses_best_port` stays at 80 mΩ. At 70 mΩ, both PDN-TARGET and PDN-FMAX carry the add-parts count.
- `test_rpc.py::test_partly_held_direct_sweep_touchstone_refused_effectiveness_said`: the Z_board memo is now 200
  entries, was 300. With the new peaks the run evaluates fewer than 300 matrices, so 300 held all of them and the
  case was no longer "partly held".

## Task 20d (ruling R20.10): antipad escape, plane-edge fringing, via-in-pad pad strip

Three changes to the plane model (`engine/src/emsolver/pdn/plane/`; `validation/README.md`, "Edge fringing in the
plane model" and case 5):

- `ports.py`, `Port.plate_l`: a port via's escape over the near plate's antipad adds
  [L′(w, min(h_far, h_s + r_a)) − L′(w, h_s)] · max(0, min(e, r_a) − r_pad). A two-pad part's via in its pad gets the
  same term for the body strip over the antipad (w the pad width, length r_a − r_pad).
- `cavities.py`, `mesh.py`: each cavity is meshed on its outline grown by Hammerstad's edge extension (the demo's
  cavity: 0.0353 mm a side), cut-outs shrunk by it, via clearances kept as drawn.
- Multi-pin ports (U1, U3: their pads are tied) get no pad strip; U1's dogbone escapes get the escape term.

The goldens were recaptured with `EMSOLVER_RECAPTURE_GOLDENS=1`.

| File | Model | Change | Why |
|---|---|---|---|
| `engine/tests/data/demo_pdn_2d.golden.json` | plane model | rewritten | the decap ports' plate_l (both changes in `ports.py`) and the grown plane moved every field that follows Z_in. `quality.unknowns` 3022 → 3157 (the grown outline), `quality.delta` 0.91 → 0.72 %, `peak_shift` 0.006 → 0.04 %, converged before and after. `plane_validated` unchanged (case 5, demo_U1_near 19.89 %: the gate's case 5 runs as drawn, FastHenry's plates end at the window). Test: `test_pdn.py::test_pdn_run_2d_golden` |
| `engine/tests/data/demo_pdn_switch_off.golden.json`, `demo_pdn_cavity.golden.json` | legacy | unchanged | `pdn/cavity.py` and `pdn/run.py` are not touched |
| `engine/tests/data/demo_dc_switch_off.golden.json` | DC and report | unchanged | the same PDN findings (PDN-TARGET and PDN-FMAX `fail`, 2 MODEL-UNCONFIRMED `warn`) |
| `engine/src/emsolver/pdn/plane_cases.json` | gate references | unchanged | analytic references on hand-made cavities with Δ = 0 (`test_plane_cases_json_no_drift`) |

### Before and after: examples/demo, rail +0V85_CORE, plane model

| | Before (38191ce) | After |
|---|---|---|
| L_eff to U1 (effectiveness table) | C10 866 pH, C11 870 pH, C30-C33 622-631 pH | C10 890 pH, C11 895 pH, C30-C33 638-647 pH |
| M1: worst point of the first band over target | 884 kHz, 15.0 mΩ | 881 kHz, 14.9 mΩ |
| M2: \|Z\| at f_max | 100 MHz, 236 mΩ | 100 MHz, 240 mΩ |
| M3: first resonance of Z_board at U1 | 711.3 MHz, 1.40 Ω | 712.0 MHz, 1.42 Ω |
| Plane/decap anti-resonance (above f_max, not a marker) | 383 MHz, 6.79 Ω | 380 MHz, 6.88 Ω |
| Board alone between the capacitors and U1 at f_max | 204 mΩ (≈ 324 pH) | 207 mΩ (≈ 330 pH) |
| \|Z\| over target (PDN findings) | 501 kHz to 1.19 MHz; 1.78 MHz to f_max | 501 kHz to 1.19 MHz; 1.73 MHz to f_max |
| PDN check | fails (PDN-TARGET, PDN-FMAX) | fails (PDN-TARGET, PDN-FMAX) |
| `warn` findings | 2 MODEL-UNCONFIRMED | the same |

Why the numbers move:

- The decap loops gain 16-25 pH, mostly the escape term: every decap's escapes run over its vias' antipads.
- The grown plane adds plane capacitance (+0.32 % area on the demo's 93 x 34 mm cavity). M3, Z_board's own resonance
  at U1, moves +0.1 % and the plane/decap anti-resonance −0.9 %.
- M2 +1.7 %: the board alone between the capacitors and U1 is 6 pH more.
- The legacy curve (`legacy_z`) is unchanged.

**Verdicts that flip:** none.

### Test expectations that changed (not goldens)

- `test_plane_run.py`: the small 30 x 20 mm plane pair grows by 0.094 mm a side, so its unknown counts move: 600 →
  651 at h = 1 mm (31 x 21), 1536 → 1617 at the 0.625 mm floor (49 x 33), the cap note's estimate 1536 → 1667.
- `test_rpc.py::test_partly_held_direct_sweep_touchstone_refused_effectiveness_said`: the Z_board memo is now 340
  entries, was 200. With the moved peaks, 200-300 entries no longer hold M1 and 390 hold every matrix.
- `test_findings.py`: the add-parts tests accept C1 or C2 as the best port. They are mirror twins on the strip
  board (the same distance and branch), and which one ranks first is a mesh tie-break that the grown outline flipped.
- Tests against references with walls at the drawn edge run with fringing off, each with its reason
  (`validation/README.md`, the switch table): `test_plane_direct.py`, `test_plane_network.py`, `test_plane_modal.py`,
  `test_plane_planemap.py`, `test_plane_mesh.py`, and validation cases 3, 4, 4b, 5 and 8.
- `test_plane_mesh.py::test_port_plate_l_from_the_near_plate_antipad`: plate_l is now the barrel term plus the pad
  strip over the antipad.

## Task 20d fix round 1 (rulings R20.11, R20.12): the via-in-pad term, empirical and continuous in the escape

One change to the plane model's numbers (`engine/src/emsolver/pdn/plane/ports.py`, `Port.plate_l`;
`validation/README.md`, "The via-in-pad term"):

- A via in a two-pad part's pad gets an empirical (fitted) term, ΔL′(w_pad) · (0.125 mm + 0.19 · max(0, r_a −
  r_pad)), in place of Task 20d's ΔL′(w_pad) · (r_a − r_pad). As the via moves out of its pad, it hands over linearly
  to the escape term between e = r_pad and e = r_a, so the strip term is one continuous function of the escape e.
- The demo's C30-C33 (0201) have their vias at e = 0.4 mm, between r_pad (0.3 mm) and r_a (0.5 mm). Before, they had
  the escape term alone over (e − r_pad); now they also keep half of the via-in-pad term. C10 and C11 (e ≥ r_a) and
  U1, U3 (multi-pin: no via-in-pad term; their escapes keep the escape term, R20.12) are unchanged.

The golden was recaptured with `EMSOLVER_RECAPTURE_GOLDENS=1`.

| File | Model | Change | Why |
|---|---|---|---|
| `engine/tests/data/demo_pdn_2d.golden.json` | plane model | rewritten | C30-C33's port L (L_eff to U1 +7.9 pH each) moved every field that follows Z_in. `quality` unchanged: unknowns 3157, delta 0.72 %, peak_shift 0.04 %, converged. `plane_validated` unchanged (case 5, demo_U1_near 19.89 %). Test: `test_pdn.py::test_pdn_run_2d_golden` |
| `engine/tests/data/demo_pdn_switch_off.golden.json`, `demo_pdn_cavity.golden.json` | legacy | unchanged | `pdn/cavity.py` and `pdn/run.py` are not touched |
| `engine/tests/data/demo_dc_switch_off.golden.json` | DC and report | unchanged | the same PDN findings |
| `engine/src/emsolver/pdn/plane_cases.json` | gate references | unchanged | analytic references on hand-made cavities (`test_plane_cases_json_no_drift`) |

### Before and after: examples/demo, rail +0V85_CORE, plane model

| | Before (2544121) | After |
|---|---|---|
| L_eff to U1 (effectiveness table) | C10 890 pH, C11 895 pH, C30-C33 638-647 pH | C10 890 pH, C11 895 pH, C30-C33 646-655 pH |
| M1: worst point of the first band over target | 881 kHz, 14.9 mΩ | 881 kHz, 14.9 mΩ |
| M2: \|Z\| at f_max | 100 MHz, 240 mΩ | 100 MHz, 241 mΩ |
| M3: first resonance of Z_board at U1 | 712.0 MHz, 1.42 Ω | 712.0 MHz, 1.42 Ω (+0.05 %) |
| Plane/decap anti-resonance (above f_max, not a marker) | 380 MHz, 6.88 Ω | 378 MHz, 6.96 Ω |
| Board alone between the capacitors and U1 at f_max | 207 mΩ (≈ 330 pH) | 208 mΩ (≈ 331 pH) |
| \|Z\| over target (PDN findings) | 501 kHz to 1.19 MHz; 1.73 MHz to f_max | the same |
| PDN check | fails (PDN-TARGET, PDN-FMAX) | fails (PDN-TARGET, PDN-FMAX) |
| `warn` findings | 2 MODEL-UNCONFIRMED | the same |

Why the numbers move: the four 0201 decaps nearest U1 gain 7.9 pH each in their loop (+1.2 % L_eff), which lifts
|Z| at f_max by 0.3 % and moves the plane/decap anti-resonance 0.3 % down. The legacy curve (`legacy_z`) is
unchanged.

**Verdicts that flip:** none.

### Test expectations that changed (not goldens)

- `test_rpc.py::test_partly_held_direct_sweep_touchstone_refused_effectiveness_said`: the Z_board memo is now 440
  entries, was 340. The small plane pair's two-pad parts have their vias in their pads, so their ports moved with the
  new term and so did the peaks the sweep refines: 430 entries no longer hold M1, and 460 hold every matrix.
- `test_plane_ports.py`: the strip term's tests (`test_port_plate_l_adds_the_strip_over_the_antipad`,
  `test_strip_term_continuous_in_the_escape`, `test_strip_term_constants_are_the_fitted_ones`) and
  `test_plane_mesh.py::test_port_plate_l_from_the_near_plate_antipad` follow the new form.
- `validation/test_plane_mount.py`: the via-in-pad term's fit set, held-out set and tied totals are pinned at their
  measured errors; `test_case7_footprint_tied` and the 3 % cavity-part test are replaced by those pins.

## Final review fix wave: ΔZ if removed over the band, the escape width at the tangency, DECAP-FAR

Recaptured on purpose with `EMSOLVER_RECAPTURE_GOLDENS=1` after the new code passed. Only
`engine/tests/data/demo_pdn_2d.golden.json` changed, and in it only `effectiveness[].dz_removed_ohm`; the legacy
goldens (`demo_pdn_switch_off`, `demo_pdn_cavity`, `demo_dc_switch_off`) are unchanged and their tests pass as they
were. `engine/src/emsolver/pdn/plane_cases.json` was regenerated (`validation/make_plane_cases.py`) and differs from
the committed file only in last digits (1.5e-12 relative at most, the solver's rounding): the file is kept as it was.

### Before and after: examples/demo, rail +0V85_CORE, plane model

| | Before (116acfe) | After |
|---|---|---|
| ΔZ if removed, C10 / C11 (0603, 1 µF) | −1.90 / −1.89 mΩ | +5.31 / +5.27 mΩ |
| ΔZ if removed, C30 / C31 / C32 / C33 (0201, 100 nF) | −0.015 mΩ each | +20.01 / +19.66 / +20.06 / +20.37 mΩ |
| Every other field (curves, markers, L_eff, share, findings, quality) | | the same (to the golden's tolerances) |

Why the numbers move: `dz_removed_ohm` was the change of |Z_in| at M1 (881 kHz) alone when the part is removed,
which read negative for every demo part (the final review's I1: wrong advice); it is now the change of the band's
worst |Z_in| (up to f_max, 100 MHz, over every frequency the run kept Z_board at) when the part is removed: positive
when the part helps. Each 0201 holds the worst |Z| in band down by about 20 mΩ, each 0603 by
about 5 mΩ. The escape width's hand-over at the via/pad tangency (I2) moves no demo part (their vias are in their
pads or past the tangency on tracks as wide as before), and DECAP-FAR (I3) flags no demo part before or after.

**Verdicts that flip:** none.

### Test expectations that changed (not goldens)

- `test_pdn.py`: `quality.peak_shift` is compared with an absolute bound of 2 × PEAK_RTOL (2e-4) instead of 1 %
  relative (M15.11); `test_2d_golden_peak_shift_within_two_refinement_steps` pins it.
- `validation/test_plane_mount.py`: half_in_pad tied −6.55 → −5.90 %, near −10.69 → −9.45 %; abutting tied −8.94 →
  −4.64 %, near −13.57 → −5.69 % (the escape width now hands over at the tangency); two new held-out FastHenry cases
  pinned (case7_0402_ramp tied −4.53 %, near −4.99 %, cavity part −3.95 %; via_tangent_0603 tied −5.80 %, near
  −6.70 %, cavity part −4.69 %). Case 5's worst stays demo_U1_near, 19.89 %.

## Path islands (copper-path plan Task 6): the port connection

| File | Model | Change | Why |
|---|---|---|---|
| `engine/tests/data/demo_pdn_2d.golden.json` | plane model | rewritten | every port row has the new `connection` field (`"vias"` on all 8 ports), and U5 is dropped by ruling R4.8 (no GND copper of it reaches a plate) with one note instead of two. Numbers unchanged. Test: `test_pdn.py::test_pdn_run_2d_golden` |
| `engine/tests/data/demo_pdn_switch_off.golden.json`, `demo_pdn_cavity.golden.json`, `demo_dc_switch_off.golden.json` | legacy, DC and report | unchanged | |

Before: `U5 (load): branch to the planes not computed (...): flat default 300 pH used` (caution) and `U5 (load) is left
out of the plane model's port matrix: no via from its pads reaches a cavity (not locally connected)` (unvalidated).
After: `U5 (load): its GND copper outside the plates (B.Cu) meets no GND plate within 32 mm of its pads: not in the
plane model` (unvalidated). U5 was not a port before either.

**Verdicts that flip:** none.

## Spreads off their via (copper-path plan Task 9): no pair terms

Recaptured on purpose with `EMSOLVER_RECAPTURE_GOLDENS=1` after the new code passed. Only
`engine/tests/data/demo_pdn_2d.golden.json` changed; the legacy goldens (`demo_pdn_switch_off`, `demo_pdn_cavity`,
`demo_dc_switch_off`) are unchanged and their tests pass as they were.

### Before and after: examples/demo, rail +0V85_CORE, plane model

| | Before (50e6758) | After |
|---|---|---|
| M1 | 881.2 kHz, 14.889 mΩ | 883.1 kHz, 14.959 mΩ (+0.47 %) |
| M2 (100 MHz) | 240.652 mΩ | 240.641 mΩ (−0.005 %) |
| M3 (712.0 MHz) | 1.42344 Ω | 1.42312 Ω (−0.02 %) |
| `z`, `z_lo`, `z_hi` at the frequencies both runs kept (513 of 560) | | within 0.68 %, 0.68 %, 0.74 % |
| `share` at those frequencies | | within 2.3 % of each share (C10's at 100 kHz) |
| Finding "exceeds target" | 501 kHz to 1.19 MHz, 14.9 mΩ at 881 kHz | 516 kHz to 1.19 MHz, 15.0 mΩ at 883 kHz |
| ΔZ if removed, C10 / C11 | +5.312 / +5.270 mΩ | +5.307 / +5.265 mΩ |
| ΔZ if removed, C30 / C31 / C32 / C33 | +20.007 / +19.657 / +20.059 / +20.365 mΩ | 6.3 to 6.5 µΩ less each |
| L_eff | | within 3e-6 |
| quality.delta, peak_shift (pair 2 / 1 mm) | 0.72 %, 0.039 % | 1.20 %, 0.180 % (converged) |
| quality.guard_err, modes, unknowns | 1.113e-5, 20, 3157 | 1.113e-5, 20, 3157 |
| 47 refined frequencies of 560 | | moved with the peaks they refine |

Why the numbers move: the near-field correction no longer gives a pair term to a barrel whose spread is off its
centre (nearfield.py, "Spreads off their via"). On the sign-off mesh (h = 1 mm) the six vias of the VRM U3 (x 9.9 and
10.9 mm, y 19 to 21 mm, r 0.175 mm) have spreads cut by the faces with no copper between them, and their 15 mutual
terms (0.04 to 7.97 pH, at the true spacing while the lattice holds each current at its cut spread) are dropped; their
self terms stay. No other column of either mesh is off its centre, and the 2 mm mesh has none, so its numbers are as
before and the convergence check reads the change (delta 0.72 % to 1.20 %, within its limit). The modal model's
change (modal.py: a port column whose charge is all constant mode keeps no static response) changes nothing on the
demo, bit for bit.

**Verdicts that flip:** none.

## Hold reasons on the pdn wire (copper-path final review, C2)

Recaptured on purpose with `EMSOLVER_RECAPTURE_GOLDENS=1` after the new code passed.

| File | Model | Change | Why |
|---|---|---|---|
| `engine/tests/data/demo_pdn_2d.golden.json` | plane model | rewritten | the result has the new `hold` field (the report's PDN hold reasons: `pending confirmation: C10 group 22uF 0603, C30 group 100nF 0201` and the rail's `unvalidated: ...` status, as the report's verdict words them) and every port row the new `relief` field (`[]` on all 8 ports: no demo pad reaches its plate through a thermal relief). Numbers unchanged, bit for bit. Test: `test_pdn.py::test_pdn_run_2d_golden` |
| `engine/tests/data/demo_pdn_switch_off.golden.json`, `demo_pdn_cavity.golden.json`, `demo_dc_switch_off.golden.json` | legacy, DC and report | unchanged | |

**Verdicts that flip:** none.

## The pad on its own plate in the run-time gate (copper-path final review, m2)

Recaptured on purpose with `EMSOLVER_RECAPTURE_GOLDENS=1` after the new code passed.

| File | Model | Change | Why |
|---|---|---|---|
| `engine/tests/data/demo_pdn_2d.golden.json` | plane model | rewritten | `plane_validated`'s summary names the gate's new case 9a (FastHenry's path_on_plate_gnd_vias, the on_plate form, in `plane_model_validated`): "cases 1, 2, 3, 4, 4b, 5, 5b, 8, 9a within tolerance ..."; the closest case is unchanged (case 5, demo_U1_near 19.89 %; 9a reads 7.20 % of its 15 %). Numbers unchanged, bit for bit. Test: `test_pdn.py::test_pdn_run_2d_golden` |
| `engine/tests/data/demo_pdn_switch_off.golden.json`, `demo_pdn_cavity.golden.json`, `demo_dc_switch_off.golden.json` | legacy, DC and report | unchanged | |

**Verdicts that flip:** none.
