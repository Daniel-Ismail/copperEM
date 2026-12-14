"""Find decoupling capacitors between a rail and its reference net, grouped by value and package."""

from __future__ import annotations

import re

from ..model import Board
from .elements import Decap, parse_value

_PKG = re.compile(r"(0201|0402|0603|0805|1206|1210)")
ESL_BY_PKG = {"0201": 0.25e-9, "0402": 0.4e-9, "0603": 0.6e-9, "0805": 0.8e-9, "1206": 1.0e-9, "1210": 1.0e-9}
ESL_UNKNOWN_PKG = 1.0e-9
MOUNTING_L = 0.3e-9  # pads + vias to the planes, typical
ESR_DEFAULT = 0.020
DEFAULT_FIELDS = ("esr", "esl", "derate")  # model fields a detected group takes from defaults


def _natural(ref: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", ref)]


def detect_decaps(board: Board, net: str, ref_net: str = "GND") -> list[Decap]:
    """Two-pad parts with one pad on `net` and one on `ref_net`. C is the board's value field;
    ESR, ESL and DC-bias derating are defaults (source 'default', unconfirmed) until the user or a
    cited datasheet replaces them."""
    by_ref: dict[str, list] = {}
    for p in board.pads:
        by_ref.setdefault(p.ref, []).append(p)
    fps = {f.ref: f for f in board.footprints}
    groups: dict[tuple[float, str], list[str]] = {}
    labels: dict[tuple[float, str], str] = {}
    for ref, pads in by_ref.items():
        if len(pads) != 2 or sorted(p.net for p in pads) != sorted([net, ref_net]):
            continue
        fp = fps.get(ref)
        if fp is None:
            continue
        c = parse_value(fp.value)
        if c is None:
            continue
        m = _PKG.search(fp.lib_id)
        pkg = m.group(1) if m else "?"
        key = (c, pkg)
        groups.setdefault(key, []).append(ref)
        labels[key] = fp.value
    out = []
    for (c, pkg), refs in sorted(groups.items(), key=lambda kv: _natural(sorted(kv[1], key=_natural)[0])):
        refs = sorted(refs, key=_natural)
        esl = ESL_BY_PKG.get(pkg, ESL_UNKNOWN_PKG) + MOUNTING_L
        out.append(Decap(f"{refs[0]} group {labels[(c, pkg)]} {pkg}", len(refs), c, ESR_DEFAULT, esl, 1.0, "default",
                         False, tuple(refs), DEFAULT_FIELDS))
    return out
