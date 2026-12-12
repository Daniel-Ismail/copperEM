# EM Solver desktop app (M1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship the EM Solver desktop app: a Tauri 2 + React workbench that looks and behaves like the approved mockup, drives the Python engine over JSON-RPC, and installs on Windows and Linux.

**Architecture:** The engine gains the few RPC methods the UI needs (board-view geometry, project open/save, findings, plane map, sign-off report) and is frozen with PyInstaller as the Tauri `externalBin` sidecar. The React app keeps all state in one Zustand store, talks to the engine through a typed JSON-RPC client over a pluggable transport (Tauri sidecar in the app, a WebSocket dev bridge in the browser and in tests), and draws the board with WebGL2 (copper meshes plus a heatmap texture whose colormap is applied in the shader). The board view is the largest element of a fixed, docked desktop shell.

**Tech Stack:** Python 3.11+ (engine, PyInstaller), Tauri 2 (Rust), React 19, TypeScript, Vite 8, Zustand 5, earcut, Vitest 5 + Testing Library (jsdom), Playwright 1.66 driving the system Chrome (`/usr/bin/google-chrome`) with SwiftShader WebGL.

**Spec:** `docs/superpowers/specs/2026-12-12-em-solver-design.md` (sections 2.6, 4, 5, 7.2, 8). UI source of truth: `docs/mockup/em-solver-mockup.dc.html` (the approved Design-canvas mockup: template in the HTML, behaviour in its `class Component`), screenshots `docs/mockup/board-fit.png` and `docs/mockup/board-zoomed.png`. RPC contract: `docs/rpc.md` (every task that adds or changes a method updates it in the same commit).

## Global Constraints

- Desktop behaviour (spec §4, Daniel): fixed full-window shell, `html, body, #root { height: 100%; overflow: hidden }`; the page never scrolls; toolbars, tab strips and the status bar never wrap (`white-space: nowrap`, overflow hidden, hidden scrollbars); no empty unpanelled area at any window size ≥ 1280 × 720; only panel bodies scroll, internally.
- The board viewport is the largest panel at every window size ≥ 1280 × 720, and covers ≥ 50 % of the window area at 1920 × 1080 with the default layout (Daniel, 2026-12-12 20:36).
- Board view interaction is KiCad-like: wheel zoom about the cursor, drag pan, double-click zoom, Home/F fit, Z zoom to selection, click selects track / pour / part (Shift adds), double-click on a track selects its whole bus.
- Layer colours = KiCad default theme: F.Cu `#C83434`, In1.Cu `#7FC87F`, In2.Cu `#CE7D2C`, B.Cu `#4D7FC4`, silkscreen `#F2EDA1`, board background `#001023`. In3.Cu and deeper: the KiCad default theme's values, taken from KiCad's `common/settings/builtin_color_themes.h` on gitlab.com/kicad/code/kicad (allowed host); record the values used in the ledger.
- Mockup tokens: app background `#0F1114`, deepest `#0B0C0E`, panel `#1B1D21`, panel header `#181A1E`, lines `#2B2F36` / `#24282E`, text `#EEF1F4`, secondary text `#AEB5BF`, muted `#8A929C`, accent `#6CB6FF`, ok `#7EC88A`, warn `#E3B341`, fail `#E5534B` (fail text `#FF8F87`), violet `#A48BE0`. UI font Inter 11.5 px (11 px secondary), numbers in JetBrains Mono. Fonts bundled from `@fontsource/inter` and `@fontsource/jetbrains-mono` (OFL); nothing is fetched from the network at run time.
- Tab labels exactly: `Net classification`, `Board · DC IR drop`, `PDN impedance`, and a disabled `3D fields · M3`. Overlay modes exactly: `Layout only`, `Voltage drop`, `Current density`. Colormaps exactly: `Turbo`, `Jet`, `Viridis`, `Cividis (CVD-safe)`. Scales exactly: `Percentile`, `Log`, `Linear`.
- Provenance (spec §4): every solved number on screen sits next to its convergence state; any result with a warning of severity `unvalidated` shows an `UNVALIDATED` badge; unconfirmed model values show `pending confirmation` and never count towards a PASS verdict.
- Units as `docs/rpc.md`: geometry mm, drop maps mV, current density A/mm, everything else SI; the UI formats with engineering prefixes (`8.50 mΩ`, `990 kHz`, `35.5 mV`).
- The engine is a separate process: the app never runs Python in-process; every engine call goes through `EngineClient`. A stopped engine shows `Engine stopped` with a Restart action in the status bar.
- Licensing (spec §5): npm and crate dependencies permissive only (MIT, BSD, ISC, Apache-2.0, OFL for fonts); Python additions permissive only. PyInstaller is a build tool (GPL with bootloader exception) and is not linked into the engine.
- Platforms: Windows and Linux installers (`nsis`/`msi`, `deb`/`appimage`); macOS best effort, untested.
- Package majors: react ^19, react-dom ^19, zustand ^5, vite ^8, @vitejs/plugin-react ^6, vitest ^5, @playwright/test ^1.66, earcut ^3, @tauri-apps/api ^2, @tauri-apps/cli ^2, @tauri-apps/plugin-shell ^2, plugin-dialog ^2, plugin-fs ^2; `typescript`: the newest major that vite, vitest and @vitejs/plugin-react accept (record the choice in the ledger). TypeScript `strict: true`.
- Commits end with the attribution trailer lines from the session (`Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and the `Claude-Session:` line).

## Review Focus

1. **The engine process dies or a call fails mid-run.** Pending calls reject, the status bar says `Engine stopped`, Restart starts a new engine and re-opens the project, and no result from a failed run is shown as current. Tests: Task 7 (`rejects pending calls when the transport closes`), Task 8 (`a failed DC run leaves no current result`), Task 17 (`restart re-opens the project`).
2. **The board file changes on disk, or another board is opened, while results exist.** Old results are marked stale and labelled `STALE` and are never drawn on new geometry. Test: Task 8 (`board change marks results stale`).
3. **Real boards larger than the demo:** 6–8+ copper layers, thousands of nets, 50 000+ shapes. Every `In*.Cu` gets its KiCad colour, the net list stays virtualised, and draw calls do not grow with the shape count. Tests: Task 6 (`layerColor covers In3..In30`), Task 10 (`draw calls are independent of shape count`), Task 12 (`renders a 5000-net list with at most 60 rows`).
4. **HiDPI (devicePixelRatio 2) and small windows (1280 × 720).** The canvas backing store follows the dpr, a click hits what is under the cursor, and the page neither scrolls nor wraps. Tests: Task 11 (`screen-to-world honours devicePixelRatio`), Task 19 (`selects a track by clicking it at dpr 1 and dpr 2`, `no page scroll at 1280x720 and 1920x1080`).
5. **Net names with special characters** (`/CPU/+0V85`, `Net-(U1-Pad3)`, `unconnected-(J1-Pin_2-Pad2)`, spaces, unicode). They work as keys, are never grouped into false buses, display intact and round-trip through the engine. Tests: Task 8 (`groupBuses never groups KiCad auto names`, `special-character net names round-trip`).

---

## File structure

```
engine/src/emsolver/
  rpc.py                 + project.open/save, pdn.planemap, report.export; board.open/geometry fields; findings
  project.py             + project_to_dict, save_project
  findings.py            NEW  Finding + dc_findings / pdn_findings (why + fix)
  pdn/cavity.py          + transfer_map
  pdn/planemap.py        NEW  plane_map, current_shares
  report.py              NEW  render_report, png_rgba
  cli.py                 run also writes report-<net>.html
engine/packaging/build_sidecar.py   NEW  PyInstaller one-file build -> app/src-tauri/binaries/emsolver-<triple>
app/
  package.json  vite.config.ts  tsconfig.json  index.html  playwright.config.ts
  dev/bridge.mjs                 WebSocket <-> `emsolver serve` relay (dev and tests only, never bundled)
  src/main.tsx  src/App.tsx
  src/theme/tokens.css  src/theme/layers.ts
  src/engine/types.ts  transport.ts  rpc.ts  decode.ts  tauriTransport.ts
  src/platform/platform.ts       Platform interface + browser and Tauri implementations
  src/store/store.ts             single Zustand store (createAppStore)
  src/nets/buses.ts
  src/board/camera.ts  mesh.ts  hit.ts  colormaps.ts  renderer.ts  sample.ts  BoardView.tsx  overlays/*.tsx
  src/plots/axes.ts  ZPlot.tsx
  src/shell/Shell.tsx  MenuBar.tsx  Toolbar.tsx  Tabs.tsx  Splitter.tsx  StatusBar.tsx
  src/panels/LayersPanel.tsx  NetTree.tsx  SelectionPanel.tsx  AnalysisSetup.tsx  RunQuality.tsx  Distribution.tsx
  src/views/ClassificationView.tsx  BoardTab.tsx  PdnView.tsx
  src/dock/Dock.tsx  Findings.tsx  Probes.tsx  SolverLog.tsx
  src/test-pages/renderer.html   WebGL harness page for Playwright
  e2e/*.spec.ts
  src-tauri/  Cargo.toml  tauri.conf.json  capabilities/default.json  src/main.rs  src/lib.rs  src/engine.rs
.github/workflows/ci.yml
```

Commands used below: engine tests `.venv/bin/python -m pytest <path> -q` from the repo root; app unit tests `npm --prefix app run test -- <path>`; e2e `npm --prefix app run e2e -- <spec>`; typecheck `npm --prefix app run typecheck`.

---

### Task 1: Board-view geometry over RPC

**Files:**
- Modify: `engine/src/emsolver/rpc.py`, `docs/rpc.md`
- Test: `engine/tests/test_rpc.py`

**Interfaces:**
- Consumes: `geometry.pad_polygon(p: Pad) -> Polygon`, `arcs.arc_points(start, mid, end, max_err=1e-6) -> list[Pt]`, `Board.footprints/pads/zones/arcs`.
- Produces (RPC, all mm):
  - `board.open` result gains `footprints: [{ref, value, lib_id, layer, at_mm: [x, y], angle_deg, bbox_mm: [x0, y0, x1, y1]}]`. `bbox_mm` = bounds of the union of the footprint's pad polygons grown by 0.25 mm; a footprint with no pads gets `at_mm ± 0.5`.
  - `board.geometry` result gains `pads: [{ref, number, net, poly: [[x, y], ...]}]` (pads with copper on the layer; `poly` = exterior ring of `pad_polygon`), `zones: [{net, rings: [[[x, y], ...], ...]}]` (filled rings of zones on the layer) and `arcs: [{net, points: [[x, y], ...], width}]` (`arc_points` with `max_err` = 1 µm).

- [ ] **Step 1: Write the failing tests**

```python
def test_board_open_lists_footprints_with_pad_bbox():
    with Server() as s:
        r = s.call("board.open", path=str(DEMO))["result"]
        u1 = next(f for f in r["footprints"] if f["ref"] == "U1")
        g = s.call("board.geometry", board_id=r["board_id"], layer="F.Cu")["result"]
        pts = [p for pad in g["pads"] if pad["ref"] == "U1" for p in pad["poly"]]
        x0, y0, x1, y1 = u1["bbox_mm"]
        assert all(x0 < x < x1 and y0 < y < y1 for x, y in pts)
        assert {"ref", "value", "lib_id", "layer", "at_mm", "angle_deg", "bbox_mm"} <= u1.keys()

def test_board_geometry_has_pads_zones_and_arcs():
    with Server() as s:
        bid = s.call("board.open", path=str(DEMO))["result"]["board_id"]
        g2 = s.call("board.geometry", board_id=bid, layer="In2.Cu")["result"]
        assert [z["net"] for z in g2["zones"]] == ["+0V85_CORE"] and len(g2["zones"][0]["rings"]) >= 1
        all_arcs = [a for L in ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")
                    for a in s.call("board.geometry", board_id=bid, layer=L)["result"]["arcs"]]
        assert len(all_arcs) == 1 and len(all_arcs[0]["points"]) >= 3 and all_arcs[0]["width"] > 0
        assert all(p["net"] is not None and len(p["poly"]) >= 4 for p in g2["pads"])
```

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/python -m pytest engine/tests/test_rpc.py -q -k "footprints or pads_zones"`
Expected: FAIL with `KeyError: 'footprints'` / `KeyError: 'pads'`.

- [ ] **Step 3: Add the fields in `m_board_open` and `m_board_geometry` in `rpc.py`, and document them in `docs/rpc.md`'s method table.**

- [ ] **Step 4: Run the RPC tests**

Run: `.venv/bin/python -m pytest engine/tests/test_rpc.py -q`
Expected: all pass.

- [ ] **Step 5: Commit** `git commit -m "engine: footprints, pads, zones and arcs over RPC for the board view"`

---

### Task 2: Project open and save

**Files:**
- Modify: `engine/src/emsolver/project.py`, `engine/src/emsolver/rpc.py`, `docs/rpc.md`
- Test: `engine/tests/test_project_io.py` (new), `engine/tests/test_rpc.py`

**Interfaces:**
- Consumes: `load_project(path) -> Project`, `rail_spec_from_dict(r, i) -> RailSpec`.
- Produces:
  - `project_to_dict(p: Project) -> dict` → `{"board": <path relative to the project file>, "rails": [<rail dict>], "overrides": {net: cls}}`, where a rail dict has exactly the keys of a `[[rail]]` table (`net, ref_net, voltage, ripple_pct, budget_pct, load_step_a, fmax_hz, temp_c, source: {ref}, sinks: [{ref, current_a}], port: {ref}`, and `vrm: {r_ohm, l_h, source}` and `decap: [...]` when present). This is the RPC `rail` shape.
  - `save_project(path: str | Path, board: str, rails: list[dict], overrides: dict[str, str]) -> str` writes a version-1 TOML file (own small writer: no new dependency) and returns its SHA-256. It validates every rail through `rail_spec_from_dict` before writing; a bad rail raises `ProjectError` and leaves any existing file untouched (write to `path + ".tmp"`, then `os.replace`).
  - RPC `project.open {path}` → `{path, board: <board.open result>, rails, overrides}`; `project.save {path, board, rails, overrides}` → `{path, sha256}`. Missing file → 1002; `ProjectError` → -32602 with its message.

- [ ] **Step 1: Write the failing tests**

```python
# engine/tests/test_project_io.py
def test_demo_project_round_trips(tmp_path):
    p = load_project(DEMO_PROJECT)
    d = project_to_dict(p)
    shutil.copy(DEMO_BOARD, tmp_path / "demo.kicad_pcb")
    save_project(tmp_path / "x.toml", d["board"], d["rails"], d["overrides"])
    q = load_project(tmp_path / "x.toml")
    assert [r.settings() for r in q.rails] == [r.settings() for r in p.rails]
    assert q.overrides == p.overrides

def test_save_rejects_bad_rail_and_keeps_file(tmp_path):
    f = tmp_path / "x.toml"; f.write_text("keep")
    with pytest.raises(ProjectError):
        save_project(f, "demo.kicad_pcb", [{"net": "N", "voltage": -1}], {})
    assert f.read_text() == "keep"

def test_special_net_names_survive(tmp_path):
    shutil.copy(DEMO_BOARD, tmp_path / "demo.kicad_pcb")
    rail = {**project_to_dict(load_project(DEMO_PROJECT))["rails"][0], "net": '/CPU/+0V85 "core"'}
    save_project(tmp_path / "x.toml", "demo.kicad_pcb", [rail], {"Net-(U1-Pad3)": "analog"})
    q = load_project(tmp_path / "x.toml")
    assert q.rails[0].net == '/CPU/+0V85 "core"' and q.overrides == {"Net-(U1-Pad3)": "analog"}
```

```python
# engine/tests/test_rpc.py
def test_project_open_returns_board_and_rails():
    with Server() as s:
        r = s.call("project.open", path=str(ROOT / "examples/demo/demo.project.toml"))["result"]
        assert r["board"]["layers"] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
        assert r["rails"][0]["net"] == "+0V85_CORE" and r["rails"][0]["sinks"][0] == {"ref": "U1", "current_a": 9.0}
        assert s.call("project.open", path="/nope.toml")["error"]["code"] == 1002
```

(`load_project` does not open the board, so a net name that is not on the board is fine in `test_special_net_names_survive`.)

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/python -m pytest engine/tests/test_project_io.py engine/tests/test_rpc.py -q -k "round_trips or bad_rail or special or project_open"`
Expected: FAIL with `ImportError: cannot import name 'project_to_dict'` and unknown method -32601.

- [ ] **Step 3: Implement `project_to_dict`, `save_project`, `m_project_open` and `m_project_save`; document both methods in `docs/rpc.md`.** TOML strings are written with basic-string escaping (`\"`, `\\`, control characters as `\uXXXX`); floats with `repr()` so they round-trip exactly.

- [ ] **Step 4: Run the engine suite**

Run: `.venv/bin/python -m pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit** `git commit -m "engine: project.open and project.save"`

---

### Task 3: Findings with why and fix

**Files:**
- Create: `engine/src/emsolver/findings.py`
- Modify: `engine/src/emsolver/rpc.py`, `docs/rpc.md`
- Test: `engine/tests/test_findings.py` (new), `engine/tests/test_rpc.py`

**Interfaces:**
- Consumes: `DcResult`, `DcSolution` (`j`, `vias`, `pad_drops`, `load_drops`, `grids`), `PdnResult` (`markers`, `z_target`, `f_max`, `decaps`, `unconfirmed`), `RailSpec`, `Board.vias`, stackup plating (25 µm default).
- Produces:

```python
@dataclass(frozen=True)
class Finding:
    id: str                 # "IR-001", "PDN-001", ...: rule prefix + running number per result
    severity: str           # "fail" | "warn" | "info"
    rule: str               # "DC-DROP" | "DC-BAND" | "VIA-CURRENT" | "PDN-TARGET" | "PDN-FMAX" | "PDN-CAVITY" | "MODEL-UNCONFIRMED"
    title: str
    why: str
    fix: str
    net: str | None
    layer: str | None
    at_mm: tuple[float, float] | None
    f_hz: float | None
    value: str              # formatted, e.g. "35.5 mV"
    limit: str              # formatted, e.g. "25.5 mV"

def dc_findings(board: Board, spec: RailSpec, r: DcResult) -> list[Finding]: ...
def pdn_findings(spec: RailSpec, r: PdnResult) -> list[Finding]: ...
def via_current_limit(drill_m: float, plating_m: float = 25e-6, dt_c: float = 10.0) -> float: ...
```

  RPC: `dc.result` and `pdn.run` gain `findings: [{id, severity, rule, title, why, fix, net, layer, at_mm, f_hz, value, limit}]`, sorted fail → warn → info.

  Rules (M1 set):
  - `DC-DROP` (fail): worst load drop > budget. `at_mm` = the worst sink pad; `why` names the load, drop, budget and % of V; `fix` names the layer and position of the highest |J| on the net (current crowding) and the connected via segment with the largest |current|.
  - `DC-BAND` (warn): nominal passes but the upper band value exceeds the budget.
  - `VIA-CURRENT` (warn): a connected via segment's |current| exceeds `via_current_limit`: IPC-2221 external-conductor formula applied to the barrel annulus, I = 0.048 · ΔT^0.44 · A^0.725 with A = π · drill · plating in mil² and ΔT = 10 °C (0.3 mm drill, 25 µm plating → 1.79 A ± 0.02 A). One finding per via, `at_mm` at the via.
  - `PDN-TARGET` (fail): `markers.M1` not null. `fix` by frequency band of M1: below 1 MHz → bulk capacitance / VRM loop bandwidth; 1–50 MHz → `n_extra` more parts of the decap group whose series resonance is nearest M1, with `n_extra = ceil(n · (|Z| / Z_target − 1))`; above 50 MHz → mounting inductance and spreading (closer placement, via-in-pad, thinner dielectric to the plane).
  - `PDN-FMAX` (fail): `markers.M2[1] > z_target`.
  - `PDN-CAVITY` (warn): `markers.M3` exists with its frequency below `f_max`.
  - `MODEL-UNCONFIRMED` (warn): one per unconfirmed decap group, listing `unconfirmed_fields`; `fix` = confirm the values; the group is excluded from sign-off until then.

- [ ] **Step 1: Write the failing tests**

```python
def test_demo_dc_fails_drop_at_u1(demo_board, demo_spec, demo_dc):
    f = dc_findings(demo_board, demo_spec, demo_dc)
    drop = [x for x in f if x.rule == "DC-DROP"]
    assert len(drop) == 1 and drop[0].severity == "fail" and drop[0].net == "+0V85_CORE"
    assert drop[0].value.endswith("mV") and drop[0].limit == "25.5 mV"
    u1 = [p for p in demo_board.pads if p.ref == "U1"]
    xs = [p.center[0] * 1e3 for p in u1]; ys = [p.center[1] * 1e3 for p in u1]
    assert min(xs) <= drop[0].at_mm[0] <= max(xs) and min(ys) <= drop[0].at_mm[1] <= max(ys)
    assert drop[0].why and drop[0].fix and drop[0].layer in ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")

def test_via_current_limit_ipc2221():
    assert via_current_limit(0.3e-3) == pytest.approx(1.79, abs=0.02)

def test_demo_pdn_target_below_1mhz_points_at_bulk_and_vrm(demo_spec, demo_pdn):
    t = [x for x in pdn_findings(demo_spec, demo_pdn) if x.rule == "PDN-TARGET"]
    assert len(t) == 1 and t[0].f_hz < 1e6 and "bulk" in t[0].fix.lower() and t[0].limit == "8.50 mΩ"

def test_mid_band_fix_counts_extra_parts():
    # synthetic PdnResult: M1 = (10 MHz, 2 x target); nearest-SRF group has n = 4 -> 4 more
    ...  # build PdnResult with one Decap(n=4) whose SRF is 10 MHz and markers M1 = (1e7, 2 * zt)
    assert "4 more" in finding.fix

def test_findings_sorted_fail_first(demo_board, demo_spec, demo_dc):
    sev = [x.severity for x in dc_findings(demo_board, demo_spec, demo_dc)]
    assert sev == sorted(sev, key=["fail", "warn", "info"].index)
```

  Fixtures `demo_board`, `demo_spec`, `demo_dc`, `demo_pdn` go in `engine/tests/conftest.py` (session scope; build from `examples/demo/demo.project.toml` with `run_rail`). The RPC test asserts `dc.result` and `pdn.run` both carry a non-empty `findings` list for the demo rail with the keys above.

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/python -m pytest engine/tests/test_findings.py -q`
Expected: FAIL with `ModuleNotFoundError: emsolver.findings`.

- [ ] **Step 3: Implement `findings.py` and add `findings` to `m_dc_result` and `m_pdn_run`; document in `docs/rpc.md`.**

- [ ] **Step 4: Run the engine suite**

Run: `.venv/bin/python -m pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit** `git commit -m "engine: findings with why and fix for DC and PDN results"`

---

### Task 4: PDN plane map and current share

**Files:**
- Modify: `engine/src/emsolver/pdn/cavity.py`, `engine/src/emsolver/pdn/run.py`, `engine/src/emsolver/rpc.py`, `docs/rpc.md`
- Create: `engine/src/emsolver/pdn/planemap.py`
- Test: `engine/tests/test_planemap.py` (new), `engine/tests/test_rpc.py`

**Interfaces:**
- Consumes: `CavityPlane`, `mode_counts`, `_axis`, `z_vrm`, `z_decap`, `plane_capacitance`, `find_plane`, `run_pdn`.
- Produces:
  - `transfer_map(p: CavityPlane, f: float, xs: np.ndarray, ys: np.ndarray, obs_w: float, eps_scale: float = 1.0) -> np.ndarray`: complex (len(ys), len(xs)) cavity transfer impedance from the port to observation points (m, from the plane's min corner), the (0,0) term excluded like `z_cavity`; the port keeps its sinc factors and each observation point gets a sinc factor of width `obs_w`. Evaluate it as Cx · C · Cyᵀ (per-axis cosine matrices times the modal coefficient matrix) over every mode up to `mode_counts(p)`.
  - `CavityPlane` gains `origin: tuple[float, float] = (0.0, 0.0)` (board coordinates of its min corner, m), set by `find_plane`.
  - `current_shares(f: np.ndarray, decaps, vrm, plane) -> dict[str, np.ndarray]`: complex share of the port current taken by `"VRM"`, each decap group by `name`, and `"Plane C"`; the shares sum to 1.
  - `plane_map(board, spec, decaps, vrm, f: float, n: int = 96) -> PlaneMap` with `@dataclass PlaneMap: x0_mm, y0_mm, h_mm, nx, ny, z_ohm: np.ndarray (ny, nx) float32 | NaN outside the plane copper, port_mm: tuple, z_port_ohm: float`. V(r) per 1 A at the port = 1 / Y_lumped(f) + transfer_map(port → r, obs_w = cell size). Cells outside the plane net's filled copper on the plane layer are NaN (Shapely `contains_xy`). `h_mm` = max(a, b) / n. `z_port_ohm` is evaluated at the port with `obs_w = port_w`, so it equals |Z(f)| of `pdn.run` at that frequency.
  - RPC `pdn.planemap {board_id, rail, f_hz, n?}` → `{f_hz, x0_mm, y0_mm, h_mm, nx, ny, z_ohm: <b64 float32 (ny, nx)>, port_mm, z_port_ohm}`; error 1001 `no plane pair for <net>/<ref_net>` when `find_plane` returns none.
  - `pdn.run` result gains `share: {name: [|share| per f]}` and `z_elem: {name: [|Z| per f]}` (the impedance of each element alone: VRM, each decap group with its n parts in parallel, plane C), both keyed like `current_shares`.

- [ ] **Step 1: Write the failing tests**

```python
def test_transfer_at_port_equals_self_impedance(demo_plane):
    p = demo_plane
    for f in (1e6, 3e8, 1e9):
        t = transfer_map(p, f, np.array([p.port[0]]), np.array([p.port[1]]), obs_w=p.port_w)[0, 0]
        assert t == pytest.approx(z_cavity(p, np.array([f]))[0], rel=5e-3)

def test_shares_sum_to_one(demo_spec, demo_pdn):
    s = current_shares(demo_pdn.f, demo_pdn.decaps, demo_pdn.vrm, demo_pdn.plane)
    assert np.allclose(sum(s.values()), 1.0, atol=1e-9) and {"VRM", "Plane C"} <= s.keys()

def test_plane_map_uniform_at_low_frequency(demo_board, demo_spec, demo_pdn):
    m = plane_map(demo_board, demo_spec, demo_pdn.decaps, demo_pdn.vrm, 1e3)
    z = m.z_ohm[np.isfinite(m.z_ohm)]
    assert z.max() / z.min() < 1.05 and np.isnan(m.z_ohm).any()

def test_plane_map_shows_mode_at_first_resonance(demo_board, demo_spec, demo_pdn):
    m = plane_map(demo_board, demo_spec, demo_pdn.decaps, demo_pdn.vrm, demo_pdn.markers["M3"][0])
    z = m.z_ohm[np.isfinite(m.z_ohm)]
    assert z.max() / z.min() > 3

def test_plane_map_at_port_matches_pdn_curve(demo_board, demo_spec, demo_pdn):
    f = 2e7
    m = plane_map(demo_board, demo_spec, demo_pdn.decaps, demo_pdn.vrm, f)
    assert m.z_port_ohm == pytest.approx(np.interp(f, demo_pdn.f, demo_pdn.z), rel=0.02)
```

  RPC test: `pdn.planemap` on the demo at 2e7 returns `nx * ny` float32 values after base64 decoding, and a rail on a net with no plane returns error 1001.

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/python -m pytest engine/tests/test_planemap.py -q`
Expected: FAIL with `ImportError: cannot import name 'transfer_map'`.

- [ ] **Step 3: Implement as specified; document `pdn.planemap` and `share` in `docs/rpc.md`.**

- [ ] **Step 4: Run the engine suite**

Run: `.venv/bin/python -m pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit** `git commit -m "engine: PDN plane map at a frequency and current share per element"`

---

### Task 5: Sign-off report (HTML)

**Files:**
- Create: `engine/src/emsolver/report.py`
- Modify: `engine/src/emsolver/cli.py`, `engine/src/emsolver/rpc.py`, `docs/rpc.md`, `README.md`
- Test: `engine/tests/test_report.py` (new), `engine/tests/test_rpc.py`, `engine/tests/test_cli.py`

**Interfaces:**
- Consumes: `Finding`, `dc_findings`, `pdn_findings` (Task 3), `validation_status` (`results.py`), `classify`, `__version__`.
- Produces:
  - `png_rgba(a: np.ndarray) -> bytes`: (h, w, 4) uint8 to PNG with `zlib` + `struct` only.
  - `render_report(board: Board, project_name: str, spec: RailSpec, dc: DcResult, pdn: PdnResult, generated_at: str) -> str`: one self-contained HTML page (inline CSS with `@page { size: A4; margin: 14mm }`, inline SVG log-log Z(f) with band, target and markers, one PNG data-URI drop map per layer with the Turbo colormap and a legend). Sections, in order: verdict, assumptions (rail settings, temperature, stackup), model sources (each decap group's values, source and confirmation; VRM source), convergence (h, Δ, converged), validation status with every `unvalidated` warning, findings (why and fix), warnings. Header: board file name, input SHA-256, engine version, `generated_at`.
  - Verdict exactly one of `PASS` (DC passed, no `PDN-TARGET` / `PDN-FMAX` finding, nothing unconfirmed, validation status `validated`), `FAIL` (any fail finding), `NOT SIGNED OFF` (otherwise: pending confirmation or unvalidated), each with a one-line reason.
  - CLI `emsolver run` writes `report-<net>.html` next to `results.npz` (net name made filesystem-safe: anything outside `[A-Za-z0-9_.-]` becomes `_`).
  - RPC `report.export {board_id, rail, dc_job_id, path}` → `{path, verdict}`; re-runs `pdn.run` for the rail and uses the kept DC result (1004 if it is gone).

- [ ] **Step 1: Write the failing tests**

```python
def test_png_rgba_is_a_valid_png():
    a = np.zeros((3, 5, 4), np.uint8); a[..., 0] = 255; a[..., 3] = 255
    b = png_rgba(a)
    assert b[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", b[16:24]) == (5, 3)

def test_demo_report_fails_and_names_everything(demo_board, demo_spec, demo_dc, demo_pdn):
    html = render_report(demo_board, "demo", demo_spec, demo_dc, demo_pdn, "2026-12-12T00:00:00Z")
    assert "FAIL" in html and demo_board.sha256 in html and "converged" in html.lower()
    for d in demo_pdn.decaps:
        assert d.name in html
    assert html.count("data:image/png;base64,") == 4 and "pending confirmation" in html.lower()

def test_report_is_deterministic(demo_board, demo_spec, demo_dc, demo_pdn):
    a = render_report(demo_board, "demo", demo_spec, demo_dc, demo_pdn, "2026-12-12T00:00:00Z")
    b = render_report(demo_board, "demo", demo_spec, demo_dc, demo_pdn, "2026-12-12T00:00:00Z")
    assert a == b
```

  CLI test: `emsolver run examples/demo/demo.project.toml --out <tmp>` leaves `report-_0V85_CORE.html` containing `FAIL`. RPC test: `report.export` after `dc.result` writes the file and returns `verdict == "FAIL"`.

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/python -m pytest engine/tests/test_report.py -q`
Expected: FAIL with `ModuleNotFoundError: emsolver.report`.

- [ ] **Step 3: Implement `report.py`, the CLI and RPC hooks; document `report.export` in `docs/rpc.md` and the report file in `README.md`.**

- [ ] **Step 4: Run the engine suite**

Run: `.venv/bin/python -m pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit** `git commit -m "engine: HTML sign-off report from the CLI and over RPC"`

---

### Task 6: App scaffold, theme and fixed shell

**Files:**
- Create: `app/package.json`, `app/vite.config.ts`, `app/tsconfig.json`, `app/index.html`, `app/src/main.tsx`, `app/src/App.tsx`, `app/src/theme/tokens.css`, `app/src/theme/layers.ts`, `app/src/shell/{Shell,MenuBar,Toolbar,Tabs,Splitter,StatusBar}.tsx`, `app/.gitignore`
- Test: `app/src/theme/layers.test.ts`, `app/src/shell/Shell.test.tsx`

**Interfaces:**
- Produces:
  - npm scripts: `dev` (vite), `build`, `typecheck` (`tsc --noEmit`), `test` (`vitest run`), `e2e` (`playwright test`), `bridge` (`node dev/bridge.mjs`), `tauri` (`tauri`).
  - `layerColor(name: string): string` (Global Constraints values; `*.Cu` names not in the table fall back to `#8A929C`).
  - `<Shell left right center dock status menu toolbar />`: CSS grid. Rows: menu bar 24 px, toolbar 30 px, main `1fr`, status bar 22 px. Main columns: left 264 px, centre `1fr`, right 300 px. The centre is a column of tab strip 26 px, the active view `1fr`, then a splitter and the dock (default 150 px, open minimum 96 px, collapsed 26 px). Left, right and dock collapse from toolbar toggles; Focus mode collapses all three. Collapsing changes the grid template, so the centre takes the space. No region ever scrolls the page.
  - Layout state lives in the store from Task 8; until then `Shell` takes `layout: {leftOpen, rightOpen, dockOpen, dockPx}` and `onLayout` props.
  - The menu bar is an in-app HTML menubar matching the mockup (`File Edit View Analysis Models Tools Window Help`), not a native menu, so it looks the same on Windows and Linux.

- [ ] **Step 1: Write the failing tests**

```ts
// layers.test.ts
test('KiCad default colours', () => {
  expect(layerColor('F.Cu')).toBe('#C83434'); expect(layerColor('In1.Cu')).toBe('#7FC87F')
  expect(layerColor('In2.Cu')).toBe('#CE7D2C'); expect(layerColor('B.Cu')).toBe('#4D7FC4')
})
test('layerColor covers In3..In30', () => {
  for (let i = 3; i <= 30; i++) expect(layerColor(`In${i}.Cu`)).toMatch(/^#[0-9A-F]{6}$/)
})
// Shell.test.tsx
test('collapsing the left panel gives its width to the centre', () => {
  const { container, rerender } = render(<Shell {...props} layout={{ leftOpen: true, rightOpen: true, dockOpen: true, dockPx: 150 }} />)
  const main = container.querySelector('[data-region="main"]') as HTMLElement
  expect(main.style.gridTemplateColumns).toBe('264px minmax(0, 1fr) 300px')
  rerender(<Shell {...props} layout={{ leftOpen: false, rightOpen: true, dockOpen: true, dockPx: 150 }} />)
  expect(main.style.gridTemplateColumns).toBe('0px minmax(0, 1fr) 300px')
})
test('global stylesheet pins the page', () => {
  const css = readFileSync('src/theme/tokens.css', 'utf8')
  expect(css).toMatch(/html,\s*body,\s*#root\s*\{[^}]*overflow:\s*hidden/)
})
test('tab labels are the mockup labels', () => {
  render(<Tabs active="board" onChange={() => {}} />)
  for (const t of ['Net classification', 'Board · DC IR drop', 'PDN impedance', '3D fields · M3']) expect(screen.getByRole('tab', { name: new RegExp(t) })).toBeTruthy()
  expect(screen.getByRole('tab', { name: /3D fields/ }).getAttribute('aria-disabled')).toBe('true')
})
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npm --prefix app run test -- src/theme src/shell`
Expected: FAIL (modules missing).

- [ ] **Step 3: Scaffold the Vite React-TS app, install the packages from Global Constraints plus `@testing-library/react`, `jsdom`, `ws`, `@fontsource/inter`, `@fontsource/jetbrains-mono`, and implement the theme and shell.** Toolbar buttons (mockup order): Open, Project list, Panel; Select, Probe, Measure; Zoom fit, Zoom in, Zoom out, Zoom to selection; Left / Bottom / Right panel toggles, Focus; Report; on the right a board caption and the accent `Run` button. Icons are inline SVG (no icon font, no network).

- [ ] **Step 4: Run tests and typecheck**

Run: `npm --prefix app run test -- src/theme src/shell && npm --prefix app run typecheck`
Expected: all pass, no type errors.

- [ ] **Step 5: Commit** `git commit -m "app: scaffold, mockup theme and fixed desktop shell"`

---

### Task 7: Engine client, transports and dev bridge

**Files:**
- Create: `app/src/engine/{types,transport,rpc,decode}.ts`, `app/dev/bridge.mjs`
- Test: `app/src/engine/rpc.test.ts`, `app/src/engine/decode.test.ts`, `app/src/engine/engine.int.test.ts`

**Interfaces:**
- Consumes: `docs/rpc.md` as amended by Tasks 1–5.
- Produces:
  - `types.ts`: `Rail`, `Warning {text; severity: 'info'|'caution'|'unvalidated'; net?}`, `Footprint`, `BoardInfo`, `LayerGeometry`, `ClassifiedNet {net; cls: NetClass; rule; reason; confirmed}`, `NetClass = 'power'|'switching'|'high_speed'|'rf'|'analog'|'low_speed'`, `Finding`, `DcResultWire`, `PdnResult`, `PlaneMapWire`, `ProjectInfo`, `GridInfo {x0_mm; y0_mm; h_mm; nx; ny}`, `DcProgress {job_id; step; steps; h}`, `LogLine {t: number; level: 'info'|'warn'|'error'; text: string}`, and `Methods`: a map from each method name to `{params, result}`.
  - `transport.ts`: `interface Transport { send(line: string): void; onLine(cb: (line: string) => void): () => void; onClose(cb: (reason: string) => void): () => void; close(): void }` and `class WebSocketTransport implements Transport { constructor(url: string) }`.
  - `rpc.ts`: `class EngineClient { constructor(t: Transport, log?: (l: LogLine) => void); call<M extends keyof Methods>(m: M, p: Methods[M]['params'], o?: { timeoutMs?: number }): Promise<Methods[M]['result']>; onNotify(m: 'dc.progress', cb: (p: DcProgress) => void): () => void; readonly state: 'ready'|'stopped' }` and `class EngineError extends Error { code: number }`. Behaviour: ids count up from 1; responses match by id in any order; a line that is not JSON, or a response to an unknown id, goes to `log` and is otherwise ignored; when the transport closes, every pending call rejects with `EngineError(-1, 'engine stopped')`, `state` becomes `stopped`, and later calls reject at once. There is no default timeout (`dc.result` waits for the job).
  - `decode.ts`: `decodeF32(b64: string, n: number): Float32Array` (little-endian, NaN kept; throws `RangeError` if the byte length ≠ 4n).
  - `dev/bridge.mjs`: `node dev/bridge.mjs [--port 8765]`. It listens on 127.0.0.1 only. Each WebSocket connection spawns one engine, `$EMSOLVER_PY -m emsolver serve` (default `../.venv/bin/python`, resolved from the app folder; on Windows `..\.venv\Scripts\python.exe`), relays lines both ways and kills the engine when the socket closes. It prints `bridge listening on ws://127.0.0.1:<port>` when ready. Dev and test only; never bundled.

- [ ] **Step 1: Write the failing tests**

```ts
test('matches responses out of order', async () => {
  const t = new FakeTransport(); const c = new EngineClient(t)
  const a = c.call('engine.version', {}); const b = c.call('board.open', { path: '/x' })
  t.reply({ id: 2, result: { board_id: 'b' } }); t.reply({ id: 1, result: { version: '0.1.0' } })
  expect(await a).toEqual({ version: '0.1.0' }); expect((await b).board_id).toBe('b')
})
test('keeps the engine error code', async () => {
  const t = new FakeTransport(); const c = new EngineClient(t)
  const p = c.call('dc.run', { board_id: 'b', rail })
  t.reply({ id: 1, error: { code: 1001, message: "net 'X' not found" } })
  await expect(p).rejects.toMatchObject({ code: 1001, message: "net 'X' not found" })
})
test('rejects pending calls when the transport closes', async () => {
  const t = new FakeTransport(); const c = new EngineClient(t)
  const p = c.call('dc.result', { job_id: 'j' }); t.close('exit 1')
  await expect(p).rejects.toMatchObject({ code: -1 }); expect(c.state).toBe('stopped')
  await expect(c.call('engine.version', {})).rejects.toMatchObject({ code: -1 })
})
test('dispatches dc.progress notifications', () => { /* t.emit({method:'dc.progress', params:{job_id:'j',step:1,steps:3,h:2e-4}}) -> cb called once with params */ })
test('decodeF32 keeps NaN and checks length', () => {
  const f = new Float32Array([1.5, NaN, -2]); const b64 = Buffer.from(f.buffer).toString('base64')
  const out = decodeF32(b64, 3); expect(out[0]).toBe(1.5); expect(Number.isNaN(out[1])).toBe(true)
  expect(() => decodeF32(b64, 4)).toThrow(RangeError)
})
// engine.int.test.ts (node environment; starts dev/bridge.mjs on a free port)
test('real engine: open, run DC, decode a map', async () => {
  const c = new EngineClient(new WebSocketTransport(url))
  expect((await c.call('engine.version', {})).version).toBe('0.1.0')
  const b = await c.call('board.open', { path: DEMO })
  expect(b.layers).toEqual(['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu'])
  const steps: number[] = []; c.onNotify('dc.progress', p => steps.push(p.step))
  const { job_id } = await c.call('dc.run', { board_id: b.board_id, rail: DEMO_RAIL })
  const r = await c.call('dc.result', { job_id })
  expect(r.converged).toBe(true); expect(steps.length).toBeGreaterThan(0)
  expect(decodeF32(r.drop_mv[2], r.grid.nx * r.grid.ny).length).toBe(r.grid.nx * r.grid.ny)
}, 60_000)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npm --prefix app run test -- src/engine`
Expected: FAIL (modules missing).

- [ ] **Step 3: Implement the types, transports, client, decoder and bridge.**

- [ ] **Step 4: Run the tests**

Run: `npm --prefix app run test -- src/engine && npm --prefix app run typecheck`
Expected: all pass, including the real-engine integration test.

- [ ] **Step 5: Commit** `git commit -m "app: typed JSON-RPC engine client, WebSocket dev bridge"`

---

### Task 8: Store, buses and project flow

**Files:**
- Create: `app/src/store/store.ts`, `app/src/nets/buses.ts`, `app/src/board/sample.ts`
- Test: `app/src/store/store.test.ts`, `app/src/nets/buses.test.ts`, `app/src/board/sample.test.ts`

**Interfaces:**
- Consumes: `EngineClient`, `EngineError`, `decodeF32`, wire types (Task 7).
- Produces:
  - `app/src/platform/platform.ts`: `interface Platform { openFileDialog(kind: 'project'|'board'): Promise<string | null>; saveFileDialog(kind: 'project'|'report-html'): Promise<string | null>; watchFile(path: string, cb: () => void): Promise<() => void>; printReport(htmlPath: string): Promise<void> }` and `browserPlatform`, which reads `?project=<abs path>` on start, otherwise asks for a path in a small in-app prompt, and whose `watchFile` does nothing. Task 17 adds `tauriPlatform`.
  - `app/src/board/camera.ts` with only the types `Box = {x0, y0, x1, y1}` and `Camera = {cx, cy, zoom}`; Task 9 adds the functions.
  - `groupBuses(nets: string[]): Bus[]`, `Bus = { name: string; nets: string[] }`. It groups nets that share a stem with a trailing index (`DQ0`, `DQ_0`, `DQ[0]`, `/CPU/A0`) when two or more share the stem; the name is `<stem>[lo..hi]` (`DDR_DQ[0..7]`, `/CPU/A[0..1]`). Differential pairs ending `_P`/`_N`, `P`/`N` or `+`/`-` become `<stem>±`. Nets starting `Net-(` or `unconnected-(` are never grouped. Indices sort numerically.
  - `sampleGrid(g: GridInfo, data: Float32Array, x: number, y: number): number | null`: nearest cell, `null` outside the grid or on NaN.
  - `createAppStore(client: EngineClient, platform: Platform)` returning a Zustand store with this state:
    - `engine: {status: 'starting'|'ready'|'stopped', version?}`
    - `project: {path?, boardPath, board: BoardInfo, rails: Rail[], overrides, dirty} | null`
    - `geometry: Record<string, LayerGeometry>`, `classes: ClassifiedNet[]`, `buses: Bus[]`
    - `tab: 'classification'|'board'|'pdn'`
    - `layout: {leftOpen, rightOpen, dockOpen, dockPx}`
    - `view: {activeLayer, visible: Record<string, boolean>, overlay: 'none'|'drop'|'j', colormap: 'turbo'|'jet'|'viridis'|'cividis', scale: 'percentile'|'log'|'linear', dimUnselected: boolean, traceColour: 'layer'|'class', silk: boolean}`
    - `camera: Camera | null`
    - `tool: 'select'|'probe'|'measure'`
    - `selection: {nets: string[], parts: string[], zones: string[] /* "<layer>#<index>" */, isolate: boolean}`
    - `activeRail: number`
    - `dc: {jobId?, progress?: DcProgress, result?: DcResult /* maps decoded to Float32Array */, error?: string, stale: boolean}`
    - `pdn: {result?: PdnResult, error?, stale}`
    - `planemap?: PlaneMap /* decoded */`, `cursorF?: number`
    - `probes: Probe[] {id, layer, x, y}`, `log: LogLine[]`, `staleBanner: boolean`
    - `cursor: {x, y, layer} | null`, `hint: string` (fed by the board view, shown in the status bar and the CURSOR panel)
  - Store actions:
    - project: `openProject(path)`, `openBoard(path)` (one empty rail template, rail setup required), `saveProject(path?)`, `updateRail(i, patch)`
    - classification: `classify()`, `overrideClass(net, cls)`, `confirmClass(net)`
    - analysis: `runDc()`, `runPdn()`, `runAll()`, `setCursorF(f)` (debounced 120 ms, then `pdn.planemap`)
    - view: `setTab`, `setLayout`, `setView(patch)`, `setCamera`, `setTool`, `setCursor`, `setHint`
    - selection: `select(kind: 'net'|'part'|'zone', id, {add})`, `selectBus(name, {add})`, `setIsolate(on)`, `clearSelection()`
    - probes: `addProbe(layer, x, y)`, `removeProbe(id)`, `clearProbes()`
    - `markBoardChanged()`: sets `dc.stale`, `pdn.stale` and `staleBanner`
    - `exportReport(kind: 'html'|'pdf')`
    - `restartEngine(newClient)`: swaps the client and re-opens the current project
  - `openProject` calls `project.open`, then `board.geometry` for every layer, then `nets.classify`. It sets `activeLayer` to the rail's plane layer (largest zone area of the rail net), or the first layer, and clears selection, probes and results.

- [ ] **Step 1: Write the failing tests**

```ts
// buses.test.ts
test('groups indexed nets', () => expect(groupBuses(['DDR_DQ1','DDR_DQ0','DDR_DQ10','DDR_DQ2'])).toEqual([{ name: 'DDR_DQ[0..10]', nets: ['DDR_DQ0','DDR_DQ1','DDR_DQ2','DDR_DQ10'] }]))
test('groups bracket and hierarchical names', () => {
  expect(groupBuses(['D[0]','D[1]']).map(b => b.name)).toEqual(['D[0..1]'])
  expect(groupBuses(['/CPU/A0','/CPU/A1']).map(b => b.name)).toEqual(['/CPU/A[0..1]'])
})
test('groups diff pairs', () => expect(groupBuses(['USB_D_P','USB_D_N']).map(b => b.name)).toEqual(['USB_D±']))
test('groupBuses never groups KiCad auto names', () => expect(groupBuses(['Net-(U1-Pad3)','Net-(U1-Pad4)','unconnected-(J1-Pin_2-Pad2)','unconnected-(J1-Pin_3-Pad3)'])).toEqual([]))
test('a lone net is not a bus', () => expect(groupBuses(['GND','DQ0'])).toEqual([]))
// sample.test.ts
test('nearest cell, null on NaN and outside', () => { /* 2x2 grid x0=0,y0=0,h=1, data [1,NaN,3,4]: (0.4,0.4)->1, (1.2,0.2)->null, (5,5)->null, (1.6,1.6)->4 */ })
// store.test.ts  (FakeClient: scripted results per method, records calls)
test('openProject loads board, every layer and classes', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  expect(client.calls.filter(c => c.method === 'board.geometry').map(c => c.params.layer)).toEqual(['F.Cu','In1.Cu','In2.Cu','B.Cu'])
  expect(s.getState().view.activeLayer).toBe('In2.Cu'); expect(s.getState().classes.length).toBeGreaterThan(0)
})
test('runDc records progress then a decoded result', async () => { /* progress notification then result; result.drop[2] instanceof Float32Array */ })
test('a failed DC run leaves no current result', async () => {
  client.fail('dc.run', 1001, "source U9 not found (close: U3)")
  await s.getState().runDc()
  expect(s.getState().dc.result).toBeUndefined(); expect(s.getState().dc.error).toContain('U9')
})
test('board change marks results stale', async () => {
  await s.getState().runDc(); s.getState().markBoardChanged()
  expect(s.getState().dc.stale).toBe(true); expect(s.getState().staleBanner).toBe(true)
  await s.getState().openProject('/p/other.toml'); expect(s.getState().dc.result).toBeUndefined()
})
test('Shift adds, plain click replaces, bus selects all members', () => { /* select net A, select B {add:true} -> [A,B]; select C -> [C]; selectBus('DDR_DQ[0..1]') -> both nets */ })
test('special-character net names round-trip', async () => {
  const net = '/CPU/+0V85 "core" µ'; await s.getState().overrideClass(net, 'power')
  expect(client.last('nets.classify').params.overrides[net]).toBe('power')
  await s.getState().saveProject(); expect(client.last('project.save').params.overrides[net]).toBe('power')
})
test('setCursorF debounces plane-map requests', async () => {
  vi.useFakeTimers(); s.getState().setCursorF(1e6); s.getState().setCursorF(2e6); s.getState().setCursorF(3e6)
  await vi.advanceTimersByTimeAsync(130)
  expect(client.calls.filter(c => c.method === 'pdn.planemap').map(c => c.params.f_hz)).toEqual([3e6])
})
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npm --prefix app run test -- src/store src/nets src/board/sample`
Expected: FAIL (modules missing).

- [ ] **Step 3: Implement `platform.ts` (interface and `browserPlatform`), the camera types, `buses.ts`, `sample.ts` and the store.**

- [ ] **Step 4: Run the tests**

Run: `npm --prefix app run test -- src/store src/nets src/board/sample && npm --prefix app run typecheck`
Expected: all pass.

- [ ] **Step 5: Commit** `git commit -m "app: single store, bus grouping and project flow"`

---

### Task 9: Camera, meshes and hit testing

**Files:**
- Create: `app/src/board/{camera,mesh,hit}.ts`
- Test: `app/src/board/camera.test.ts`, `app/src/board/mesh.test.ts`, `app/src/board/hit.test.ts`

**Interfaces:**
- Consumes: `LayerGeometry`, `Footprint`, `BoardInfo.outline_mm` (Task 7 types).
- Produces:
  - `camera.ts` (the `Box` and `Camera` types exist from Task 8; `zoom` is CSS px per mm):
    - `fit(b: Box, vw, vh, margin = 0.04): Camera`, `fitZoom(b, vw, vh): number`
    - `zoomAt(c, sx, sy, factor, vw, vh, lim: {min, max}): Camera`: the world point under (sx, sy) stays put
    - `worldToScreen(c, vw, vh, x, y): [number, number]` and `screenToWorld(c, vw, vh, sx, sy)`. KiCad's y axis points down, like the screen, so there is no flip.
    - `rulerTicks(lo, hi, pxPerMm, minPx = 60): { step, major: number[], minor: number[] }` with 1-2-5 steps
    - Zoom limits: 0.5× to 120× of the fit zoom (mockup `ZMIN`, `ZMAX`).
  - `mesh.ts`: `buildLayerMesh(g: LayerGeometry, netIds: Map<string, number>): LayerMesh`, with `LayerMesh = { positions: Float32Array /* x,y mm */; netId: Float32Array /* per vertex */; indices: Uint32Array; vias: Float32Array /* x, y, r, netId per via */ }`. Copper comes from `g.nets` (the engine's unioned copper per net, triangulated with earcut, holes included), so what is drawn is what the solver meshed. `netIdsFor(nets: string[]): Map<string, number>` numbers nets from 1, with 0 meaning none.
  - `hit.ts`: `class HitIndex { constructor(geom: Record<string, LayerGeometry>, footprints: Footprint[]); hit(layer: string, x: number, y: number, tolMm: number): Hit | null; netBox(net: string): Box | null; zoneBox(id: string): Box | null }`.
    - `Hit = {kind: 'track', net, layer, index} | {kind: 'via', net, index} | {kind: 'pad', ref, number, net} | {kind: 'zone', id, net, layer} | {kind: 'part', ref}`
    - Priority: via, then track/arc, then pad, then part bbox, then zone.
    - Uses a uniform 2 mm bucket grid over segment, pad and polygon bounding boxes.

- [ ] **Step 1: Write the failing tests**

```ts
test('fit centres the board', () => { const c = fit({ x0: 0, y0: 0, x1: 100, y1: 40 }, 1000, 500); expect(c.cx).toBe(50); expect(c.cy).toBe(20) })
test('zoomAt keeps the cursor point', () => {
  const c = fit(B, 1000, 500); const before = screenToWorld(c, 1000, 500, 310, 120)
  const z = zoomAt(c, 310, 120, 3.7, 1000, 500, { min: 0, max: 1e9 }); const after = screenToWorld(z, 1000, 500, 310, 120)
  expect(after[0]).toBeCloseTo(before[0], 9); expect(after[1]).toBeCloseTo(before[1], 9)
})
test('zoom is clamped to 0.5x..120x of fit', () => { /* factor 1e6 -> zoom == 120 * fitZoom; factor 1e-6 -> 0.5 * fitZoom */ })
test('ruler ticks use 1-2-5 steps', () => { expect(rulerTicks(0, 100, 10).step).toBe(10); expect(rulerTicks(0, 100, 3).step).toBe(20); expect(rulerTicks(0, 100, 1.5).step).toBe(50) })
test('square with a hole triangulates to 8 triangles', () => { /* g.nets = {N: [{outer: 10x10, holes: [4x4 centred]}]} -> indices.length === 24, every netId === id(N) */ })
test('hit priority and tolerance', () => {
  // track along y=5 from x=0..10 (w 0.2, net A), zone polygon 0..20 x 0..10 (net B), footprint U1 bbox 12..14
  expect(idx.hit('F.Cu', 5, 5.05, 0.05)?.kind).toBe('track'); expect(idx.hit('F.Cu', 5, 7, 0.05)).toMatchObject({ kind: 'zone', net: 'B' })
  expect(idx.hit('F.Cu', 13, 2, 0.05)).toMatchObject({ kind: 'part', ref: 'U1' }); expect(idx.hit('F.Cu', 50, 50, 0.05)).toBeNull()
})
test('hit query stays fast on 10k segments', () => { /* 10_000 random tracks; 1000 queries; mean < 1 ms */ })
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npm --prefix app run test -- src/board/camera src/board/mesh src/board/hit`
Expected: FAIL (modules missing).

- [ ] **Step 3: Implement the three modules.**

- [ ] **Step 4: Run the tests**

Run: `npm --prefix app run test -- src/board && npm --prefix app run typecheck`
Expected: all pass.

- [ ] **Step 5: Commit** `git commit -m "app: board camera, copper meshes and hit testing"`

---

### Task 10: WebGL2 renderer and colormaps

**Files:**
- Create: `app/src/board/colormaps.ts`, `app/src/board/renderer.ts`, `app/src/test-pages/renderer.html`, `app/src/test-pages/renderer.ts`, `app/playwright.config.ts`
- Test: `app/src/board/colormaps.test.ts`, `app/e2e/renderer.spec.ts`

**Interfaces:**
- Consumes: `Camera`, `worldToScreen`, `LayerMesh` (Task 9), `layerColor` (Task 6).
- Produces:
  - `COLORMAPS: Record<'turbo'|'jet'|'viridis'|'cividis', Uint8Array /* 256 × RGBA */>`. Turbo uses Google's published polynomial approximation (Apache-2.0); viridis and cividis use matplotlib's tables. Endpoints: viridis[0] = (68, 1, 84), viridis[255] = (253, 231, 37), cividis[0] = (0, 34, 78), cividis[255] = (254, 232, 56) (±1).
  - `scaleValues(v: Float32Array, mode: 'linear'|'log'|'percentile', range?: [number, number]): { t: Float32Array /* 0..1, NaN kept */; lo: number; hi: number; ticks: { t: number; label: string }[] }`. Percentile maps each finite value to its rank fraction (the mockup's nonlinear % legend); log floors at `hi / 1000`.
  - `class BoardRenderer`:
    - `constructor(canvas: HTMLCanvasElement)`
    - `setLayers(meshes: Record<string, LayerMesh>, order: string[])`, `setLayerStyle(layer, { visible, color, alpha })`
    - `setNetState(state: Uint8Array /* per net id: 0 normal, 1 highlight, 2 dim, 3 hidden */)`
    - `setHeatmap(layer: string | null, grid: GridInfo, t: Float32Array, lut: Uint8Array, opacity: number)`
    - `setOutline(ring: [number, number][])`
    - `render(cam: Camera, cssW: number, cssH: number, dpr: number)`
    - `stats(): { drawCalls: number; triangles: number }`, `dispose()`
  - Renderer behaviour:
    - Net state lives in a 1-D texture indexed by the per-vertex net id, so a selection change uploads only that texture.
    - The heatmap is an R8 texture (0–254 = t, 255 = NaN) with NEAREST sampling and a 256 × 1 LUT texture. NaN cells are discarded, which leaves the copper visible underneath. A colormap change re-uploads the LUT only.
    - Draw order: background `#001023`, board outline fill, inactive visible layers at 35 % alpha, active layer, vias, heatmap on the active layer.
    - Draw calls per frame ≤ 2 × visible layers + 3, whatever the shape count.
  - `playwright.config.ts`: `channel` unset, `launchOptions.executablePath: '/usr/bin/google-chrome'` (overridable by `CHROME_PATH`), args `['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist']`, `webServer` = `vite --port 5179` plus `node dev/bridge.mjs --port 8765`.

- [ ] **Step 1: Write the failing tests**

```ts
// colormaps.test.ts
test('LUT endpoints', () => { const v = COLORMAPS.viridis; expect([...v.slice(0, 3)]).toEqual([68, 1, 84]); expect([...v.slice(1020, 1023)]).toEqual([253, 231, 37]) })
test('percentile is monotonic and keeps NaN', () => {
  const r = scaleValues(new Float32Array([5, NaN, 1, 3, 3]), 'percentile')
  expect(Number.isNaN(r.t[1])).toBe(true); expect(r.t[2]).toBe(0); expect(r.t[0]).toBe(1); expect(r.t[3]).toBe(r.t[4])
})
test('log ticks are decades', () => expect(scaleValues(new Float32Array([0.1, 10, 100]), 'log').ticks.map(t => t.label)).toEqual(['0.1', '1', '10', '100']))
// e2e/renderer.spec.ts (harness page draws a synthetic 4-layer board from window.__scene)
test('copper is drawn in its KiCad colour', async ({ page }) => { /* F.Cu square at a known spot; readPixels at its centre ≈ #C83434 ±3 per channel */ })
test('NaN heatmap cells show the copper beneath', async ({ page }) => { /* heatmap with left half NaN over In2.Cu: left pixel ≈ #CE7D2C, right pixel = LUT colour */ })
test('draw calls are independent of shape count', async ({ page }) => {
  const s1 = await stats(page, 100); const s2 = await stats(page, 50_000)
  expect(s2.drawCalls).toBe(s1.drawCalls); expect(s2.drawCalls).toBeLessThanOrEqual(2 * 4 + 3)
})
test('dimmed nets draw darker than highlighted ones', async ({ page }) => { /* two nets, state [_,1,2]: pixel luminance highlight > dim */ })
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npm --prefix app run test -- src/board/colormaps && npm --prefix app run e2e -- renderer.spec.ts`
Expected: FAIL (modules and harness missing).

- [ ] **Step 3: Implement the colormaps, renderer, harness page and Playwright config.** Vite serves the harness at `/src/test-pages/renderer.html` in dev; it is excluded from the production build.

- [ ] **Step 4: Run the tests**

Run: `npm --prefix app run test -- src/board && npm --prefix app run e2e -- renderer.spec.ts`
Expected: all pass.

- [ ] **Step 5: Commit** `git commit -m "app: WebGL2 board renderer with shader colormaps"`

---

### Task 11: Board view (the hero canvas)

**Files:**
- Create: `app/src/board/BoardView.tsx`, `app/src/board/overlays/{Rulers,Legend,Navigator,ZoomControl,Tooltip,Measure,Probes}.tsx`, `app/src/views/BoardTab.tsx`
- Test: `app/src/board/BoardView.test.tsx`

**Interfaces:**
- Consumes: the store (Task 8), `HitIndex`, camera functions (Task 9), `BoardRenderer`, `scaleValues`, `COLORMAPS` (Task 10), `sampleGrid` (Task 8).
- Produces:
  - `<BoardView rendererFactory?: (c: HTMLCanvasElement) => BoardRenderer />`. Tests inject a stub renderer.
  - The canvas fills the board area edge to edge. A ResizeObserver keeps the backing store at `cssSize × devicePixelRatio`. `screenToWorld` is called with CSS pixels, so hits stay exact at any dpr.
  - Overlays, all inside the board area:
    - top ruler 18 px and left ruler 34 px, in mm with 1-2-5 steps and a cursor mark
    - legend at top right (unit, gradient, tick labels, scale-mode caption)
    - navigator mini-map at bottom left (board thumbnail and viewport rectangle; click recentres)
    - zoom control at bottom right (`−`, zoom %, `+`, fit)
    - hover tooltip (net, class, item kind, layer; drop in mV and |J| in A/mm when a DC result exists)
    - crosshair, measure line with distance, Δx and Δy in mm, and probe markers
  - `BoardTab` = overlay toolbar row (`Overlay: Layout only | Voltage drop | Current density`, `Colormap`, `Scale`) and `BoardView`; the toolbar row is 30 px and never wraps.
  - Interaction:

| Input | Effect |
|---|---|
| Wheel | Zoom about the cursor by `1.0015 ** -deltaY`, clamped |
| Left-drag (select tool) or middle-drag | Pan |
| Double-click empty board | Zoom ×2 about the point |
| Double-click a track | Select its bus if it belongs to one, else its net |
| Home or F | Fit |
| `+` / `−` | Zoom about the centre |
| Z | Zoom to selection bounds |
| Esc | Clear the selection and any measure in progress |
| S / P / M | Select / Probe / Measure tool |
| Arrow keys | Pan by 10 % of the view |
| Click (select tool) | Hit → select (Shift adds); empty → clear |
| Click (probe tool) | Add a probe on the active layer |
| Click, click (measure tool) | Measure |
| Right-click | In-app menu: `Highlight net`, `Isolate net`, `Zoom to net`, `Copy coordinates`; the browser menu never shows |

  - Net state: selected nets highlight; with `dimUnselected` or `isolate` the others dim (isolate hides them); `traceColour: 'class'` tints by class colour.
  - Results labelled `STALE` show as a pill on the legend.
  - Status-bar feed: the store holds `cursor: {x, y} | null` and `hint: string`, which the view updates.

- [ ] **Step 1: Write the failing tests**

```ts
test('wheel zooms about the cursor', () => { /* fire wheel at (300,200) deltaY -500: world point under (300,200) unchanged in store camera; zoom grew */ })
test('Home fits the board', () => { /* zoom in, key Home: camera equals fit(board bbox) */ })
test('click selects the hit; Shift adds; empty clears', () => { /* stub HitIndex returns track net A then net B: selection.nets [A] then [A,B]; click empty -> [] */ })
test('double-click on a bus member selects the whole bus', () => { /* hit track net DDR_DQ1, buses include DDR_DQ[0..1] -> selection.nets both */ })
test('probe tool adds a probe with the map value', () => { /* store has DC result; press P, click -> probes.length 1; Probes overlay shows "x.x mV" */ })
test('screen-to-world honours devicePixelRatio', () => { /* window.devicePixelRatio = 2: canvas.width === 2 * clientWidth; click at CSS (100,80) passes world coords of CSS (100,80) to hit() */ })
test('context menu is the app menu, not the browser one', () => { /* fireEvent.contextMenu returns false (defaultPrevented) and shows 'Isolate net' */ })
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npm --prefix app run test -- src/board/BoardView`
Expected: FAIL (module missing).

- [ ] **Step 3: Implement `BoardView`, the overlays and `BoardTab`.** Match the mockup's overlay placement and styling (`docs/mockup/board-zoomed.png`).

- [ ] **Step 4: Run the tests**

Run: `npm --prefix app run test -- src/board && npm --prefix app run typecheck`
Expected: all pass.

- [ ] **Step 5: Commit** `git commit -m "app: board view with KiCad-style zoom, pan, select, probe and measure"`

---

### Task 12: Left panel: board layers, nets and buses, display

**Files:**
- Create: `app/src/panels/LayersPanel.tsx`, `app/src/panels/NetTree.tsx`, `app/src/panels/DisplayPanel.tsx`
- Test: `app/src/panels/LeftPanel.test.tsx`

**Interfaces:**
- Consumes: store state `project.board.stackup`, `classes`, `buses`, `selection`, `view`; actions `select`, `selectBus`, `setIsolate`, `setView`, `setCamera` (zoom to net via `HitIndex.netBox`).
- Produces:
  - **`BOARD` section** (`LayersPanel`). One row per copper layer: `L<n> <name> · <role>`, where role is `signal`, the plane net name for the rail's plane layer (`PWR`), or `GND` when a GND zone fills it. Each row shows a KiCad colour swatch, thickness in µm, an eye toggle and an `ACTIVE` pill on the active layer. Clicking a row sets the active layer. Rows never wrap.
  - **`NETS & BUSES` section** (`NetTree`):
    - a filter box (placeholder `Filter, e.g. DDR or USB`) and `Clear`
    - a tree of buses (expandable, with `<n> nets`) and loose nets
    - each row has a checkbox (highlight), a class colour bar, the name, and a right-aligned hint (`L3 · Power`, or the routed length when known)
    - click selects, Shift adds, double-click zooms to the net, right-click opens `Highlight`, `Isolate`, `Zoom to`, `Override class…`
    - rows are 22 px, windowed by hand (no library): only visible rows plus 10 overscan are in the DOM
  - **`DISPLAY` section** (`DisplayPanel`): `Dim everything not selected`, `Silkscreen and refdes`, `Trace colour` (`By layer (KiCad)` / `By net class`).

- [ ] **Step 1: Write the failing tests**

```ts
test('renders a 5000-net list with at most 60 rows', () => { /* 5000 nets; panel height 600: querySelectorAll('[data-row]').length <= 60 */ })
test('filter narrows the tree', () => { /* type 'DQ' -> only DDR_DQ bus and members */ })
test('bus row click selects all members, Shift adds', () => {})
test('layer row click sets the active layer; eye hides it', () => {})
test('active layer shows the ACTIVE pill and thickness', () => { /* In2.Cu 17 µm row has text 'ACTIVE' and '17 µm' */ })
test('dim checkbox drives view.dimUnselected', () => {})
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npm --prefix app run test -- src/panels/LeftPanel`
Expected: FAIL.

- [ ] **Step 3: Implement the three panels and stack them in the left column (Board, Nets & buses with `flex: 1`, Display), each with the mockup's 24 px section header.**

- [ ] **Step 4: Run the tests**

Run: `npm --prefix app run test -- src/panels && npm --prefix app run typecheck`
Expected: all pass.

- [ ] **Step 5: Commit** `git commit -m "app: layers, nets-and-buses tree and display panel"`

---

### Task 13: Net classification tab

**Files:**
- Create: `app/src/views/ClassificationView.tsx`
- Test: `app/src/views/ClassificationView.test.tsx`

**Interfaces:**
- Consumes: `classes`, `buses`, `dc`, `pdn`, actions `overrideClass`, `confirmClass`, `select`, `selectBus`, `setTab`.
- Produces:
  - Net table: columns `Net / bus`, `Class`, `Spec`, `Worst result`, `Status`, then a `Highlight` action.
    - Class is a dropdown over the six classes.
    - Spec is the rail budget and target for power nets, else `—`.
    - Worst result is the max drop or worst |Z| margin for the solved rail net.
    - Status is one of `Fail`, `Pass`, `Planned` (class has no M1 analysis), `Review class` (unconfirmed) or `Confirm IBIS` (high-speed nets: IBIS is M2).
    - Bus rows aggregate their members' class, shown as `Mixed` when the members differ.
  - Rules table: columns `Rule`, `Class`, `Matches`, `Source`, built from the classifier's `rule` and `reason` with counts per rule.
  - A `Classification sources` panel (`Net names`, `KiCad pins`, `IBIS`, `Datasheets`) with counts. IBIS and Datasheets show `M2`.

- [ ] **Step 1: Write the failing tests**

```ts
test('override changes the class and marks the project dirty', async () => { /* select 'analog' for net X -> overrideClass called; project.dirty true */ })
test('unconfirmed rows say Review class; Confirm clears it', () => {})
test('bus row with mixed member classes shows Mixed', () => {})
test('Highlight selects the net and switches to the board tab', () => {})
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npm --prefix app run test -- src/views/ClassificationView`
Expected: FAIL.

- [ ] **Step 3: Implement the view.**

- [ ] **Step 4: Run the tests**

Run: `npm --prefix app run test -- src/views && npm --prefix app run typecheck`
Expected: all pass.

- [ ] **Step 5: Commit** `git commit -m "app: net classification tab with overrides and rules"`

---

### Task 14: Right panel: cursor, selection, distribution, analysis setup, run quality

**Files:**
- Create: `app/src/panels/{CursorPanel,SelectionPanel,Distribution,AnalysisSetup,RunQuality}.tsx`
- Test: `app/src/panels/RightPanel.test.tsx`

**Interfaces:**
- Consumes: store `cursor`, `selection`, `dc`, `pdn`, `project.rails[activeRail]`, `geometry`, `project.board.footprints`; actions `updateRail`, `runDc`, `runPdn`, `runAll`.
- Produces (right column, top to bottom, mockup section titles):
  - `CURSOR`: drop at the cursor in large mono (`30.20 mV`), `% of rail · V`, `J` and layer/net. Without a result it shows `Hover the board` and the help text from the mockup.
  - `SELECTION`: details by kind:
    - net: class, layers, worst drop on it
    - part: ref, value, layer, pad count, nets, and its load current and worst drop under it when it is a sink
    - zone: net, layer, area in mm²
    - via: current in A against its IPC-2221 limit
  - `DISTRIBUTION OVER PLANE AREA`: a 24-bin canvas histogram of drop over the active layer's copper cells, coloured by the colormap, with the budget line, `median · p95` and the share of area above budget.
  - `ANALYSIS SETUP`: rail fields Net (power-class nets), Voltage, Source ref, Sinks (ref + A, add/remove), Budget %, Ripple %, Load step A, f_max, Temperature °C. It shows the derived `Z_target = V · ripple / ΔI` live, and the `Run` buttons. A field that is not a positive number blocks Run with an inline message. Setup errors (1001) show the engine's message under the field it names.
  - `RUN QUALITY`: mesh h, Δ %, `converged` ✓ or ✗, solver, tolerance band (`band_v` as `32.3–39.5 mV`), and validation label `Validated` or `UNVALIDATED` with the list of `unvalidated` warnings, then cautions. `Pending confirmation` lists each unconfirmed decap group with its fields, and a `Confirm` button that writes `confirmed = true` and `source = "user"` for that group into the rail's `decap` list (`updateRail`).

- [ ] **Step 1: Write the failing tests**

```ts
test('Z_target derives from V, ripple and load step', () => { /* 0.85 V, 3 %, 3 A -> text '8.50 mΩ' */ })
test('invalid input blocks Run', () => { /* voltage '-1' -> Run disabled, message 'must be a positive number' */ })
test('setup error shows under the named field', () => { /* dc.error "source U9 not found (close: U3)" -> shown under Source */ })
test('UNVALIDATED label whenever a warning is unvalidated', () => { /* dc.result.warnings [{severity:'unvalidated', text:'default stackup'}] -> 'UNVALIDATED' and the text */ })
test('every solved number sits next to its convergence state', () => { /* CURSOR and SELECTION show '✓ converged' or '✗ not converged' near the value */ })
test('Confirm writes a confirmed decap override', () => {})
test('histogram has 24 bins and reports share above budget', () => {})
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npm --prefix app run test -- src/panels/RightPanel`
Expected: FAIL.

- [ ] **Step 3: Implement the panels; the right column scrolls internally when its sections exceed the height (sections keep their headers).**

- [ ] **Step 4: Run the tests**

Run: `npm --prefix app run test -- src/panels && npm --prefix app run typecheck`
Expected: all pass.

- [ ] **Step 5: Commit** `git commit -m "app: cursor, selection, distribution, analysis setup and run quality panels"`

---

### Task 15: PDN impedance tab

**Files:**
- Create: `app/src/plots/axes.ts`, `app/src/plots/ZPlot.tsx`, `app/src/views/PdnView.tsx`
- Test: `app/src/plots/axes.test.ts`, `app/src/views/PdnView.test.tsx`

**Interfaces:**
- Consumes: `pdn.result` (`f, z, z_lo, z_hi, z_target, f_max, markers, decaps, share, z_elem, findings`), `planemap`, `cursorF`, `setCursorF`, `COLORMAPS`, `scaleValues`.
- Produces:
  - `logTicks(lo: number, hi: number): { major: number[]; minor: number[] }`
  - `fmtEng(v: number, unit: string, digits = 3): string`, e.g. `fmtEng(0.0085, 'Ω') === '8.50 mΩ'`, `fmtEng(990e3, 'Hz') === '990 kHz'`
  - `nearestIndex(f: number[], x: number): number` (binary search in log space)
  - `<ZPlot />` on a canvas at dpr, log-log, drawing:
    - the tolerance band `z_lo..z_hi` as a fill and |Z| as a line
    - `Z_target` solid up to `f_max`, dashed beyond, and a vertical `f_max` line
    - markers M1–M3 with labels
  - Hovering snaps the cursor to the nearest sample and calls `setCursorF`. Toggles: `Tolerance band`, `Per-bank curves`; per-bank curves draw `z_elem` for each element in muted colours.
  - `PdnView` layout:
    - Left: the plot, taking the largest share.
    - Right column:
      - `Cursor`: f, |Z|, margin to target
      - `Plane map at cursor`: a 2D canvas heatmap of `planemap.z_ohm` with the plane outline and port marker, captioned `rectangular approximation`
      - `Share of current at cursor`: horizontal bars per element
      - `Target derivation`: Rail V, Ripple budget, Load step, Z target, Valid to
    - Under the plot: the markers table (`Marker | Frequency | Interpretation`) and the decap table (`Decap bank | Qty | C | ESR | ESL | Derate | Model source`, with an unconfirmed row showing `pending confirmation`).

- [ ] **Step 1: Write the failing tests**

```ts
test('log ticks are decades', () => expect(logTicks(1e5, 1e9).major).toEqual([1e5, 1e6, 1e7, 1e8, 1e9]))
test('engineering format', () => { expect(fmtEng(0.0085, 'Ω')).toBe('8.50 mΩ'); expect(fmtEng(990e3, 'Hz')).toBe('990 kHz'); expect(fmtEng(0.0355, 'V')).toBe('35.5 mV') })
test('nearestIndex snaps in log space', () => expect(nearestIndex([1e5, 1e6, 1e7], 2.9e5)).toBe(0))
test('hover sets the cursor frequency', () => { /* mouse move at plot x for 1 MHz -> setCursorF(≈1e6) */ })
test('markers table lists M1, M2, M3 with interpretations', () => {})
test('unconfirmed decap row shows pending confirmation', () => {})
test('plane map panel draws when a plane map arrives', () => { /* store.planemap set -> canvas putImageData called with nx*ny pixels */ })
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npm --prefix app run test -- src/plots src/views/PdnView`
Expected: FAIL.

- [ ] **Step 3: Implement axes, plot and view.**

- [ ] **Step 4: Run the tests**

Run: `npm --prefix app run test -- src/plots src/views && npm --prefix app run typecheck`
Expected: all pass.

- [ ] **Step 5: Commit** `git commit -m "app: PDN impedance tab with linked plane map"`

---

### Task 16: Dock (findings, probes, solver log) and status bar

**Files:**
- Create: `app/src/dock/{Dock,Findings,Probes,SolverLog}.tsx`
- Modify: `app/src/shell/StatusBar.tsx`
- Test: `app/src/dock/Dock.test.tsx`, `app/src/shell/StatusBar.test.tsx`

**Interfaces:**
- Consumes: `dc.result.findings`, `pdn.result.findings`, `probes`, `log`, `engine`, `dc.progress`, `cursor`, `camera`, `hint`; actions `select`, `setView`, `setCamera`, `setTab`, `setCursorF`, `removeProbe`, `clearProbes`.
- Produces:
  - Dock tabs `Findings (<n>)`, `Probes (<n>)`, `Solver log`, plus a collapse chevron. When the dock is collapsed, clicking a tab opens it.
  - **Findings table:** `Sev | Rule | Finding | Location | Value | Limit`, plus a per-row action. Severity is a `FAIL` / `WARN` / `INFO` pill. The Finding cell shows the title with the why underneath, and the fix behind a `Fix` disclosure. Clicking a DC finding selects its net, makes its layer active, switches to the board tab and centres the camera on `at_mm` with a 4 mm-wide view. Clicking a PDN finding switches to the PDN tab and sets `cursorF = f_hz`.
  - **Probes table:** `#`, Layer, X, Y, Drop (mV), |J| (A/mm), delete; plus `Clear probes`. Values re-sample after every DC run.
  - **Solver log:** engine lines and progress with time stamps; warnings coloured by severity.
  - **Status bar,** left to right, never wrapping:
    - engine dot and state (`Ready`, `Solving 2/3 · h 0.10 mm`, `Engine stopped` with `Restart`)
    - last run summary (`DC solve converged in 613 ms`)
    - node count
    - net · layer
    - cursor `x 58.50 y 24.20 mm`
    - hint text
    - `zoom 260 %`
    - grid step
    - `KiCad link` state: always `KiCad link: off` in this plan; the bridge plan wires it up

- [ ] **Step 1: Write the failing tests**

```ts
test('clicking a DC finding focuses it on the board', () => { /* finding {net:'+0V85_CORE', layer:'In2.Cu', at_mm:[92.5,33]} -> selection.nets ['+0V85_CORE'], view.activeLayer 'In2.Cu', tab 'board', camera.cx 92.5 */ })
test('clicking a PDN finding moves the Z(f) cursor', () => { /* f_hz 9.9e5 -> tab 'pdn', cursorF 9.9e5 */ })
test('probe values update after a new DC run', () => {})
test('status bar shows Engine stopped with Restart', () => { /* engine.status 'stopped' -> text 'Engine stopped', button 'Restart' */ })
test('status bar never wraps', () => { /* root style whiteSpace 'nowrap', overflow 'hidden' */ })
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npm --prefix app run test -- src/dock src/shell/StatusBar`
Expected: FAIL.

- [ ] **Step 3: Implement the dock and status bar, and assemble `App.tsx`. Shell slots:**
  - left: Layers, Nets & buses, Display
  - centre: Tabs, then the active view, then the dock
  - right: Cursor, Selection, Distribution, Analysis setup, Run quality
  - Menu and toolbar actions wire to store actions.

- [ ] **Step 4: Run all unit tests**

Run: `npm --prefix app run test && npm --prefix app run typecheck`
Expected: all pass.

- [ ] **Step 5: Commit** `git commit -m "app: findings, probes and solver log dock; status bar; app assembly"`

---

### Task 17: Tauri shell, sidecar process and platform services

**Files:**
- Create: `app/src-tauri/{Cargo.toml,build.rs,tauri.conf.json,capabilities/default.json,src/main.rs,src/lib.rs,src/engine.rs,icons/*}`, `app/src/engine/tauriTransport.ts`
- Modify: `app/src/platform/platform.ts`, `app/src/main.tsx`
- Test: `app/src-tauri/src/engine.rs` (unit tests), `app/src/engine/tauriTransport.test.ts`, `app/src/platform/platform.test.ts`

**Interfaces:**
- Consumes: `Transport`, `EngineClient`, store `restartEngine`, `markBoardChanged`, `exportReport`.
- Produces:
  - **`tauri.conf.json`:**
    - productName `EM Solver`, identifier `dev.emsolver.app`
    - main window 1600 × 960, minimum 1280 × 720, title `EM Solver`
    - `bundle.externalBin: ["binaries/emsolver"]`, `bundle.targets: ["deb", "appimage", "nsis", "msi"]`
    - plugins: shell, dialog, fs (with `watch`)
  - **Capabilities:** the sidecar `binaries/emsolver` with exactly the args `["serve"]`, dialog open/save, fs watch and read on paths the user picked. Nothing else.
  - **`engine.rs`:**
    - `EngineProcess::spawn(app: &AppHandle) -> Result<EngineProcess>` starts the sidecar. When the environment variable `EMSOLVER_DEV_CMD` is set (debug builds only), it runs that command line instead (e.g. `../.venv/bin/python -m emsolver serve`).
    - Each stdout line is emitted as event `engine://line` (String), each stderr line as `engine://log`, and exit as `engine://exit {code}`.
    - Commands: `engine_send(line: String)` and `engine_restart()`.
    - The child is killed on `RunEvent::Exit` and on main-window close.
    - `fn dev_command(var: Option<&str>) -> Option<(String, Vec<String>)>` splits the variable (quotes respected) and is unit-tested.
  - **`TauriTransport implements Transport`:** `send` invokes `engine_send`. `onLine` listens to `engine://line` and `onClose` to `engine://exit`.
  - **`tauriPlatform implements Platform`** (interface from Task 8): dialogs through plugin-dialog; `watchFile` through plugin-fs `watch`, debounced 500 ms; `printReport(htmlPath)` opens the report in a new `report` webview window and calls `window.print()` there, so the print dialog's "Save as PDF" printer gives the PDF.
  - **Startup:** `main.tsx` picks `TauriTransport` and `tauriPlatform` under Tauri (`'__TAURI_INTERNALS__' in window`), else `WebSocketTransport('ws://127.0.0.1:8765')` and `browserPlatform`. It calls `engine.version` with a 15 s timeout, then sets `engine.status`.
  - **Watching:** opening a project watches its board file. A change calls `markBoardChanged()`, and the banner `Board file changed on disk — results are stale. [Re-solve]` appears above the board.
  - **Restart:** after `engine://exit` the status bar offers Restart. It invokes `engine_restart`, builds a new client and calls `restartEngine`, which re-opens the project because board ids belong to the old process.

- [ ] **Step 1: Write the failing tests**

```rust
#[test] fn dev_command_splits_quoted_args() {
    assert_eq!(dev_command(Some(r#""/p a/python" -m emsolver serve"#)),
               Some(("/p a/python".into(), vec!["-m".into(), "emsolver".into(), "serve".into()])));
    assert_eq!(dev_command(None), None); assert_eq!(dev_command(Some("  ")), None);
}
```

```ts
test('TauriTransport sends through engine_send and receives lines', async () => { /* vi.mock('@tauri-apps/api/core') invoke spy; mock event listen: emit 'engine://line' -> onLine cb receives it */ })
test('exit event closes the transport', () => {})
test('restart re-opens the project', async () => { /* store with project open; restartEngine(newClient) -> newClient got project.open with the same path */ })
test('browserPlatform reads ?project=', () => {})
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd app/src-tauri && cargo test` and `npm --prefix app run test -- src/engine/tauriTransport src/platform`
Expected: FAIL (crate and modules missing).

- [ ] **Step 3: Install the Linux build prerequisites, then implement.** Prerequisites: `apt-get install -y libwebkit2gtk-4.1-dev libgtk-3-dev librsvg2-dev libayatana-appindicator3-dev patchelf`. Implement the Tauri crate, transport and platform. Generate icons with `npx tauri icon` from a simple SVG mark in the accent colour (the mockup's logo glyph).

- [ ] **Step 4: Run the tests and a debug build**

Run: `cd app/src-tauri && cargo test && cd .. && npm run test && EMSOLVER_DEV_CMD="../.venv/bin/python -m emsolver serve" npm run tauri build -- --debug --no-bundle`
Expected: tests pass; the debug binary builds.

- [ ] **Step 5: Commit** `git commit -m "app: Tauri shell with engine sidecar, dialogs, file watch and restart"`

---

### Task 18: Installers and CI

**Files:**
- Create: `engine/packaging/build_sidecar.py`, `engine/tests/test_sidecar.py`, `.github/workflows/ci.yml`
- Modify: `app/package.json` (script `build:sidecar`), `pytest.ini` (marker `sidecar`), `README.md`

**Interfaces:**
- Consumes: `emsolver.__main__`, Tauri config (Task 17).
- Produces:
  - **`build_sidecar.py`:** `python engine/packaging/build_sidecar.py [--out app/src-tauri/binaries]`.
    - Runs PyInstaller `--onefile --name emsolver` on `engine/src/emsolver/__main__.py`, with the hidden imports scipy and pyamg need (`scipy.sparse.csgraph._validation`, `pyamg.*` collected).
    - Copies the result to `<out>/emsolver-<host triple>[.exe]`. The host triple is the `host:` line of `rustc -vV`, the Tauri `externalBin` convention.
    - Prints the output path.
  - **`test_sidecar.py`,** marked `sidecar` and deselected by default like `perf`: builds the sidecar into a tmp dir and runs `<bin> serve`. Over stdio it checks that `engine.version` returns `0.1.0`, `board.open` on the demo returns a board_id, and `dc.run` + `dc.result` returns `converged: true` (proof that scipy and pyamg are inside the frozen binary).
  - **`ci.yml`:** matrix `ubuntu-24.04`, `windows-latest`. Steps:
    1. set up Python 3.12, `pip install -e engine[dev] pyinstaller`
    2. `pytest -q` (engine and validation)
    3. Node 22, `npm ci` in `app`, `npm run typecheck`, `npm test`
    4. Linux only: install the webkit packages and run `npx playwright test` with Chrome stable
    5. `python engine/packaging/build_sidecar.py`, then `npm run tauri build`
    6. upload `app/src-tauri/target/release/bundle/**` as an artifact
  - **`README.md`:** an "App" section covering dev mode (`npm run bridge` + `npm run dev`, or `EMSOLVER_DEV_CMD=… npm run tauri dev`), the sidecar build and installers.

- [ ] **Step 1: Write the failing sidecar test (above).**

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/python -m pytest engine/tests/test_sidecar.py -m sidecar -q`
Expected: FAIL (`build_sidecar.py` missing).

- [ ] **Step 3: Implement `build_sidecar.py`, the CI workflow, the npm script and the README section.** `.venv/bin/pip install pyinstaller` first.

- [ ] **Step 4: Build the sidecar, run its test and build the Linux installers**

Run: `.venv/bin/python -m pytest engine/tests/test_sidecar.py -m sidecar -q && .venv/bin/python engine/packaging/build_sidecar.py && npm --prefix app run tauri build -- --bundles deb,appimage`
Expected: sidecar test passes; `app/src-tauri/target/release/bundle/deb/EM Solver_*.deb` exists and `dpkg -c` on it lists `usr/bin/emsolver`.

- [ ] **Step 5: Commit** `git commit -m "build: PyInstaller engine sidecar, Linux and Windows installers, CI workflow"`

---

### Task 19: End-to-end acceptance on the demo board

**Files:**
- Create: `app/e2e/acceptance.spec.ts`, `app/e2e/helpers.ts`
- Test: itself

**Interfaces:**
- Consumes: the whole app in the browser through `browserPlatform` (`?project=<abs path to examples/demo/demo.project.toml>`), the real engine through the dev bridge (Task 10 `webServer`).
- Produces: the acceptance checks below and full-window screenshots `app/e2e/__screenshots__/{board-1920,board-1280,pdn-1920,classification-1920}.png` for visual review.

- [ ] **Step 1: Write the tests**

```ts
test('no page scroll at 1280x720 and 1920x1080', async ({ page }) => {
  for (const vp of [{ width: 1280, height: 720 }, { width: 1920, height: 1080 }]) {
    await page.setViewportSize(vp); await openDemo(page)
    const s = await page.evaluate(() => ({ h: document.scrollingElement!.scrollHeight, ch: innerHeight, w: document.scrollingElement!.scrollWidth, cw: innerWidth }))
    expect(s.h).toBe(s.ch); expect(s.w).toBe(s.cw)
  }
})
test('board view is the largest panel and >= 50% at 1920x1080', async ({ page }) => { /* boxes of [data-region] elements; board area max; board.w*board.h >= 0.5*1920*1080 */ })
test('nothing wraps in toolbars, tabs and status bar', async ({ page }) => { /* each [data-nowrap] element: scrollHeight <= clientHeight + 1 */ })
test('run DC: converged, finding, heatmap', async ({ page }) => { /* Run -> status 'converged'; Findings tab shows FAIL DC-DROP; legend shows 'Drop [mV]' */ })
test('clicking the finding zooms to U1', async ({ page }) => { /* zoom text > 100 % ; camera centre within U1 bbox */ })
test('wheel zoom keeps the point under the cursor', async ({ page }) => {})
test('selects a track by clicking it at dpr 1 and dpr 2', async ({ page, browser }) => { /* compute screen position of a known +0V85_CORE track midpoint via window.__emsolver.worldToScreen; click; selection panel shows +0V85_CORE; repeat in a context with deviceScaleFactor 2 */ })
test('probe tool reads a drop value', async ({ page }) => {})
test('PDN: markers and a linked plane map', async ({ page }) => { /* PDN tab, Run PDN -> M1 M2 M3 rows; hover plot -> plane map canvas non-empty and caption 'rectangular approximation' */ })
test('HTML report export', async ({ page }) => { /* exportReport('html') with browserPlatform save path -> file exists, contains 'FAIL' */ })
```

  `window.__emsolver` (dev builds only) exposes `{ store, worldToScreen }` for tests.

- [ ] **Step 2: Run them; fix what fails in the task that owns the code, with a failing unit test first**

Run: `npm --prefix app run e2e -- acceptance.spec.ts`
Expected: all pass; four screenshots written.

- [ ] **Step 3: Look at every screenshot against `docs/mockup/board-zoomed.png`.** Check: panels filled, no empty area, board largest, KiCad colours, legend and overlays placed as in the mockup, nothing clipped. Fix gaps and re-run.

- [ ] **Step 4: Run everything**

Run: `.venv/bin/python -m pytest -q && npm --prefix app run typecheck && npm --prefix app run test && npm --prefix app run e2e`
Expected: all pass.

- [ ] **Step 5: Commit** `git commit -m "app: end-to-end acceptance tests on the demo board"`
