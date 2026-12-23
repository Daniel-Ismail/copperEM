# openEMS for the full-wave PDN check

CopperEM's optional full-wave check (spec section 6) runs a 3D FDTD solve of the rail and reference copper on the same
ports as the 2D plane solver, and compares the two. The solver is [openEMS](https://www.openems.de).

## Licence boundary

openEMS is GPLv3 and CSXCAD is LGPLv3. CopperEM never imports or links them and contains no openEMS source: it writes
the simulation XML itself, starts the `openEMS` executable as a child process and reads its output files. The CopperEM
application does not ship openEMS; users install it themselves and CopperEM finds it (below). `build.sh` here only
builds the upstream project, unmodified, at a pinned commit.

## Linux: `build.sh`

```
tools/openems/build.sh --deps     # apt packages (sudo), then the build
tools/openems/build.sh            # build only (packages already installed)
```

- Pinned: [openEMS-Project](https://github.com/thliebig/openEMS-Project) v0.37.0, commit
  `974294ba7d812ef5a46a4760593057aee7ce6866` (CSXCAD v0.7.0, openEMS v0.37.0 through the project's submodules).
- Only `fparser`, `CSXCAD` and `openEMS` are built: no GUI (AppCSXCAD/QCSXCAD), no Python bindings, no MATLAB/Octave.
- apt packages (Ubuntu 24.04): `build-essential git cmake g++ libtinyxml-dev libhdf5-dev libvtk9-dev libcgal-dev
  libboost-all-dev`. `git` and `build-essential` are added to the plan's list; nothing else was needed.
- Work tree and build directory: `tools/openems/work/`; install: `tools/openems/dist/` (both git-ignored). Re-running
  is a no-op once `dist/bin/openEMS` exists for the pinned commit; `FORCE=1` rebuilds.
- Measured here (Ubuntu 24.04, 4 cores): 1 min 15 s wall for the whole script including the apt install. `dist/bin/openEMS`
  prints `openEMS 64bit -- version v0.37.0` (the executable has no `--version` option; it prints its banner and exits
  non-zero without arguments, which is how CopperEM reads the version).

## Windows and macOS

Use the official openEMS binaries and instructions (https://docs.openems.de/install.html, release zip on Windows),
then tell CopperEM where `openEMS.exe` / `openEMS` is: the `EMSOLVER_OPENEMS` environment variable or the path in the
app's settings. Without either, `openEMS` is looked for on `PATH`.

## How CopperEM finds it

`emsolver.pdn.fullwave.locate.locate_openems`: explicit path, then `EMSOLVER_OPENEMS`, then the remembered setting
(`settings.json` in the CopperEM config directory), then `PATH`. A candidate is used only if it exists, is executable
and prints an openEMS banner when run.

## CI and tests

The `openems` job in `.github/workflows/ci.yml` builds with `build.sh` (cached by the hash of `build.sh`) and runs
`python -m pytest -m openems`. Locally: `EMSOLVER_OPENEMS=tools/openems/dist/bin/openEMS python3 -m pytest -m openems -v`.
Tests marked `openems` are deselected by default.
