"""Net classes from the KiCad project file next to a board."""

from __future__ import annotations

import json
import re
from pathlib import Path


def net_classes(board_path: str | Path, nets: list[str]) -> dict[str, str]:
    """The class each net gets from the .kicad_pro of the same name: explicit assignments first, then the first pattern that
    fits. The Default class is left out; no project file, or one that cannot be read, gives none."""
    path = Path(board_path)
    name = path.name.removesuffix(".zst").removesuffix(".kicad_pcb")
    try:
        got = json.loads(path.with_name(name + ".kicad_pro").read_text(encoding="utf-8"))["net_settings"]
        fixed = got.get("netclass_assignments") or {}
        patterns = [(_pattern(p["pattern"]), p["netclass"]) for p in got.get("netclass_patterns") or []]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}
    out = {}
    for n in nets:
        cls = fixed.get(n) if isinstance(fixed, dict) else None
        if isinstance(cls, list):
            cls = cls[0] if cls else None
        cls = cls or next((c for p, c in patterns if p(n)), None)
        if isinstance(cls, str) and cls and cls != "Default":
            out[n] = cls
    return out


def _pattern(text: str):
    """KiCad's net class pattern: the whole name, with * and ? as wildcards."""
    if not isinstance(text, str):
        raise TypeError("pattern")
    rx = re.compile("".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in text), re.DOTALL)
    return lambda n: rx.fullmatch(n) is not None
