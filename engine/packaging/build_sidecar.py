"""Freezes the engine with PyInstaller into the folder that the installers ship as the Tauri resource `engine/`.

    python engine/packaging/build_sidecar.py [--out app/src-tauri/binaries]

Writes `<out>/engine/` (the executable `emsolver[.exe]` and its libraries in `_internal/`) and `<out>/engine.manifest.json`,
and prints the executable's path on the last line. The manifest records the target triple: the `host:` line of `rustc -vV`,
or --target (PyInstaller cannot cross-compile, so it must match the host in practice; CI builds natively on each OS).

A folder, not one file (R55): GEOS (inside shapely) and libquadmath (inside scipy) are LGPL-2.1. Its section 6(b) asks that
a user can run the program with their own build of the library, so each one stays a separate shared library that can be
replaced in the installed folder. It also starts faster: a one-file binary unpacks itself to a temp folder on every start.
PyInstaller is a build tool (GPL with the bootloader exception); it is not linked into the engine.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from importlib import metadata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_libs  # noqa: E402  (a sibling script, not a package)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SRC = ROOT / "engine" / "src"
DEFAULT_OUT = ROOT / "app" / "src-tauri" / "binaries"
CONSTRAINTS = Path("engine") / "packaging" / "sidecar-constraints.txt"

HIDDEN = ["scipy.sparse.csgraph._validation", "scipy.special._cdflib", "scipy._lib.messagestream"]
# kipy: the generated *_pb2 modules and packaging/schemas/*.json (import-time data); pynng: the compiled `_nng` CFFI
# extension (nng is built into it); zstandard: its C extension. All three are imported by the link, lazily, so
# PyInstaller's static analysis would not see them.
COLLECT_ALL = ["pyamg", "kipy", "pynng", "zstandard"]
HIDDEN += ["pynng._nng", "_cffi_backend"]
# dist-info so `importlib.metadata` reports versions inside the frozen binary (selftest, manifest checks)
COPY_METADATA = ["kicad-python", "pynng", "zstandard", "protobuf"]
# Package data files the engine reads at run time with importlib.resources: (path under engine/src, package dir).
DATA = [("emsolver/pdn/mount_l_cases.json", "emsolver/pdn"),  # mounting-L validation cases (pdn/mounting.py)
        ("emsolver/pdn/plane_cases.json", "emsolver/pdn"),  # plane-model gate references (pdn/plane/validated.py)
        ("emsolver/pdn/fullwave/fw_cases.json", "emsolver/pdn/fullwave"),  # full-wave cases 6, 7 (fullwave_validated)
        ("emsolver/pdn/local_cases.json", "emsolver/pdn"),  # the local solver's recorded gate (plane/local/correct.py)
        # the local solver's sources, which its gate's stamp reads as data (pdn/plane/local/correct.py local_version):
        # each of LOCAL_SOURCES (engine/tests/test_packaging.py checks that this list holds them)
        *((f"emsolver/pdn/plane/local/{name}", "emsolver/pdn/plane/local")
          for name in ("__init__.py", "window.py", "kernels.py", "krylov.py", "peec.py", "correct.py"))]
# Never imported by the engine; keeps the folder smaller. readline must stay out whatever its size: it links GNU Readline,
# which is GPL-3.0 (native_libs.py refuses a build that contains it).
EXCLUDE = ["readline", "rlcompleter", "tkinter", "matplotlib", "PIL", "IPython", "pytest", "setuptools", "pandas"]


def host_triple() -> str:
    out = subprocess.run(["rustc", "-vV"], capture_output=True, text=True, check=True).stdout
    m = re.search(r"^host: (.+)$", out, re.M)
    if not m:
        raise SystemExit("cannot read the host target triple from `rustc -vV`")
    return m.group(1)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def source_hash(root: Path = ROOT) -> str:
    """sha256 over engine/src: every file (no bytecode, no egg-info) in sorted POSIX path order, each fed as
    `<path relative to engine/src>\0<bytes>\0`. app/scripts/dev-sidecar.mjs computes the same digest."""
    src = root / "engine" / "src"
    files = sorted(
        (p for p in src.rglob("*")
         if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
         and not any(part.endswith(".egg-info") for part in p.relative_to(src).parts)),
        key=lambda p: p.relative_to(src).as_posix())
    h = hashlib.sha256()
    for p in files:
        h.update(p.relative_to(src).as_posix().encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()


def constraints_hash(root: Path = ROOT) -> str:
    return _sha256((root / CONSTRAINTS).read_bytes())


def exe_name(triple: str) -> str:
    return "emsolver.exe" if "windows" in triple else "emsolver"


def manifest_path(out: Path) -> Path:
    return out / "engine.manifest.json"


def tree_hash(folder: Path) -> str:
    """sha256 over every file below `folder` in sorted POSIX path order, each fed as `<relative path>\0<sha256 hex>\0`.
    app/scripts/dev-sidecar.mjs computes the same digest."""
    h = hashlib.sha256()
    files = {p.relative_to(folder).as_posix(): p for p in folder.rglob("*") if p.is_file()}
    for rel in sorted(files):
        h.update(rel.encode() + b"\0" + _sha256(files[rel].read_bytes()).encode() + b"\0")
    return h.hexdigest()


def drop_library_links(internal: Path) -> list[str]:
    """Removes the top-level symlinks PyInstaller makes on Linux to libraries that sit in a wheel's own folder
    (`libgeos.so -> shapely.libs/libgeos.so`). The bundlers follow links, so each would ship as a second full copy, and a
    user who replaces the library in `shapely.libs/` could still be running the copy. The wheels' modules find their
    libraries through their own rpath ($ORIGIN/../shapely.libs); `selftest` proves it for every build."""
    links = [p for p in internal.iterdir() if p.is_symlink()]
    for p in links:
        p.unlink()
    return sorted(p.name for p in links)


def write_manifest(out: Path, triple: str, root: Path = ROOT) -> Path:
    """`<out>/engine.manifest.json`: what `<out>/engine/` was built from. It is not bundled; the release check reads it
    from the build tree."""
    deps = {d.metadata["Name"]: d.version for d in metadata.distributions()}
    manifest = {
        "schema": 2,
        "triple": triple,
        "python": platform.python_version(),
        "source_sha256": source_hash(root),
        "constraints_sha256": constraints_hash(root),
        "tree_sha256": tree_hash(out / "engine"),
        "dependencies": dict(sorted(deps.items(), key=lambda kv: kv[0].lower())),
    }
    path = manifest_path(out)
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return path


def pyinstaller_args(work: Path) -> list[str]:
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--name", "emsolver",
            "--paths", str(SRC), "--distpath", str(work / "dist"), "--workpath", str(work / "build"),
            "--specpath", str(work)]
    for h in HIDDEN:
        args += ["--hidden-import", h]
    for c in COLLECT_ALL:
        args += ["--collect-all", c]
    for m in COPY_METADATA:
        args += ["--copy-metadata", m]
    for e in EXCLUDE:
        args += ["--exclude-module", e]
    for src, dest in DATA:
        args += ["--add-data", f"{SRC / src}{os.pathsep}{dest}"]
    return args + [str(HERE / "entry.py")]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--target", help="target triple for the file name (default: rustc host)")
    a = ap.parse_args(argv)
    triple = a.target or host_triple()
    dest = a.out / "engine"
    with tempfile.TemporaryDirectory(prefix="emsolver-pyi-") as tmp:
        work = Path(tmp)
        subprocess.run(pyinstaller_args(work), check=True, stdout=sys.stderr)
        built = work / "dist" / "emsolver"
        drop_library_links(built / "_internal")
        # Before the folder replaces the last good one: every native library is a known one, and the engine works.
        problems = native_libs.check(built)
        if problems:
            raise SystemExit("native library check failed (engine/packaging/native-libs.json):\n  " + "\n  ".join(problems))
        subprocess.run([str(built / exe_name(triple)), "selftest"], check=True, stdout=sys.stderr)
        a.out.mkdir(parents=True, exist_ok=True)
        manifest_path(a.out).unlink(missing_ok=True)
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(built, dest)
    write_manifest(a.out, triple)
    print(dest / exe_name(triple))
    return 0


if __name__ == "__main__":
    sys.exit(main())
