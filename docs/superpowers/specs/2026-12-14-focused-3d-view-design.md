# Focused 3D net view: design

Date: 2026-12-14. Status: for Daniel's approval. Sign-off rules decided by Daniel 2026-12-15 (6.2, 6.4).

## 1. Intent

CopperEM shows DC IR drop and PDN results as 2D per-layer maps. 2D is the right tool for reading the drop across one
plane, but it hides what happens where current changes layers. Daniel wants a **focused 3D view**: pick one rail (and
optionally a region of the board) and see only that rail's copper, its reference (GND) copper, the vias between them
and the decaps on the rail, stacked in z with the z-axis exaggerated, with the *solved* current drawn on it.

The view exists to answer four questions an engineer can't answer quickly from 2D:

1. **Which vias are overloaded, and where does current climb the via stack?** (via current-density hotspots)
2. **Where does the return current flow?** (the GND side of the DC loop)
3. **Is each decap's mounting loop any good?** (pad, escape trace, via and plane cavity as one loop, with its pH)
4. **Is the rail plane really next to its reference, or several dielectrics away?** (plane cavities and stackup)

It is the "single 3D board view w/ layer peel" item from the approved feature list, scoped to one rail at a time.

Daniel chose (2026-12-14) to build both steps together:

- **Step 1:** the 3D view of what the engine already solves (DC via currents and limits, per-layer current density,
  stackup).
- **Step 2:** two engine additions so the view shows real numbers for (2) and (3): a **DC solve of the return net**
  and a **geometry-computed mounting inductance per decap**.

### Anti-goals (a failure even if it "works")

- **Drawing anything the solver did not compute.** No decorative "return current" arrows, no loop colours from a
  guess. Every colour, arrow and number in the 3D view traces to an engine result or to board geometry, and a result
  that is unvalidated or stale says so in the 3D view exactly as it does in 2D.
- A whole-board 3D render (the ~320 MB geometry problem, little added insight).
- A 3D view that stutters: an orbit that drops frames on a laptop GPU makes the tool feel cheap.
- Silently changing existing sign-off numbers. Step 2 changes IR-drop and Z(f) results; that must be visible (see 6.3
  and 6.4).

### Non-goals

- AC return current or AC field distribution (needs a field solver; M3 territory).
- Signal nets. Rails only (any net that has a DC rail setup).
- Editing the board from the 3D view.
- Exporting the 3D scene (STEP/glTF). Screenshot to PNG is in scope.

## 2. What exists today (checked in the code on main, 365c56b)

- `DcSolution` (engine/src/emsolver/dc/network.py) already holds per-layer current-density grids `j` (A/m per unit
  width), and `vias: list[ViaSegment]` with the current in every barrel segment between adjacent connected layers.
  `rpc.dc.result` returns them (`j_a_per_mm`, `vias` with `current_a` and `limit_a` from `findings.segment_limits_a`).
- The DC solve covers **only the rail net**. `Rail` has `net`, `source`, `sinks`; GND is never solved.
- `Stackup` (model.py) has copper and dielectric thicknesses in order and `z_between`/`z_center`.
- Decap ESL is `ESL_BY_PKG[pkg] + MOUNTING_L` (0.3 nH flat) in `pdn/decap_detect.py`, or a user-typed value. Nothing
  computes mounting inductance from layout. `Decap.esl` is per part, and a group of `n` parts is treated as identical.
- PDN is a single plane-pair cavity model (`pdn/cavity.py`) plus lumped decaps and VRM.
- The board renderer (app/src/board/renderer.ts) is a hand-written 2D WebGL2 renderer with earcut. No 3D library.
- `board.geometry` returns all copper of a layer; on 8-layer boards that is ~320 MB of JSON. The 3D view must not use
  it.

## 3. Approaches considered

| | Approach | Trade-off | Verdict |
|---|---|---|---|
| A | **three.js scene in a new "3D" tab**, fed by a new compact engine call that returns only the focused rail + its reference in a region | +1 dependency (MIT, ~170 kB gz); mature camera, depth sorting, instancing, picking | **Chosen** |
| B | Extend the existing 2D WebGL2 renderer to 3D | No dependency, but we would hand-write perspective camera, depth peeling for translucent sheets, cylinder instancing and 3D picking: lots of new code where bugs hide | Rejected: more risk for no user benefit |
| C | Render in the engine (PyVista/VTK) and stream images | Heavy sidecar (+100 MB), no smooth orbit, worse fit with the React shell | Rejected |

For Step 2, the mounting inductance can be computed by (i) a closed-form loop model from pad/via/plane geometry, or
(ii) a 3D quasi-static field solve (FastHenry-like) per decap. (i) is chosen for the product: instant, deterministic,
and accurate to the level the lumped PDN model can use; (ii) is used only offline as a validation reference if one is
available, otherwise published measured/solved values are used (see 6.4).

## 4. What Daniel sees

A **3D** tab next to Board / PDN / Classification. The 3D canvas is the largest element, like the Board tab (UI rules:
fixed docked shell, no page scroll, KiCad layer colours, dark background #001023).

```
+-- Rail [+3V3 v]  Region [Whole rail | From board box]  Z x[ 8 ]  Show: [x]Current [x]Return [x]Decap loops ---+
|                                                                                                  | Layers    |
|      F.Cu  ====C12==C14=========                <- KiCad colour edges, translucent sheets          | [x] F.Cu  |
|             ||  ||                               coloured by |J| (same colormap/legend as 2D)     | [x] In1 GND|
|      In1 GND =====================  <-- return J |                                                | [x] In2 3V3|
|             ||  ||   ## <- via barrel coloured by I / limit (%), top 5 labelled "via 41: 1.9 A (92 %)" |
|      In2 3V3 =====================                                                                 | [ ] B.Cu  |
|                  0.11 mm (FR-4)  <- dielectric gap labels                                           |           |
|  Legend (nonlinear %) | orbit/pan/zoom gizmo | Home | Top/Front/Iso                                 | Selection |
+--------------------------------------------------------------------------------------------------------------+
```

- **Rail picker**: rails that have a DC setup. The reference net is the rail's PDN `ref_net` (default GND).
- **Region**: whole rail (default), or a box. The Board tab gets a new **Region** tool (toolbar, key `R`): drag a box,
  then "Open in 3D" on its tag. "3D view of selection" (context menu) uses the selection's bounding box plus 2 mm.
  The region is in board mm and is stored with the project. *(Builder-check call: the Board tab had no box tool.)*
- **Copper sheets**: each copper layer carrying the rail or its reference in the region is a translucent sheet at its
  real z, coloured by |J| of that net (rail and return use the same scale so they compare directly). The sheet edge is
  drawn in the KiCad layer colour. Layers with no copper of the two nets in the region are not drawn but are counted in
  the dielectric gap label.
- **Z exaggeration** slider 1x to 50x (default chosen so the stack is about 1/4 of the region's width). Copper
  thickness is drawn at a minimum on-screen thickness so sheets stay visible.
- **Vias**: cylinders per barrel segment, rail vias and return vias, coloured by |I| / limit with a separate
  three-step scale (under 50 %, 50-80 %, over 80 %, over 100 % flashes the finding colour). The top 5 by % are
  labelled. Arrows on the barrel show current direction when "Current" is on.
- **Return current** ("Return" toggle): GND sheets coloured by the return |J|; return vias as above.
- **Decap loops** ("Decap loops" toggle): for each decap in the region, the loop path (pad, escape trace, via, down to
  the plane pair) drawn as a thin tube, labelled with its computed mounting inductance in pH, coloured against the
  best decap of the same group (green within 25 %, amber within 2x, red above).
- **Stackup and cavities**: dielectric gaps labelled with thickness and material. A rail plane whose nearest reference
  layer is not adjacent gets a finding (see 6.5) and the gap label turns amber.
- **Layer peel**: a Layers panel with a checkbox per drawn layer and click-a-sheet-to-hide; "Peel from top / bottom"
  buttons step one layer at a time.
- **Camera**: orbit (left drag), pan (middle or Shift drag), zoom at cursor (wheel), Home fits the region, preset views
  Top / Front / Iso. Double-click a via, sheet or decap to select it; the selection shows in the right panel like 2D
  (via: segment currents and limits; decap: L breakdown; sheet: layer, net, max J). Selection cross-probes to the Board
  tab (and to KiCad through the bridge, where it already works for 2D).
- **Hover** shows a tooltip with the value under the cursor (J on a sheet, I on a via).
- **Stale / unvalidated**: the same STALE banner and validation status as the Board tab; if the DC result is stale the
  current colouring is greyed out with "re-run to update", geometry still shows.
- **Save image**: PNG of the canvas with legend.
- Before a DC run, the tab shows the geometry (sheets, vias, decaps) uncoloured with "Run DC to see current".

## 5. Architecture

### 5.1 Engine call `view3d.scene`

New RPC (documented in docs/rpc.md):

`view3d.scene {path, rail, region_mm?: [x0, y0, x1, y1], job_id?}` returns:

- `stackup`: copper layers (name, z_top_mm, thickness_mm) and dielectrics (thickness_mm, material, eps_r) in order.
- `layers`: for each copper layer that has rail or reference copper in the region: per net, outline rings in mm,
  **clipped to the region and simplified** (shapely `simplify` with tolerance tied to the region size, never coarser
  than 0.05 mm), plus the |J| grid clipped to the region and downsampled to at most 512 x 512 cells per layer,
  base64 float32 like `j_a_per_mm`.
- `vias`: rail and reference via barrels in the region: position, drill, segments (from/to layer, z range, current,
  limit) when a DC result is given.
- `decaps`: decaps of the rail in the region: refs, pad rings, loop path polyline in 3D, mounting L breakdown
  (6.4).
- `findings` relevant to the region (via over limit, non-adjacent reference).
- `bytes_estimate`; the call refuses with a clear message (and the app asks for a smaller region) above a cap of
  **25 MB** of encoded payload.

The engine computes everything from the stored board and the DC result named by `job_id`; the app does not combine
arrays itself, so the 3D view and the report always agree.

### 5.2 App

- `three` added as a dependency (pinned exact version, MIT, listed in THIRD_PARTY_NOTICES).
- New `app/src/view3d/`: `Scene3D.tsx` (tab), `scene.ts` (pure: RPC payload to three.js meshes, unit-tested without a
  GPU), `controls.ts` (orbit/pan/zoom with the same feel as the 2D camera), `pick.ts`, overlays reused from
  `board/overlays` where they fit (Legend, Tooltip).
- Sheets: earcut triangulation of the clipped rings (already a dependency), |J| as a texture with the existing
  colormaps (`board/colormaps.ts`) and the same nonlinear % legend.
- Vias: one `InstancedMesh` of cylinders for all segments.
- Translucency: sheets drawn back-to-front by z with depth write off; vias and loops opaque.
- Store: `view3d` slice (rail, region, z scale, toggles, peeled layers), saved with the project.
- Performance budget: under 300 k triangles in a typical focused scene; 60 fps orbit at 1920x1080 on an integrated
  GPU; first frame under 1.5 s after the scene payload arrives.

## 6. Engine additions (Step 2)

### 6.1 Return-net DC solve

For each rail with a DC setup, the engine also solves the reference net as a DC network with the **same** solver
(`solve_dc_once`):

- Source: the rail source part's pads on the reference net (the VRM's GND pins). Sinks: each rail load's pads on the
  reference net, drawing the same current as on the rail side.
- If a load or the source has no pad on the reference net, the return solve for that rail is not run and a warning
  says which part (no guessing a return pin).
- Mesh convergence is checked exactly as for the rail (same `run_dc` loop), so the return result has its own
  convergence line in Run quality.
- If "Include GND return in budget" is on and the return solve can't run, the rail is **NOT SIGNED OFF** with the
  reason; it never falls back silently to the rail drop alone. *(Builder-check call.)*
- Run time: the return solve runs in the same DC job as its rail and reuses its refinement loop. Target: the DC job
  takes at most 2x today's time on the 8-layer example; if it takes longer, the builder factorizes the GND matrix once
  per mesh size and solves all rails' returns as multiple right-hand sides. *(Builder-check call.)*
- Results: GND potential rise at each load (`gnd_rise_v` per load, per pad), return J grids, return via segment
  currents and limits.

### 6.2 Multiple rails sharing GND (decided by Daniel 2026-12-15: own return only)

A rail's sign-off uses **only its own return current**: each rail stays independent, so editing one rail never stales
another, and one rail can be signed off without every rail being set up.

The combined GND rise from all rails is still reported, as information and not as part of any rail's budget. The DC
network is linear, so the combined rise is the sum of each rail's return solution (rails that have a current, not
stale, return result; the finding lists which rails were included and which were missing or stale). Grids of
different mesh sizes are summed after resampling to the finest. It appears as a board-level finding
`GND_RISE_COMBINED` when the combined rise at a load exceeds 50 % of that rail's budget, and in the 3D view's
"Return: this rail / all rails" switch.

### 6.3 Effect on IR-drop sign-off (changes existing numbers)

The load's real supply is `V_rail(load) - V_gnd(load)`. With the return solve, the reported drop per load becomes
`rail drop + GND rise from this rail's own return`, and the budget applies to that sum. The Setup tab gets a per-project switch
"Include GND return in budget" that defaults to **on for new projects** and **off for projects saved before this
version** (opening an old project shows a one-time note with both numbers). The report states which mode was used.
Findings for loads that pass on rail drop alone but fail with GND rise get their own finding text that names the GND
contribution.

### 6.4 Decap mounting inductance from geometry

For each decap on a rail with a PDN setup, the engine finds its mounting geometry:

- the two pads (rail and reference), their layer (top or bottom);
- the escape path from each pad to its via(s): tracks and arcs of that net that touch the pad, followed until a via
  that reaches the rail plane (or reference plane) layer; a via inside the pad (via-in-pad) is a zero-length escape;
  vias within the pad's own copper shape count; path search stops at 10 mm (beyond that, the decap is reported as
  "not locally connected" and keeps the default ESL);
- the plane pair the loop closes through: the rail plane layer and the reference layer used by the PDN cavity
  (`pdn.plane`), and their depth from the mounting layer.

Mounting inductance is the closed-form loop model used in PI practice (sum of three parts, each with its formula and
source shown in the decap's "why"):

1. **Surface loop** above the first plane: pads + escape traces + capacitor body, as a rectangular loop of length =
   pad-to-via path, height = depth from mounting layer to the nearest of the two planes, width = escape trace or pad
   width (partial-inductance / parallel-plate approximation).
2. **Via pair** through the dielectric down to the cavity: `L = (mu0 * h / pi) * ln(s / r)` per rail/reference via
   pair (h = via length to the far plane of the pair, s = pitch, r = barrel radius), with multiple vias per pad
   combined in parallel including mutual coupling.
3. The loop **stops at the plane pair**. Spreading inductance from the decap's position to the load is *not*
   modelled: today's PDN lumps every decap at one node, so decap position has no effect on Z(f). Per-decap spreading
   needs a multi-port cavity model and is out of scope here (noted as a limit in the report and in the decap's "why").
   *(Builder-check call.)*

The builder must cite the formula sources in the code and in the report (e.g. Novak's bypass-capacitor mounting
inductance papers, Swaminathan & Engin "Power Integrity Modeling and Design"), and validate:

- at least 3 canonical geometries (via-in-pad, short escape, long escape with one via each) against an independent
  number: a 3D quasi-static solve (FastHenry if it can be run here) or published solved/measured values, with the
  agreement stated in the validation table (target within 20 %);
- the result moves the right way under each parameter (longer escape, thicker top dielectric, wider via spacing raise
  L; more vias lower it).

Use in the PDN model:

- A decap's ESL becomes `ESL_body(pkg or datasheet) + L_mount(computed)` (decided by Daniel 2026-12-15). The
  body ESL is confirmed as today (datasheet or user); the package-table body ESL is a default and stays unconfirmed.
  The computed mounting L counts as **confirmed** for the PASS verdict only while the mounting-L validation cases
  pass (the validation table records it; if they fail, computed L is unconfirmed and the report says why). A user-typed or datasheet-confirmed **total** ESL still wins (and the UI shows the computed mount for
  comparison). The flat 0.3 nH default is used only when the geometry can't be computed, with a warning.
- Groups: parts in a group may now have different L. The group keeps its identity in the UI; the engine evaluates it
  as `n` parts in parallel with their individual L (exact parallel sum), not one shared ESL.
- Like 6.3, this changes Z(f) for existing projects. Projects saved before this version keep the flat default until
  the user clicks "Use computed mounting L" (one-time note with both Z peaks); new projects use computed L.
- The ESL uncertainty corners (`ESL_CORNERS`) still apply on top.

### 6.5 New findings

- `VIA_OVER_LIMIT` already exists; it now also covers return vias.
- `GND_RISE` : load fails the budget only because of GND rise (6.3).
- `DECAP_LOOP_HIGH`: a decap's mounting L is over 2x the best decap of its group, with the dominant part named (escape
  length, via count, depth) and the fix ("move the via into or next to the pad", "add a second via", "mount on the
  side nearer the plane pair").
- `PLANE_NOT_ADJACENT`: the rail plane's nearest reference layer is not the adjacent copper layer, with the
  dielectric thickness between them.

Each has a "why" and a fix, as all findings do.

## 7. Testing and validation

- Engine (pytest): return solve on an analytic case (uniform strip: GND rise = I * R exactly, within 1 %); superposition
  of two rails equals a joint solve; missing reference pad raises the named warning; mounting-L canonical cases and
  monotonicity (6.4); `view3d.scene` clipping, simplification tolerance, 25 MB cap, determinism (same input, same bytes).
- Old-project compatibility: a project saved by the current version opens with both switches off and gives today's
  numbers bit for bit.
- App (vitest): `scene.ts` payload-to-mesh (triangle counts, instance counts, colours from colormap, z order), store
  slice save/load, controls math.
- e2e (Playwright, fake transport): tab opens, toggles, peel, selection cross-probe to Board tab, stale banner;
  screenshot comparisons at 1920x1080. Desktop e2e: one step that opens the 3D tab on the example board.
- Performance check on the 8-layer example board: scene payload size and time, first frame, frame time while orbiting.

## 8. Calls left to the builder

- Exact three.js version and controls implementation (OrbitControls vs own), as long as the feel matches 2D.
- Simplification tolerances and downsampling details within the limits above.
- Via cylinder tessellation and minimum on-screen sheet thickness.
- File layout inside `app/src/view3d/` and engine module names (`dc/return.py`, `pdn/mounting.py` suggested).
- Exact colours for the via % scale and loop rating, within the existing theme tokens.
