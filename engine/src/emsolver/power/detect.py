"""Propose a power tree from the board: which part feeds which net, and what is still open.

It fills in the connections. A voltage comes from a net name only, a resistance from a shunt's printed value only, and an
efficiency never: those stay empty for the user. Every entry is unconfirmed until the user says so."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field, replace

from ..classify import classify
from ..model import Board
from ..project import RailSpec
from ..suggest import _FB_PIN, _IN_PIN, _OUT_PIN, _STRONG, _VOUT_PIN, _POWER_IN, _natural, _Parts, _pin, _short, \
    is_ground_name, voltage_from_name
from .tree import Converter, Link, PowerTree, Supply

_SWITCHED = re.compile(r"(?i)load[- ]?switch|power[- ]?switch|distribution switch|ideal diode|e-?fuse|hot[- ]?swap|"
                       r"power mux|\bmux\b|^TPS20\d\d|^TPS21\d\d|^TPS22\d|^LTC43\d\d|^LTC44\d\d|^AP22\d\d|^MP50\d\d")
_MILLIOHM = re.compile(r"(?i)(?:^|[_ ])(\d+(?:\.\d+)?)m(?:[RΩ]|OHMS?)?(?=$|[_ /])")
_R_NOTATION = re.compile(r"(?i)(?:^|[_ ])0?R(0\d+)(?=$|[_ /])")
_POINT = re.compile(r"(?i)(?:^|[_ ])(0\.0*[1-9]\d*)(?:[RΩ]|OHMS?)?(?=$|[_ /])")


@dataclass(frozen=True)
class SupplyOption:
    ref: str
    net: str
    voltage: float | None
    reaches: int  # nets a tree from here has


@dataclass(frozen=True)
class OpenPart:
    ref: str
    net: str
    reason: str
    label: str  # what `ignored` takes: "U17 (PS_3V3)", with the full net name where two nets share the short one


@dataclass(frozen=True)
class TreeProposal:
    tree: PowerTree | None  # None: no part looks like a supply
    supplies: list[SupplyOption]
    reasons: dict[str, str] = field(default_factory=dict)  # "U48|<out net>" (ref|net it feeds) -> why it is in the tree
    questions: list[str] = field(default_factory=list)  # what the board does not decide
    alternatives: list[str] = field(default_factory=list)  # other feeds of a net of the tree, left out


def shunt_ohms(value: str) -> float | None:
    """The resistance printed in a shunt's value (10m, R010, 0.005), None for anything else; a 0R part has none."""
    if m := _MILLIOHM.search(value):
        return float(m.group(1)) * 1e-3
    if m := _R_NOTATION.search(value):
        return float(f"0.{m.group(1)}")
    if m := _POINT.search(value):
        return float(m.group(1))
    return None


def _sense(p: _Parts, regulator: str, sw_net: str | None, net: str, out_ref: str) -> str:
    """The part whose pad on the output `net` the feedback is taken from: the first resistor of the divider, or the
    regulator's own pin; "" when that is the part that feeds the net, or the board does not show it."""
    pins = p.on_net[net].get(regulator, [])
    fb = p._pin_nets(regulator, _FB_PIN, sw_net) if sw_net else {x.net for x in p.pads[regulator] if _FB_PIN.match(_pin(x))}
    found: list[str] = [regulator] if net in fb else []
    front, seen = fb - {net}, set(fb)
    for _ in range(4):  # as _Parts._feedback_nets: up to a few resistors between the pin and the output
        steps = [(r, n) for f in front if not is_ground_name(f) for r in p.on_net.get(f, {}) if p.prefix(r) == "R"
                 and len(p.nets_of[r]) == 2 for n in p.nets_of[r] - {f}]
        found += [r for r, n in steps if n == net]
        front = {n for _, n in steps if p.classes[n].cls != "power"} - seen - {net}
        seen |= front
    if not fb and any(_VOUT_PIN.match(_pin(x)) for x in pins):
        found = [regulator]
    return found[0] if len(set(found)) == 1 and found[0] != out_ref else ""


def _edges(p: _Parts, ground: str, questions: list[str]) -> list[tuple[Converter | Link, str]]:
    """Every converter and series part that has a direction, with the reason."""
    out: list[tuple[Converter | Link, str]] = []

    def volts(net: str) -> float | None:
        v = voltage_from_name(net)[0]
        if v is None:  # the net behind its link usually has the name
            behind = {voltage_from_name(n)[0] for n in p._family(net)} - {None}
            v = behind.pop() if len(behind) == 1 else None
        return v

    def power_in(regulator: str, sw_net: str | None, not_on: set[str]) -> str | None:
        pins = p._pin_nets(regulator, _IN_PIN, sw_net) if sw_net else {
            x.net for x in p.pads[regulator] if x.net and _IN_PIN.match(_pin(x))}
        pins = {n for n in pins - not_on if not is_ground_name(n)}
        return max(pins, key=lambda n: (len([x for x in p.on_net[n][regulator]]), n)) if pins else None

    made: set[tuple[str, str]] = set()
    for net, parts in p.on_net.items():
        if is_ground_name(net):
            continue
        fed = p.fed.get(net, {})
        for ref, (sure, why) in fed.items():
            if sure != _STRONG or ref in p.through.get(net, ()):
                continue
            others = p.nets_of[ref] - {net}
            if p.prefix(ref) == "L":  # a buck's output inductor
                sw_net = next(iter(others))
                reg = p._switch_part(sw_net).ref
                src = power_in(reg, sw_net, {net})
                if src is None:
                    questions.append(f"{reg} makes {_short(net)}, but the net it draws from is not known")
                    continue
                both = re.search(r"(?i)buck[-/ ]*boost", p.fps[reg].description if reg in p.fps else "")
                c = Converter(reg, "buck-boost" if both else "buck", src, net, volts(net), out_ref=ref,
                              sense_ref=_sense(p, reg, sw_net, net, ref))
                out.append((c, why))
                made.add((reg, net))
            elif why.startswith(("output diode of regulator", "output transistor of regulator")):
                reg = why.split("regulator ")[1].split()[0].strip(",")
                if "inverting" in why:
                    questions.append(f"{reg} makes the negative supply {_short(net)}: negative outputs are not in the power "
                                     "tree yet, so its current is missing from the shared ground")
                    continue
                src = power_in(reg, None, {net})
                if src:
                    out.append((Converter(reg, "buck-boost" if "transistor" in why else "boost", src, net, volts(net),
                                          out_ref=ref, sense_ref=_sense(p, reg, None, net, ref)), why))
                    made.add((reg, net))
            elif why.startswith("output diode behind"):
                questions.append(f"{ref} feeds {_short(net)} from a transformer or a coupling capacitor: enter that "
                                 "converter yourself")
            elif p.is_regulator(ref) or any(_OUT_PIN.match(_pin(x)) for x in parts[ref]):
                src = power_in(ref, None, {net})
                if src is None or (ref, net) in made:
                    continue
                if any(is_ground_name(n) and n != ground for n in p.nets_of[ref]):
                    continue  # an isolated converter: its output is a supply of its own
                if ground not in p.nets_of[ref]:  # e.g. an ideal diode whose ground pin is filtered: only its path counts
                    out.append((Link(ref, src, net, None), why))
                    continue
                about = f"{p.value(ref)} {p.fps[ref].description if ref in p.fps else ''}"
                v_in, v_out = volts(src), volts(net)
                if _SWITCHED.search(p.value(ref)) or _SWITCHED.search(about) or (v_in is not None and v_in == v_out):
                    out.append((Link(ref, src, net, None), why + "; it passes its input on (a switch)"))
                else:
                    out.append((Converter(ref, "ldo", src, net, v_out, sense_ref=_sense(p, ref, None, net, ref)), why))
                made.add((ref, net))
        for ind, reg in p.drawn.get(net, {}).items():  # a boost: its output is behind a diode, or at its output pin
            sw_net = next(iter(p.nets_of[ind] - {net}))
            outs = [(d, n) for d in p.on_net[sw_net] if p.prefix(d) == "D" for n in p.nets_of[d] - {sw_net}
                    if not is_ground_name(n)]
            outs += [(reg, n) for n in sorted(p._pin_nets(reg, _VOUT_PIN, sw_net) - {net, sw_net})] if not outs else []
            if len(outs) != 1:
                questions.append(f"{reg} is a boost fed from {_short(net)}, but its output is not known")
                continue
            d, n = outs[0]
            out.append((Converter(reg, "boost", net, n, volts(n), in_ref=ind, out_ref="" if d == reg else d,
                                  sense_ref=_sense(p, reg, sw_net, n, d)), f"boost: {ind} draws from {_short(net)}"))
            made.add((reg, n))
        for ref in p.through.get(net, ()):
            src = next(iter(p.joined(ref) - {net}))
            diode = p.prefix(ref) == "D"
            r = shunt_ohms(p.value(ref)) if p.prefix(ref) == "R" else 0.0 if diode else None
            out.append((Link(ref, src, net, r, "diode" if diode else "link"), fed[ref][1]))
        for ref, (reg, why) in p.unclear.get(net, {}).items():
            questions.append(f"is {reg} a buck or a boost at {_short(net)}? ({why}): enter it yourself")
    return out


def _grow(supply: Supply, ground: str, edges: list[tuple[Converter | Link, str]]):
    """The tree from `supply` outwards: the first part to reach a net feeds it, the others are alternatives."""
    seen, front = {supply.net}, [supply.net]
    convs, links, reasons, others = [], [], {}, []
    while front:
        reached = []
        for net in front:
            for x, why in edges:
                a, b = (x.in_net, x.out_net) if isinstance(x, Converter) else (x.from_net, x.to_net)
                if a != net or b in seen:
                    continue
                seen.add(b)
                reached.append(b)
                (convs if isinstance(x, Converter) else links).append(x)
                reasons[f"{x.ref}|{b}"] = why
        front = reached
    used = set(reasons)
    for x, _ in edges:
        b = x.out_net if isinstance(x, Converter) else x.to_net
        if b in seen and f"{x.ref}|{b}" not in used:
            others.append(f"{x.ref} can also feed {_short(b)}")
    return PowerTree(supply, ground, convs, links), reasons, others


def _dead_ends(p: _Parts, tree: PowerTree) -> PowerTree:
    """The tree without the series parts that lead to nothing that draws current (a 0R link to a feedback divider)."""
    links = list(tree.links)
    while True:
        used = {c.in_net for c in tree.converters} | {k.from_net for k in links}
        keep = [k for k in links if k.to_net in used or any(o.likely for o in p.load_options(k.to_net, tree.ground))]
        if len(keep) == len(links):
            return replace(tree, links=links)
        links = keep


def detect_tree(board: Board, overrides: dict | None = None, netclasses: dict[str, str] | None = None,
                supply_ref: str = "", jumpers: dict[str, str] | None = None) -> TreeProposal:
    """The tree from the part most of the board hangs on, or from `supply_ref`."""
    p = _Parts(board, classify(board, overrides, netclasses), jumpers)
    grounds = [n for n in p.on_net if is_ground_name(n)]
    if not grounds:
        return TreeProposal(None, [], questions=["no ground net found by name"])
    ground = max(grounds, key=lambda n: (len(p.on_net[n]), n))
    questions: list[str] = []
    edges = _edges(p, ground, questions)
    fed = {x.out_net if isinstance(x, Converter) else x.to_net for x, _ in edges}
    roots = []
    for net, sources in p.fed.items():
        if p.classes[net].cls != "power":
            continue
        for ref, (sure, _) in sources.items():
            connector = p.is_connector(ref) and (sure >= _POWER_IN or net not in fed)
            isolated = sure == _STRONG and p.is_regulator(ref) and net not in fed
            if (connector or isolated) and ground in p.nets_of[ref]:
                roots.append(Supply(ref, net, voltage_from_name(net)[0]))
    grown = [(s, *_grow(s, ground, edges)) for s in roots]
    grown.sort(key=lambda g: (-len(g[1].nets()), p.fed[g[0].net][g[0].ref][0] < _POWER_IN, not p.is_connector(g[0].ref), _natural(g[0].ref)))
    options = [SupplyOption(s.ref, s.net, s.voltage, len(t.nets())) for s, t, _, _ in grown if len(t.nets()) > 1]
    if supply_ref:
        grown = [g for g in grown if g[0].ref == supply_ref]
    if not grown:
        return TreeProposal(None, options, questions=questions)
    _, tree, reasons, others = grown[0]
    return TreeProposal(_dead_ends(p, tree), options, reasons, questions, others)


def open_parts(board: Board, tree: PowerTree, rails: list[RailSpec], overrides: dict | None = None,
               netclasses: dict[str, str] | None = None, jumpers: dict[str, str] | None = None) -> list[OpenPart]:
    """What draws or returns current on the tree's ground and is neither in the tree nor ignored, so no rail of the tree can
    be signed off: every output of a converter, the likely loads of every power net (on the tree or not), and the loads of
    the project's rails that are not on the tree."""
    p = _Parts(board, classify(board, overrides, netclasses), jumpers)
    ground, on_tree = tree.ground, set(tree.nets())
    entered = {(tree.supply.net, tree.supply.ref)}
    for c in tree.converters:
        entered |= {(c.in_net, c.ref), (c.in_net, c.input_part), (c.out_net, c.ref), (c.out_net, c.output_part)}
    for k in tree.links:
        entered |= {(k.from_net, k.ref), (k.to_net, k.ref)}
    in_tree = {ref for _, ref in entered}
    sinks = {(r.net, ref) for r in rails if r.net in on_tree for ref, _ in r.sinks}
    names = Counter(_short(n) for n in p.on_net)
    skip, out = set(tree.ignored), {}

    def add(ref: str, net: str, reason: str) -> None:
        label = f"{ref} ({_short(net) if names[_short(net)] == 1 else net})"
        if ref not in skip and label not in skip:
            out.setdefault((ref, net), OpenPart(ref, net, reason, label))

    outputs: dict[str, set[str]] = {}
    for x, _ in _edges(p, ground, []):
        outputs.setdefault(x.ref, set()).add(x.out_net if isinstance(x, Converter) else x.to_net)
    converters = set()  # listed as a converter (ignored or not): not listed as a load of its input as well
    for ref in sorted(p.on_net.get(ground, {}), key=_natural):
        if not p.is_regulator(ref) or any((n, ref) in sinks for n in p.nets_of[ref]):
            continue
        open_out = sorted(n for n in outputs.get(ref, ()) if (n, ref) not in entered)
        if open_out:
            for net in open_out:
                add(ref, net, "an output of this converter that is not in the tree" if ref in in_tree
                    else "a converter or power switch on this ground")
        elif ref not in in_tree:
            add(ref, next((n for n in tree.nets() if ref in p.on_net.get(n, ())), ground),
                "a converter or power switch on this ground")
        else:
            continue
        converters.add(ref)
    power = [n for n in p.on_net if n not in on_tree and p.classes[n].cls == "power" and not is_ground_name(n)]
    for net in [n for n in tree.nets() if n in p.on_net] + sorted(power, key=_natural):
        for o in p.load_options(net, ground):
            if o.likely and o.on_ref_net and o.kind in ("chip", "connector", "regulator") and o.ref not in converters \
                    and (net, o.ref) not in entered and (net, o.ref) not in sinks:
                add(o.ref, net, f"looks like a load: {o.reason}" if net in on_tree
                    else f"looks like a load, on a net that is not in the tree: {o.reason}")
    for r in rails:
        if r.net not in on_tree and r.ref_net == ground:
            for ref, amps in r.sinks:
                if amps > 0:
                    add(ref, r.net, "a load of a rail that is not in the tree")
    return list(out.values())
