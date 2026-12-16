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

