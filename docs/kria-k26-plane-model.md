# Kria K26 on the plane model

The Kria K26 devboard (`examples/kria-k26`, Antmicro, 8 layers) is CopperEM's real-board fixture. Until the
copper-path ports work, none of its three rails ran on the plane model: each regulator is a 0R link (R161, R162,
R156) whose pads reach the planes only through copper the plane model did not hold, so the regulator was left out and
the rail fell back to the legacy lumped model. Eight decaps were left out the same way.

Now every regulator and every decap of the three rails is a port of the plane model, and the reference
(`engine/tests/data/kria_k26_reference.json`) is the plane model's. This page compares each rail with the legacy
model and says why the two differ.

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

| Rail | Left out before | Connected now | Still a flat 300 pH branch |
| --- | --- | --- | --- |
| SOM_5V0 | R161; C115, C116, C117, C118, C244, C245 | R161 on its plate; the six through path islands | J_SOM240_1 |
| PS_3V3 | R162; C12 | R162 on its plate; C12 through path islands | C46 |
| PS_1V2 | R156; C49 | R156 on its plate; C49 through path islands; a GND plate piece through a bridge | C56 |

"Left out before" is the plane model before this work (commit 02d53cd), which then ran the whole rail on the legacy
model. "Still a flat 300 pH branch" is a port that is in the plane model but whose branch is not computed from its
copper (see Known limits, item 1).

Each regulator link lies on the F.Cu rail pour, which is the rail plate of the F.Cu/In1.Cu cavity. Its rail pad is a
node of that plate with a zero branch, so it has no path R or L of its own: the regulator's element sits across the
F.Cu/In1.Cu cavity at its pad. What lies between the regulator and the load is the plates. "Loop" is the regulator's
port to the load's port through the plates (Z_board at 100 kHz, R and L); "DC" is the DC solver's resistance of the
rail's copper alone from the regulator to the load (1 A drawn at the load):

| Rail | Regulator | Connection | Path R, L | Distance to load | Loop R, L | DC, rail only |
| --- | --- | --- | --- | --- | --- | --- |
| SOM_5V0 | R161 | on the F.Cu/In1.Cu plate | none | 78 mm | 33.1 mΩ, 4.40 nH | 14.6 mΩ |
| PS_3V3 | R162 | on the F.Cu/In1.Cu plate | none | 72 mm | 46.8 mΩ, 6.11 nH | 26.1 mΩ |
| PS_1V2 | R156 | on the F.Cu/In1.Cu plate | none | 52 mm | 40.9 mΩ, 5.31 nH | 22.7 mΩ |

The loop holds both nets' plates (the rail out, GND back), so its R is 1.8 to 2.3 times the DC solver's rail-only
resistance.

## SOM_5V0 (load J_SOM240_1, Z_target 66.7 mΩ to 50 MHz)

| f | Legacy | Plane model | Plane / legacy |
| --- | --- | --- | --- |
| 100 kHz | 1.21 mΩ | 8.04 mΩ | 6.66 |
| 1 MHz | 4.10 mΩ | 5.82 mΩ | 1.42 |
| 10 MHz | 13.70 mΩ | 30.98 mΩ | 2.26 |
| 50 MHz | 67.36 mΩ | 145.76 mΩ | 2.16 |
| 100 MHz | 137.98 mΩ | 293.36 mΩ | 2.13 |

Both models are read at 50.0 MHz, a point of the plane run's sweep. The legacy model passed this rail, but only
because its own sweep has no point at 50 MHz: its last point in the band, 48.7 MHz, reads 65.5 mΩ, its first beyond,
50.12 MHz, 67.5 mΩ. At 50.0 MHz it reads 67.4 mΩ, 1 % over the target. The plane model fails it by a factor 2.2.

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
  C122, 3.3 to 5.4 mm away, four of them 47 µF) carry much of the current: Z_in is 5.84 − j5.52 mΩ at 100 kHz. At
  1 MHz they carry most of it and the ratio falls to 1.42.
- **10, 50 and 100 MHz: the load's flat branch.** J_SOM240_1's SOM_5V0 pins join the F.Cu plate through thermal
  spokes, not vias, so its branch is the flat 300 pH default (Known limits, item 1). A flat branch sits in series at
  the load, so it adds exactly jω × 300 pH: 18.8, 94 and 188 mΩ. Without it Z_in would be 13.5, 51.6 and 104.9 mΩ,
  0.99, 0.77 and 0.76 of the legacy model. The rest is placement: the decaps sit on the connector's side, each with
  its own path, where the legacy model has them all behind the bounding rectangle's 111 pH spreading term.

## PS_3V3 (load U17, Z_target 165 mΩ to 100 MHz)

| f | Legacy | Plane model | Plane / legacy |
| --- | --- | --- | --- |
| 100 kHz | 1.24 mΩ | 47.09 mΩ | 37.97 |
| 1 MHz | 5.88 mΩ | 26.01 mΩ | 4.42 |
| 10 MHz | 8.61 mΩ | 5.61 mΩ | 0.65 |
| 50 MHz | 63.16 mΩ | 67.22 mΩ | 1.06 |
| 100 MHz | 127.95 mΩ | 137.01 mΩ | 1.07 |

Path port: C12, 12.1 mm of PS_3V3 and 13.8 mm of GND copper, 16.7 mΩ, 2.88 nH, 2 entries. Its GND search stopped at
16 mm (the cell budget), which can only make its L read high.

Why the curves differ:
- **100 kHz and 1 MHz: the plates' resistance.** R162 is 72 mm from U17 through 46.8 mΩ of plate, and the rail's 27.5
  µF of decaps cannot bypass that at 100 kHz, so Z_in is the plates and the regulator: 46.83 − j4.99 mΩ. At 1 MHz the
  decaps start to carry the current (23.1 − j11.9 mΩ).
- **10 MHz: spreading.** Most of the legacy model's 8.61 mΩ is its bounding rectangle's spreading term (j9.0 mΩ,
  143 pH from the node to the load). The plane model has the real plates instead, with eight decaps within 10 mm of
  U17 (C42, C43, C47, C50, C51, C58, C59, C62), each with its own loop to it. Its series dip is at 7.7 MHz (4.1 mΩ);
  the legacy model's is at 6.9 MHz (1.5 mΩ) and rises along its 143 pH from there.
- **50 and 100 MHz** are within 10 %. Above its dip the plane model rises along about 218 pH, the legacy model along
  about 204 pH (its 143 pH term and the decaps' mounting in parallel). With every element port shorted, the inductance
  at U17 is 189 pH in the plane model, 67 pH of it U17's own branch.

## PS_1V2 (load U17, Z_target 120 mΩ to 100 MHz)

| f | Legacy | Plane model | Plane / legacy |
| --- | --- | --- | --- |
| 100 kHz | 1.19 mΩ | 41.87 mΩ | 35.22 |
| 1 MHz | 7.58 mΩ | 26.67 mΩ | 3.52 |
| 10 MHz | 11.06 mΩ | 6.48 mΩ | 0.59 |
| 50 MHz | 36.30 mΩ | 106.87 mΩ | 2.94 |
| 100 MHz | 76.43 mΩ | 217.78 mΩ | 2.85 |

Path port: C49, 0.81 mm of PS_1V2 and 5.5 mm of GND copper, 1.21 mΩ, 260 pH, 7 entries. Bridge: the B.Cu GND plate
piece at (129, 86.8) mm joins the rest of the GND planes through 4.43 mm of copper (0.514 mΩ, 0.33 nH).

The legacy model failed this rail at 5.95 MHz (121.2 mΩ, its regulator-to-decap anti-resonance). The plane model
reads 67.5 mΩ at that peak (4.5 MHz) and fails at 100 MHz instead (217.8 mΩ).

Why the curves differ:
- **100 kHz and 1 MHz: the plates' resistance.** R156 is 52 mm from U17 through 40.9 mΩ of plate, and 5.6 µF of decaps
  cannot bypass it at 100 kHz: Z_in is 41.83 − j1.97 mΩ. The same resistance damps the anti-resonance that failed
  the legacy curve.
- **10, 50 and 100 MHz: the load's own via loop.** U17's PS_1V2 pins reach the In6.Cu plate through their vias (nine
  nodes), a branch of 220 pH that sits in series with every decap and that the legacy model does not have. With every
  element port shorted, the inductance at U17 is 304 pH in the plane model (220 pH of it U17's branch); the legacy
  model has 16 pH there (its rectangle term), with each decap's mounting in its own ESL. That moves the decaps' series
  dip from 13.3 MHz (legacy, 2.7 mΩ) to 9.2 MHz (plane, 4.6 mΩ): at 10 MHz the plane model is just past its dip
  (4.11 + j5.01 mΩ) while the legacy model is still capacitive (3.86 − j10.37 mΩ). Above it the plane model rises
  along about 340 pH, against the legacy model's 120 pH or so.

## Plane modes

The first plane mode (marker M3) moves down on every rail: SOM_5V0 from 845 to 397 MHz, PS_3V3 from 1087 to 192 MHz,
PS_1V2 from 3974 to 587 MHz. The legacy model takes it as the first mode of the bounding rectangle of one fill; the
plane model as the first peak above 1 MHz of the board's self impedance at the load, over the real plates of every
cavity of the rail. All three are above f_max.

## Known limits that touch these rails

1. **Ports with vias on one net and copper paths on the other keep the flat 300 pH branch.** J_SOM240_1 (SOM_5V0's
   load) has GND vias, but its SOM_5V0 pins reach the F.Cu plate only through thermal spokes. C46 (PS_3V3) and C56
   (PS_1V2) have a rail via, but their GND pads reach a GND plate only through traces. The plane model computes a
   branch only from vias, and searches copper paths only for a port with no via, so these three ports keep the flat
   300 pH default with a CAUTION note. The error goes both ways. An island search on their copper (a trial, not used
   by the run) gives about 44 pH for J_SOM240_1, so SOM_5V0 above 10 MHz reads high. It gives about 2.3 nH for C46
   and 1.9 nH for C56 (C56's GND pad reaches the plate through about 32 mm of trace), so those two decaps read better
   than they are: with 300 pH they show among the best-connected decaps of their rails.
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
what it faces is the nearest fill of either net on another layer at that point.
