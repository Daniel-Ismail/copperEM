# CopperEM desktop shell (Tauri 2)

Rust shell around the React UI. It owns the engine process and the board file watch; the webview has no file system or shell
access (its capability is event listening and the open/save dialogs).

- `engine.rs` spawns the sidecar (`emsolver serve`, JSON-RPC over stdio) when the frontend asks (`engine_start`, after its
  listeners are attached; `engine_restart` replaces the engine). Every spawn has a generation, returned by both commands and
  carried by the events `engine://line`, `engine://log` and `engine://exit` (`{gen, line}` / `{gen, code}`);
  `engine_send(gen, line)` rejects any other generation. Line endings are trimmed and empty lines dropped. The process
  group is killed on restart, window close and exit; a process that has exited is never signalled again. A spawn error is
  `Engine could not start: <reason>`.
- `watch.rs`: `watch_board(path)` (an existing `.kicad_pcb` only) watches the canonical parent folder, non-recursively, with
  the `notify` crate, ignores access events and emits `board://changed` after a 500 ms debounce for create, modify (data)
  and rename-to of the board's file name; `unwatch_board()` stops it.
- `report.rs`: `print_report(path)` opens the exported report in a `report` window that may navigate only to that file and
  prints it on its first load.

## Sidecar binary

`bundle.externalBin` is `binaries/emsolver`: the bundler (and `cargo test` / `tauri build`, through `build.rs`) needs
`src-tauri/binaries/emsolver-<target-triple>` to exist. That directory is git-ignored.

- Development (until the PyInstaller build, Task 18): `npm run sidecar:dev` writes a shell shim that runs the repo's
  `.venv` engine (`.venv/bin/python -m emsolver "$@"`). It is unix-only and carries a marker line.
- Debug build: `npm run sidecar:dev && EMSOLVER_DEV_CMD="../.venv/bin/python -m emsolver serve" npm run tauri build -- --debug --no-bundle`.
  `EMSOLVER_DEV_CMD` (debug builds only; quotes respected) replaces the sidecar at run time.
- Release: `tauri.conf.json` runs `node scripts/dev-sidecar.mjs --check-release` as `beforeBundleCommand`, which fails while
  the sidecar file is missing or is the shim, so the shim cannot end up in an installer. Task 18's
  `engine/packaging/build_sidecar.py` writes the real one-file binary to the same path
  (`binaries/emsolver-<triple>[.exe]`); `dev-sidecar.mjs` never overwrites a real binary.
