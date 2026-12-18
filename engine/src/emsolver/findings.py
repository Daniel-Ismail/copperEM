"""Findings: what is wrong with a solved rail, why it matters and what to change.

Generated once, here, from the solver results; the RPC returns them with the results and the
desktop app and the sign-off report only display them. `why` explains the mechanism, `fix`
names concrete places and parts taken from the result.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, replace

import numpy as np

from .constants import C0, PLATING_DEFAULT_M
from .dc.return_net import ReturnResult
from .dc.run import CU_THICKNESS_TOL, DcResult
from .model import Board
from .notes import CAUTION, Note
from .pdn.cavity import plane_capacitance, z_cavity
from .pdn.elements import Decap, z_decap, z_vrm
from .pdn.run import MAX_REFINE_ROUNDS, PEAK_RTOL, PdnResult, _local_maxima, _z_total, plane_layers
from .pipeline import DEFAULT_VRM
from .project import RailSpec

MM = 1e3
MIL = 25.4e-6  # m
VIA_DT_C = 10.0
F_BULK_MAX = 1e6  # below: bulk capacitance and the VRM loop set |Z|
F_MID_MAX = 50e6  # above: mounting inductance and plane spreading set |Z|
SPREADING_SHARE = 0.5  # |Z_cavity| at the failing frequency from this share of Z_target on: name spreading as a lever
_SEV = ["fail", "warn", "info"]
_PREFIX = {"DC-DROP": "IR", "DC-BAND": "IR", "GND-RISE": "IR", "VIA-CURRENT": "VIA", "PDN-TARGET": "PDN", "PDN-FMAX": "PDN",
           "PDN-CAVITY": "PDN", "MODEL-UNCONFIRMED": "MODEL", "GND-RISE-COMBINED": "GND", "DECAP-LOOP-HIGH": "PDN",
           "PLANE-NOT-ADJACENT": "PDN", "ZONE-FILL": "FILL"}
_PREFIXES = [(1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"), (1e-6, "µ"), (1e-9, "n"), (1e-12, "p")]


@dataclass(frozen=True)
class Finding:
    id: str  # "IR-001", "PDN-001", ...: rule prefix + running number per result
    severity: str  # "fail" | "warn" | "info"
    rule: str  # "DC-DROP" | "DC-BAND" | "GND-RISE" | "GND-RISE-COMBINED" | "VIA-CURRENT" | "PDN-TARGET" | "PDN-FMAX" | "PDN-CAVITY" | "MODEL-UNCONFIRMED" | "DECAP-LOOP-HIGH" | "PLANE-NOT-ADJACENT" | "ZONE-FILL"
    title: str
    why: str
    fix: str
    net: str | None
    layer: str | None
    at_mm: tuple[float, float] | None
    f_hz: float | None
    value: str  # formatted, e.g. "35.5 mV"
    limit: str  # formatted, e.g. "25.5 mV"
    parts: tuple[str, ...] = ()  # reference designators the finding is about
    vias: tuple[str, ...] = ()  # barrel names as in dc.result.vias[].name ("via <k>", "pad <ref>.<number>")

    def to_dict(self) -> dict:
        d = asdict(self)
        d["at_mm"] = [round(c, 4) for c in self.at_mm] if self.at_mm else None
        d["parts"], d["vias"] = list(self.parts), list(self.vias)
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
          f_hz: float | None = None, parts: tuple[str, ...] = (),
          vias: tuple[str, ...] = ()) -> tuple[str, Finding]:
    return _PREFIX[rule], Finding("", severity, rule, title, why, fix, net, layer, at_mm, f_hz, value, limit, parts,
                                  vias)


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


NEAR_VIA_MM = 2.0  # barrels this close to a finding's hotspot are named with it
NEAR_VIA_MAX = 8


def _nearby_vias(conn: list, top, hot) -> tuple[str, ...]:
    """Barrel names for a DC finding: the connected barrels within NEAR_VIA_MM (centre distance) of the
    hotspot, nearest first, at most NEAR_VIA_MAX, plus the most loaded barrel if not already listed."""
    names: list[str] = []
    if hot:
        at: dict[str, tuple[float, float]] = {}
        for v in conn:
            at.setdefault(v.name, (v.x * MM, v.y * MM))
        near = sorted((math.hypot(x - hot[1], y - hot[2]), n) for n, (x, y) in at.items())
        names = [n for d, n in near if d <= NEAR_VIA_MM][:NEAR_VIA_MAX]
    if top and top.name not in names:
        names.append(top.name)
    return tuple(names)


def _pt(x: float, y: float) -> str:
    return f"({x:.1f}, {y:.1f}) mm"


RAIL, RAIL_RETURN = "rail", "rail+return"  # budget modes


def budget_mode(spec: RailSpec) -> str:
    """"rail+return" when the rail's budget includes the GND rise of its own return (switch gnd_in_budget)."""
    return RAIL_RETURN if spec.gnd_in_budget else RAIL


def load_totals(spec: RailSpec, dc: DcResult, ret: ReturnResult | None) -> dict[str, float] | None:
    """Per load: rail drop + GND rise from this rail's own return; None with the switch off or no return result."""
    if not spec.gnd_in_budget or ret is None:
        return None
    return {ref: v + ret.load_rise_v[ref] for ref, v in dc.solution.load_drops.items()}


def budget_passed(dc: DcResult, mode: str, totals: dict[str, float] | None) -> bool | None:
    """The DC budget check of the mode: the rail's own with "rail"; with "rail+return" every load's total within
    the budget, False when the rail drop alone already exceeds it (the rise only adds), else None (not evaluated)
    while there is no return result."""
    if mode == RAIL:
        return dc.passed
    if dc.passed is False:
        return False
    if totals is None or dc.budget_v is None:
        return None
    return all(v <= dc.budget_v for v in totals.values())


def dc_findings(board: Board, spec: RailSpec, r: DcResult, ret: ReturnResult | None = None) -> list[Finding]:
    """Findings of the rail's DC result. With the switch gnd_in_budget on and a return result `ret`, also GND-RISE
    per load and VIA-CURRENT on the return's vias; with the switch off `ret` is not used (today's findings)."""
    s = r.solution
    items: list[tuple[str, Finding]] = []
    budget = r.budget_v
    totals = load_totals(spec, r, ret)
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
                               eng(budget, "V"), net=spec.net, layer=hot[0] if hot else None, at_mm=at,
                               parts=(ref,), vias=_nearby_vias(conn, top, hot)))
        elif totals is not None:
            items += _band_total(spec, r, ret, totals, hot, top, at, conn)
        elif r.band[1] > budget:
            why = (f"The nominal drop of {eng(worst, 'V')} passes, but copper thickness tolerance (+-10 %) puts the "
                   f"worst case at {eng(r.band[1], 'V')}, over the {eng(budget, 'V')} budget, so the pass depends on "
                   "fab copper.")
            fix = (f"Add margin: widen the copper where current crowds ({hot[0]} near {_pt(hot[1], hot[2])}) or "
                   f"add vias near {top.name}." if hot and top else f"Add copper between {spec.source_ref} and {ref}.")
            items.append(_make("DC-BAND", "warn", f"IR drop at {ref} passes only at nominal copper", why, fix,
                               eng(r.band[1], "V"), eng(budget, "V"), net=spec.net, layer=hot[0] if hot else None,
                               at_mm=at, parts=(ref,), vias=_nearby_vias(conn, top, hot)))
    if totals is not None and budget is not None:
        items += _gnd_rise(board, spec, r, ret, totals)
    items += _via_current(board, s.vias)
    if totals is not None:
        items += _via_current(board, ret.dc.solution.vias, " (return)")
    items += _zone_fill_findings(board, spec)
    return _finish(items)


def _band_total(spec: RailSpec, r: DcResult, ret: ReturnResult, totals: dict[str, float], hot, top,
                at, conn) -> list[tuple[str, Finding]]:
    """DC-BAND with the return in the budget: the rail and the return both scale as 1/t, so the worst-copper total
    is total / (1 - CU_THICKNESS_TOL). Nothing when a total already fails (GND-RISE reports it), else a warning when
    the worst-copper total (or the rail drop's own band) is over the budget."""
    budget = r.budget_v
    ref = max(totals, key=totals.get)
    if totals[ref] > budget:
        return []
    worst = max(totals[ref] / (1 - CU_THICKNESS_TOL), r.band[1])
    if worst <= budget:
        return []
    drop, rise = r.solution.load_drops[ref], ret.load_rise_v[ref]
    why = (f"The nominal {eng(drop, 'V')} of rail drop plus {eng(rise, 'V')} of {spec.ref_net} rise at {ref} "
           f"({eng(totals[ref], 'V')}) passes, but copper thickness tolerance (+-{CU_THICKNESS_TOL * 100:g} %) on "
           f"both nets puts the worst case at {eng(worst, 'V')}, over the {eng(budget, 'V')} budget, so the pass "
           "depends on fab copper.")
    fix = (f"Add margin: widen the copper where current crowds ({hot[0]} near {_pt(hot[1], hot[2])}) or "
           f"add vias near {top.name}; or add {spec.ref_net} vias near {ref}." if hot and top else
           f"Add copper between {spec.source_ref} and {ref}, or {spec.ref_net} vias near {ref}.")
    return [_make("DC-BAND", "warn", f"IR drop + {spec.ref_net} rise at {ref} passes only at nominal copper", why,
                  fix, eng(worst, "V"), eng(budget, "V"), net=spec.net, layer=hot[0] if hot else None, at_mm=at,
                  parts=(ref,), vias=_nearby_vias(conn, top, hot))]


def band_note(spec: RailSpec, r: DcResult, totals: dict[str, float] | None) -> Note | None:
    """With the return in the budget (`totals` not None): the CAUTION note that the budget lies inside the copper
    tolerance band of the worst load's rail drop + GND rise (run_dc's own note covers the rail drop alone)."""
    if totals is None or r.budget_v is None or not totals:
        return None
    t = max(totals.values())
    if t / (1 + CU_THICKNESS_TOL) <= r.budget_v < t / (1 - CU_THICKNESS_TOL):
        return Note(f"the budget lies inside the copper-thickness tolerance band of rail drop + {spec.ref_net} "
                    "rise: pass depends on fab copper", CAUTION)
    return None


def _gnd_rise(board: Board, spec: RailSpec, r: DcResult, ret: ReturnResult,
              totals: dict[str, float]) -> list[tuple[str, Finding]]:
    """GND-RISE for each load that passes on its rail drop alone and fails with its own return's GND rise."""
    budget = r.budget_v
    hot = _hotspot(ret.dc)
    pads = {f"{p.ref}.{p.number}": p for p in board.pads}
    out = []
    for ref, total in totals.items():
        drop, rise = r.solution.load_drops[ref], ret.load_rise_v[ref]
        if drop > budget or total <= budget:
            continue
        keys = [k for k in ret.pad_rise_v if k.rsplit(".", 1)[0] == ref and k in pads]
        pad = pads[max(keys, key=ret.pad_rise_v.get)] if keys else None
        why = (f"{ref} sees {eng(drop, 'V')} of rail drop on {spec.net}, within the {eng(budget, 'V')} budget "
               f"({spec.budget_pct:g} % of {spec.voltage:g} V), plus {eng(rise, 'V')} of {spec.ref_net} rise from "
               f"this rail's own return current: {eng(total, 'V')} in total, over the budget. The load's supply is "
               f"the rail voltage minus its {spec.ref_net} potential, so the rise counts against it.")
        fix = (f"Add {spec.ref_net} vias near {ref} / widen the {spec.ref_net} path / move the load's "
               f"{spec.ref_net} pins onto the plane.")
        out.append(_make("GND-RISE", "fail", f"IR drop + {spec.ref_net} rise at {ref} exceeds budget", why, fix,
                         eng(total, "V"), eng(budget, "V"), net=spec.ref_net, layer=hot[0] if hot else None,
                         at_mm=(pad.center[0] * MM, pad.center[1] * MM) if pad else None, parts=(ref,)))
    return out


COMBINED_SHARE = 0.5  # GND-RISE-COMBINED from this share of the rail's budget


def gnd_combined_findings(board: Board, ref_net: str, rails: list[dict], load_rise_v: dict[str, float],
                          included: list[str], skipped: list[dict]) -> list[Finding]:
    """GND-RISE-COMBINED (warn) for each load of each rail in `rails` ({"rail", "budget_v", "loads": [ref]}) whose
    combined rise from all included rails is above COMBINED_SHARE of that rail's budget. The why names the rails
    added together (`included`) and those left out (`skipped`: {"rail", "reason"}), spec 6.2. Information only: it
    is returned by dc.gnd_combined and is never part of a rail's findings or verdict."""
    which = f"the rails {', '.join(included)} drawing their currents at once" if len(included) > 1 else \
        f"rail {', '.join(included)} alone"
    left = (f" {', '.join(dict.fromkeys(s['rail'] for s in skipped))} left out (see the skipped reasons), so the "
            "real combined rise may be higher.") if skipped else ""
    items = []
    for r in rails:
        budget = r["budget_v"]
        for ref in r["loads"]:
            rise = load_rise_v.get(ref)
            if rise is None or not math.isfinite(rise) or rise <= COMBINED_SHARE * budget:
                continue
            pad = next((p for p in board.pads if p.ref == ref and p.net == ref_net), None)
            why = (f"With {which}, {ref} sees {eng(rise, 'V')} of {ref_net} rise above its own source, "
                   f"{rise / budget * 100:.0f} % of the {eng(budget, 'V')} budget of rail {r['rail']}.{left} This is "
                   f"for information: the rail's own budget counts only its own return.")
            fix = (f"If these rails really load together, add {ref_net} vias near {ref} / widen the shared "
                   f"{ref_net} path.")
            items.append(_make("GND-RISE-COMBINED", "warn", f"Combined {ref_net} rise at {ref} is high", why, fix,
                               eng(rise, "V"), eng(COMBINED_SHARE * budget, "V"), net=ref_net,
                               at_mm=(pad.center[0] * MM, pad.center[1] * MM) if pad else None, parts=(ref,)))
    return _finish(items)


def _via_current(board: Board, vias, tag: str = "") -> list[tuple[str, Finding]]:
    """VIA-CURRENT per via over its IPC-2221 limit, from its most loaded connected segment; `tag` marks the title."""
    items = []
    worst_seg: dict[str, object] = {}
    for v in vias:
        if v.connected and (v.name not in worst_seg or abs(v.current) > abs(worst_seg[v.name].current)):
            worst_seg[v.name] = v
    segs = list(worst_seg.values())
    for v, lim in sorted(zip(segs, segment_limits_a(board, [v.name for v in segs])), key=lambda t: -abs(t[0].current)):
        i = abs(v.current)
        if i > lim:
            n = math.ceil(i / lim)
            at = (v.x * MM, v.y * MM)
            items.append(_make(
                "VIA-CURRENT", "warn", f"{v.name} over its current limit{tag}",
                f"The barrel of {v.name} carries {eng(i, 'A')} between {v.from_layer} and {v.to_layer}; its plating "
                f"annulus is rated {eng(lim, 'A')} for a 10 K rise (IPC-2221), so it runs hotter and ages faster.",
                f"Share the current over at least {n} vias: add {n - 1} more within 1 mm of {v.name} at "
                f"{_pt(*at)}, or use a larger drill.",
                eng(i, "A"), eng(lim, "A"), net=v.net, layer=v.from_layer, at_mm=at, vias=(v.name,)))
    return items


def _zone_fill_findings(board: Board, spec: RailSpec) -> list[tuple[str, Finding]]:
    """One ZONE-FILL finding per stale or missing fill note of the rail net or its reference net."""
    out = []
    for w in board.warnings:
        code = getattr(w, "code", "")
        if code not in ("ZONE-STALE", "ZONE-UNFILLED") or w.net not in (spec.net, spec.ref_net):
            continue
        state = "stale" if code == "ZONE-STALE" else "missing"
        out.append(_make(
            "ZONE-FILL", "warn", f"Zone fill of {w.net} on {w.layer} is {state}",
            "The solver uses the fill stored in the board file, which no longer matches the copper: "
            + ("it overlaps another net's copper, reaches past its zone outline or lies inside a keepout area, so it "
               "is older than the last edit."
               if code == "ZONE-STALE" else "the zone has no stored fill, so it contributes no copper."),
            "Refill zones in KiCad (B), save, and solve again.", "", "", net=w.net, layer=w.layer or None,
            at_mm=w.at_mm))
    return out


# ---- PDN -------------------------------------------------------------------------------------
def _srf(d: Decap) -> float | None:
    ceff = d.c * d.derate
    return 1 / (2 * math.pi * math.sqrt(d.esl * ceff)) if ceff > 0 and d.esl > 0 else None


def _port(spec: RailSpec) -> str:
    return spec.port_ref or spec.sinks[0][0]


def _unconfirmed_note(d: Decap, what: str) -> str:
    """Sentence naming the unconfirmed values of group d that `what` ("This count", "This check") rests on."""
    if d.confirmed:
        return ""
    fields = ", ".join(d.unconfirmed_fields) or "model"
    return f" {what} rests on unconfirmed {fields} values for {d.name}."


def _cavity_abs(r: PdnResult, f: float) -> float:
    """|Z| of the plane spreading term, which sits in series with every lumped element."""
    return float(abs(z_cavity(r.plane, np.array([f]))[0])) if r.plane is not None else 0.0


def _spreading_levers(port: str) -> str:
    return (f"a thinner dielectric between the power and reference planes (L scales with its thickness), the "
            f"plane pair nearer {port}'s mounting surface, and more power/ground via pairs at {port}")


def _lumped(r: PdnResult, f: float) -> complex:
    """Z of the lumped network alone (VRM, capacitors, plane capacitance) at f, without the spreading."""
    fa = np.array([f])
    z = complex(_z_total(fa, r.decaps, r.vrm or DEFAULT_VRM, r.plane)[0])
    return z - complex(z_cavity(r.plane, fa)[0]) if r.plane is not None else z


def _is_peak(r: PdnResult, f: float) -> bool:
    """f is a local maximum of the solved |Z| below f_max (an anti-resonance), not a band edge where |Z|
    still rises."""
    i = np.flatnonzero(r.f == f)
    return f < r.f_max and i.size > 0 and int(i[0]) in _local_maxima(r.z)


def _inductive(z: complex, w: float) -> str:
    return f"≈ {eng(z.imag / w, 'H')}" if z.imag > 0 else "capacitive"


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _named(groups: list[tuple[Decap, float]]) -> str:
    return _join([f"{d.name} (series resonance {eng(s, 'Hz')})" for d, s in groups])


def _span(lo: float, hi: float) -> str:
    """"4.10 to 17.3 MHz", "841 kHz to 1.12 MHz", or "990 kHz" for a single point."""
    a, b = eng(lo, "Hz"), eng(hi, "Hz")
    if a == b:
        return a
    return f"{a.split(' ')[0]} to {b}" if a.split(" ")[1] == b.split(" ")[1] else f"{a} to {b}"


def _where(lo: float, hi: float) -> str:
    return f"at {_span(lo, hi)}" if eng(lo, "Hz") == eng(hi, "Hz") else f"from {_span(lo, hi)}"


def _runs(over: np.ndarray) -> list[tuple[int, int]]:
    """(first, last) index of every run of consecutive True values."""
    idx = np.flatnonzero(over)
    if not idx.size:
        return []
    cut = np.flatnonzero(np.diff(idx) != 1)
    return list(zip(idx[np.r_[0, cut + 1]].tolist(), idx[np.r_[cut, idx.size - 1]].tolist()))


@dataclass(frozen=True)
class _Interval:
    """A run of consecutive grid points up to f_max where |Z| exceeds Z_target."""
    lo: float  # first and last point over the target
    hi: float
    f: float  # worst point
    z: float
    below: float  # the grid points next to the run (under the target; 0 and inf past the ends of the grid):
    above: float  # the interval's true edges lie between them and lo, hi
    top: bool  # the run reaches f_max


def _intervals(r: PdnResult) -> list[_Interval]:
    """Every interval of the solved grid up to f_max (with f_max itself, where M2 is taken) over the
    target, in frequency order."""
    band = r.f <= r.f_max
    f, z = r.f[band], r.z[band]
    m2 = r.markers.get("M2")
    if m2 is not None and (not f.size or f[-1] < r.f_max):
        f, z = np.append(f, r.f_max), np.append(z, m2[1])
    out = []
    for i0, i1 in _runs(z > r.z_target):
        k = i0 + int(np.argmax(z[i0:i1 + 1]))
        out.append(_Interval(float(f[i0]), float(f[i1]), float(f[k]), float(z[k]),
                             float(f[i0 - 1]) if i0 > 0 else 0.0, float(f[i1 + 1]) if i1 + 1 < f.size else math.inf,
                             bool(f[i1] >= r.f_max)))
    return out


class _Grown:
    """|Z| on a growing frequency grid with k more parts of group d (the rest of the model as solved).
    Only d's admittance changes with k, so the other lumped elements and the series cavity term are
    computed once per frequency."""

    def __init__(self, r: PdnResult, d: Decap):
        self.r, self.d = r, d
        self.f = np.empty(0)
        self.y0 = self.y1 = self.zc = np.empty(0, complex)
        self.base = np.empty(0, bool)  # a point of the result's grid (or f_max), not added by refining
        self.add(np.append(r.f, r.f_max), base=True)  # f_max itself: M2 is taken there

    def add(self, f: np.ndarray, base: bool = False) -> None:
        f = np.setdiff1d(np.asarray(f, dtype=np.float64), self.f)
        if not f.size:
            return
        r = self.r
        y0 = 1.0 / z_vrm(r.vrm or DEFAULT_VRM, f)
        for x in r.decaps:
            y0 = y0 + 1.0 / z_decap(x, f)
        zc = np.zeros(f.size, complex)
        if r.plane is not None:
            y0 = y0 + 2j * np.pi * f * plane_capacitance(r.plane)
            zc = z_cavity(r.plane, f)
        y1 = 1.0 / z_decap(replace(self.d, n=1, mounts=()), f)  # one part (split ESL: the group's effective ESL)
        order = np.argsort(np.concatenate([self.f, f]))
        self.f = np.concatenate([self.f, f])[order]
        self.y0, self.y1, self.zc = (np.concatenate([a, b])[order] for a, b in
                                     ((self.y0, y0), (self.y1, y1), (self.zc, zc)))
        self.base = np.concatenate([self.base, np.full(f.size, base)])[order]

    def z(self, k) -> np.ndarray:
        """|Z| with k more parts: shape (F,) for a scalar k, (K, F) for K values of k."""
        k = np.asarray(k, dtype=np.float64)[..., None]
        return np.abs(1.0 / (self.y0 + k * self.y1) + self.zc)

    def refine(self, k: int) -> None:
        """Bracket every local maximum of the k curve to PEAK_RTOL, as run_pdn does for its curve (a
        fixed grid reads a high-Q anti-resonance low), and every crossing of Z_target up to f_max (an
        interval that widens by less than a grid step is a new violation the grid does not see); the
        new points join the grid."""
        step = np.log1p(PEAK_RTOL)
        for _ in range(MAX_REFINE_ROUNDS):
            lf, z = np.log(self.f), self.z(k)
            band = self.f <= self.r.f_max
            over = z > self.r.z_target
            cross = np.flatnonzero((over[1:] != over[:-1]) & band[1:])  # between i and i + 1
            new = [(lf[i] + lf[j]) / 2 for i in _local_maxima(z) for j in (i - 1, i + 1)
                   if abs(lf[j] - lf[i]) > step]
            new += [(lf[i] + lf[i + 1]) / 2 for i in cross if lf[i + 1] - lf[i] > step]
            if not new:
                return
            self.add(np.exp(np.unique(new)))

    def band_worst(self, k: int) -> tuple[float, float]:
        """(f, |Z|) of the highest point up to f_max with k more parts."""
        band = self.f <= self.r.f_max
        z = self.z(k)[band]
        i = int(np.argmax(z))
        return float(self.f[band][i]), float(z[i])

    def over_ranges(self, k: int) -> list[tuple[float, float]]:
        """Every run over the target up to f_max with k more parts, as its first and last point of the
        result's grid, like the interval titles (of the refined grid if it is narrower than a step)."""
        band = self.f <= self.r.f_max
        fb, base = self.f[band], self.base[band]
        out = []
        for a, b in _runs(self.z(k)[band] > self.r.z_target):
            g = fb[a:b + 1][base[a:b + 1]]
            out.append((float(g[0]), float(g[-1])) if g.size else (float(fb[a]), float(fb[b])))
        return out

    def search(self, cap: int, below: float, above: float) -> tuple[int | None, bool]:
        """(k, True) for the smallest k in 1..cap whose curve meets Z_target over the whole band up to
        f_max. If there is none, (k, False) for the smallest k whose grid points over the target are all
        over it today too (no new violation) and none of them lies between below and above (the interval
        is gone); (None, False) if no k does that either. A grid point over the target is a real
        violation, so a k rejected on a grid stays rejected on a finer one: only the chosen k needs its
        peaks and target crossings refined, and once refined it is re-checked with every other k on the
        finer grid."""
        ks = np.arange(1, cap + 1)
        refined: set[int] = set()
        while True:
            band = self.f <= self.r.f_max
            fb = self.f[band]
            over = self.z(ks)[:, band] > self.r.z_target
            bad = (self.z(0)[band] <= self.r.z_target) | ((fb > below) & (fb < above))
            for ok, whole in ((~over.any(axis=1), True), (~(over & bad).any(axis=1), False)):
                if ok.any():
                    k = int(ks[np.argmax(ok)])
                    break
            else:
                return None, False
            if k in refined:
                return k, whole
            self.refine(k)
            refined.add(k)


def _count_fix(r: PdnResult, spec: RailSpec, f: float, d: Decap, iv: _Interval, points_to_fmax: bool) -> str:
    """1-50 MHz: the smallest count of group d (series resonance nearest f) for which the model meets
    Z_target over the whole band up to f_max. If no count up to max(100, 10 n) does, the smallest count
    that removes the interval iv without creating a violation anywhere else up to f_max; if none does,
    the levers that remain."""
    zt, cap = r.z_target, max(100, 10 * d.n)
    g = _Grown(r, d)
    k, whole = g.search(cap, iv.below, iv.above)
    group = f"{d.name} ({d.n} fitted, series resonance {eng(_srf(d), 'Hz')}, nearest to {eng(f, 'Hz')})"
    if whole:
        fw, zw = g.band_worst(k)
        return (f"Add {k} more of {group}: with {d.n + k} parts the model meets the {eng(zt, 'Ω')} target over "
                f"the whole band up to {eng(r.f_max, 'Hz')} (worst {eng(zw, 'Ω')} at {eng(fw, 'Hz')})."
                f"{_unconfirmed_note(d, 'This count')}")
    if k is not None:
        left = g.over_ranges(k)
        rest = "stays over the target (see its finding)" if len(left) == 1 else \
            "stay over the target (see their findings)"
        return (f"Add {k} more of {group}: with {d.n + k} parts the model removes the {_span(iv.lo, iv.hi)} "
                f"violation without creating new ones; {_join([_span(a, b) for a, b in left])} {rest}."
                f"{_unconfirmed_note(d, 'This count')}")
    text = (f"Adding more of {group} alone does not remove this interval without creating new violations: with "
            f"each count from 1 to {cap} more, part of {_span(iv.lo, iv.hi)} stays over the {eng(zt, 'Ω')} target "
            "or |Z| goes over it at frequencies where it is under it now.")
    levers = [f"add capacitors of another value with their series resonance near {eng(f, 'Hz')}"]
    if _is_peak(r, f):
        levers.append("damp the peak with controlled-ESR capacitors (more ESR lowers an anti-resonance peak and "
                      "raises the minima next to it)")
    elif _lumped(r, f).imag > 0:  # a band edge where |Z| still rises through the capacitors' inductance
        levers.append(f"lower the capacitors' mounting inductance (closer to {_port(spec)}, via-in-pad, shorter, "
                      "wider vias)")
    zc = _cavity_abs(r, f)
    if zc >= SPREADING_SHARE * zt:
        share = "at or over the target" if zc >= zt else f"{zc / zt * 100:.0f} % of the target"
        levers.append(f"reduce the plane spreading between the capacitors and {_port(spec)}, which alone gives "
                      f"{eng(zc, 'Ω')} at {eng(f, 'Hz')} ({share}): {_spreading_levers(_port(spec))}")
    top = (f" This interval runs to the top of the band: PDN-FMAX gives what sets |Z| at {eng(r.f_max, 'Hz')}."
           if iv.top and points_to_fmax else "")
    return f"{text} Other levers: {'; '.join(levers)}.{top}{_unconfirmed_note(d, 'This check')}"


def _hf_fix(r: PdnResult, spec: RailSpec, f: float) -> str:
    """Above 50 MHz: the capacitors' mounting inductance and the plane spreading, in series, each with its
    numbers, against the inductance the target allows."""
    port, zt, w = _port(spec), r.z_target, 2 * math.pi * f
    fa = np.array([f])
    zc = complex(z_cavity(r.plane, fa)[0]) if r.plane is not None else 0j
    zl = _lumped(r, f)
    l_max = zt / w
    text = (f"Above 50 MHz inductance sets |Z|: the {eng(zt, 'Ω')} target allows ≤ {eng(l_max, 'H')} in total at "
            f"{eng(f, 'Hz')}.")
    if r.decaps:
        top = max(r.decaps, key=lambda d: abs(1.0 / z_decap(d, fa)[0]))
        srf = _srf(top)
        below = (f"; below its series resonance ({eng(srf, 'Hz')}), so capacitive here"
                 if srf is not None and srf > f else "")
        esl_fields = ("esl", "esl_body", "mount")
        unconf = (" (unconfirmed)" if not top.confirmed and any(k in (top.unconfirmed_fields or ("esl",))
                                                                for k in esl_fields) else "")
        text += (f" Capacitor mounting inductance: the lumped network (VRM, capacitors, plane capacitance) gives "
                 f"{eng(abs(zl), 'Ω')} ({_inductive(zl, w)}); of the capacitors {top.name} carries the largest "
                 f"share ({top.n} × {eng(top.esl, 'H')} ESL including mounting{_split_note(top)}{unconf}, "
                 f"{eng(top.esl / top.n, 'H')} in parallel{below}). Lower it: place the capacitors closer to "
                 f"{port}, use via-in-pad and shorter, wider capacitor vias, or lower-ESL packages (reverse-geometry "
                 "or 3-terminal).")
    else:
        text += (f" No decoupling capacitors are modelled: the VRM and plane capacitance give {eng(abs(zl), 'Ω')} "
                 f"({_inductive(zl, w)}). Add small ceramic capacitors close to {port} with low mounting "
                 "inductance (via-in-pad, short wide vias).")
    if r.plane is not None:
        text += (f" Plane spreading between the capacitors and {port}, in series: {eng(abs(zc), 'Ω')} "
                 f"({_inductive(zc, w)}). Lower it: {_spreading_levers(port)}.")
    else:
        text += (f" Plane spreading: not in this |Z| (no plane model for this rail); any copper path between the "
                 f"capacitors and {port} adds inductance in series.")
    over_l, over_c = zl.imag / w > l_max, zc.imag / w > l_max
    if over_l and over_c:
        text += f" Both parts are inductive and each alone is over {eng(l_max, 'H')}, so both must come down."
    elif over_l or over_c:
        part, other = ("The capacitors' part", zc) if over_l else ("The spreading", zl)
        text += f" {part} alone is over {eng(l_max, 'H')}" + (", so it must come down." if other.imag >= 0 else ".")
    elif zl.imag > 0 and zc.imag > 0 and (zl + zc).imag / w > l_max:
        text += (f" Neither part alone is over {eng(l_max, 'H')}, but together they are "
                 f"({eng((zl + zc).imag / w, 'H')}): lower either or both.")
    return text


def _band_fix(r: PdnResult, spec: RailSpec, f: float, iv: _Interval, srfs: list[tuple[Decap, float]],
              points_to_fmax: bool = False) -> str:
    """Fix text for |Z| over target at f, the worst point of interval iv, by frequency band: <1 MHz bulk
    capacitance and VRM loop, 1-50 MHz part count (model checked over the whole band), >50 MHz mounting
    inductance and spreading."""
    port = _port(spec)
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
        return _count_fix(r, spec, f, d, iv, points_to_fmax)
    return _hf_fix(r, spec, f)


def _split_note(d: Decap) -> str:
    """" (body 250 pH + mounting 296 to 412 pH)" for a group with split ESL, else ""."""
    if not d.mounts:
        return ""
    lo, hi = min(d.mounts), max(d.mounts)
    mount = eng(lo, "H") if eng(lo, "H") == eng(hi, "H") else f"{eng(lo, 'H')} to {eng(hi, 'H')}"
    return f" (body {eng(d.esl_body, 'H')} + mounting {mount})"


_LOOP_PART = {"escape length": "the escape traces (escape length)", "via count": "the via pairs (via count)",
              "depth": "the pads and body over the nearer plane (depth to the plane pair)"}
_LOOP_FIX = {"escape length": "move the via into or next to the pad (via-in-pad, or a shorter, wider escape)",
             "via count": "add a second via on each pad, close to the pad and to the other pad's via",
             "depth": "mount on the side nearer the plane pair (or move the plane pair nearer this side)"}


def _loop_findings(spec: RailSpec, r: PdnResult) -> list[tuple[str, Finding]]:
    """DECAP-LOOP-HIGH: a part whose computed mounting L is over 2x the best (lowest) computed part of its group.
    Parts that fell back to the flat default have no computed L and are neither judged nor the best; parts whose
    computed L the PDN does not use (used_in_pdn False: the group's total ESL is given) are skipped."""
    groups: dict[str, list[dict]] = {}
    for m in r.mounts:
        if m.get("mount_h") is not None and m.get("used_in_pdn", True):
            groups.setdefault(m["group"], []).append(m)
    items = []
    for group, ms in groups.items():
        best = min(ms, key=lambda m: m["mount_h"])
        for m in ms:
            if m["mount_h"] <= 2 * best["mount_h"]:
                continue
            l, dom = m["mount_h"], m["dominant"]
            why = (f"{m['ref']}'s mounting loop is {eng(l, 'H')}, {l / best['mount_h']:.1f} × the best part of {group} "
                   f"({best['ref']}, {eng(best['mount_h'], 'H')}). The loop above the plane pair (pads, escapes, body) "
                   f"gives {eng(m['surface_h'], 'H')} and the via pairs {eng(m['via_h'], 'H')}; the largest "
                   f"contribution is {_LOOP_PART.get(dom, dom)}. The mounting L adds to the part's body ESL, so this "
                   f"part decouples less above its series resonance than the rest of its group. "
                   f"Spreading from the part to the load is not modelled (the PDN lumps every decap at one node). "
                   f"Formula: {m['formula']}")
            rail = (m.get("path_mm") or {}).get("rail") or []
            at = (float(rail[0][0]), float(rail[0][1])) if rail else None
            items.append(_make("DECAP-LOOP-HIGH", "warn", f"{m['ref']} mounting inductance high", why,
                               f"For {m['ref']}: {_LOOP_FIX.get(dom, 'shorten the loop from the pads to the planes')}.",
                               eng(l, "H"), f"2 × {eng(best['mount_h'], 'H')}", net=spec.net, at_mm=at,
                               parts=(m["ref"],)))
    return items


def _plane_finding(spec: RailSpec, r: PdnResult) -> list[tuple[str, Finding]]:
    """PLANE-NOT-ADJACENT: another copper layer lies between the rail plane and its reference plane."""
    if r.plane is None or r.plane_layers is None or r.plane_adjacent is not False:
        return []
    return [_plane_not_adjacent(spec, *r.plane_layers, r.plane.d)]


def _plane_not_adjacent(spec: RailSpec, rail: str, ref: str, t: float) -> tuple[str, Finding]:
    """The PLANE-NOT-ADJACENT finding of the plane pair (rail, ref), `t` the insulation between them (m)."""
    why = (f"The {spec.net} plane on {rail} closes its loop through the nearest {spec.ref_net} plane, on {ref}, "
           f"{eng(t, 'm')} away with another copper layer in between. Plane-pair and mounting inductance grow with "
           f"that distance and the plane capacitance falls with it, so every decap's loop is larger than with an "
           f"adjacent reference.")
    fix = (f"Put a {spec.ref_net} plane on the copper layer next to {rail} (or move the {spec.net} plane next to the "
           f"{spec.ref_net} plane), with a thin dielectric between them.")
    return _make("PLANE-NOT-ADJACENT", "warn", f"{spec.net} plane not next to its {spec.ref_net} plane", why, fix,
                 eng(t, "m"), "adjacent layers", net=spec.net, layer=rail)


def scene_findings(board: Board, spec: RailSpec, rail_vias, ret_vias) -> list[Finding]:
    """Findings of a view3d.scene: VIA-CURRENT on the given rail and return via segments (the caller picks the ones in
    its region), and PLANE-NOT-ADJACENT for the rail's plane pair (pdn.run.plane_layers). Both are drawn by the 3D view,
    so they do not depend on the switches."""
    items = _via_current(board, rail_vias) + _via_current(board, ret_vias, " (return)")
    layers = plane_layers(board, spec.net, spec.ref_net)
    st = board.stackup
    if layers is not None and abs(st.index(layers[0]) - st.index(layers[1])) != 1:
        items.append(_plane_not_adjacent(spec, *layers, st.z_between(*layers)))
    return _finish(items)


def _lumped_state(srfs: list[tuple[Decap, float]], f: float) -> str:
    """Which capacitor groups are past their series resonance at f (inductive) and which are not."""
    past = [t for t in srfs if t[1] < f]
    before = [t for t in srfs if t[1] >= f]
    parts = []
    if past:
        parts.append(f"{_named(past)} is past its series resonance at {eng(f, 'Hz')} (inductive)" if len(past) == 1
                     else f"{_named(past)} are past their series resonances at {eng(f, 'Hz')} (inductive)")
    if before:
        parts.append(f"{_named(before)} has not reached its series resonance (capacitive)" if len(before) == 1
                     else f"{_named(before)} have not reached their series resonances (capacitive)")
    return "; ".join(parts) + "." if parts else "No capacitor group has a modelled series resonance."


def _named_refs(fix: str, decaps: list[Decap]) -> tuple[str, ...]:
    """Refs of every capacitor group the fix text names, without repeats."""
    return tuple(dict.fromkeys(ref for d in decaps if d.name in fix for ref in d.refs))


def pdn_findings(spec: RailSpec, r: PdnResult) -> list[Finding]:
    items: list[tuple[str, Finding]] = []
    zt = r.z_target
    m2, m3 = r.markers.get("M2"), r.markers.get("M3")
    fmax_fails = m2 is not None and m2[1] > zt
    srfs = [(d, s) for d in r.decaps if (s := _srf(d)) is not None]
    ivs = _intervals(r)
    for iv in ivs:  # one per interval over the target, in frequency order
        if iv.f >= r.f_max and fmax_fails:
            continue  # its worst point is f_max itself, which PDN-FMAX reports
        if eng(iv.lo, "Hz") == eng(iv.hi, "Hz"):
            why = (f"|Z| is {eng(iv.z, 'Ω')} at {eng(iv.f, 'Hz')}, over the {eng(zt, 'Ω')} target "
                   "(ripple budget / load step)")
        else:
            why = (f"|Z| is over the {eng(zt, 'Ω')} target (ripple budget / load step) from {_span(iv.lo, iv.hi)} and "
                   f"peaks at {eng(iv.z, 'Ω')} at {eng(iv.f, 'Hz')}")
        why += f", so a {spec.load_step_a:g} A load step produces more ripple than allowed."
        if iv.top and fmax_fails:
            why += f" The interval runs to the top of the band, {eng(r.f_max, 'Hz')}, where PDN-FMAX gives |Z|."
        fix = _band_fix(r, spec, iv.f, iv, srfs, points_to_fmax=fmax_fails)
        items.append(_make("PDN-TARGET", "fail", f"|Z| exceeds target {_where(iv.lo, iv.hi)}", why,
                           fix, eng(iv.z, "Ω"),
                           eng(zt, "Ω"), net=spec.net, f_hz=iv.f, parts=_named_refs(fix, r.decaps)))
    if fmax_fails:
        f, z = m2
        top = ivs[-1] if ivs and ivs[-1].top else _Interval(f, f, f, z, 0.0, math.inf, True)
        since = f" (over it from {eng(top.lo, 'Hz')} up)" if eng(top.lo, "Hz") != eng(f, "Hz") else ""
        if r.plane is not None:
            zc, zl = _cavity_abs(r, f), abs(_lumped(r, f))
            split = (f"The lumped network (VRM, capacitors, plane capacitance) contributes {eng(zl, 'Ω')} and "
                     f"the plane spreading between the capacitors and {_port(spec)}, in series with it, "
                     f"{eng(zc, 'Ω')} ({eng(zc / (2 * math.pi * f), 'H')}).")
        else:
            split = f"With no plane model, the lumped network (VRM and capacitors) sets it. {_lumped_state(srfs, f)}"
        why = (f"At the upper edge of the band, {eng(f, 'Hz')}, |Z| is {eng(z, 'Ω')} against the {eng(zt, 'Ω')} "
               f"target{since}. {split}")
        fix = _band_fix(r, spec, f, top, srfs)
        items.append(_make("PDN-FMAX", "fail", f"|Z| exceeds target at {eng(f, 'Hz')} (top of the band)", why,
                           fix, eng(z, "Ω"), eng(zt, "Ω"), net=spec.net, f_hz=f, parts=_named_refs(fix, r.decaps)))
    if m3 and m3[0] < r.f_max:
        f, z = m3
        size = f" ({r.plane.a * MM:.0f} x {r.plane.b * MM:.0f} mm plane)" if r.plane else ""
        side = (f" (longest side under {C0 / (2 * r.f_max * math.sqrt(r.plane.eps_r)) * MM:.0f} mm at εr "
                f"{r.plane.eps_r:.1f})" if r.plane else "")
        items.append(_make(
            "PDN-CAVITY", "warn", f"Plane cavity resonance at {eng(f, 'Hz')}",
            f"The power/ground plane pair{size} resonates at {eng(f, 'Hz')} with |Z| {eng(z, 'Ω')}, inside the "
            f"{eng(r.f_max, 'Hz')} band; the plane stops acting as a capacitor there and amplifies noise.",
            "Damp the mode: add power/ground via pairs (or stitch the reference planes together) and add damped "
            "(ESR-controlled) capacitors at the mode's antinode, near the plane's edge or corner. A thinner "
            "dielectric between the planes lowers the mode's peak |Z| and adds conductor-loss damping; the mode "
            f"frequency does not depend on the thickness. To put the first mode above {eng(r.f_max, 'Hz')}, the "
            f"plane must be smaller or split{side}: the mode sits at c / (2 · longest side · √εr).",
            eng(z, "Ω"), eng(zt, "Ω"), net=spec.net, f_hz=f))
    for d in r.decaps:
        if not d.confirmed:
            fields = ", ".join(d.unconfirmed_fields) or "model"
            items.append(_make(
                "MODEL-UNCONFIRMED", "warn", f"{d.name} model unconfirmed",
                f"{d.name} ({d.n} parts: {', '.join(d.refs)}) uses default or assumed values for {fields}, "
                "so impedance near its resonance is not trustworthy.",
                f"Confirm {fields} for {d.name} from the datasheet or vendor model (project decap table); the group "
                "is excluded from sign-off until then.", fields, "confirmed", net=spec.net, parts=tuple(d.refs)))
    if spec.computed_mount_l:  # switch off: findings exactly as before
        items += _loop_findings(spec, r) + _plane_finding(spec, r)
    return _finish(items)
