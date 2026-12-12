"""Findings: what is wrong with a solved rail, why it matters and what to change.

Generated once, here, from the solver results; the RPC returns them with the results and the
desktop app and the sign-off report only display them. `why` explains the mechanism, `fix`
names concrete places and parts taken from the result.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, replace

import numpy as np

from .constants import PLATING_DEFAULT_M
from .dc.run import DcResult
from .model import Board
from .pdn.elements import Decap
from .pdn.cavity import z_cavity
from .pdn.run import PdnResult, _z_total
from .pipeline import DEFAULT_VRM
from .project import RailSpec

MM = 1e3
MIL = 25.4e-6  # m
VIA_DT_C = 10.0
F_BULK_MAX = 1e6  # below: bulk capacitance and the VRM loop set |Z|
F_MID_MAX = 50e6  # above: mounting inductance and plane spreading set |Z|
_SEV = ["fail", "warn", "info"]
_PREFIX = {"DC-DROP": "IR", "DC-BAND": "IR", "VIA-CURRENT": "VIA", "PDN-TARGET": "PDN", "PDN-FMAX": "PDN",
           "PDN-CAVITY": "PDN", "MODEL-UNCONFIRMED": "MODEL"}
_PREFIXES = [(1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"), (1e-6, "µ"), (1e-9, "n"), (1e-12, "p")]


@dataclass(frozen=True)
class Finding:
    id: str  # "IR-001", "PDN-001", ...: rule prefix + running number per result
    severity: str  # "fail" | "warn" | "info"
    rule: str  # "DC-DROP" | "DC-BAND" | "VIA-CURRENT" | "PDN-TARGET" | "PDN-FMAX" | "PDN-CAVITY" | "MODEL-UNCONFIRMED"
    title: str
    why: str
    fix: str
    net: str | None
    layer: str | None
    at_mm: tuple[float, float] | None
    f_hz: float | None
    value: str  # formatted, e.g. "35.5 mV"
    limit: str  # formatted, e.g. "25.5 mV"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["at_mm"] = [round(c, 4) for c in self.at_mm] if self.at_mm else None
        return d


def eng(x: float, unit: str) -> str:
    """Engineering notation with 3 significant digits: 0.0355 V -> "35.5 mV", 8.5e-3 ohm -> "8.50 mΩ"."""
    if x == 0 or not math.isfinite(x):
        return f"{x:g} {unit}"
    for k, (scale, prefix) in enumerate(_PREFIXES):
        if abs(x) >= scale or k == len(_PREFIXES) - 1:
            v = float(f"{x / scale:.3g}")  # rounding may carry into the next prefix (999.6 k -> 1.00 M)
            if abs(v) >= 1000 and k > 0:
                scale, prefix = _PREFIXES[k - 1]
                v = float(f"{x / scale:.3g}")
            digits = 2 - math.floor(math.log10(abs(v)))
            return f"{v:.{max(digits, 0)}f} {prefix}{unit}"
    raise AssertionError("unreachable")


def via_current_limit(drill_m: float, plating_m: float = PLATING_DEFAULT_M, dt_c: float = VIA_DT_C) -> float:
    """IPC-2221 external-conductor current for a barrel: I = 0.048 dT^0.44 A^0.725, with A the barrel
    annulus pi * drill * plating in mil^2 (0.3 mm drill, 25 um plating, 10 K: 1.79 A)."""
    area_mil2 = math.pi * drill_m * plating_m / (MIL * MIL)
    return 0.048 * dt_c ** 0.44 * area_mil2 ** 0.725


def segment_limits_a(board: Board, names: list[str]) -> list[float]:
    """via_current_limit of the barrel each ViaSegment name ("via <k>", "pad <ref>.<number>") refers to.
    Plating is the engine default (the board model carries none)."""
    pads = {f"pad {p.ref}.{p.number}": p.drill for p in board.pads if p.drill > 0}
    out = []
    for n in names:
        if n.startswith("via "):
            drill = board.vias[int(n[4:])].drill
        else:
            drill = pads[n]
        out.append(via_current_limit(drill))
    return out


def _finish(items: list[tuple[str, Finding]]) -> list[Finding]:
    """Sort fail -> warn -> info (stable) and number each rule prefix from 001 in that order."""
    items = sorted(items, key=lambda it: _SEV.index(it[1].severity))
    count: dict[str, int] = {}
    out = []
    for prefix, f in items:
        count[prefix] = count.get(prefix, 0) + 1
        out.append(replace(f, id=f"{prefix}-{count[prefix]:03d}"))
    return out


def _make(rule: str, severity: str, title: str, why: str, fix: str, value: str, limit: str, *, net: str | None = None,
          layer: str | None = None, at_mm: tuple[float, float] | None = None,
          f_hz: float | None = None) -> tuple[str, Finding]:
    return _PREFIX[rule], Finding("", severity, rule, title, why, fix, net, layer, at_mm, f_hz, value, limit)


# ---- DC --------------------------------------------------------------------------------------
def _hotspot(r: DcResult) -> tuple[str, float, float, float] | None:
    """(layer, x_mm, y_mm, |J| in A/mm) of the highest current density on the net."""
    s = r.solution
    best = None
    for g, j in zip(s.grids, s.j):
        a = np.abs(np.where(np.isfinite(j), j, 0.0))
        if a.size == 0:
            continue
        k = int(np.argmax(a))
        jj, ii = divmod(k, a.shape[1])
        if best is None or a[jj, ii] > best[0]:
            best = (float(a[jj, ii]), g.layer, (g.x0 + (ii + 0.5) * g.h) * MM, (g.y0 + (jj + 0.5) * g.h) * MM)
    return None if best is None or best[0] <= 0 else (best[1], best[2], best[3], best[0] * 1e-3)


def _pt(x: float, y: float) -> str:
    return f"({x:.1f}, {y:.1f}) mm"


def dc_findings(board: Board, spec: RailSpec, r: DcResult) -> list[Finding]:
    s = r.solution
    items: list[tuple[str, Finding]] = []
    budget = r.budget_v
    if budget is not None and s.load_drops:
        ref = max(s.load_drops, key=s.load_drops.get)
        worst = s.load_drops[ref]
        hot = _hotspot(r)
        conn = [v for v in s.vias if v.connected]
        top = max(conn, key=lambda v: abs(v.current)) if conn else None
        limits = dict(zip([v.name for v in conn], segment_limits_a(board, [v.name for v in conn])))
        pads = {f"{p.ref}.{p.number}": p for p in board.pads}
        keys = [k for k in s.pad_drops if k.rsplit(".", 1)[0] == ref and k in pads]
        pad = pads[max(keys, key=s.pad_drops.get)] if keys else None
        at = (pad.center[0] * MM, pad.center[1] * MM) if pad else None
        if worst > budget:
            amps = dict(spec.sinks).get(ref)
            pct, bpct = worst / spec.voltage * 100, budget / spec.voltage * 100
            why = (f"{ref} draws {amps:g} A, and the copper between {spec.source_ref} and its pads drops {eng(worst, 'V')} "
                   if amps is not None else
                   f"The copper between {spec.source_ref} and {ref} drops {eng(worst, 'V')} ")
            why += (f"({pct:.2f} % of {spec.voltage:g} V) against a budget of {eng(budget, 'V')} ({bpct:.2f} %); "
                    "the excess eats into the load's supply tolerance.")
            parts = []
            if hot:
                parts.append(f"Current crowds on {hot[0]} near {_pt(hot[1], hot[2])} ({hot[3]:.2f} A/mm): widen or "
                             "add copper there (a pour, or a wider neck)")
            if top:
                parts.append(f"{top.name} ({top.from_layer} to {top.to_layer}, {top.current:+.2f} A at "
                             f"{_pt(top.x * MM, top.y * MM)}) carries the most: add vias in parallel next to it")
            fix = "; ".join(parts) + "." if parts else f"Widen the copper between {spec.source_ref} and {ref}."
            items.append(_make("DC-DROP", "fail", f"IR drop at {ref} exceeds budget", why, fix, eng(worst, "V"),
                               eng(budget, "V"), net=spec.net, layer=hot[0] if hot else None, at_mm=at))
        elif r.band[1] > budget:
            why = (f"The nominal drop of {eng(worst, 'V')} passes, but copper thickness tolerance (+-10 %) puts the "
                   f"worst case at {eng(r.band[1], 'V')}, over the {eng(budget, 'V')} budget, so the pass depends on "
                   "fab copper.")
            fix = (f"Add margin: widen the copper where current crowds ({hot[0]} near {_pt(hot[1], hot[2])}) or "
                   f"add vias near {top.name}." if hot and top else f"Add copper between {spec.source_ref} and {ref}.")
            items.append(_make("DC-BAND", "warn", f"IR drop at {ref} passes only at nominal copper", why, fix,
                               eng(r.band[1], "V"), eng(budget, "V"), net=spec.net, layer=hot[0] if hot else None,
                               at_mm=at))
    # via barrels: one finding per via, from its most loaded connected segment
    worst_seg: dict[str, object] = {}
    for v in s.vias:
        if v.connected and (v.name not in worst_seg or abs(v.current) > abs(worst_seg[v.name].current)):
            worst_seg[v.name] = v
    segs = list(worst_seg.values())
    for v, lim in sorted(zip(segs, segment_limits_a(board, [v.name for v in segs])), key=lambda t: -abs(t[0].current)):
        i = abs(v.current)
        if i > lim:
            n = math.ceil(i / lim)
            at = (v.x * MM, v.y * MM)
            items.append(_make(
                "VIA-CURRENT", "warn", f"{v.name} over its current limit",
                f"The barrel of {v.name} carries {eng(i, 'A')} between {v.from_layer} and {v.to_layer}; its plating "
                f"annulus is rated {eng(lim, 'A')} for a 10 K rise (IPC-2221), so it runs hotter and ages faster.",
                f"Share the current over at least {n} vias: add {n - 1} more within 1 mm of {v.name} at "
                f"{_pt(*at)}, or use a larger drill.",
                eng(i, "A"), eng(lim, "A"), net=v.net, layer=v.from_layer, at_mm=at))
    return _finish(items)


# ---- PDN -------------------------------------------------------------------------------------
def _srf(d: Decap) -> float | None:
    ceff = d.c * d.derate
    return 1 / (2 * math.pi * math.sqrt(d.esl * ceff)) if ceff > 0 and d.esl > 0 else None


def _unconfirmed_note(d: Decap) -> str:
    if d.confirmed:
        return ""
    fields = ", ".join(d.unconfirmed_fields) or "model"
    return f" This count rests on unconfirmed {fields} values for {d.name}."


def _cavity_abs(r: PdnResult, f: float) -> float:
    """|Z| of the plane spreading term, which sits in series with every lumped element."""
    return float(abs(z_cavity(r.plane, np.array([f]))[0])) if r.plane is not None else 0.0


def _no_count_text(r: PdnResult, spec: RailSpec, f: float) -> str:
    """Spreading alone is at or over the target: say so with numbers, and what reduces spreading."""
    port = spec.port_ref or spec.sinks[0][0]
    zc, w = _cavity_abs(r, f), 2 * math.pi * f
    return (f"Plane spreading between the capacitors and {port} gives {eng(zc, 'Ω')} ({eng(zc / w, 'H')}) by "
            f"itself; the target needs ≤ {eng(r.z_target / w, 'H')} in total at {eng(f, 'Hz')}, so no capacitor "
            "count can meet it. Reduce the spreading: use a thinner dielectric between the power and reference "
            f"planes (L scales with its thickness), put that plane pair nearer {port}'s mounting surface, and add "
            f"more power/ground via pairs at {port}. Package or die capacitance may be what holds the rail at "
            f"{eng(f, 'Hz')}.")


def _count_fix(r: PdnResult, spec: RailSpec, f: float, z: float, d: Decap) -> str:
    """Smallest k more parts of group d that bring the modelled |Z| at f to the target (series plane
    spreading included), or the no-count wording when spreading alone is at the target or no k in the
    search range suffices."""
    if _cavity_abs(r, f) >= r.z_target:
        return _no_count_text(r, spec, f)
    vrm = r.vrm or DEFAULT_VRM
    cap = max(100, 10 * d.n)
    reached = z
    for k in range(1, cap + 1):
        grown = [replace(x, n=x.n + k) if x is d else x for x in r.decaps]
        reached = float(abs(_z_total(np.array([f]), grown, vrm, r.plane)[0]))
        if reached <= r.z_target:
            return (f"Add {k} more of {d.name} ({d.n} fitted, series resonance {eng(_srf(d), 'Hz')}, nearest to "
                    f"{eng(f, 'Hz')}): the model gives {eng(reached, 'Ω')} there with {d.n + k} parts, under the "
                    f"{eng(r.z_target, 'Ω')} target (from {eng(z, 'Ω')}).{_unconfirmed_note(d)}")
    return (f"Adding up to {cap} more of {d.name} ({d.n} fitted) only brings |Z| to {eng(reached, 'Ω')} at "
            f"{eng(f, 'Hz')}, over the {eng(r.z_target, 'Ω')} target: no capacitor count of this group can meet it. "
            "What is left is the VRM, the other groups and the plane spreading, so change those: thinner "
            "dielectric to the reference plane, more power/ground via pairs at the load, or capacitors with "
            f"lower mounting inductance.{_unconfirmed_note(d)}")


def _band_fix(r: PdnResult, spec: RailSpec, f: float, z: float, srfs: list[tuple[Decap, float]]) -> str:
    """Fix text for |Z| over target at f, by frequency band: <1 MHz bulk capacitance and VRM loop,
    1-50 MHz part count (model checked), >50 MHz mounting inductance and spreading."""
    port = spec.port_ref or spec.sinks[0][0]
    if f < F_BULK_MAX:
        big = max(r.decaps, key=lambda d: d.n * d.c * d.derate, default=None)
        have = (f" The largest group on the board is {big.name}: {big.n} parts, "
                f"{eng(big.n * big.c * big.derate, 'F')} effective." if big else "")
        l_vrm = f" (now {eng(r.vrm.l, 'H')})" if r.vrm else ""
        return (f"Below 1 MHz the VRM loop and the bulk capacitance set |Z|, not the plane. Raise the VRM "
                f"control-loop bandwidth, i.e. lower its effective output inductance{l_vrm}: the strongest lever. "
                f"Then add bulk capacitance near {port}, damped (with some ESR), so the peak against the VRM "
                f"inductance stays low.{have}")
    if f <= F_MID_MAX:
        if not srfs:
            return (f"No decoupling group has a usable model near {eng(f, 'Hz')}: add ceramic capacitors in the "
                    "1-50 MHz range close to the load.")
        d, _ = min(srfs, key=lambda t: abs(math.log(t[1] / f)))
        return _count_fix(r, spec, f, z, d)
    if _cavity_abs(r, f) >= r.z_target:
        return _no_count_text(r, spec, f)
    text = (f"Above 50 MHz the mounting inductance and plane spreading set |Z|: place the small capacitors closer "
            f"to {port}, use via-in-pad or shorter, wider capacitor vias, and thin the dielectric between the "
            "power and reference planes.")
    if srfs:
        d = max(srfs, key=lambda t: t[1])[0]
        text += " " + _count_fix(r, spec, f, z, d)
    return text


def pdn_findings(spec: RailSpec, r: PdnResult) -> list[Finding]:
    items: list[tuple[str, Finding]] = []
    zt = r.z_target
    m1, m2, m3 = r.markers.get("M1"), r.markers.get("M2"), r.markers.get("M3")
    srfs = [(d, s) for d in r.decaps if (s := _srf(d)) is not None]
    if m1:
        f, z = m1
        why = (f"|Z| peaks at {eng(z, 'Ω')} at {eng(f, 'Hz')}, over the {eng(zt, 'Ω')} target "
               f"(ripple budget / load step), so a {spec.load_step_a:g} A load step produces more ripple than allowed.")
        items.append(_make("PDN-TARGET", "fail", f"|Z| exceeds target at {eng(f, 'Hz')}", why,
                           _band_fix(r, spec, f, z, srfs), eng(z, "Ω"), eng(zt, "Ω"), net=spec.net, f_hz=f))
    if m2 and m2[1] > zt:
        f, z = m2
        if r.plane is not None:
            zc = _cavity_abs(r, f)
            zl = float(abs(_z_total(np.array([f]), r.decaps, r.vrm or DEFAULT_VRM, r.plane)[0]
                           - z_cavity(r.plane, np.array([f]))[0]))
            split = (f"The lumped network (VRM, capacitors, plane capacitance) contributes {eng(zl, 'Ω')} and "
                     f"the plane spreading between the capacitors and {spec.port_ref or spec.sinks[0][0]}, in "
                     f"series with it, {eng(zc, 'Ω')} ({eng(zc / (2 * math.pi * f), 'H')}).")
        else:
            split = "With no plane model, the lumped network (VRM and capacitors, past their resonances) sets it."
        why = (f"At the upper edge of the band, {eng(f, 'Hz')}, |Z| is {eng(z, 'Ω')} against the {eng(zt, 'Ω')} "
               f"target. {split}")
        items.append(_make("PDN-FMAX", "fail", f"|Z| exceeds target at {eng(f, 'Hz')} (top of the band)", why,
                           _band_fix(r, spec, f, z, srfs), eng(z, "Ω"), eng(zt, "Ω"), net=spec.net, f_hz=f))
    if m3 and m3[0] < r.f_max:
        f, z = m3
        size = f" ({r.plane.a * MM:.0f} x {r.plane.b * MM:.0f} mm plane)" if r.plane else ""
        items.append(_make(
            "PDN-CAVITY", "warn", f"Plane cavity resonance at {eng(f, 'Hz')}",
            f"The power/ground plane pair{size} resonates at {eng(f, 'Hz')} with |Z| {eng(z, 'Ω')}, inside the "
            f"{eng(r.f_max, 'Hz')} band; the plane stops acting as a capacitor there and amplifies noise.",
            "Damp the mode: add power/ground via pairs (or stitch the reference planes together) and add damped "
            "(ESR-controlled) capacitors at the mode's antinode, near the plane's edge or corner. If that is not "
            f"enough, move the plane-pair resonance above {eng(r.f_max, 'Hz')} with a smaller or split plane or a "
            "thinner dielectric.",
            eng(z, "Ω"), eng(zt, "Ω"), net=spec.net, f_hz=f))
    for d in r.decaps:
        if not d.confirmed:
            fields = ", ".join(d.unconfirmed_fields) or "model"
            items.append(_make(
                "MODEL-UNCONFIRMED", "warn", f"{d.name} model unconfirmed",
                f"{d.name} ({d.n} parts: {', '.join(d.refs)}) uses default or assumed values for {fields}, "
                "so impedance near its resonance is not trustworthy.",
                f"Confirm {fields} for {d.name} from the datasheet or vendor model (project decap table); the group "
                "is excluded from sign-off until then.", fields, "confirmed", net=spec.net))
    return _finish(items)
