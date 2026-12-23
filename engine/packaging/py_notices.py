"""Licence inventory of the Python packages frozen into the engine sidecar (R53a).

    python engine/packaging/py_notices.py [--engine app/src-tauri/binaries/engine] > python-notices.json
    python engine/packaging/py_notices.py --check      licence gate: one line per offender, exit 1; silent, exit 0 if clean

Starts at the engine's runtime dependencies (numpy, scipy, shapely, pyamg, zstandard, kicad-python), follows `Requires-Dist` transitively in the
current environment and prints, per distribution: name, version, declared licence and the licence texts that its files
carry. PyInstaller itself (a build tool; its bootloader is in the binary) and the Python runtime are listed separately, and
so are the native libraries (native-libs.json): those found in the frozen engine given with --engine, else all known ones.
"""
from __future__ import annotations

import json
import os
import re
import sys
from importlib import metadata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_libs  # noqa: E402  (a sibling script, not a package)

HERE = Path(__file__).resolve().parent
ROOTS = ["numpy", "scipy", "shapely", "pyamg", "zstandard", "kicad-python"]
ALLOW_FILE = HERE.parents[1] / "app" / "scripts" / "licence-allow.json"
LICENSE_FILE = re.compile(r"(licen[cs]e|copying|notice)", re.I)
# For a distribution whose wheel carries no licence file: the upstream text, kept in the repo.
FALLBACK = {"pyamg": HERE / "licenses" / "pyamg-LICENSE.txt"}


def _norm(req: str) -> str:
    return re.split(r"[<>=!~ ;\[(]", req.strip(), maxsplit=1)[0].lower().replace("_", "-")


def closure(roots: list[str]) -> dict[str, metadata.Distribution]:
    """Every distribution reachable from `roots` through Requires-Dist, for this interpreter (environment markers are
    evaluated, extras are not followed)."""
    from packaging.requirements import Requirement

    seen: dict[str, metadata.Distribution] = {}

    def walk(name: str) -> None:
        name = _norm(name)
        if name in seen:
            return
        dist = metadata.distribution(name)
        seen[name] = dist
        for text in dist.requires or []:
            req = Requirement(text)
            if req.marker is not None and not req.marker.evaluate({"extra": ""}):
                continue
            walk(req.name)

    for r in roots:
        walk(r)
    return seen


def _declared_license(dist: metadata.Distribution) -> str:
    """The package's License-Expression when it has one (its own SPDX statement). Otherwise its short License field and
    every `License ::` classifier, `; `-joined: each one is a statement about the package, so `licence_ok` needs all of
    them allowed (MIT and GPL classifiers together are not an MIT package). Otherwise the License text's first line, or
    `unknown`."""
    md = dist.metadata
    expr = md.get("License-Expression")
    if expr:
        return expr
    lic = (md.get("License") or "").strip()
    parts = [lic] if lic and len(lic) < 80 and "\n" not in lic else []
    for c in md.get_all("Classifier") or []:
        name = c.split("::")[-1].strip()
        if c.startswith("License ::") and name not in parts:
            parts.append(name)
    return "; ".join(parts) or (lic.splitlines()[0] if lic else "unknown")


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
    # Linux and macOS keep it in the standard library's folder, Windows in the installation's root.
    py = next((p for p in (Path(os.__file__).parent / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE.txt") if p.is_file()), None)
    out = [{"name": "python", "version": ".".join(map(str, sys.version_info[:3])), "license": "PSF-2.0",
            "texts": [{"file": "LICENSE.txt", "text": py.read_text(encoding="utf-8", errors="replace")}] if py else []}]
    try:
        out.append(_entry(metadata.distribution("pyinstaller")) | {
            "note": "build tool; its bootloader is part of the sidecar binary (GPL-2.0-or-later with the bootloader exception: "
                    "the exception lets the frozen program carry any licence)"})
    except metadata.PackageNotFoundError:
        pass
    return out


def native(engine: Path | None) -> list[dict]:
    """The native libraries of the frozen engine and what is compiled into the wheels, as notices entries."""
    out = []
    for c in native_libs.shipped(engine) + [e for e in native_libs.TABLE["embedded"] if "name" in e]:
        note = [c["note"]] if c.get("note") else []
        if c.get("found"):
            note.append("files: " + ", ".join(Path(f).name for f in c["found"]))
        if c.get("in_package"):
            note.append(f"licence text: see {c['in_package']}")
        entry = {"name": c["name"], "version": c.get("version", ""), "license": c["license"], "url": c["url"],
                 "note": "; ".join(note), "texts": [{"file": f, "text": (HERE / "licenses" / f).read_text(encoding="utf-8")}
                                                    for f in c.get("text", [])]}
        for key in ("in_package", "replaceable"):
            if c.get(key):
                entry[key] = c[key]
        out.append(entry)
    return out


def load_allowlist() -> dict:
    """app/scripts/licence-allow.json: `allowed` (SPDX ids, shared with notices.mjs), `python_extra` (also allowed
    here: PSF-2.0, MIT-0) and `exceptions` (known, reasoned: {name, license, reason})."""
    d = json.loads(ALLOW_FILE.read_text(encoding="utf-8"))
    return {"allowed": d["allowed"], "python_extra": d.get("python_extra", []), "exceptions": d.get("exceptions", [])}


# Legacy `License ::` classifier / License-field names -> SPDX ids. Anything not here (or already an SPDX id) is unknown.
LEGACY = {
    "mit license": "MIT", "mit": "MIT", "the mit license": "MIT", "mit-0": "MIT-0",
    "bsd license": "BSD-3-Clause", "3-clause bsd license": "BSD-3-Clause", "new bsd license": "BSD-3-Clause",
    "bsd 3-clause": "BSD-3-Clause", "bsd-3-clause": "BSD-3-Clause", "2-clause bsd license": "BSD-2-Clause",
    "simplified bsd license": "BSD-2-Clause", "bsd 2-clause": "BSD-2-Clause",
    "apache software license": "Apache-2.0", "apache 2.0": "Apache-2.0", "apache license 2.0": "Apache-2.0",
    "apache license, version 2.0": "Apache-2.0", "apache-2.0": "Apache-2.0",
    "isc license (iscl)": "ISC", "isc license": "ISC", "isc": "ISC",
    "python software foundation license": "PSF-2.0", "psf": "PSF-2.0",
    "zlib/libpng license": "Zlib", "zlib": "Zlib",
}


def _normalise(token: str) -> str:
    return LEGACY.get(token.strip().lower(), token.strip())


def spdx_ok(expr: str, allowed: list[str]) -> bool:
    """Whether an SPDX expression is satisfied: OR needs one branch, AND needs all, WITH joins id and exception,
    parentheses group. Empty, unparseable or unknown ids are not satisfied (never silently allowed)."""
    tokens = [t for t in re.sub(r"([()])", r" \1 ", expr).split() if t]
    if not tokens:
        return False
    pos = 0

    def ok(ident: str, exception: str | None = None) -> bool:
        return (f"{ident} WITH {exception}" in allowed) if exception else ident in allowed

    def atom() -> bool:
        nonlocal pos
        if pos >= len(tokens):
            raise ValueError("unexpected end")
        if tokens[pos] == "(":
            pos += 1
            v = or_()
            if pos >= len(tokens) or tokens[pos] != ")":
                raise ValueError("missing )")
            pos += 1
            return v
        if tokens[pos] in (")", "AND", "OR", "WITH"):
            raise ValueError(f"unexpected {tokens[pos]}")
        ident = tokens[pos]
        pos += 1
        if pos < len(tokens) and tokens[pos] == "WITH":
            if pos + 1 >= len(tokens):
                raise ValueError("WITH without exception")
            exc = tokens[pos + 1]
            pos += 2
            return ok(ident, exc)
        return ok(ident)

    def and_() -> bool:
        nonlocal pos
        v = atom()
        while pos < len(tokens) and tokens[pos] == "AND":
            pos += 1
            v = atom() and v
        return v

    def or_() -> bool:
        nonlocal pos
        v = and_()
        while pos < len(tokens) and tokens[pos] == "OR":
            pos += 1
            v = and_() or v
        return v

    try:
        v = or_()
    except ValueError:
        return False
    return pos == len(tokens) and v


def licence_ok(declared: str, allowed: list[str]) -> bool:
    """`declared` is `_declared_license`: an SPDX expression, or `; `-joined License field and classifier names (each a
    legacy name or an SPDX expression). Every `; ` part must be satisfied: they are not alternatives (a dual licence is
    an SPDX `OR`, in a License-Expression or the License field)."""
    parts = [p.strip() for p in declared.split(";")]
    return all(spdx_ok(LEGACY.get(p.lower(), p), allowed) for p in parts)


def check(roots: list[str] | None = None) -> list[tuple[str, str, str]]:
    """(name, version, declared licence) of every distribution in the closure that the allow-list does not satisfy.
    A listed exception applies only while the declared licence is the one recorded for it."""
    allow = load_allowlist()
    allowed = allow["allowed"] + allow["python_extra"]
    excepted = {(e["name"], e["license"]) for e in allow["exceptions"]}
    bad = []
    for name, dist in sorted(closure(roots or ROOTS).items()):
        declared = _declared_license(dist)
        if (name, declared) in excepted or licence_ok(declared, allowed):
            continue
        bad.append((name, dist.version, declared))
    return bad


def main(argv: list[str]) -> int:
    if "--check" in argv:
        bad = check()
        for name, version, lic in bad:
            print(f"{name} {version}: {lic}")
        return 1 if bad else 0
    engine = Path(argv[argv.index("--engine") + 1]) if "--engine" in argv else None
    json.dump({"packages": collect(), "runtime": runtime_and_tools(), "native": native(engine)}, sys.stdout, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
