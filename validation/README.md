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

Terminals: a source pad holds all its copper cells at the source voltage; each sink pad is one
equipotential node (a soldered lead shorts its pad), and a sink's current is shared equally by its pads.
