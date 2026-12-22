# Kria K26 on the plane model

The Kria K26 devboard (`examples/kria-k26`, Antmicro, 8 layers) is CopperEM's real-board fixture. Until the
copper-path ports work, none of its three rails ran on the plane model: each regulator is a 0R link (R161, R162,
R156) whose pads reach the planes only through copper the plane model did not hold, so the regulator was left out and
the rail fell back to the legacy lumped model. Eight decaps were left out the same way.

Now every regulator and every decap of the three rails is a port of the plane model, and the reference
(`engine/tests/data/kria_k26_reference.json`) is the plane model's. This page compares each rail with the legacy
model and says why the two differ. Since copper-path Task 8b no port keeps the flat 300 pH mounting branch: the three
parts with vias on one net and only off-plate copper on the other (J_SOM240_1, C46, C56) reach their plates through
that copper too (section "Task 8b: the mixed ports"), and SOM_5V0's load is flagged for a form the model reads low.

## How to read the numbers

- **Legacy model** (`plane_model = "cavity"`): the regulator, every decap and the plane capacitance at one node with no
  resistance between them, then one cavity term from that node to the load: the bounding rectangle of the rail's
  largest fill. This is what the reference held before.
- **Plane model** (`plane_model = "2d"`, the default): the rail's real plates (every cavity of the rail), each port
  where its copper enters them (its own vias, its pad on a plate, or a path through the copper outside the plates),
  and the elements attached at their ports. The resistance of the plates and paths is in the model.
- |Z| is |Z_in| at the rail's sign-off load (J_SOM240_1, U17, U17), both models on the same frequencies. The 1, 10,
  50 and 100 MHz values are the reference's points (its "50 MHz" point is 50.12 MHz on PS_3V3 and PS_1V2, the sweep's
  nearest); 100 kHz is from the same runs.
- The regulator is the engine's default model (1 mΩ, 1 nH) on every rail, and the decaps use default ESR and ESL, as
  the project leaves them unconfirmed.

## What changed on each rail

| Rail | Left out before | Connected now | Mixed path port (a flat 300 pH branch until Task 8b) |
| --- | --- | --- | --- |
| SOM_5V0 | R161; C115, C116, C117, C118, C244, C245 | R161 on its plate; the six through path islands | J_SOM240_1 (the load; relief form, flagged) |
| PS_3V3 | R162; C12 | R162 on its plate; C12 through path islands | C46 |
| PS_1V2 | R156; C49 | R156 on its plate; C49 through path islands; a GND plate piece through a bridge | C56 |

"Left out before" is the plane model before this work (commit 02d53cd), which then ran the whole rail on the legacy
model. A mixed path port has vias on one net and, on the other, pads that reach their plate only through copper
outside the plates. Until Task 8b (commit e563304) its branch was not computed from its copper: it kept the flat
300 pH default with a CAUTION note. Now its vias' branch is in series with the other net's path island.

Each regulator link lies on the F.Cu rail pour, which is the rail plate of the F.Cu/In1.Cu cavity. Its rail pad is a
node of that plate with a zero branch, so it has no path R or L of its own: the regulator's element sits across the
F.Cu/In1.Cu cavity at its pad. What lies between the regulator and the load is the plates. "Loop" is the regulator's
port to the load's port through the plates (Z_board at 100 kHz, R and L); "DC" is the DC solver's resistance of the
rail's copper alone from the regulator to the load (1 A drawn at the load):

| Rail | Regulator | Connection | Path R, L | Distance to load | Loop R, L | DC, rail only |
| --- | --- | --- | --- | --- | --- | --- |
| SOM_5V0 | R161 | on the F.Cu/In1.Cu plate | none | 78 mm | 33.3 mΩ, 4.33 nH | 14.6 mΩ |
| PS_3V3 | R162 | on the F.Cu/In1.Cu plate | none | 72 mm | 46.8 mΩ, 6.11 nH | 26.1 mΩ |
| PS_1V2 | R156 | on the F.Cu/In1.Cu plate | none | 52 mm | 39.0 mΩ, 5.28 nH | 22.7 mΩ |

The loop holds both nets' plates (the rail out, GND back), so its R is 1.7 to 2.3 times the DC solver's rail-only
resistance. Before Task 8b the loop read 33.1 mΩ, 4.40 nH on SOM_5V0 and 40.9 mΩ, 5.31 nH on PS_1V2: the load's
branch on SOM_5V0 and C56's GND island on PS_1V2 (six entries into the GND plates) are now copper of the model.

## Task 8b: the mixed ports

Before and after, the plane model at the sign-off load (e563304 is Task 8's state, with the three ports on the flat
300 pH branch). |Z| in mΩ; the verdict is the report's (`report.verdict`), the same before and after:

| Rail (Z_target) | Model | 100 kHz | 1 MHz | 10 MHz | 50 MHz | 100 MHz | Verdict |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SOM_5V0 (66.7 mΩ to 50 MHz) | e563304 | 8.04 | 5.82 | 30.98 | 145.76 | 293.36 | FAIL (145.8 mΩ at 50 MHz) |
| SOM_5V0 | now | 8.23 | 5.32 | 18.88 | 75.57 | 152.57 | FAIL (75.6 mΩ at 50 MHz) |
| PS_3V3 (165 mΩ to 100 MHz) | e563304 | 47.09 | 26.01 | 5.61 | 67.22 | 137.01 | NOT SIGNED OFF |
| PS_3V3 | now | 47.09 | 25.99 | 5.64 | 72.09 | 146.28 | NOT SIGNED OFF |
| PS_1V2 (120 mΩ to 100 MHz) | e563304 | 41.87 | 26.67 | 6.48 | 106.87 | 217.78 | FAIL (217.8 mΩ at 100 MHz) |
| PS_1V2 | now | 40.02 | 26.56 | 8.52 | 113.29 | 230.40 | FAIL (230.4 mΩ at 100 MHz) |

PS_3V3's NOT SIGNED OFF is its unconfirmed models and net class and its UNVALIDATED notes, not a relief port; its
|Z| is within the target up to 100 MHz in both.

The three ports (their vias' branch tied to one leg; the body strip is the two-pad part's pad-to-pad strip, which
Task 8b puts once on the tie of every island and mixed port, as on a vias port):

| Port (rail) | Its vias | Vias' branch | Path (the other net) | Path R | Path L | Entries | Body strip |
| --- | --- | --- | --- | --- | --- | --- | --- |
| J_SOM240_1 (SOM_5V0, load) | 5 GND vias | 20.1 pH | ISOM_5V0.1: 0.21 mm of SOM_5V0 copper on F.Cu | 0.073 mΩ | 17.3 pH | 3 | none (not a two-pad part) |
| C46 (PS_3V3) | 1 PS_3V3 via | 335.7 pH + strip | IGND.1: 13.1 mm of GND copper | 8.09 mΩ | 1.418 nH | 8 | 152.0 pH |
| C56 (PS_1V2) | 1 PS_1V2 via | 499.2 pH + strip | IGND.1: 30.0 mm of GND copper | 7.27 mΩ | 1.598 nH | 6 | 504.6 pH |

C56's GND search stopped at 16 mm (the cell budget), which can only make its L read high. The path ports with no
node (C115-C118, C244, C245, C12, C49) now carry their body strip on their tie as well (152.0 pH for C12 and C49);
their path R and L above are unchanged.

**J_SOM240_1 is in the relief form, so SOM_5V0 is not signed off on it.** Its SOM_5V0 pads C59, C60 and D60 reach
the F.Cu fill only through thermal spokes: copper within 1 mm of the plate that holds no SOM_5V0 via (its pads A59,
A60 and B60 sit on copper that does). Against FastHenry the plane model reads that form 31.4 % low
(path_mixed_rail_spokes) and 30.1 % low (the held-out path_mixed_rail_spokes_far), and no physical fix was found
(ruling R8.7). The run adds a CAUTION on the port, and `report.verdict` never gives such a rail PASS: NOT SIGNED OFF
with that reason, unless it fails. SOM_5V0 fails (75.6 mΩ at 50 MHz against 66.7 mΩ), and since the form reads low,
a model without the miss would read the load's loop higher, not lower. C46's and C56's GND tracks are the track
form, which the model holds within the gate (path_mixed_gnd_trace +5.18 %).

## SOM_5V0 (load J_SOM240_1, Z_target 66.7 mΩ to 50 MHz)

| f | Legacy | Plane model, e563304 | Plane model | Plane / legacy |
| --- | --- | --- | --- | --- |
| 100 kHz | 1.21 mΩ | 8.04 mΩ | 8.23 mΩ | 6.80 |
| 1 MHz | 4.10 mΩ | 5.82 mΩ | 5.32 mΩ | 1.30 |
| 10 MHz | 13.70 mΩ | 30.98 mΩ | 18.88 mΩ | 1.38 |
| 50 MHz | 67.36 mΩ | 145.76 mΩ | 75.57 mΩ | 1.12 |
| 100 MHz | 137.98 mΩ | 293.36 mΩ | 152.57 mΩ | 1.11 |

Both models are read at 50.0 MHz, a point of the plane run's sweep. The legacy model passed this rail, but only
because its own sweep has no point at 50 MHz: its last point in the band, 48.7 MHz, reads 65.5 mΩ, its first beyond,
50.12 MHz, 67.5 mΩ. At 50.0 MHz it reads 67.4 mΩ, 1 % over the target. The plane model fails it by 13 % (by a factor
2.2 before Task 8b, with the load on the flat 300 pH branch).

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
  C122, 3.3 to 5.4 mm away, four of them 47 µF) carry much of the current: Z_in is 5.97 − j5.67 mΩ at 100 kHz. At
  1 MHz they carry most of it and the ratio falls to 1.30.
- **10, 50 and 100 MHz: the load's own loop.** J_SOM240_1's SOM_5V0 pins join the F.Cu plate through thermal
  spokes, not vias. Until Task 8b its branch was the flat 300 pH default, which sat in series at the load and added
  jω × 300 pH: 18.8, 94 and 188 mΩ. Now it is a mixed path port: its five GND vias (20.1 pH) in series with the
  0.21 mm SOM_5V0 island of its relief pads (17.3 pH). With every element port shorted, the inductance at the load is
  191 to 196 pH from 10 to 100 MHz, and Z_in rises along about 240 pH, against the legacy model's 220 pH or so. The
  rest is placement: the decaps sit on the connector's side, each with its own path, where the legacy model has them
  all behind the bounding rectangle's 111 pH spreading term. The relief form reads low (Known limits, item 1).

## PS_3V3 (load U17, Z_target 165 mΩ to 100 MHz)

| f | Legacy | Plane model, e563304 | Plane model | Plane / legacy |
| --- | --- | --- | --- | --- |
| 100 kHz | 1.24 mΩ | 47.09 mΩ | 47.09 mΩ | 37.98 |
| 1 MHz | 5.88 mΩ | 26.01 mΩ | 25.99 mΩ | 4.42 |
| 10 MHz | 8.61 mΩ | 5.61 mΩ | 5.64 mΩ | 0.65 |
| 50 MHz | 63.16 mΩ | 67.22 mΩ | 72.09 mΩ | 1.14 |
| 100 MHz | 127.95 mΩ | 137.01 mΩ | 146.28 mΩ | 1.14 |

Path port: C12, 12.1 mm of PS_3V3 and 13.8 mm of GND copper, 16.7 mΩ, 2.88 nH, 2 entries. Its GND search stopped at
16 mm (the cell budget), which can only make its L read high. C46 is a mixed path port (section "Task 8b: the mixed
ports").

Why the curves differ:
- **100 kHz and 1 MHz: the plates' resistance.** R162 is 72 mm from U17 through 46.8 mΩ of plate, and the rail's 27.5
  µF of decaps cannot bypass that at 100 kHz, so Z_in is the plates and the regulator: 46.83 − j4.99 mΩ. At 1 MHz the
  decaps start to carry the current (23.1 − j11.9 mΩ).
- **10 MHz: spreading.** Most of the legacy model's 8.61 mΩ is its bounding rectangle's spreading term (j9.0 mΩ,
  143 pH from the node to the load). The plane model has the real plates instead, with eight decaps within 10 mm of
  U17 (C42, C43, C47, C50, C51, C58, C59, C62), each with its own loop to it. Its series dip is at 7.7 MHz (4.0 mΩ);
  the legacy model's is at 6.9 MHz (1.5 mΩ) and rises along its 143 pH from there.
- **50 and 100 MHz** are within 15 %. Above its dip the plane model rises along about 230 pH, the legacy model along
  about 204 pH (its 143 pH term and the decaps' mounting in parallel). With every element port shorted, the inductance
  at U17 is 207 pH in the plane model, 67 pH of it U17's own branch. Task 8b raised both (from 218 and 189 pH): C46's
  flat 300 pH branch is now its vias (488 pH with the body strip) in series with 1.42 nH of GND track, and the path
  port C12 carries its body strip.

## PS_1V2 (load U17, Z_target 120 mΩ to 100 MHz)

| f | Legacy | Plane model, e563304 | Plane model | Plane / legacy |
| --- | --- | --- | --- | --- |
| 100 kHz | 1.19 mΩ | 41.87 mΩ | 40.02 mΩ | 33.63 |
| 1 MHz | 7.58 mΩ | 26.67 mΩ | 26.56 mΩ | 3.50 |
| 10 MHz | 11.06 mΩ | 6.48 mΩ | 8.52 mΩ | 0.77 |
| 50 MHz | 36.30 mΩ | 106.87 mΩ | 113.29 mΩ | 3.12 |
| 100 MHz | 76.43 mΩ | 217.78 mΩ | 230.40 mΩ | 3.01 |

Path port: C49, 0.81 mm of PS_1V2 and 5.5 mm of GND copper, 1.21 mΩ, 260 pH, 7 entries. Bridge: the B.Cu GND plate
piece at (129, 86.8) mm joins the rest of the GND planes through 4.43 mm of copper (0.514 mΩ, 0.33 nH). C56 is a
mixed path port (section "Task 8b: the mixed ports").

The legacy model failed this rail at 5.95 MHz (121.2 mΩ, its regulator-to-decap anti-resonance). The plane model
reads 66.3 mΩ at that peak (4.5 MHz) and fails at 100 MHz instead (230.4 mΩ).

Why the curves differ:
- **100 kHz and 1 MHz: the plates' resistance.** R156 is 52 mm from U17 through 39.0 mΩ of plate (40.9 mΩ before
  C56's GND island joined the GND plates), and 5.6 µF of decaps cannot bypass it at 100 kHz: Z_in is 39.99 − j1.50
  mΩ. The same resistance damps the anti-resonance that failed the legacy curve.
- **10, 50 and 100 MHz: the load's own via loop.** U17's PS_1V2 pins reach the In6.Cu plate through their vias (nine
  nodes), a branch of 220 pH that sits in series with every decap and that the legacy model does not have. With every
  element port shorted, the inductance at U17 is 326 pH in the plane model (220 pH of it U17's branch; 304 pH before
  Task 8b, with C56 on the flat 300 pH branch); the legacy model has 16 pH there (its rectangle term), with each
  decap's mounting in its own ESL. That moves the decaps' series dip from 13.3 MHz (legacy, 2.7 mΩ) to 8.2 MHz (plane,
  7.0 mΩ; 9.2 MHz and 4.6 mΩ before Task 8b), followed by a small peak at 9.3 MHz (10.6 mΩ) where C56, now on 2.6 nH
  of vias and GND track, turns inductive: at 10 MHz the plane model is past its dip (7.43 + j4.17 mΩ) while the legacy
  model is still capacitive (3.86 − j10.37 mΩ). Above it the plane model rises along about 365 pH, against the legacy
  model's 120 pH or so.

## Plane modes

The first plane mode (marker M3) moves down on every rail: SOM_5V0 from 845 to 397 MHz, PS_3V3 from 1087 to 192 MHz,
PS_1V2 from 3974 to 597 MHz (587 MHz before Task 8b). The legacy model takes it as the first mode of the bounding
rectangle of one fill; the plane model as the first peak above 1 MHz of the board's self impedance at the load, over
the real plates of every cavity of the rail. All three are above f_max.

## Known limits that touch these rails

1. **The relief form reads low, and a rail that holds it is not signed off.** A mixed port whose other net's pads
   reach their plate only through a thermal relief (copper within 1 mm of the plate, no via of that net on it) is
   read 30 to 31 % low against FastHenry (path_mixed_rail_spokes −31.4 %, the held-out path_mixed_rail_spokes_far
   −30.1 %; `validation/test_plane_paths.py`), and no physical fix was found (copper-path Task 8b, ruling R8.7). The
   run flags such a port with a CAUTION that names the miss, and its rail is never PASS: NOT SIGNED OFF with that
   reason, unless it fails. On Kria that is J_SOM240_1, SOM_5V0's load, and SOM_5V0 fails its target. The track form
   (C46, C56) and pads on their own plate are within the gate. Until Task 8b these three ports kept the flat 300 pH
   default instead (the error went both ways: SOM_5V0 read high above 10 MHz, C46 and C56 read better than they
   are).
2. **Narrow-trace edge entries read up to about 15 to 17 % high on fine meshes.** Where a path is a trace narrower
   than the plate spacing, its entry into the plate spreads in 2D from a strip, which the sheet model does not resolve
   in 3D. The error is on the safe side (the path's L reads high).
3. **The full-wave check does not cover these rails yet.** It needs a rail pad and a GND pad of each port on the same
   layer. A 0R-link regulator has no GND pad, so the check refuses all three Kria rails: "R161 has no SOM_5V0 and GND
   pads on F.Cu: no full-wave port for it" (R162 and R156 the same). A part fed through traces only is not a port of
   the full-wave model either: where its pads reach no plate through a via within 10 mm (C56 on PS_1V2), it is left
   out as an open port. The sign-off of these rails is the 2D result. Whether the check will cover such parts is an
   open decision; this is how it behaves today.
4. **A rail whose modal model is not passive is swept with direct solves.** On SOM_5V0 and PS_3V3 the stitch runs'
   inductance (the via segments that join plates, with their near-field coupling) is not positive definite, so those
   two rails are swept with a direct solve at every frequency (slower, same physics), with a CAUTION note. The same
   cause skips the convergence mesh on all three rails, so each reports "not converged". PS_1V2 is modal (7 modes).
5. **Plate resistance below about 15 MHz is overestimated up to 1.5× where a plate is shared by two cavities**
   (SOM_5V0's In4.Cu and In6.Cu, PS_3V3's In2.Cu, In4.Cu and In6.Cu, PS_1V2's In6.Cu; an UNVALIDATED note on each). The
   low-frequency values above lean high.
6. **Rail copper with no GND plane facing it is not in the plane model** (an UNVALIDATED note each): all of SOM_5V0's
   and PS_3V3's B.Cu copper, and 2 to 5 % of the copper on other layers.

## Pours over a facing plane that the model treats as islands

A pour that the plane model does not take as a plate, but that a path island or a bridge carries, gets its
inductance from the path model (its facing copper, cell by cell), not from the plane solve. That is right for a pour
facing its own net or nothing, and approximate for one facing the other net's plane. On Kria no pour faces the other
net's plane over more than 1.7 mm²: the island and bridge pours are GND facing GND, and the only rail pour in an
island is PS_1V2's 0.43 mm² on In6.Cu, which faces nothing.

| Rail | Island | Layer | Pour | Faces GND | Faces the other net | Faces nothing |
| --- | --- | --- | --- | --- | --- | --- |
| SOM_5V0 | IGND.0 | F.Cu | 19.9 mm² | 19.9 (In1.Cu) | - | - |
| SOM_5V0 | IGND.0 | In1.Cu | 554.9 mm² | 530.7 (In3.Cu), 19.9 (F.Cu) | 1.68 (SOM_5V0 on F.Cu) | 2.66 |
| PS_3V3 | IGND.0 | F.Cu | 92.0 mm² | 92.0 (In1.Cu) | - | - |
| PS_3V3 | IGND.0 | In1.Cu | 794.5 mm² | 702.5 (In3.Cu), 92.0 (F.Cu) | - | - |
| PS_1V2 | IPS_1V2.0 | In6.Cu | 0.43 mm² | 0.01 (In5.Cu) | - | 0.42 |
| PS_1V2 | IGND.0 | B.Cu | 710.5 mm² | 701.2 (In5.Cu), 9.2 (In6.Cu) | 0.05 (PS_1V2 on In6.Cu) | 0.1 |
| PS_1V2 | BGND.0 (bridge) | In1.Cu | 201.8 mm² | 201.8 (In3.Cu) | - | - |
| PS_1V2 | BGND.0 (bridge) | In3.Cu | 205.0 mm² | 205.0 (In1.Cu, In5.Cu) | - | - |
| PS_1V2 | BGND.0 (bridge) | In5.Cu | 100.7 mm² | 100.6 (B.Cu, In3.Cu, In6.Cu) | 0.06 (PS_1V2 on In6.Cu) | - |
| PS_1V2 | BGND.0 (bridge) | B.Cu | 83.5 mm² | 83.4 (In5.Cu), 0.03 (In6.Cu) | 0.06 (PS_1V2 on In6.Cu) | 0.01 |

Areas in mm². A cell of an island or bridge counts as pour where it lies in a fill of the island's net on its layer;
what it faces is the nearest fill of either net on another layer at that point. The table was measured at 661014d,
before Task 8b: its three new islands (SOM_5V0's ISOM_5V0.1, J_SOM240_1's 0.21 mm of F.Cu copper; PS_3V3's and
PS_1V2's IGND.1, the GND tracks of C46 and C56) are not in it.
