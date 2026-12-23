"""Freezes the engine with PyInstaller into the Tauri `externalBin` sidecar.

    python engine/packaging/build_sidecar.py [--out app/src-tauri/binaries]

Writes `<out>/emsolver-<target triple>[.exe]` and prints its path on the last line. The triple is the `host:` line of
`rustc -vV` (Tauri's naming), or --target when cross-building for a toolchain that PyInstaller can run on (it cannot
cross-compile, so --target only renames and must match the host in practice; CI builds natively on each OS).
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
        ("emsolver/pdn/fullwave/fw_cases.json", "emsolver/pdn/fullwave")]  # full-wave cases 6, 7 (fullwave_validated)
# Never imported by the engine; keeps the one-file binary smaller.
EXCLUDE = ["tkinter", "matplotlib", "PIL", "IPython", "pytest", "setuptools", "pandas"]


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


def manifest_path(binary: Path, triple: str) -> Path:
    return binary.with_name(f"emsolver-{triple}.manifest.json")


def write_manifest(binary: Path, triple: str, root: Path = ROOT) -> Path:
    """`<out>/emsolver-<triple>.manifest.json`: what this binary was built from. Not a bundle resource (Tauri bundles
    only the externalBin file); the release check reads it from the build tree."""
    deps = {d.metadata["Name"]: d.version for d in metadata.distributions()}
    manifest = {
        "schema": 1,
        "triple": triple,
        "python": platform.python_version(),
        "source_sha256": source_hash(root),
        "constraints_sha256": constraints_hash(root),
        "binary_sha256": _sha256(binary.read_bytes()),
        "dependencies": dict(sorted(deps.items(), key=lambda kv: kv[0].lower())),
    }
    path = manifest_path(binary, triple)
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return path


def pyinstaller_args(work: Path) -> list[str]:
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--name", "emsolver",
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
    exe = ".exe" if "windows" in triple else ""
    with tempfile.TemporaryDirectory(prefix="emsolver-pyi-") as tmp:
        work = Path(tmp)
        subprocess.run(pyinstaller_args(work), check=True, stdout=sys.stderr)
        built = work / "dist" / f"emsolver{exe}"
        a.out.mkdir(parents=True, exist_ok=True)
        dest = a.out / f"emsolver-{triple}{exe}"
        shutil.copy2(built, dest)
    write_manifest(dest, triple)
    print(dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
