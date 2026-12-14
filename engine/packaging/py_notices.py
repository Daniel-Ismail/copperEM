"""Licence inventory of the Python packages frozen into the engine sidecar (R53a).

    python engine/packaging/py_notices.py > python-notices.json

Starts at the engine's runtime dependencies (numpy, scipy, shapely, pyamg), follows `Requires-Dist` transitively in the
current environment and prints, per distribution: name, version, declared licence and the licence texts that its files
carry. PyInstaller itself (a build tool; its bootloader is in the binary) and the Python runtime are listed separately.
"""
from __future__ import annotations

import json
import os
import re
import sys
from importlib import metadata
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOTS = ["numpy", "scipy", "shapely", "pyamg", "zstandard"]
LICENSE_FILE = re.compile(r"(licen[cs]e|copying|notice)", re.I)
# For a distribution whose wheel carries no licence file: the upstream text, kept in the repo.
FALLBACK = {"pyamg": HERE / "licenses" / "pyamg-LICENSE.txt"}


def _norm(req: str) -> str:
    return re.split(r"[<>=!~ ;\[(]", req.strip(), maxsplit=1)[0].lower().replace("_", "-")


def closure(roots: list[str]) -> dict[str, metadata.Distribution]:
    seen: dict[str, metadata.Distribution] = {}

    def walk(name: str) -> None:
        name = _norm(name)
        if name in seen:
            return
        dist = metadata.distribution(name)
        seen[name] = dist
        for req in dist.requires or []:
            if "extra ==" in req:
                continue
            walk(req)

    for r in roots:
        walk(r)
    return seen


def _declared_license(dist: metadata.Distribution) -> str:
    md = dist.metadata
    expr = md.get("License-Expression")
    if expr:
        return expr
    lic = (md.get("License") or "").strip()
    if lic and len(lic) < 80 and "\n" not in lic:
        return lic
    classifiers = [c.split("::")[-1].strip() for c in md.get_all("Classifier") or [] if c.startswith("License ::")]
    return "; ".join(classifiers) or (lic.splitlines()[0] if lic else "unknown")


def _texts(dist: metadata.Distribution) -> list[dict]:
    out = []
    for f in dist.files or []:
        if not LICENSE_FILE.search(f.name) or f.suffix in {".py", ".so", ".pyd", ".dll", ".h", ".c", ".cpp", ".pyc"}:
            continue
        p = Path(dist.locate_file(f))
        if p.is_file() and p.stat().st_size < 400_000:
            out.append({"file": str(f), "text": p.read_text(encoding="utf-8", errors="replace")})
    name = _norm(dist.metadata["Name"])
    if not out and name in FALLBACK:
        out.append({"file": f"{FALLBACK[name].name} (upstream copy)", "text": FALLBACK[name].read_text(encoding="utf-8")})
    return out


def _entry(dist: metadata.Distribution) -> dict:
    return {"name": _norm(dist.metadata["Name"]), "version": dist.version, "license": _declared_license(dist),
            "texts": _texts(dist)}


def collect() -> list[dict]:
    return sorted((_entry(d) for d in closure(ROOTS).values()), key=lambda e: e["name"])


def runtime_and_tools() -> list[dict]:
    py = Path(os.__file__).parent / "LICENSE.txt"
    out = [{"name": "python", "version": ".".join(map(str, sys.version_info[:3])), "license": "PSF-2.0",
            "texts": [{"file": "LICENSE.txt", "text": py.read_text(encoding="utf-8", errors="replace")}] if py.is_file() else []}]
    try:
        out.append(_entry(metadata.distribution("pyinstaller")) | {
            "note": "build tool; its bootloader is part of the sidecar binary (GPL-2.0-or-later with the bootloader exception: "
                    "the exception lets the frozen program carry any licence)"})
    except metadata.PackageNotFoundError:
        pass
    return out


if __name__ == "__main__":
    json.dump({"packages": collect(), "runtime": runtime_and_tools()}, sys.stdout, indent=1)
