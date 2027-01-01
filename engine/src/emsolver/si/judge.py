"""The sign-off rules of the signal integrity checks, and their findings.

Each target member (a net or a pair) and each matching group is one check. It passes or fails on the calculated values
alone. Whatever keeps the calculation from being trusted (an unconfirmed entry, a live board, an assumed stackup, a mesh that
has not settled, a broken plane, a pin that was not reached) holds the check: it is not signed off, passed or not.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..findings import MM, Finding, _finish, _make
from ..model import Board, Pt
from ..notes import UNVALIDATED, severity_of
from .cuts import is_ground
from .run import FOLD_MIN_M, Break, Piece, Signal, SiResult, middle, stretches
from .spec import Accepted, Group, Target

STUB_MIN_M = 1.5e-3  # a shorter branch resonates above about 25 GHz; every one is listed with its path
ACCEPT_M = 0.5e-3  # an accepted break covers one whose middle is this near and that is not longer than it was,
ACCEPT_GROWTH, ACCEPT_GROWTH_M = 1.1, 0.1e-3  # but for this
OVER_MIN_M = 1e-3  # a shorter run over another signal is a crossing at a flat angle
EPS = 1e-9
PS = 1e12


@dataclass(frozen=True)
class Stretch:
    """A run of a trace outside its impedance limits."""
    net: str
    layer: str
    at: Pt
    length: float
    z: float  # ohm, the value farthest from the target
    rho: float  # the largest reflection it can cause; 0 without a rise time
    wider: bool = False  # the net's own pour, teardrop or second track widens the trace there


@dataclass
class Check:
    kind: str  # "impedance" | "match"
    label: str  # the target's or the group's
    nets: tuple[str, ...]
    passed: bool | None  # None: nothing could be compared
    held: list[str] = field(default_factory=list)  # why it cannot be signed off
    warnings: list[str] = field(default_factory=list)
    # impedance
    z_min: float | None = None
    z_max: float | None = None
    z_mean: float | None = None  # by length
    out: list[Stretch] = field(default_factory=list)
    rho: float | None = None  # the reflections of the short stretches together, with a rise time
    rho_limit: float | None = None
    skew: float | None = None  # s, between the halves of a pair
    skew_passed: bool | None = None
    delay: float | None = None  # s, pin to pin; of a pair the mean
    length: float | None = None  # m
    # match
    unit: str = ""  # "ps" | "mm"
    rows: list[Row] = field(default_factory=list)
    spread: float | None = None  # s or m, the largest difference the limit applies to

    @property
    def status(self) -> str:
        """"fail" | "held" | "warn" | "pass"."""
        if self.passed is False:
            return "fail"
        if self.held or self.passed is None:
            return "held"
        return "warn" if self.warnings else "pass"


@dataclass(frozen=True)
class Row:
    """One signal of a matching group."""
    nets: tuple[str, ...]
    start: str
    end: str
    delay: float | None
    length: float | None
    off: float | None = None  # s or m, from the reference, or from the middle of the group


@dataclass
class Verdict:
    checks: list[Check]
    findings: list[Finding]
    accepted: list[tuple[Break, str]]  # breaks the user accepted, with the reason
    unused: list[Accepted]  # accepted places without a break any more

    @property
    def signed(self) -> bool:
        return bool(self.checks) and all(c.status in ("pass", "warn") for c in self.checks)


def reflection(z: float, z0: float, delay: float, rise: float) -> float:
    """The largest reflection of a stretch of impedance z in a line of z0: at most that of an endless one."""
    return min(delay / (2 * rise) * abs(z / z0 - z0 / z), abs(z - z0) / (z + z0))


def judge(board: Board, res: SiResult) -> Verdict:
    spec, items = res.spec, []
    held = _held_for_all(board, res)
    named = {n for t in spec.targets for m in t.members() for n in m}
    accepted, open_, used = [], {}, set()
    for s in res.signals:
        for b in s.breaks:  # each accepted place covers one
            a = next((a for a in spec.accepted if a not in used and a.net == b.net and a.layer == b.layer
                      and math.dist((a.x_mm / MM, a.y_mm / MM), b.at) <= ACCEPT_M
                      and b.length <= a.length_mm / MM * ACCEPT_GROWTH + ACCEPT_GROWTH_M), None)
            if a:
                accepted.append((b, a.reason))
                used.add(a)
            else:
                open_.setdefault(id(s), []).append(b)
    checks = [_impedance(res, t, m, held, open_, named, items) for t in spec.targets for m in t.members()]
    checks += [_match(res, g, held, open_, items) for g in spec.groups]
    for s in res.signals:
        _signal_findings(res, s, open_.get(id(s), []), items)
    return Verdict(checks, _finish(items), accepted, [a for a in spec.accepted if a not in used])


def _held_for_all(board: Board, res: SiResult) -> list[str]:
    out = []
    if res.live:
        out.append("the board was read from a running KiCad: save it and run the file")
    if board.stackup.assumed:
        out.append("the board file has no stackup: its thicknesses and dielectrics are assumed")
    out += [str(w) for w in res.warnings if severity_of(w) == UNVALIDATED]
    return out


def _held(res: SiResult, signals: list[Signal], open_: dict, confirmed: bool, what: str) -> list[str]:
    out = [] if confirmed else [f"{what} is not confirmed"]
    n = sum(len(open_.get(id(s), [])) for s in signals)
    if n:
        out.append(f"the reference plane is broken in {n} place{'s' * (n > 1)}")
    rough = {p.section for s in signals for p in s.pieces if p.section >= 0 and not res.solved[p.section].converged}
    if rough:
        out.append(f"the mesh has not settled on {len(rough)} cross-section{'s' * (len(rough) > 1)}")
    for what_, some in (("the two halves of the pair run over each other", lambda o: o.mate),
                        ("other signals run between the trace and its plane", lambda o: o.nearer and not o.mate)):
        length = sum(sum(p.length for p in r) for s in signals for r in _overlaps(s, some))
        if length:
            out.append(f"{what_} for {length * MM:.1f} mm, which is not calculated")
    return out


def _overlaps(s: Signal, some=lambda o: True) -> list[list[Piece]]:
    """The runs over or under other signals, but for crossings."""
    runs = stretches([p for p in s.pieces if p.over and not p.in_pad and some(p.over)])
    return [r for r in runs if sum(p.length for p in r) > OVER_MIN_M]


def _signals(res: SiResult, nets) -> list[Signal]:
    return list({id(s): s for n in nets for s in [res.signal(n)] if s is not None}.values())


def _names(nets) -> str:
    return " / ".join(nets)


def _mm(p: Pt) -> tuple[float, float]:
    return p[0] * MM, p[1] * MM


def _at(p: Pt) -> str:
    return f"({p[0] * MM:.2f}, {p[1] * MM:.2f}) mm"


def _impedance(res: SiResult, t: Target, m: tuple[str, ...], held, open_, named, items) -> Check:
    signals = _signals(res, m)
    diff = t.kind == "diff"
    c = Check("impedance", t.label, m, None, [*held, *_held(res, signals, open_, t.confirmed, f"the target {t.label}")])
    lo, hi = t.ohm * (1 - t.tol_pct / 100), t.ohm * (1 + t.tol_pct / 100)
    unit = "Ω differential" if diff else "Ω"
    tol = t.tol_pct / 100
    c.rho_limit = tol / (2 + tol) if t.rise_ps else None
    worst_rho, pieces = 0.0, []
    for n, s in zip(m, (res.signal(n) for n in m)):
        for pad, why in s.unreached:
            if why not in c.held:
                c.held.append(f"pin {pad} {why}, so not all of the signal is calculated")
        # the net, and those behind its series parts that have no target of their own
        nets = {n, *(x for x in s.nets if x not in named)}
        own = [p for p in s.pieces if p.net in nets and not p.in_pad]
        if not own:
            c.held.append(f"{n} has no track to calculate")
        own = [p for p in own if not p.broken and p.section >= 0]
        pieces += own
        z = (lambda p: p.z_diff) if diff else (lambda p: p.z_single)
        rho = 0.0
        for run in stretches([p for p in own if not lo * (1 - EPS) <= z(p) <= hi * (1 + EPS)]):
            far = max(run, key=lambda p: abs(math.log(z(p) / t.ohm)))
            r = reflection(z(far), t.ohm, sum(p.delay for p in run), t.rise_ps / PS) if t.rise_ps else 0.0
            rho += r
            c.out.append(Stretch(run[0].net, run[0].layer, middle(run), sum(p.length for p in run), z(far), r, far.wider))
        worst_rho = max(worst_rho, rho)
    if pieces:
        zs = [z(p) for p in pieces]
        total = sum(p.length for p in pieces)
        c.z_min, c.z_max, c.z_mean = min(zs), max(zs), sum(v * p.length for v, p in zip(zs, pieces)) / total
        c.rho = worst_rho if t.rise_ps else None
        excused = bool(t.rise_ps) and worst_rho <= c.rho_limit * (1 + EPS)
        c.passed = not c.out or excused
        c.out.sort(key=lambda s: -s.length)
        limits = f"{lo:.4g} to {hi:.4g} {unit}"
        if c.out:
            _outside(t, m, c, unit, limits, items, excused)
        _fab(res, t, m, c, pieces, z, lo, hi, limits, items)
    if diff:
        _skew(res, t, m, c, items)
    elif signals and signals[0].travels:
        c.delay, c.length = signals[0].travels[0].delay, signals[0].travels[0].path.length
    return c


def _outside(t: Target, m, c: Check, unit, limits, items, excused: bool) -> None:
    far = max(c.out, key=lambda s: abs(math.log(s.z / t.ohm)))
    n, length = len(c.out), sum(s.length for s in c.out)
    where = f"{n} stretch{'es' * (n > 1)}, {length * MM:.2f} mm together"
    if excused:
        items.append(_make(
            "SI-IMPEDANCE", "info", f"{_names(m)} leaves its impedance limits only in short stretches",
            f"{where} reach {far.z:.1f} {unit} (limits {limits}). With a rise time of {t.rise_ps:g} ps their reflections add up "
            f"to {c.rho * 100:.2f} %, and the tolerance itself allows {c.rho_limit * 100:.2f} %.",
            "Nothing to do. Check that the rise time is the fastest the driver can have, not the typical one.",
            f"{far.z:.1f} Ω", limits, net=m[0], layer=far.layer, at_mm=_mm(far.at)))
        return
    high = far.z > t.ohm
    low_c = "less capacitance to the plane: the trace is too narrow or too far from it" if high else \
        "more capacitance to the plane: " + (
        "a teardrop, a pour or a second track of the net itself widens the trace here" if far.wider else
        "the trace is too wide or too near it, or a pour beside it adds to it")
    fix = "Widen the trace" if high else "Narrow the trace"
    if t.kind == "diff":
        fix += " or " + ("bring the two halves closer together" if high else "move the two halves apart")
    if t.rise_ps:
        end = f" Their reflections add up to {c.rho * 100:.2f} % at a rise time of {t.rise_ps:g} ps, above {c.rho_limit * 100:.2f} %."
        tail = "."
    else:
        end = ""
        tail = ". If only short stretches are outside, enter the signal's rise time: it tells whether they matter."
    items.append(_make(
        "SI-IMPEDANCE", "fail", f"Impedance of {_names(m)} is outside its limits",
        f"{where} reach {far.z:.1f} {unit}; {t.label} allows {limits}. A value this {'high' if high else 'low'} means "
        f"{low_c}. Each step in impedance reflects part of the signal.{end}",
        f"{fix} on {far.layer}, near {_at(far.at)}, or change the stackup with your fab{tail}",
        f"{far.z:.1f} Ω", limits, net=m[0], layer=far.layer, at_mm=_mm(far.at)))


def _fab(res: SiResult, t: Target, m, c: Check, pieces: list[Piece], z, lo, hi, limits, items) -> None:
    """Inside the limits as drawn, but not across what a fab may deliver."""
    risky = []
    for p in pieces:
        s = res.spread.get((p.net, p.layer), 0.0)
        v = z(p)
        if lo <= v <= hi and (v * (1 + s) > hi or v * (1 - s) < lo):
            risky.append((max(v * (1 + s) / hi, lo / (v * (1 - s))), s, p))
    if not risky:
        return
    _, s, p = max(risky, key=lambda r: r[0])
    c.warnings.append("fab variation can push it outside")
    items.append(_make(
        "SI-FAB", "warn", f"{_names(m)} passes only as drawn",
        f"On {p.layer} it is {z(p):.1f} Ω, inside {limits}. With the dielectric thickness and the trace width 10 % off and the "
        f"dielectric constant 5 % off, it can be {z(p) * (1 - s):.1f} to {z(p) * (1 + s):.1f} Ω.",
        "Order the board with impedance control on this layer: the fab then adjusts the width and tests a coupon. Or bring the "
        "width closer to the target.",
        f"±{s * 100:.1f} %", limits, net=m[0], layer=p.layer, at_mm=_mm(p.a)))


def _skew(res: SiResult, t: Target, m, c: Check, items) -> None:
    a, b = ({x.path.end.ref: x for x in res.signal(n).travels if x.path.start is not None} for n in m)
    same = [(a[r], b[r]) for r in a if r in b and a[r].path.start.ref == b[r].path.start.ref]
    if not same:
        c.held.append("the two halves do not join the same two parts")
        return
    x, y = max(same, key=lambda q: abs(q[0].delay - q[1].delay))
    c.skew = abs(x.delay - y.delay)
    x0, y0 = max(same, key=lambda q: q[0].path.length)
    c.delay, c.length = (x0.delay + y0.delay) / 2, (x0.path.length + y0.path.length) / 2
    if t.skew_ps is None:
        return
    c.skew_passed = c.skew * PS <= t.skew_ps * (1 + EPS)
    if c.skew_passed:
        return
    c.passed = False
    late, early = (m[0], m[1]) if x.delay > y.delay else (m[1], m[0])
    items.append(_make(
        "SI-SKEW", "fail", f"The halves of {_names(m)} arrive apart",
        f"From {x.path.start.ref} to {x.path.end.ref}, {late} takes {c.skew * PS:.2f} ps longer than {early}; {t.label} allows "
        f"{t.skew_ps:g} ps. The difference turns part of the signal into common mode, which radiates and closes the eye.",
        f"Lengthen {early} by about {_length_for(res, x, c.skew) * MM:.2f} mm, close to where the difference arises.",
        f"{c.skew * PS:.2f} ps", f"{t.skew_ps:g} ps", net=early))


def _length_for(res: SiResult, travel, delay: float) -> float:
    layer = max(travel.by_layer, key=travel.by_layer.get, default=None)
    return delay / res.layer_delay[layer] if layer in res.layer_delay else delay * 1.5e8


def _match(res: SiResult, g: Group, held, open_, items) -> Check:
    nets = tuple(n for m in g.members() for n in m)
    c = Check("match", g.name, nets, None, [*held, *_held(res, _signals(res, nets), open_, g.confirmed, f"the group {g.name}")],
              unit=g.unit)
    ps = g.unit == "ps"
    rows, values = [], []
    for m in g.members():
        ts = [res.signal(n).travel(g.start, g.end) for n in m]
        if any(t is None for t in ts):
            lost = next(n for n, t in zip(m, ts) if t is None)
            ends = f" from {g.start or 'its start'} to {g.end or 'its end'}" if g.start or g.end else ""
            c.held.append(f"{lost} has no path of tracks{ends}")
            rows.append(Row(m, g.start, g.end, None, None))
            values.append(None)
            continue
        lost = [f"{p} {why}" for n in m for p, why in res.signal(n).unreached]
        if lost and not (g.start and g.end):
            c.held.append(f"pin {lost[0]}, so {_names(m)} may not be compared as far as its receiver: enter the start and the end")
        if len({(t.path.start.ref, t.path.end.ref) for t in ts}) > 1:
            c.held.append(f"the halves of {_names(m)} do not join the same two parts")
        delay = sum(t.delay for t in ts) / len(ts)
        length = sum(t.path.length + t.die_length for t in ts) / len(ts)
        rows.append(Row(m, ts[0].path.start.ref, ts[0].path.end.ref, delay, length))
        values.append(delay if ps else length)
    known = [v for v in values if v is not None]
    if len(known) > 1:
        ref = next((v for m, v in zip(g.members(), values) if g.reference in m), None) if g.reference else None
        if g.reference and ref is None:
            c.held.append(f"the reference {g.reference} has no value")
        base = ref if ref is not None else (max(known) + min(known)) / 2
        c.rows = [Row(r.nets, r.start, r.end, r.delay, r.length, None if v is None else v - base) for r, v in zip(rows, values)]
        c.spread = max(abs(v - ref) for v in known) if ref is not None else max(known) - min(known)
        k = PS if ps else MM
        c.passed = c.spread * k <= g.limit * (1 + EPS)
        if not c.passed:
            _mismatch(res, g, c, k, values, items)
    else:
        c.rows = rows
    if len({(r.start, r.end) for r in c.rows if r.delay is not None}) > 1 and not (g.start and g.end):
        c.warnings.append("its signals run between different parts: enter the start and the end")
    return c


def _mismatch(res: SiResult, g: Group, c: Check, k: float, values, items) -> None:
    known = [(v, m) for v, m in zip(values, g.members()) if v is not None]
    (short, s), (long_, l) = min(known, key=lambda x: x[0]), max(known, key=lambda x: x[0])
    why = f"{_names(s)} is the shortest with {short * k:.2f} {g.unit} and {_names(l)} the longest with {long_ * k:.2f} {g.unit}"
    if g.reference:
        base = next(v for v, m in known if g.reference in m)
        why += f"; the reference {g.reference} has {base * k:.2f} {g.unit}"
        need = max(base * k - short * k - g.limit, 0)
    else:
        need = (long_ - short) * k - g.limit
    travel = res.signal(s[0]).travel(g.start, g.end)
    mm = need if g.unit == "mm" else _length_for(res, travel, need / PS) * MM
    fix = f"Lengthen {_names(s)} by at least {mm:.2f} mm" if need > 0 else f"Shorten {_names(l)}, or lengthen the reference"
    items.append(_make(
        "SI-MATCH", "fail", f"{c.label} is not matched", f"{why}. The limit is {g.limit:g} {g.unit}: signals sampled together must "
        "arrive together, or the receiver's setup and hold times shrink by the difference.",
        fix + ". The table shows every signal.", f"{c.spread * k:.2f} {g.unit}", f"{g.limit:g} {g.unit}", net=s[0]))


def _signal_findings(res: SiResult, s: Signal, open_: list[Break], items) -> None:
    name = s.nets[0]
    for b in open_:
        items.append(_make(
            "SI-PLANE", "warn", f"No reference plane under {b.net}",
            f"For {b.length * MM:.2f} mm at {_at(b.at)} on {b.layer} the plane that {b.net} runs along is missing. The return "
            "current flows straight under the trace, and here it must go around: that adds loop inductance, reflections, "
            "crosstalk and radiation. Nothing on this signal is signed off while the plane is open.",
            "Close the gap in the plane, or move the trace over whole copper. If the detour is harmless, accept it with a reason.",
            f"{b.length * MM:.2f} mm", "0 mm", net=b.net, layer=b.layer, at_mm=_mm(b.at)))
    along = [c for c in s.changes if c.length]
    if along:
        c = max(along, key=lambda q: q.length)
        items.append(_make(
            "SI-PLANE-CHANGE", "warn", f"{c.net} loses its nearest plane on the way",
            f"In {len(along)} place{'s' * (len(along) > 1)}, {sum(q.length for q in along) * MM:.2f} mm together. The longest is at "
            f"{_at(c.at)}: {c.why}, and only the {c.after.net} plane on {c.after.layer} carries the return current on. The part of "
            "the current that ran on the missing plane has to change planes there.",
            "Close the gap in the nearest plane, or place vias that join the two planes at both ends of the gap."
            if c.before.net == c.after.net else "Close the gap in the nearest plane, or route the trace beside it.",
            f"{sum(q.length for q in along) * MM:.2f} mm", "", net=c.net, layer=c.before.layer, at_mm=_mm(c.at)))
    for c in s.changes:
        if c.length:
            continue
        items.append(_make(
            "SI-PLANE-CHANGE", "warn", f"{c.net} changes its reference plane at a via",
            f"At {_at(c.at)} the signal goes from the {c.before.net} plane on {c.before.layer} to the {c.after.net} plane on "
            f"{c.after.layer}, and {c.why}.",
            "Place a via that joins the two planes next to the signal's via." if c.before.net == c.after.net else
            f"Refer both layers to the same net, or place a capacitor from {c.before.net} to {c.after.net} next to the via.",
            "", "", net=c.net, layer=c.after.layer, at_mm=_mm(c.at)))
    if s.unreached:
        items.append(_make(
            "SI-OPEN", "warn", f"{name} is not calculated to every pin",
            "; ".join(f"pin {p} {w}" for p, w in s.unreached) + ". CopperEM follows tracks, arcs and vias, not copper pours.",
            "Route these pins with tracks, or check them by hand.", str(len(s.unreached)), "0", net=name))
    near = [p for p in s.pieces if p.beside]
    if near:
        p = min(near, key=lambda q: q.beside[1])
        items.append(_make(
            "SI-NEIGHBOUR", "warn", f"Other signals run close to {name}",
            f"For {sum(q.length for q in near) * MM:.1f} mm another signal is nearer than one trace width, the nearest being "
            f"{p.beside[0]} at {p.beside[1] * MM:.3f} mm. It is not in the calculation: it lowers the real impedance by about 1 "
            "to 4 %, and the two couple.",
            "Keep at least two trace widths between them where there is room.", f"{p.beside[1] * MM:.3f} mm",
            f"{p.width * MM:.3f} mm", net=p.net, layer=p.layer, at_mm=_mm(p.a)))
    over = [p for r in _overlaps(s) for p in r]
    if over:
        p = next((q for q in over if q.over.nearer), over[0])
        items.append(_make(
            "SI-OVERLAP", "warn", f"{name} runs over or under another signal",
            f"For {sum(q.length for q in over) * MM:.1f} mm copper of {', '.join(sorted({q.over.net for q in over}))} lies over or "
            f"under it, or close beside that, with no plane between them, on {p.over.layer} at the place shown. It is not in the calculation. "
            + ("It is nearer than the reference plane, so the field ends on it and the calculated impedance does not hold."
               if any(q.over.nearer for q in over) else "The two couple, and the real impedance is lower."),
            "Move one of them aside, cross at a right angle, or put a plane between the two layers.",
            f"{sum(q.length for q in over) * MM:.1f} mm", "", net=p.net, layer=p.layer, at_mm=_mm(p.a)))
    folded = [r for r in stretches([p for p in s.pieces if p.folded and not p.in_pad]) if sum(p.length for p in r) > FOLD_MIN_M]
    if folded:
        length = sum(p.length for r in folded for p in r)
        items.append(_make(
            "SI-FOLD", "warn", f"{name} is folded tightly",
            f"{length * MM:.1f} mm of it run beside itself within three plane distances. The folds couple, so the signal arrives "
            "earlier than its length says.",
            "Space the folds of the tuning pattern wider, at least four times the distance to the plane.",
            f"{length * MM:.1f} mm", "", net=name, layer=folded[0][0].layer, at_mm=_mm(folded[0][0].a)))
    power = sorted({min(p.refs, key=lambda r: r.distance).net for p in s.pieces if p.refs and not p.in_pad}
                   - {r for r in res.refs if is_ground(r)})
    if power:
        items.append(_make(
            "SI-POWER-REF", "info", f"{name} refers to a supply plane",
            f"Its nearest plane is {', '.join(power)}. That works as long as decoupling capacitors join it to ground near both "
            "ends of the signal: the return current passes through them.",
            f"Check that {power[0]} has capacitors to ground near the driver and the receiver.", "", "", net=name))
    stubs = [x for t in s.travels[:1] for x in t.path.stubs if x.length >= STUB_MIN_M]
    if stubs:
        x = max(stubs, key=lambda q: q.length)
        items.append(_make(
            "SI-STUB", "info", f"{name} has {len(stubs)} branch{'es' * (len(stubs) > 1)} off its path",
            f"The longest is {x.length * MM:.2f} mm of {x.kind}. A branch is not added to the delay. It reflects, which matters "
            "once its delay is more than about a tenth of the rise time.",
            "Route through the pins one after the other, or use a shorter via.", f"{x.length * MM:.2f} mm", "",
            net=name, at_mm=_mm(x.at)))
