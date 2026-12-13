# CopperEM desktop shell (Tauri 2)

Rust shell around the React UI. It owns the engine process: `engine.rs` spawns the sidecar (`emsolver serve`, JSON-RPC over
stdio), turns stdout lines into `engine://line`, stderr into `engine://log` and the exit into `engine://exit`, and kills the
whole process group when the window closes or the app exits. Commands: `engine_send`, `engine_restart`, `allow_watch`,
`print_report`.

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
