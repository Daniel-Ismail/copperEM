"""The power tree: one supply, the converters and the series parts between it and the loads.

Loads are not part of it: they are the sinks of the project's rails, so a current is typed in one place only. A value the
board does not hold (an efficiency, a resistance) is None until the user gives it: `missing` names it and nothing is
solved before."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from ..dc.network import DcSetupError
from ..dc.run import _suggest
from ..model import Board

if TYPE_CHECKING:
    from ..project import RailSpec

KINDS = ("ldo", "buck", "boost", "buck-boost")  # "ldo": a linear regulator; the others convert power
LINK_KINDS = ("link", "diode")


class TreeError(DcSetupError):
    """The tree does not describe a solvable board; the message names the part."""


@dataclass(frozen=True)
class Supply:
    ref: str
    net: str
    voltage: float | None


@dataclass(frozen=True)
class Converter:
    ref: str  # the regulator
    kind: str  # KINDS
    in_net: str
    out_net: str
    voltage: float | None  # set output voltage, V
    eff_min: float | None = None  # efficiency range, 0..1 (not of an LDO)
    eff_max: float | None = None
    iq_a: float = 0.0  # its own operating current, A
    in_ref: str = ""  # the part whose in_net pads take the input current ("": the regulator)
    out_ref: str = ""  # the part whose out_net pads feed the output, e.g. the inductor ("": the regulator)
    ground_ref: str = ""  # the part whose ground pads carry the return current ("": the regulator)
    reference_ref: str = ""  # the part whose ground pads are the 0 V the output is regulated to ("": ground_ref)
    sense_ref: str = ""  # the part whose output-side pads the output is sensed at ("": the out_ref pads)
    confirmed: bool = False
    fingerprint: str = ""  # of its parts on the board when it was confirmed (see `fingerprint`)

    @property
    def input_part(self) -> str:
        return self.in_ref or self.ref

    @property
    def output_part(self) -> str:
        return self.out_ref or self.ref

    @property
    def return_part(self) -> str:
        return self.ground_ref or self.ref

    @property
    def reference_part(self) -> str:
        return self.reference_ref or self.return_part


@dataclass(frozen=True)
class Link:
    ref: str
    from_net: str
    to_net: str
    r_ohm: float | None  # series resistance, 0R parts included
    kind: str = "link"  # LINK_KINDS
    vf_v: float | None = None  # a diode's forward voltage at its highest current, V
    confirmed: bool = False
    fingerprint: str = ""


@dataclass(frozen=True)
class PowerTree:
    supply: Supply
    ground: str = "GND"
    converters: list[Converter] = field(default_factory=list)
    links: list[Link] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)  # parts the user says draw nothing that matters here

    def feeder(self, net: str) -> Supply | Converter | Link | None:
        """What feeds `net`."""
        if net == self.supply.net:
            return self.supply
        return next((x for x in self.converters if x.out_net == net), None) or next(
            (x for x in self.links if x.to_net == net), None)

    def feeder_ref(self, net: str) -> str:
        f = self.feeder(net)
        return f.output_part if isinstance(f, Converter) else f.ref

    def nets(self) -> list[str]:
        """Every power net of the tree, a feeder's before those it feeds."""
        out, seen = [self.supply.net], {self.supply.net}
        for net in out:
            for x in (*self.converters, *self.links):
                a, b = (x.in_net, x.out_net) if isinstance(x, Converter) else (x.from_net, x.to_net)
                if a == net and b not in seen:
                    out.append(b)
                    seen.add(b)
        return out


def in_use(tree: PowerTree, rails: list[RailSpec]) -> tuple[PowerTree, list[Converter]]:
    """(the tree without the branches that carry no current, the converters left out): a branch is in use when a rail of
    the project has a load behind it, or a converter in it has an operating current. Values of the others do not matter."""
    needed = {r.net for r in rails if any(a > 0 for _, a in r.sinks)} | {c.in_net for c in tree.converters if c.iq_a > 0}
    needed |= {c.out_net for c in tree.converters if c.iq_a > 0}
    for net in reversed(tree.nets()):
        f = tree.feeder(net)
        if net in needed and not isinstance(f, Supply):
            needed.add(f.in_net if isinstance(f, Converter) else f.from_net)
    return (replace(tree, converters=[c for c in tree.converters if c.out_net in needed],
                    links=[k for k in tree.links if k.to_net in needed]),
            [c for c in tree.converters if c.out_net not in needed])


def missing(tree: PowerTree) -> list[str]:
    """The values still to be given, each named with its part; [] when the tree can be solved."""
    out = [] if tree.supply.voltage else [f"{tree.supply.ref}: supply voltage"]
    for c in tree.converters:
        if not c.voltage:
            out.append(f"{c.ref} ({c.out_net}): output voltage")
        if c.kind != "ldo" and (c.eff_min is None or c.eff_max is None):
            out.append(f"{c.ref} ({c.out_net}): efficiency")
    for k in tree.links:
        if k.r_ohm is None:
            out.append(f"{k.ref} ({k.to_net}): resistance")
        if k.kind == "diode" and k.vf_v is None:
            out.append(f"{k.ref} ({k.to_net}): forward voltage")
    return out


def fingerprint(board: Board, x: Converter | Link) -> str:
    """What the board says about the parts of `x`: value, footprint and the net of every pad. A confirmation holds for this."""
    refs = {x.ref} if isinstance(x, Link) else {x.ref, x.input_part, x.output_part, x.return_part, x.reference_part,
                                                x.sense_ref or x.ref}
    seen = [[r, sorted([f.value, f.lib_id] for f in board.footprints if f.ref == r),
             sorted({(p.number, p.net) for p in board.pads if p.ref == r})] for r in sorted(refs)]
    return hashlib.sha256(json.dumps(seen).encode()).hexdigest()[:12]


def changed_parts(board: Board, tree: PowerTree) -> list[Converter | Link]:
    """The confirmed parts that are not on the board as they were confirmed. One without a fingerprint (a project written
    by hand) is taken as confirmed for the board as it is."""
    return [x for x in (*tree.converters, *tree.links)
            if x.confirmed and x.fingerprint and x.fingerprint != fingerprint(board, x)]


def check_tree(board: Board, tree: PowerTree) -> None:
    """Raise TreeError when a net is fed twice, the tree has a loop or a loose end, or a part is not where the tree says."""
    fed: dict[str, str] = {tree.supply.net: tree.supply.ref}
    for x in (*tree.converters, *tree.links):
        a, b = (x.in_net, x.out_net) if isinstance(x, Converter) else (x.from_net, x.to_net)
        if a == b:
            raise TreeError(f"{x.ref} has the same net {a!r} on both sides")
        if b in fed:
            raise TreeError(f"{b!r} is fed by {fed[b]} and by {x.ref}: keep the one that feeds it in the case you check")
        fed[b] = x.ref
    reached = set(tree.nets())
    for x in (*tree.converters, *tree.links):
        a = x.in_net if isinstance(x, Converter) else x.from_net
        if a not in reached:
            raise TreeError(f"{x.ref} is fed from {a!r}, which nothing leads to from {tree.supply.ref}: add the part "
                            "that feeds it, or take it out")
    if tree.ground in fed:
        raise TreeError(f"{tree.ground!r} is the ground of the tree and cannot be a supply net")
    for net in (*fed, tree.ground):
        if net not in board.nets:
            raise TreeError(f"net {net!r} not found on the board{_suggest(net, board.nets)}")
    s = tree.supply
    _on(board, s.ref, s.net, "supply")
    _on(board, s.ref, tree.ground, "supply")
    if s.voltage is not None and s.voltage < 0:
        raise TreeError("a negative supply is not supported yet")
    for c in tree.converters:
        if c.voltage is not None and c.voltage < 0:
            raise TreeError(f"{c.ref}: a negative output is not supported yet")
        _on(board, c.input_part, c.in_net, f"input of {c.ref}")
        _on(board, c.output_part, c.out_net, f"output of {c.ref}")
        _on(board, c.return_part, tree.ground, f"ground of {c.ref}")
        _on(board, c.reference_part, tree.ground, f"0 V reference of {c.ref}")
        if c.sense_ref and sense_net(board, tree, c) is None:
            raise TreeError(f"{c.sense_ref} (sense point of {c.ref}) has no pad on {c.out_net!r} or a net its series parts "
                            "lead to")
    for k in tree.links:
        _on(board, k.ref, k.from_net, "series part")
        _on(board, k.ref, k.to_net, "series part")


def _on(board: Board, ref: str, net: str, what: str) -> None:
    nets = {p.net for p in board.pads if p.ref == ref}
    if not nets:
        refs = sorted({p.ref for p in board.pads})
        raise TreeError(f"{ref} ({what}) not found on the board{_suggest(ref, refs)}")
    if net not in nets:
        raise TreeError(f"{ref} ({what}) has no pad on net {net!r} (its nets: {', '.join(sorted(n for n in nets if n))})")


def sense_net(board: Board, tree: PowerTree, c: Converter) -> str | None:
    """The net the sense part is on: the output net, else the first net the output's series parts lead to."""
    if not c.sense_ref:
        return None
    nets = {p.net for p in board.pads if p.ref == c.sense_ref}
    region = [c.out_net]
    for net in region:
        region += [k.to_net for k in tree.links if k.from_net == net and k.to_net not in region]
    return next((n for n in region if n in nets), None)


# ---- project file and RPC shape ------------------------------------------------------------------------------------

def _number(d: dict, key: str, where: str, low: float, high: float = math.inf, optional: bool = True) -> float | None:
    v = d.get(key)
    if v is None:
        if optional:
            return None
        raise TreeError(f"{where}: missing '{key}'")
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not low <= v <= high:
        span = f"between {low:g} and {high:g}" if math.isfinite(high) else f"of {low:g} or more"
        raise TreeError(f"{where}: '{key}' must be a number {span}, got {v!r}")
    return float(v)


def _text(d: dict, key: str, where: str, default: str | None = None) -> str:
    v = d.get(key, default)
    if not isinstance(v, str) or (default is None and not v):
        raise TreeError(f"{where}: '{key}' must be a name")
    return v


def _table(d, where: str, keys: tuple[str, ...]) -> dict:
    if not isinstance(d, dict):
        raise TreeError(f"{where}: must be a table")
    for k in d:
        if k not in keys:
            raise TreeError(f"{where}: unknown setting {k!r}")
    return d


def _flag(d: dict, where: str) -> bool:
    v = d.get("confirmed", False)
    if not isinstance(v, bool):
        raise TreeError(f"{where}: 'confirmed' must be true or false")
    return v


def _tables(d: dict, key: str) -> list:
    v = d.get(key, [])
    if not isinstance(v, list):
        raise TreeError(f"tree: '{key}' must be a list")
    return v


_CONVERTER_PARTS = ("in_ref", "out_ref", "ground_ref", "reference_ref", "sense_ref")


def tree_from_dict(d: dict) -> PowerTree:
    """The [tree] table (also the RPC shape)."""
    d = _table(d, "tree", ("supply", "ground", "converters", "links", "ignored"))
    s = _table(d.get("supply"), "tree supply", ("ref", "net", "voltage"))
    supply = Supply(_text(s, "ref", "tree supply"), _text(s, "net", "tree supply"), _number(s, "voltage", "tree supply", 0))
    converters = []
    for i, c in enumerate(_tables(d, "converters"), start=1):
        where = f"tree converter {i}" + (f" ({c['ref']})" if isinstance(c, dict) and isinstance(c.get("ref"), str) else "")
        c = _table(c, where, ("ref", "kind", "in_net", "out_net", "voltage", "eff_min", "eff_max", "iq_a", "confirmed", "fingerprint",
                              *_CONVERTER_PARTS))
        if c.get("kind") not in KINDS:
            raise TreeError(f"{where}: 'kind' must be one of {', '.join(KINDS)}, got {c.get('kind')!r}")
        lo, hi = (_number(c, k, where, 0.01, 1) for k in ("eff_min", "eff_max"))
        if lo is not None and hi is not None and lo > hi:
            raise TreeError(f"{where}: 'eff_min' is above 'eff_max'")
        converters.append(Converter(_text(c, "ref", where), c["kind"], _text(c, "in_net", where), _text(c, "out_net", where),
                                    _number(c, "voltage", where, 0), lo, hi, _number(c, "iq_a", where, 0) or 0.0,
                                    **{k: _text(c, k, where, "") for k in _CONVERTER_PARTS}, confirmed=_flag(c, where),
                                    fingerprint=_text(c, "fingerprint", where, "")))
    links = []
    for i, k in enumerate(_tables(d, "links"), start=1):
        where = f"tree link {i}" + (f" ({k['ref']})" if isinstance(k, dict) and isinstance(k.get("ref"), str) else "")
        k = _table(k, where, ("ref", "from_net", "to_net", "r_ohm", "kind", "vf_v", "confirmed", "fingerprint"))
        kind = k.get("kind", "link")
        if kind not in LINK_KINDS:
            raise TreeError(f"{where}: 'kind' must be one of {', '.join(LINK_KINDS)}, got {kind!r}")
        links.append(Link(_text(k, "ref", where), _text(k, "from_net", where), _text(k, "to_net", where),
                          _number(k, "r_ohm", where, 0), kind, _number(k, "vf_v", where, 0), _flag(k, where),
                          _text(k, "fingerprint", where, "")))
    ignored = _tables(d, "ignored")
    if any(not isinstance(x, str) for x in ignored):
        raise TreeError("tree: 'ignored' must be a list of part names")
    return PowerTree(supply, _text(d, "ground", "tree", "GND"), converters, links, list(ignored))


def tree_to_dict(t: PowerTree) -> dict:
    """tree_from_dict's shape; a value not given yet, and one at its default, is left out."""
    def some(d: dict) -> dict:
        return {k: v for k, v in d.items() if v not in (None, "")}

    return {"supply": some({"ref": t.supply.ref, "net": t.supply.net, "voltage": t.supply.voltage}), "ground": t.ground,
            "converters": [some({"ref": c.ref, "kind": c.kind, "in_net": c.in_net, "out_net": c.out_net,
                                 "voltage": c.voltage, "eff_min": c.eff_min, "eff_max": c.eff_max, "iq_a": c.iq_a or None,
                                 **{k: getattr(c, k) for k in _CONVERTER_PARTS}, "confirmed": c.confirmed,
                                 "fingerprint": c.fingerprint})
                           for c in t.converters],
            "links": [some({"ref": k.ref, "from_net": k.from_net, "to_net": k.to_net, "r_ohm": k.r_ohm, "kind": k.kind,
                            "vf_v": k.vf_v, "confirmed": k.confirmed, "fingerprint": k.fingerprint}) for k in t.links],
            "ignored": list(t.ignored)}
