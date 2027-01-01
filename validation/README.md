# Validation suite

Every solver result the app shows as "validated" rests on these cases. Each compares the engine
with an answer that does not come from the engine. Run with `pytest validation -v`.

| Case | Reference | Tolerance | Why this tolerance |
|---|---|---|---|
| Strip resistance | R = ρ(L − contact)/(w·t) | 0.5 % | Exact on an aligned grid; on unaligned grids the partial edge row is quantised to 1/16 of a row. |
| Angled track | R = ρ(L − contact)/(w·t), 0.3 mm × 20 mm at 45° and 30° | 3 % at h = 0.2 and 0.1 mm, and after convergence | A track off the grid axes must not staircase: links take their conductance from the copper on the shared cell face (cut-cell), which is exact per unit length at any angle. Measured ≤ 0.5 % at h = 0.2 mm (the coverage-weighted links read +48 % / +38 %). |
| Annulus spreading | R = ln(b/a)/(2πσt) | 3 % after convergence | Curved terminals on a square grid: the staircase boundary gives an O(h) error. Convergence (h → h/2 → h/4, Δ < 2 %) bounds it. |
| Via chain | R = ρL/(π(r_o² − r_i²))/N | 2 % | Both plates are terminals (equipotential), so only the barrel conductance and the via-to-layer links are tested. |
| Determinism | same input → bit-identical potentials | exact | Sign-off results must be reproducible. |
| Plane capacitance | C = ε₀εᵣA/d | 1 % | Parallel-plate limit of the cavity model. |
| First cavity resonance | f₁₀ = c/(2a√εᵣ) | 2 % | Peak search on a 0.1 MHz grid plus loss-induced shift. |
| Cavity modal sum converged | the same modal sum with 10× more modes per axis (brute force) | 1 % | Demo plane, ports 1, 4, 10 mm, at 10 and 100 MHz. A fixed 14 × 8 mode sum read the spreading inductance 27 % low at a 1 mm port; the engine now sums the static part to 4 modes per port width and the frequency-dependent part to k_mn² ≤ 1000 k² (measured error < 0.05 %). |
| Decap series resonance | \|Z(f₀)\| = ESR, f₀ = 1/(2π√(LC)) | exact (1e-9) | Closed-form RLC. |
| Anti-resonance peak | one decap (Q ≈ 50) against the plane capacitance: f = 1/(2π√(L·C_d C_p/(C_d + C_p))), \|Z\| = X_p√(R² + X_p²)/R | 1 % in f and \|Z\| | Placed midway between two points of the 80/decade grid, where the grid alone reads the peak 44 % low and a Z_target at 80 % of the peak passed. The engine refines every peak to a 0.01 % step (measured error 0.001 %). |
| Decap mounting inductance | FastHenry 3.0.1 3D solve at 100 MHz of the pad / escape / via / plane-pair loop (`tools/fasthenry`), 6 cases | 20 % | Spec 6.4 target: the closed form (microstrip surface loop + via-pair log formula) is an engineering model; the computed mounting L is confirmed for sign-off only while every case passes (`mount_l_validated`). |
| Plane model 1: rectangle | cavity.py's modal sum (93 x 34 mm, square ports of 1, 4, 10 mm, simplified and full Z') | 1 % \|Z\| off resonance, 0.5 % peaks, h → h/2 < 3 % | Spec §8; on the h/2 grid. Measured: 0.48 % worst, peaks 0.0012 %, h → h/2 ≤ 1.46 %. |
| Plane model 1b: edge fringing | the modal sum on case 6's 20 x 20 x 0.2 mm plane grown by Hammerstad's extension Δ on every side (2 mm square ports where they are on the plate) | 1 % \|Z\| off resonance, 0.5 % peaks | Ruling R20.10 (Task 20d), section "Edge fringing in the plane model". Measured: 0.47 % self, 0.38 % transfer, peak −0.32 %; with fringing off 19.7 % / 16.7 %, +0.61 % (fails). |
| Plane model 2: via pair | exact two-cylinder L = (µ₀d/π) acosh(s/2r), s/r 2.5 ... 60 | 3 % at every h of {s/4, s/2, s, 2s} ≤ 1 mm and every placement | Spec §8. Measured −1.69 ... +1.03 %. At s/r ≤ 10 the near-field correction uses the same exact form (ruling R6.3), so the independent check of the close-pair term is the FastHenry pair below. |
| Plane model 3: L, T, notched | segmentation of analytic rectangles (`segmentation.py`) | 2 % off resonance, 1 % peaks, h → h/2 < 3 % | Spec §8. Measured (h/2): L 0.51 %, T 1.36 %, notched 1.21 %; peaks ≤ 0.10 %. |
| Plane model 4: stitched cavities | two analytic cavities joined through the stitches' plate segments | 3 % off resonance and peaks, h → h/2 < 3 % | Spec §8. Measured 0.06 %, peaks 0.006 %. |
| Plane model 4b: plate resistance | the DC solver's VDD + GND plate resistance (`run_dc`) | 15 % | Spec §5.1. Measured −0.04 %. |
| Plane model 5: decap port L | FastHenry on the physical copper (`phys_cases`): the six decap cases tied at the GND barrel and closed in the near plane, the demo's C10, C30, U1 and U3 closed in the near plane, case 7's 0402, and the via-in-pad term's fit and held-out cases | 20 % | Spec §8, ruling R20.5; table below: −17.6 ... +19.9 % (two-pad parts −12.1 ... +14.8 %). R11.11's tied cases (the model's own strips): −3.4 ... −15.1 %. Since Task 20d (R20.10, the strip over the near plate's antipad) the Task 11 physical-copper tied cases read −7.1 ... +5.0 % (were −9.4 ... −0.9 %), case 7's 0402 tied −0.6 % (was −7.9 %); the near closures are unchanged. The via-in-pad term is empirical (fitted, R20.11): held-out cavity parts −4.7 ... +2.2 %, tied −5.9 ... +8.0 % (section "The via-in-pad term"; the final review's I2 hand-over of the escape width at the via/pad tangency moved the vias out of their pads: abutting tied −8.9 → −4.6 %, near −13.6 → −5.7 %). |
| Plane model 5b: BGA via fields | FastHenry, 2 x 2 and 4 x 4 rail/GND via-in-pad fields, and the 2 x 2 with dogbone escapes | 20 % | Spec §8, §4.2, §4.3; table below. |
| Plane model: via pair in 3D | FastHenry via pair across a plane pair, s/r 2.5 and 5 | 5 % at every h of case 2's set | Ruling R11.1; table below. pair_5 +0.1 ... +0.4 %; **pair_2p5 −8.9 ... −9.6 %: misses** (strict xfail, tolerance kept). |
| Plane model 8: legacy equivalence | the legacy model (`pdn/run.py`) with its plane capacitance as lossy as its modal sum | 1 % \|Z_in\| | Spec §8. Measured 0.054 % (nominal), 0.060 % (ESL × 1.2, derate × 0.8). |
| Plane model 9: copper paths | FastHenry on the whole chain (`path_cases`): nine 20 mm traces into a plate's edge (w 0.2, 0.5, 2 mm at h 0.1, 0.2, 0.4 mm), an L-shaped trace to a via, a pour leaving through four vias, a trace over a reference two layers away, two decaps on one trace, the ruling cases (R3.8, R3.11, R3.13/R3.14, R2.5, R4.1), and Task 8b's mixed ports and pads on plates (R8.5-R8.7; three held out) | 15 % each, mean \|error\| 8 % | Copper-path plan Tasks 5 and 8b; section "Path islands and pads on plates". Measured −14.31 ... +12.26 %, mean 5.68 % over 26 rows (worst path_pad_over_own_pour −14.31 %): Task 5's 23 (path_bridge_two_nets among them, −6.00 %, ruling R10.1) and Task 8b's mixed port path_mixed_gnd_trace and held-out path_on_plate_gnd_vias, path_on_plate_via_in_pad. Known limits (R8.7, R10.2, not gated): the relief form, path_mixed_rail_spokes −31.41 %, held-out path_mixed_rail_spokes_far −30.11 % (spokes as tracks), path_rail_spokes_in_fill −30.72 %, path_rail_spokes_far_in_fill −31.22 % (the same copper with the spokes in the plate's fill, as KiCad stores them; the plane run flags it and the rail is not signed off); the plate-pad form, path_plate_pad_p112 −14.78 %, path_plate_pad_p2 −29.18 %, path_plate_pad_p3 −44.33 %, path_plate_pad_p4 −55.10 %, held-out path_plate_pad_p4_via_in2 −43.69 % (a rail pad on its plate, the last with a via in it into an In2 VDD plate; a two-pad part carries its body strip, which covers the form, and the plane run flags a part with no body strip, whatever the pad's vias, so its rail is not signed off). Before Task 5's three fixes in `paths.py`: three cases outside 15 %, mean 10.70 %. |
| Local field solve (plate-field-solve) | FastHenry on the gate's decks (conforming redrawings, solver studies 1 and 2, the window decks, Kria J_SOM240_1's window): the field solve alone, and the 2D corrected by ΔL = L_field(W) − L_2D(W) | field 5 %; corrected 15 % each, mean 8 %; Kria 15 %; ΔL's convergence 3 % of L_2D(W) | Design 2026-12-23-plate-field-solve §8; section "The local field solve against FastHenry". Recorded once (Task 7): both corrections fail their gates (multi_pin on its windows and its convergence, two_pad on local_kria_c115's missing reference), so neither is applied and the relief and plate-pad flags stay. |
| Plane model: via pairs with cut spreads | the same pair on a mesh fine enough that no spread is cut (h = 0.05 mm) | 15 % each (informational rows) | `test_plane_nearfield_cut.py`; section "Via pairs with cut spreads". Measured −13.47 ... +1.33 % (worst: the pair along a slot's side at h = 1 mm). |
| Path R | ρl/(wt) (the strips; the L-shaped trace with its corner and barrel), FastHenry's DC R (the pour with four vias) | 2 % | Copper-path plan Task 5. Measured 0.00 %, +0.93 %, +1.73 %. |
| Trace-fed regulator end to end | the DC solver's R (Check 1, 100 kHz); a lumped chain built by hand from references outside the solve: the analytic cavity Z matrix, the island's R and L, the mounting L (Check 2, 100 kHz - 1 MHz) | 5 %; 10 % | Copper-path plan Task 5 (rulings P2: the lower-level pipeline; R5.5: the chain). Measured +1.80 %; −0.03 ... +0.02 %. |
| Plane model determinism | the same 2D run twice (6-layer GND/VDD/GND, two cavities, BGA load, VRM, three decaps) | bit-identical Z_board, Z_in, band, markers, quality | Sign-off results must be reproducible; one BLAS thread (conftest.py), the plane model's pool (threads.pmap) computes every value as a serial run. `test_plane_determinism.py`. |
| Signal field solver: exact cases | conformal mapping: zero-thickness stripline and coupled stripline (elliptic integrals), square coax | 0.5 % | `test_si_field.py`. Trace edges are singular; the solver refines there and stops when two meshes agree within 0.5 %. Measured ≤ 0.08 %. Hammerstad-Jensen's microstrip fit within its own 1 %. |
| Signal field solver vs openEMS | a 180 µm trace and a 150/150 µm pair, 35 µm thick, under 25 µm of solder mask, 200 µm over a plane | 2 % in impedance and velocity | `test_si_openems.py` (`-m openems`): no published formula covers a thick coated trace. Measured: trace 67.27 vs 67.57 Ω, pair 104.93 vs 103.93 Ω, velocity within 0.1 %. |
| Full-wave 6: rectangle vs analytic | analytic cavity (`segmentation.py` RectModel, PEC, the Debye ε(f) the full-wave sees) on Hammerstad's fringing-corrected dimensions; openEMS full check, terminated responses | resonances 2 %, \|Z\| 1 dB off resonance | Spec §8 case 6 (`-m openems`); section below. Measured: peaks within 1.26 %, 0.86 dB (raw dimensions: 2.33 %, 1.03 dB). Mesh presets Standard and Fast: within 1.23 % and 1.25 %, 0.76 dB; both pass. |
| Full-wave 7: L and slot vs 2D | the 2D plane model, the same ports and R_t, openEMS full check end to end | §6.6: resonances 3 %, \|Z\| 2 dB off resonance | Spec §8 case 7 (`-m openems`); section below. Recorded per preset against the §6.6 thresholds as the 2D model's agreement with full-wave; a gap is reported as a known limit and the per-board comparison WARNs; it does not gate full-wave validation (case 6 does). Owner's card pending: recommended option (2026-12-20). Recorded now (Task 20e, from the cached runs; the L passes on every preset only with the fitted via-in-pad term, R20.11): fine L peaks −2.47 %, +0.96 %, +2.65 %, 1.39 dB, slot −3.60 %, 0.93 dB; standard L −2.42 %, +0.41 %, +2.36 %, 1.36 dB, slot −4.61 %, 1.41 dB; fast L −1.71 %, +0.45 %, +2.30 %, 1.04 dB, slot −3.37 %, 1.43 dB. The L passes on every preset, the slot's resonance is outside the 3 % limit on every preset (|Z| within 2 dB). |

Terminals: a source pad holds all its copper cells at the source voltage; each sink pad is one
equipotential node (a soldered lead shorts its pad), and a sink's current is shared equally by its pads.

## Decap mounting inductance (test_mount_l.py)

Model: `emsolver.pdn.mounting.mount_inductance`. Reference: FastHenry 3.0.1 built from source
(`tools/fasthenry/README.md`: build, geometry, closure, mesh convergence), cases and solved values in
`engine/src/emsolver/pdn/mount_l_cases.json`. 0402 pads 1.0 mm apart, 0.25 mm escapes, 0.3 mm drill; thin stack
0.1 mm to the near plane + 0.075 mm cavity, thick stack 0.2 mm + 1.0 mm cavity.

| Case | depth / cavity (mm) | escape (mm) | vias per pad | FastHenry (pH) | model: total (surface + vias) (pH) | error |
|---|---|---|---|---|---|---|
| via_in_pad | 0.1 / 0.075 | 0 | 1 | 260 | 290 (144 + 146) | +11.8 % |
| short_escape | 0.1 / 0.075 | 0.5 | 1 | 663 | 718 (492 + 227) | +8.3 % |
| long_escape | 0.1 / 0.075 | 2.0 | 1 | 1495 | 1567 (1276 + 291) | +4.8 % |
| via_in_pad_thick | 0.2 / 1.0 | 0 | 1 | 970 | 1094 (233 + 861) | +12.8 % |
| short_escape_thick | 0.2 / 1.0 | 0.5 | 1 | 1954 | 2087 (754 + 1333) | +6.8 % |
| two_vias_short_escape | 0.1 / 0.075 | 0.5 | 2 (0.7 mm apart) | 566 | 549 (379 + 170) | -3.0 % |

The model reads high by 5-13 % with one via per pad (the 2D via formula ignores the finite via length and the
surface strip ignores its mutual with the vias): conservative for sign-off. The loop ends in the far plane of the
pair (spec 6.4); the plane-pair spreading from the decap to the load is not part of it.

**The same double count in the legacy path? Reported, not changed (ruling R20.5).** The far closure adds the via pair
from the mounting layer to the far plane on top of the surface strips. Its top segment, mounting layer to the near
plane, is the flux the strips already hold. That is the double count Task 20a found in the plane model's near
closure. Against these references (the model's own strip drawing, closed in the far plane) the legacy model reads
+4.8 ... +12.8 % on five of the six cases and −3.0 % on two_vias_short_escape. Without the top segment (via pair from
the near plane to the far plane only) it would read −1.5 ... −17.3 % (via_in_pad −15.1, short_escape −8.0,
long_escape −4.5, via_in_pad_thick −1.5, short_escape_thick −4.2, two_vias_short_escape −17.3 %).
- Consistent with the double count: a partly double-counted loop, offset by a cavity part that reads low.
- Not proven by it: these references share the model's drawing, and the loop closes in the far plane. No
  physical-copper far-closure reference was run.
- The legacy model is the A/B "before" curve and stays as it is.

**The near closure against the physical copper (ruling R20.5).** `mount_inductance(..., closure="near")` is the
plane model's decap branch (`test_plane_branch.py`: equal to port_branches). `test_near_closure_vs_physical_copper`
checks it against FastHenry on each footprint's physical copper closed in the near plane (`<case>_phys_near`,
`tools/fasthenry/README.md`: physical copper). Tolerance 20 %.

| Case | FastHenry, physical copper, near (pH) | near closure before R20.5 (pH) | error | near closure (pH) | error |
|---|---|---|---|---|---|
| via_in_pad | 132.09 | 213.63 | +61.7 % | 143.91 | +8.9 % |
| short_escape | 448.62 | 599.55 | +33.6 % | 445.87 | −0.6 % |
| long_escape | 1222.72 | 1414.29 | +15.7 % | 1229.92 | +0.6 % |
| via_in_pad_thick | 225.18 | 372.67 | +65.5 % | 233.23 | +3.6 % |
| short_escape_thick | 696.87 | 969.39 | +39.1 % | 686.95 | −1.4 % |
| two_vias_short_escape | 383.30 | 470.68 | +22.8 % | 366.90 | −4.3 % |

`mount_l_validated()` fails closed: the 20 % tolerance is fixed in code (a looser `tolerance` in the JSON is
rejected), the via_in_pad, short_escape and long_escape cases must be present, each reference and model value must
be finite and > 0, and any error while computing a case gives "not validated" with the case named.

**Not covered by a reference case (unvalidated):** a part mounted on a plane layer itself (`depth_m == 0`, the pad
is its own branch to the far plane), and same-net targets merged into one branch (a via stacked on a via-in-pad, a
via on a plated hole). The model gives a finite L for them, but no case here checks it.

**Loop closure (definitional boundary, controller ruling R6).** A 3D solver needs the loop closed somewhere. The
reference follows spec 6.4 ("via pair ... h = via length to the far plane of the pair"): the near-plane net's via
is continued through the cavity and the loop closes in the far plane. This counts the via through the cavity as
mounting L; it is conservative because the PDN lumps every decap at one node and has no separate term for it. The
other reading puts that via-in-cavity term in the plane-pair spreading inductance instead: the near-plane via stops
at the near plane and the port spans the cavity at the rail via (`make_cases.py --closure rail-via`, comparison
only, never written to the JSON). With that closure the references move as below; the model is unchanged and is
not validated against them.

| Case | model (pH) | far closure, reference (pH) | rail-via closure (pH) | model vs rail-via |
|---|---|---|---|---|
| via_in_pad | 290 | 260 (+11.8 %) | 218 | +33 % |
| short_escape | 718 | 663 (+8.3 %) | 560 | +28 % |
| via_in_pad_thick | 1094 | 970 (+12.8 %) | 736 | +49 % |

Rail-via column: `make_cases.py --run --closure rail-via --only <case>`, mesh 0.05 mm, plane 10 x 6 mm, same
FastHenry build (about 9 min per case). Against that closure the model reads 28-49 % high (it keeps the cavity via
term), and the references drop by 16 % (thin stack) to 24 % (1.0 mm core). An earlier, unrecorded variant of the
port at the rail via (Task 6 report) read 833 pH for via_in_pad_thick (model +31 %) and moved the thin-stack values
by about 25 %; the flag above is the reproducible form. Either way the difference is the definition of the loop,
not a solver error: the spec 6.4 closure is kept (R6).


## Edge fringing in the plane model (Task 20d, ruling R20.10)

The plane model grows each cavity by Hammerstad's (1975) microstrip edge extension Δ(d, εr) at its free edges
(`cavities.py`: `Cavity.edge_m`, `mesh.py`: `_grown`), the one fringing formula of case 6 and of §6.6's causes. The
PMC walls stay, on the grown outline; holes that are not filled-back antipads and that no drill passes through
(cut-outs, slots, splits) shrink by Δ. A hole with a via or plated hole in it (the clearance of a via the cavity does
not attach) keeps its drawn edge: its field ends on the barrel, not in open space, and shrinking the demo's 19 via
clearances took its h → h/2 check from 0.7 % to 3.2 % (over its 1.6 % limit). The drawn copper still places the ports
and the plane maps. On case 6's 20 × 20 × 0.2 mm plane (εr 4.3) Δ = 0.0935 mm a side, +1.88 % plane
area (the full-wave measured 1.8 %). The switch (`cavities.FRINGING`, `find_cavities(fringing=)`, default on) is set
per reference so that each test compares like with like:

| Test | Fringing | Why |
|---|---|---|
| `test_plane_rect.py`, 93 × 34 mm cases | off | cavity.py's modal sum has its walls at the drawn edge |
| `test_plane_rect.py::test_rect_fringing_matches_the_grown_rectangle` | on | the modal sum on the rectangle grown by Δ (case 6's plane; ports where they are on the plate): 0.47 % self, 0.38 % transfer off resonance, peak −0.32 %; off it reads 19.7 % / 16.7 % and +0.61 % and fails |
| `test_plane_segmentation.py` (case 3) | off | segmentation of the drawn rectangles |
| `test_plane_multicavity.py` (cases 4, 4b) | off | the analytic cavities and the DC solver are as drawn |
| `test_plane_legacy.py` (case 8) | off | the legacy model's rectangle has its walls at its edge |
| `test_plane_viapair.py`, the gate's reduced cases | hand-made cavities, Δ = 0 | the exact two-cylinder form and plane_cases.json are as drawn |
| `test_plane_mount.py` (case 5, `validated.phys_l` (both closures; the near one reads no mesh), `composite_l`, `bga_l`, `pair_l`) | off | FastHenry is magnetoquasistatic: its plates end at the window. On (the 1.0 mm cores most): via_in_pad_thick −0.5 %, short_escape_thick −1.5 % |
| `test_fullwave_vs_2d.py` (case 7), the production run | on | the full-wave has the fringing field |

## Plane model against FastHenry (test_plane_mount.py)

The plane model's port inductance at 100 MHz, L = Im(Z_port)/ω, from its own chain on a board drawn like the
FastHenry geometry (`emsolver.pdn.plane.validated`: `phys_board`, `composite_board`, `bga_board`; find_cavities, find_ports,
port_branches, build_system, z_vias_direct with the full Z', z_board), against the FastHenry references in
`mount_l_cases.json` (`tools/fasthenry/README.md`). FastHenry closes the loop in the far plane by continuing each GND
via through the cavity. The 2D side draws the closure where FastHenry's loop meets the far plane, as a zero-impedance
short across the cavity (a via node of the GND barrel's radius, its column shorted). Mesh: auto_h (1 mm here) and
h/2, the tolerance on h/2.

Case 5, on the physical copper (ruling R20.5; "phys_cases" in the JSON, `validated.phys_l`, gated by
`plane_model_validated`). FastHenry draws each footprint's copper as it is on the board, independently of the plane
model's drawing (`tools/fasthenry/README.md`: physical copper):
- the real pads, the gap between a two-pad part's pads (the port across it), the escapes with round ends, the via
  pads and the barrels;
- the six Task 11 footprints, tied (`<case>_phys_tied`: the GND via continued through the cavity and tied to the far
  plane at its barrel, as below) and closed in the near plane (`<case>_phys_near`: both nets' vias end on the near
  plane, spec §4.3's mounting L, the branch network alone);
- the demo's C10 (0603), C30 (0201), U1 (BGA field, dogbones, ideal ties) and U3 (the VRM, via-in-pad fields, ideal
  ties), each closed in the near plane on its own board window (`DEMO_FOOTPRINTS`;
  `test_demo_footprints_are_the_demo_copper` checks the board still has exactly that copper).

The 2D side is `phys_board`, the same copper as a board: the plane model draws it its own way. Required: the tied and
near variants of via_in_pad, short_escape and long_escape, and the four demo footprints (`REQUIRED_PHYS`); every case
in the section is gated. Tolerance 20 %, at h/2 for the tied ones (h → h/2 ≤ 0.11 %). Validation case 7's 0402
(`case7_0402_tied`, `_near`, Task 20d) and the via-in-pad term's fit-set variants and held-out cases (Task 20d fix
round 1, "The via-in-pad term" below) are in the section too: gated like every case, not required.

Task 20d (ruling R20.10) adds, in `Port.plate_l` (`ports.py`), the strip that leaves a port via over its near-plate
antipad: an escaped via's escape (item 1), [L′(w, min(h_far, h_s + r_a)) − L′(w, h_s)] · max(0, min(e, r_a) − r_pad),
and for a via in a two-pad part's pad an empirical (fitted) term (fix round 1, ruling R20.11: "The via-in-pad term"
below), one continuous function of the via's escape e. Pinned here: the single-via escaped tied cases within 3 %
(`test_escaped_tied_cases_with_the_antipad_escape`), two_vias_short_escape within 8 %, and the via-in-pad term's fit
set, held-out set and tied totals (below). The near closure does not change. Via-in-pad tied totals read high where
the near closure does (via_in_pad: near +8.9 %, tied +5.0 %). The h/2 values below.

| Case | FastHenry, physical copper (pH) | plane model before Task 20d (pH) | error | plane model (pH) | error |
|---|---|---|---|---|---|
| via_in_pad_phys_tied | 211.79 | 207.03 | −2.2 % | 222.32 | +5.0 % |
| short_escape_phys_tied | 585.01 | 549.34 | −6.1 % | 571.64 | −2.3 % |
| long_escape_phys_tied | 1413.40 | 1387.30 | −1.8 % | 1409.60 | −0.3 % |
| via_in_pad_thick_phys_tied | 959.31 | 946.35 | −1.4 % | 975.93 | +1.7 % |
| short_escape_thick_phys_tied | 1915.86 | 1897.76 | −0.9 % | 1934.68 | +1.0 % |
| two_vias_short_escape_phys_tied | 492.61 | 446.54 | −9.4 % | 457.68 | −7.1 % |
| via_in_pad_phys_near | 132.09 | 143.91 | +8.9 % | 143.91 | +8.9 % |
| short_escape_phys_near | 448.62 | 445.87 | −0.6 % | 445.87 | −0.6 % |
| long_escape_phys_near | 1222.72 | 1229.92 | +0.6 % | 1229.92 | +0.6 % |
| via_in_pad_thick_phys_near | 225.18 | 233.23 | +3.6 % | 233.23 | +3.6 % |
| short_escape_thick_phys_near | 696.87 | 686.95 | −1.4 % | 686.95 | −1.4 % |
| two_vias_short_escape_phys_near | 383.30 | 366.90 | −4.3 % | 366.90 | −4.3 % |
| demo_C10_near (0603) | 409.35 | 360.04 | −12.1 % | 360.04 | −12.1 % |
| demo_C30_near (0201) | 285.96 | 309.50 | +8.2 % | 309.50 | +8.2 % |
| demo_U1_near (BGA, ties) | 167.82 | 201.20 | +19.9 % | 201.20 | +19.9 % |
| demo_U3_near (VRM, ties) | 112.49 | 92.64 | −17.6 % | 92.64 | −17.6 % |
| case7_0402_tied (case 7's 0402) | 375.35 | 345.58 | −7.9 % | 372.95 | −0.6 % |
| case7_0402_near (case 7's 0402) | 168.34 | 164.57 | −2.2 % | 164.57 | −2.2 % |

### The via-in-pad term (empirical, fitted; Task 20d fix round 1, ruling R20.11)

A via in the pad of a two-pad part gets, in `Port.plate_l` (`ports.py`, `_strip_over_antipad_l`),

ΔL′(w_pad) · (0.125 mm + 0.19 · max(0, r_a − r_pad)),  ΔL′(w) = L′(w, min(h_far, h_s + r_a)) − L′(w, h_s)

(`VIP_RESIDUAL_M`, `VIP_HOLE_FRACTION`; L′ the microstrip per-length inductance, w_pad the pad width across the part,
h_s and h_far the mounting layer's height over the near and far plates, r_a the antipad radius, r_pad the via's pad
radius). It is **empirical (fitted)**: an antipad-independent residual plus a fifth of the strip over the antipad,
which closes the plane model's cavity part on FastHenry's physical copper. It does not claim a mechanism. As the via
moves out of its pad the term hands over linearly to item 1's escape term between e = r_pad and e = r_a (over at
least 0.1 mm), so the strip term is one continuous function of the escape e. On case 7's 0402 its largest step is
0.16 pH per 50 µm of via movement (`test_strip_term_continuous_on_the_case7_footprint`; Task 20d's first form stepped
22.9 pH); on the unit geometry of `engine/tests/test_plane_ports.py` it is 3.7 pH (the first form 36.8).

The two sets were declared before the fit; no case moved between them.
- **Fit set:** via_in_pad_phys, via_in_pad_thick_phys, case7_0402, and case 7's 0402 with cavity 0.4 mm, depth
  0.05 mm, depth 0.2 mm, or 0.35 mm pads (`make_cases.FIT_VARIANTS`). The target is the cavity part (tied − near), in
  which the branch network cancels, so the term does not absorb the near closure's own error. The hole share was set
  on the arbitration's FastHenry hole on/off decks: case 7's 0402 with its antipad filled keeps 22.6 pH of the
  shortfall and only about 4 pH sits on the antipad (via_in_pad: 3.7 pH). The term puts 4.4 of its 27.4 pH on case
  7's antipad.
- **Held out:** case 7's 0402 with a 1.0 mm antipad, a 0.1 mm cavity, or a 0.3 mm drill (0.5 mm via pad); its vias
  moved half out of their pads (e = r_pad / 2 = 0.1 mm) or abutting them (e = r_pad, a 0.25 mm track from the pad
  edge); and an 0603 (KiCad C_0603_1608Metric pads) with a via in each pad (0.3 mm drill, 0.6 mm pad, 0.9 mm antipad)
  on case 7's stack (`make_cases.HELD_OUT`). The last three were never used in any scoring. The final review's fix
  wave (I2, M20d.13) added two more, declared before the escape width's hand-over below was chosen: case 7's 0402 with
  its vias 0.25 mm out of the pads (in the ramp, r_pad < e < r_a) on a 0.25 mm track, and that 0603 with each via's
  pad tangent to its pad (e = r_pad = 0.3 mm) on a 0.25 mm track.

| Case | FastHenry tied / near (pH) | plane model tied / near, h/2 (pH) | cavity part, FastHenry → plane model | tied | Task 20d's first form: cavity part, tied |
|---|---|---|---|---|---|
| via_in_pad_phys (fit) | 211.79 / 132.09 | 222.32 / 143.91 | 79.70 → 78.41 (−1.6 %) | +5.0 % | +0.4 %, +5.7 % |
| via_in_pad_thick_phys (fit) | 959.31 / 225.18 | 975.93 / 233.23 | 734.13 → 742.70 (+1.2 %) | +1.7 % | +1.6 %, +2.1 % |
| case7_0402 (fit) | 375.35 / 168.34 | 372.95 / 164.57 | 207.00 → 208.38 (+0.7 %) | −0.6 % | −1.5 %, −1.8 % |
| cavity 0.4 mm (fit) | 548.26 / (168.34) | 548.01 / 164.57 | 379.92 → 383.44 (+0.9 %) | −0.04 % | −0.5 %, −1.0 % |
| depth 0.05 mm (fit) | 313.27 / 101.61 | 310.81 / 96.52 | 211.66 → 214.28 (+1.2 %) | −0.8 % | −1.3 %, −2.5 % |
| depth 0.2 mm (fit) | 485.18 / 282.61 | 462.29 / 261.35 | 202.57 → 200.94 (−0.8 %) | −4.7 % | −2.4 %, −5.4 % |
| pads 0.35 mm (fit) | 408.77 / 197.05 | 421.88 / 210.88 | 211.72 → 210.99 (−0.3 %) | +3.2 % | −2.6 %, +2.0 % |
| antipad 1.0 mm (held out) | 388.77 / (168.34) | 382.08 / 164.57 | 220.43 → 217.51 (−1.3 %) | −1.7 % | +8.5 %, +3.8 % |
| cavity 0.1 mm (held out) | 285.88 / (168.34) | 279.49 / 164.57 | 117.54 → 114.92 (−2.2 %) | −2.2 % | −4.7 %, −3.3 % |
| drill 0.3 mm (held out) | 314.62 / 143.32 | 339.70 / 164.57 | 171.30 → 175.13 (+2.2 %) | +8.0 % | −4.7 %, +4.2 % |
| vias half out of the pads (held out) | 555.99 / 290.23 | 523.18 / 262.79 | 265.77 → 260.39 (−2.0 %) | −5.9 % | −12.3 %, −11.5 % |
| vias abutting the pads (held out) | 619.17 / 337.97 | 590.41 / 318.73 | 281.20 → 271.68 (−3.4 %) | −4.6 % | −13.1 %, −13.4 % |
| 0603, via in pad (held out) | 390.47 / 175.26 | 373.63 / 155.96 | 215.21 → 217.67 (+1.2 %) | −4.3 % | +0.9 %, −4.5 % |
| vias in the ramp, e = 0.25 mm (held out, I2) | 651.48 / 362.98 | 621.98 / 344.87 | 288.50 → 277.11 (−3.9 %) | −4.5 % | — |
| 0603, vias abutting the pads (held out, I2) | 694.73 / 383.28 | 654.43 / 357.59 | 311.45 → 296.84 (−4.7 %) | −5.8 % | — |

A near value in brackets is case 7's own near deck: the antipad and the cavity are not drawn in it.

Pins (`test_plane_mount.py`): each held-out entry, tied and near, and each held-out cavity part at its measured error
plus 1 point and inside 20 %; each fit-set cavity part at its error plus 1 point and within 3 %; the tied totals of
via_in_pad and case 7's 0402, which enter board Z, at their errors plus 1 point. The held-out near closures (drill 0.3
mm +14.8 %, half out −9.5 %, abutting −5.7 %, 0603 −11.0 %, ramp −5.0 %, 0603 abutting −6.7 %) are the branch
network's, which this term does not touch; their tied totals carry that error.

The escape width at the tangency (final review I2, M20d.15; `mounting._neck_w`). The plane model's escape from the
pad's edge to a via outside it is a strip whose width the search gives. Before, it was the pad's width while the via's
pad overlapped the pad (e < r_pad) and the track's from the tangency on, so the total stepped by +26 pH on case 7's
0402 at e = r_pad (on the optimistic side; the 0603 above read −15.6 % tied, −24.5 % near). Now the strip is the
via pad's chord at the pad edge, 2 √(r² − e²), widened by a track that joins the via and the pad (at least its width)
and never wider than the pad: one continuous function of e that equals the track's width from the tangency on. The
legacy model's search (`computed_mount_l`) keeps the pad width, unchanged. On case 7's footprint no 50 µm of via
movement changes the tied or near total by more than 5 pH above its neighbours' steps
(`test_port_l_continuous_on_the_case7_footprint`; before: 13.3 pH above them at the tangency, a 26.4 pH step); the
cavity parts do not move (the escape is in both closures).

Antipad sensitivity (case 7's 0402, antipad 0.65 → 1.0 mm, what the term adds over the plane model without it): +6.1
pH against FastHenry's +10.4 pH (13.4 pH in all, of which the plane model's barrel and cavity give 3.0 without the
term). Task 20d's first form added 32 pH.

Envelope, fitted and validated on: pad width 0.35-0.95 mm, r_a − r_pad 0.075-0.3 mm, cavity 0.075-1.0 mm, mounting
layer to near plate 0.05-0.2 mm, drill 0.2-0.3 mm, e from 0 to r_pad (and 0.25 mm in the ramp on case 7's 0402).
Outside it the term is an extrapolation.

Where the ~25 pH sits. FastHenry and openEMS agree on case 7's 0402 tied total (375.4 against 373.9 pH, openEMS Fine)
but split it differently: FastHenry near 168.3, tied − near 207.0 pH; openEMS near 184.6, tied − near 189.4 pH
(task-20d-cavity-arbitration.md §2). The term follows FastHenry's split: it is in plate_l, not in the branch. For a
two-pad port plate_l and the branch are in series per via node, so Z_in, and board Z, are the same whichever side
holds it. Only its form changes board results, which is what the pins check.

What R20.5 changed in the two-pad branch (`branch.py`, `mount_inductance(..., closure="near")`), each term measured
with FastHenry on this copper:
- No via-pair term on top of the strips. The strips run to the via centres and already hold the loop down to the
  near plane: 82-108 pH per decap here.
- A pad's run counts only beyond the body. An escape that leaves the pad sideways (the demo's C10 and C30, as KiCad
  routes a fan-out) has no run: 77-96 pH on the demo's decaps. Escapes from the outer pad edge (the Task 11 layout)
  keep the pad's outer half.
- Each escape ends half a barrel radius short of its via's centre. The loop closes down the barrel's wall. Measured
  as an end correction: 0.47 r on short_escape, 0.56 r on the 0201 without via pads.

Without that end, the 0201 reads +26.5 % (fails) and the Task 11 escape cases +4 ... +10 %.

Multi-pin ports (U1, U3; case 5b) are unchanged. With h_v = 0 U1 would read 149.8 pH (−10.7 %), but U3, a via-in-pad
field between ideal ties, has no strip between its sides: its via term is its loop, and without it the matrix is
singular.

U1 sits at +19.9 %, 0.1 % inside the tolerance. The plane model draws one dogbone per via (the first pad's), while the
copper has four in parallel per via.

Remaining two-pad error: the 0603 reads −12.0 %. The 0.3 mm escape enters the 0.95 mm pad from the side, and the
spreading from it into the pad is not modelled.

FastHenry convergence on the 0201 (the smallest features): the top copper raster from 0.025 to 0.0125 mm +0.50 %
(287.39 pH), the plane mesh from 0.05 to 0.025 mm +0.15 % (286.38 pH).

R11.11's barrel-tied cases (`<case>_tied`, "tied_cases", below) draw the plane model's own strips: a body strip of pad
width between the pad centres, a pad strip from the centre to the escape, the via top at one node. They could not show
an error in that drawing, so they no longer gate case 5. The suite still checks them (`test_composite_required_cases`,
`test_composite_all_cases_reported`), within 20 %. After R20.5: −14.0, −12.4, −4.8, −5.6, −3.4 and −15.1 % (same
order as the table below; h → h/2 ≤ 0.11 %).

The barrel-tied cases of ruling R11.11 (`<case>_tied`, "tied_cases" in the JSON; via_in_pad_tied, short_escape_tied
and long_escape_tied, the variants of the cases `mount_l_validated` requires). Before R20.5: "Tied" means FastHenry draws the far closure as for the BGA fields: the GND via is continued through the
cavity and tied to a solid far plane at its barrel (each plating strip's end to the plane node under it, no far-plane
antipad round it), and the port is at the top, across a cut at the middle of the body strip. Pads, body, escapes,
vias, planes and mesh are those of the spec-6.4 case (`tools/fasthenry/README.md`). The 2D side shorts the cavity at
each GND via with a via node of the GND barrel's own radius (the JSON's "derived" "far_ties_xy"), so both sides draw
the same closure. The 2D boards keep a far-plane antipad round the GND via; removing it changes none of the six values
(h = 1 and 0.5 mm).

| Case | FastHenry, tied (pH) | plane model, h = 1 mm / h/2 (pH) | error (h/2) | h → h/2 |
|---|---|---|---|---|
| via_in_pad_tied | 240.74 | 276.84 / 276.75 | +15.0 % | 0.03 % |
| short_escape_tied | 627.33 | 703.11 / 703.02 | +12.1 % | 0.01 % |
| long_escape_tied | 1457.44 | 1571.90 / 1571.67 | +7.8 % | 0.01 % |
| via_in_pad_thick_tied | 1002.58 | 1086.84 / 1085.79 | +8.3 % | 0.10 % |
| short_escape_thick_tied | 1964.16 | 2181.38 / 2180.20 | +11.0 % | 0.05 % |
| two_vias_short_escape_tied | 525.68 | 550.43 / 550.32 | +4.7 % | 0.02 % |

FastHenry's mesh (0.05 mm) is converged on the 1.0 mm core: halving it on a 5 x 3 mm plane moves via_in_pad_thick_tied
+0.08 % and short_escape_thick_tied +0.09 %. On the thin stack it moves via_in_pad_tied −1.5 % (243.98 → 240.24 pH),
so against a finer reference that case would read about +16.7 % (`tools/fasthenry/README.md`).

Why the tied set: case 5 first compared against the spec-6.4 entries ("cases", which gate the closed-form mounting L
and are unchanged). Their port meets the far plane at a single mesh node 0.45 mm from the continued GND via, beside
its 0.8 mm far-plane antipad (`far_contact_xy`), while the vertical current stays in the GND via's barrel. No 2D short
draws that. With the short at the GND via the errors were +6.5, +6.0, +5.1, +12.0, +11.6 and −2.8 % (same order as
above). With a short of the barrel's radius at the contact node (ruling R11.8) they were −2.1, +4.8, +4.7, −16.7,
+6.6 and +0.6 %. With a 0.05 mm short there they were +6.9, +7.9, +6.1, +13.1, +19.6 and +4.3 %, and with a 0.025 mm
short via_in_pad_thick read +28.1 % and short_escape_thick +26.8 %. So on the 1.0 mm core that comparison tested the
closure drawing rather than the model. The tied drawing has no free radius.

Against the tied references the plane model reads high on every decap case (+4.7 ... +15.0 %). On the via-in-pad BGA
fields below, whose closure is drawn the same way, it reads low (−11 ... −17 %). So the sign split of rulings R11.6 and
R11.12 does not come from the closure drawing. The body strip under the part (`branch.py`, as in the closed-form
mounting L) is 143.9 pH of the 276.8 pH on via_in_pad_tied (233.2 pH on the 1.0 mm core). On the dogbone the
plane model's surface terms read +16 % (below). With the via segment 17.5 µm longer (the top end, ruling R11.10), the
tied cases would read +20.0, +15.1, +9.5, +9.5, +12.0 and +7.4 %: via_in_pad_tied (288.95 against 240.74 pH,
+20.03 %) would then miss the 20 % tolerance.

Case 5b, BGA via fields (rail and GND vias in a checkerboard, 1.0 mm pitch, 0.3 mm drill, thin stack; every rail pad
tied, every GND pad tied: the port of a multi-pin part, spec §4.2). FastHenry ties each continued GND via to the far
plane at its barrel, so the 2D short is at each GND via. bga_2x2 and bga_4x4 are via-in-pad; bga_2x2_dogbone (ruling
R11.9) is the 2 x 2 with round 0.5 mm pads, each escaping 0.5 mm from its edge on a 0.2 mm trace, diagonally and all
the same way, to its via: it checks the multi-pin branch network's escapes and pad runs (spec §4.3), which the
via-in-pad fields leave out.

| Case | FastHenry (pH) | plane model, h/2 (pH) | error | h → h/2 |
|---|---|---|---|---|
| bga_2x2 | 63.29 | 52.83 | −16.5 % | 0.00 % |
| bga_4x4 | 13.15 | 11.67 | −11.2 % | 0.13 % |
| bga_2x2_dogbone | 227.17 | 254.57 (before Task 20d: 242.94, +6.9 %) | +12.1 % | 0.00 % |

The references are mesh-converged: from 0.05 to 0.025 mm on a 4 x 4 mm plane, bga_2x2 moves 64.40 → 64.27 pH
(−0.2 %) and bga_2x2_dogbone 228.45 → 228.26 pH (−0.1 %) (`tools/fasthenry/README.md`).

On the via-in-pad fields the plane model reads 11-17 % low. Much of that is the top end of the vias: FastHenry's via
strips start at the top copper's centre line (`make_cases.py`: z_top = t/2), 17.5 µm above the dielectric surface
where the plane model's via segment starts (`branch.py`: the via height is Stackup.z_between, as in the closed-form
mounting L). With the 2D via segment 17.5 µm longer, bga_2x2 reads −8.8 % (not −16.5 %) and bga_4x4 −3.1 % (not
−11.2 %). The bottom end is not the cause: in the via pairs FastHenry's return via also runs from one plate's centre
line to the other's, and pair_5 agrees within +0.1 ... +0.4 % (below). The via height model is not changed (ruling
R11.10): the closed-form mounting L uses the same rule and already reads 5-13 % high on the decap cases; it is left
as a refinement. On the dogbone the two parts err in opposite directions: what the escapes and pad runs add over
bga_2x2 is 201.7 pH in the plane model against 163.9 pH in FastHenry (+23 %; 190.1 pH, +16 %, before Task 20d), and
the vias read low as above, so the case lands at +12.1 % (+6.9 % before Task 20d).

Task 20d's escape term (item 1: the escape's run over the near plate's antipad returns on the plates beyond) applies to
the dogbone's escapes too and adds 11.6 pH (242.94 → 254.57 pH). Ruling R20.12 asked whether FastHenry supports it on a
multi-pin part. The committed deck draws the near plane's antipad holes (0.8 mm across, round each rail via:
`+ hole circle` in `cases/bga_2x2_dogbone.inp`). The same deck with those two holes removed (a scratch deck, nothing
else changed) reads 214.48 pH, so the holes add 12.69 pH in FastHenry. Of that, the barrel through the hole gives 2.9
pH in the plane model without the term (its plate_l barrel segment), which leaves 9.8 pH for the escapes over the
holes. Both 12.7 and 9.8 pH are within ±50 % of the 11.6 pH the term adds, so the term stays on multi-pin escapes. The
rest of the dogbone's +12.1 % is the escapes and pad runs reading high and the vias low (above).

Via pairs (ruling R11.1: barrels r = 0.15 mm, s/r 2.5 and 5, 10 x 10 mm plane pair, d = 0.1 mm; the return via shorts
the plates, the port via comes up through an antipad in the near plate). 2D: two via nodes on the same plane,
z_vias_direct with the return via's column shorted, plus the port via's barrel through the near plate,
µ₀t/2π ln(r_antipad/r) (the Port.plate_l formula), at every h of case 2's set:

| Case | FastHenry, reference (pH) | plane model (pH), h = s/4, s/2, s, 2s (≤ 1 mm) | error |
|---|---|---|---|
| pair_2p5 (s = 0.375 mm) | 33.75 | 30.50, 30.74, 30.74, 30.74 | −9.6 ... −8.9 % (**miss**) |
| pair_5 (s = 0.75 mm) | 73.80 | 73.87, 74.10, 74.11, 74.11 | +0.1 ... +0.4 % |

At s/r = 2.5 a 0.8 mm antipad would contain the return barrel, so both sides use r_antipad = s − r − 0.05 mm =
0.175 mm there (0.4 mm at s/r = 5). pair_2p5 misses its 5 % and is marked `xfail(strict=True)` with the numbers; the
tolerance is unchanged. The reference is itself uncertain at that gap: the 0.075 mm between the barrels is three
plating thicknesses, and FastHenry's barrel (8 flat strips, uniform current across the plating) moves L by +5 to +8 %
from 8 to 32 strips (`tools/fasthenry/README.md`), which widens the gap (on a 2.5 mm plane the 2D reads 10-11 % below FastHenry
with 32 strips and 3 filaments across the plating). At s/r = 5 the same barrel studies move FastHenry by 0.6 % or less, and the two agree to
0.4 %. The close-pair term itself is the exact two-cylinder form (case 2 checks it against acosh), so the open question
is the 3D current at a gap smaller than the cavity, not the formula.

## Path islands and pads on plates (test_path_cases.py)

The copper-path plan's Task 5 (spec "Validation"; rulings R2.5, R3.8-R3.15, R3b.7, R4.1, R4.4) and Task 8b (mixed
ports; rulings R8.1-R8.7): parts whose current reaches the plane pair through copper the plates do not hold (traces,
pours, pads: the plane model's path islands and bridges, `emsolver.pdn.plane.paths`).

**FastHenry** (`test_path_l_against_fasthenry`). FastHenry 3.0.1 at 100 MHz draws the whole chain
(`tools/fasthenry/make_cases.py` `PATH_CASES`, "path_cases" in `mount_l_cases.json`; `tools/fasthenry/README.md`,
"Path islands and pads on plates"): the plates, the path copper, its vias and the part's pads as copper, the loop
closed across the cavity by a short at one point of the plates (case 5's far closure, R20.5). The 2D side is
`validated.path_l` on `validated.path_board`, the same copper as a board, through the plane model's own chain
(find_cavities, find_ports, find_islands, find_bridges, build_system, near_correction, z_vias_direct, z_board), the
short a zero-impedance via node of its barrel's radius, at h = 0.5 mm. Compared: the loop L at the part's pads,
Im Z / ω. The 2D side leaves the part's two-pad body strip out for every port of a deck (ruling R8.6 (a),
`validated._deck_branch`): the decks draw no body copper, their port is across the gap between the pads (case 5's
decks fill it and gate the strip). Every gated case within 15 %, the mean |error| within 8 %. Gated: Task 5's 23 rows
(path_bridge_two_nets among them, ruling R10.1), Task 8b's path_mixed_gnd_trace (a mixed port: vias on one net, only
off-plate copper on the other) and the held-out path_on_plate_gnd_vias and path_on_plate_via_in_pad (written and
solved before the fixes they test were scored: R8.5, R8.6; "(held out)" ends their description in
`mount_l_cases.json`). Known limits (rulings R8.7, R10.2; printed, not gated, `test_relief_form_is_a_known_limit` pins
them): the relief form (a part whose rail pad joins its plate only through a thermal relief), which the plane model
reads about 30 % low: path_mixed_rail_spokes and the held-out path_mixed_rail_spokes_far draw the spokes as tracks (C1 a
mixed port), path_rail_spokes_in_fill and path_rail_spokes_far_in_fill the same copper with the spokes in the plate's
fill, as KiCad stores a relief (C1 a vias port on its near plate; the same FastHenry deck and reference). No physical
fix was found, so the plane run flags such a port, whatever its connection form (`paths.find_reliefs`: the board file's
pad connection, the plate copper round a pad on its plate, or copper within 1 mm of the plate off it; a CAUTION naming
the miss), and its rail's verdict is NOT SIGNED OFF, never PASS (FAIL stays FAIL). Known limits too
(`test_plate_pad_form_is_a_known_limit` pins them): the plate-pad form, a rail pad lying on its plate, the return
entering the planes at the other pad's vias (path_plate_pad_p112, _p2, _p3 and _p4: C1's VDD pad in the F.Cu VDD plate
1.12, 2, 3 and 4 mm from its GND pad, whose two vias enter In1; and the held-out path_plate_pad_p4_via_in2). The 2D
chain has no term for the plate copper between such a pad and the return's entry, so it reads 327.4 pH at every pitch
against FastHenry's 384 to 729 pH; path_plate_pad_p112 (−14.78 %) is inside 15 %, the other three outside. A two-pad
part carries its body strip in every run (L'(w, h_s) x the pad pitch, `branch.py` `_body_h`), which more than covers
the form: with the strip kept (`validated.path_l_with_body`) the 2D chain reads 33 to 82 % above FastHenry on each, so
a two-pad part is not flagged; a part with more than two pads carries no strip and reads low, so the plane run flags
such a port (`paths.find_plate_pads`: a part with pads on the rail and its reference other than a two-pad part, one
with exactly two pads, one on each net, whose pad of either net lies on its plate on the part's layer, whatever its
vias or plated hole, a relief pad aside; a CAUTION naming the miss), and its rail's verdict is NOT SIGNED OFF, never
PASS (FAIL stays FAIL). It flags no port of any path deck, as every deck's C1 is a two-pad part. No measured via
clears the form: path_plate_pad_p4_via_in2 (held out; p4 with a VDD via in the VDD pad into an In2 VDD plate and a
second one by the far short) reads 293.9 pH against FastHenry's 522.0, −43.69 %, a known-limit row like the other
four. path_bridge_two_nets (R3b.7 (c): the plane model sums the two crossings in series) is gated like every other row
(ruling R10.1): it reads 0.940 x FastHenry, 6.0 % low (0.975 x while the 2D side carried the body strip the deck
lacks), so a two-net bridge's L reads about 6 % low (Kria's R156 bridge about 19 pH). At run time `paths_validated`
(case 9) holds the 14 required cases to the same 15 % and 8 % mean, and `plane_model_validated` (case 9a, every run)
holds path_on_plate_gnd_vias, the pad on its own plate.
Stack F.Cu | h | In1 | 0.2 | In2 | 0.2 | B.Cu, 35 um copper, h 0.2 mm unless named.

| Case | Copper | FastHenry (pH) | plane model before Task 5 (pH) | error | plane model (pH) | error |
|---|---|---|---|---|---|---|
| path_strip_w0.2_h0.1 | 20 mm trace, w 0.2, h 0.1, into a plate edge | 5961.66 | 6180.5 | +3.67 % | 6176.1 | +3.60 % |
| path_strip_w0.2_h0.2 | w 0.2, h 0.2 | 8315.50 | 8880.4 | +6.79 % | 8867.2 | +6.63 % |
| path_strip_w0.2_h0.4 | w 0.2, h 0.4 | 11025.82 | 12002.2 | +8.86 % | 11964.2 | +8.51 % |
| path_strip_w0.5_h0.1 | w 0.5, h 0.1 | 3506.29 | 3481.5 | −0.71 % | 3479.8 | −0.76 % |
| path_strip_w0.5_h0.2 | w 0.5, h 0.2 | 5397.17 | 5599.0 | +3.74 % | 5593.7 | +3.64 % |
| path_strip_w0.5_h0.4 | w 0.5, h 0.4 | 7860.47 | 8346.4 | +6.18 % | 8331.1 | +5.99 % |
| path_strip_w2_h0.1 | w 2, h 0.1 | 1287.23 | 1222.9 | −5.00 % | 1222.6 | −5.02 % |
| path_strip_w2_h0.2 | w 2, h 0.2 | 2226.12 | 2222.9 | −0.15 % | 2221.9 | −0.19 % |
| path_strip_w2_h0.4 | w 2, h 0.4 | 3752.33 | 3868.3 | +3.09 % | 3865.4 | +3.01 % |
| path_l_via | L-shaped 0.3 mm trace (10 + 10 mm), a via into an In2 plate | 6974.63 | 7518.8 | +7.80 % | 7263.3 | +4.14 % |
| path_pour_4via | 5 x 10 mm pour fed at one end, 4 vias out; return two layers down | 1480.29 | 1931.5 | +30.48 % | 1661.7 | +12.26 % |
| path_far_ref | 15 mm, 0.3 mm trace, its reference two layers away | 7521.65 | 8011.1 | +6.51 % | 7900.9 | +5.04 % |
| path_two_decaps C1 | two 0402s on one 0.5 mm trace | 5375.87 | 5609.2 | +4.34 % | 5609.1 | +4.34 % |
| path_two_decaps C1-C2 |  | 2790.11 | 2915.0 | +4.48 % | 2909.0 | +4.26 % |
| path_two_decaps C2 |  | 2905.44 | 3050.1 | +4.98 % | 3062.0 | +5.39 % |
| path_trace_over_own_gnd | 0.2 mm trace over its decap's own GND pour (R3.8) | 4497.24 | 4709.0 | +4.71 % | 4729.1 | +5.16 % |
| path_twin_narrow | 0.2 mm VDD over 0.2 mm GND trace, no plane beyond (R3.8) | 6577.09 | 6934.4 | +5.43 % | 7041.0 | +7.05 % |
| path_stacked_parallel | two stitched GND pours, current the same way, VDD pour below (R3.11) | 2348.04 | 4366.9 | +85.98 % | 2395.1 | +2.00 % |
| path_out_and_back | GND out on F.Cu, back on In1 under it (R3.11) | 1267.22 | 1253.5 | −1.09 % | 1214.8 | −4.14 % |
| path_pad_over_own_pour | 0603's GND pad over its own GND pour (R3.13, R3.14) | 517.86 | 409.2 | −20.99 % | 443.8 | −14.31 % |
| path_bridge_split_plane | split VDD plate joined by a 10 mm, 0.5 mm trace (R2.5) | 3219.20 | 3691.5 | +14.67 % | 3428.0 | +6.49 % |
| path_both_nets | 0603 on a VDD trace island and a GND pour island (R4.1) | 2491.87 | 2632.7 | +5.65 % | 2596.0 | +4.18 % |
| path_mixed_gnd_trace | 0402: VDD via in its pad into In2, GND pad on a 0.25 mm F.Cu trace to two vias into In1 (Task 8b) | 2119.96 | | | 2229.7 | +5.18 % |
| path_on_plate_gnd_vias | 0402-like: VDD pad in the F.Cu VDD plate, GND pad in a clearance, two vias beside it (held out) | 536.08 | | | 497.5 | −7.20 % |
| path_on_plate_via_in_pad | the same, the two GND vias in the GND pad (held out) | 433.79 | | | 376.2 | −13.27 % |
| path_mixed_rail_spokes | decap: GND pad's two vias into In1, VDD pad joined to the F.Cu VDD plate by four spokes (known limit, R8.7) | 474.20 | | | 325.3 | −31.41 % |
| path_mixed_rail_spokes_far | the same, its GND vias 2 mm along a track beyond the pad (held out; known limit, R8.7) | 1093.58 | | | 764.3 | −30.11 % |
| path_rail_spokes_in_fill | path_mixed_rail_spokes with its spokes in the plate's fill (its deck; known limit, R10.2) | 474.20 | | | 328.5 | −30.72 % |
| path_rail_spokes_far_in_fill | path_mixed_rail_spokes_far with its spokes in the plate's fill (its deck; known limit, R10.2) | 1093.58 | | | 752.2 | −31.22 % |
| path_bridge_two_nets | both plates split, crossed by a VDD and a GND trace (R3b.7 c) | 7546.36 | 7357.6 | −2.50 % | 7093.9 | −6.00 % |
| path_plate_pad_p112 | decap: VDD pad lying in the F.Cu VDD plate (no via) 1.12 mm from its GND pad, whose two vias enter In1 (known limit, plate-pad form) | 384.24 | | | 327.4 | −14.78 % |
| path_plate_pad_p2 | the same, 2 mm (known limit, plate-pad form) | 462.39 | | | 327.4 | −29.18 % |
| path_plate_pad_p3 | the same, 3 mm (known limit, plate-pad form) | 588.20 | | | 327.4 | −44.33 % |
| path_plate_pad_p4 | the same, 4 mm (known limit, plate-pad form) | 729.21 | | | 327.4 | −55.10 % |
| path_plate_pad_p4_via_in2 | the same with a via in the VDD pad into an In2 VDD plate and a second one by the far short (held out; known limit, plate-pad form) | 522.01 | | | 293.9 | −43.69 % |

Measured at h = 0.5 mm: −14.31 ... +12.26 %, mean |error| 5.68 % over the 26 gated rows (worst
path_pad_over_own_pour −14.31 %, then path_on_plate_via_in_pad −13.27 %; path_bridge_two_nets −6.00 %); the known
limits −31.41, −30.11, −30.72 and −31.22 % (relief form) and −14.78, −29.18, −44.33, −55.10 and −43.69 % (plate-pad
form; with the body strip kept +33.19, +42.00, +39.61, +35.18 and +82.41 %). Task 8b's body-strip exclusion (R8.6 (a)) moved two
rows, the ones whose port is on vias: path_bridge_split_plane 3689.3 → 3428.0 pH (+14.60 → +6.49 %) and
path_bridge_two_nets 7355.3 → 7093.9 pH (0.975 → 0.940 x); the island ports' rows did not move (they carried no
strip before Task 8b and the decks leave it out now). "Before Task 5" is the plane model at the start of Task 5
(dd6a2bc) against the same references: three cases outside 15 % (path_stacked_parallel +86 %, path_pour_4via +30 %,
path_pad_over_own_pour −21 %), mean 10.70 %.
Task 5 fixed three things in `paths.py` (test-first, `engine/tests/test_plane_paths.py`), each case's error after each
step (in order):

| Fix | what it changes | the cases it moves |
|---|---|---|
| the local width of a pour, pad or via pad is its copper's chord through the cell (`_chord`), not inf (F = 1) | a pour strip w wide is the microstrip of its width | path_pour_4via +30.48 → +12.26 %, path_l_via +7.80 → +4.14 %, path_far_ref +6.51 → +5.04 %, path_stacked_parallel +85.98 → +59.36 %, path_pad_over_own_pour −20.99 → −28.58 %, path_out_and_back −1.09 → −7.64 %, path_twin_narrow +5.43 → +7.05 %, path_both_nets +5.65 → +3.15 %, path_trace_over_own_gnd +4.71 → +4.19 %, path_two_decaps C1 +4.34 → +3.51 %, C2 +4.98 → +4.15 %; the strips by 0.4 % or less |
| a partner island's cell finds its facing past its own island's copper (`_facing(skip=)`) | a pour stacked over a partner cell no longer hides the pair and charges the gap twice | path_stacked_parallel +59.36 → −1.87 % |
| against this island's own port tie (a pad) the island's cell takes the pair energy | a port on an island has no mounting branch: the energy handed to the pad was lost | path_pad_over_own_pour −28.58 → −14.31 %, path_out_and_back −7.64 → −4.14 %, path_stacked_parallel −1.87 → +2.00 %, path_trace_over_own_gnd +4.19 → +5.16 %, path_two_decaps C2 +4.15 → +5.39 %, C1 +3.51 → +4.34 %, path_both_nets +3.15 → +4.18 % |

Convergence. FastHenry with every cell halved (`tools/fasthenry/README.md`): −0.16 % (path_strip_w0.5_h0.2,
path_pour_4via), −0.31 ... −0.39 % (path_two_decaps), −1.28 % (path_pad_over_own_pour: the model's error there
−13.2 %); path_bridge_split_plane's halved deck was stopped unsolved after 47 min at 6.9 GB. The plane model at
h = 0.25 mm: path_bridge_split_plane +16.48 % (with the body strip, before R8.6 (a); +8.36 % without it),
path_pad_over_own_pour −12.05 %, path_pour_4via +12.30 %, path_strip_w0.5_h0.2 +4.17 %, path_strip_w0.2_h0.4 +9.02 %,
path_mixed_gnd_trace +5.18 %: the tolerance holds on the suite's h = 0.5 mm (as cases 5 and 5b) and, with the strip
out like for like, at h = 0.25 mm too.

Where the error is. The strips at 10 mm as well as 20 mm (`tools/fasthenry/README.md`, "Slope and ends") split each
strip's error into the trace's L' and its ends. The plane model's L' is Hammerstad's microstrip (zero thickness, no
internal inductance): +2.2 % (w 0.5, h 0.2), +5.5 % (w 0.2, h 0.4) and −6.6 % (w 2, h 0.1) against FastHenry's. Its
ends (the pad, the entry into the plate's edge and the plate to the short) read +83, +362 and +11 pH over
FastHenry's 284, 480 and 139 pH: high where the trace is narrow against h (the edge entry's spreading from a radius of
w / 4). path_bridge_split_plane has two such entries.

**R** (`test_path_r_closed_form_and_fasthenry_dc`, 2 %). The island R of the strips and of the L-shaped trace
(`PathIsland.port_r_ohm`, the island's DC network with its entries shorted) against ρl/(wt) (the L counting its
corner square as 0.56 squares and adding the via's barrel, `via_segment_conductance`); the pour fed at one end and
leaving through four vias against FastHenry's DC R of the same copper (`path_pour_4via_dc`, 1 Hz, cells a quarter of
the others', the barrels' far ends tied; FastHenry 1.871, 1.887, 1.899 mΩ at cells x 1, 1/2, 1/4).

| Case | plane model | reference | error |
|---|---|---|---|
| path_strip_w0.2_h* (20 mm) | 49.1429 mΩ | 49.1429 mΩ | −0.00 % |
| path_strip_w0.5_h* | 19.6571 mΩ | 19.6571 mΩ | −0.00 % |
| path_strip_w2_h* | 4.9143 mΩ | 4.9143 mΩ | −0.00 % |
| path_l_via (10 + 10 mm, 0.3 mm, via to In2) | 32.7316 mΩ | 32.4285 mΩ | +0.93 % |
| path_pour_4via (FastHenry DC) | 1.9309 mΩ | 1.8981 mΩ | +1.73 % |

**End to end** (`test_trace_fed_regulator_end_to_end`; ruling P2: the lower-level pipeline, as run_pdn_plane will
wire it in Task 6). A 40 x 30 mm plane pair (GND In1, VDD In2, 0.2 mm), the VRM's 0R link reaching the VDD plate
through a 20 mm, 0.5 mm F.Cu trace and a via, two 10 µF and four 100 nF decaps and the load with a via in each pad.
Check 1 (5 %): |Z_in| at 100 kHz against R_vrm + the DC solver's R from the link's pad to the load and back to the
entry: 22.524 against 22.125 mΩ, +1.80 %. Check 2 (10 %, ruling R5.5): |Z_in| from 100 kHz to 1 MHz against a lumped
chain built by hand from references outside the plane solve, nothing read from its Z_board: the plane the analytic
rectangular cavity Z matrix (`segmentation.RectModel`, the reference of cases 1 and 4: full Z', so the plates' R, and
its (0, 0) term, the plane capacitance) of the 40 x 30 mm pair with a via port (side r / 0.447, R10.1) at each port's
rail via; in series at R1 its path R_path s(f) + jωL_path from its `PathIsland` (gated by FastHenry above) and the
entry's barrel; in series at each decap and the load its mounting L (`Branches` plus `Port.plate_l`, gated by cases 5
and 5b); the VRM, the decaps (ESR + jωESL + 1/(jωC)) and the open load attached, Z_in = Z_LL − Z_LE (Z_EE +
Z_el)⁻¹ Z_EL. Measured −0.03 ... +0.02 % over 11 frequencies. The first chain (Task 5 as committed) took the path's
and each decap's loop L from the Z_board under test (−1.86 ... +1.29 %): it passes with the solve's island L scaled
by 1.3 (−1.70 ... +1.56 %), where this one reads −1.64 ... +11.66 % and fails. This chain moves by −17 % at 1 MHz with
the plane's inductance left out, and by about 6 % with the island's L 15 % off or the mounting L 20 % off.

Pads on plates (rule A): `test_pad_on_plate_case_1` stays in `test_plane_rect.py` (ruling P1).

## The local field solve against FastHenry (test_local_cases.py)

The plate-field-solve plan corrects a port whose pad lies on its plate (the relief form, a multi-pin part's plate pad,
a two-pad decap on its plate) by ΔL = L_field(W) − L_2D(W): a quasi-static PEEC field solve of a window W round the
part (`engine/src/emsolver/pdn/plane/local/`) less the 2D model's L on the same window. Each of its two corrections,
multi_pin and two_pad, is applied only where its recorded gate passes: `local.correct.local_validated(kind)` reads
`engine/src/emsolver/pdn/local_cases.json` (package data, shipped in the sidecar), stamped with a hash of the local
package's source (`local_version()`), and fails closed (another stamp, a missing required case, a malformed row, any
tolerance missed). The relief and plate-pad rows of test_path_cases.py stay known limits of the uncorrected 2D; their
corrected rows are gated here.

**The rows** (rulings R4.17, R7.1 to R7.5; `validation/local_harness.py` `CASES`):
- multi_pin, not held out: the family decks the field gate passes (`GATED_FAMILY`) and the four solver-study cases in
  place of the reference-limited ones; held out: the conforming redrawings of local_p2_gap0p1, local_p2_gap0p4 and
  local_p6 (`<name>_c`) and the three synthetic window decks (`validation/local_boards.py`); Kria: J_SOM240_1's window;
- two_pad, not held out: the conforming body decks (`<LOCAL_BODY name>_c`); held out: the conforming body held-outs.
  Its Kria row, local_kria_c115, has no FastHenry value (its run could not reserve its Krylov space, ruling R2b.2), so
  the kind fails closed on that required case (ruling R7.3).

**References** (`local_harness.reference`): a family deck's value (`deck_references.reference`); a study case's
Richardson extrapolation of its conforming levels; a gate case's extrapolation (three levels by Richardson, two with
order 1 assumed, flagged), or, where its levels give only a bracket (path_plate_pad_p112_body_c,
path_plate_pad_p2_body_c, local_p6_body_c), its finest level with the bracket and "reference not converged" recorded
(ruling R7.1); a window deck's single level (the window writer's 0.05 mm lattice), flagged.

**A row** (`local_harness.row`), each case built as a plane run builds it (the run's fringing, `cavities.FRINGING`,
for every 2D number; its port as find_islands, find_reliefs and find_plate_pads classify it):
- field: `field_l` of the deck solved whole at its grid pitch; field error against FastHenry (5 %);
- 2D: the deck's own 2D chain (`validated.chain_z`, h 0.5 mm; the path decks' branch for multi_pin, the run's, with
  the body strip, for two_pad); ΔL on the window (`local.correct.solve_window`'s pieces: `window_board`, `field_l` at
  its grid pitch, `l2d` at h_W = min(h, 0.25 mm));
- corrected = 2D + ΔL, its error against FastHenry (15 % each, 8 % mean over the kind); a Kria row's deck is W
  itself: its corrected value is L_field(W) (15 %), its field error null;
- convergence (design §8.5): |ΔL(variant) − ΔL| / L_2D(W) for g → g/2, m → 1.5 m, R_RET → 1.5 R_RET and
  h_W → h_W/2, each within 3 %;
- the envelope's measures of W (its copper layer count and cavity separations: `envelope` records each kind's range),
  its smallest feature, pitch and cells; every field solve's window digest, pitch, cells and L; flags. A field solve
  past MAX_CELLS (57,000 cells, the budget a run's port is held to) is solved offline for the scoring only, and its
  row says so. A window, solve or 2D side that fails is recorded with its reason (`failures`), and the numbers it
  leaves unmeasured read infinite (JSON's `Infinity`, which `json` reads back as inf), so the gate fails that row
  closed with it.

**Recorded** (Task 7, 2026-12-24; one scoring, 54 min on 4 cores; pH at 100 MHz; conv in % of L_2D(W)):

| Case | Kind | Held out | FastHenry | Field | 2D | ΔL | Corrected | Error % | Field error % | Conv g / m / R_RET / h_W (% of L_2D(W)) |
|---|---|---|---|---|---|---|---|---|---|---|
| path_mixed_rail_spokes_far | multi_pin | no | 1093.58 | 1108.77 | 762.69 | - | - | inf | +1.39 | inf / inf / inf / inf |
| path_rail_spokes_far_in_fill | multi_pin | no | 1093.58 | 1108.77 | 751.79 | - | - | inf | +1.39 | inf / inf / inf / inf |
| path_plate_pad_p112 | multi_pin | no | 384.24 | 384.66 | 326.07 | 41.48 | 367.54 | -4.35 | +0.11 | 2.51 / 0.84 / 0.00 / 0.17 |
| path_plate_pad_p2 | multi_pin | no | 462.39 | 483.69 | 326.07 | 142.77 | 468.84 | +1.39 | +4.61 | 3.02 / 4.75 / 0.00 / 0.11 |
| path_on_plate_gnd_vias | multi_pin | no | 536.08 | 521.61 | 495.95 | 8.51 | 504.46 | -5.90 | -2.70 | 3.74 / 1.82 / 0.00 / 0.00 |
| path_on_plate_via_in_pad | multi_pin | no | 433.79 | 440.55 | 374.33 | 51.49 | 425.82 | -1.84 | +1.56 | 2.51 / 1.45 / 0.00 / 0.06 |
| study_p4 | multi_pin | no | 1079.70 | 1107.37 | 427.42 | 605.21 | 1032.63 | -4.36 | +2.56 | 9.09 / 1.96 / 0.00 / 0.00 |
| study_p4_via_in2 | multi_pin | no | 944.09 | 963.19 | 358.65 | 587.82 | 946.47 | +0.25 | +2.02 | 8.50 / 1.90 / 0.00 / 0.00 |
| study_spokes | multi_pin | no | 627.74 | 652.57 | 459.52 | 171.56 | 631.08 | +0.53 | +3.95 | 6.38 / 0.49 / 0.00 / 0.11 |
| study_bridge | multi_pin | no | 5577.21 | 5642.53 | 4546.60 | 71.32 | 4617.93 | -17.20 | +1.17 | 2.59 / 5.90 / 0.00 / 0.02 |
| local_p2_gap0p1_c | multi_pin | yes | 378.16 | 393.89 | 218.11 | 146.33 | 364.44 | -3.63 | +4.16 | 10.55 / 2.03 / 0.00 / 0.11 |
| local_p2_gap0p4_c | multi_pin | yes | 978.72 | 1002.52 | 822.04 | 122.43 | 944.47 | -3.50 | +2.43 | 2.14 / 0.12 / 0.00 / 0.13 |
| local_p6_c | multi_pin | yes | 1759.73 | 1793.76 | 427.53 | 1264.93 | 1692.45 | -3.82 | +1.93 | 12.89 / 2.05 / 0.00 / 0.01 |
| local_qfn16_ep | multi_pin | yes | 347.42 | 356.20 | 437.03 | -91.09 | 345.94 | -0.43 | +2.53 | 1.28 / 0.34 / 0.00 / 0.02 |
| local_th_connector | multi_pin | yes | 532.42 | 533.45 | - | - | - | inf | +0.19 | inf / inf / inf / inf |
| local_three_pad_via_in2 | multi_pin | yes | 848.74 | 849.85 | 284.14 | - | - | inf | +0.13 | inf / inf / inf / inf |
| local_kria_j_som240_1 (Kria) | multi_pin | no | 110.01 | 110.29 | 263.20 | -152.90 | 110.29 | +0.26 | - | 1.29 / 4.12 / 0.50 / inf |
| path_plate_pad_p4_via_in2_body_c | two_pad | no | 479.25 | 486.81 | 1016.94 | -554.72 | 462.22 | -3.55 | +1.58 | 0.32 / 0.21 / 0.00 / 0.00 |
| path_plate_pad_p112_body_c | two_pad | no | 520.86 | 522.95 | 625.24 | -139.34 | 485.90 | -6.71 | +0.40 | 1.12 / 0.49 / 0.00 / 0.08 |
| path_plate_pad_p2_body_c | two_pad | no | 547.26 | 547.30 | 756.45 | -249.49 | 506.97 | -7.36 | +0.01 | 0.25 / 0.37 / 0.00 / 0.00 |
| path_plate_pad_p3_body_c | two_pad | no | 552.37 | 561.65 | 921.08 | -400.01 | 521.07 | -5.67 | +1.68 | 0.34 / 0.27 / 0.00 / 0.00 |
| path_plate_pad_p4_body_c | two_pad | no | 569.34 | 572.06 | 1085.71 | -554.18 | 531.53 | -6.64 | +0.48 | 0.32 / 0.21 / 0.00 / 0.00 |
| path_mixed_rail_spokes_body_c | two_pad | no | 533.46 | 530.79 | 752.44 | -209.34 | 543.10 | +1.81 | -0.50 | 0.54 / 0.01 / 0.00 / 0.07 |
| local_p2_gap0p1_body_c | two_pad | yes | 288.41 | 303.87 | 411.16 | -132.03 | 279.13 | -3.22 | +5.36 | 0.56 / 0.39 / 0.00 / 0.02 |
| local_p2_gap0p4_body_c | two_pad | yes | 890.33 | 943.90 | 1344.74 | -444.19 | 900.55 | +1.15 | +6.02 | 0.20 / 0.03 / 0.00 / 0.03 |
| local_p6_body_c | two_pad | yes | 583.79 | 590.89 | 1414.97 | -864.36 | 550.60 | -5.68 | +1.22 | 0.26 / 0.15 / 0.00 / 0.00 |
| local_0402_relief_body_c | two_pad | yes | 513.18 | 516.11 | 678.90 | -149.98 | 528.92 | +3.07 | +0.57 | 0.50 / 0.13 / 0.00 / 0.02 |

- multi_pin: **not validated**: `path_mixed_rail_spokes_far: corrected 2D +inf % vs FastHenry, tolerance 15 %`.
  The far relief decks' window holds their two GND vias centred on W's edge, kept with no pad, so the barrels' F.Cu
  ends find no copper and the field solve refuses the window; study_bridge reads −17.20 % (the bridge lies outside W);
  the held-out local_th_connector (its deck's own 2D and its window's both leave J1 out: none of its vias in the plane
  mesh; its window's GND J1:3 barrel finds no F.Cu copper) and local_three_pad_via_in2 (its window holds no GND pad of
  U2) are not scored; and ΔL's convergence misses on nine scored rows (g → g/2 up to 12.89 %, m → 1.5 m up to 5.90 %;
  J_SOM240_1's 2D side at h_W/2 leaves the port out). Where scored, the corrected errors are −5.90 to +1.39 % but for
  study_bridge, the field errors −2.70 to +4.61 %.
- two_pad: **not validated**: `local_kria_c115: a required case of the two_pad correction is not recorded`. Its rows
  otherwise read −7.36 to +3.07 % corrected (mean |error| 4.49 %) with ΔL converged within 1.12 %; the held-out
  local_p2_gap0p1_body_c and local_p2_gap0p4_body_c miss the field tolerance (+5.36 %, +6.02 % against
  extrapolations at FastHenry's assumed and 0.40 orders; +1.01 % and −0.32 % against their finest levels).

`test_local_gate` holds each kind's outcome to `GATE_OUTCOME` and checks local_validated's exact reason;
`test_envelope_covers_the_rows`, `test_local_cases_json_version` and `test_local_decks_recorded` check the record and
its provenance; `test_local_cases_json_no_drift` recomputes every row (every 2D number, window and envelope measure),
each field solve's window rebuilt and its digest (the engine's cache key) checked against the record, its L then
taken from the record, which the stamp holds to this solver. `EMSOLVER_LOCAL_DRIFT_FULL=1` re-solves every field
problem too (about an hour).

Regenerate (the held-out decks are scored once; a rerun of the record is a re-scoring):

```
python3 validation/make_local_cases.py > out/local_cases.log 2>&1   # every row, then local_cases.json (about 55 min)
python3 validation/make_local_cases.py --dry-run study_p4            # rows not held out, no record
```

Each row is written to `out/local_cases/rows/<case>.json` as it is done, under a key (the stamp, the harness's
sha256, the fringing): a rerun after a restart computes only the rows it lacks.

## Via pairs with cut spreads (test_plane_nearfield_cut.py)

A via beside a face with no copper (a hole, a slot, the plate's edge) has its bilinear spread cut on a coarse mesh, or
is attached at the nearest copper, and the lattice holds its current at the spread, off the via's centre. Such a barrel
keeps its self term and gets no pair term with another key (`nearfield.py`, "Spreads off their via"): the pair's
mutual is the lattice's, between the spreads as placed. These rows measure what that costs on the sign-off meshes.
A 20 x 20 mm plane pair (d 0.1 mm, ideal plates), two port vias of radius 0.01 mm, the loop L at 1 MHz, in five shapes
round a 1 x 1 mm square hole, a 0.6 x 4 mm slot and the plate's edge. The reference is the same pair at h = 0.05 mm,
where neither spread is cut (h = 0.0625 mm reads within 0.5 % of it): the model's own converged answer, not an
outside solver. Each row is printed and held to the common 15 % band; a row with a cut spread must have no pair term,
and every shape has one at h = 1 mm.

| Shape | Spacing | h 1 mm (cut) | h 0.5 mm | Pair term at the true spacing (before), h 1 / 0.5 mm |
|---|---|---|---|---|
| corner of the hole | 0.99 mm | −0.22 % | −2.81 % (cut) | −6.77 / −4.16 % |
| along the hole's side | 0.6 mm | −6.97 % | −3.57 % (cut) | −7.69 / −1.96 % |
| across the slot | 1.1 mm | −3.46 % | +1.33 % (whole) | −5.98 / +1.33 % |
| along the slot's side | 0.9 mm | −13.47 % | −0.40 % (whole) | −9.26 / −0.40 % |
| along the plate's edge | 0.9 mm | −11.39 % | +0.61 % (whole) | −7.11 / +0.61 % |

Reference loop L: 239.88, 180.19, 339.39, 206.91 and 203.72 pH. With the rule, three of the five h = 1 mm rows read
closer to the reference than with the pair term at the true spacing, and two read lower (along the slot's side and the
plate's edge, within the band); at 0.5 mm the cut rows move by about 1.5 % either way. The rule is kept for the
reason `nearfield.py` gives (a pair term at the true spacing made the stitch runs' inductance indefinite on the Kria
K26), and these rows hold its cost on cut spreads within the band. The convergence check reports the rest on a board.

## The plane model's run-time gates (plane_model_validated, paths_validated)

`emsolver.pdn.plane.validated.plane_model_validated()` decides at run time whether the plane model's results may count
for sign-off, as `mount_l_validated()` does for the computed mounting L (rulings P5, R11.3). It runs small, fixed
versions of cases 1, 2, 3, 4, 4b, 5, 5b, 8 and 9a on the shipped solver at h = 0.5 mm (the grid on which this suite
applies its tolerances) with the tolerances of this suite, fixed in code: fewer frequencies (each more than 5 % in f
from every peak and dip of its reference), one port pair, one shape (the L of case 3). Every plane-model run waits on
it. Case 9a is the pad that lies on its own plate (rule A: every Kria K26 regulator's port has this form), which a run
uses with or without path islands: FastHenry's path_on_plate_gnd_vias within 15 % (7.20 %). Case 9, the copper-path
cases, is a gate of its own, `paths_validated()` (ruling R5.3): only a run with path islands or bridges uses what it
validates, so only such a run waits on it (run_pdn_plane wires that in the copper-path plan's Task 6, ruling R5.4), and
a run without islands keeps the time it had. The references are in `engine/src/emsolver/pdn/plane_cases.json` (package
data, shipped in the sidecar), written by `validation/make_plane_cases.py` from this suite's own reference code;
`test_plane_cases_json_no_drift` regenerates them and checks the file. Cases 5, 5b, 9 and 9a read `mount_l_cases.json`;
case 2's acosh is computed in the engine. Both gates fail closed (a reference file for another geometry, a value that is
not finite, a missing required FastHenry case or any exception gives "not validated" with the case named) and each is
cached per process.

Measured on an idle 4-core machine, one BLAS thread, each in a fresh process: plane_model_validated 1.8-2.9 s (0.3-0.5
s more for the import; 1.3 s when first measured; 1.8-2.7 s in five processes with case 9a, 0.02 s of it, against
2.0-2.5 s in three without it), paths_validated 3.3-3.6 s (alone or after the other; with
path_mixed_gnd_trace added 2.9-4.8 s in ten of eleven fresh processes, one at 6.4 s, against 3.2-4.5 s in eight
without it, same machine); a second call returns the cached answer. The demo's cold 2D run
(`engine/tests/test_perf.py::test_demo_2d_under_5s`, the gate included) takes 2.6-3.9 s. Under oversubscription (OpenBLAS at 4 threads while two other processes kept two cores busy)
case 4 alone took 100-176 s; with one BLAS thread it stays at 0.6 s.

| Gate case | reduced to | worst error | tolerance | time |
|---|---|---|---|---|
| 1 | the 4 mm port, self and transfer \|Z\|, 6 frequencies to 0.95 GHz, full Z' | 0.14 % | 1 % | 0.19 s |
| 2 | 3 pairs (s/r 2.5 in one cell, 5, 10), one h, 1 MHz | 0.56 % | 3 % | 0.01 s |
| 3 | the L, \|Z11\|, \|Z21\|, \|Z22\|, 6 frequencies to 0.75 GHz | 0.46 % | 2 % | 0.17 s |
| 4 | \|Z11\|, \|Z21\|, \|Z22\|, 5 frequencies to 0.76 GHz | 0.04 % | 3 % | 0.50 s |
| 4b | the L at 100 kHz | 0.04 % | 15 % | 0.03 s |
| 5 | the 39 physical-copper cases: Task 11's six tied (the short at each GND via barrel) and near, the demo's four near, case 7's 0402 tied and near, the via-in-pad term's 21 fit-set and held-out entries | 19.89 % (demo_U1_near) | 20 % | 0.18 s |
| 5b | the three BGA fields (via-in-pad 2 x 2, 4 x 4; 2 x 2 dogbone) | 16.5 % (bga_2x2) | 20 % | 0.03 s |
| 8 | 10 frequencies 0.1 MHz - 1 GHz, nominal and corner | 0.06 % | 1 % | 0.32 s |
| 9a | path_on_plate_gnd_vias: an 0402-like decap, its VDD pad in the F.Cu VDD plate, its GND pad in a clearance with two vias beside it into the In1 GND plate | 7.20 % | 15 % | 0.02 s |
| 9 (paths_validated) | the copper-path plan's 14 required FastHenry path cases: the nine strips, path_pour_4via, path_two_decaps (both loops and their transfer term), path_bridge_split_plane and path_both_nets (controller addition 5), and the mixed port path_mixed_gnd_trace (ruling R8.9: +5.18 %, 0.10 s) | 12.26 % (path_pour_4via); mean 4.97 % over 16 rows | 15 %; mean 8 % | 2.9-4.8 s |

The via pair cases (R11.1) are not in either gate.

## Full-wave against analytic and the 2D model (test_fullwave_rect.py, test_fullwave_vs_2d.py)

openEMS (GPLv3) runs as a separate process on the XML the engine writes; it is never imported or linked. Run with
`EMSOLVER_OPENEMS=<path to openEMS> python3 -m pytest -m openems validation/test_fullwave_rect.py
validation/test_fullwave_vs_2d.py` (the default run deselects `openems`). The runs are cached by their key
(`FwCache`: geometry, mesh, ports, R_t, f_top, f_lo, Debye fit, end criterion, openEMS version, and the mesh preset
and the ring-down stop when not Fine's): a rerun is served from the cache. The cases' verdicts are in
`engine/src/emsolver/pdn/fullwave/fw_cases.json` (package data, shipped in the sidecar), passed or not, per mesh preset
(below); `emsolver.pdn.plane.validated.fullwave_validated(preset)` reads it at run time and fails closed (no record,
an unreadable one, case 6 missing, on every preset, Fine included, or case 6 not passed; case 7 does not gate, spec §8,
R20.15, `fullwave_agreement(preset)` reports it):
while it fails, a full-wave result on that preset that sets the sign-off curve carries an UNVALIDATED note.

Record and reproduce (ruling R19.4). The record is written only by a local run with `EMSOLVER_RECORD_FW_CASES=1`:
every run is made afresh (the cache is not read, so the record's `wall_s` is the real run time and `from_cache`
false; both always describe the original timed run, also in an entry whose 2D side was later re-recorded from the cache; the runs are still put in the cache) and each case's entry is written, passed or not. Every other run
reproduces: it runs the cases (or takes their runs from the cache) and checks each entry against the committed one
within drift tolerances: resonance frequencies 0.1 % relative, their shifts 0.1 % points, |Z| differences 0.05 dB,
plane capacitances 0.1 %, the sign-off's full-wave share 0.02; every other number (cells, steps, dt, band, R_t,
thresholds) to 1e-6 relative, every flag and text (passed, ports, causes) exactly; not checked: `wall_s`,
`from_cache`, and where the worst |Z| difference lies (`at_hz`, `worst`: it can jump between two near-equal maxima).
The tolerances cover openEMS's single-precision stepping and another build of it (CI builds its own with
`tools/openems/build.sh`), and lie far inside the thresholds' margins and far below what a change of the model, the
mesh or the comparison moves (the mesh rule below moved the L's resonance by 2 % points). CI's `openems` job runs on
a push to main, weekly, by hand, and on a pull request that touches `engine/src/emsolver/pdn/fullwave/` or
`validation/test_fullwave_*`; it keeps the run cache between runs, reproduces and checks, and fails if
`fw_cases.json` changed: it never writes the record. The run cache (actions/cache): every job saves it under a key of
its own (the run id and attempt appended), also after a failure, a timeout or a cancellation, so no run is lost; a job
restores the newest cache saved from the same inputs (a hash of the full-wave package, the 2D model files the
full-wave model is built from, `validation/cases.py` and the full-wave validation cases), else the newest of any. A
change to those files does not run the cases afresh: FwCache's own keys (model, mesh, settings, openEMS version)
decide which runs are reused, and only the runs whose key changed are made again.

The comparison (`emsolver.pdn.fullwave.compare.compare`, spec §6.4, §6.6): the terminated responses (Z_in at the
excited port and the voltage at every other port per amp, every other port in R_t) of both sides, over the band
[f_lo, min(f_top, 3 f_max)], 100 points per decade, peaks refined. An empty band (f_lo at or above its top) is not
compared, and the record, the report and the findings say so: it is never a pass. Peaks: local maxima of the load's
|Z_in| with at least 3 dB prominence, paired nearest-first within 15 % (a peak with no partner fails); a pair is
judged when either of its peaks lies in the band (a full-wave peak inside it whose 2D partner lies just past the top
too). |Z| off the peaks, three rules:

1. Alignment (ruling R19.2). The full-wave's frequency axis is aligned on the reference's through the paired peaks
   (f_fw / f_2d interpolated in log f between them, the end ratios held beyond) before |Z| is compared. A resonance
   moved by a few per cent changes |Z| by several dB on its skirts: a Q = 30 resonance moved 2 %, inside the 3 %
   rule, reads 3.9 dB high 5 % from its peak unaligned. That is the shift seen again, not a second disagreement:
   judged by the 2 dB rule too, a shift the 3 % rule passes would fail as a level. So a shift is judged once, by the
   3 % rule, and the 2 dB rule judges the levels between the resonances (plane capacitance, mounting inductance,
   spreading). A shift past 3 % fails on its own, whatever the alignment does to |Z|.
2. Mask: frequencies within 5 % of any peak or dip (3 dB prominence) of either curve are left out: there the level
   is set by loss (the full-wave copper is PEC).
3. Ends: the peaks and dips are searched for, and the mask built, on the data past the band's top where a model has
   it (up to 15 % past): a resonance just past the top masks its skirt inside the band like one inside it (unmasked,
   a Q 20 against Q 200 resonance 1 % past the top read 2.2 dB there). The data starts at f_lo, never below (the
   full-wave is not trusted there, §6.5), and stops at the top where a model does (the full-wave's f_top, the 2D
   sweep's top). Within 15 % of an end where the data stops short, a peak with no partner is not judged (its partner
   may lie past the end) and |Z| is left out (a peak past the end may pair with one inside). So |Z| is judged over
   [1.15 f_lo, hi], at the top only to where the data stops / 1.15 if that is lower: the record's `judged`.

The full check's terminations are exact R_t on V I^-1; the quick check's 2D side is terminated in the loads its run
had, as the probes see them (-U/I at each terminated port: openEMS's lumped 1 Ω reads as 0.89 - 0.10j Ω at 3 GHz on
case 7's pad ports). A disagreement's finding (PDN-FULLWAVE, a WARN) headlines the actual disagreement (§6.6): the
resonance shift or the |Z| difference, whichever is the larger against its limit, at its frequency, and states both.
Its causes are those that apply, in §6.6's order: fringing (Hammerstad's edge extension, as in case 6, the one fringing
model; on the smallest cavity's outer outline) only where it explains the sign, as it lowers the full-wave's
resonances.

The full-wave mesh (`emsolver.pdn.fullwave.mesh`; rulings R19.5, R19.6): every cell at most λ / 20 at f_top in the
highest εr, neighbours within a ratio of 1.5, the metal edges and port and via boundaries on lines, and refined where a
plate's field is singular: two cells of h / 8 on each side of every concave (re-entrant) plate corner, and at least
three cells across a narrow plate feature (two facing plate edges less than 3 h apart: a slot or a neck; one less than 3
min_space wide gets as many cells of at least min_space as fit, so that its edges stay lines), graded back to h by at
most 1.5. A budget bounds the corners' cost: build_mesh builds the plain graded mesh too, and where refining every
corner would add more than 50 % of its cells it refines only the corners within 5 mm of a port's box. It notes in
FwModel.notes what it refined, the cells that added over the plain mesh and, where it applies, the budget and whether
the mesh is over it even so. The study that set it (case 7's boards below, h = 1.81 mm at f_top 4 GHz; peaks of the U1
run's Z_in against the 2D model, `quick`; the slot's full check and its open-port mode, the pole of |Z21|, against the
2D model's 3.000 GHz and the segmentation's 3.008 GHz; study runs on 1 thread, three side by side):

| L (U1 run) | cells | wall (the run) | peaks 2D → full-wave | worst \|Z\| off the peaks |
|---|---|---|---|---|
| λ / 20 (1.5-1.8 mm at the corner; Task 19) | 96 x 75 x 45 = 324,000 | 1089 s (Task 19, 4 cores) | 0.568 → 0.579 GHz (+1.94 %), **2.079 → 2.169 GHz (+4.34 %)**, 2.944 → 3.017 GHz (+2.50 %) | 1.40 dB |
| h / 4 (0.46 mm) within h of the corner | 105 x 83 x 45 = 392,175 | 882 s | +1.97 %, 2.079 → 2.133 GHz (+2.62 %), +2.43 % | 1.14 dB |
| 0.5 mm within 5 mm of the corner | 111 x 89 x 45 = 444,555 | 1004 s | +1.95 %, +2.68 %, +2.47 % | 1.15 dB |
| h / 8 (0.23 mm) within h (Task 19's fix) | 117 x 94 x 45 = 494,910 | 1263 s | +1.97 %, 2.079 → 2.127 GHz (+2.30 %), +2.42 % | 1.10 dB |
| **2 cells of h / 8 on each side of the corner (the rule, R19.6)** | 107 x 85 x 45 = 409,275 | 1117 s (the record: 2234 s / 2 runs, 4 cores) | +1.97 %, 2.079 → 2.127 GHz (+2.31 %), +2.40 % | 1.10 dB |

| slot (full check, 2 runs) | cells | wall per run | peak 2D → full-wave | worst \|Z\| | open-port mode |
|---|---|---|---|---|---|
| λ / 20 (the slot one cell wide; Task 19) | 63 x 70 x 45 = 198,450 | 812 s (Task 19, 4 cores) | 0.638 → 0.642 GHz (+0.71 %) | 1.63 dB | 3.203 GHz (+6.8 %) |
| 3 cells across, h / 4 at its ends | 79 x 77 x 45 = 273,735 | 660 s | +0.93 % | 1.41 dB | 3.136 GHz (+4.5 %) |
| 3 cells across, h / 8 within h of its ends (Task 19's fix) | 101 x 89 x 45 = 404,505 | 1206 s | 0.638 → 0.644 GHz (+0.95 %) | 1.35 dB | 3.117 GHz (+3.9 %) |
| **3 cells across, 2 cells of h / 8 at its ends (the rule, R19.6)** | 81 x 80 x 45 = 291,600 | 926 s (the record: 1852 s / 2, 4 cores) | 0.638 → 0.644 GHz (+0.97 %) | 1.36 dB | 3.119 GHz (+3.9 %) |

The L's resonance at 2.07 GHz is the one its re-entrant corner sets: it moves with the corner's cell (+4.34, +2.62,
+2.30 %; about +1.9 % at zero cell, extrapolated), not with the zone's size (h / 4 within h against 0.5 mm within 5 mm;
h / 8 within h against two cells of h / 8, +2.30 against +2.31 %). The L's other two resonances read +2.0 % and +2.4 %
at every corner cell: what is left after the refinement is common to the three resonances, not the corner's (case 7
below). The slot's open-port mode at 3.0 GHz (at the band's top, where the 1 Ω terminations damp it below the peak
criterion) comes down from +6.8 % to +3.9 % and is not explained further here; the narrowed zone at its ends leaves it
there (3.117 against 3.119 GHz).
openEMS's "thirds rule" (a metal edge a third of a cell inside its last line, two thirds from the next) was measured
on case 6 and not taken: every resonance moved down by 0.4-1.2 %, the first terminated peak from -1.4 % to -1.9 %
against the 2 % limit (P2 excited), the off-peak |Z| from 0.94 to 0.84 dB (P1 excited), at 243,360 cells (+1.3 %).
The corner zone was h wide at first (h / 8 within h of the corner: 16 cells of h / 8 and the grading back, about 25
lines across the whole board per corner and axis); the re-review of Task 19's fix measured what that costs on plates
with many sharp corners, and ruling R19.6 narrowed the zone to the few cells at the corner that set the result. Cells
of the mesh with the rule against without it, from that re-review's probes (a 100 x 80 x 0.2 mm FR-4 pair, one port
at (20, 20) mm, `cell_cap` lifted) and the boards here:

| plate | f_top | plain graded | h / 8 within h (Task 19's fix) | two cells of h / 8, with the budget (now) |
|---|---|---|---|---|
| rectangle; 121 vias with square antipads | 1; 4 GHz | 38,610, 1,243,983; 152,810, 1,076,589 | x 1.00 | x 1.00 (no zones) |
| 32 sharp 5 x 3 mm notches along the edges | 1 GHz | 78,351 | 840,294 (x 10.7) | 266,175 (x 3.40: budget; still over, the notches are narrow features) |
| 32 sharp 5 x 3 mm notches along the edges | 4 GHz | 174,825 | 5,655,413 (x 32.3) | 174,825 (x 1.00: budget, no corner near the port) |
| 16 / 80 / 320 sharp 1.6 x 1.2 mm cutouts | 1 GHz | 84,318 / 154,635 / 471,120 | x 17.6 / 16.4 / 13.8 | x 4.67 / 6.45 / 5.28 (budget; still over) |
| 16 / 80 / 320 sharp 1.6 x 1.2 mm cutouts | 4 GHz | 186,184 / 269,175 / 613,719 | x 6.70 / 13.4 / 38.3 (23.5 M cells) | x 1.57 / 3.54 / 4.34 (budget; still over) |
| 16 / 80 / 320 rounded clearances (no corners) | 1 GHz | 59,202 / 78,507 / 102,960 | x 2.24 / 2.41 / 2.76 | the same (narrow features only) |
| 16 / 80 / 320 rounded clearances (no corners) | 4 GHz | 176,120 / 194,250 / 251,230 | x 1.29 / 1.52 / 1.90 | the same |
| 144 track channels 0.6 x 12 mm (no corners) | 1, 4 GHz | 451,737; 919,450 | x 1.93; x 1.94 | the same |
| 121 jittered vias + 2 / 8 / 32 notches | 4 GHz | 21.2 / 21.5 / 24.5 M | x 1.07 / 1.29 / 1.82 | x 1.01 / 1.06 / 1.25 |
| 441 jittered vias + 2 / 8 / 32 notches | 4 GHz | 68.1 / 69.3 / 73.7 M | x 1.04 / 1.09 / 1.23 | x 1.00 / 1.00 / 1.07 |
| 121 / 441 jittered vias + 2-32 notches | 1 GHz | 28.5-74.5 M | x 0.99-1.08 | x 0.99-1.05 |
| demo board, rail 0 (quick check) | 1 GHz | 4,848,144 | 5,076,752 (x 1.05) | 4,778,067 (x 0.99) |
| case 7 L | 4 GHz | 324,000 | 494,910 (x 1.53) | 409,275 (x 1.26) |
| case 7 slot | 4 GHz | 198,450 | 404,505 (x 2.04) | 291,600 (x 1.47) |

The budget applies to the corners only. Where narrow features are what costs (small sharp cutouts, rounded
clearances, track channels: each hole and each neck between two holes less than 3 h across is one), the mesh stays
over it, and the note says so. On the demo board (rail 0, eight ports, f_top 1 GHz, h = 7.3 mm: two concave corners
and one 20 mm gap less than 3 h wide) the rule now takes the mesh from 336 x 307 x 47 = 4,848,144 to 329 x 309 x 47 =
4,778,067 cells (−1.4 %: the zones' fixed lines change how the grading fills the cells around them; with the zone h
wide it was 344 x 314 x 47 = 5,076,752, +4.7 %); dt is set by the via lines (20 µm) and does not change.

Case 6: two 20 x 20 mm PEC plates, 0.2 mm FR-4 (εr 4.3, tan δ 0.02) between them, air around; ports P1 (5, 6) mm and
P2 (14, 13) mm, vertical lumped 1 mm squares across the cavity with 5 mesh cells across each; R_t 1 Ω; f_top 5 GHz,
f_lo 300 MHz, f_max 1.5 GHz: the band 0.3-4.5 GHz, 10 % below f_top, where the mesh (λ / 20 at f_top) and the pulse
are at their limits, and the (1, 1) mode at 5.1 GHz is past it. The runs stop at f_top, short of 15 % past the band's
top, so |Z| is judged over 345 MHz - 4.35 GHz (rule 3; the record's `judged`). Both ports excited, each compared. The
plates are a rectangle: the mesh rule above adds nothing (the mesh is Task 19's, and so are the runs' cache keys).
The analytic reference has no fringing field; the full-wave's plane capacitance (Z21 at 300 MHz) is 78.31 pF
against the analytic 76.93 pF (+1.8 %). The verdict is against the analytic cavity on the effective dimensions of
Hammerstad's edge extension (E. O. Hammerstad, "Equations for microstrip circuit design", Proc. 5th European
Microwave Conf., 1975; C. A. Balanis, "Antenna Theory", 3rd ed., eqs. 14-1, 14-2), h = d, W = 20 mm: 0.0935 mm per
edge, the plates 20.19 mm, 78.37 pF (the full-wave's to 0.08 %). Thresholds unchanged. The reference
(segmentation.py's RectModel: the two-port, the (0, 0) term, the Debye ε(f)) is pinned against cavity.py's z_cavity
in a fast test (`test_case6_reference_against_cavity_py`, not `openems`): each port's self-Z at constant εr, 400
points over 0.3-4.5 GHz, 0.04 % up to 3 GHz and 0.39 % up to 4.5 GHz (limits 0.05 %, 0.6 %).

| Case 6 | peaks P1 excited (analytic → full-wave) | peaks P2 excited | worst \|Z\| off the peaks | verdict |
|---|---|---|---|---|
| effective dimensions (the record) | 1.447 → 1.433 GHz (−0.93 %), 4.048 → 4.077 GHz (+0.71 %) | 1.391 → 1.373 GHz (−1.26 %), 4.219 → 4.257 GHz (+0.91 %) | 0.86 dB at 3.80 GHz (V at P2, P1 excited) | pass |
| raw dimensions | 1.464 → 1.433 GHz (−2.12 %), 4.098 → 4.077 GHz (−0.51 %) | 1.406 → 1.373 GHz (−2.33 %), 4.271 → 4.257 GHz (−0.31 %) | 1.03 dB at 3.89 GHz | fail (fringing) |

Mesh 80 x 77 x 39 = 240,240 cells; dt 0.1028 ps; 162,060 steps per run (f_lo = 5 / t_end = 300 MHz, the runs end on
their bound, rung down); recorded afresh: 2 runs in 1403 s wall on 4 cores (openEMS 0.37.0, 55 MC/s).

Case 7 (test_fullwave_vs_2d.py): plane_pair_board's 4-layer stack (GND In1 / 0.2 mm FR-4, εr 4.3, tan δ 0.02 /
VDD In2), two two-pad 0402 parts with a through via in each pad: U1 (the sign-off load) and C1 (a 100 nF decap), one
on each arm of a 30 x 30 mm L less a 15 x 15 mm corner (U1 (25, 7), C1 (7, 25) mm), and either side of a 10 x 1 mm
slot through both plates in a 30 x 20 mm plane (U1 (15, 5), C1 (15, 15) mm). The production path end to end: the 2D
run (swept to 4 GHz, past the band's top by 15 %), build_fw_model's pad ports, build_mesh at f_top 4 GHz (with the
refinement above: the L's re-entrant corner, the slot's four ends and its width), R_t default_r_t (1 Ω), both ports
excited, run_pdn_plane(fullwave=...). §6.6's thresholds (3 %, 2 dB) over 0.3-3 GHz (f_lo 300 MHz, 3 f_max with f_max
1 GHz), |Z| judged over 345 MHz - 3 GHz.

| Case 7 | peaks of Z_in at U1, C1 in 1 Ω (2D → full-wave) | worst \|Z\| off the peaks | verdict | quick check (U1 run alone) |
|---|---|---|---|---|
| L | 0.562 → 0.572 GHz (+1.87 %), 2.073 → 2.120 GHz (+2.27 %), 2.940 → 3.011 GHz (+2.40 %) | 1.09 dB at 595 MHz (Z_in) | pass | +1.97 %, +2.31 %, +2.40 %; 1.10 dB |
| slot | 0.638 → 0.644 GHz (+0.97 %) | 1.36 dB at 595 MHz (Z_in) | pass | +1.09 %; 1.38 dB |

| Case 7 | mesh | dt | steps per run | f_lo | wall, 2 runs (4 cores), recorded afresh | rung down |
|---|---|---|---|---|---|---|
| L | 107 x 85 x 45 = 409,275 cells | 0.0840 ps | 198,338 | 300 MHz | 2234 s | yes (76.0, 76.1 dB) |
| slot | 81 x 80 x 45 = 291,600 cells | 0.0948 ps | 175,819 | 300 MHz | 1852 s | yes (80.5, 80.5 dB) |

The sign-off curve (the worse of the two from f_lo up) takes the full-wave's |Z_in| over 43 % (L) and
26 % (slot) of the sweep's frequencies above f_lo.

With the mesh rule both shapes passed, and so did fullwave_validated() (at the time it needed 6, 7_lshape and 7_slot; since R20.15 case 6 alone). With
the corner zone h wide (Task 19's fix, 70ea50a: 494,910 and 404,505 cells, 2677 s and 2734 s) they read the same within
0.03 % points and 0.005 dB: L +1.86, +2.26, +2.42 %, 1.09 dB; slot +0.95 %, 1.35 dB. Before it (Task 19's record at
f98c019: λ / 20 cells of 1.5-1.8 mm at the corner, the slot one cell wide, 324,000 and 198,450 cells, 2179 s and 1624 s)
the L failed on its resonance at 2.07 GHz, 2.073 → 2.163 GHz (+4.32 %), and the slot passed at +0.71 %, 1.63 dB.

What is left is a shift of about +2 % on the L's three resonances and +1 % on the slot's, inside §6.6's 3 % but not
explained here. With the ports open (the poles of |Z21|) the L's modes sit at 1.889 and 2.938 GHz full-wave against
the 2D model's 1.853 and 2.871 GHz (+1.96 %, +2.32 %; +4.66 %, +2.52 % before the rule); the analytic segmentation
reference (segmentation.py, the same L and ports, constant εr) has 1.863 and 2.880 GHz, within 0.5 % of the 2D model.
The slot's open-port mode is at 3.119 GHz full-wave (+3.9 %; +6.8 % before) against 3.000 (2D) and 3.008 GHz
(segmentation); with the 1 Ω terminations it is damped below the peak criterion, at the band's top, and is not
judged. Below the modes (300 MHz) the full-wave's plane capacitance (Z21) is 5.9 % (L) and 7.3 % (slot) above the 2D
model's (7.0 % and 8.6 % before; Hammerstad's fringing 1.7 % and 1.6 %, the Debye fit's εr' 1.7 % above 4.3 there)
and its port loop inductance (Z11 - Z21) 9.2-9.5 % (L) and 10.7 % (slot) below (11 % and 12 % before). Both still
move with the mesh, so the full-wave mesh is not converged on these boards at λ / 20 outside the zones; the other
suspects are the 2D ports' mounting closed forms against the full-wave's pad and via ports, and the full-wave's PEC
copper (no internal inductance).

### Mesh presets and run-time controls (spec §6.7, Task 20a)

A check runs on one of three mesh presets (`emsolver.pdn.fullwave.presets`), each validated on its own: cases 6 and 7
run once per preset with the same thresholds (both tests are parametrized by preset; `EMSOLVER_FW_PRESETS`, a comma
list, narrows a run). Fine is Task 19's rule as built (its models, meshes, run-cache keys and record unchanged, its
runs to their bound); Standard and Fast are coarser and their runs end on the ring-down stop below. The record keeps
Fine's entries under `cases` and the others' under `presets.<name>.cases`; `fullwave_validated(preset)` reads its
preset's and fails closed per preset (no entry, case 6 missing or failed; case 7 does not gate): a full-wave result
on a preset that fails carries an UNVALIDATED note. CI's `openems` job reproduces every preset on every run (Fast and
Standard take 24 min from scratch on 4 cores here, the runs below).

| Preset | xy lines merged at | cells across each dielectric | copper | concave corners, narrow features | port faces, strap clearances | via and antipad faces | escape edges |
|---|---|---|---|---|---|---|---|
| fine | 20 µm | 3 | solid layers | all refined (within the budget) | merged like any line | merged like any line | kept as lines |
| standard | 75 µm | 2 | zero-thickness sheets | all refined (within the budget) | kept as lines | kept, thinned to 75 µm | kept as lines |
| fast | 100 µm | 1 | zero-thickness sheets | all refined (within the budget) | kept as lines | kept, thinned to 100 µm | kept as lines |

The sheets (`geometry._sheets`): an inner copper layer's thickness, and an outer one's that bounds a cavity, is taken
out of the stack, so every dielectric keeps its thickness; a copper layer inside a plane pair is filled with the
pair's own dielectric instead (`geometry._fill_pairs`, every preset: the 2D cavity's series-average eps_r and
thickness-weighted tan_d), so every pair keeps the 2D model's d (taken out, a 6-layer board's 235 µm pair became
200 µm, C +17.5 %; on Fine the layer's gap was filled with the mean of its neighbours, not the pair's dielectric;
cases 6 and 7 have no such layer, and their models and keys are unchanged), and the filled layer's sheet goes on the
face that bounds a cavity, or the layer stays solid when both faces do (a doubled plane, VDD on In2 and In3 between
GND on In1 and In4: its sheet at the bottom face, the In1/In2 cavity read 135 µm instead of 100 µm, C −26 %; the
same cells and time step either way); an outer layer over no cavity
(the pads over the outer dielectric) keeps its height, its sheet at its outer face and its thickness added to the
dielectric next to it, so the pads' loops to the nearest plane keep theirs. Taking every layer out instead shortened
case 7's pad-to-plane height from 135 to 100 µm and read the L's first resonance +5.36 % (failed). The time step is
then set by the dielectrics' cells, not by 17-35 µm copper. Refining only the corners and narrow features within 5 mm
of a port on Fast (§6.7's first sketch of it) read the L's resonance at 2.07 GHz +3.34 % (the corner 12.8 mm from
either port, unrefined; failed) against +1.78 % refined, and saved 1.0 % of the demo board's cells (715,008 against
722,432), so Fast refines them all (ruling R20.1; that rule is removed). Standard and Fast keep some lines exactly
(`mesh._pinned`): the port boxes' faces, so that a 0.18 mm 0201 pad gap is not merged away, and, where a reference
post passes through a stacked rail strap, the strap's edges and the post's (100 µm apart: merged into one line at
Fast's min_space, the strap touched the post and shorted the demo's U1 port, its Z_in 20 dB below the 2D model's).
They also keep both faces of every via's prism and of its antipad, thinned so that no two kept lines are closer than
min_space (the time step is not cut) and every face left out is within min_space of a kept line: merged, the faces
of an irregular two-net via field folded a via onto its antipad's edge, and the short check refused 8 of 8 random
fields of 60 vias (0.7 mm apart) on Fast and Standard, 4 of 8 fields of 15 on Fast; with the faces kept, none of
40 fields from 15 to 60 vias is refused on any preset. The kept faces cost cells, and more on dense fields than on
sparse ones (per field, against the mesh before, where it built): 4-7 % on Standard on 15-via fields of 0.2 mm
drill; on Task 20a re-review 2's denser fields, Standard +9 to +43 % (mean +24 %) with the demo's 0.3 mm drill, 30
vias 1.0 mm apart, +16 to +33 % with 40 vias 0.8 mm apart, and +11 to +75 % with 30 vias of 0.2 mm drill round the
ports; adjacent pairs of min-size cells about double on Standard (6.5 to 13 per mesh), which may shorten openEMS's
time step (not measured). Fast refused 7 or 8 of 8 of those fields before and now builds them at 0.50-0.56 M cells.
On the demo the faces cost nothing measurable (Fast 717,408 cells against 722,432, the time step 0.3 % longer).
Every preset keeps lines at both long edges of every axis-parallel escape track, 1 µm inside them (or as near them
inside the track as the kept lines allow): an escape narrower than the via prism at its end had one line across it,
and openEMS drew it as a thin wire (the demo's 0201 C30 read +14 / +20 % on Fine / Fast against FastHenry, +6 / +1 %
with lines 1 µm inside its edges; Task 20a's FastHenry arbitration). Inside the edges, a 0.2 mm escape on Fast is
one cell under 2 min_space, which the grading leaves whole; on the edges it was split into two 100 µm cells, and the
cells graded back from them cost the demo's Fast mesh 8 %. Every mesh is then checked snapped to its lines
(`mesh.check_shorts`): a contact between the rail and reference conductors that the merge made (edges up to two or
three min_space apart can end up on one line) is refused with the places named and "pick a finer preset", before any
run.

| Case 6 (analytic → full-wave) | P1 excited | P2 excited | worst \|Z\| off the peaks | verdict |
|---|---|---|---|---|
| fine (the record above) | −0.93 %, +0.71 % | −1.26 %, +0.91 % | 0.86 dB | pass |
| standard | −0.65 %, +0.83 % | −1.23 %, +1.06 % | 0.76 dB at 3.80 GHz | pass |
| fast | −0.64 %, +0.83 % | −1.25 %, +1.05 % | 0.76 dB at 3.80 GHz | pass |

| Case 7 (2D → full-wave) | L peaks | L worst \|Z\| | slot peak | slot worst \|Z\| | verdict | quick check (U1 alone): L; slot |
|---|---|---|---|---|---|---|
| fine (the record above) | +1.87 %, +2.27 %, +2.40 % | 1.09 dB | +0.97 % | 1.36 dB | pass | +1.97, +2.31, +2.40 %, 1.10 dB; +1.09 %, 1.38 dB |
| standard | +1.92 %, +1.71 %, +2.10 % | 1.07 dB at 2.51 GHz | −0.08 % | 1.22 dB at 682 MHz | pass | +2.01, +1.72, +2.12 %, 1.08 dB; −0.15 %, 1.24 dB |
| fast | +2.67 %, +1.75 %, +2.05 % | 1.46 dB at 2.51 GHz | +1.21 % | 1.56 dB at 595 MHz | pass | +2.63, +1.80, +2.04 %, 1.47 dB; +1.39 %, 1.57 dB |

| Runs (2 per case, 4 cores, recorded afresh) | case 6 | L | slot |
|---|---|---|---|
| fine (to the bound) | 240,240 cells, dt 0.1028 ps, 162,060 steps, 1403 s | 409,275, 0.0840 ps, 198,338, 2234 s | 291,600, 0.0948 ps, 175,819, 1852 s |
| standard (ring-down) | 289,520, 0.2640 ps, 9,118, 77 s | 259,182, 0.1693 ps, 63,112, 512 s | 293,301, 0.1498 ps, 52,208, 480 s |
| fast (ring-down) | 147,840, 0.3834 ps, 6,305, 40 s | 121,836, 0.2923 ps, 34,768, 210 s | 66,976, 0.3178 ps, 23,716, 134 s |

On case 6 the coarser presets' runs stop at 2.41-2.42 ns, so their band starts at f_lo = 1 / t_end = 414-416 MHz
(the ring-down rule below), not 300 MHz; on case 7 the runs (7.5-10.7 ns) reach the case's 300 MHz floor (the Debye
fit's band). Standard has more cells than Fine on case 6 (47 z lines against 39: mesh._graded grades the air above
and below its 100 µm cells in alternating 548 and 743 µm steps where Fine's reach the cap); its runs still take 18
times less wall time: 2.4 ns simulated (the ring-down) instead of 16.7 ns (the bound) at a 2.6 times longer step.
Case 7's Standard and Fast entries were recorded again when the via and antipad faces became kept lines (Task 20a
fix round 2: the four ports' vias are through vias; L 126,984 → 121,836 cells on Fast, 269,280 → 259,182 on
Standard, slot 69,888 → 66,976 on Fast, the same cells on Standard with lines moved, the same time steps; peaks
within 0.08 points and |Z| within 0.04 dB of the entries before). Case 6 (no vias) and Fine are unchanged.

**Case 7 since R20.5 (Task 20c): fails, not re-recorded.** The record above is of the 2D model before ruling R20.5.
R20.5 takes the doubled surface loop off the two-pad ports (case 5 above), and case 7's U1 and C1 are two-pad parts.
The full-wave runs are unchanged: every case 7 run is served from the cache under its old key, so the model, mesh and
settings are the same. The 2D side moves, and `-m openems` now fails case 7 on every preset. It fails both
check_reproduced and the §6.6 verdict:

| Case 7 since R20.5 (2D → full-wave) | L peaks | L worst \|Z\| | slot peak | slot worst \|Z\| |
|---|---|---|---|---|
| fine | 0.608 → 0.572 GHz (−5.81 %), −0.06 %, +1.53 % | 2.52 dB at 2.62 GHz | 0.695 → 0.644 GHz (−7.37 %) | 2.18 dB at 2.81 GHz |
| standard | −5.76 %, −0.60 %, +1.24 % | 2.53 dB at 2.62 GHz | −8.34 % | 2.67 dB at 2.94 GHz |
| fast | −5.07 %, −0.56 %, +1.18 % | 2.19 dB at 2.62 GHz | −7.15 % | 2.59 dB at 2.51 GHz |

The first peak is now 5-8 % above the full-wave's. The higher peaks agree better than before. FastHenry on case 7's
own footprint, physical copper (0.5 mm pads at ±0.5 mm, 0.2 mm drill, 0.4 mm via pad, depth 0.1 mm, cavity 0.2 mm;
a one-off check in Task 20c's report, not a gate):

| case 7's 0402 | FastHenry | 2D before R20.5 | 2D since |
|---|---|---|---|
| near closure (the mounting L) | 168.3 pH | 247.8 (+47.2 %) | 164.6 (−2.2 %) |
| tied closure (through the 0.2 mm cavity) | 375.4 pH | 428.8 (+14.2 %) | 345.6 (−7.9 %) |
| cavity part (tied − near) | 207.0 pH | 181.0 (−12.6 %) | 181.0 (−12.6 %) |

- The branch is now right.
- The rest of the gap has two parts:
  - The plane model's cavity part reads 26 pH low per part. This is the 2D under-read that the FastHenry
    arbitration found (16-40 pH, open item 2 there).
  - The full-wave reads above FastHenry on via-in-pad parts: 141-150 pH against 132 on Task 11's via_in_pad.
- Before R20.5 the doubled surface loop (+79 pH per part) hid both, and case 7 passed by compensation.

Re-recording would take fresh runs of about 1.5 h on 4 cores, and it would write failed verdicts. fullwave_validated()
would then fail closed on every preset. The committed record still reads "passed". Whether to re-record, or to fix the
cavity part first, is left to a ruling.

**Case 7 since Task 20d (rulings R20.10, R20.11): the L passes only with the fitted via-in-pad term, the slot still
fails; not re-recorded.** Task 20d adds the strip over the near plate's antipad to the two-pad ports and grows each
cavity by Hammerstad's edge extension (0.093 mm a side on case 7's 0.2 mm cavity). Case 7's parts have their vias in
their pads, so what their ports gain is the via-in-pad term, which is empirical (fitted on FastHenry; "The via-in-pad
term" above): case 7's 0402 tied 345.6 → 373.0 pH against FastHenry's 375.4 and openEMS's 373.9 on Fine. The L's pass
is conditional on that term: without it (the escape term and the fringing only) the L fails on every preset. The
full-wave records and XML are unchanged: every run is served from the cache under its old key (the comparison script
asserts the hit), and the 12 openEMS inputs (both shapes, every preset, each port excited) hash the same before and
after (sha256 44d45739…). 2D → full-wave, from the cached records (Task 20d's first form, in its report, read the L
−2.89 / −2.84 / −2.13 %, the slot −4.06 / −5.05 / −3.82 %):

| Case 7 since Task 20d | L peaks | L worst \|Z\| | L | slot peak | slot worst \|Z\| | slot |
|---|---|---|---|---|---|---|
| fine | 0.587 → 0.572 GHz (−2.47 %), +0.96 %, +2.65 % | 1.39 dB at 2.56 GHz | pass | 0.668 → 0.644 GHz (−3.60 %) | 0.93 dB at 2.62 GHz | fail |
| standard | −2.42 %, +0.41 %, +2.36 % (worst −2.42 %) | 1.36 dB at 2.56 GHz | pass | −4.61 % | 1.41 dB at 2.94 GHz | fail |
| fast | −1.71 %, +0.45 %, +2.30 % (worst +2.30 %) | 1.04 dB at 2.56 GHz | pass | −3.37 % | 1.43 dB at 2.51 GHz | fail |
| fine, without the via-in-pad term | 0.603 → 0.572 GHz (−5.12 %), +0.12 %, +2.33 % | 2.86 dB at 2.56 GHz | fail | −6.47 % | 1.58 dB at 2.75 GHz | fail |
| standard, without | −5.07 %, −0.43 %, +2.04 % | 2.82 dB at 2.56 GHz | fail | −7.44 % | 2.00 dB at 2.94 GHz | fail |
| fast, without | −4.37 %, −0.39 %, +1.98 % | 2.50 dB at 2.56 GHz | fail | −6.24 % | 2.04 dB at 2.51 GHz | fail |

With the term the 2D U1↔C1 loop reads 1127.4 pH on the L (full-wave 1132.6, Fine) and 869.8 pH on the slot (886.8);
without it 1072.7 and 815.1.

What is left is the plane capacitance and the slot's loop. From Z at low frequency (fine), the full-wave's plane
capacitance is above the 2D model's by 4.4 % on the L (136.1 against 130.4 pF) and 5.5 % on the slot (120.8 against
114.6 pF), with the 2D plane already grown by Δ. About 1.4 points of it is the Debye fit's εr′ above the 2D model's
constant εr at these frequencies (§6.6's dispersion cause); the rest is fringing beyond Hammerstad's extension on a
small plane with a slot. The slot's port loop also reads 2 % low (869.8 against 886.8 pH; Task 20d's first form 861.1;
its mutual term −33.8 against −41.7 pH). Together they put the slot's first peak 3-5 % high. Because the slot still
fails, fw_cases.json was not re-recorded (EMSOLVER_RECORD_FW_CASES unset): the committed record still reads "passed",
and `-m openems` fails all six case 7 tests. The L's fail check_reproduced only (their verdict passes, but the 2D side's peaks and
\|Z\| no longer match the record's); the slot's fail check_reproduced on their verdict too.

The ring-down stop (`runner.run_excitation`, `post.ringdown_at`): while openEMS runs, the runner reads the probe files
every 2 s; once every port's voltage is 50 dB below the voltages' peak over the last 10 % of the time elapsed, and the
currents the same, it creates openEMS's `ABORT` file in the run's directory. openEMS ends gracefully: measured on case
6, 0.37 s after the file appeared, exit code 0, every probe file whole (each line complete, the last one the step it
printed), the same samples as a run bounded at that step (difference 0). The record is cut where the stop first held,
so it is the same on any machine. Its f_lo (`post.f_lo_rule`): 1 / t_end for a rung-down record, 5 / t_end for one
run to its bound or stopped by its time limit, never below the Debye fit's band. The evidence (case 6 on Fine, the
fit from 30 MHz, both excitations run to 41.93 ns and stopped by hand; the stop holds at 2.40 ns): Z = V I^-1 from the
record cut at t against the whole record, the largest |ΔZ_ij| over the largest |Z_ij| per frequency, %:

| cut at | u, i below their peak (last 10 %) | 30 MHz | 100 MHz | 300 MHz | 500 MHz | 1 GHz | 3 GHz | 4 GHz | at 1 / t | at 5 / t |
|---|---|---|---|---|---|---|---|---|---|---|
| 1.6 ns (time limit) | 34, 29 dB | 80.4 | 37.6 | 13.7 | 7.96 | 2.10 | 0.90 | 7.81 | 5.75 (625 MHz) | 1.22 (3.13 GHz) |
| 1.8 ns (time limit) | 42, 38 dB | 62.0 | 22.1 | 6.00 | 2.82 | 0.79 | 0.53 | 4.75 | 2.39 (556 MHz) | 0.35 (2.78 GHz) |
| 2.0 ns (time limit) | 47, 42 dB | 11.8 | 3.97 | 1.36 | 0.72 | 0.21 | 0.34 | 2.86 | 0.72 (500 MHz) | 0.18 (2.50 GHz) |
| 2.2 ns (time limit) | 53, 49 dB | 19.1 | 5.31 | 1.45 | 0.71 | 0.20 | 0.23 | 1.78 | 0.82 (455 MHz) | 0.10 (2.27 GHz) |
| 2.4 ns (the stop holds) | 56, 52 dB | 1.61 | 0.79 | 0.31 | 0.16 | 0.05 | 0.16 | 1.11 | 0.21 (417 MHz) | 0.05 (2.08 GHz) |
| 2.6 ns | 59, 55 dB | 2.90 | 1.18 | 0.42 | 0.22 | 0.06 | 0.11 | 0.70 | 0.32 (385 MHz) | 0.04 |
| 3.0 ns | 64, 60 dB | 4.80 | 1.14 | 0.29 | 0.14 | 0.04 | 0.03 | 0.21 | 0.25 (333 MHz) | 0.01 |
| 4.0 ns | 73, 70 dB | 1.05 | 0.46 | 0.16 | 0.08 | 0.02 | 0.00 | 0.03 | 0.20 (250 MHz) | 0.01 |
| 6.0 ns | 79, 78 dB | 1.76 | 0.41 | 0.11 | 0.05 | 0.01 | 0.00 | 0.01 | 0.23 (167 MHz) | 0.02 |
| 10 ns | 89, 88 dB | 0.26 | 0.04 | 0.01 | 0.00 | 0.00 | 0.00 | 0.00 | 0.04 (100 MHz) | 0.00 |
| 30 ns | 139, 137 dB | 0.06 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.05 (33 MHz) | 0.00 |

A rung-down record is within 0.35 % at 1 / t_end for every cut where the stop holds (2.4-30 ns; 0.67 % at
0.5 / t_end), so its f_lo is 1 / t_end: 5 / t_end would give up a factor 5 of band for 0.05 %. A record cut by the
time limit before its ring-down is off by 0.7-5.8 % at 1 / t_end, and by 1.8-7.8 % near the 4 GHz resonances
whatever its f_lo: its f_lo stays 5 / t_end (within 1.2 % there, 0.35 % from 1.8 ns on), and its result says that
its peaks may be under-resolved.

The time limit (`runner.run_excitations`, `TIME_LIMIT_S` 45 min unless the caller gives another; the validation
cases pass none, their records are of the mesh) is a hard bound on the whole check (ruling R20.2): each run's share
is the time left over the runs left, and its deadline is its share less its tail (`runner.tail_s()`, 37 s: 30 s for
openEMS to stop on its `ABORT` file before it is killed, 2 s for the kill, 5 s to read, cut and cache the record), so
a check whose every run is stopped (ended "time_cap", the f_lo above) still returns within its limit; a run whose
share cannot hold its set-up and tail is not started, and the check stops with an error naming the limit.
`runner.estimate_check` is the one estimate (the RPC's `pdn.fullwave.estimate`), given per preset before the check
runs: cells, openEMS's time step, steps to the ring-down the 2D model predicts (`predict_ringdown`: the check's pulse
through R_t into the 2D model's Z at the ports, with the full-wave ports' strap loop `FwModel.strap_l` added, every
port's voltage and current by inverse FFT, the runner's windowed stop), runs, cached runs, wall time at the
speed openEMS reaches on the run's own XML (`probe_run`; set-ups included), whether it fits the limit and the f_lo it reaches within it. It fits when each
run, `FIT_MARGIN` (1.25) times its estimate, fits its share less its tail, counted from the check's start (time spent
on the 2D run and the models counts); a run that would fit only without the margin keeps its f_lo, one that would not
gets the time-capped f_lo of the steps its share holds. The estimate's clock starts before its own speed probe
and openEMS set-up when the caller gives no start, and a run's set-up for openEMS's time step runs inside the run's
deadline (killed there). `default_preset` gives (preset, why): the finest validated preset that fits; when none
fits, none is preselected (None, and the why gives each validated preset's estimate in minutes, over the limit with
the margin; spec §6.7 as amended under R20.7); a preset whose model or mesh was refused ("pick a finer preset") is
given with its reason instead of an estimate and is never the default; with none left, none and every preset's
reason, each labelled with its preset.

The demo board's quick check (examples/demo, its first rail, U1 excited, the 2D model's eight ports in R_t
0.218 Ω, f_top 1 GHz, the Debye fit from 10 MHz; 4 cores; `run_excitations` from the start, to the ring-down stop).
Fast as of Task 20a fix round 2 (via faces, escape lines, the strap loop of the FastHenry arbitration), and the runs
before it:

| | Fast (fix round 2) | Fast (Task 20a) | Standard (Task 20a fix round 1) |
|---|---|---|---|
| cells, dt | 712,896, 0.1224 ps | 722,432, 0.1284 ps | 1,404,000, 0.1071 ps (now 1,464,192, 0.1054 ps) |
| the stop, steps, f_lo | 23.99 ns, 196,032, 42 MHz | 23.49 ns, 182,924, 43 MHz | 23.62 ns, 220,562, 42 MHz |
| run, set-up included | 29.1 min from the start (80 MC/s; the 45-min limit on); R20.8: 25.3 min (26.3 from the start; 92 MC/s) | 23.7 min (24.0 from the start; 93 MC/s) | 49.7 min (no limit; other jobs shared the machine for minutes) |
| `estimate_check` | stop 23.67 ns, 193,386 steps, 38.6 min at a calibrated 59.7 MC/s (48.3 with the margin: over); R20.8: 24.3 min at 94.9 MC/s (30.4 with the margin: fits) | stop 24.0 ns, 186,895 steps, 33.2 min at 67.9 MC/s (41.5 with the margin: fits) | 224,111 steps, 69.1 min (over; R20.8: 224,510 steps, 66.6 min at 82.5 MC/s) |
| compare, 42-300 MHz | 4.25 dB at 294 MHz (fail) | 2.25 dB at 294 MHz (fail) | 2.04 dB at 294 MHz (fail) |
| first / second resonance, band to 1 GHz | 452.0 → 490.0 MHz (+8.41 %) / +1.58 % | 444.8 → 469.5 MHz (+5.55 %) / +2.47 % | 445.0 → 468.5 MHz (+5.27 %) / +2.01 % |

The calibration (Task 20a follow-up R20.8). Up to fix round 2 calibrate() timed a block whose Debye share was one
layer on its bottom wall, once, by openEMS's end-of-run speed; on the demo's Fast block it read 59.7-70.5 MC/s against
95-97 for the run's own XML, so the estimate was 1.3-1.4x long (38.6 min for a 29.1 min run; fix round 2 concern 1). Since CI fix 3 there is no
block: `probe_run` times openEMS on the run's own XML (the block read 0.82-1.43x the run locally and 1.35x on
GitHub's CPU; runner.py module docstring, Speed).
It was not a start-up in the timing (the slope between two step counts read the same, 65-70 MC/s), but where the
Debye nodes are: openEMS's Debye update runs on one thread, and in the run the cavity's dielectric lies between its
plates. The block now holds each Debye slab of the run (its z lines) between PEC sheets, at the run's exact share
of Debye nodes, off the MUR walls, and its speed is the median of at least three slopes between 100 and 500 steps,
cached only when three agree within 10 %. Against the demo's run XMLs timed the same way in one session: Fast 97.2
and 98.1 MC/s against 97.3 (1.00x), Standard 87.9 and 85.5 against 100.8 (0.86x: the block scaled down to 600k
cells; at the run's size it reads 102-103), Fine 71.7 and 70.8 against 57.0 (1.25x: Fine's run is slower than the
block at any size, unexplained; so Fine's estimate is about 20 % short). The Fast quick check, run again with the
estimate of the same session: estimated 24.3 min (94.9 MC/s, 193,386 steps), run 25.3 min (92.2 MC/s, 196,032 steps,
the same stop and comparison as fix round 2's run), 4 % over the estimate. At that calibration Task 20a's mesh would
be estimated at 23.8 min (its run 23.7); fix round 2's run, 29.1 min at 80 MC/s on another day, is 1.2x it: the
machine's own speed moves that much between sessions, which `FIT_MARGIN` (1.25, kept) covers on Fast. The work
(cells x steps) is 2.1 % over Task 20a's (cells −1.3 %, dt −4.7 %: two 100 µm cells in a row beside U1's post,
where its GND escape now has its two lines; predicted stop −1.4 %).

Task 20a's runs: the estimate's steps were within 2.2 % of the runs'; its calibrated speed (68 and 76 MC/s) was
1.37x below the runs' (93 and 104 MC/s), the whole of its excess. Fine is estimated at 8.0 h (R20.8; 8.8 h at fix
round 2, and with Fine's calibration 1.25x fast probably about 10 h), a full check (8 runs) at 4.7 h on Fast (fix
round 2's estimate).
Against the 2D model the quick check fails on |Z| at the band's top (the voltage at U3 per amp into U1): with the band
widened compare() reports why, the first resonance (the decap ports' loops against the plane capacitance) 5.3-5.6 %
higher in the full-wave, which the 2.25 dB is the skirt of; the second agrees within 2.5 %. It is not the mesh:
Standard moves it by 0.3 points. It is the decap ports' mounting: on the board cut to a window of 4.5-8 mm round
one part (the part the only port, both models), the full-wave reads the 0603 decap C10 (1 mm escapes) at 463 pH on Fast
and 456 pH on Fine against the 2D model's 626 pH (+37 %), the 0201 C30 (0.6 mm escapes) at 419 / 413 pH
against 561 pH (+36 %), and the regulator U3 (via-in-pad, stacked straps, no body strip) at 199 / 191 pH against
211 pH (+6 / +11 %). With about that much (each decap port's body strip term, 156 and 123 pH) taken off the 2D decap
ports, the demo passes on both presets (1.15 and 1.11 dB, resonances within 2.8 %). The 2D model's decap port L reads
+4.7 ... +15 % above FastHenry (case 5, above), and on case 7's via-in-pad parts the first resonance agrees within
2 %, so the excess on these escaped footprints over a 100 µm surface dielectric is larger than the bias measured so far;
which term carries it (escapes, pad runs, body) is open.

Task 20a's FastHenry arbitration settled part of it on the full-wave side: escapes narrower than the via prism were
thin wires on the full-wave mesh (C30 +14 / +20 % on Fine / Fast against FastHenry), and the straps' residual loop
was overstated (U3 83.8 pH against the 41.9 pH the straps add). With both fixed (fix round 2), the windows' near
closure on the production meshes reads C30 288.1 pH on Fast and 297.3 pH on Fine (FastHenry 293.8: −1.9 / +1.2 %;
352.4 / 336.3 before), C10 404.5 pH on Fast (401.0: +0.9 %; 407.0 before) and Task 11's short_escape 471.4 pH on
Fast (446.9: +5.5 %; 629.9 before); the 2D model's ports read 520.7, 583.7 and 599.5 pH there. U1's strap loop,
measured the same way (Task 20a follow-up R20.8: U1's window, FastHenry with ideal pad ties 168.2 pH), is 37.4 pH on
Fine (205.6 pH with its straps; 38.9 on a denser mesh) against the rule's 34.5 (`FwModel.strap_l`: 2g x the post's
edge gap over the footprint's narrower side; the post's own side would give 229 pH); U3's 41.5 against 41.9. Fast
reads 55.2 and 51.8 pH: its coarse cells round the straps add about 50 %, and the rule stays Fine's. So the full-wave's
decap loops moved away from the 2D model's, and the demo's quick check now fails by 4.25 dB at 294 MHz (2.25
before), its first resonance +8.4 % (+5.6 %): the excess is the 2D model's decap port mounting, which a separate task
corrects.

**Case 7 since Task 20e (ruling R20.15): recorded, does not gate.** Spec §8 says full-wave results are "validated"
only while case 6 passes; `FW_REQUIRED` now is `("6",)`, so the slot's failure no longer makes a preset UNVALIDATED (Fast
was, only because of case 7). Case 7 is the 2D model's agreement with full-wave: recorded per preset against the §6.6
thresholds, reported as a known limit (`plane.validated.fullwave_agreement(preset)`; the PDN report's full-wave section
lists one line per case and preset: "2D vs full-wave on the slotted plane: resonance -3.4 %, |Z| 1.43 dB, outside the
3 % / 2 dB limits"), and the per-board comparison WARNs. `test_fullwave_vs_2d.py` stores the §6.6 verdict whether it
passes or not and asserts that the record reproduces; case 6's test still asserts it passes. Thresholds are unchanged.
fw_cases.json was re-recorded for case 7 on every preset from the cached runs only (`EMSOLVER_RECORD_FW_CASES=1
EMSOLVER_RECORD_FROM_CACHE=1`: a run that is not a cache hit fails the test before any simulation; no openEMS run was
started; wall_s and from_cache stay those of the original timed run, not of the cache read; the record fails instead of writing when the cached runs' steps, cells, dt, f_lo, rung_down, ports or full-wave peak frequencies (1e-9 relative) differ from the existing entry's, or when there is no entry: a from-cache record only updates the 2D side and the verdict of a matching full-wave record, test_fullwave_record.py). The openEMS inputs are unchanged since Task 20c. CI fix 3 (R-CI.4/R-CI.5): the Fine entries of cases 6, 7_lshape and
7_slot had been recorded from cached runs made before a run kept its Debye fit edge (f_fit), so their f_lo was 5 /
t_end just under F_LO where a fresh run floors it at F_LO (the openems CI job's fresh runs: 3e8). Cached runs now take
the check's f_lo as that edge (the cache key holds it); the Fine entries were written once from the cached runs with
the guard above bypassed, because f_lo moving moves the comparison grid: f_lo, band[0] and judged[0] 3e8 / 3e8 / 3.45e8,
peaks within 1.3e-8 relative, max_db 2.3e-6 relative, no verdict changed; CI's fresh case 6 and 7_slot Fine entries
reproduce them within the drift tolerances.

| Case 7 recorded (2D → full-wave) | L peaks | L worst \|Z\| | L | slot peak | slot worst \|Z\| | slot |
|---|---|---|---|---|---|---|
| fine | −2.47 %, +0.96 %, +2.65 % (worst +2.65 %) | 1.39 dB at 2.56 GHz | pass | −3.60 % | 0.93 dB at 2.62 GHz | fail |
| standard | −2.42 %, +0.41 %, +2.36 % (worst −2.42 %) | 1.36 dB at 2.56 GHz | pass | −4.61 % | 1.41 dB at 2.94 GHz | fail |
| fast | −1.71 %, +0.45 %, +2.30 % (worst +2.30 %) | 1.04 dB at 2.56 GHz | pass | −3.37 % | 1.43 dB at 2.51 GHz | fail |

The L's pass is conditional on the fitted via-in-pad term (section "The via-in-pad term"). The two paragraphs above
that say case 7 is "not re-recorded" are history: they describe the state before this record.
