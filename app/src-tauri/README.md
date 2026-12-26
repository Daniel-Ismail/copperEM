# CopperEM desktop shell (Tauri 2)

Rust shell around the React UI. It owns the engine process and the board file watch; the webview has no file system or shell
access (its capability is event listening and the open/save dialogs).

- `proc.rs` runs the sidecar's JSON-RPC processes as `ChildProc`s: the engine (`emsolver serve`) when the frontend asks
  (`engine_start`, after its listeners are attached; `engine_restart` replaces the engine), and the KiCad link
  (`emsolver link`, `link_start` in `kicad.rs`), each with its own slot. Every spawn has a generation, returned by the start
  commands; its stdout lines, stderr lines and exit go through the `tauri::ipc::Channel` the start command was given
  (`{kind: "line" | "log" | "exit", gen, ...}`); `engine_send(gen, line)` / `link_send(gen, line)` reject any other
  generation. Line endings are trimmed and empty lines dropped. The process group is killed on restart, window close and
  exit; a process that has exited is never signalled again. A spawn error is `Engine could not start: <reason>` or
  `KiCad link could not start: <reason>`. A link that fails to start, crashes or hangs never touches the engine.
- `kicad.rs`, the KiCad bridge:
  - Hand-off: KiCad's `Open in CopperEM` button runs the add-on's launcher (`copperem-kicad`), which writes KiCad's API
    socket and token to an owner-only file in the hand-off folder and starts `CopperEM --kicad-handoff <file>`. The folder
    is on local, non-roaming storage, decided alike by the app (`handoff_dir_for`) and the launcher (`handoff_dir`): on
    Linux `$XDG_RUNTIME_DIR/<app id>/kicad-handoff` when that variable is an absolute path, else
    `<app local data dir>/kicad-handoff`; on Windows `<app local data dir>/kicad-handoff` (`%LOCALAPPDATA%`, not Roaming).
    At start-up, or from a second start through `tauri-plugin-single-instance` (registered first), the app reads that file
    (only `<hand-off folder>/kicad-*.json`, or `<app local data dir>/kicad-handoff/kicad-*.json` for a launcher without the
    runtime dir; refused when older than 60 s, more than 5 s in the future, malformed, or on Unix not owned by the user or
    open to group/others) and deletes it whatever the outcome. Before that, start-up sweeps `kicad-*.json` files older than
    60 s from both folders (`sweep_handoffs`; the log line gives only the count and the folder). The main window comes forward and
    `kicad://handoff {socket}` is emitted; `kicad_handoff_take()` returns a hand-off the webview has not seen yet (one that
    arrived at start-up, before it listened), once. The token stays in Rust: it goes only into the link process's
    environment (`EMSOLVER_KICAD_TOKEN`), and only for `link_start(channel, socket)` with the hand-off's socket. No command,
    event or log line carries it. On Linux the single-instance plugin needs a D-Bus session bus; without one that answers the
    app says so in one line and runs without it.
  - Plugin: `kicad_plugin_status()` → `{installed, targets}`, `kicad_plugin_install()` → `{installed}`,
    `kicad_plugin_remove()` → `{removed}`. Targets are `<base>/<major>.0/plugins/dev.copperem.kicad` for every installed
    KiCad 10 or later (else 10.0), where `<base>` is `$XDG_DATA_HOME/kicad` or `~/.local/share/kicad` on Linux and
    `<Documents>\KiCad` (the known folder, redirection included) on Windows, or `$KICAD_DOCUMENTS_HOME/kicad` (`KiCad` on
    Windows) when that is set, as KiCad's `PATHS::getUserDocumentPath`. The install stages the folder next to the target
    and renames it into place: `plugin.json` (relative entrypoint `copperem-kicad[.exe]`), the icons (the
    `kicad-plugin/icons` resource), the launcher copied from next to the app's executable (0755 on Unix) and `launch.json`
    (`app`: `$APPIMAGE` when set, else the executable; `handoff_dir`: `<app local data dir>/kicad-handoff`; `app_id`).
    Without the launcher nothing is written. Remove
    deletes only folders named `dev.copperem.kicad` at those targets.
- `watch.rs`: `watch_board(path)` (an existing `.kicad_pcb` only) watches the canonical parent folder, non-recursively, with
  the `notify` crate, ignores access events and emits `board://changed` after a 500 ms debounce for create, modify (data)
  and rename-to of the board's file name; `unwatch_board()` stops it.
- `report.rs`: `print_report(path)` opens the exported report in a `report` window that may navigate only to that file and
  prints it on its first load.

## Sidecar binary

The engine is the resource folder `engine/` (from `binaries/engine/`), and `bundle.externalBin` is `binaries/copperem-kicad` (the
KiCad launcher, `npm run build:launcher`): the bundler (and `cargo test` / `tauri build`, through `build.rs`) needs
`src-tauri/binaries/engine/` and `copperem-kicad-<target-triple>` to exist. That directory is git-ignored.

- Development: `npm run sidecar:dev` writes a shell shim that runs the repo's `.venv` engine
  (`.venv/bin/python -m emsolver "$@"`). It is unix-only and carries a marker line.
- Debug build: `npm run sidecar:dev && EMSOLVER_DEV_CMD="../.venv/bin/python -m emsolver serve" npm run tauri build -- --debug --no-bundle`.
  `EMSOLVER_DEV_CMD` (debug builds only; quotes respected) replaces the sidecar at run time.
- Release: `npm run build:sidecar` (`engine/packaging/build_sidecar.py`) freezes the engine with PyInstaller into the folder
  `binaries/engine/`; `dev-sidecar.mjs` never overwrites a real binary.
  `tauri.conf.json` runs `node scripts/dev-sidecar.mjs --check-release` as `beforeBundleCommand`: it fails while the sidecar
  for the target being built is missing or is the shim. The target is `TAURI_ENV_TARGET_TRIPLE` (set by the Tauri CLI, also
  for `--target` cross builds) and the host triple when that is unset. It also refuses a real sidecar whose
  `binaries/engine.manifest.json` (written by the build, never bundled) is missing or whose engine source / constraints
  hashes differ from the working tree (R57), and third-party notices that were written for another engine.
- openEMS is the resource folder `openems/` (from `binaries/openems/`, built by `tools/openems/bundle`). `build.rs` makes an empty
  one for development; the release check refuses to bundle without the real one, or one that other scripts built.

## Windows process job

`job.rs` (Windows only) puts the app process into a Job object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` at start-up. The
engine and anything else the app starts inherit the membership, so a crashed app never
orphans them; the KiCad link is started the same way and dies with the app too. The plugin's own job (from `set_process_group`) is private and has no such limit. The job also allows breakaway
(`JOB_OBJECT_LIMIT_BREAKAWAY_OK`): a process started later with `CREATE_BREAKAWAY_FROM_JOB` (a browser, KiCad) outlives the
app. A job that cannot be created is reported to the solver log with the first engine's output. Tests (they run only in the
windows-latest CI job; here they are compile-checked with `cargo check --target x86_64-pc-windows-gnu --tests`): drop the
job and wait for the ping grandchild to exit; the crash case, where a helper (this test executable run again) joins a job
through `for_current_process`, starts a ping, and is ended with `TerminateProcess`; and a breakaway child that survives.

## Third-party notices

`resources/THIRD_PARTY_NOTICES.txt` (generated by `npm run notices`: Rust crates, npm production dependencies, the Python
packages frozen into the engine) is a bundle resource, read by the `third_party_notices` command for Help > About.
