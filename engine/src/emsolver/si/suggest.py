"""What the board's names say about its signals: pairs, buses, classes that name an impedance, series parts.

Only a proposal, each entry with its reason. No tolerance, rise time or matching limit is ever proposed, and an impedance only
where a net class's name states it.
"""

from __future__ import annotations

import re
from collections import defaultdict

from ..classify import classify
from ..model import Board
from ..pdn.elements import parse_value
from .cuts import reference_nets

PAIR_ENDS = (("_P", "_N"), ("DP", "DM"), ("P", "N"), ("+", "-"))
OHM = re.compile(r"(?i)(?<![\d.])(\d{2,3}(?:\.\d+)?)[ _-]?(?:ohms?|r|Ω)(?![a-z])")
INDEXED = re.compile(r"^(.*?)(?:\[(\d+)\]|(\d+))$")
AUTO = re.compile(r"^(Net-\(|unconnected-\()")
VOLTAGE = re.compile(r"(?i)^[A-Z]?[+-]?\d+V\d+$")
R_VALUE = re.compile(r"(?i)^(?:R_)?(\d+(?:\.\d+)?)\s*(?:(m)?(?:R|Ω|ohms?)?|R(\d+))(?:[_/ ].*)?$")
SERIES_R_MAX = 75.0  # ohm: a larger one is no series termination
DIFF_FROM = 75.0  # ohm: a class value from here on means the pair, not one trace
MIN_BUS = 3


def pairs_of(nets: list[str]) -> list[tuple[str, str]]:
    """Differential pairs by name, in the order of `nets`."""
    present, used, out = set(nets), set(), []
    for n in nets:
        if n in used or AUTO.match(n):
            continue
        for a, b in PAIR_ENDS:
            mate = n[:-len(a)] + b
            if n.endswith(a) and len(n) > len(a) and mate in present and mate not in used:
                out.append((n, mate))
                used |= {n, mate}
                break
    return out


def resistance(value: str) -> float | None:
    """'22', '22R', '4R7', '0R', '33 ohm', 'R_22R_0402' in ohm; None for anything else, a k value included."""
    m = R_VALUE.match((value or "").strip())
    if not m:
        return None
    whole, milli, frac = m.groups()
    return float(f"{whole}.{frac}") if frac and "." not in whole else float(whole) * (1e-3 if milli else 1)


def _series(board: Board, refs: set[str], pairs, cls) -> list[dict]:
    pads = defaultdict(list)
    for p in board.pads:
        pads[p.ref].append(p.net)
    halves = {frozenset(p) for p in pairs}
    routed = {t.net for t in board.tracks}
    chips = defaultdict(set)  # the parts with more than two pads on each net: what a signal runs to
    for p in board.pads:
        if len(pads[p.ref]) > 2:
            chips[p.net].add(p.ref)
    out = []
    for f in board.footprints:
        nets = pads.get(f.ref, [])
        if len(nets) != 2 or not all(nets) or nets[0] == nets[1] or refs & set(nets) or not routed >= set(nets):
            continue
        if frozenset(nets) in halves:  # across the pair: its termination
            continue
        if any(cls[n].cls in ("power", "switching") for n in nets):
            continue
        if not all(chips[n] for n in nets):  # the far side ends in other small parts: a termination or a filter
            continue
        if f.ref[:1].upper() == "C" and parse_value(f.value) is not None:
            why = f"a {f.value} capacitor in line between two signals"
        elif f.ref[:1].upper() == "R" and (r := resistance(f.value)) is not None and r <= SERIES_R_MAX:
            why = f"a {f.value} resistor in line between two signals"
        else:
            continue
        out.append({"ref": f.ref, "value": f.value, "nets": nets, "reason": why})
    return out


def _stem(n: str) -> tuple[str, int] | None:
    m = INDEXED.match(n)
    if not m or not m.group(1) or VOLTAGE.match(re.split(r"[/_]", n)[-1]):
        return None
    return m.group(1), int(m.group(2) or m.group(3))


def suggest_si(board: Board, overrides: dict | None = None, netclasses: dict | None = None) -> dict:
    netclasses = netclasses or {}
    refs = set(reference_nets(board, overrides, netclasses))
    cls = classify(board, overrides or {}, netclasses)
    routed = {t.net for t in board.tracks} | {a.net for a in board.arcs}
    signals = [n for n in board.nets if n and n not in refs and n in routed and cls[n].cls not in ("power", "switching")]
    pairs = pairs_of(signals)
    series = _series(board, refs, pairs, cls)
    in_pair = {n for p in pairs for n in p}

    targets, taken = [], set()
    by_class = defaultdict(list)
    for n in signals:
        if n in netclasses:
            by_class[netclasses[n]].append(n)
    for name, nets in by_class.items():
        m = OHM.search(name)
        ohm = float(m.group(1)) if m else None
        own_pairs = [p for p in pairs if p[0] in nets and p[1] in nets]
        single = [n for n in nets if not any(n in p for p in own_pairs)]
        why = f"KiCad net class {name}" + (f", whose name says {ohm:g} ohm" if ohm else "")
        if own_pairs:
            fits = ohm is not None and ohm >= DIFF_FROM
            targets.append({"label": f"{name} pairs" if single else name, "kind": "diff", "ohm": ohm if fits else None,
                            "pairs": [list(p) for p in own_pairs], "reason": why})
        if single:
            fits = ohm is not None and ohm < DIFF_FROM
            targets.append({"label": name, "kind": "single", "ohm": ohm if fits else None, "nets": single, "reason": why})
        taken |= set(nets)
    rest = [p for p in pairs if not taken & set(p)]
    if rest:
        targets.append({"label": "Pairs", "kind": "diff", "ohm": None, "pairs": [list(p) for p in rest],
                        "reason": "their names end like the two halves of a differential pair"})
    return {"targets": targets, "groups": _groups(board, signals, pairs, in_pair, series), "series": series,
            "pairs": [list(p) for p in pairs], "signals": signals, "references": [n for n in board.nets if n in refs],
            "netclasses": {n: netclasses[n] for n in signals if n in netclasses}}


def _groups(board: Board, signals, pairs, in_pair, series) -> list[dict]:
    """Numbered signals, or numbered pairs, that all run between the same two parts."""
    joined = defaultdict(set)
    for s in series:
        a, b = s["nets"]
        joined[a].add(b)
        joined[b].add(a)
    skip = {s["ref"] for s in series}
    on, size = defaultdict(set), defaultdict(int)
    for p in board.pads:
        on[p.net].add(p.ref)
        size[p.ref] += 1

    def parts(m) -> set[str]:
        got = [set().union(on[n], *(on[k] for k in joined[n])) - skip for n in m]
        return set.intersection(*got)

    stems: dict[tuple[str, bool], list[tuple[int, tuple[str, ...]]]] = defaultdict(list)
    for n in signals:
        if n not in in_pair and not AUTO.match(n) and (s := _stem(n)):
            stems[s[0], False].append((s[1], (n,)))
    for p in pairs:
        end = next(a for a, _ in PAIR_ENDS if p[0].endswith(a))
        if s := _stem(p[0][:-len(end)].rstrip("_")):
            stems[s[0], True].append((s[1], p))
    out = []
    for (stem, paired), rows in stems.items():
        rows.sort()
        members = [m for _, m in rows]
        common = set.intersection(*(parts(m) for m in members))
        if len(members) < MIN_BUS or len(common) < 2:
            continue
        start, end = sorted(common, key=lambda r: (-size[r], r))[:2]
        out.append({"name": f"{stem}[{rows[0][0]}..{rows[-1][0]}]", "nets": [] if paired else [m[0] for m in members],
                    "pairs": [list(m) for m in members] if paired else [], "start": start, "end": end,
                    "reason": f"{len(members)} numbered {'pairs' if paired else 'signals'} that all run from {start} to {end}"})
    return out
