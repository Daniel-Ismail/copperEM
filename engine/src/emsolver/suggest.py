"""Suggested rail setups read from the board: for every power net its voltage, return net, source and loads.

Suggestions only. Nothing here is confirmed, and what a board file does not hold is never made up: a load comes without
a current, a net whose name gives no voltage comes without one, and a net that several parts could feed equally well
comes without a source. Each suggestion carries the reason it was made, for the user to check."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .classify import _REGULATOR, _SW_PIN, NetClass, classify
from .model import Board, Pad

_PREFIX = re.compile(r"^[A-Za-z]+")
_GROUND = re.compile(r"(?i)^(.*_)?([ADPSC]?GND[A-Z0-9]*(_.*)?|VSS[A-Z0-9]*|0V|GROUND)$")
# 3V3, 0V85, 5V, 3.3V, also 3V3A / 5VSB; not the 1V of CH1VDD
_VOLTS = re.compile(r"(?i)(?<![\d.])(\d{1,3}(?:\.\d+)?)V(\d{1,3})?(?=$|[^A-Z0-9]|(?:[ADP]|SB)(?:$|[^A-Z0-9]))")
_NEGATIVE = re.compile(r"(?i)^(-|N(EG)?_?)\d")

_OUT_PIN = re.compile(r"^(P?VOUT|OUT|VO|VREGOUT|REGOUT|LDOOUT)\d*[A-D]?$")
_IN_PIN = re.compile(r"^([AP]?VIN|IN|VINP|VSUPPLY)\d*[A-D]?$")
_NOT_SUPPLY = re.compile(r"(MON|SENSE|SNS|FB|DET|REF|VOS|MODE|SEL|DIR|RESET|PRTDIS)|^(EN|PG|PGOOD|SHDN)\d*$")
_SUPPLY = re.compile(r"V|^IN\d*$|PWR|POWER|\+")
_SHIELD = re.compile(r"^(SH\d*|SHIELD|SHELL|MP\d*|NC\d*)$")
_ZERO_OHM = re.compile(r"(?i)(?:^|[_ ])(0([RΩ]|OHMS?)?0*|0\.0+)(?:$|[_ /])|JUMPER")
_SHUNT = re.compile(r"(?i)(?:^|[_ ])(\d+(\.\d+)?m([RΩ]|OHMS?)?|0?R0\d+|0\.0\d+([RΩ]|OHMS?)?)(?:$|[_ /])")
_POWER_CONN = re.compile(r"(?i)barrel|usb|screw|terminal|battery|power|dc.?jack|xt\d0")

_CONNECTOR = {"J", "P", "CN", "CON", "USB", "BT", "BAT"}
_PASSIVE = {"C", "R", "RN", "RV", "L", "FB", "F", "D", "LED", "TP", "NT", "H", "MH", "FID", "TVS", "ZD", "RT", "CP",
            "JP", "SW", "S"}
_LINK = {"L", "FB", "F", "NT", "R", "D", "JP", "SW", "S"}  # two-net parts that can pass a supply on from another net

# How sure a source is. At STRONG the part is known to feed the net; WEAK ones are used only when nothing is STRONG.
_STRONG, _POWER_IN, _WEAK, _NONE = 3, 2, 1, 0


@dataclass(frozen=True)
class SourceOption:
    ref: str
    value: str
    reason: str
    on_ref_net: bool  # has a pad on the return net: without one the rail needs a return source
    return_ref: str | None = None  # for a part without one: the part that makes the supply and has one
    return_reason: str = ""  # why that part, or why none is suggested; "" with a pad of its own


@dataclass(frozen=True)
class ReturnOption:
    ref: str
    value: str
    reason: str


@dataclass(frozen=True)
class LoadOption:
    ref: str
    value: str
    kind: str  # chip | regulator | connector | link | other
    reason: str
    pads: int
    on_ref_net: bool
    likely: bool  # False: listed, but probably draws no supply current here


@dataclass(frozen=True)
class RailSuggestion:
    net: str
    ref_net: str | None
    voltage: float | None
    voltage_reason: str
    source: str | None
    source_reason: str
    sources: list[SourceOption] = field(default_factory=list)  # best first
    loads: list[LoadOption] = field(default_factory=list)  # best impedance port first
    returns: list[ReturnOption] = field(default_factory=list)  # parts that can be the return source, suggested ones first


@dataclass(frozen=True)
class Skipped:
    net: str
    reason: str


def _short(net: str) -> str:
    """The net name without its sheet path."""
    return net.rsplit("/", 1)[-1]


def is_ground_name(net: str) -> bool:
    return bool(_GROUND.match(_short(net)))


def voltage_from_name(net: str) -> tuple[float | None, str]:
    """(volts, reason) from a net name such as +3V3, VDD_0V85 or POE_12V; (None, reason) when it gives none or two."""
    name = _short(net)
    if _NEGATIVE.match(name):
        return None, "the name looks like a negative supply"
    found = {float(f"{a}.{b}") if b and "." not in a else float(a) for a, b in _VOLTS.findall(name)} - {0.0}
    if len(found) == 1:
        return found.pop(), "from the net name"
    return None, "the net name gives more than one voltage" if found else "the net name does not give a voltage"


def _pin(p: Pad) -> str:
    """The pin's function without KiCad's markup (V_{OUT} -> VOUT), "" when the footprint gives only its number."""
    f = re.sub(r"[_{}~\s/]", "", p.pin_function).upper()
    return "" if f == p.number.upper() else f


def _shield(p: Pad) -> bool:
    return bool(_SHIELD.match(_pin(p) or p.number.upper()))


def _natural(ref: str) -> list:
    return [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.split(r"(\d+)", ref) if t]


class _Parts:
    """The board by part and by net, and which part feeds each net."""

    def __init__(self, board: Board, classes: dict):
        self.classes = classes
        self.fps = {f.ref: f for f in board.footprints}
        self.pads: dict[str, list[Pad]] = {}  # by ref
        self.on_net: dict[str, dict[str, list[Pad]]] = {}  # net -> ref -> its pads there
        for p in board.pads:
            self.pads.setdefault(p.ref, []).append(p)
            if p.net and p.ref:
                self.on_net.setdefault(p.net, {}).setdefault(p.ref, []).append(p)
        self.nets_of = {ref: {p.net for p in ps if p.net} for ref, ps in self.pads.items()}
        self.senses: dict[str, set[str]] = {}  # net -> regulators that make it through an inductor and only sense it
        self.drawn: dict[str, dict[str, str]] = {}  # net -> input inductor -> the boost regulator that draws through it
        self.fed: dict[str, dict[str, tuple[int, str]]] = {}  # net -> ref -> (how sure, reason)
        self.through: dict[str, set[str]] = {}  # net -> the link parts that feed it from another net
        for net in self.on_net:
            if not is_ground_name(net):
                self.fed[net] = self._own_sources(net)
        self._follow_links()

    def value(self, ref: str) -> str:
        return self.fps[ref].value if ref in self.fps else ""

    def _text(self, ref: str) -> str:
        f = self.fps.get(ref)
        return f"{f.value} {f.lib_id}" if f else ""

    def prefix(self, ref: str) -> str:
        m = _PREFIX.match(ref)
        return m.group(0).upper() if m else ""

    def is_connector(self, ref: str) -> bool:
        return self.prefix(ref) in _CONNECTOR or bool(re.search(r"(?i)connector|receptacle|socket|header",
                                                                self.fps[ref].lib_id if ref in self.fps else ""))

    def is_passive(self, ref: str) -> bool:
        return self.prefix(ref) in _PASSIVE

    def _switch_part(self, net: str) -> Pad | None:
        """The regulator pad that makes `net` a switch node."""
        return next((p for ref, ps in self.on_net.get(net, {}).items() if not self.is_passive(ref) for p in ps
                     if _SW_PIN.search(p.pin_function or "")), None)

    def is_regulator(self, ref: str) -> bool:
        """A switch pin, or an input and an output pin (an oscillator has an output pin only)."""
        if self.is_passive(ref) or self.is_connector(ref):
            return False
        pads = self.pads.get(ref, [])
        pins = [_pin(p) for p in pads]
        return any(_SW_PIN.search(p.pin_function or "") for p in pads) or (
            any(_OUT_PIN.match(x) for x in pins) and any(_IN_PIN.match(x) for x in pins))

    def _is_input_inductor(self, net: str, sw_net: str, regulator: str) -> bool:
        """Whether an inductor between `net` and the switch node `sw_net` carries current out of `net` (boost, SEPIC)
        and not into it (buck). Two signs: a diode leads on from the switch node to another supply, or every input pin
        of the regulator is on `net`, directly or behind a link. A power chip that also has an input elsewhere may make
        `net` with a buck and feed its own LDO from it, so one input pin here is not enough."""
        for ref, ps in self.on_net[sw_net].items():
            others = self.nets_of[ref] - {sw_net}
            if self.prefix(ref) == "D" and len(others) == 1 and not is_ground_name(next(iter(others))) and any(
                    (_pin(p) or p.number.upper()) in ("A", "2") for p in ps):
                return True
        inputs = {p.net for p in self.pads[regulator] if p.net and _IN_PIN.match(_pin(p))}
        near = {net}.union(*(self.nets_of[r] for r in self.on_net[net] if self.prefix(r) != "L" and self._passes_supply(r)))
        return bool(inputs) and inputs <= near

    def _own_sources(self, net: str) -> dict[str, tuple[int, str]]:
        """Parts that feed `net` by themselves: an output inductor, an output pin, a regulator, a connector."""
        out: dict[str, tuple[int, str]] = {}
        parts = self.on_net[net]
        behind_inductor: set[str] = set()
        for ref in parts:
            others = self.nets_of[ref] - {net}
            if self.prefix(ref) == "L" and len(others) == 1:
                sw = self._switch_part(next(iter(others)))
                if sw is not None and self._is_input_inductor(net, next(iter(others)), sw.ref):
                    self.drawn.setdefault(net, {})[ref] = sw.ref
                elif sw is not None:
                    out[ref] = (_STRONG, f"output inductor of regulator {sw.ref}")
                    behind_inductor.add(sw.ref)
        self.senses[net] = behind_inductor
        for ref, ps in parts.items():
            if ref in out or ref in behind_inductor or self.is_passive(ref):
                continue
            pins = [_pin(p) for p in ps]
            if self.is_connector(ref):
                if all(_shield(p) for p in ps):
                    continue
                strong_in = self.prefix(ref) in ("BT", "BAT") or bool(_POWER_CONN.search(self._text(ref)))
                out[ref] = (_POWER_IN if strong_in else _WEAK, "power connector" if strong_in else "connector")
            elif any(_OUT_PIN.match(x) for x in pins) and not any(_IN_PIN.match(x) for x in pins):
                pin = next(p for p in ps if _OUT_PIN.match(_pin(p)))
                out[ref] = (_STRONG, f"its output pin {pin.number} is on this net")
            elif not any(pins) and ref in self.fps and _REGULATOR.search(self.fps[ref].value):
                out[ref] = (_POWER_IN, "the part number looks like a regulator (this board has no pin names to check)")
        return out

    def _passes_supply(self, ref: str) -> bool:
        pre = self.prefix(ref)
        if pre not in _LINK or len(self.nets_of[ref]) != 2:
            return False
        if pre == "R":
            return bool(_ZERO_OHM.search(self.value(ref)) or _SHUNT.search(self.value(ref)))
        return True

    def _follow_links(self) -> None:
        """A net with no source of its own is fed through the 0R links, beads, fuses, inductors and diodes that join it
        to a net that has one, step by step from the fed nets outwards, so the direction of a link is known."""
        links: dict[str, list[tuple[str, str]]] = {}
        output_inductors = {ref for s in self.fed.values() for ref in s if self.prefix(ref) == "L"}
        for ref, nets in self.nets_of.items():
            if ref not in output_inductors and self._passes_supply(ref) and not any(is_ground_name(n) for n in nets):
                a, b = sorted(nets)
                links.setdefault(a, []).append((ref, b))
                links.setdefault(b, []).append((ref, a))

        def spread(level: int) -> None:
            front = [n for n, s in self.fed.items() if any(v[0] >= level for v in s.values())]
            seen = set(front)
            while front:
                reached: dict[str, list[tuple[str, str]]] = {}
                for net in front:
                    for ref, other in links.get(net, []):
                        if other not in seen and self._conducts(ref, net):
                            reached.setdefault(other, []).append((ref, net))
                for other, via in reached.items():
                    for ref, net in via:
                        self.fed[other][ref] = (_STRONG, f"series part from {_short(net)}")
                        self.through.setdefault(other, set()).add(ref)
                seen |= set(reached)
                front = list(reached)

        spread(_STRONG)
        spread(_POWER_IN)  # then from the power connectors, and last from any connector, to the nets still without one
        spread(_WEAK)

    def _conducts(self, ref: str, from_net: str) -> bool:
        """A diode passes a supply only from its anode (KiCad: pad 1 or K is the cathode)."""
        if self.prefix(ref) != "D":
            return True
        return not any(p.net == from_net and (_pin(p) or p.number.upper()) in ("K", "1")
                       for p in self.pads[ref])

    # ---- one rail -------------------------------------------------------------------------------------------------
    def ground_of(self, net: str) -> str | None:
        """The ground most parts of `net` also connect to."""
        count: dict[str, int] = {}
        for ref in self.on_net[net]:
            for n in self.nets_of[ref]:
                if is_ground_name(n):
                    count[n] = count.get(n, 0) + 1
        return max(count, key=lambda n: (count[n], len(self.on_net[n]), n)) if count else None

    def source_of(self, net: str) -> tuple[str | None, str]:
        ranked = self.fed.get(net, {})
        for level in (_STRONG, _POWER_IN, _WEAK):
            refs = sorted((r for r, v in ranked.items() if v[0] == level), key=_natural)
            if len(refs) == 1:
                return refs[0], ranked[refs[0]][1]
            if refs:
                return None, f"{len(refs)} parts could feed this net ({', '.join(refs)}): choose the one that does"
        return None, "no part on this net looks like a supply: choose the part the power comes from"

    def source_options(self, net: str, ref_net: str | None) -> list[SourceOption]:
        ranked = self.fed.get(net, {})
        refs = [r for r in self.on_net[net] if r in ranked or not self.is_passive(r) or self.prefix(r) == "TP"
                or self._passes_supply(r)]
        refs.sort(key=lambda r: (-ranked.get(r, (_NONE, ""))[0], self.prefix(r) == "TP", _natural(r)))
        drawn = self.drawn.get(net, {})
        return [SourceOption(r, self.value(r), ranked[r][1] if r in ranked else
                             f"input inductor of regulator {drawn[r]}: a load of this net" if r in drawn else
                             "test point" if self.prefix(r) == "TP" else "", ref_net in self.nets_of[r],
                             *self.return_of(r, net, ref_net)) for r in refs]

    def return_of(self, source: str, net: str, ref_net: str | None) -> tuple[str | None, str]:
        """(part, reason) of the return source for a `source` without a pad on `ref_net`: followed from `net` through
        the inductor and the series parts, back to the regulator or connector the supply comes from. Never a capacitor
        (no direct current) and never one of several candidates."""
        if ref_net is None or ref_net in self.nets_of[source]:
            return None, ""
        if source in self.drawn.get(net, {}):
            return None, f"{source} draws from this net and does not feed it: check the source"
        seen = {net}
        while True:
            others = self.nets_of[source] - {net}
            if len(others) != 1:
                return None, f"{source} has no pad on {_short(ref_net)}: choose the part that takes the return current"
            fed, net = source in self.fed.get(net, {}), next(iter(others))
            sw = self._switch_part(net)
            if net in seen or not (fed or sw is not None):
                return None, f"what feeds {source} is not known: choose the regulator that makes this supply"
            seen.add(net)
            part, why = (sw.ref, "") if sw is not None else self.source_of(net)
            if part is None:
                return None, f"on {_short(net)}, {why}"
            if ref_net in self.nets_of[part]:
                return part, ("the supply enters the board here" if self.is_connector(part) else
                              "regulator that makes this supply")
            if not self._passes_supply(part):
                return None, f"{part} makes this supply but has no pad on {_short(ref_net)}: choose where the current returns"
            source = part

    def return_options(self, net: str, ref_net: str | None, suggested: list[str]) -> list[ReturnOption]:
        """Every regulator and connector with a pad on `ref_net`, the `suggested` parts first."""
        if ref_net is None:
            return []
        refs = [r for r in self.on_net[ref_net] if r not in suggested and not self.is_passive(r) and (
            self.is_regulator(r) or self.is_connector(r) or r in self.fps and _REGULATOR.search(self.fps[r].value))]
        refs.sort(key=lambda r: (self.is_connector(r), _natural(r)))
        return [ReturnOption(r, self.value(r), "connector" if self.is_connector(r) else "regulator")
                for r in [*suggested, *refs]]

    def load_options(self, net: str, ref_net: str | None) -> list[LoadOption]:
        out = []
        for ref, ps in self.on_net[net].items():
            pins = [_pin(p) for p in ps]
            feeds = sorted(n for n in self.nets_of[ref] - {net} if ref in self.through.get(n, ()))
            feeding = self.fed.get(net, {}).get(ref, (_NONE, ""))[0] == _STRONG
            likely = True
            drawn = self.drawn.get(net, {})
            if ref in drawn:
                kind, reason = "link", f"input inductor of regulator {drawn[ref]}: enter that regulator's input current"
            elif feeds:
                kind, reason = "link", f"passes this supply on to {_short(feeds[0])}"
            elif self.is_passive(ref):
                continue
            elif self.is_connector(ref):
                if all(_shield(p) for p in ps):
                    continue
                kind, reason = "connector", "connector: may power another board or cable"
            elif self.prefix(ref) == "Q":
                kind, reason, likely = "other", "transistor: a load only if it switches this supply on", False
            else:
                named = [x for x in pins if x]
                if named and not any(_SUPPLY.search(x) and not _NOT_SUPPLY.search(x) for x in named):
                    names = ", ".join(sorted(set(named))[:3])
                    kind, reason, likely = "other", f"only signal pins here ({names})", False
                elif self.is_regulator(ref):
                    kind, reason = "regulator", "regulator or switch input: draws what its own output needs"
                else:
                    kind, reason = "chip", f"{len(ps)} supply pin{'' if len(ps) == 1 else 's'} here"
            if ref in drawn.values():
                through = next(x for x, r in drawn.items() if r == ref)
                reason, likely = f"its input current flows through {through}; only its own small supply current here", False
            if ref in self.senses.get(net, ()):
                kind, reason, likely = "other", "makes this supply and only senses it here", False
            elif feeding:
                kind, reason, likely = "other", "may feed this net instead of drawing from it", False
            out.append(LoadOption(ref, self.value(ref), kind, reason, len(ps), ref_net in self.nets_of[ref], likely))
        order = {"chip": 0, "connector": 1, "regulator": 2, "link": 3, "other": 4}
        out.sort(key=lambda o: (not o.likely, not o.on_ref_net, order[o.kind], -o.pads, _natural(o.ref)))
        return out


def suggest_rails(board: Board, overrides: dict[str, NetClass] | None = None,
                  netclasses: dict[str, str] | None = None) -> tuple[list[RailSuggestion], list[Skipped]]:
    """(rails, skipped): a suggestion for every net of class power that has a part to feed, most supply pads first, and
    the other power nets with why no rail is suggested. Grounds are return nets and are in neither list."""
    parts = _Parts(board, classify(board, overrides, netclasses))
    rails, skipped = [], []
    for net, c in parts.classes.items():
        if c.cls != "power" or is_ground_name(net) or net not in parts.on_net:
            continue
        ref_net = parts.ground_of(net)
        sources = parts.source_options(net, ref_net)
        if len(sources) < 2:
            skipped.append(Skipped(net, "fewer than two parts on it besides capacitors and pull-ups"))
            continue
        source, why = parts.source_of(net)
        loads = parts.load_options(net, ref_net)
        if not any(o.likely and o.ref != source for o in loads):
            skipped.append(Skipped(net, "no part on it looks like a load"))
            continue
        volts, volts_why = voltage_from_name(net)
        rails.append(RailSuggestion(net, ref_net, volts, volts_why, source, why,
                                    sources, loads,
                                    parts.return_options(net, ref_net, list(dict.fromkeys(
                                        o.return_ref for o in sources if o.return_ref)))))
    rails.sort(key=lambda r: (r.source is None, -sum(o.pads for o in r.loads if o.likely and o.ref != r.source), r.net))
    return rails, skipped
