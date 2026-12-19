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
| Plane model 2: via pair | exact two-cylinder L = (µ₀d/π) acosh(s/2r), s/r 2.5 ... 60 | 3 % at every h of {s/4, s/2, s, 2s} ≤ 1 mm and every placement | Spec §8. Measured −1.69 ... +1.03 %. At s/r ≤ 10 the near-field correction uses the same exact form (ruling R6.3), so the independent check of the close-pair term is the FastHenry pair below. |
| Plane model 3: L, T, notched | segmentation of analytic rectangles (`segmentation.py`) | 2 % off resonance, 1 % peaks, h → h/2 < 3 % | Spec §8. Measured (h/2): L 0.51 %, T 1.36 %, notched 1.21 %; peaks ≤ 0.10 %. |
| Plane model 4: stitched cavities | two analytic cavities joined through the stitches' plate segments | 3 % off resonance and peaks, h → h/2 < 3 % | Spec §8. Measured 0.06 %, peaks 0.006 %. |
| Plane model 4b: plate resistance | the DC solver's VDD + GND plate resistance (`run_dc`) | 15 % | Spec §5.1. Measured −0.04 %. |
| Plane model 5: decap port L | FastHenry, the six decap cases (as the row above) | 20 % | Spec §8; table below: +5.1 ... +12.0 %, −2.8 % with two vias. |
| Plane model 5b: BGA via fields | FastHenry, 2 x 2 and 4 x 4 rail/GND via fields | 20 % | Spec §8, §4.2; table below. |
| Plane model: via pair in 3D | FastHenry via pair across a plane pair, s/r 2.5 and 5 | 5 % at every h of case 2's set | Ruling R11.1; table below. pair_5 +0.1 ... +0.4 %; **pair_2p5 −8.9 ... −9.6 %: misses** (strict xfail, tolerance kept). |
| Plane model 8: legacy equivalence | the legacy model (`pdn/run.py`) with its plane capacitance as lossy as its modal sum | 1 % \|Z_in\| | Spec §8. Measured 0.054 % (nominal), 0.060 % (ESL × 1.2, derate × 0.8). |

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


## Plane model against FastHenry (test_plane_mount.py)

The plane model's port inductance at 100 MHz, L = Im(Z_port)/ω, from its own chain on a board drawn like the
FastHenry geometry (`emsolver.pdn.plane.validated`: `composite_board`, `bga_board`; find_cavities, find_ports,
port_branches, build_system, z_vias_direct with the full Z', z_board), against the FastHenry references in
`mount_l_cases.json` (`tools/fasthenry/README.md`). FastHenry closes the loop in the far plane by continuing each GND
via through the cavity; the 2D side draws that as a zero-impedance short across the cavity at each GND via. Mesh:
auto_h (1 mm here) and h/2, the tolerance on h/2.

Case 5, the six decap cases (via_in_pad, short_escape and long_escape required, as `mount_l_validated`):

| Case | FastHenry (pH) | plane model, h/2 (pH) | error | h → h/2 | closed form (row above) |
|---|---|---|---|---|---|
| via_in_pad | 259.8 | 276.8 | +6.5 % | 0.03 % | 290 (+11.8 %) |
| short_escape | 663.2 | 703.0 | +6.0 % | 0.01 % | 718 (+8.3 %) |
| long_escape | 1495.1 | 1571.7 | +5.1 % | 0.01 % | 1567 (+4.8 %) |
| via_in_pad_thick | 969.8 | 1085.8 | +12.0 % | 0.10 % | 1094 (+12.8 %) |
| short_escape_thick | 1953.7 | 2180.2 | +11.6 % | 0.05 % | 2087 (+6.8 %) |
| two_vias_short_escape | 566.0 | 550.3 | −2.8 % | 0.02 % | 549 (−3.0 %) |

Case 5b, BGA via fields (rail and GND vias in a checkerboard, 1.0 mm pitch, via-in-pad, 0.3 mm drill, thin stack;
every rail pad tied, every GND pad tied: the port of a multi-pin part, spec §4.2):

| Case | FastHenry (pH) | plane model, h/2 (pH) | error | h → h/2 |
|---|---|---|---|---|
| bga_2x2 | 63.29 | 52.83 | −16.5 % | 0.00 % |
| bga_4x4 | 13.15 | 11.67 | −11.3 % | 0.17 % |

The plane model reads 11-17 % low here, where it reads 5-12 % high on the single-via decap cases. The reference is
mesh-converged (bga_2x2 on a 4 x 4 mm plane: 64.40 pH at 0.05 mm, 64.27 pH at 0.025 mm; `tools/fasthenry/README.md`).
The cause is not resolved. One candidate, not measured: FastHenry runs each barrel to the far plane's centre line,
half a plate thickness (17.5 µm) into the copper, where the 2D cavity ends at the plate's facing surface; on a 75 µm
cavity that is a large share of the via loop, unless the plate's own eddy currents cancel it in FastHenry.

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

## The plane model's run-time gate (plane_model_validated)

`emsolver.pdn.plane.validated.plane_model_validated()` decides at run time whether the plane model's results may
count for sign-off, as `mount_l_validated()` does for the computed mounting L (rulings P5, R11.3). It runs small,
fixed versions of cases 1, 2, 3, 4, 4b, 5, 5b and 8 on the shipped solver at h = 0.5 mm (the grid on which this suite
applies its tolerances) with the tolerances of this suite, fixed in code: fewer frequencies (each more than 5 % in f
from every peak and dip of its reference), one port pair, one shape (the L of case 3). The references are in
`engine/src/emsolver/pdn/plane_cases.json` (package data, shipped in the sidecar), written by
`validation/make_plane_cases.py` from this suite's own reference code; `test_plane_cases_json_no_drift` regenerates
them and checks the file. Cases 5 and 5b read `mount_l_cases.json`; case 2's acosh is computed in the engine. The
gate fails closed (a reference file for another geometry, a value that is not finite, a missing required FastHenry
case or any exception gives "not validated" with the case named) and is cached per process.

Measured on an idle 4-core machine: 1.3 s in all (0.3 s more for the import), the same with one BLAS thread or the
default; a second call returns the cached answer. Under oversubscription (OpenBLAS at 4 threads while two other
processes kept two cores busy) case 4 alone took 100-176 s; with one BLAS thread it stays at 0.6 s.

| Gate case | reduced to | worst error | tolerance | time |
|---|---|---|---|---|
| 1 | the 4 mm port, self and transfer \|Z\|, 6 frequencies to 0.95 GHz, full Z' | 0.14 % | 1 % | 0.19 s |
| 2 | 3 pairs (s/r 2.5 in one cell, 5, 10), one h, 1 MHz | 0.56 % | 3 % | 0.01 s |
| 3 | the L, \|Z11\|, \|Z21\|, \|Z22\|, 6 frequencies to 0.75 GHz | 0.46 % | 2 % | 0.17 s |
| 4 | \|Z11\|, \|Z21\|, \|Z22\|, 5 frequencies to 0.76 GHz | 0.04 % | 3 % | 0.50 s |
| 4b | the L at 100 kHz | 0.04 % | 15 % | 0.03 s |
| 5 | the six decap cases | 12.0 % (via_in_pad_thick) | 20 % | 0.04 s |
| 5b | both BGA fields | 16.5 % (bga_2x2) | 20 % | 0.02 s |
| 8 | 10 frequencies 0.1 MHz - 1 GHz, nominal and corner | 0.06 % | 1 % | 0.32 s |

The via pair cases (R11.1) are not in the gate.
