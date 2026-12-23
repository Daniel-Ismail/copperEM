"""The native libraries in the frozen engine: which ones may ship, and under which licence.

    python engine/packaging/native_libs.py <engine folder>      one line per problem, exit 1; silent, exit 0 if clean

PyInstaller collects shared libraries by following the dynamic linker, from wheels, from the Python installation and from
the build machine, so what ends up in the folder depends on where it was built. (The Python of GitHub's runners links
`readline`, and a build there pulled in GNU Readline, which is GPL-3.0.) So the list is closed: each library must match an
entry of native-libs.json, and build_sidecar.py refuses a folder with one that does not. py_notices.py prints the matched
entries into THIRD_PARTY_NOTICES.
"""
from __future__ import annotations

import json
import re
import sys
from fnmatch import fnmatchcase
from pathlib import Path

HERE = Path(__file__).resolve().parent
TABLE = json.loads((HERE / "native-libs.json").read_text(encoding="utf-8"))
MAGIC = (b"\x7fELF", b"MZ")
EXTENSION = re.compile(r"\.(cpython-\d+[^/]*|abi3)\.so$|\.pyd$")


def native_files(folder: Path) -> list[Path]:
    """Every ELF or PE file below `folder`, by content (not by name), without the engine's own executable."""
    out = []
    for p in sorted(folder.rglob("*")):
        if not p.is_file() or p in (folder / "emsolver", folder / "emsolver.exe"):
            continue
        with p.open("rb") as f:
            if f.read(4).startswith(MAGIC):
                out.append(p)
    return out


def _matches(name: str, patterns: list[str]) -> bool:
    return any(fnmatchcase(name.lower(), pat) for pat in patterns)


def component(name: str) -> dict | None:
    return next((c for c in TABLE["components"] if _matches(name, c["files"])), None)


def _module_owner(rel: Path) -> str | None:
    """The package of a compiled Python module at `rel` (relative to `_internal`), or None. A module at the top level that
    is not in the table by name is the standard library's on Windows (`_ssl.pyd`), where Python has no lib-dynload."""
    if not EXTENSION.search(rel.name):
        return None
    owners = TABLE["extension_modules"]
    if len(rel.parts) > 1:
        return owners.get(rel.parts[0])
    return owners.get(rel.name.split(".")[0]) or ("python" if rel.suffix == ".pyd" and rel.stem in sys.stdlib_module_names else None)


def check(folder: Path) -> list[str]:
    bad = []
    for p in native_files(folder):
        rel = p.relative_to(folder)
        refused = next((r for r in TABLE["refused"] if _matches(p.name, r["files"])), None)
        inside = Path(*rel.parts[1:]) if rel.parts[0] == "_internal" else rel
        if refused:
            bad.append(f"{rel.as_posix()}: refused: {refused['reason']}")
        elif component(p.name) is None and _module_owner(inside) is None:
            bad.append(f"{rel.as_posix()}: not in native-libs.json; find out its licence and add it")
    for c in shipped(folder):
        # The release carries the source of exactly this version (lgpl_sources.py), so a wheel update must not slip by.
        if c.get("replaceable") and not any(c["version"] in f or c["version"].encode() in (folder / f).read_bytes() for f in c["found"]):
            bad.append(f"{c['name']}: no file is version {c['version']}; update the version here and in lgpl_sources.py")
    return bad


def shipped(folder: Path | None) -> list[dict]:
    """The components of native-libs.json found in `folder`, each with its `found` files; all of them when `folder` is
    None (a development machine without a frozen engine)."""
    if folder is None:
        return [dict(c, found=[]) for c in TABLE["components"]]
    names: dict[str, list[str]] = {}
    for p in native_files(folder):
        c = component(p.name)
        if c:
            names.setdefault(c["name"], []).append(p.relative_to(folder).as_posix())
    return [dict(c, found=names[c["name"]]) for c in TABLE["components"] if c["name"] in names]


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    bad = check(Path(argv[0]))
    for line in bad:
        print(line)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
