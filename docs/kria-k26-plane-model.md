# Kria K26 on the plane model

The Kria K26 devboard (`examples/kria-k26`, Antmicro, 8 layers) is CopperEM's real-board fixture. In earlier
versions of the plane model none of its three rails ran on it: each regulator is a 0R link (R161, R162, R156) whose
pads reach the planes only through copper the plane model did not hold, so the regulator was left out and the rail
fell back to the legacy lumped model. Eight decaps were left out the same way.

Now every regulator and every decap of the three rails is a port of the plane model, and the reference
(`engine/tests/data/kria_k26_reference.json`) is the plane model's. This page compares each rail with the legacy
model and says why the two differ. No port keeps the flat 300 pH mounting branch: the three parts with vias on one
net and only off-plate copper on the other (the SOM connector J_SOM240_1, C46, C56) reach their plates through that
copper too (section "The mixed path ports"), and SOM_5V0's load, the SOM connector, is flagged for a form the model
reads low.

## How to read the numbers

- **Legacy model** (the old lumped model, `plane_model = "cavity"`): the regulator, every decap and the plane
  capacitance at one node with no resistance between them, then one cavity term from that node to the load: the
  bounding rectangle of the rail's largest fill. This is what the reference held before.
- **Plane model** (`plane_model = "2d"`, the default): the rail's real plates (every cavity of the rail), each port
  where its copper enters them (its own vias, its pad on a plate, or a path through the copper outside the plates),
  and the elements attached at their ports. The resistance of the plates and paths is in the model.
- **Plane model, flat branch**: the plane model as it was before the mixed path ports, with the SOM connector
  J_SOM240_1, C46 and C56 each on the flat 300 pH default branch instead of its copper. Everything else is as in the
  plane model of that time, which also predates the near-field change for vias (stitches or port vias) whose spread
  the mesh moved or cut (Known limits, item 4): that change moves the plane model's |Z| here by 1 % at most.
- |Z| is |Z_in| at the rail's sign-off load (J_SOM240_1, U17, U17), both models on the same frequencies. The 1, 10,
  50 and 100 MHz values are the reference's points (its "50 MHz" point is 50.12 MHz on PS_3V3 and PS_1V2, the sweep's
  nearest); 100 kHz is from the same runs.
- The regulator is the engine's default model (1 mΩ, 1 nH) on every rail, and the decaps use default ESR and ESL, as
  the project leaves them unconfirmed.

## What changed on each rail

| Rail | Left out before | Connected now | Mixed path port (on the flat 300 pH branch before) |
| --- | --- | --- | --- |
| SOM_5V0 | R161; C115, C116, C117, C118, C244, C245 | R161 on its plate; the six through path islands | the SOM connector J_SOM240_1 (the load; relief form, flagged) |
| PS_3V3 | R162; C12 | R162 on its plate; C12 through path islands | C46 |
| PS_1V2 | R156; C49 | R156 on its plate; C49 through path islands; a GND plate piece through a bridge | C56 |

"Left out before" is what earlier versions of the plane model did, which then ran the whole rail on the legacy
model. A mixed path port has vias on one net and, on the other, pads that reach their plate only through copper
outside the plates. In the plane model with the flat branch its branch was not computed from its copper: it kept the
flat 300 pH default with a CAUTION note. Now its vias' branch is in series with the other net's path island.

Each regulator link lies on the F.Cu rail pour, which is the rail plate of the F.Cu/In1.Cu cavity. Its rail pad is a
node of that plate with a zero branch, so it has no path R or L of its own: the regulator's element sits across the
F.Cu/In1.Cu cavity at its pad. What lies between the regulator and the load is the plates. "Loop" is the regulator's
port to the load's port through the plates (Z_board at 100 kHz, R and L); "DC" is the DC solver's resistance of the
rail's copper alone from the regulator to the load (1 A drawn at the load):

| Rail | Regulator | Connection | Path R, L | Distance to load | Loop R, L | DC, rail only |
| --- | --- | --- | --- | --- | --- | --- |
| SOM_5V0 | R161 | on the F.Cu/In1.Cu plate | none | 78 mm | 32.9 mΩ, 4.30 nH | 14.6 mΩ |
| PS_3V3 | R162 | on the F.Cu/In1.Cu plate | none | 72 mm | 46.7 mΩ, 6.10 nH | 26.1 mΩ |
| PS_1V2 | R156 | on the F.Cu/In1.Cu plate | none | 52 mm | 39.0 mΩ, 5.28 nH | 22.7 mΩ |

The loop holds both nets' plates (the rail out, GND back), so its R is 1.7 to 2.3 times the DC solver's rail-only
resistance. With the flat branch the loop read 33.1 mΩ, 4.40 nH on SOM_5V0 and 40.9 mΩ, 5.31 nH on PS_1V2: the
load's branch on SOM_5V0 and C56's GND island on PS_1V2 (six entries into the GND plates) are now copper of the
model.

## The mixed path ports

The plane model at the sign-off load, with the three ports on the flat 300 pH branch and on their copper. |Z| in mΩ;
the verdict is the report's, the same in both:

| Rail (Z_target) | Model | 100 kHz | 1 MHz | 10 MHz | 50 MHz | 100 MHz | Verdict |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SOM_5V0 (66.7 mΩ to 50 MHz) | flat branch | 8.04 | 5.82 | 30.98 | 145.76 | 293.36 | FAIL (145.8 mΩ at 50 MHz) |
| SOM_5V0 | now | 8.17 | 5.29 | 18.80 | 75.10 | 151.65 | FAIL (75.1 mΩ at 50 MHz) |
| PS_3V3 (165 mΩ to 100 MHz) | flat branch | 47.09 | 26.01 | 5.61 | 67.22 | 137.01 | NOT SIGNED OFF |
| PS_3V3 | now | 47.02 | 25.99 | 5.63 | 71.64 | 145.39 | NOT SIGNED OFF |
| PS_1V2 (120 mΩ to 100 MHz) | flat branch | 41.87 | 26.67 | 6.48 | 106.87 | 217.78 | FAIL (217.8 mΩ at 100 MHz) |
| PS_1V2 | now | 40.02 | 26.56 | 8.51 | 113.07 | 229.97 | FAIL (230.0 mΩ at 100 MHz) |

PS_3V3's NOT SIGNED OFF is its unconfirmed models and net class and its UNVALIDATED notes, not a relief port; its
|Z| is within the target up to 100 MHz in both.

The three ports. "Vias' branch" is the inductance of the port's side that has vias, from its pads through its vias
to the near plate, all of its vias carrying the current together (joined at the pads and at the plate). The body
strip is a two-pad part's pad-to-pad strip, which the plane model puts once on every port of such a part, whether it
reaches the planes through its vias, through path islands or both:

| Port (rail) | Its vias | Vias' branch | Path (the other net) | Path R | Path L | Entries | Body strip |
| --- | --- | --- | --- | --- | --- | --- | --- |
| the SOM connector J_SOM240_1 (SOM_5V0, load) | 5 GND vias | 20.1 pH | ISOM_5V0.1: 0.21 mm of SOM_5V0 copper on F.Cu | 0.073 mΩ | 17.3 pH | 3 | none (not a two-pad part) |
| C46 (PS_3V3) | 1 PS_3V3 via | 335.7 pH + strip | IGND.1: 13.1 mm of GND copper | 8.09 mΩ | 1.418 nH | 8 | 152.0 pH |
| C56 (PS_1V2) | 1 PS_1V2 via | 499.2 pH + strip | IGND.1: 30.0 mm of GND copper | 7.27 mΩ | 1.598 nH | 6 | 504.6 pH |

C56's GND search stopped at 16 mm (the cell budget), which can only make its L read high. The path ports with no
node (C115-C118, C244, C245, C12, C49) now carry their body strip on their tie as well (152.0 pH for C12 and C49);
their path R and L above are unchanged.

**The SOM connector J_SOM240_1 is in the relief form, so SOM_5V0 is not signed off on it.** Its SOM_5V0 pads C59,
C60 and D60 reach the F.Cu fill only through thermal spokes drawn as 0.2 mm tracks, not as spokes of the zone's own
fill. That relief copper, the three pads and their spokes, is 0.38 mm² of F.Cu copper over the In1.Cu GND plane,
within 1 mm of the plate, holding no SOM_5V0 via and lying outside the SOM_5V0 fill (its pads A59, A60 and B60 sit on
copper that holds SOM_5V0 vias): the run flags it by that copper (the rule for spokes drawn as tracks; spokes stored
in the zone's fill are flagged by the zone's pad connection or by the plate copper round the pad, Known limits, item
1). It is the copper the model reads about 30 % low: against FastHenry the plane model reads that form 31.4 % low
(path_mixed_rail_spokes) and 30.1 % low (the held-out path_mixed_rail_spokes_far), the same copper with its spokes in
the fill 30.7 and 31.2 % low, and no physical fix was found. The run adds a CAUTION on the port, and the
report never gives such a rail PASS: NOT SIGNED OFF with that reason, unless it fails. SOM_5V0 fails (75.1 mΩ at
50 MHz against 66.7 mΩ), and since the form reads low, a model without the miss would read the load's loop higher,
not lower. C46's and C56's GND tracks are the track form, which the model holds within the gate (path_mixed_gnd_trace
+5.18 %; it is one of the cases the run checks before it signs off a rail with path islands).

## SOM_5V0 (load J_SOM240_1, Z_target 66.7 mΩ to 50 MHz)

| f | Legacy | Plane model, flat branch | Plane model | Plane / legacy |
| --- | --- | --- | --- | --- |
| 100 kHz | 1.21 mΩ | 8.04 mΩ | 8.17 mΩ | 6.75 |
| 1 MHz | 4.10 mΩ | 5.82 mΩ | 5.29 mΩ | 1.29 |
| 10 MHz | 13.70 mΩ | 30.98 mΩ | 18.80 mΩ | 1.37 |
| 50 MHz | 67.36 mΩ | 145.76 mΩ | 75.10 mΩ | 1.11 |
| 100 MHz | 137.98 mΩ | 293.36 mΩ | 151.65 mΩ | 1.10 |

Both models are read at 50.0 MHz, a point of the plane run's sweep. The legacy model passed this rail, but only
because its own sweep has no point at 50 MHz: its last point in the band, 48.7 MHz, reads 65.5 mΩ, its first beyond,
50.12 MHz, 67.5 mΩ. At 50.0 MHz it reads 67.4 mΩ, 1 % over the target. The plane model fails it by 13 % (by a factor
2.2 with the load on the flat 300 pH branch).

Path ports (all six share one GND island, IGND.0, under the SOM connector; C244 also has its own SOM_5V0 island):

| Port | Path length | Path R | Path L | Entries |
| --- | --- | --- | --- | --- |
| C115 | 6.25 mm | 0.40 mΩ | 165 pH | 8 |
| C116 | 6.91 mm | 0.49 mΩ | 186 pH | 8 |
| C117 | 4.48 mm | 0.52 mΩ | 172 pH | 8 |
| C118 | 4.46 mm | 0.55 mΩ | 186 pH | 8 |
| C244 | 0.71 mm of SOM_5V0 and 5.4 mm of GND copper | 2.37 mΩ | 385 pH | 10 |
| C245 | 6.05 mm | 1.50 mΩ | 263 pH | 8 |

Why the curves differ:
- **100 kHz and 1 MHz: the plates' resistance.** The legacy model joins the regulator, the decaps and the load with no
  resistance, so its 1.21 mΩ at 100 kHz is the regulator's 1 mΩ in parallel with the decaps. In the plane model the
  regulator is 78 mm from the connector through 33 mΩ of plate, so the eight decaps next to the connector (C115 to
  C122, 3.3 to 5.4 mm away, four of them 47 µF) carry much of the current: Z_in is 5.92 − j5.63 mΩ at 100 kHz. At
  1 MHz they carry most of it and the ratio falls to 1.29.
- **10, 50 and 100 MHz: the load's own loop.** The SOM connector's SOM_5V0 pins join the F.Cu plate through thermal
  spokes, not vias. On the flat branch its branch was the 300 pH default, which sat in series at the load and added
  jω × 300 pH: 18.8, 94 and 188 mΩ. Now it is a mixed path port: its five GND vias (20.1 pH) in series with the
  0.21 mm SOM_5V0 island of its relief pads (17.3 pH). With every element port shorted, the inductance at the load is
  190 to 194 pH from 10 to 100 MHz, and Z_in rises along about 240 pH, against the legacy model's 220 pH or so. The
  rest is placement: the decaps sit on the connector's side, each with its own path, where the legacy model has them
  all behind the bounding rectangle's 111 pH spreading term. The relief form reads low (Known limits, item 1).

## PS_3V3 (load U17, Z_target 165 mΩ to 100 MHz)

| f | Legacy | Plane model, flat branch | Plane model | Plane / legacy |
| --- | --- | --- | --- | --- |
| 100 kHz | 1.24 mΩ | 47.09 mΩ | 47.02 mΩ | 37.92 |
| 1 MHz | 5.88 mΩ | 26.01 mΩ | 25.99 mΩ | 4.42 |
| 10 MHz | 8.61 mΩ | 5.61 mΩ | 5.63 mΩ | 0.65 |
| 50 MHz | 63.16 mΩ | 67.22 mΩ | 71.64 mΩ | 1.13 |
| 100 MHz | 127.95 mΩ | 137.01 mΩ | 145.39 mΩ | 1.14 |

Path port: C12, 12.1 mm of PS_3V3 and 13.8 mm of GND copper, 16.7 mΩ, 2.88 nH, 2 entries. Its GND search stopped at
16 mm (the cell budget), which can only make its L read high. C46 is a mixed path port (section "The mixed path
ports").

Why the curves differ:
- **100 kHz and 1 MHz: the plates' resistance.** R162 is 72 mm from U17 through 46.7 mΩ of plate, and the rail's 27.5
  µF of decaps cannot bypass that at 100 kHz, so Z_in is the plates and the regulator: 46.76 − j4.96 mΩ. At 1 MHz the
  decaps start to carry the current (23.1 − j12.0 mΩ).
- **10 MHz: spreading.** Most of the legacy model's 8.61 mΩ is its bounding rectangle's spreading term (j9.0 mΩ,
  143 pH from the node to the load). The plane model has the real plates instead, with eight decaps within 10 mm of
  U17 (C42, C43, C47, C50, C51, C58, C59, C62), each with its own loop to it. Its series dip is at 7.7 MHz (4.0 mΩ);
  the legacy model's is at 6.9 MHz (1.5 mΩ) and rises along its 143 pH from there.
- **50 and 100 MHz** are within 15 %. Above its dip the plane model rises along about 230 pH, the legacy model along
  about 204 pH (its 143 pH term and the decaps' mounting in parallel). With every element port shorted, the inductance
  at U17 is 206 pH in the plane model, 67 pH of it U17's own branch. Both read lower on the flat branch (218 and
  189 pH): C46's flat 300 pH branch is now its vias (488 pH with the body strip) in series with 1.42 nH of GND track,
  and the path port C12 carries its body strip.

## PS_1V2 (load U17, Z_target 120 mΩ to 100 MHz)

| f | Legacy | Plane model, flat branch | Plane model | Plane / legacy |
| --- | --- | --- | --- | --- |
| 100 kHz | 1.19 mΩ | 41.87 mΩ | 40.02 mΩ | 33.63 |
| 1 MHz | 7.58 mΩ | 26.67 mΩ | 26.56 mΩ | 3.50 |
| 10 MHz | 11.06 mΩ | 6.48 mΩ | 8.51 mΩ | 0.77 |
| 50 MHz | 36.30 mΩ | 106.87 mΩ | 113.07 mΩ | 3.11 |
| 100 MHz | 76.43 mΩ | 217.78 mΩ | 229.97 mΩ | 3.01 |

Path port: C49, 0.81 mm of PS_1V2 and 5.5 mm of GND copper, 1.21 mΩ, 260 pH, 7 entries. Bridge: the B.Cu GND plate
piece at (129, 86.8) mm joins the rest of the GND planes through 4.43 mm of copper (0.514 mΩ, 0.33 nH). C56 is a
mixed path port (section "The mixed path ports").

The legacy model failed this rail at 5.95 MHz (121.2 mΩ, its regulator-to-decap anti-resonance). The plane model
reads 66.3 mΩ at that peak (4.5 MHz) and fails at 100 MHz instead (230.0 mΩ).

Why the curves differ:
- **100 kHz and 1 MHz: the plates' resistance.** R156 is 52 mm from U17 through 39.0 mΩ of plate (40.9 mΩ before
  C56's GND island joined the GND plates), and 5.6 µF of decaps cannot bypass it at 100 kHz: Z_in is 39.99 − j1.50
  mΩ. The same resistance damps the anti-resonance that failed the legacy curve.
- **10, 50 and 100 MHz: the load's own via loop.** U17's PS_1V2 pins reach the In6.Cu plate through their vias (nine
  nodes), a branch of 220 pH that sits in series with every decap and that the legacy model does not have. With every
  element port shorted, the inductance at U17 is 325 pH in the plane model (220 pH of it U17's branch; 304 pH with
  C56 on the flat 300 pH branch); the legacy model has 16 pH there (its rectangle term), with each decap's mounting
  in its own ESL. That moves the decaps' series dip from 13.3 MHz (legacy, 2.7 mΩ) to 8.2 MHz (plane, 7.0 mΩ; 9.2 MHz
  and 4.6 mΩ on the flat branch), followed by a small peak at 9.3 MHz (10.6 mΩ) where C56, now on 2.6 nH
  of vias and GND track, turns inductive: at 10 MHz the plane model is past its dip (7.47 + j4.08 mΩ) while the legacy
  model is still capacitive (3.86 − j10.37 mΩ). Above it the plane model rises along about 365 pH, against the legacy
  model's 120 pH or so.

## The local field solve of pads on their plate: built, not applied

The plane model has a local correction for a part with a pad of the rail or its reference lying on that net's plate
on its mounting layer (design `docs/superpowers/specs/2026-12-23-plate-field-solve-design.md`): a quasi-static field
solve of a small window W round the part gives ΔL = L_field(W) − L_2D(W), added in series on the port's tie. Each of
its two kinds, multi-pin parts (the relief and plate-pad forms) and two-pad parts (decaps on their plate), is applied
only where its own FastHenry gate passes (`engine/src/emsolver/pdn/local_cases.json`, recorded once on 2026-12-24;
`validation/README.md`, "The local field solve against FastHenry"). The project setting `[pdn] local_two_pad`
(default true) leaves two-pad parts out when false.

**Both gates failed when they were recorded, so no Kria port is corrected and every number on this page is as
before.** The reference (`engine/tests/data/kria_k26_reference.json`) regenerates byte for byte.

- **Multi-pin parts.** Four of the gate's 17 cases cannot be scored: on path_mixed_rail_spokes_far,
  path_rail_spokes_far_in_fill and the held-out local_th_connector a GND via centred on W's edge is kept with no pad,
  so its barrel finds no copper and W's field solve fails (local_th_connector's own deck 2D also leaves J1 out, "none
  of its vias is in the plane mesh", so a window fix alone would not score it), and the held-out local_three_pad_via_in2's W holds no GND
  pad. Where cases were scored, ΔL moves by more than the 3 % of L_2D(W) the gate allows when the grid pitch is halved
  (7 cases, up to 12.89 %) or the margin widened by 1.5 (3 cases, up to 5.90 %; J_SOM240_1's own window 4.12 %), and
  study_bridge reads −17.20 % after correction (15 % allowed) because its bridge lies outside W. The gate reports the
  first: "path_mixed_rail_spokes_far: corrected 2D vs FastHenry not computed, tolerance 15 %".
- **Two-pad parts.** Its required Kria case, C115's window, has no FastHenry reference: FastHenry needed 19.1 GB for
  its Krylov vectors (794,947 meshes) on a 15 GB machine. The gate reports "local_kria_c115: a required case of the
  two_pad correction is not recorded". Its scored cases pass the corrected-2D tolerance (−7.36 to +3.07 %, mean
  |error| 4.49 %) and converge (at most 1.12 %), but two held-out field solves miss 5 % against extrapolated FastHenry
  values (+5.36 % and +6.02 %), and most corrected cases read low (−7.4 to −3.2 %). Three of its 10 scored cases have
  FastHenry references that are not converged, and their finest level was used (path_plate_pad_p112_body_c,
  bracket 516.62 to 520.86 pH; path_plate_pad_p2_body_c, 481.03 to 547.26 pH; and the held-out local_p6_body_c,
  497.00 to 583.79 pH).
- **Kria's windows.** The field solve of a window meshes all copper of both nets in W, while the 2D side of W finds
  only the part's own islands. Where other ports' path islands enter W (J_SOM240_1's window, and C115 to C118 and
  C245 on SOM_5V0) the two sides see different copper, which may account for part of J_SOM240_1's ΔL of −152.9 pH
  (L_field(W) 110.3 pH, within 0.3 % of FastHenry's 110.01 pH; L_2D(W) 263.2 pH).

To open a gate: for multi-pin parts, a window rule that keeps a via on W's edge with its pad, a window for a part
whose GND pad lies outside it, a 2D side that keeps J1 in local_th_connector's deck (its vias in the plane mesh), ΔL
converged in the pitch and the margin, and bridges outside W handled; for two-pad
parts, a FastHenry reference for C115's window and the held-out field misses settled against converged references,
with converged references for path_plate_pad_p112_body_c, path_plate_pad_p2_body_c and local_p6_body_c;
for both, the same copper on the two sides of a Kria window. Any change to the local package changes its version
stamp, so the record must be scored again, on new held-out decks.

**The correction set** (paths.local_ports with the two-pad switch on), each row as the run gives it, ΔL 0:

| Rail | Port | Kind | `local` in its row (and its INFO note) |
| --- | --- | --- | --- |
| SOM_5V0 | J_SOM240_1 (the load; relief form) | multi-pin | not corrected: the local correction has not passed its FastHenry validation for multi-pin parts |
| SOM_5V0 | C115, C116, C117, C118, C245 | two-pad | not corrected: the local correction has not passed its FastHenry validation for two-pad parts |
| PS_3V3 | C235, C236, C237, C238 | two-pad | the same |
| PS_1V2 | C41, C45, C48, C57, C60, C61 | two-pad | the same |

With `local_two_pad = false` the 15 decaps leave the set (no `local` in their rows) and J_SOM240_1 stays, with the
same reason. J_SOM240_1 keeps its relief CAUTION, so SOM_5V0 would be NOT SIGNED OFF on it if it did not fail.

**Each rail, before the correction and now** (worst |Z| up to f_max at the sign-off load; the verdict is the
report's). The same with the switch on, off, and with no correction at all (`test_decap_correction_verdicts`: the
curves bit for bit, the warnings but the INFO notes, the verdict and its reason):

| Rail (Z_target, f_max) | Ports corrected | Worst \|Z\|, before | Worst \|Z\|, now | Verdict, before | Verdict, now |
| --- | --- | --- | --- | --- | --- |
| SOM_5V0 (66.7 mΩ, 50 MHz) | none | 75.10 mΩ at 50.0 MHz | 75.10 mΩ at 50.0 MHz | FAIL | FAIL |
| PS_3V3 (165 mΩ, 100 MHz) | none | 145.39 mΩ at 100 MHz | 145.39 mΩ at 100 MHz | NOT SIGNED OFF | NOT SIGNED OFF |
| PS_1V2 (120 mΩ, 100 MHz) | none | 229.97 mΩ at 100 MHz | 229.97 mΩ at 100 MHz | FAIL | FAIL |

**FAIL → PASS because of the decap correction: none**, on Kria (`DECAP_FAIL_TO_PASS` in `test_kria_k26.py` is empty)
and on the demos (examples/demo and examples/demo-kicad10 have no port in the set; their goldens hold unchanged).

For information only, not applied: with both gates forced open and an envelope that holds every window, C235 and
C238 on PS_3V3 would be corrected (ΔL −155.7 and −213.9 pH); J_SOM240_1's correction would be refused (it would make
its branch non-passive), C116, C236 and C57 are outside the envelope (copper features finer than twice the grid
pitch), C61's window holds the bridge BGND.0, and the other windows are too large for the solve. PS_3V3's worst |Z|
and every verdict would stay as above. These figures are the output of `validation/kria_local_whatif.py`, saved in
`validation/kria_local_whatif.txt`.

**Cost** (`test_local_correction_time_per_rail`, `pytest -m perf`; 4 cores, BLAS at one thread):

| Rail | Gates as recorded | Gates forced open (information) | Each port, forced open |
| --- | --- | --- | --- |
| SOM_5V0 | 0.0 s (each port 0.01 s at most: the gate is checked before any window is built) | 14.1 s | J_SOM240_1 13.2 s (solved, then refused); C115 to C118 and C245 0.3 to 1.2 s (refused before the solve) |
| PS_3V3 | 0.0 s | 17.6 s | C235 17.6 s and C238 11.9 s, solved in parallel; C236, C237 0.5 s |
| PS_1V2 | 0.0 s | 0.8 s | every window refused before the solve (0.2 to 0.7 s) |

Within the 60 s a rail may spend on the correction (design §3) either way. The slowest corrected port, C235, solved
again alone takes 16.1 s and peaks at 352 MB of traced memory (50,779 cells at a 0.05 mm pitch): the 400 MB target
holds, the 5 s target does not (as on J_SOM240_1's window, 18.6 s; ruling R4.2).

## Plane modes

The first plane mode (marker M3) moves down on every rail: SOM_5V0 from 845 to 398 MHz, PS_3V3 from 1087 to 192 MHz,
PS_1V2 from 3974 to 597 MHz (587 MHz on the flat branch). The legacy model takes it as the first mode of the bounding
rectangle of one fill; the plane model as the first peak above 1 MHz of the board's self impedance at the load, over
the real plates of every cavity of the rail. All three are above f_max.

## Known limits that touch these rails

1. **The relief form reads low, and a rail that holds it is not signed off.** A part with a pad that reaches its plate
   only through a thermal relief is in the relief form, however the part reaches the planes: a decap on vias whose
   rail pad sits in a relief of its plate, a link's pad on its plate, a part fed through copper outside the plates.
   The run finds a relief three ways:
   - the board file's pad connection: a KiCad zone set to thermal reliefs (KiCad's default), or a pad's own override;
   - the copper round a pad on its plate: the plate covers less than half as much of a 0.05 mm ring just outside the
     pad as of a ring 1 mm out. This catches spokes stored in the zone's fill, as KiCad stores them, on a board whose
     file does not say;
   - a pad off its plate: its copper outside the plate lies within 1 mm of the plate, with no via of that net on it.
     This catches spokes drawn as tracks.

   The model reads that form 30 to 31 % low against FastHenry (`validation/test_path_cases.py`):
   path_mixed_rail_spokes −31.4 % and the held-out path_mixed_rail_spokes_far −30.1 % with the spokes as tracks,
   path_rail_spokes_in_fill −30.7 % and path_rail_spokes_far_in_fill −31.2 % with the same copper's spokes in the
   fill. No physical fix was found. A part with no via in relief has the same copper and is flagged by the same rules,
   without a FastHenry case of its own. The run flags any of them with a CAUTION that names the measured miss, and its
   rail is never PASS: NOT SIGNED OFF with that reason, unless it fails.

   On Kria the only relief is the SOM connector J_SOM240_1, SOM_5V0's load. Its 5 V pads C59, C60 and D60 are joined
   to the F.Cu plate by spokes drawn as 0.2 mm tracks, which the third rule catches, and SOM_5V0 fails its target.
   Every other pad on its plate on the three rails (C115, C116, C117, C118, C245 and R161 on SOM_5V0; C235 to C238
   and R162 on PS_3V3; R156 and the GND pads of C41, C45, C48, C57, C60 and C61 on PS_1V2) sits in a zone that joins
   pads solidly. Where such a pad is at a pour's edge (C245, R156, C115), the plate covers at least as much of the ring
   round it as farther out, so the copper rule does not flag it either. The track form (C46, C56) is within the gate.
   Earlier versions kept these three ports on the flat 300 pH default instead (the error went both ways: SOM_5V0 read
   high above 10 MHz, C46 and C56 read better than they are). The local field solve that would correct the form has
   not passed its FastHenry validation, so J_SOM240_1 keeps its flag (section "The local field solve of pads on their
   plate").
2. **Narrow-trace edge entries read up to about 15 to 17 % high on fine meshes.** Where a path is a trace narrower
   than the plate spacing, its entry into the plate spreads in 2D from a strip, which the sheet model does not resolve
   in 3D. The error is on the safe side (the path's L reads high).
3. **The full-wave check does not cover these rails.** It refuses a rail whose port model holds a part it cannot
   draw: a part with no rail pad or no GND pad on its mounting layer (each rail's regulator is a 0R link with no GND
   pad), or a part the 2D model reaches through traces or pours (its path ports: the full-wave model draws the rail
   and GND fills, their vias and the ports' pads and escapes, not a path's traces). It names the parts and says that
   the sign-off uses the 2D result, on all three rails:
   - SOM_5V0: "no full-wave check of SOM_5V0: R161 has no ground pad (GND) on F.Cu: no full-wave port for it; C115,
     C116, C117, C118, C244, C245 and J_SOM240_1 reach the planes through traces or pours, which the full-wave model
     does not draw; the sign-off uses the 2D result";
   - PS_3V3: R162 (no ground pad), C12 and C46 (traces or pours);
   - PS_1V2: R156 (no ground pad), C49 and C56 (traces or pours).
   A check over a region that holds none of these parts runs on the ports it holds (a part not wholly inside the
   region gets no full-wave port). Covering such parts in the full-wave model is a follow-up.
4. **No rail converges at the via floor.** Each rail compares its convergence pair on the modal sweep (SOM_5V0 14
   modes, PS_3V3 28, PS_1V2 7): h = 1.5 and 0.75 mm on SOM_5V0 and PS_3V3, 1.25 and 0.625 mm on PS_1V2, the finer
   one the via floor (no mesh below it is built). Between the two, |Z_in| up to f_max moves by up to 7.9 % on SOM_5V0
   (its peaks by 3.7 %), 26.5 % on PS_3V3 (9.3 %; most at 3.2 MHz) and 33.1 % on PS_1V2 (11.6 %; most at 11.2 MHz),
   against limits of 3 % and 1 %, so each rail reports "not converged" with an UNVALIDATED note and signs off on the
   finer mesh. Earlier versions did not run the check at all: the pair terms of the near field were taken at the vias'
   true spacing even for a via whose spread the mesh moved or cut (a via outside the plane overlap is attached at the
   nearest copper; a spread beside a face with no copper is cut), which the mesh holds at its spread. Two stitches
   attached to one copper cell 0.7 mm apart made the stitch runs' inductance indefinite (lowest eigenvalue −222 pH on
   SOM_5V0, −73 pH on PS_3V3). Such a via, stitch or port via, now keeps only its own near field, the runs'
   inductance is positive definite on every mesh, and SOM_5V0 and PS_3V3 are swept with the modal model instead of a
   direct solve at every frequency.
5. **Plate resistance below about 15 MHz is overestimated up to 1.5× where a plate is shared by two cavities**
   (SOM_5V0's In4.Cu and In6.Cu, PS_3V3's In2.Cu, In4.Cu and In6.Cu, PS_1V2's In6.Cu; an UNVALIDATED note on each). The
   low-frequency values above lean high.
6. **Rail copper with no GND plane facing it is not in the plane model** (an UNVALIDATED note each): all of SOM_5V0's
   and PS_3V3's B.Cu copper, and 2 to 5 % of the copper on other layers.
7. **The plate-pad form reads low, and a rail that holds it is not signed off; no Kria port is in it.** A part with
   no body strip (more than two pads: an IC, a connector, a regulator with GND pins) whose rail or GND pad lies on its
   plate on the part's mounting layer, whatever its vias or plated hole, reads 15 to 55 % low against FastHenry
   (`validation/test_path_cases.py`: path_plate_pad_p112 −14.8 %, path_plate_pad_p2 −29.2 %, path_plate_pad_p3
   −44.3 %, path_plate_pad_p4 −55.1 %, and path_plate_pad_p4_via_in2 −43.7 %, p4 with a via in the pad into a deeper
   plate of its net: no measured via clears the form): the 2D model has no term for the plate copper from such a pad
   to where the return current enters the planes. The run flags such a part with a CAUTION that names the miss
   (`plate_pads` on its port), and its rail is never PASS: NOT SIGNED OFF with that reason, unless it fails. A part
   with exactly two pads, one on each net, carries its body strip, which covers the form, and is not flagged. On Kria
   the parts with more than two pads that the plane run keeps are J_SOM240_1 (SOM_5V0's load, whose 5 V pads C59, C60
   and D60 are off the plate, in the relief form, item 1), U17 (the load of PS_3V3 and of PS_1V2) and J12 (PS_3V3's
   load, on B.Cu): none of them has a rail or GND pad lying on its plate on its layer, and `test_kria_k26.py` pins
   that no port is flagged. The regulators' links R161, R162 and R156 have no GND pad, so the form does not apply to
   them.

## Pours over a facing plane that the model treats as islands

A pour that the plane model does not take as a plate, but that a path island or a bridge carries, gets its
inductance from the path model (its facing copper, cell by cell), not from the plane solve. That is right for a pour
facing its own net or nothing, and approximate for one facing the other net's plane.

On Kria one island holds a pour of that kind: ISOM_5V0.1, the SOM connector J_SOM240_1's SOM_5V0 island, carries
17.0 mm² of SOM_5V0 pour on B.Cu, 14.2 mm² of it over the In5.Cu GND plane, so its inductance there is approximate.
Every other pour faces the other net's plane over 1.7 mm² at most (SOM_5V0's IGND.0: 1.68 mm² of In1.Cu GND pour
under the SOM_5V0 fill on F.Cu). The rail pours in islands are ISOM_5V0.1's (2.5 mm² on F.Cu, facing SOM_5V0 on B.Cu,
and the 17.0 mm² on B.Cu) and PS_1V2's 0.43 mm² on In6.Cu (0.42 mm² facing nothing, 0.01 mm² over GND). The GND
pours of the islands and the bridge face GND, but for SOM_5V0's IGND.0 on In1.Cu (1.68 mm² under SOM_5V0, 2.66 mm²
facing nothing) and 0.2 mm² at most on each of the others.

The relief copper the model reads about 30 % low (Known limits, item 1) is not pour: it is the SOM connector's pads
C59, C60 and D60 and their spokes, 0.38 mm² of F.Cu copper outside the SOM_5V0 fill, over the In1.Cu GND plane.

| Rail | Island | Layer | Pour | Faces its own net | Faces the other net | Faces nothing |
| --- | --- | --- | --- | --- | --- | --- |
| SOM_5V0 | ISOM_5V0.1 | F.Cu | 2.50 mm² | 2.47 (SOM_5V0 on B.Cu) | 0.01 (GND on In1.Cu) | 0.02 |
| SOM_5V0 | ISOM_5V0.1 | B.Cu | 17.02 mm² | 2.48 (SOM_5V0 on F.Cu) | 14.16 (GND on In5.Cu) | 0.38 |
| SOM_5V0 | IGND.0 | F.Cu | 19.9 mm² | 19.9 (In1.Cu) | - | - |
| SOM_5V0 | IGND.0 | In1.Cu | 554.9 mm² | 530.7 (In3.Cu), 19.9 (F.Cu) | 1.68 (SOM_5V0 on F.Cu) | 2.66 |
| PS_3V3 | IGND.0 | F.Cu | 92.0 mm² | 92.0 (In1.Cu) | - | - |
| PS_3V3 | IGND.0 | In1.Cu | 794.5 mm² | 702.5 (In3.Cu), 92.0 (F.Cu) | - | - |
| PS_3V3 | IGND.1 | In1.Cu | 193.5 mm² | 193.3 (In3.Cu) | 0.19 (PS_3V3 on In2.Cu) | - |
| PS_1V2 | IPS_1V2.0 | In6.Cu | 0.43 mm² | - | 0.01 (GND on In5.Cu) | 0.42 |
| PS_1V2 | IGND.0 | B.Cu | 710.5 mm² | 701.2 (In5.Cu), 9.2 (In6.Cu) | 0.05 (PS_1V2 on In6.Cu) | 0.1 |
| PS_1V2 | IGND.1 | In1.Cu | 919.8 mm² | 919.6 (In3.Cu) | 0.20 (PS_1V2 on F.Cu) | - |
| PS_1V2 | BGND.0 (bridge) | In1.Cu | 201.8 mm² | 201.8 (In3.Cu) | - | - |
| PS_1V2 | BGND.0 (bridge) | In3.Cu | 205.0 mm² | 205.0 (In1.Cu, In5.Cu) | - | - |
| PS_1V2 | BGND.0 (bridge) | In5.Cu | 100.7 mm² | 100.6 (B.Cu, In3.Cu, In6.Cu) | 0.06 (PS_1V2 on In6.Cu) | - |
| PS_1V2 | BGND.0 (bridge) | B.Cu | 83.5 mm² | 83.4 (In5.Cu), 0.03 (In6.Cu) | 0.06 (PS_1V2 on In6.Cu) | 0.01 |

Areas in mm², for every island and bridge of the three rails as the plane model builds them. A cell of an island or
bridge counts as pour where it lies in a fill of the island's net on its layer; what it faces is the nearest fill of
either net on another layer at that point (above or below; two layers named where both are equally near). An
island's cells are the copper of its net within its search window, on every layer it may use, so an island also
holds pour away from its ports' own path: ISOM_5V0.1's path from the connector's pads is 0.21 mm of F.Cu copper, and
PS_3V3's and PS_1V2's IGND.1 (the GND tracks of C46 and C56) reach the In1.Cu GND pour.
