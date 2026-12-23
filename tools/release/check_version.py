"""The one version of CopperEM, which every installer name and the release tag carry.

    python tools/release/check_version.py            prints it, or exits 1 when the files disagree
    python tools/release/check_version.py v0.1.0     exits 1 as well when the tag is not that version
"""
from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def versions(root: Path = ROOT) -> dict[str, str]:
    def toml(rel: str, table: str) -> str:
        return tomllib.loads((root / rel).read_text(encoding="utf-8"))[table]["version"]

    def js(rel: str) -> str:
        return json.loads((root / rel).read_text(encoding="utf-8"))["version"]

    init = "engine/src/emsolver/__init__.py"
    return {
        "app/src-tauri/tauri.conf.json": js("app/src-tauri/tauri.conf.json"),
        "app/package.json": js("app/package.json"),
        "app/src-tauri/Cargo.toml": toml("app/src-tauri/Cargo.toml", "package"),
        "app/kicad-launcher/Cargo.toml": toml("app/kicad-launcher/Cargo.toml", "package"),
        "engine/pyproject.toml": toml("engine/pyproject.toml", "project"),
        init: re.search(r'^__version__ = "(.+)"$', (root / init).read_text(encoding="utf-8"), re.M).group(1),
    }


def main(argv: list[str]) -> int:
    found = versions()
    if len(set(found.values())) != 1:
        print("the versions differ:\n" + "\n".join(f"  {v}  {f}" for f, v in found.items()), file=sys.stderr)
        return 1
    version = next(iter(found.values()))
    if argv and argv[0] != f"v{version}":
        print(f"the tag is {argv[0]}, but this tree is version {version} (its tag is v{version})", file=sys.stderr)
        return 1
    print(version)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
