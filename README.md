# EM Solver

PCB-level power-integrity analysis for KiCad boards: DC IR drop and PDN impedance, with
results you can trust because every solver is checked against closed-form answers.

This repository holds the **engine** (`engine/`, Python), the desktop app (Tauri + React) and the KiCad plugin
(see [KiCad plugin](#kicad-plugin) and `docs/kicad.md`); the app talks to the engine over JSON-RPC
(`docs/rpc.md`). Design: `docs/superpowers/specs/2026-12-12-em-solver-design.md`.

## Install

```bash
python -m venv .venv && . .venv/bin/activate     # Python 3.11+
pip install -e "engine[dev]"
```

## Use

```bash
emsolver run examples/demo/demo.project.toml        # solve every rail, write results/ (incl. report-<net>.html)
emsolver classify examples/demo/demo.kicad_pcb      # net classes with the rule that fired
emsolver validate                                   # run the validation suite
emsolver serve                                      # JSON-RPC on stdin/stdout (for the app)
```

`examples/kria-k26` is a real board to try it on: Antmicro's open-source Kria K26 devboard (8 layers, Apache-2.0), with
three rails set up and a reference run in its README. Run `python examples/kria-k26/unpack.py` once first.

Exit codes for `run`:

| Code | Meaning |
|---|---|
| 0 | every rail passes its DC budget and Z_target, and the result is validated |
| 1 | a rail fails its budget or Z_target |
| 2 | setup or input error (the message names the problem and close matches, for example `U9 not found on the board; did you mean U5, U3, U1?`) |
| 3 | every check passes, but the result is not validated: mesh not converged, unconfirmed decap or VRM models, cell cap, or an input assumption (see `validation_status` in the manifest). Not sign-off grade. |

Every warning is printed to stderr.

`run` also writes a sign-off report per rail next to `results.npz`, `report-<net>.html` (characters of the net
name outside `A-Za-z0-9_.-` become `_`): one self-contained page (no scripts, fonts or network) that prints on A4 and
holds the verdict, assumptions, model sources, convergence, validation status, findings with why and fix, the
Z(f) plot and the IR drop maps. The verdict is `PASS` only when the DC budget passes, |Z| meets its target up to
`fmax_hz`, no model is pending confirmation and the result is validated; `FAIL` when a check fails; otherwise
`NOT SIGNED OFF`, with the reason.

Demo output:

```
+0V85_CORE  DC   worst drop 35.6 mV at U1 (band 32.3 mV to 39.5 mV), budget 25.5 mV: FAIL  [converged, delta 1.7 %]
            PDN  FAIL: |Z| = 13.90 mOhm at 0.99 MHz exceeds Z_target 8.50 mOhm; first plane mode 786 MHz
                 unconfirmed models: C10 group 22uF 0603 (esl), C30 group 100nF 0201 (esr, esl, derate)
warning [unvalidated]: zone GND/B.Cu has no fill: refill zones in KiCad (B) and save before solving
```

The PDN line reports the worst point of the first frequency band (up to `fmax_hz`) where |Z|
exceeds Z_target.

## App

CopperEM is a Tauri 2 + React desktop app (`app/`). It starts the engine (`emsolver serve`, JSON-RPC over stdio) as a
sidecar process and never runs Python in-process.

**Dev mode, browser.** The UI talks to the engine through a WebSocket relay:

```bash
cd app && npm ci
npm run bridge        # terminal 1: ws://127.0.0.1:8765 <-> `.venv/bin/python -m emsolver serve`
npm run dev           # terminal 2: http://localhost:5173/?project=/abs/path/to/demo.project.toml
```

**Dev mode, desktop shell.** `tauri dev` needs the sidecar file to exist; for fast loops use the dev shim, which runs the
repo's `.venv` engine, and point the shell at it:

```bash
cd app
npm run sidecar:dev                                   # writes src-tauri/binaries/engine/emsolver (unix only; never bundled)
EMSOLVER_DEV_CMD="../.venv/bin/python -m emsolver serve" npm run tauri dev
```

`EMSOLVER_DEV_CMD` is honoured by debug builds only. Installers refuse to bundle the shim.

**The real sidecar.** PyInstaller freezes the engine into the folder `app/src-tauri/binaries/engine/` (`emsolver[.exe]` and its
libraries: numpy, scipy, shapely and pyamg, about 200 MB), which the installers ship as the resource `engine/`. It is
a folder and not one file so that the LGPL libraries in it can be replaced:

```bash
.venv/bin/pip install -c engine/packaging/sidecar-constraints.txt -e engine pyinstaller   # exact versions, PyInstaller included
npm --prefix app run build:sidecar                          # = .venv/bin/python engine/packaging/build_sidecar.py
.venv/bin/python -m pytest engine/tests/test_sidecar.py -m sidecar -q   # builds it again; selftest + the demo through it
```

The build fails on a native library that `engine/packaging/native-libs.json` does not list, so none ships without a look at its
licence.

`build:sidecar` uses the repo's `.venv` python; set `EMSOLVER_PY=<python>` to use another interpreter (CI uses `python`).
`engine/packaging/sidecar-constraints.txt` pins every package frozen into the binary (plain `==` pins: pip's hash mode
refuses `-e engine`). Next to the folder the build writes `engine.manifest.json` (engine source hash, constraints hash, hash
of the folder, target, installed versions, Python). The manifest is not bundled; `tauri build` refuses a sidecar whose manifest
is missing or no longer matches `engine/src` and the constraints file. `emsolver selftest` (hidden) runs a pyamg solve, a scipy
solve and a shapely operation and prints one JSON line with the versions; it exits non-zero on any failure.

**Installers.** With the real sidecar in place:

```bash
cd app
npm run build:launcher                           # the KiCad launcher
# openEMS in src-tauri/binaries/openems: see tools/openems/README.md (the installers are refused without it)
npm run notices                                  # THIRD_PARTY_NOTICES.txt for this engine (after build:sidecar; else refused)
npm run tauri build -- --bundles deb,appimage    # Linux: src-tauri/target/release/bundle/{deb,appimage}
npm run tauri build -- --bundles nsis,msi        # Windows
```

**Releases.** A tag `v<version>` publishes the installers: see [`docs/releasing.md`](docs/releasing.md).

Linux needs `libwebkit2gtk-4.1-dev libgtk-3-dev libxdo-dev libssl-dev libayatana-appindicator3-dev librsvg2-dev patchelf`
(and FUSE 2 to run AppImages). Each bundle carries `THIRD_PARTY_NOTICES.txt` (shown in Help > About). Build outputs, the
frozen binaries and `examples/demo/results/` are git-ignored.

**Licence gate** (also in CI): `cargo deny --manifest-path app/src-tauri/Cargo.toml check licenses` (allow-list in
`app/src-tauri/deny.toml`; MPL-2.0 only for cssparser, cssparser-macros, dtoa-short, selectors and option-ext) and
`npm --prefix app run notices -- --check` for the npm production dependencies.

**CI** (`.github/workflows/ci.yml`, job `app`, on ubuntu-24.04 and windows-latest): engine tests, typecheck, unit tests,
Playwright (Linux), licence gate, frozen-engine test and `cargo test` (on Windows this includes the Job object test). Job `installers`
(`installers.yml`) builds the installers, Linux in an Ubuntu 22.04 container, then installs and starts each on clean systems. On Windows the app puts itself in a kill-on-close Job object, so the
engine and anything it starts die with the app even after a crash.

**Rail setup.** *Set up rails for me…* (Analysis setup, or the Analysis menu) reads the board and suggests, for every supply
net, its voltage (from the net name), source, loads and impedance port, each with the reason. Load currents are never
suggested: the board file does not hold them, so a rail is added only when every ticked load has a current. Where several
parts could feed a net, the source is left for the user to choose.

**3D view.** The "3D view" tab shows one rail (the whole rail, or a box drawn with the Board tab's Region tool, R, then
Open in 3D) as exploded copper sheets, via barrels (|I| / limit, over 100 % flashing) and decap mounting loops labelled with
their computed inductance, coloured by the rail's DC result; GND return sheets of this rail or of all rails added together;
Show toggles (Current, Return, Decap loops), Z exaggeration, a Layers panel with peel from top / bottom, hover values,
double-click to select in the Board tab, Save PNG. Stale results are greyed with "re-run to update"; an evicted DC job asks
to run DC again; a scene over 25 MB points to the Region tool. Analysis setup has the two per-rail switches (Include GND
return in budget, Use computed mounting L), off for projects saved before them, on for new projects.

**Desktop acceptance (Linux, not in CI).** `npm --prefix app run e2e:desktop` drives the real window: `tauri-driver` ->
`WebKitWebDriver` -> the debug app with the frozen sidecar, under a private Xvfb display (the first free number from :140; no
existing display is touched, and only processes the script started are stopped, by pid). It covers launch (Ready, engine version),
open the demo project from a temp copy and Run DC, the 3D view of the DC rail (canvas not blank, no console errors, and a
performance record in `app/test-results/desktop/perf-view3d-desktop.json`: payload size, first frame, a scripted 60-frame
360° orbit), a write-temp-then-rename of the board (one stale banner, Re-solve re-opens
the board before `dc.run`, no banner from the app's own open), Window > Restart engine (project re-opened, no error line in
the solver log), Export report (the report window is a second window handle; the OS print dialog is not driven) and close (no
app or `emsolver` process left). Prerequisites:

```bash
cargo install tauri-driver --locked
sudo apt install webkit2gtk-driver xvfb xdotool libwebkit2gtk-4.1-dev libgtk-3-dev libsoup-3.0-dev librsvg2-dev
.venv/bin/python engine/packaging/build_sidecar.py          # the frozen engine in app/src-tauri/binaries
cd app && npm ci && npx tauri build --debug --no-bundle     # app/src-tauri/target/debug/em-solver-app
npm run e2e:desktop                                         # screenshots in app/test-results/desktop/
```

It is not a CI job: it needs `cargo install tauri-driver` (minutes on a cold cache) and a debug app build next to the release
build, and it has only been run on a developer machine. `DESKTOP_VERBOSE=1` echoes the driver output and `DESKTOP_KEEP=1`
keeps the temp copy and the request log.

## KiCad plugin

CopperEM links to a running KiCad 10 PCB Editor (Windows and Linux; macOS is not supported yet): install the add-on with
Tools > Install KiCad plugin…, restart KiCad, turn on Preferences > Plugins > Enable KiCad API, and press **Open in
CopperEM** on KiCad's toolbar. Cross-probing, Solve live board (`LIVE` / `STALE`), Select in KiCad, Refill zones in
KiCad and markers on User.Comments are described for users in [`docs/kicad.md`](docs/kicad.md), with the safety rules
and troubleshooting. The link process (`emsolver link`) and its methods are in
[`docs/rpc.md`](docs/rpc.md#link-process).

The tests against a real KiCad 10.0.9 run it in Docker (`tools/kicad-rig/`, pinned image `kicad/kicad:10.0.9`) on an Xvfb
display; without `EMSOLVER_KICAD_RIG=1` they are skipped. They need Docker, Xvfb, xdotool and ImageMagick, and the
launcher built for musl (it runs inside the KiCad image whatever the host's glibc):

```bash
rustup target add x86_64-unknown-linux-musl
cargo build --release --target x86_64-unknown-linux-musl --manifest-path app/kicad-launcher/Cargo.toml --bin copperem-kicad
EMSOLVER_KICAD_RIG=1 .venv/bin/python -m pytest -m kicad -v          # link, refill, markers, the toolbar button
EMSOLVER_KICAD_RIG=1 npm --prefix app run e2e -- kicad.spec.ts       # the app against KiCad: cross-probe, LIVE/STALE, refill
```

The CI job `kicad` runs the pytest part. On a failure, screenshots and KiCad's log (uuids masked, never the API token)
are in the job's `kicad-rig` artifact, from `app/test-results/kicad-rig/` (or `KICAD_RIG_ARTIFACTS`) locally.

## Project file

TOML, paths relative to the file. See `examples/demo/demo.project.toml` for every field.

```toml
version = 1
board = "demo.kicad_pcb"

[[rail]]
net = "+0V85_CORE"
voltage = 0.85
budget_pct = 3.0          # DC drop budget
ripple_pct = 3.0          # with load_step_a sets Z_target = V * ripple / step
load_step_a = 3.0
fmax_hz = 100e6
temp_c = 45.0
source = { ref = "U3" }
sinks = [ { ref = "U1", current_a = 9.0 }, { ref = "U5", current_a = 2.5 } ]

[pdn]
local_two_pad = true      # the default; false leaves two-pad parts out of the local field solve (below)
```

`[pdn] local_two_pad` is a project setting: it applies to every rail, and a `[[rail]]` table that holds it is an
invalid project. The plane model has a local correction for a part with a pad of the rail or its reference lying on
that net's plate on its mounting layer (design `docs/superpowers/specs/2026-12-23-plate-field-solve-design.md`): a
field solve of a small window round the part gives ΔL = L_field(W) − L_2D(W), added in series on the port. It has two
kinds, each with its own FastHenry gate: multi-pin parts (the relief and plate-pad forms) and two-pad parts (decaps
with a pad on their plate, which the 2D model reads high). `local_two_pad = false` leaves two-pad parts out: they read
exactly as without the correction, a two-pad part in the relief form keeps its flag with that reason, and the
multi-pin correction is not touched. Neither gate has passed (see "The local field solve" under Validation), so today
no port is corrected with the setting on or off, and every reading is the same as without the correction.

## Signal integrity

In the app: the *Signal integrity* tab, then *Set up…*. CopperEM suggests the pairs, buses and series parts from the names on
the board and from KiCad's net classes; you enter impedance, tolerance and matching limit, and confirm each row. In a project
file it is the `[si]` table, which makes the file `version = 3` (an older CopperEM refuses it instead of dropping the settings):

```toml
version = 3
board = "demo.kicad_pcb"

[[si.targets]]
label = "USB"
kind = "diff"             # or "single", with nets = [...]
ohm = 90.0
tol_pct = 10.0
rise_ps = 500.0           # optional: short stretches pass when their reflections stay within what the tolerance allows
skew_ps = 10.0            # optional: the largest delay difference inside a pair
confirmed = true
pairs = [["USB_D_P", "USB_D_N"]]

[[si.groups]]
name = "Byte lane 0"
limit = 10.0
unit = "ps"               # or "mm"
start = "U1"
end = "U4"
reference = "DQS0"        # optional: compare with this net, not with each other
confirmed = true
nets = ["DQ0", "DQ1", "DQS0"]
```

Under `[si]`: `series` (parts a signal passes through), `etch_um` (how much narrower the top of a trace is than its foot),
`mask_eps_r` (else the board file's value, else 3.3, KiCad's default) and `accepted` (broken planes you accept, each with its
place, length and reason: one that grows asks again). `emsolver run` writes `report-signals.html` and `signals.json` ([format](docs/signals-json.md)).

**Limits.** The method is checked against exact cases and a 3D field solver, not yet against a measured board. It is lossless and
leaves out the field inside the copper, so the real impedance is higher at low frequency: about 1 % at 1 GHz and 3 % at 100 MHz.
A via counts with its length, not with its own impedance; bends, connectors and crosstalk are not calculated, and neighbours
that run close are only named. A signal between a trace and its plane, or a pair with one half over the other, keeps the check
NOT SIGNED OFF. The board house's own spread is a warning, not part of the verdict. A large board takes minutes:
254 nets of the Kria K26 devboard take about 5 minutes on 4 cores. A changed limit alone is judged at once.

## What the engine does (M1)

| Part | Model |
|---|---|
| KiCad import | `.kicad_pcb` from KiCad 6 to 10 (net numbers or KiCad 10 net names), stackup with sub-layers, rotated and flipped footprints (checked against KiCad's own pcbnew), arcs, zone fills. Warns when a stored fill is missing or detectably stale (it overlaps another net's copper, reaches past its outline or lies in a keepout); a fill stale only from a larger clearance is not detected, so refill zones in KiCad before sign-off. |
| DC IR drop | Copper rasterised per layer (exact area coverage and copper length on every cell face), cut-cell conductance network (link conductance from the copper on the shared face, so tracks at any angle carry their exact resistance; a cell that holds two pieces of copper with a gap between them has a node for each, so a slit narrower than a cell still separates its sides), vias and plated holes as barrel resistances, pads as equipotential contacts, copper resistivity at the given temperature. Solved at h and h/2 (h/4 if needed): converged when the worst drop changes < 2 %. If it still changes more at h/4, a fine-grid check re-solves the copper around the source's and the worst load's pads at h/8 and h/16 (h/8 alone around very large pads): the change left there, plus the last change of all other copper (which alone must stay below 0.5 %), is held to the same 2 %. The reported drop stays the whole board's at h/4. Band for ±10 % copper thickness. |
| Net classes | Rules: switch node of a regulator, power, RF, high-speed, analog, low-speed. Every rule result is unconfirmed until accepted. |
| PDN Z(f) | Decap banks (auto-detected, grouped by value and package) + VRM R/L + plane capacitance, in series with the plane pair's cavity modes (dielectric and conductor loss). Tolerance envelope over ESL, DC-bias derating and εr corners. 80 points per decade, plus points around every peak of \|Z\| and of the envelope until the step there is 0.01 % in frequency, so high-Q anti-resonances are not missed. |
| GND return | Every DC job also solves the rail's return net (`ref_net`, default GND) with the same mesh and convergence rule; the rail's budget can include the GND rise of its own return (per-rail switch `gnd_in_budget`). A source without a pad on that net (a buck's inductor, a 0R link) takes a separate return source, `return_source = { ref = "U1" }`: the regulator that makes the supply, suggested from the board. A return that cannot be solved is named, and with the switch on the rail is NOT SIGNED OFF. |
| Power tree | Optional: every converter (LDO, buck, boost, buck-boost) and series part between one supply and the loads, solved together on one shared ground. A converter's input current follows from its output power, input voltage and efficiency range; the difference returns through its ground pads, so rails that share copper raise each other's ground as on the real board. Each load is checked at its own worst combination of all load currents. Read from the board, then checked and confirmed by you; efficiencies and resistances are never guessed. Series parts need a resistance, 0 Ω parts included. A part of the ground without a current, or a part not confirmed, keeps the rails NOT SIGNED OFF. |
| Signal integrity | Optional: the impedance along every trace or differential pair you give a target, its delay from pin to pin, and how well the signals of a group match. The copper of the board is cut across each trace; a 2D field solution of each cut gives capacitance and inductance per metre, with the real copper thickness, solder mask, coplanar pours, the partner of a pair and missing planes. Delay counts tracks, arcs, vias, series parts and the package delays KiCad has. Targets, tolerances and matching limits are never guessed. A broken reference plane, an unconfirmed entry or an assumed stackup keeps a check NOT SIGNED OFF. See [Signal integrity](#signal-integrity). |
| Decap mounting L | Per part: pads, escapes and vias to the plane pair, closed-form loop inductance (search stops at 10 mm: "not locally connected", flat default with a warning). Used in PDN as body ESL + mounting L with per-rail switch `computed_mount_l`; confirmed only while the mounting-L validation cases pass (within 20 % of the reference). |
| Focused 3D scene | One rail and its return in a board region as exploded copper sheets, via barrels and decap loops, coloured by a kept DC job (`view3d.scene`, capped at 25 MB, J grids at most 512 × 512 per layer). |
| Provenance | `manifest.json`: input and project hashes, engine version, settings, convergence, decap and VRM models with their sources, unconfirmed inputs, warnings with severity (`info`, `caution`, `unvalidated`), validation status. Identical inputs give byte-identical manifests. |

## Validation

Every case compares the engine with an answer that does not come from the engine
(`validation/README.md`):

| Case | Reference | Result |
|---|---|---|
| Strip resistance (aligned, unaligned, contact thinner than a cell) | ρ(L − contact)/(w·t) | within 0.5 % |
| Angled track (45°, 30°, 0.3 mm wide) | ρ(L − contact)/(w·t) | within 0.5 % at h = 0.2 mm |
| Annulus spreading | ln(b/a)/(2πσt) | 0.07 % to 0.5 % from h = 0.1 to 0.4 mm |
| Via into a plane | R_barrel + ln(b/r_w)/(2πσt) | within 0.12 % from h = 0.06 to 1.2 mm |
| Via chain | R_via / N | within 2 % |
| Decap series resonance | \|Z(f₀)\| = ESR | exact |
| Anti-resonance peak (Q ≈ 50, between grid points) | parallel tank, closed form | within 0.01 % in f and \|Z\| |
| Plane capacitance, first cavity mode | ε₀εᵣA/d, c/(2a√εᵣ) | 1 %, 2 % |

| Trace and pair impedance (striplines, square coax) | exact conformal mapping | within 0.1 % |
| Thick trace and pair under solder mask | openEMS (3D FDTD) | 0.4 % and 1.0 % in impedance, 0.1 % in velocity |

### The local field solve: built, not applied

The local correction above exists in the engine (`engine/src/emsolver/pdn/plane/local/`) and runs on every plane run,
but it changes no reading: each kind is applied only where its gate, recorded once against FastHenry
(`engine/src/emsolver/pdn/local_cases.json`, `validation/README.md` section "The local field solve against
FastHenry"), passes, and both were recorded as failing (2026-12-24). Each port of the set says so in its row and in an
INFO note ("not corrected: the local correction has not passed its FastHenry validation for multi-pin parts", or
two-pad parts), and the report's plane model section gives the gate's own reason. The relief and plate-pad flags
stay, so those rails are still never signed off; two-pad decaps on their plate still read high (safe). On Kria and
the demos no rail's verdict moves (`docs/kria-k26-plane-model.md`).

Why each gate fails (tolerances: field solve 5 %, corrected 2D 15 % per case and 8 % mean, ΔL's convergence 3 % of
L_2D(W)):

- **Multi-pin parts.** Four of 17 cases cannot be scored. On path_mixed_rail_spokes_far, path_rail_spokes_far_in_fill
  and the held-out local_th_connector, a GND via centred on the window's edge is kept with no pad, so its barrel finds
  no copper and the window's field solve fails (local_th_connector's own deck 2D also leaves J1 out, "none of its vias
  is in the plane mesh", so a window fix alone would not score it); the held-out local_three_pad_via_in2's window holds no GND pad (and on
  Kria J_SOM240_1's window, the 2D side at half the window's mesh size leaves the port out). Where
  the cases were scored, ΔL does not converge: halving the grid pitch moves it by more than 3 % of L_2D(W) on 7 cases
  (up to 12.89 %, held-out local_p6_c), and widening the window margin by 1.5 on 3 cases (up to 5.90 %). study_bridge
  reads −17.20 % after correction, because its bridge lies outside the window. The other scored cases read −5.90 to
  +1.39 % after correction, and the field solve alone is within 5 % on every case it was compared on.
- **Two-pad parts.** The required Kria case, decap C115's window, has no FastHenry reference: FastHenry needed
  19.1 GB for its Krylov vectors (794,947 meshes) on a 15 GB machine. The scored cases read −7.36 to +3.07 % after
  correction (mean |error| 4.49 %) and ΔL converges (at most 1.12 %), but the field solve misses 5 % on two held-out
  decks, +5.36 % (local_p2_gap0p1_body_c) and +6.02 % (local_p2_gap0p4_body_c), against extrapolated FastHenry values
  (gap0p1 from two levels, order 1 assumed; gap0p4 from three, observed order 0.40; +1.01 % and −0.32 % against their
  finest levels). Three of the 10 scored cases have FastHenry references that are not converged, and their finest level
  was used (path_plate_pad_p112_body_c, bracket 516.62 to 520.86 pH; path_plate_pad_p2_body_c, 481.03 to 547.26 pH; and
  the held-out local_p6_body_c, 497.00 to 583.79 pH). Most corrected two-pad cases read low (−7.4 to −3.2 %): within
  tolerance, but on the optimistic side.

What it would take to open them:

- multi-pin: a window rule that keeps a via on the window's edge with its pad (or moves the edge off it), a window for
  a part whose GND pad lies outside it, a 2D side that keeps J1 in local_th_connector's deck (its vias in the plane
  mesh), ΔL converged to 3 % in the grid pitch and the margin, and a port whose bridge
  lies outside its window kept out of the envelope or the bridge brought into the window;
- two-pad: a FastHenry reference for C115's window (more memory, or a deck that fits) and the two held-out field
  misses settled against converged FastHenry references, and converged references for path_plate_pad_p112_body_c,
  path_plate_pad_p2_body_c and local_p6_body_c;
- both: on Kria, the field solve and the 2D side of a window see different copper where other ports' path islands
  enter it (J_SOM240_1's window and SOM_5V0's decap windows), which has to be made the same first.
- both: a window built on Windows lists its corners in another order than on Linux (the geometry library is
  another compiler's build), so its digest differs and the record checks run on Linux only; the window has to
  come out the same on every platform before the correction is ever switched on.

Any change to the local package changes its version stamp, and the gate then fails closed until the record is
scored again (`validation/make_local_cases.py`, about an hour). The held-out decks have now been scored once; a
changed solver needs new held-out decks, written, run and recorded before it is scored.

Performance gate (`pytest -m perf`, target under 10 s): a 4-layer 100 × 100 mm board with two
planes, 200 vias and two BGA loads converges in about 4 s; a realistic one (power plane perforated
by ~2300 antipads, ~900 vias, an 8 × 8 BGA) in 10.2 to 10.8 s on the development machine, just
over the target.

## Known limits of M1

* PDN uses one lumped node for all decaps and a rectangular cavity for the plane (flagged in the
  results when the plane is irregular). A multi-port plane model is the next PDN step.
* Backdrilled vias are modelled over their full span (warned).
* Default decap models (ESR 20 mΩ, ESL by package + 0.3 nH mounting unless the rail uses the computed mounting L, no
  DC-bias derating) are
  marked unconfirmed and keep a result from being "validated" until replaced by datasheet or vendor
  values. Confirmation is per field: a `[[rail.decap]]` override confirms only the fields it gives,
  and a group counts as confirmed when C, ESR, ESL and derating all come from confirmed sources.
* A result is "validated" only when no `unvalidated` warning applies: default stackup (none in the
  file), unfilled or stale zone fills on a solved net, cell cap, mesh not converged, padstack / backdrill /
  custom-pad approximations, no plane cavity model, unconfirmed models.

## Licence

To be decided before release. The engine links only permissive libraries (NumPy, SciPy,
Shapely, pyamg). GPL tools are never linked; they will only run as separate processes.

## Licence

CopperEM is free to use, also for commercial work, but it is not open source: see [`LICENSE.txt`](LICENSE.txt). Third-party
software in it keeps its own licences (`THIRD_PARTY_NOTICES.txt` in every installation, Help > About).
