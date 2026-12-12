# EM Solver: design for milestone 1 (PDN sign-off)

Status: platform decided (A + KiCad bridge), M1 = PDN sign-off · 2026-12-12
UI reference: [clickable mockup](https://claude.ai/artifact/CshtDocw2j7tPxTYk9hdEC), approved by Daniel ("Love it")

## 1. Intent

Daniel designs high-reliability boards and firmware for sensitive applications. He wants a PCB-layout-level analysis tool that is easier to use than Keysight ADS. You open a KiCad board, the tool classifies every net, and it tells you with evidence whether the power delivery is sound. The long-term roadmap adds signal integrity, EMI risk and ESD-path analysis.

What will make it better than ADS for him: one validated workbench that ties the layout, the net classes and the results together. Every number carries its provenance (model source, mesh convergence, validation status). Every finding explains *why* and suggests a fix. Raw solver accuracy versus commercial tools is not the claim. Trust, workflow and transparency are.

## 2. Goals for M1

1. Import a KiCad 9/10 `.kicad_pcb`: outline, stackup, layers, nets, footprints/pads, tracks/arcs, vias, filled zones and net classes.
2. Classify nets automatically (power / switching / high speed / RF / analog / low speed) from rules, and let the user confirm or override each one.
3. Multilayer DC IR drop for a selected power net. Report voltage-drop and current-density maps for each layer, via currents, the drop at each load, and pass/fail against a budget.
4. PDN impedance Z(f) at a load port: VRM model + decap banks (ESR, ESL including mounting, DC-bias derating) + plane-pair cavity model. Target Z derived from rail V, ripple % and load step.
5. Trust features on every run:
   - an automatic mesh convergence check
   - a tolerance band (copper thickness, dielectric, εr, decap tolerance)
   - a copper temperature correction
   - a validation-status label
6. A desktop UI matching the mockup. It has a fixed, ADS-like shell:
   - net/bus tree with highlight and isolate
   - board view with rulers, KiCad layer colours and heatmap overlays (turbo / jet / viridis / cividis; linear / log / percentile)
   - probes, findings dock, Z(f) plot with markers and a linked plane map
   - a status bar
7. A validation suite that runs in CI against closed-form cases and fails the build on regression.

## 3. Non-goals for M1

- Full-wave fields, S-parameters, SI/crosstalk, IBIS simulation (M2)
- EMI emission estimates, near-field maps and measurement correlation (M3)
- ESD path analysis (M4)
- Gerber / ODB++ / IPC-2581 import (later; the internal board model is format-neutral so these can be added)
- Editing the layout. The tool reads layouts; KiCad stays the editor.

## 4. Anti-goals: a failure even if it "works"

- Any number shown without its provenance or convergence status.
- A solver used outside its validated range without a visible "unvalidated" label.
- AI-extracted datasheet values entering a sign-off result before the user confirms them.
- A UI that scrolls like a web page or wraps panels. It must behave like desktop EDA software.

## 5. Constraints

- **Licensing:** undecided (personal/internal vs commercial). Until Daniel decides:
  - the engine links only permissive libraries (NumPy, SciPy, Shapely, pyamg; all BSD/MIT)
  - GPL tools (openEMS, Elmer, gmsh) run as separate processes, never linked
  - nothing from KiPI (GPL, plus a non-commercial mesher)
- **Platforms:** Windows and Linux first, macOS best-effort.
- **Determinism:** the same input file, settings and engine version give bit-identical results. CI enforces this.
- **Performance target:** a 4-layer, 100 × 100 mm board's DC solve converges in under 10 s on a laptop.

## 6. Approaches considered

| | Approach | Trade-off |
|---|---|---|
| **A + KiCad bridge (chosen by Daniel, 2026-12-12)** | Tauri 2 desktop shell + React/TypeScript UI (the approved mockup) + Python engine as a sidecar process | Keeps the approved look exactly. Python has the numerical and solver ecosystem. The engine stays a separate library/CLI that CI can test. Cost: two languages and sidecar packaging. |
| B | Python + Qt (PySide6) for everything | One language, native widgets. Rebuilding the approved look in Qt is slower, and a Qt GUI is harder to test. |
| C | KiCad 10 plugin first | Fastest on live boards, but a smaller UI. It also doesn't become the standalone ADS-class tool he asked for. |

## 7. Architecture

```
em-solver/
  engine/      Python package `emsolver` (library + CLI + JSON-RPC server)
  app/         Tauri 2 + React + TypeScript + Vite desktop UI
  validation/  analytic reference cases + expected results (pytest)
  examples/    demo board(s) and project files
  docs/        specs, plans, physics notes
```

### 7.1 Engine (`emsolver`)

- **`io.kicad`**: S-expression reader for `.kicad_pcb`, following KiCad's documented board file format. Produces a format-neutral `Board` model in mm: layers + stackup (thickness, material, εr, tanδ, copper weight), nets, net classes, pads (shape, layers, net), tracks/arcs (width, layer, net), vias (drill, diameter, span, net), zones (with *filled* polygons per layer, so antipads and thermals come from KiCad's own fill), and the Edge.Cuts outline. Unknown tokens are kept and ignored, never crash. A KiCad 10 IPC-API adapter (`kicad-python`) is the "KiCad bridge". It cross-probes: clicking a hotspot or finding selects that copper in KiCad. It is not used for solving. The app also watches the `.kicad_pcb` file and offers a re-solve when it is saved, which gives most of a plugin's live loop. The bridge is a small KiCad add-on, distributed through KiCad's Plugin & Content Manager. It provides:
  - an "Open in EM Solver" toolbar button
  - two-way cross-probing: app → KiCad select/zoom, and KiCad selection → app highlight
  - an optional "solve live board" that pulls unsaved geometry over IPC
  - a zone-fill staleness check, which asks KiCad to refill

The bridge failing must never block file-based solving. The core never depends on KiCad running.
- **`geometry`**: Shapely polygons per (layer, net): tracks buffered to width, arcs discretised to a chord-error limit, pads, and zone fills unioned. Vias become inter-layer links with barrel resistance R = ρ·L / (π(r_o² − r_i²)), where plating thickness comes from the stackup or defaults to 25 µm.
- **`dc` solver:** a finite-volume conductance network for each layer.
  - Copper is rasterised onto a grid with coverage fractions per cell. Each in-plane link has conductance G = σ·t·(coverage), and via/pad nodes join the layers.
  - Sources: VRM output as an ideal voltage source (optionally with output resistance) at its pads. Sinks: load currents spread over each load's power pins, uniformly or from user-given per-pin currents.
  - The sparse system is solved with SciPy: a direct solve below about 2·10⁵ unknowns, conjugate gradient with a pyamg preconditioner above that.
  - Every run solves at h and h/2 and reports Δ (max drop). The run is "converged" only when Δ < 2 %; otherwise it refines once more or flags the result. This matches the mockup's Run-quality panel.
  - Outputs: V per node, |J| per cell, current per via, I²R per layer, drop per load, and margin against budget.
  - Copper temperature correction: ρ(T) = ρ₂₀(1 + 0.00393 · (T − 20)). M1 takes a uniform temperature input. A coupled local-heating iteration is M1.x.
  - Triangular FEM (gmsh out of process) is a later option if the grid method proves too coarse near small features. The convergence check makes that visible.
- **`pdn` (AC):**
  - Element models: VRM (R + L, or a vendor model), decap banks (C, ESR, ESL, a DC-bias derating curve, and mounting inductance from pad/via geometry) and plane-pair capacitance.
  - Spreading and cavity behaviour use the rectangular cavity model (modal sum with port-size sinc factors and dielectric + conductor loss), applied to the plane pair's bounding rectangle in M1. Irregular planes use the segmentation method later, and the result is labelled "rectangular approximation" until then.
  - The output is |Z(f)| at the chosen port. The target is Z_t = V · ripple / ΔI, valid up to f_max, which the user sets from package data.
  - Corners/Monte Carlo over ESL ±20 %, derating, εr ±5 % produce the tolerance band.
  - Markers: target crossing, f_max, and the first cavity resonance f₁₀ = c / (2a√εr).
- **`classify`:** an ordered rule list (as in the mockup's Classification-rules tab): regulator SW pin → switching; name patterns or planes → power; RF footprints or names → RF; diff-pair rules or fast IBIS edges → high speed; analog pin type or names → analog; everything else → low speed. User overrides are stored in the project file.
- **`models`:** the decap/VRM model library. Every value carries a source: vendor file, datasheet page, AI-extracted, or user. Unconfirmed values are excluded from sign-off reports. The AI fetcher itself is M2; M1 defines the data model and the confirmation flow.
- **Results:** an `.npz` file of arrays (NumPy, no extra dependency) plus a JSON manifest holding:
  - the input file SHA-256, engine version and solver settings
  - convergence and validation status
  - model sources and timestamps

  Results are diffable between revisions, which the A/B compare in M3 will use.
- **Interfaces:** the CLI `emsolver run project.toml`, and `emsolver serve` (JSON-RPC 2.0 over stdio), which the UI uses as a Tauri sidecar. The engine never imports UI code.

### 7.2 App

- Tauri 2 shell with React 19 + TypeScript + Vite, styled to match the mockup's tokens: neutral greys, one blue accent, and KiCad layer colours.
- Board view: WebGL2 renderer for copper polygons, tracks and vias (SVG cannot hold real boards with tens of thousands of shapes), plus a texture overlay for heatmaps with the colormap applied in the shader. Rulers, crosshair, probes, hover-to-identify nets and highlight/isolate as in the mockup.
- Plots: canvas-based log-log Z(f) with band, markers, a linked cursor and the plane map.
- State: a single store (Zustand). Engine calls go through a typed JSON-RPC client.
- The Python engine is packaged with PyInstaller as the Tauri `externalBin` sidecar for installers. In development it runs from the venv.

### 7.3 Validation suite (`validation/`)

Each case states its reference, the tolerance, and why that tolerance is acceptable:

1. Uniform strip, DC resistance: R = ρL / (w·t), within 0.5 %.
2. Two-port square plane with point-like contacts, spreading resistance versus the analytic/series solution, within 3 % after convergence.
3. Via barrel resistance versus the formula, within 0.5 %.
4. Plane-pair capacitance C = ε₀εr·A / d, within 1 %. First cavity resonance versus c / (2a√εr), within 2 %.
5. Single decap RLC: series resonance f = 1 / (2π√(LC)) and |Z| at resonance = ESR, exact.
6. Determinism: solve twice and compare hashes.
7. (When Daniel provides one) a measured board: a 4-wire drop at the load under a known current. The tolerance is set from his measurement uncertainty.

## 8. M1 acceptance criteria

- The demo board and at least one of Daniel's real boards import with no errors; unknown tokens are logged.
- The DC solve on a 4-layer board converges (Δ < 2 %) and meets the performance target.
- All validation cases pass in CI on Linux and Windows.
- The UI runs as an installed desktop app on Windows and Linux, with the mockup's views working on real data: net tree, board view with overlays, findings, probes, Z(f) with markers and plane map, and status bar.
- The sign-off report exports to HTML/PDF: assumptions, model sources, convergence, validation status and findings.

## 9. Decisions still open for Daniel

1. ~~Platform~~: decided, A + KiCad bridge.
2. Licensing intent: personal/internal vs commercial.
3. Target OS priority.
4. A real reference board + fab stackup, and any measurement.

## 10. Left to the builder

- Grid cell size heuristics, refinement strategy and solver thresholds, within the convergence rule above.
- WebGL implementation details and the component structure.
- Exact JSON-RPC method names and payload schemas (documented in `docs/`).
- Project file schema (`project.toml`), versioned from day one.
