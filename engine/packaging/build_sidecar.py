"""Freezes the engine with PyInstaller into the Tauri `externalBin` sidecar.

    python engine/packaging/build_sidecar.py [--out app/src-tauri/binaries]

Writes `<out>/emsolver-<target triple>[.exe]` and prints its path on the last line. The triple is the `host:` line of
`rustc -vV` (Tauri's naming), or --target when cross-building for a toolchain that PyInstaller can run on (it cannot
cross-compile, so --target only renames and must match the host in practice; CI builds natively on each OS).
PyInstaller is a build tool (GPL with the bootloader exception); it is not linked into the engine.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SRC = ROOT / "engine" / "src"
DEFAULT_OUT = ROOT / "app" / "src-tauri" / "binaries"

HIDDEN = ["scipy.sparse.csgraph._validation", "scipy.special._cdflib", "scipy._lib.messagestream"]
COLLECT_ALL = ["pyamg"]
# Never imported by the engine; keeps the one-file binary smaller.
EXCLUDE = ["tkinter", "matplotlib", "PIL", "IPython", "pytest", "setuptools", "pandas"]


def host_triple() -> str:
    out = subprocess.run(["rustc", "-vV"], capture_output=True, text=True, check=True).stdout
    m = re.search(r"^host: (.+)$", out, re.M)
    if not m:
        raise SystemExit("cannot read the host target triple from `rustc -vV`")
    return m.group(1)


def pyinstaller_args(work: Path) -> list[str]:
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--name", "emsolver",
            "--paths", str(SRC), "--distpath", str(work / "dist"), "--workpath", str(work / "build"),
            "--specpath", str(work)]
    for h in HIDDEN:
        args += ["--hidden-import", h]
    for c in COLLECT_ALL:
        args += ["--collect-all", c]
    for e in EXCLUDE:
        args += ["--exclude-module", e]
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
    print(dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
