# PDN plane model like ADS: 2D plane-pair field solver + openEMS full-wave check

Date: 2026-12-18. Status: draft for Daniel's approval. Approach chosen by Daniel 2026-12-18 09:01Z: **both**: a fast
2D plane-pair field solver on every PDN run, and an openEMS full-wave (FDTD) check on the same ports. Builder check
done 2026-12-18; its points are settled below (my calls marked **[call]**); the sign-off rule with full-wave results
is Daniel's (§7.3).

## 1. Intent

Today CopperEM's PDN Z(f) puts every decap on one node and models the power/ground plane pair as the bounding
rectangle of the rail's largest pour (analytic cavity modal sum, `pdn/cavity.py`, `pdn/run.py`). That is fine to the
low tens of MHz, but above that it is optimistic and position-blind: a cap 30 mm from the IC counts as much as one
next to it, and cut-outs, splits, notches and odd outlines do not move the plane resonances. The result already says
"rectangular approximation of irregular plane" when it knows it is wrong.

Daniel wants the PDN analysis done **like Keysight ADS (SIPro/PIPro)**: the real copper shapes, every IC power pin
group, every decap and the VRM as its own port at its true position, a Z-matrix between the ports, real plane
resonances, more than one plane pair with via coupling, and validation against independent references. The goal (my
reading): sign off high-speed rails in CopperEM up to f_max without needing an ADS licence, and know when to distrust
the answer.

Two engines, one port definition:

- **2D plane-pair solver** (default, every run, seconds): the plane pairs are thin (d is under λ/20 to well past
  3 GHz), so the field between the plates is 2D. This is the physics PIPro/PowerSI use for planes.
- **openEMS full-wave check** (on demand, minutes to hours): a 3D FDTD solve of the bare board's rail and reference
  copper with the same ports. It catches what the 2D model assumes away (fringing at plane edges, plate-edge coupling
  between cavities, the escapes and via barrels above the planes, the mounting closed forms) and is the independent
  reference for irregular shapes.

### Anti-goals (a failure even if it "works")

- A "validated" Z(f) that no independent reference has checked. Every new solver claim is gated by a validation case,
  as `mount_l_validated()` gates the mounting inductance today.
- Silently changing sign-off numbers. The new model changes Z(f) on every board with a plane; the change must be
  visible (legacy curve available for A/B, a note on the first run, goldens recaptured on purpose with a before/after
  table).
- An interactive PDN tab that gets slow. The 2D solve has a time budget (§9); full-wave never blocks the UI.
- Linking GPL code into CopperEM. openEMS is GPLv3: it runs as a separate program (§6.1).
- Counting the same inductance twice: a via segment belongs to exactly one model (§4.3).

### Non-goals

- Package and die models (the IC port is at the board's pads; a user R/L/C for the package is a later item).
- Signal integrity, plane-to-signal coupling, crosstalk, EMI (M2/M3).
- Time-domain transient (droop) simulation.
- A triangular FEM mesher (Triangle forbids commercial use; gmsh is GPL; §3).
- Bundling openEMS in the installers in this milestone (§6.1).

## 2. What exists today (main f7aa82b)

- `pdn/run.py`: `run_pdn` = (VRM ‖ decaps ‖ plane C) in series with `z_cavity` at the port; tolerance corners
  (ESL ±20 %, derating, εr ±5 %), peak refinement to 1e-4, markers M1-M3; findings in `findings.py` built on
  `_z_total`, `z_cavity`, `plane_capacitance` and the `_Grown` "add k parts" helper. `pdn.run` is a synchronous RPC
  (report export re-runs it).
- `pdn/cavity.py`: rectangle modal sum with port sinc factors, lossy k² = ω²µε(1 − j(tanδ + δs/d)) (it omits the
  plates' internal inductance and has no DC plate resistance), static/dynamic split; `transfer_map` gives the plane
  voltage map (`pdn/planemap.py`, RPC `pdn.planemap`).
- `find_plane_and_layers`: one cavity only: the rail's largest fill and the nearest reference-net fill; dielectrics
  between them averaged; `plane_adjacent` flag when a copper layer sits between them.
- `Decap` groups identical parts (`n`, `refs`); ESL = package value + flat `MOUNTING_L` 0.3 nH by default, or split
  (`esl_body` + per-ref computed `mounts`) when `computed_mount_l` is on.
- `pdn/mounting.py`: closed-form mounting L of a **two-pad** part (surface loop + via pairs with mutuals), loop closed
  in the **far** plane (ruling R6), validated against FastHenry within 20 % (`REQUIRED_CASES` via_in_pad,
  short_escape, long_escape).
- `dc/grid.py`: exact cut-cell rasteriser (coverage + face lengths per cell) on a square grid; the DC solver's mesh.
- `validation/`: cavity C, f10, modal-sum convergence, RLC, anti-resonance, mount L.
- App: PDN tab (`app/src/views/PdnView.tsx`) with Z(f), band, markers, share/element curves, plane map, findings.

## 3. Approaches considered

**Engines (Daniel chose "both"):**

| | 2D plane-pair solver | openEMS FDTD | Both (chosen) |
|---|---|---|---|
| Physics | Helmholtz in each cavity, PMC edges, vias as couplings | full 3D Maxwell | 2D for the answer, 3D to check it |
| Speed | seconds | minutes to hours per excited port | seconds, plus an optional long check |
| Low frequencies | down to DC | not below ~10-20 MHz (§6.5) | 2D covers the low end |
| Licence | ours | GPLv3, separate process | |

**2D discretisation [call]: cut-cell finite volume on the existing square grid.**

- *Segmentation of rectangles* (Okoshi; Chadha & Gupta 1981): exact on Manhattan shapes, but real pours are not
  rectangles and every antipad becomes a segment. Rejected as the engine; used as an **independent reference** (§8).
- *Triangular FEM*: best fit to curved outlines, but needs a mesher we can ship (Triangle: non-commercial; gmsh: GPL,
  out of process only) and a second geometry pipeline. Rejected for now; the convergence check makes coarse geometry
  visible.
- *Cut-cell finite volume on a square grid* (chosen): reuses `dc/grid.rasterize` (exact copper on cell faces, so an
  angled edge does not staircase the inductance, as the DC solver proved on the angled-track case), generalises the
  cavity modal sum, and is checked by h → h/2 like the DC solve.

## 4. Model definitions (shared by both engines)

### 4.1 Cavities

A **cavity** is a region where a rail plate and a reference plate face each other: the overlap of a rail-net fill on
layer A and a reference-net fill on layer B, where A and B are the nearest such pair.

- Every rail fill layer is paired with the nearest reference fill above and below it, so a rail on L3 between GND on
  L2 and L4 gives two cavities sharing the L3 plate; a rail on L3 and L5 gives cavities per layer, joined by the
  rail's vias.
- Fills are KiCad's filled polygons, so other nets' cut-outs, splits and slots are holes. **Antipads of attached vias
  [call]:** the clearance hole around a via that is attached to the cavity (§4.2) is filled back in for that cavity:
  the via couples at its barrel radius, as in the physics-based via model; the hole's own effect (via-to-plate
  capacitance, field leaking into the hole) is GHz-range and left to the full-wave check. Holes of vias *not*
  attached to the cavity (other nets through both plates) stay holes. Validation case 5 (FastHenry, with antipads in
  its geometry) and case 7 (openEMS) measure what this costs.
- Rail copper with no reference facing it is not a cavity (its area fraction is reported). A rail with no cavity at
  all uses the legacy lumped model, as today.
- **CI-fix ruling R-CI.6 (2026-12-21):** a rail whose VRM has no port in the plane model (fed through traces) also
  uses the legacy lumped model, with a note saying why, as a rail whose sign-off port is not in the plane model.
- Edges are magnetic walls (PMC, no fringing). Fringing and plate-edge coupling into a GND-GND region are what the
  full-wave check measures. **Amended 2026-12-20 (R20.10, Task 20d):** each cavity is meshed on its outline grown by
  Hammerstad's (1975) microstrip edge extension Δ(d, εr) at its free edges (holes that are not filled-back antipads
  and that no drill passes through shrink by Δ; a via's clearance keeps its drawn edge, its field ending on the
  barrel), with the PMC walls on the grown outline; the drawn copper still places the ports and the plane maps.
  One Δ per cavity (its plane as the rectangle of the same area and perimeter; the same cited formula case 6 and
  §6.6's causes use), taken at the shorter side of that equivalent rectangle. A hole the shrink would close or split
  (a slot narrower than 2Δ), or that has a drill in it, stays as drawn; where the grown copper is not one polygon the
  part is meshed as drawn and the run notes it (Task 20d fix round 1). A switch (`cavities.FRINGING`,
  `find_cavities(fringing=)`) turns it off where a reference has the walls at the drawn edge (the analytic,
  segmentation and legacy rectangles; FastHenry's windows).
- Dielectric per cavity: series-averaged εr and thickness-weighted tanδ of the dielectrics between the plates (as
  today); a copper layer between them is ignored with a note (as `plane_adjacent`).

### 4.2 Ports

Every element that injects current into the planes gets a port at its true position:

- **Decap ports:** one per decap *part* (per ref, not per group).
- **Load ports:** one per sink of the rail (`spec.sinks`); `spec.port_ref` is the sign-off port (Z_target applies
  there), the others are reported.
- **VRM port:** the source part (`spec.source_ref`).

**Port reference plane (both engines) [call]: the component's own pads on its mounting layer.** A port's rail pads are
tied together and its reference pads are tied together (a part's body or a package is a short at board level), and
the port is between the two ties. `Z_board` in both engines is defined at these pad ports, so the 2D and openEMS
matrices compare one to one.

**Cavity attachment:** a via (or plated hole) is attached to a cavity where its barrel crosses the cavity's dielectric
and it connects to the plate on the far side (it carries vertical current there). A via of the near plate's net that
stops at the near plate is not attached. Each attached via is its own node (§5.3 keeps vias closer than a cell
distinct).

### 4.3 From pads to cavities: the port branch network, and who owns each via segment

Each port's model from its pads down to the cavities is a **branch network inside Z_board** (not a scalar element):

- One branch per attached via, from the port's tie to that via's cavity node. Each branch has the part's **surface
  loop** (pads, escape traces, body: microstrip L' over the near plane, as `mount_inductance`) and its **via segment
  from the mounting layer to the near plane** of the cavity. The branches of one port are coupled by a partial
  inductance matrix with the mutuals of `_via_network` (µ₀h/π-type log terms), so two-via decaps, QFN/BGA loads and
  the VRM are networks, not a lumped L.
- **Two-pad parts (amended 2026-12-20, R20.5):** the escape strips already run to the via centres over the near
  plane, so the via segment above the near plane is part of that surface loop and is not added again (it was
  counted twice: +34..+77 % against FastHenry on physical copper); escapes are drawn from the pad edge, not the pad
  centre. Multi-pin and ideal-tie ports keep the via term.
- **Antipad escape (amended 2026-12-20, R20.10, Task 20d):** where a port via's escape runs over the near plate's
  antipad, the near plate is not under it and its return is on the plates beyond. Port.plate_l adds
  [L′(w, min(h_far, h_s + r_a)) − L′(w, h_s)] · max(0, min(e, r_a) − r_pad) per escaped via (L′ the microstrip
  per-length inductance above; w the escape width, h_s and h_far the mounting layer's height over the near and far
  plates, r_a the antipad radius, e the escape from the pad edge to the via centre, r_pad the via's pad radius),
  pinned by the physical-copper FastHenry tied cases (§8 case 5); it applies to multi-pin escapes too (R20.12:
  FastHenry's dogbone field with and without its antipad holes supports it). **Amended 2026-12-20 (R20.11, Task 20d
  fix round 1):** a via in a two-pad part's pad gets an **empirical (fitted)** term, [L′(w_pad, min(h_far, h_s +
  r_a)) − L′(w_pad, h_s)] · (0.125 mm + 0.19 · max(0, r_a − r_pad)), w_pad the pad width across the body: an
  antipad-independent residual plus a fifth of the strip over the antipad, fitted on the cavity parts (tied − near)
  of a FastHenry fit set declared before the fit and checked on a held-out set (validation/README.md, "The via-in-pad
  term": its envelope and per-case errors). It claims no mechanism (FastHenry's hole on/off decks put only ~4 of the
  ~26 pH on the antipad). As a via moves out of its pad the term hands over linearly to the escape term between
  e = r_pad and e = r_a, so the strip term is continuous in e. A multi-pin part's via in its pad gets none (its pads
  are tied).
- The **via segment inside the cavity** (near plate to far plate) belongs to the plane model only: it is the 2D
  near-field term of §5.3. That removes the double count R6 accepted when the old PDN had no plane port.
- Between two cavities (a stitching via through the rail plate between two GND planes; a rail via joining L3 and L5),
  the series element is only the **plate-thickness segment** of the barrel; its field in each cavity is already that
  cavity's near-field term.
- `mount_geometry` handles only two-pad parts today. It is generalised to **multi-pin parts** (all rail pads and all
  reference pads of the IC and the VRM, each with its escapes and vias). A new FastHenry case gates it: a 2 × 2 and a
  4 × 4 BGA-style rail/GND via field with escapes, within 20 % (§8 case 5b).

**Default projects [call].** With the plane model, the decap and port mounting is always computed from geometry
(near closure); the flat `MOUNTING_L` and the `computed_mount_l` switch only apply to the legacy model. A part whose
geometry search fails (no locally connected via, coincident vias) gets a conservative flat branch (0.3 nH) with the
existing CAUTION note. Reason: the flat 0.3 nH already contains the via through the cavity, so keeping it would count
that via twice on every existing project. The decap element is then ESR + jω·ESL_body + 1/(jωC·derate); a user-typed
ESL "including mounting" is used as given, with a note that the cavity via may be counted twice (conservative).

### 4.4 What is solved

The bare-board **port impedance matrix Z_board(f)** (P × P, at the pad ports, no elements attached), then the elements
are attached as circuits: Z_in at load port L = Z_LL − Z_LE (Z_EE + Z_elem)⁻¹ Z_EL. A cap value, an override or the
ESL and derating corners need no new field solve. This is ADS's own split (EM model + circuit). The εr corner does
change Z_board; it is handled in the reduced model (§5.4).

## 5. The 2D plane-pair solver

### 5.1 Equations

In each cavity, with V the voltage between its plates: ∇·((1/Z′)∇V) − Y′V = −J (A/m² injected by attached vias),
∂V/∂n = 0 on the edges, with

- Z′ = jωµ₀d + 2Z_s(ω), Z_s the surface impedance of each plate including its internal inductance and the thickness-
  limited DC value: Z_s = (ρ/δ)(1+j)·coth((1+j)t/δ) (→ ρ/t at DC);
- Y′ = jωε₀εr(1 − j tanδ)/d.

`cavity.py` solves the same equation with a simplified Z′ (no internal inductance, no DC resistance): at d = 75 µm that
moves the resonance by ~δ/2d ≈ 2 % and the spreading L by ~9 % at 100 MHz. **[call]** The legacy model stays
untouched (it is the "before" curve). `cavity.py` gains an optional full-Z′ mode used only as a validation reference:
case 1 checks the 2D discretisation against the modal sum with the *same* Z′, both simplified and full.

**Shared plates [call].** Each cavity uses Z_s of its own plate surfaces. For a rail plate between two GND planes this
is exact once δ < t/2 (above ~15 MHz for 35 µm copper) and overestimates plate resistance below that (up to 1.5× at
DC), where the plane resistance is a small part of |Z|. Case 4b checks the low end against the DC solver: Re(Z) between
two ports at 100 kHz vs the DC network's resistance between the same pads within 15 %; the note names the limitation.

### 5.2 Discretisation

- Grid: `dc/grid.rasterize` of each cavity's polygon (coverage per cell, copper length per face). Cell capacitance and
  dielectric conductance ∝ coverage·h²; link impedance between neighbour cells = Z′·h / face length (cut-cell, as the
  DC network). Per cavity: Y(ω) = Y′(ω)·C + K/Z′(ω).
- **Cell size h [call]:** set by geometry and frequency, *not* by via spacing: the smallest of λ/20 at the sweep's top
  frequency in the dielectric and the plane's narrowest neck / 3, with a floor at 5 × the largest attached via radius
  (so every near-field self correction stays ≥ 0 and every branch stays passive), user override allowed. Typical
  0.5-1 mm. Every run also solves at h/2 (§5.6); at h/2 the correction may go negative, which is allowed only while
  every port branch's total inductance stays positive (checked, else h/2 is skipped and the run is flagged).
- **Inter-cavity couplings:** a via attached to two cavities is a series connection of its node in each cavity through
  its plate-thickness segment (§4.3); it enters the sparse system as a symmetric rank-1 term (no dense ports, so
  thousands of stitching vias stay cheap). Plates thicker than the skin depth couple only through holes and edges
  (physics-based multilayer via model: Zhang, Fan, Selli, Drewniak, IEEE T-MTT 2009); below that see §5.1.

### 5.3 Via near-field correction

A grid node "looks like" a via of radius r_e ≈ 0.2h (the equivalent radius of a lattice node, Peaceman's well model).
Every attached via gets a local correction: the analytic 2D field of vias in a plane pair (self (µ₀d/2π)·ln(r_e/r),
mutual from the true spacing) minus what the lattice gives for the same nodes, for all via pairs within ~3h. With it
the port result does not depend on h, and vias closer than a cell (a BGA field at 0.8 mm pitch on a 1 mm grid) stay
distinct. The reference for this is independent of the correction formula (§8 case 2: the exact two-cylinder
acosh form, and FastHenry).

### 5.4 Frequency sweep and reduced model

The sweep is the existing one (1e5-1e9 Hz, 80/decade, every peak refined to 1e-4, tolerance corners: ~500 frequencies
× 8 corners). **[call] Modal method as primary:** the lossless pencil (K, C) is real symmetric, so per mesh it needs
one or two *real* sparse factorisations (scipy SuperLU, no new dependency): the static part (the K pseudo-inverse for
the P port excitations, with the constant mode as the plane capacitance) plus the low modes from shift-invert ARPACK up
to a wavenumber set by a tolerance, exactly the static/dynamic split `cavity.py` uses. Losses (tanδ and Z_s per
cavity) enter each mode by first-order perturbation weighted by the mode's energy in each cavity; the static part
carries the plates' resistance. The εr corner rescales C in the same modal basis. A complex direct solve at check
frequencies (including every refined peak, and the εr corners) is the guard: the run fails over to more modes, then to
direct solves, if the check disagrees. A multi-point Galerkin projection is the fallback the builder may use instead if
it measures better.

**Check metric [call]:** the guard compares **Z_in with the elements attached** (and Z_board with its constant
mode removed), not raw Z_board: at 100 kHz Z_board is ~1/jωC_plane (hundreds of Ω) while Z_in is mΩ. Tolerance
0.5 %. Touchstone files are written with 15 significant digits for the same reason.

### 5.5 Outputs (engine)

- Z(f) at the sign-off port with band and markers M1-M3 (M3 becomes the first resonance actually found in the plane
  model), and self-Z at every other load port.
- **Z_board** as Touchstone (`.sNp`, `# Hz Z RI R 1`, port names and positions in comments) for a cross-check in ADS
  or any circuit simulator.
- **Per-decap effectiveness:** for each part, its loop inductance seen from the load (L_eff = Im(Z_LL − Z_LC − Z_CL +
  Z_CC)/ω at low frequency, the "effective capacitor loop inductance" PIPro reports), distance to the load, current
  share at the cursor frequency, and the change of the band's worst |Z| if it is removed (rank-1 update at every
  frequency up to f_max; amended by the final review, I1: at the fixed M1 frequency removing a part moves the
  anti-resonance, so |Z| there falls and every part read as hurting).
- Plane voltage map per cavity at any frequency on the real outline (`pdn.planemap` switches source), port markers.
- Run quality: h, h/2, Δ, mode count, check-solve error, solve time.

### 5.6 Convergence

The run solves at h and h/2 and compares |Z_in| at the sign-off port up to f_max and the frequencies of its peaks:
converged when max Δ|Z| ≤ 3 % and peak shift ≤ 1 %; otherwise one more halving if the unknown cap allows, else "not
converged" (shown like the DC run quality; a not-converged plane model cannot be signed off).

### 5.7 RPC shape [call]

`pdn.run` becomes a job like `dc.run` (start, progress, result, kept by id) because a large board can take tens of
seconds; report export reuses the kept PDN job instead of re-running. Z_board and the modal basis are cached per
(board hash, rail, plane settings), so an element-only change re-attaches in well under a second.

## 6. openEMS full-wave check

### 6.1 Process boundary and installation

- openEMS (GPLv3) and CSXCAD (LGPLv3) are **never imported or linked**. CopperEM writes the openEMS/CSX XML itself,
  runs the `openEMS` executable as a child process, and reads its probe files. The CopperEM licence stays
  independent of openEMS.
- Not bundled in installers this milestone: the app finds `openEMS` on PATH or at a path in Settings, shows its
  version, and explains how to install it when missing (Windows: the official release zip; Linux: build with the
  openEMS-Project scripts; no Ubuntu apt package exists). CI builds it once (cached) for the Linux validation job.

### 6.2 What is simulated

- The rail and reference nets' copper only: their fills on every layer, their vias and plated holes, the pads and
  escape tracks of every port component, the full dielectric stack, and air above and below. Other nets' copper is
  left out (noted); the board outline bounds the dielectric. Optional region box (as the 3D view) to cut the size.
- Ports at the §4.2 reference planes: a PEC strap tying each component's rail pads, one tying its reference pads, and
  a lumped port between them.
- **Terminations [call]:** every non-excited port is terminated in a resistor R_t (≈ the plane pair's characteristic
  impedance, 0.1-1 Ω) so the structure rings down fast. Nothing is "removed" afterwards from a single run.

### 6.3 Mesh

Rectilinear graded mesh: ≥ 3 cells across every cavity dielectric, λ/20 at the top frequency in xy, refined near ports
and vias; vias as square prisms of equal perimeter snapped to mesh lines; lines closer than a minimum spacing merged
(each via otherwise adds lines across the whole board). A cell-count cap with a clear message ("pick a region or a
coarser mesh").

### 6.4 Runs

- **Quick check (default, 1 run):** excite the sign-off load port with all others terminated in R_t. Compare the
  terminated responses (the load's input impedance and the voltage at every other port per amp, both with R_t on every
  other port) against the 2D Z_board evaluated with the **same** terminations attached. Apples to apples, one run,
  fast ring-down.
- **Full check (P runs):** excite every port in turn, still terminated; stacking the P runs' port voltages and currents
  gives Z_board = V·I⁻¹ exactly. Then a full-wave Z_in with the real caps attached exists too.
- Before starting: an estimate of cells, time steps, runs and wall time (from a few-second calibration run on that
  machine). Runs go in the background, can be cancelled, use all cores, and are cached per excitation by a hash of
  geometry, stackup, mesh, ports and R_t: re-running after cap-value changes costs nothing, and a cancelled full check
  resumes.

### 6.5 Low-frequency limit

The time step is set by the thinnest dielectric cell (~0.1 ps for 0.1 mm), so resolving 1 MHz would need millions of
steps. Full-wave results are trusted only above f_lo = a few / (simulated time), typically 10-20 MHz, and shown only
there. Comparisons use [f_lo, top]. Below f_lo the sign-off curve is the 2D result (§7.3).

### 6.6 Comparison

Over [f_lo, min(top, 3·f_max)]: resonance (peak) frequencies within 3 % and |Z| within 2 dB elsewhere (starting
thresholds; the validation cases set the final ones). A disagreement becomes a WARN finding with the frequency, the
size of the difference and the likely causes in order (edge fringing on a small plane, a signal layer inside the pair,
plate-edge coupling, mounting closed forms, mesh). Pass/flag is recorded in the manifest. Amended 2026-12-20 (Task
20d): dielectric dispersion (the full-wave's Debye fit against the 2D model's constant εr) is named after plate-edge
coupling on any lossy board, and the fringing cause says how much of it the 2D model already holds (§4.1).

### 6.7 Run-time controls (decided by Daniel 2026-12-20)

Daniel: a full-wave check must fit 30-45 min, and the person chooses how fine the mesh is, seeing the estimated
time first. openEMS runs on the CPU only (no GPU engine), so run time is set by the mesh, the simulated time and the
cores.

- **Mesh presets: Fast, Standard, Fine.** Fine is the §6.3 rule as built (≥ 3 cells across each cavity dielectric,
  λ/20, corner and narrow-feature refinement). Standard and Fast are coarser (fewer cells across the dielectrics,
  which also lengthens the time step; coarser in xy). Corner refinement stays on every preset: limiting it to ports
  on Fast failed case 7 (+3.34 %) for a 1 % saving. Target: a quick check of the
  demo board on Fast fits 45 min on 4 cores, set-up included.
- **Each preset is validated** on case 6 with the same §6.6 thresholds; case 7 is recorded per preset as the 2D
  model's agreement (§8); results per preset are recorded.
  A preset that fails is labelled UNVALIDATED everywhere it is used; it never counts as validated.
- **Estimate per preset before running:** cells, time steps, runs, cached runs, wall time, and the lowest frequency
  the check can reach within the time limit.
- **Time limit:** a setting, default 45 min wall clock for the whole check. Each preset whose estimate exceeds it is
  marked; the default preset is the finest validated one that fits; when none fits, none is preselected and each
  shows its over-limit estimate. Running
  past the limit needs the person to raise the limit explicitly.
- **Hard stop:** no check runs past its limit. A run that reaches its share of the limit is stopped cleanly (openEMS's
  abort file), its records are read as far as they go, and its result counts only above the f_lo the simulated time
  reached (§6.5), labelled as such.
- **Ring-down stop:** a run ends as soon as its port signals have decayed by 50 dB from their peak, instead of
  running to a fixed step count; f_lo then follows from the record actually obtained, by a rule validated on case 6.
- A full check (one run per port) usually exceeds the limit; its estimate says so and it runs only if chosen.

## 7. App and sign-off

### 7.1 PDN tab

- Z(f) from the plane model; legacy (lumped + rectangle) as a dashed A/B curve; full-wave as a third curve with its
  band [f_lo, top] shaded, when present and current. Port selector for the other load ports.
- **Decap table** gains distance to load, L_eff to load (pH), share at cursor, ΔZ if removed, sortable; clicking a row
  cross-probes the part (board view and KiCad).
- Plane map on the real outline per cavity, with port markers; linked to the Z(f) cursor as today.
- Full-wave panel: openEMS status, estimate, Run (quick / full), progress, cancel, comparison table and verdict.
- Run quality: plane-model h, Δ, converged; full-wave mesh size and f_lo. Export Touchstone next to report export.
- UI follows the existing rules (docked shell, no page scrolling, KiCad colours).

### 7.2 Report

The sign-off report gains the plane-model section (cavities, ports, h, convergence, validation state, decap table) and
the full-wave section (mesh, runs, f_lo, comparison, verdict).

### 7.3 Which Z(f) signs off (decided by Daniel 2026-12-18 09:48Z: the worse of the two)

- No current full-wave result: the 2D Z_in signs off, as before.
- A current **full check** (all ports, so a full-wave Z_in with the real caps exists): the sign-off curve is the
  point-by-point **maximum** of the 2D and full-wave |Z_in| (and of their tolerance bands) over [f_lo, top]; below f_lo
  it is the 2D curve. M1-M3, findings and the verdict use that curve. A §6.6 disagreement also adds a WARN finding.
- A current **quick check** only (no full-wave Z_in): the 2D curve signs off; a §6.6 disagreement adds the WARN
  finding, which tells the user to run the full check for a full-wave-based verdict.
- A full-wave result is "current" only while its hash (geometry, stackup, mesh, ports, R_t) matches the board; any
  change makes it stale, shown as stale, and it stops affecting the verdict.
- The report names which engine set each part of the sign-off curve.

## 8. Validation (each: reference not from the engine, tolerance, why)

1. **Rectangle vs analytic modal sum** (`cavity.py`, with the same Z′ as the 2D run, simplified and full): self and
   transfer Z at 3 port sizes, 10 MHz-1 GHz, |Z| within 1 % off resonance, resonances within 0.5 %, after
   convergence.
2. **Via pair in a large plane pair** vs the exact two-cylinder result L = (µ₀d/π)·acosh(s/2r) (image theory; not the
   log form the correction uses): within 3 % for s/r from 2.5 to 60, h from s/4 to 2s, including both vias in one
   cell.
3. **L-, T- and notched shapes vs segmentation** (Chadha & Gupta 1981 on analytic rectangle Z matrices, implemented in
   `validation/` only): Z11, Z21 within 2 % off resonance, resonances within 1 %.
4. **Two cavities sharing a plate, coupled by stitching vias** vs the same structure assembled from analytic cavity Z
   matrices and plate-segment inductances: within 3 %. **4b:** low-frequency Re(Z) vs the DC solver, within 15 %.
5. **Mounting composite:** near-closure branch + 2D cavity port vs FastHenry references drawn from the physical
   copper by a generator independent of the 2D drawing (`tools/fasthenry/make_cases.py` physical cases: "near" =
   §4.3's mounting L, "tied" = the chain through the cavity), gated by `REQUIRED_CASES` and reported for all, within
   20 % (amended 2026-12-20, R20.5: the earlier far-closure references shared the 2D's own drawing).
   **5b:** multi-pin ports (2 × 2 and 4 × 4 rail/GND via fields with escapes) vs new FastHenry cases, within 20 %.
6. **openEMS vs analytic:** small rectangular plane pair (e.g. 20 × 20 mm, 0.2 mm FR-4), terminated ports: resonances
   within 2 %, |Z| within 1 dB off resonance in band. Proves the XML writer, ports and post-processing.
7. **2D vs openEMS on an L-shape and a slotted plane:** recorded per preset against the §6.6 thresholds as the 2D model's agreement with full-wave; a gap is reported as a known limit and the per-board comparison WARNs; it does not gate full-wave validation (case 6 does). Owner's card pending: recommended option (2026-12-20). Linux CI job.
8. **Legacy equivalence (attach math):** a rectangle with every element spread uniformly over all cells (so each
   couples only through the constant mode, which is what the legacy model assumes) and far-closure ESL reproduces the
   legacy Z(f) within 1 %. (With the decaps at the load port the new model is *meant* to differ: the spreading is then
   no longer in series with them.)
9. Determinism: same input, bit-identical Z_board.
10. When available: a measured board (VNA 2-port shunt-through) or an ADS/PIPro Touchstone of one of Daniel's boards;
    tolerance from the measurement.

`plane_model_validated()` fails closed like `mount_l_validated()`: plane-model results are "validated" only while
cases 1-5b and 8 pass; full-wave results are "validated" only while 6 passes.

## 9. Performance targets

- 2D plane model, full PDN run (h and h/2, peaks, corners): demo board ≤ 5 s; an 8-layer 100 × 80 mm board with ~60
  decaps ≤ 30 s on 4 cores, with scipy only. If the measured numbers miss this, the builder reports them with the
  unknown counts before adding a solver dependency (MUMPS via python-mumps is the licence-compatible candidate;
  UMFPACK is GPL and ruled out; PARDISO only if its licence allows redistribution in the sidecar).
- Element-only re-run ≤ 0.5 s (cache). Plane map at one frequency ≤ 0.5 s.
- Full-wave: no target; the estimate must be within 2× of the actual time.

## 10. Compatibility

- Per-rail setting `plane_model`: `"2d"` (default) or `"cavity"` (legacy), stored in the project file. Old projects
  open with `"2d"` and show a one-time note that numbers changed, with the legacy curve for comparison.
- RPC: `pdn.run` becomes a job (§5.7); results gain ports, decap table, run quality, legacy curve; new `pdn.touchstone`
  and `pdn.fullwave.estimate/run/status/cancel/result`. `docs/rpc.md` updated.
- Findings that use `_z_total`/`z_cavity` today (spreading, anti-resonance, "add k parts") move to the port model and
  name cap positions (e.g. "C30 is 28 mm from U1: its loop is 1.9 nH, 6× the near caps"). "Add k parts" adds them at
  the best-placed existing part's port.
- Results manifest records model, h, convergence, validation state and full-wave hash/verdict. Goldens recaptured
  deliberately in this branch, with a before/after table in the PR.

## 11. Left to the builder

- Modal vs Galerkin details (§5.4), as long as the check solves hold.
- Exact h rule constants and the unknown-count / cell-count caps.
- openEMS mesh smoothing, R_t value, end criterion, calibration run.
- How the segmentation reference is coded (edge-port count per joint set by its own convergence).
- Plane-map rendering per cavity in the app.
