# CopperEM KiCad bridge (M1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Link CopperEM and a running KiCad 10 PCB Editor: an "Open in CopperEM" toolbar button, cross-probing both ways, Solve live board, zone-fill checks with a refill button, KiCad net classes and stackup over the link, snapshots of live solves, findings sent back as a KiCad selection, optional markers on User.Comments, and a version handshake, without ever making file-based solving depend on KiCad.

**Architecture:** Three new pieces. (1) A KiCad add-on folder (`plugin.json`, icons, a std-only Rust launcher `copperem-kicad` and `launch.json`) that CopperEM's Tools menu installs; KiCad runs the launcher with `KICAD_API_SOCKET` / `KICAD_API_TOKEN` in its environment, the launcher writes them to a private hand-off file and starts CopperEM (or the running window takes over through the single-instance plugin). (2) A link process `emsolver link` (same frozen sidecar binary, its own process) that speaks JSON-RPC on stdio like `emsolver serve` and talks to KiCad through `kicad-python` 0.9.3 behind a small `KicadPort` interface. (3) App and engine changes: KiCad item uuids through the engine model and RPC, zone-fill checks, live boards that are never signed off, and the store/UI for link state, cross-probe and the new actions.

**Tech Stack:** Python 3.11+ (engine, link, `kicad-python` 0.9.3 + `pynng`, `protobuf`, `zstandard`), Rust (Tauri 2 shell, std-only launcher crate, `tauri-plugin-single-instance` ^2), React 19 / TypeScript / Zustand 5 (app), Vitest, Playwright, real KiCad 10.0.9 in the official container image for integration tests.

**Spec:** `docs/superpowers/specs/2026-12-14-kicad-bridge-design.md` (snapshot of the approved Claude Doc https://claude.ai/artifact/Qw8qhXVnQMUH6WjdWArNjW, including "Your five additions"). Earlier spec for context: `docs/superpowers/specs/2026-12-12-em-solver-design.md` §7.1. RPC contract: `docs/rpc.md` (every task that adds or changes an engine or link method updates it in the same commit).

## Global Constraints

- KiCad 10.0 and later only; developed and tested against KiCad 10.0.9 (`kicad/kicad:10.0.9`, digest `sha256:a76312572fee46b01e877c387935de542c5715d5c538ae7a6b3557663e92cc10`). Platforms: Windows and Linux (Daniel, 2026-12-14); macOS is out of scope.
- `kicad-python==0.9.3` (MIT) and its dependency closure, pinned in `engine/packaging/sidecar-constraints.txt`; every Python, npm and crate addition is permissive (MIT, BSD, ISC, Apache-2.0, PSF, Zlib). `tauri-plugin-single-instance` is MIT/Apache-2.0.
- **A link failure never blocks solving.** The link is its own process; no engine code imports `kipy`; a crashed, hung or absent link or KiCad only changes the link state in the status bar.
- **CopperEM never edits the board on its own.** Product code calls exactly two board-changing KiCad APIs, each only from a user's button press: `refill_zones` and creating/removing marker items on `User.Comments` (`BL_Cmts_User`). It never calls `set_enabled_layers`, `save`, `save_as`, `revert`, `update_items` or anything that writes a copper layer. (The test rig in `tools/kicad-rig/` may; it is never bundled.)
- **LIVE results are never signed off:** a board opened with `live: true` yields `NOT SIGNED OFF` with the reason `solved live from KiCad (board not saved)` unless the verdict is `FAIL`.
- **Stale or missing zone fills are never signed off:** they produce warnings of severity `unvalidated` (codes `ZONE-STALE`, `ZONE-UNFILLED`).
- **The KiCad token never appears on a command line, in a log line, in an RPC result or in the webview.** It travels launcher → hand-off file (owner-only, deleted after reading) → Rust state → the link process's environment (`EMSOLVER_KICAD_TOKEN`).
- Local only: the link connects to KiCad's local IPC socket (`ipc://...`) and nothing else.
- Polling budgets: KiCad selection every 250 ms; open board document every 1 s; board-text hash only while a LIVE result is shown, at most once per `max(2 s, 10 × the last hash's duration)`; lost KiCad is retried every 2 s.
- Identifiers: add-on folder and identifier `dev.copperem.kicad`; action identifier `open`, name `Open in CopperEM`, description `Open this board in CopperEM and link the two`; launcher binary `copperem-kicad` (`copperem-kicad.exe` on Windows); marker group name `CopperEM markers`; marker labels start with `CopperEM `.
- Exact UI copy: status bar `KiCad link: off`, `KiCad link: connecting…`, `KiCad link: KiCad <version> · <board file name>`, `KiCad link: other board open (<board file name>)`, `KiCad link: lost`, `KiCad link: KiCad <version> not supported`; badges `LIVE`, `STALE`; actions `Solve live board`, `Select in KiCad`, `Select top vias in KiCad`, `Refill zones in KiCad`, `Place markers in KiCad`, `Clear markers in KiCad`, `Install KiCad plugin…`, `Remove KiCad plugin`.
- Link error codes: 2001 KiCad not reachable, 2002 KiCad version not supported, 2003 not supported by this KiCad, 2004 no board open in KiCad, 2005 User.Comments layer is off, 2006 KiCad busy (timeout), 2007 not connected.
- Engine units and conventions as `docs/rpc.md` (mm on the wire); uuids are KiCad's lowercase 36-character strings, `""` when the file has none.
- Commits end with the attribution trailer lines from the session (`Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and the `Claude-Session:` line).

## Review Focus

1. **KiCad closes, crashes, or the API is switched off mid-session.** The link reports `lost` within 2 s, pending link calls reject with 2001, the app keeps solving files, and the link reconnects by itself when KiCad is back. Tests: Task 6 (`test_lost_kicad_reports_lost_and_reconnects`), Task 11 (`lost link leaves engine calls working`).
2. **The wrong board:** a different board, a second KiCad window, a renamed board, or a new board with no file yet. Cross-probe turns off and the status names KiCad's board; Solve live board still works (it solves KiCad's board). Tests: Task 6 (`test_board_change_is_notified`, `test_unsaved_board_has_null_path`), Task 11 (`unsaved KiCad board offers Solve live`), Task 12 (`no cross-probe while another board is open`).
3. **Large boards:** selecting GND (thousands of items) is one batched call; a 50 MB live board goes KiCad → link → compressed file → engine and never through the webview; hash polling keeps to its duty cycle. Tests: Task 6 (`test_select_batches_one_call`), Task 7 (`test_board_hash_respects_duty_cycle`, `test_snapshot_writes_zst_not_rpc`), Task 13 (`solve live passes a path, not text`).
4. **Install paths:** spaces and non-ASCII in paths, a Documents folder redirected to OneDrive, `KICAD_DOCUMENTS_HOME`, several KiCad versions installed, an AppImage install (`current_exe` is a temporary mount). The plugin lands where KiCad looks and the launcher starts the right CopperEM. Tests: Task 9 (`launches_app_path_with_spaces`), Task 10 (`plugin_dirs_*` table tests, `appimage_uses_APPIMAGE`).
5. **Echo and races in cross-probe:** CopperEM selects in KiCad, the 250 ms poll sees that change and must not bounce it back or re-frame; fast alternating selections settle on the last one. Tests: Task 6 (`test_own_selection_is_not_echoed`), Task 12 (`kicad selection echo is ignored`, `last selection wins`).

---

## File structure

```
tools/kicad-rig/                       NEW (dev/test only, never bundled)
  rig.py                               KicadRig: KiCad 10.0.9 pcbnew in Docker on a private Xvfb, API socket in a temp dir
  make_boards.py                       KiCad-saved test boards via `kicad-cli pcb upgrade` and the API
examples/demo-kicad10/                 NEW  demo.kicad_pcb (saved by KiCad 10, uuids), demo.project.toml
engine/tests/data/kicad10_cmts.kicad_pcb  NEW  same board with User.Comments enabled (markers tests)
engine/src/emsolver/
  model.py                             + uuid on Pad, Track, Arc, Via, Footprint; Board.live
  notes.py                             + Note.code
  io/kicad.py                          + uuids, .kicad_pcb.zst input, ZONE-UNFILLED code, fill_notes call
  fills.py                             NEW  fill_notes(board): ZONE-STALE
  findings.py                          + Finding.parts / Finding.vias; ZONE-FILL rule
  classify.py                          + rule 7: KiCad net class
  stackup_compare.py                   NEW  compare_stackup(board, kicad_layers)
  report.py                            + live -> NOT SIGNED OFF, source line
  rpc.py                               + live boards, uuids, items, board.compare_stackup, nets.classify netclasses
  cli.py                               + `emsolver link`
  link/__init__.py  link/port.py  link/kipy_port.py  link/server.py   NEW
engine/tests/fake_kicad.py             NEW  FakePort
engine/packaging/                      + kicad-python closure pins, hidden imports, licence allow-list check
app/kicad-launcher/                    NEW  std-only Rust crate, bin `copperem-kicad`
app/kicad-plugin/                      NEW  plugin.json template, icons (24/48 px, light/dark)
app/src-tauri/src/proc.rs              (renamed from engine.rs) child process manager used for engine and link
app/src-tauri/src/kicad.rs             NEW  hand-off, link commands, plugin install/remove/status
app/src/link/                          NEW  client.ts, crossprobe.ts, types.ts
app/src/store/store.ts                 + link slice, live provenance
app/src/shell/*, app/src/dock/Findings.tsx, app/src/panels/*  UI wiring
app/dev/bridge.mjs                     + /link endpoint
app/e2e/kicad.spec.ts                  NEW  real-KiCad browser e2e (EMSOLVER_KICAD_RIG=1)
docs/rpc.md, docs/kicad.md (NEW user guide), README.md
.github/workflows/ci.yml               + kicad job; launcher tests in the app job
```

---

### Task 1: Real-KiCad test rig and KiCad-saved boards

**Files:**
- Create: `tools/kicad-rig/rig.py`, `tools/kicad-rig/make_boards.py`, `tools/kicad-rig/README.md`
- Create: `examples/demo-kicad10/demo.kicad_pcb`, `examples/demo-kicad10/demo.project.toml`, `engine/tests/data/kicad10_cmts.kicad_pcb`
- Create: `engine/tests/test_kicad10_boards.py`; Modify: `engine/tests/conftest.py`, `pytest.ini`

**Interfaces:**
- Produces: `KicadRig(board: Path, image: str = DEFAULT_IMAGE)` context manager in `tools/kicad-rig/rig.py` with `.socket: str` (`ipc:///…/api.sock`), `.display: str`, `.home: Path` (the container user's HOME on the host), `.restart()`, `.exec(*cmd) -> str`, `.screenshot(path)`; `DEFAULT_IMAGE = "kicad/kicad:10.0.9@sha256:a76312572fee46b01e877c387935de542c5715d5c538ae7a6b3557663e92cc10"`, overridable with env `KICAD_IMAGE` (e.g. `mirror.gcr.io/kicad/kicad:10.0.9`).
- Produces: pytest marker `kicad` and fixture `kicad_rig` (session scope) in `engine/tests/conftest.py`, skipping unless `EMSOLVER_KICAD_RIG=1`; it imports the rig by path (`tools/kicad-rig/rig.py`).

Facts from the spike (use them, don't rediscover): run the container as uid 1000 with `HOME=/home/kicad`, `DISPLAY` set to a private Xvfb display, `/tmp/.X11-unix` mounted, a host dir mounted at `/tmp/kicad` (KiCad creates `api.sock` there), the board dir at `/work`, and `<home>/.config/kicad/10.0/kicad_common.json` = `{"api": {"enable_server": true}}`. The first-run "Welcome to KiCad 10.0" wizard (window `KiCad Setup`) blocks every API call with `KiCad is not ready to reply` until dismissed (Cancel, then Yes); a stale `~<name>.kicad_pcb.lck` in the board dir raises an "already open" dialog (delete lock files before start). The image has `kicad-cli` (with `pcb upgrade`) but no Xvfb or xdotool: use the host's. The board is ready when `kipy.KiCad(socket_path=…).get_version()` succeeds and `get_board()` returns.

- [ ] **Step 1: Write the failing tests** in `engine/tests/test_kicad10_boards.py`:
  - `test_demo_kicad10_is_kicad_written`: the file starts with `(kicad_pcb`, contains `(generator "pcbnew")` and `(version 2026`, has no `future_token`, and has ≥ 100 `(uuid "` tokens.
  - `test_demo_kicad10_solves_like_the_synthetic_demo`: run DC for the demo rail (`examples/demo/demo.project.toml` rail 0) on both boards; `max_drop` agrees within relative 1e-6 and the PDN `z` at 1 MHz within relative 1e-6.
  - `test_cmts_board_has_user_comments_layer`: `engine/tests/data/kicad10_cmts.kicad_pcb` declares the `User.Comments` layer.
  - `@pytest.mark.kicad test_rig_opens_demo` (uses `kicad_rig`): `get_version()` major is 10 and `get_board().name == "demo.kicad_pcb"`.
- [ ] **Step 2: Run** `pytest engine/tests/test_kicad10_boards.py -v` → the three file tests FAIL (files missing); the rig test is SKIPPED.
- [ ] **Step 3: Implement `rig.py` and `make_boards.py`.** `make_boards.py` copies `examples/demo/demo.kicad_pcb` without its `(future_token 1)` line, runs `kicad-cli pcb upgrade --force` in the container, writes `examples/demo-kicad10/demo.kicad_pcb`; then opens that in the rig, enables `BL_Cmts_User` with `set_enabled_layers` and saves a copy as `engine/tests/data/kicad10_cmts.kicad_pcb` (rig-only API use is allowed). `demo.project.toml` is the demo project with `board = "demo.kicad_pcb"`. `rig.py` stops only what it started (container by name `copperem-rig-<pid>`, Xvfb by pid).
- [ ] **Step 4: Generate the boards** with `EMSOLVER_KICAD_RIG=1 python tools/kicad-rig/make_boards.py`, then run `EMSOLVER_KICAD_RIG=1 pytest engine/tests/test_kicad10_boards.py -v` → 4 passed. Run the full `pytest -q` → green (the kicad marker is skipped without the variable).
- [ ] **Step 5: Commit** `tools/kicad-rig/`, `examples/demo-kicad10/`, the test data, tests, conftest and `pytest.ini` (marker `kicad: needs the real KiCad rig (EMSOLVER_KICAD_RIG=1)`).

### Task 2: KiCad uuids through the engine model and RPC

**Files:**
- Modify: `engine/src/emsolver/model.py`, `engine/src/emsolver/io/kicad.py`, `engine/src/emsolver/rpc.py`, `docs/rpc.md`, `app/src/engine/types.ts`
- Test: `engine/tests/test_kicad_import.py`, `engine/tests/test_rpc.py`, `app/src/engine/decode.test.ts` (if it checks shapes)

**Interfaces:**
- Consumes: `examples/demo-kicad10/demo.kicad_pcb` (Task 1).
- Produces: `uuid: str = ""` as the last field of `Pad`, `Track`, `Arc`, `Via`, `Footprint`. Wire: `board.open.footprints[].uuid`; `board.geometry` `tracks[].uuid`, `arcs[].uuid`, `vias[].uuid`, `pads[].uuid`; `dc.result.vias[].uuid` (the via's uuid for `via <k>`, the pad's for `pad <ref>.<number>`). TS: the same `uuid: string` fields on `Footprint`, `Track`, `Via`, the pad and arc records and `DcVia`.

- [ ] **Step 1: Write the failing tests:** `test_uuids_are_read_from_a_kicad10_board` (every pad, track, via and footprint of the KiCad-10 demo has a 36-char uuid; all distinct); `test_boards_without_uuids_read_empty_strings` (synthetic demo: all `""`); `test_geometry_and_dc_result_carry_uuids` (RPC: `board.geometry` items and `dc.result.vias` carry the same uuids as the model; `board.open.footprints[].uuid` set).
- [ ] **Step 2: Run** them → FAIL (`unexpected keyword`/missing key).
- [ ] **Step 3: Implement.** The uuid is the item's own `(uuid "…")` child (KiCad 10 writes one on every footprint, pad, segment, arc and via; older files may use `(tstamp …)`: read that as the uuid when there is no `uuid`). `dc.result.vias[].uuid` maps the barrel names the DC network already produces; keep `"via <k>"` naming unchanged. Update `docs/rpc.md` rows for `board.open`, `board.geometry`, `dc.result`.
- [ ] **Step 4: Run** `pytest -q` and `npm --prefix app run typecheck && npm --prefix app test` → green.
- [ ] **Step 5: Commit.**

### Task 3: Zone-fill checks

**Files:**
- Create: `engine/src/emsolver/fills.py`; Modify: `engine/src/emsolver/notes.py`, `engine/src/emsolver/io/kicad.py`, `engine/src/emsolver/findings.py`, `docs/rpc.md`, `app/src/engine/types.ts`
- Test: `engine/tests/test_fills.py`, `engine/tests/test_findings.py`

**Interfaces:**
- Produces: `Note(text, severity, net="", code="")`; `note_dict` adds `"code"` when non-empty; TS `Warning.code?: string`.
- Produces: `fill_notes(board: Board, tol_mm2: float = 0.01) -> list[Note]` in `fills.py`: one `unvalidated` note with code `ZONE-STALE` and `net` = the zone's net per (net, layer) whose fill overlaps another net's copper (pads, tracks, arcs, vias) on that layer by more than `tol_mm2` in total. Text: `zone <net>/<layer> overlaps <other net> copper by <a> mm²: the fill is older than the last edit; refill zones in KiCad (B) and save before solving` (name the net with the largest overlap).
- The loader's existing `zone <net>/<layer> has no fill…` note gets code `ZONE-UNFILLED`. `load_kicad_pcb` appends `fill_notes(board)` to `board.warnings`.
- Produces: finding rule `ZONE-FILL` (id prefix `FILL`, severity `warn`) from `dc_findings`, one per `ZONE-STALE` / `ZONE-UNFILLED` note whose net is the rail's `net` or `ref_net`; `title` `Zone fill of <net> on <layer> is stale` / `… is missing`; `why` says the solver uses the stored fill, which no longer matches the copper; `fix` `Refill zones in KiCad (B), save, and solve again.`; `layer` set, `at_mm` the centroid of the overlap (stale) or `null`.

- [ ] **Step 1: Write the failing tests** (`test_fills.py`): `test_fresh_demo_has_no_stale_fill`; `test_track_through_a_fill_is_stale` (copy the KiCad-10 demo text, add a `GND` segment crossing the `+0V85_CORE` fill on its layer → one `ZONE-STALE` note naming `+0V85_CORE`, layer and `GND`); `test_touching_within_tolerance_is_not_stale`; `test_unfilled_zone_note_has_code`; `test_fill_check_is_fast` (perf-marked: the 100 × 100 mm 4-layer perf board in under 1 s). In `test_findings.py`: `test_zone_fill_finding_for_the_rail_net_only`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** with an STRtree of other-net copper per layer and `intersection(...).area` summed per (zone net, layer, other net). The fill check must not change `board_id` (it is computed after hashing).
- [ ] **Step 4: Run** `pytest -q` (and `pytest -m perf -k fill`) → green.
- [ ] **Step 5: Commit** (update `docs/rpc.md`: `warnings[].code`, the `ZONE-FILL` rule).

### Task 4: Live boards, compressed snapshots and the LIVE verdict

**Files:**
- Modify: `engine/src/emsolver/model.py`, `engine/src/emsolver/io/kicad.py`, `engine/src/emsolver/report.py`, `engine/src/emsolver/rpc.py`, `engine/pyproject.toml` (dependency `zstandard`), `docs/rpc.md`, `app/src/engine/types.ts`
- Test: `engine/tests/test_kicad_import.py`, `engine/tests/test_report.py`, `engine/tests/test_rpc.py`

**Interfaces:**
- Produces: `load_kicad_pcb(path)` accepts `*.kicad_pcb.zst` (zstd-compressed board text); `Board.sha256` is the hash of the decompressed text (so it equals the KiCad board-text hash the link reports).
- Produces: `Board.live: bool = False` (last field). `board.open {path, live?: bool}` → result gains `live` and `sha256` (full hex); `board_id` is `"live-" + sha256[:12]` for live boards (so the same content opened as a file and live never share an id).
- Produces: `report.verdict(..., live: bool = False)`; `assess` passes `board.live`. When live and the verdict would be `PASS` or `NOT SIGNED OFF`, it is `NOT SIGNED OFF` with `solved live from KiCad (board not saved)` as the first reason. The report's header table gains `Source`: `KiCad board file` or `LIVE from KiCad (unsaved edits possible), snapshot <file name>`.

- [ ] **Step 1: Write the failing tests:** `test_zst_board_loads_with_text_hash`; `test_live_board_id_differs_from_file_id`; `test_live_pass_is_not_signed_off` (a passing demo setup with confirmed models and override → `NOT SIGNED OFF`, reason contains the exact phrase); `test_live_fail_stays_fail`; `test_report_names_live_source`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** `zstandard` (BSD-3) becomes an engine dependency.
- [ ] **Step 4: Run** `pytest -q` → green.
- [ ] **Step 5: Commit.**

### Task 5: Findings name their parts and vias; KiCad net classes; stackup compare

**Files:**
- Modify: `engine/src/emsolver/findings.py`, `engine/src/emsolver/classify.py`, `engine/src/emsolver/rpc.py`, `docs/rpc.md`, `app/src/engine/types.ts`
- Create: `engine/src/emsolver/stackup_compare.py`
- Test: `engine/tests/test_findings.py`, `engine/tests/test_classify.py`, `engine/tests/test_stackup_compare.py`, `engine/tests/test_rpc.py`

**Interfaces:**
- Produces: `Finding.parts: tuple[str, ...] = ()` (refdes) and `Finding.vias: tuple[str, ...] = ()` (barrel names as in `dc.result.vias[].name`). Wire: `parts`, `vias`, and `items: [uuid]` (the KiCad uuids of those parts' footprints and those vias/pads, resolved in `rpc.py`, missing uuids skipped). Content: `VIA-CURRENT` → `vias=(name,)`; `DC-DROP` / `DC-BAND` → `parts=(sink ref,)`, `vias` = the connected barrels of the rail within 2 mm of the hotspot, nearest first, at most 8, plus the most loaded via; `MODEL-UNCONFIRMED` → that group's `refs`; `PDN-TARGET` / `PDN-FMAX` → the refs of every decap group the `fix` text names; `ZONE-FILL` and `PDN-CAVITY` → none.
- Produces: `classify(board, overrides=None, netclasses: dict[str, str] | None = None)`: after overrides and before rule 1, **rule 7** maps a KiCad net class name (case-insensitive) to a class: `power` `(pwr|power|supply|vcc|vdd|rail|^\+?\d+v)`, `switching` `(^sw|switch)`, `rf` `(^rf|antenna)`, `high_speed` `(ddr|usb|pcie|eth|mipi|hdmi|lvds|diff|hs|\d+\s*r?ohm|imped)`, `analog` `(analog|^an_|adc|sense|vref)`; reason `KiCad net class '<name>'`; `Default` and non-matching names fall through. `nets.classify {board_id, overrides?, netclasses?}`.
- Produces: `compare_stackup(board, kicad_layers: list[dict]) -> list[str]` (differences; empty = same). `kicad_layers` is the `layers` list of the link's `link.stackup` result (Task 7): KiCad order, each `{name, type: "copper"|"dielectric"|"other", thickness_mm, parts: [{thickness_mm, epsilon_r, loss_tangent}]}`. Compare copper names/order and thickness (±0.5 µm) and each combined dielectric between copper layers using the loader's own combining rule (thickness ±0.5 µm, εr ±0.005, tan δ ±1e-4). Messages: `<layer>: thickness 35.0 µm in the board file, 18.0 µm in KiCad`. RPC `board.compare_stackup {board_id, stackup}` → `{same, differences}`.

- [ ] **Step 1: Write the failing tests:** `test_via_current_finding_names_its_via`, `test_dc_drop_finding_names_sink_and_nearby_vias`, `test_model_unconfirmed_names_group_refs`, `test_rpc_findings_carry_uuid_items` (KiCad-10 demo: every `items` entry is a uuid present in the geometry); `test_netclass_rule_7_power`, `test_netclass_default_falls_through`, `test_override_beats_netclass`; `test_same_stackup_has_no_differences`, `test_thinner_copper_is_reported`, `test_dielectric_eps_r_change_is_reported`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest -q` and the app typecheck → green.
- [ ] **Step 5: Commit.**

### Task 6: The link process: connect, version handshake, state, selection both ways

**Files:**
- Create: `engine/src/emsolver/link/__init__.py`, `link/port.py`, `link/kipy_port.py`, `link/server.py`, `engine/tests/fake_kicad.py`, `engine/tests/test_link.py`, `engine/tests/test_link_kicad.py` (marker `kicad`)
- Modify: `engine/src/emsolver/cli.py`, `engine/pyproject.toml` (dependency `kicad-python==0.9.3`), `docs/rpc.md` (new section "Link process")

**Interfaces:**
- Produces `KicadPort` (Protocol, `link/port.py`): `connect(socket: str, token: str, timeout_ms: int) -> None`; `version() -> tuple[int, int, int, str]`; `board_doc() -> BoardDoc | None` (`BoardDoc(name: str, path: str | None, project_dir: str | None)`, path `None` for a board never saved); `selection() -> list[SelItem]` (`SelItem(kind: str, uuid: str, net: str = "", ref: str = "", layer: str = "")`, kind ∈ `footprint pad track arc via zone other`); `select(uuids: list[str], zones: list[tuple[str, str]], nets: list[str]) -> int` (replaces the selection in one `ClearSelection` + one `AddToSelection` call; zones by (net, layer); nets = that net's tracks, arcs and vias; returns the count); `zoom_to_selection() -> None` (`run_action("common.Control.zoomFitSelection")`); the Task 7 methods. Every method raises `PortError(code, message)` with the link codes; `kipy` `ApiError`s with an unhandled/unknown-command status map to 2003, connection failures to 2001, timeouts to 2006.
- Produces `KipyPort` (the only module that imports `kipy`) and `FakePort` (in-memory board with items, selection, version, failure injection: `fail_next(code)`, `go_away()`, `come_back()`, `set_board(BoardDoc|None)`, `kicad_select(items)`).
- Produces `emsolver link`: JSON-RPC 2.0 over stdio, one object per line, the same framing and error shape as `emsolver serve` (reuse `rpc.Server`'s transport helpers by extracting them, not by copying). Methods: `link.connect {socket, token?}` → `{kicad_version: "10.0.9", api_version: "10.0.8", board: {name, path, project_dir} | null}` (token from params or env `EMSOLVER_KICAD_TOKEN`; KiCad major < 10 → 2002 `KiCad <v> found: the KiCad link needs KiCad 10.0 or later; file-based solving still works`); `link.status` → `{state: "off"|"linked"|"lost", kicad_version?, board?, unsupported: [feature]}`; `link.select {uuids?, zones?: [{net, layer}], nets?, zoom?: bool}` → `{selected}`; `link.clear_selection`; `link.disconnect`. Notifications: `link.state {state, kicad_version?, board?, reason?}` on every change (including `board` changes seen by the 1 s document poll) and `link.selection {items: [SelItem as dict]}` when KiCad's selection changes (250 ms poll), except a selection equal to the one the link itself set within the last 1 s (echo suppression).
- One lock serialises every KiCad call (the poller and requests share it). After a 2001 the poller switches to `lost`, rejects calls with 2001, and retries `connect` every 2 s; on success it sends `link.state linked`. The token is never logged or returned; `link.status` and errors never include it.

- [ ] **Step 1: Write the failing tests** (`test_link.py`, FakePort, a fake clock or short intervals): `test_connect_reports_versions_and_board`, `test_kicad_9_is_refused_with_2002`, `test_token_from_env_never_echoed` (grep every output line), `test_kicad_selection_is_notified_once`, `test_own_selection_is_not_echoed`, `test_select_batches_one_call` (2000 uuids → one select call), `test_nets_and_zones_are_resolved`, `test_board_change_is_notified`, `test_unsaved_board_has_null_path`, `test_lost_kicad_reports_lost_and_reconnects`, `test_unsupported_call_is_2003_and_listed`, `test_calls_before_connect_are_2007`. In `test_link_kicad.py` (`@pytest.mark.kicad`, the rig on the KiCad-10 demo): connect, versions, `select` by a via uuid then KiCad's `get_selection` has it, KiCad-side `add_to_selection` of a footprint produces one `link.selection` with its ref, `zoom` returns ok.
- [ ] **Step 2: Run** → FAIL (module missing).
- [ ] **Step 3: Implement** `port.py`, `kipy_port.py`, `server.py`, `fake_kicad.py`, the `link` CLI subcommand. KiCad socket strings are passed to `kipy.KiCad(socket_path=…, client_name="copperem", kicad_token=…, timeout_ms=…)` unchanged (they carry the `ipc://` prefix, a named pipe on Windows).
- [ ] **Step 4: Run** `pytest -q` → green; `EMSOLVER_KICAD_RIG=1 pytest -m kicad -k link` → green.
- [ ] **Step 5: Commit** (with the "Link process" section of `docs/rpc.md`).

### Task 7: Link actions: snapshot, board hash, refill, net classes, stackup, markers

**Files:**
- Modify: `engine/src/emsolver/link/port.py`, `link/kipy_port.py`, `link/server.py`, `engine/tests/fake_kicad.py`, `docs/rpc.md`
- Test: `engine/tests/test_link.py`, `engine/tests/test_link_kicad.py`

**Interfaces:**
- Produces `KicadPort` methods: `board_text() -> str` (`get_as_string()`); `refill() -> None` (`refill_zones(block=True)`); `netclasses() -> dict[str, str]` (net → class name, via `get_nets` + `get_netclass_for_nets`); `stackup() -> list[dict]` (shape in Task 5); `layer_enabled(name: str) -> bool`; `place_markers(markers: list[Marker]) -> int`; `clear_markers() -> int`. `Marker(label: str, x_mm: float, y_mm: float, r_mm: float = 1.5)`.
- Produces link methods:
  - `link.snapshot {dir}` → `{path, sha256, bytes, ms}`: writes the board text zstd-compressed to `<dir>/<sha256[:16]>.kicad_pcb.zst` (atomic temp + rename, `dir` created; an existing file with that name is reused). The text never goes into the RPC result.
  - `link.board_hash` → `{sha256, ms, fresh}`: recomputes only when the last computation is older than `max(2 s, 10 × its duration)`, else returns the cached hash with `fresh: false`.
  - `link.refill` → `{ms}`.
  - `link.netclasses` → `{classes: {net: name}}`; `link.stackup` → `{layers: [...]}`.
  - `link.markers.place {markers: [{label, at_mm: [x, y], r_mm?}]}` → `{placed}`: 2005 (`User.Comments is off on this board: enable it in Board Setup > Board Editor Layers, then place the markers again`) when `BL_Cmts_User` is not enabled, never enabling it; otherwise, in **one commit** (`begin_commit` / `push_commit("CopperEM: markers")`), removes the items of any existing `CopperEM markers` group and creates per marker a circle (radius `r_mm`, 0.15 mm line) and a text (`label`, 1.0 mm high) on `BL_Cmts_User`; then creates the group `CopperEM markers` holding them (a second step: KiCad groups only existing items). Labels not starting with `CopperEM ` are prefixed.
  - `link.markers.clear` → `{removed}`: removes every `CopperEM markers` group and its items in one commit.
- Spike facts: creating items inside an open commit returns them with empty ids, and a group created in that same commit fails silently, so create the group after `push_commit`; `common.Interactive.undo` undoes the markers in one step.

- [ ] **Step 1: Write the failing tests:** FakePort: `test_snapshot_writes_zst_not_rpc` (result has no text; file decompresses to the board text; second call reuses the file), `test_board_hash_respects_duty_cycle` (a 1 s hash is not recomputed for 10 s), `test_markers_refuse_when_comments_layer_off`, `test_markers_replace_previous_group`, `test_marker_labels_are_prefixed`, `test_clear_markers_removes_group`, `test_refill_reports_time`. Real KiCad (`@pytest.mark.kicad`): `test_snapshot_hash_matches_engine` (engine `load_kicad_pcb` of the snapshot has `sha256` equal to the link's), `test_netclasses_and_stackup_read` (demo: 10 nets in `Default`; 4 copper layers, εr 3.9/4.2/3.9), `test_markers_on_cmts_board` (on `kicad10_cmts.kicad_pcb`: place 2, both on `Cmts.User`, group exists, `clear` leaves none, no copper item count changed), `test_markers_refused_on_demo` (2005), `test_refill_runs`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest -q` and `EMSOLVER_KICAD_RIG=1 pytest -m kicad` → green.
- [ ] **Step 5: Commit.**

### Task 8: Freeze the link into the sidecar; Python licence gate

**Files:**
- Modify: `engine/packaging/sidecar-constraints.txt`, `engine/packaging/build_sidecar.py`, `engine/packaging/py_notices.py`, `engine/src/emsolver/selftest.py`, `engine/tests/test_packaging.py`, `engine/tests/test_py_notices.py`, `engine/tests/test_sidecar.py`, `app/src-tauri/resources/THIRD_PARTY_NOTICES.txt` (regenerated by `npm run notices`)

**Interfaces:**
- Produces: exact pins for `kicad-python==0.9.3` and its closure (`protobuf`, `pynng`, `cffi`, `pycparser`, `sniffio`, `zstandard`, `jsonschema` and its closure, …: pin the versions `pip install kicad-python==0.9.3` resolves today, keeping `protobuf<6` and `pynng<0.10` as kipy requires).
- Produces: `python engine/packaging/py_notices.py --check` exits 1 listing every sidecar dependency whose declared licence expression is not satisfied by the app's allow-list (`ALLOWED` in `app/scripts/notices.mjs`) plus `PSF-2.0`; keep the list in one place (the Python check reads it from a small JSON file both scripts load, `app/scripts/licence-allow.json`). The existing GEOS/LGPL ruling (R55) for the Shapely wheel's bundled GEOS stays as recorded and is listed as a known exception in that file, with its reason.
- Produces: `emsolver selftest` also imports `kipy`, `pynng` and `zstandard` and opens and closes an nng `Pair0` socket, so a frozen binary missing a native library fails the frozen-binary test.

- [ ] **Step 1: Write the failing tests:** `test_constraints_pin_kicad_python_closure` (every distribution in the closure of `kicad-python` is pinned), `test_licence_check_passes_for_the_sidecar_closure` and `test_licence_check_flags_gpl` (fake distribution), `test_selftest_imports_link_dependencies`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement**, including PyInstaller hidden imports / collected data for `kipy` (generated `*_pb2` modules, packaged JSON schemas) and `pynng`'s native library.
- [ ] **Step 4: Run** `pytest -q`; build the sidecar (`npm --prefix app run build:sidecar`) and run `app/src-tauri/binaries/emsolver-<triple> selftest` and `… link` (send `{"jsonrpc":"2.0","id":1,"method":"link.status"}`; expect `state: off`) → both work. Record the binary size change in the ledger.
- [ ] **Step 5: Commit.**

### Task 9: The KiCad launcher (`copperem-kicad`)

**Files:**
- Create: `app/kicad-launcher/Cargo.toml`, `app/kicad-launcher/src/main.rs`, `app/kicad-launcher/src/lib.rs`, `app/scripts/build-launcher.mjs`; Modify: `app/package.json` (`build:launcher`), `app/src-tauri/tauri.conf.json` (`externalBin` adds `binaries/copperem-kicad`), `.gitignore`

**Interfaces:**
- Produces: a std-only binary (no crates beyond `std`; JSON by hand or a tiny parser, since the input is our own `launch.json`) that, run by KiCad with `KICAD_API_SOCKET` and `KICAD_API_TOKEN` set and the add-on folder as working directory:
  1. reads `launch.json` from **its own directory** (`current_exe().parent()`): `{"app": "<absolute path of the CopperEM executable>", "handoff_dir": "<absolute dir>"}`;
  2. writes `<handoff_dir>/kicad-<pid>-<unix_ms>.json` = `{"socket": …, "token": …, "written_at_ms": …}`, created with mode 0600 on Unix (`OpenOptions::mode`), in a directory it creates with 0700; on Windows inside the user's own app-data directory;
  3. starts `<app> --kicad-handoff <that file>` detached (Unix: `setsid` via `pre_exec`/`process_group(0)`, stdio null; Windows: `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP`, and `CREATE_BREAKAWAY_FROM_JOB` with a retry without it if refused), and exits 0 without waiting;
  4. on any failure prints one line to stderr (`CopperEM launcher: <what failed>`; KiCad shows it) and exits 2. Missing `KICAD_API_SOCKET` → `not started by KiCad (KICAD_API_SOCKET is not set)`.
- `lib.rs` exposes the testable parts: `parse_launch_json(&str) -> Result<Launch, String>`, `handoff_json(socket, token, now_ms) -> String`, `write_handoff(dir, …) -> Result<PathBuf, String>`, `app_command(launch, handoff_path) -> Command`.

- [ ] **Step 1: Write the failing tests** (`cargo test --manifest-path app/kicad-launcher/Cargo.toml`): `parses_launch_json_with_spaces_and_unicode`, `rejects_relative_app_path`, `handoff_json_escapes_quotes_and_backslashes` (Windows pipe names), `handoff_file_is_owner_only` (unix), `launches_app_path_with_spaces` (end to end: a stub app script/exe records its argv; the launcher exits 0 before the stub finishes), `missing_socket_env_exits_2_with_message`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement**; `build-launcher.mjs` builds release and copies to `app/src-tauri/binaries/copperem-kicad-<target triple>[.exe]` (same naming as the engine sidecar; the triple from `rustc -vV`).
- [ ] **Step 4: Run** the tests → green; `npm --prefix app run build:launcher` produces the binary.
- [ ] **Step 5: Commit.**

### Task 10: Tauri shell: single instance, hand-off, link process, plugin install

**Files:**
- Rename: `app/src-tauri/src/engine.rs` → `app/src-tauri/src/proc.rs` (generalised); Create: `app/src-tauri/src/kicad.rs`, `app/kicad-plugin/plugin.json`, `app/kicad-plugin/icons/{light,dark}-{24,48}.png`
- Modify: `app/src-tauri/src/lib.rs`, `app/src-tauri/Cargo.toml` (`tauri-plugin-single-instance = "2"`), `app/src-tauri/tauri.conf.json` (resources: `kicad-plugin/**`), `app/src-tauri/capabilities/*.json`, `app/src-tauri/deny.toml` only if a new licence needs listing (it should not)

**Interfaces:**
- Produces: `proc::ChildProc` = today's `Engine` with a `name` (`"Engine"`, `"KiCad link"`) used in `spawn_error` (`<name> could not start: <reason>`); the engine commands keep their names and behaviour (all existing Rust tests stay green). A second managed instance runs the link: `link_start(channel, socket) -> gen` (spawns the sidecar with args `["link"]`, env `EMSOLVER_KICAD_TOKEN` = the stored hand-off token when its socket equals `socket`, else unset), `link_send(gen, line)`, `link_stop()`. The link dies with the app like the engine (window close, exit, Windows job).
- Produces: `kicad::parse_handoff_arg(args: &[String]) -> Option<PathBuf>` (`--kicad-handoff <path>`); `kicad::read_handoff(path, now_ms) -> Result<Handoff, String>` (rejects files older than 60 s, on Unix files not owned by the user or readable by others; deletes the file whatever the outcome); state `HandoffState(Mutex<Option<Handoff>>)`; on a hand-off (at startup from `std::env::args`, or from the single-instance callback's argv) the main window is shown, unminimised and focused, and the event `kicad://handoff` `{socket}` is emitted (no token).
- Produces: `kicad::plugin_dirs(env: &dyn Fn(&str) -> Option<String>, home: &Path, documents: Option<&Path>, os: Os) -> Vec<PathBuf>`: base = `KICAD_DOCUMENTS_HOME` if set; else Linux `$XDG_DATA_HOME/kicad` or `<home>/.local/share/kicad`, Windows `<Documents>\KiCad` (the known Documents folder, which may be redirected); targets = `<base>/<major>.0/plugins/dev.copperem.kicad` for every existing `<major>.0` with major ≥ 10, else `<base>/10.0/plugins/dev.copperem.kicad`.
- Produces commands: `kicad_plugin_status() -> {installed: [dir], targets: [dir]}`, `kicad_plugin_install() -> {installed: [dir]}` (writes `plugin.json`, the icons, the launcher binary from next to the app executable, and `launch.json` with `app` = env `APPIMAGE` when set, else `current_exe()`, and `handoff_dir` = `<app data dir>/kicad-handoff`; overwrites an older install; sets the launcher executable on Unix), `kicad_plugin_remove() -> {removed: [dir]}` (deletes only `dev.copperem.kicad` folders).
- `plugin.json`: `$schema` `https://go.kicad.org/api/schemas/v1`, identifier `dev.copperem.kicad`, name `CopperEM`, description `Open the board in CopperEM and link the two (cross-probe, solve live board).`, runtime `{"type": "exec"}`, one action (identifier `open`, name `Open in CopperEM`, description per Global Constraints, `show-button: true`, `scopes: ["pcb"]`, `entrypoint` `copperem-kicad` / `copperem-kicad.exe` (written per OS at install), icons `icons/light-24.png`, `icons/light-48.png` and the dark pair). Spike facts: KiCad rejects absolute entrypoints, resolves them relative to the add-on folder, needs them executable, and runs them with the folder as working directory.

- [ ] **Step 1: Write the failing tests:** `parse_handoff_arg_finds_path`, `read_handoff_rejects_old_files`, `read_handoff_deletes_the_file`, `read_handoff_rejects_group_readable` (unix), `plugin_dirs_linux_default`, `plugin_dirs_xdg_data_home`, `plugin_dirs_kicad_documents_home_override`, `plugin_dirs_windows_redirected_documents`, `plugin_dirs_every_installed_major`, `install_writes_relative_entrypoint_and_launch_json`, `appimage_uses_APPIMAGE`, `remove_deletes_only_our_folder`, `plugin_json_matches_kicad_schema` (validate against `api.v1.schema.json` copied from the kicad-python wheel into `app/kicad-plugin/schema/`), and a `proc` test that a link-named process's spawn error reads `KiCad link could not start: …`.
- [ ] **Step 2: Run** `cargo test --manifest-path app/src-tauri/Cargo.toml` → FAIL.
- [ ] **Step 3: Implement.** Register the single-instance plugin first in the builder (its docs require it). On Linux without a session bus the app must still start (log one line and run without single-instance); verify by running the debug app under `env -u DBUS_SESSION_BUS_ADDRESS`.
- [ ] **Step 4: Run** the Rust tests and `cargo deny check licenses` → green; `npm run tauri build -- --debug --no-bundle` builds.
- [ ] **Step 5: Commit.**

### Task 11: App: link client, store slice, status bar, hand-off flow

**Files:**
- Create: `app/src/link/types.ts`, `app/src/link/client.ts`, `app/src/link/client.test.ts`, `app/src/link/fakeLink.ts`
- Modify: `app/src/engine/rpc.ts` (extract the shared JSON-RPC core), `app/src/platform/platform.ts` (+ `kicad?: KicadPlatform`), `app/src/store/store.ts`, `app/src/store/store.test.ts`, `app/src/shell/StatusBar.tsx`, `app/src/shell/AboutDialog.tsx`, their tests, `app/dev/bridge.mjs` (+ `/link`)

**Interfaces:**
- Produces: `LinkClient` (`client.ts`) with `connect(socket): Promise<LinkConnect>`, `select(req: {uuids?: string[]; zones?: {net: string; layer: string}[]; nets?: string[]; zoom?: boolean})`, `clearSelection()`, `snapshot(dir)`, `boardHash()`, `refill()`, `netclasses()`, `stackup()`, `placeMarkers(markers)`, `clearMarkers()`, `status()`, `onState(cb)`, `onSelection(cb)`, `onClose(cb)`, `close()`; typed results per `docs/rpc.md`; errors as `LinkError {code, message}`. Built on the same JSON-RPC core as `EngineClient` (extracted, not copied).
- Produces: `KicadPlatform` = `{ startLink(socket: string): Promise<Transport>; onHandoff(cb: (socket: string) => void): () => void; pluginStatus(): Promise<{installed: string[]; targets: string[]}>; installPlugin(): Promise<{installed: string[]}>; removePlugin(): Promise<{removed: string[]}>; snapshotDir(projectPath: string | null): Promise<string> }`. Tauri: the Task 10 commands; `snapshotDir` = `<project dir>/.copperem/snapshots` with a project, else `<app cache dir>/snapshots`. Browser (dev and tests): `startLink` opens `ws://<bridge>/link`, `onHandoff` fires once with `?kicad=<socket>` from the page URL when present, plugin calls reject `desktop app only`.
- Produces store slice `link: { state: 'off' | 'connecting' | 'linked' | 'other-board' | 'lost' | 'unsupported'; kicadVersion?: string; board?: { name: string; path: string | null }; unsupported: string[]; error?: string }` and actions `linkConnect(socket)`, `linkDisconnect()`. `other-board` = linked but KiCad's board path differs from the open board's path (compare normalised; case-insensitive on Windows) and the open board is not a live board of that KiCad board.
- Hand-off flow: `onHandoff(socket)` → `linkConnect(socket)` → after `link.connect`: KiCad board has a path and it differs from the app's board → open it through the existing open-board path (the unsaved-changes prompt applies); KiCad board has no path → state `linked`, log line `KiCad board is not saved yet: use Solve live board`. The bridge's `/link` relays to `python -m emsolver link` (args override `EMSOLVER_LINK_ARGS`, a JSON array) with the bridge's own `KICAD_API_SOCKET`/`KICAD_API_TOKEN` passed through as env.

- [ ] **Step 1: Write the failing tests** (Vitest, `fakeLink.ts` speaks the link protocol in memory): `connect sets linked with version and board`, `kicad 9 shows not supported`, `handoff opens the KiCad board`, `handoff with unsaved changes asks first`, `unsaved KiCad board offers Solve live`, `lost link leaves engine calls working`, `link recovers from lost`, `status bar copy for every state` (exact strings from Global Constraints), `about dialog shows link state`.
- [ ] **Step 2: Run** `npm --prefix app test` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `npm --prefix app run typecheck && npm --prefix app test` → green.
- [ ] **Step 5: Commit.**

### Task 12: Cross-probing both ways

**Files:**
- Create: `app/src/link/crossprobe.ts`, `app/src/link/crossprobe.test.ts`
- Modify: `app/src/store/store.ts`, `app/src/store/store.test.ts`, `app/src/shell/Toolbar.tsx` (a `Cross-probe` toggle, on by default, shown when linked)

**Interfaces:**
- Consumes: geometry uuids (Task 2), `LinkClient.select` / `onSelection` (Task 11).
- Produces: `toKicad(sel: Selection, idx: GeometryIndex): {uuids: string[]; zones: {net: string; layer: string}[]; nets: string[]}` (parts → footprint uuids; vias → via uuids; zones → (net, layer); nets → nets) and `fromKicad(items: SelItem[], idx: GeometryIndex): Selection` (footprint → part ref; pad, track, arc → net; via → via id; zone → zone id of that net and layer; unknown uuids dropped). `GeometryIndex` is built once per geometry load (uuid → app id maps).
- Behaviour: when linked, same board and cross-probe on, every app selection change is sent with `zoom: true` (debounced 100 ms, last wins); every `link.selection` replaces the app selection and frames it (`zoom` request `selection`), unless it equals the app's own last sent selection (echo). `other-board` sends nothing and ignores incoming selections.

- [ ] **Step 1: Write the failing tests:** `part selection maps to its footprint uuid`, `via selection maps to its uuid`, `kicad pad selects its net`, `kicad zone selects that zone`, `unknown uuids are dropped`, `kicad selection echo is ignored`, `last selection wins` (three quick changes → one call with the last), `no cross-probe while another board is open`, `cross-probe toggle off sends nothing`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** typecheck and Vitest → green.
- [ ] **Step 5: Commit.**

### Task 13: Solve live board, LIVE and STALE provenance

**Files:**
- Modify: `app/src/store/store.ts`, `app/src/store/store.test.ts`, `app/src/shell/commands.ts`, `app/src/shell/Toolbar.tsx`, `app/src/shell/StatusBar.tsx`, the result header components that show `UNVALIDATED` today, `app/src/engine/types.ts`

**Interfaces:**
- Produces: action `solveLive()`: `snapshotDir(project)` → `link.snapshot(dir)` → engine `board.open {path, live: true}` → the board becomes the open board (title shows `LIVE`) → run all for the active rail as `Run all` does. Each result of a live board records `live: {sha256, snapshotPath, stale: boolean}`.
- Produces: while any shown result is live and the link is linked, `link.board_hash` is polled every 2 s (the link enforces its own duty cycle); a `fresh` hash different from the result's `sha256` sets `stale: true` → `STALE` badge on that result. A link state change to `other-board` or `lost` also marks live results stale.
- `Analysis` menu gains `Solve live board` (enabled when linked or other-board, and not busy); the toolbar gains the same button; `Export report` of a live result works and the engine states it is not signed off.

- [ ] **Step 1: Write the failing tests:** `solve live passes a path, not text` (the engine sees `board.open` with a `.kicad_pcb.zst` path and `live: true`), `live results carry the LIVE badge`, `changed board hash marks live results STALE`, `an unchanged hash keeps them current`, `losing the link marks live results STALE`, `Solve live board is disabled when the link is off`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** typecheck and Vitest → green.
- [ ] **Step 5: Commit.**

### Task 14: Findings to KiCad, refill, markers, net classes, stackup, plugin install UI

**Files:**
- Modify: `app/src/dock/Findings.tsx`, `app/src/dock/Dock.test.tsx`, `app/src/panels/RightPanel.tsx` (via table), `app/src/store/store.ts`, `app/src/shell/commands.ts`, `app/src/shell/MenuBar.test.tsx`, `app/src/shell/commands.test.ts`
- Create: `app/src/shell/KicadPluginDialog.tsx` (+ test)

**Interfaces:**
- Produces in the findings dock: `Select in KiCad` on every finding with `items` (enabled when linked to the same board; sends `{uuids: items, zoom: true}`); `Refill zones in KiCad` on `ZONE-FILL` findings and next to `ZONE-STALE` / `ZONE-UNFILLED` warnings (calls `link.refill`, then: live board → `solveLive()` again; file board → log `Zones refilled in KiCad: save the board in KiCad to update the file` and the existing file watcher reloads it on save).
- Produces: `Select top vias in KiCad` in the DC via table: the 10 connected vias with the largest |current| (their uuids).
- Produces in `Tools`: `Place markers in KiCad` (markers for the active rail's findings with `at_mm`, label `CopperEM <id> <value>`; a 2005 error shows its message in a dialog), `Clear markers in KiCad`, a separator, `Install KiCad plugin…` (opens `KicadPluginDialog`: shows targets, installs, then says `Restart KiCad, then press Open in CopperEM on the PCB Editor toolbar. In KiCad, Preferences > Plugins > Enable KiCad API must be on.`), `Remove KiCad plugin`. Browser platform: the install items are disabled with hint `desktop`.
- Produces: on link connect and after every board open while linked to the same board: `link.netclasses` → `nets.classify` with `netclasses` (classification view shows `KiCad net class '<name>'` reasons); `link.stackup` → `board.compare_stackup`; differences go to the solver log as `warn` lines and the status bar shows `Stackup differs from KiCad` until the next board open.

- [ ] **Step 1: Write the failing tests:** `select in KiCad sends the finding's items`, `select in KiCad disabled when not linked`, `refill on a live board re-solves`, `refill on a file board asks to save`, `top vias selects ten uuids by current`, `place markers labels findings`, `markers refused shows the layer message`, `netclasses reach the classifier`, `stackup differences are logged`, `install dialog lists targets and installs`, `install items disabled in the browser`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** typecheck and Vitest → green; browser e2e `npm --prefix app run e2e` still green.
- [ ] **Step 5: Commit.**

### Task 15: Real-KiCad end to end, CI job, documentation

**Files:**
- Create: `app/e2e/kicad.spec.ts`, `app/e2e/kicadHelper.py` (selects/reads KiCad's selection with kipy for the spec), `engine/tests/test_plugin_contract.py` (`@pytest.mark.kicad`), `docs/kicad.md`
- Modify: `app/playwright.config.ts` (the spec runs only with `EMSOLVER_KICAD_RIG=1`), `.github/workflows/ci.yml`, `README.md`, `docs/rpc.md`

**Interfaces:**
- Consumes: everything above.
- Produces `test_plugin_contract.py`: installs the add-on folder (Task 10 layout) into the rig's KiCad documents dir with `launch.json` whose `app` is a stub script (in a mounted dir) that records its argv and the hand-off file; restarts KiCad; presses the toolbar button with xdotool (find the button by matching the icon's pixels in a screenshot, not by fixed coordinates); asserts the stub ran with `--kicad-handoff <file>`, the file held `ipc:///tmp/kicad/api.sock` and a token, and the launcher exited 0 (KiCad shows no error). This proves KiCad → launcher; Task 9 proves launcher → app.
- Produces `kicad.spec.ts` (bridge + real KiCad + Chrome): link via `?kicad=<socket>`; status reads `KiCad link: KiCad 10.0.9 · demo.kicad_pcb`; open `examples/demo-kicad10/demo.project.toml`, run DC; click a finding's `Select in KiCad` → the helper reads KiCad's selection = the finding's items; helper selects footprint `C10` in KiCad → the app's selection panel shows `C10` within 1 s; `Solve live board` → `LIVE` badge; helper moves a track in KiCad (rig-only edit) → `STALE` within 15 s; `Refill zones in KiCad` runs.
- Produces CI job `kicad` (ubuntu-latest, needs nothing else): install Xvfb and xdotool, `pip install -c engine/packaging/sidecar-constraints.txt -e "engine[dev]"`, pull the pinned image, `EMSOLVER_KICAD_RIG=1 pytest -m kicad -v`. The `app` job also runs `cargo test --manifest-path app/kicad-launcher/Cargo.toml` and `npm run build:launcher` before the Tauri build on both OSes.
- `docs/kicad.md`: install (Tools > Install KiCad plugin…, restart KiCad, enable Preferences > Plugins > Enable KiCad API), what each action does, the safety rules from the spec in plain words, troubleshooting by link state and error code.

- [ ] **Step 1: Write** `test_plugin_contract.py` and `kicad.spec.ts`; run them with the rig → FAIL only where the wiring is missing (fix the wiring, not the tests).
- [ ] **Step 2: Run** `EMSOLVER_KICAD_RIG=1 pytest -m kicad -v` → green; `EMSOLVER_KICAD_RIG=1 npm --prefix app run e2e -- kicad.spec.ts` → green; save screenshots of the linked app and of KiCad with a cross-probed selection to `app/test-results/shots/kicad-*.png`.
- [ ] **Step 3: Update** CI, README ("KiCad plugin" section linking `docs/kicad.md`), `docs/rpc.md`; run `actionlint`.
- [ ] **Step 4: Run** the full suites: `pytest -q`, `cargo test` (shell and launcher), `npm --prefix app run typecheck && npm --prefix app test && npm --prefix app run e2e` → green.
- [ ] **Step 5: Commit.**

---

## Out of scope (recorded so nobody builds it by accident)

- Selecting "decaps whose mounting loop is too long": needs a per-decap mounting-inductance estimate from the layout, which the engine does not compute yet (today a decap's ESL is one number, mounting included). It will reuse `Finding.parts` and `Select in KiCad` unchanged.
- A Plugin & Content Manager package: KiCad only runs entrypoints inside the add-on folder, so the installer must write where CopperEM lives; a PCM package cannot know that.
- macOS, KiCad 9, the A/B compare (it will read the Task 13 snapshots).
