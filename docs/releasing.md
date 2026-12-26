# Making a release

A tag `v<version>` on `main` publishes that version: `.github/workflows/release.yml` builds the installers, installs and starts
each one on clean systems, and only then creates the GitHub Release. The website's download page lists the latest release by
itself within ten minutes.

1. Set the new version in the six files that `python tools/release/check_version.py` compares (a test fails when they differ),
   and update `docs/release-notes.md`. Merge that to `main` with CI green.
2. Tag the merge commit and push the tag:

   ```bash
   git fetch origin && git tag v0.1.2 origin/main && git push origin v0.1.2
   ```

3. Watch the `release` run (about half an hour). If any part fails, nothing is published: fix it on `main`, delete the tag
   (`git push origin :v0.1.2`) and tag again. Once a version is public, never move its tag: people have the files and checksums.

## What a release contains

| File | For |
|---|---|
| `CopperEM_<v>_x64-setup.exe` | Windows 10 and 11, per-user installer |
| `CopperEM_<v>_x64_en-US.msi` | Windows, managed deployment |
| `CopperEM_<v>_x64-portable.zip` | Windows without installation: the files of the `.msi`, as a folder |
| `CopperEM_<v>_amd64.AppImage` | Linux without installation |
| `CopperEM_<v>_amd64.deb` | Ubuntu 22.04+ and Debian 12+ |
| `CopperEM_<v>_lgpl-sources.tar.gz` | Source of GEOS and libquadmath, which the engine loads |
| `CopperEM_<v>_appimage-sources.tar` | Source of the Ubuntu libraries inside the AppImage |
| `CopperEM_<v>_openems-sources.tar` | Source of openEMS and what is linked into it, with the scripts that build it |
| `SHA256SUMS.txt` | Checksums of all of the above |

The AppImage is packed twice: linuxdeploy (inside Tauri) strips and re-links the engine's libraries, so
`tools/release/repack_appimage.sh` puts the built engine back and checks it byte for byte.

The portable zip is unpacked from the finished `.msi` (`tools/release/portable_windows.ps1`), so the two cannot differ. It is
portable in the sense of "no installation": settings stay in `%LOCALAPPDATA%\dev.copperem.app`, shared with an installed version.
It does not avoid the SmartScreen warning, because Windows marks files extracted from a downloaded zip as downloaded too.

The same run builds the Microsoft Store package, which is submitted by hand: see [`microsoft-store.md`](microsoft-store.md).

The three source archives are a licence condition (LGPL-2.1 section 4, GPL-3.0 section 6), not a courtesy: keep them on the
release as long as the installers are there.

## Why it is built this way

- **Linux on Ubuntu 22.04.** A program needs at least the glibc of the system it was linked on. Built on 24.04 (glibc 2.39) the
  same source does not start on 22.04 (2.35) or Debian 12 (2.36).
- **The engine is a folder.** GEOS and libquadmath are LGPL-2.1: a user must be able to run CopperEM with their own build of
  them. In a folder each is a file that can be replaced; inside a one-file executable it is not.
- **openEMS is inside, as a program of its own** (`openems/` in the installation, built by `tools/openems/bundle/`). People
  install one thing, and everyone checks with the version our validation cases were recorded with. It is GPL-3.0, so CopperEM
  only starts it and exchanges files with it, and its licence and source go with it. It is one file without libraries of its
  own, so it cannot load the engine's, and the engine cannot load its. Its build takes long and is cached by its scripts and pins.
- **A closed list of native libraries** (`engine/packaging/native-libs.json`). PyInstaller packs whatever the build machine's
  Python links, and on GitHub's runners that included GNU Readline, which is GPL-3.0. An unlisted library fails the build.
- **Not code-signed yet.** Windows shows a SmartScreen warning. Signing needs a certificate in the owner's name; the build would
  sign between "Installers" and the upload, for the engine's `emsolver.exe` too.
