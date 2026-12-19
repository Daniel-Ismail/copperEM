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
| `engine/tests/data/demo_pdn_2d.golden.json` | plane model | new | `pdn.run` on the rail as saved (`plane_model` absent: `"2d"`), every field of the result, the plane model's included (`model`, `ports`, `effectiveness`, `quality`, `legacy_z`, `other_loads`, `plane_validated`, `fullwave`). `quality.solve_s` is a wall time and is left out. Compared per field (`test_pdn.py` `PDN_2D_TOL`): the closed-form fields to 1e-9 as every golden, the plane model's numbers (`z`, `z_lo`, `z_hi`, `share`, `other_loads`, `effectiveness` but `dist_mm`, `markers`) to 1e-6, `quality.guard_err` within the guard's 0.5 %, `delta` and `peak_shift` to 1 %: the modal sweep's last digits follow the BLAS/LAPACK build. Test: `test_pdn.py::test_pdn_run_2d_golden` |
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
