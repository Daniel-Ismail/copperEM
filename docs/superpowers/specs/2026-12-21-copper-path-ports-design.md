# Ports fed through copper outside the plane model — design addendum

Addendum to `2026-12-18-pdn-plane-solver-design.md` (the plane model, §4 ports and branches). Same branch
(`pdn-planes`, PR 7). Decided by Daniel on 2026-12-21: real boards' trace-fed regulators and decaps are modelled
properly in this PR ("Fix it properly before merging": model the copper path from regulator and caps to the planes,
trace R and L, checked against FastHenry).

## Why

Main's Kria K26 devboard (Antmicro, 8 layers, 804 nets) is the first real board through the plane model. On every one
of its three rails the regulator (a 0R link at the buck output) is left out of the plane model, so the curve has no
VRM: PS_1V2 reads 0.30 Ω at 100 kHz where the regulator should hold it at a few mΩ. SOM_5V0 also loses 6 of its 11
decaps, PS_3V3 one, PS_1V2 one. Two causes, measured on the board:

1. **Pads on the plate.** The regulator link's rail pad (R161.2, R162.2, R156.2) lies on the F.Cu rail pour, which
   is the rail plate of the F.Cu/In1.Cu cavity: distance 0.0 mm. The plane model only connects a part through vias
   (find_ports: "no via from its pads reaches a cavity within 10 mm"), so a part soldered straight onto an outer-layer
   plate is "not locally connected". Outer-layer pours used as planes are common on real boards; the demo board has
   none, which is why nothing caught it.
2. **Copper the plane model does not hold.** Some parts reach a cavity only through copper the plane model leaves
   out: tracks, rail pours with no GND facing them ("4 % of SOM_5V0 copper on In6.Cu has no GND plane facing it"),
   vias that land on rail copper outside the GND overlap ("C115 is not over a SOM_5V0/GND cavity: its vias meet the
   planes where they do not overlap"), connector pads joined to the plate by 0.3 mm spokes (J_SOM240_1).

Until this lands, wave 4's safety net stands: a rail whose regulator is not in the plane model runs on the legacy
model with a note. It stays afterwards for the cases this design still cannot connect.

## Goals

- No part of a rail is dropped because it reaches the planes through copper the plane model does not mesh: it is
  connected through that copper, with its resistance and inductance.
- Every connection is visible: each port says how it reaches the planes (vias, on the plate, or a copper path with its
  length, R and L), in the RPC, the report and the notes.
- Checked against FastHenry (inductance) and closed-form resistance, with gates like the mounting model's.
- The Kria board runs on the plane model with all three regulators and every decap connected; its reference is
  regenerated on the plane model with a before/after table against the legacy model.

## Non-goals

- Meshing traces inside the 2D plane model (sub-millimetre features would blow the mesh up). The copper outside the
  plane model is a separate, resistive-inductive network, reduced onto its terminals (the parts' pads and its entry
  points into the plane model), jointly for all the parts that share it.
- Signal-integrity effects of the path (its own resonance, coupling to other nets): the path is lumped. It is short
  against a wavelength up to f_max on any sane board (20 mm is λ/15 at 1 GHz in FR-4); the notes say so where a path is
  longer than λ/10 at f_max.

## Approach (my calls; the alternatives and why not)

**A. A pad on a plate is a node of the plate.** find_ports: a rail pad of the part whose copper layer is a cavity's
rail plate and that lies on that plate inside the cavity's overlap (within PAD_ON_PLATE_TOL = 0.05 mm of `poly`)
gives a node at the pad's centre on that cavity, with no via. The branch keeps the existing near-plate logic: the
part's near plate is its own layer's plate, so its attached vias are the reference net's (the same frame as a
bottom-side part over a reference-net near plate today: branch.py module docstring), and a part with no reference pad
(a 0R link carrying the regulator) has a zero rail-side branch: the regulator's element (its R and L) is attached
between the plate node and the reference plate under it. Same for a reference pad on a reference plate.

**B. A copper-path branch for the rest.** A port whose pads have neither (no via to a cavity within 10 mm, no pad on
a plate), or whose vias meet the planes outside the overlap, is connected through the rail net's copper that the plane
model does not hold:

- *Network.* The DC solver's cut-cell network (dc/grid.py, dc/network.py, dc/vias.py) on the rail net's copper with the
  plane model's plates cut out: every layer's tracks, arcs, pads and fills minus each cavity's `poly` on that cavity's
  rail layer, plus via barrels. Its boundary is where that copper meets the plane model: cells adjacent to a plate's
  `poly` on the plate's layer, and via barrels the plane model attaches (inside an overlap).
- *Shared copper is solved jointly (my call).* A **path island** is a connected piece of that copper. Its terminals
  are the rail-pad tie of every port whose pads sit on it, plus its entry points (below). The island is reduced onto
  all its terminals at once: the R network and the L network each by a Schur complement onto the terminals, combined
  in a terminal-referenced form as Z_R(f) + jω Z_L. Solving one port at a time with the others' copper floating would
  hand every part its own full copy of the shared copper: N parts on one trace would see Z_shared / N where physics
  has Z_shared in series with all of them, which is optimistic, the unsafe direction. Kria has this: C115-C118 sit
  within 4.5 mm of each other on one F.Cu GND island. network.py's port system ([W -T; T^T 0], one dense solve per
  frequency) gains each island as an admittance block between its port ties and its entry columns (a modified-nodal
  extension); a port on no island keeps today's branches unchanged.
- *R.* One solve with the copper's sheet conductance (σ t per layer, as the DC solve) and via-barrel conductances:
  R_path at DC. Above the copper's skin frequency the plates' rule (the same R(f) the plane model gives its plates,
  §4) scales it.
- *L.* A second solve on the same network with each cell's weight the loop inductance per square of that copper over
  the copper that carries its closing current: μ0 · h_ret · F, h_ret the distance (stackup z) from that layer to the
  nearest other layer with copper of the rail or the reference net at that cell's XY, above or below (the closing
  current flows on whichever plane faces it: a GND trace on F.Cu over the In1.Cu GND plane closes on In1.Cu, a rail
  trace over a GND plane on the GND plane; my call). A cell with no such copper over or under it takes h_ret = the
  distance to the farthest copper layer, the conservative end, and its island gets a CAUTION note ("path copper with
  no plane facing it: its inductance is approximate"). F the microstrip fringing factor of a strip of the local copper width w at
  height h_ret (F = L'_microstrip(w, h_ret) · w / (μ0 h_ret), → 1 for w ≫ h_ret; Hammerstad-Jensen with ε_r = 1),
  via barrels their partial self inductance (the mounting model's formula) → L_path. Why one network for both: in
  the parallel-plate picture a sheet current K stores μ0 h |K|²/2 per area as it dissipates |K|²/(2σt), so both are
  the same quadratic form with different weights, and each solve gives its own minimum-energy split (the inductive one
  is the one that matters above a few kHz).
- *Attachment.* The island attaches to the plane model at the boundary nodes that carry the inductive solve's
  current (all its ports driven together), each a plane column: nodes under PATH_MIN_SHARE = 5 % of the current are
  folded into their nearest kept one, at most PATH_MAX_NODES = 8 per island. The element (decap, regulator) or the
  load sits at its port's tie as today. The existing mounting branch of the part's own pads (escape, vias to the near
  plate) is replaced by the island, which contains that copper.
- *Return.* The path's L already holds its return (the loop over the copper facing it). The part's reference pads
  keep today's rule (their vias to the reference plate); reference pads that are themselves off the reference planes
  get the same island treatment on the reference net, with the same h_ret rule (the Kria decaps next to J_SOM240_1:
  rail pad on the F.Cu plate, GND pad on F.Cu GND copper whose vias reach In1.Cu GND 1.5-3.4 mm outside the overlap).
- *When it fails.* No boundary reachable from the port's pads (the copper never meets the plane model), or a singular
  network: the part keeps today's handling with its note (left out; a regulator → wave 4's legacy rail), and the note
  says which copper was searched.

Alternatives considered:
- *Extend the 2D mesh to all rail copper, pairing copper that has no adjacent reference with the nearest reference
  layer further away.* Closest to a full ADS layout solve, but tracks of 0.1-0.4 mm need h ≈ 0.05 mm: the Kria rails
  would go from 3-6 k unknowns to several hundred thousand. Kept as the route for pours with a far reference if the
  path branch proves too coarse for them (gate below).
- *A graph shortest path over tracks.* Cheap, but wrong for pours and for parallel paths (several vias, a pour island),
  which is exactly the Kria SOM_5V0 case (14 vias on an 11 mm² island).

## Validation (gates; the plane model is "validated" only when they pass, as for the mounting model)

- **Pad on a plate:** validation case 1's rectangle with both ports as pads on the plate instead of vias: Z11/Z21
  against the analytic modal sum, same tolerances as case 1.
- **Path R:** a straight strip and an L against closed form (ρ l / (w t), the corner's counted squares), a strip into
  a pour with 4 vias against FastHenry's DC resistance of the same copper: within 2 %.
- **Path L against FastHenry** (tools/fasthenry, validation/fasthenry/make_cases.py, new cases): a straight trace over
  a plane (w 0.2/0.5/2 mm, h 0.1/0.2/0.4 mm, 20 mm long); an L-shaped trace ending on a via into an inner plate; a
  5 × 10 mm pour island fed at one end and leaving through 4 vias; a trace on a layer whose reference is two layers
  away; two decaps sharing one trace to the plate (the joint-island case). What is compared: the whole chain, the loop
  inductance at the part's pads of path + entry shares + plates, as validation case 5 does for the mounting model
  (ruling R20.5), so the attachment (PATH_MIN_SHARE, PATH_MAX_NODES) is tested too, not only the path. Gate: each case
  within 15 %, mean |error| within 8 %.
- **End to end:** a synthetic board whose regulator reaches its plate through a 20 mm trace: |Z_in| at 100 kHz equals
  R_vrm + R_path + the plate's DC path within 5 %; below 1 MHz the 2D Z_in matches a lumped chain built by hand from
  the same numbers (R_vrm + jω L_vrm + R_path + jω L_path + the plate's DC R, in parallel with the decaps' circuits)
  within 10 %. Not the legacy curve: the legacy model has no path or plate resistance and stays untouched as the
  "before" curve (main spec), so on a board where a trace carries the regulator the two differ at low frequency by
  design.
- **Kria:** all three regulators and every decap of the three rails in the port matrix (no fallback); the reference
  regenerated on the plane model with a table against the legacy model (|Z| at 100 kHz, 1, 10, 50, 100 MHz; path R and
  L of each regulator), the differences explained: path and plate R at low frequency, placement and spreading above a
  few MHz.
- **Kria convergence check:** today the h/2 mesh is skipped on all three Kria rails ("the near-field correction leaves
  the stitch runs' inductance not positive definite"). Found, fixed, and the check runs on Kria; if it cannot be fixed
  in this PR, the result says "convergence not checked" as it does now and the PR says why.

## Output

- `ports[]` (RPC `pdn.run`, report): `connection` `"vias"` / `"on_plate"` / `"path"`, and for a path `path_mm` (the
  inductive solve's current-weighted length), `path_r_ohm` and `path_l_h` (that port's own driving-point path, the
  island's other ports open), `entries` (count) and `shared_with` (the other ports on its island). Notes: one INFO line per
  path ("R156 reaches the F.Cu/In1.Cu plate on its pad"; "C115 reaches the In6.Cu plate through 6.3 mm of copper: 4.1
  mΩ, 2.3 nH"), CAUTION where a path is longer than λ/10 at f_max.
- App: the port selector's tooltip and the decap table show the connection; no new panel.
- Effectiveness: a decap on a path gets its L_eff with the path included (it is in Z).

## Cost

Island reductions run once per island per board (cached with the plane entry: they depend on geometry only), on small regions
of the DC grid: expected well under a second each. Kria's three rails today take 31 s, 64 s and 2 s on the plane
model; the target is no worse than 1.3× that with paths.

## Left to the builder

The cut-cell boundary construction, the per-cell h_ret lookup, how the DC solver's code is shared rather than copied,
the test boards' builders, the FastHenry case geometry within the list above.
