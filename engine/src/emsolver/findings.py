"""Findings: what is wrong with a solved rail, why it matters and what to change.

Generated once, here, from the solver results; the RPC returns them with the results and the
desktop app and the sign-off report only display them. `why` explains the mechanism, `fix`
names concrete places and parts taken from the result.

PDN findings on the plane model (PdnResult.model "2d", spec §10) work on its port matrix, never on the legacy
model's lumped node and rectangular cavity (no z_cavity, _z_total or plane_capacitance on that path):
- Z(f) is Z_in at the sign-off port (PdnResult.z_complex). Where the legacy model splits |Z| into the lumped network and
  the plane spreading in series, the plane model has no series split. It gives the elements alone (VRM, the capacitors'
  bodies: the elements network.z_elements attaches, and the plane capacitance of its cavities, in parallel as on an
  ideal board) and the board alone between them and the load (Z_in with every element shorted, Z_LL - Z_LE Z_EE^-1
  Z_EL: each part's pads and vias and the plane spreading): two limits of Z_in, not terms of it. The board alone needs
  Z_board at its frequency; without it, it is not computed and the text says so.
- "Add k parts" adds them next to the group's part with the lowest loop to the load (effectiveness' l_eff_h), in
  parallel with it: its element divided accordingly, Z_board unchanged (_GrownPlane). A row with l_eff_h None (no
  conductive path to the load in the plane model: capacitive coupling only) has no loop: it is never the best part,
  never in DECAP-FAR (flagged or among the nearest caps) and not in the HF fix's range of loops. Z_board comes from
  the run's cache entry (pdn.plane.run.curve_for: no plane solve); once the entry is gone the count is not computed
  and the fix says so. On a run swept with direct solves (curve_for's grid_only curve) the count is checked at the
  frequencies the run evaluated only, not refined between them, and the fix says so.
- DECAP-FAR: a decap part whose loop to the load (l_eff_h) is FAR_RATIO x or more the median of the FAR_NEAREST other
  parts nearest the load, where its place matters: its loop resonance lies where the rail is over or near its target
  (_far_findings).
- PDN-CAVITY: M3 is the plane model's first resonance at the load; the plane's size is its largest cavity's bounding
  box.
- PLANE-NOT-ADJACENT is given whatever the switch computed_mount_l (the switch is the legacy model's); DECAP-LOOP-HIGH
  is not (every part's mounting is in its loop to the load: DECAP-FAR).
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, replace
from functools import cached_property

import numpy as np

from .constants import C0, EPS0, PLATING_DEFAULT_M
from .dc.loading import DT_C, necks
from .dc.return_net import ReturnResult
from .dc.run import CU_THICKNESS_TOL, DcResult
from .model import Board
from .notes import CAUTION, Note
from .pdn.cavity import plane_capacitance, z_cavity
from .pdn.elements import Decap, z_decap, z_vrm
from .pdn.plane import run as plane_run
from .pdn.plane.direct import RHS_BYTES
from .pdn.plane.network import z_elements, z_in
from .pdn.plane.ports import Port
from .pdn.plane.threads import capped
from .pdn.run import MAX_REFINE_ROUNDS, PEAK_RTOL, PdnResult, _local_maxima, _z_total, plane_layers
from .pipeline import DEFAULT_VRM
from .project import RailSpec

MM = 1e3
MIL = 25.4e-6  # m
VIA_DT_C = 10.0
F_BULK_MAX = 1e6  # below: bulk capacitance and the VRM loop set |Z|
F_MID_MAX = 50e6  # above: mounting inductance and plane spreading set |Z|
SPREADING_SHARE = 0.5  # |Z_cavity| at the failing frequency from this share of Z_target on: name spreading as a lever
FAR_RATIO = 3.0  # DECAP-FAR: a part's loop to the load from this many times the median of the nearest parts' on
FAR_NEAREST = 3  # ... of this many other parts nearest the load
FAR_NEAR = 10 ** (-3 / 20)  # ... where the rail's |Z| is over this share of the target (3 dB under it) ...
FAR_WINDOW = 2 ** 0.5  # ... within this factor in f (half an octave) of the part's loop resonance
_SEV = ["fail", "warn", "info"]
_PREFIX = {"DC-DROP": "IR", "DC-BAND": "IR", "GND-RISE": "IR", "VIA-CURRENT": "VIA", "COPPER-CURRENT": "CU", "PDN-TARGET": "PDN", "PDN-FMAX": "PDN",
           "PDN-CAVITY": "PDN", "MODEL-UNCONFIRMED": "MODEL", "GND-RISE-COMBINED": "GND", "DECAP-LOOP-HIGH": "PDN",
           "PLANE-NOT-ADJACENT": "PDN", "ZONE-FILL": "FILL", "DECAP-FAR": "PDN", "PDN-FULLWAVE": "PDN",
           "TREE-HEADROOM": "TREE", "TREE-RISE": "TREE",
           **{r: "SI" for r in ("SI-IMPEDANCE", "SI-SKEW", "SI-MATCH", "SI-PLANE", "SI-PLANE-CHANGE", "SI-OPEN", "SI-FAB",
                                "SI-NEIGHBOUR", "SI-OVERLAP", "SI-FOLD", "SI-POWER-REF", "SI-STUB")}}
_PREFIXES = [(1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"), (1e-6, "µ"), (1e-9, "n"), (1e-12, "p")]


@dataclass(frozen=True)
class Finding:
    id: str  # "IR-001", "PDN-001", ...: rule prefix + running number per result
    severity: str  # "fail" | "warn" | "info"
    rule: str  # "DC-DROP" | "DC-BAND" | "GND-RISE" | "GND-RISE-COMBINED" | "VIA-CURRENT" | "COPPER-CURRENT" | "PDN-TARGET" | "PDN-FMAX" | "PDN-CAVITY" | "MODEL-UNCONFIRMED" | "DECAP-LOOP-HIGH" | "DECAP-FAR" | "PLANE-NOT-ADJACENT" | "ZONE-FILL" | "PDN-FULLWAVE" | "TREE-HEADROOM" | "TREE-RISE" | "SI-..." (si/judge.py)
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
    """Per load: rail drop + GND rise from this rail's own return; None with the switch off or no return result. Of a rail
    solved in the power tree: the worst case of each load, whatever the switch."""
    if dc.tree is not None:
        return {ref: x.total_v for ref, x in dc.tree.loads.items()}
    if not spec.gnd_in_budget or ret is None:
        return None
    return {ref: v + ret.load_rise_v[ref] for ref, v in dc.solution.load_drops.items()}


def budget_passed(dc: DcResult, mode: str, totals: dict[str, float] | None) -> bool | None:
    """The DC budget check of the mode: the rail's own with "rail"; with "rail+return" every load's total within
    the budget, False when the rail drop alone already exceeds it (the rise only adds), else None (not evaluated)
    while there is no return result. Of a rail solved in the power tree: the tree's own check (RailOutcome.passed)."""
    if dc.tree is not None:
        return dc.passed
    if mode == RAIL:
        return dc.passed
    if dc.passed is False:
        return False
    if totals is None or dc.budget_v is None:
        return None
    return all(v <= dc.budget_v for v in totals.values())


def dc_findings(board: Board, spec: RailSpec, r: DcResult, ret: ReturnResult | None = None) -> list[Finding]:
    """Findings of the rail's DC result. With the switch gnd_in_budget on and a return result `ret`, also GND-RISE
    per load and VIA-CURRENT on the return's vias; with the switch off `ret` is not used (today's findings). A rail solved
    in the power tree has its own (power.findings.tree_findings)."""
    if r.tree is not None:
        from .power.findings import tree_findings
        return tree_findings(board, spec, r, ret)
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
    items += _via_current(board, s.vias) + _copper_current(board, s, spec.net)
    if totals is not None:
        g = ret.dc.solution
        items += _via_current(board, g.vias, " (return)") + _copper_current(board, g, spec.ref_net, " (return)")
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
    if totals is None or r.budget_v is None or not totals or r.tree is not None:  # the tree's result carries its own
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


NECK_MAX = 10  # COPPER-CURRENT findings per net


def _copper_current(board: Board, s, net: str, tag: str = "") -> list[tuple[str, Finding]]:
    """COPPER-CURRENT per neck of the solution's net that carries more than IPC-2221 allows its width (dc.loading), the
    NECK_MAX worst; `tag` marks the title."""
    found = necks(board, s)
    items = []
    for k, n in enumerate(found[:NECK_MAX]):
        at = (n.x * MM, n.y * MM)
        rest = (f" {len(found) - NECK_MAX} more places on this net are over their limit: see the current map."
                if k == NECK_MAX - 1 and len(found) > NECK_MAX else "")
        items.append(_make(
            "COPPER-CURRENT", "warn", f"Narrow copper over its current limit on {n.layer}{tag}",
            f"The copper of {net} on {n.layer} at {_pt(*at)} is {n.width * MM:.2f} mm wide and carries {eng(n.current, 'A')}; "
            f"IPC-2221 allows {eng(n.limit, 'A')} for a {DT_C:g} K rise. That rule is for long tracks: a neck of a few "
            f"millimetres between wide copper runs cooler.{rest}",
            f"Widen it to {math.ceil(n.needed * MM * 20) / 20:.2f} mm, or put copper in parallel on another layer with vias at both ends.",
            eng(n.current, "A"), eng(n.limit, "A"), net=net, layer=n.layer, at_mm=at))
    return items


def current_findings(board: Board, s, net: str, tag: str = "") -> list[Finding]:
    """VIA-CURRENT and COPPER-CURRENT of one solved net: a net of the power tree that is no rail of the project."""
    return _finish(_via_current(board, s.vias, tag) + _copper_current(board, s, net, tag))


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


def _body_esl(d: Decap) -> float:
    """The ESL of one part of group d as the plane model attaches it (network.z_elements on the groups of
    pdn.plane.run._element_decaps): its body ESL, else (a typed total ESL) the total."""
    return d.esl_body if d.esl_body is not None else d.esl


_NO_MATRIX = "the plane model's port matrix of this run is no longer cached (solve the rail again for it)"


class _Plane2d:
    """What the findings use of a plane-model result r (model "2d"): Z_in at the sign-off port (r.z_complex), the
    elements at its kept ports (network.z_elements on r.ports, r.decaps, r.vrm: no Z_board needed), the plane
    capacitance of its cavities, the effectiveness rows, and its curve from the cache (pdn.plane.run.curve_for, looked
    up when first needed; None once the entry is gone; grid_only on a run swept with direct solves: Z_board only at
    the frequencies the run evaluated)."""

    def __init__(self, spec: RailSpec, r: PdnResult):
        self.spec, self.r = spec, r
        self.ports = [Port(p["name"], p["kind"], p["ref"], (p["xy_mm"][0] / MM, p["xy_mm"][1] / MM), p["layer"], (),
                           (), ()) for p in r.ports]  # kind and ref are what z_elements reads
        self.c_plane = sum(EPS0 * c["eps_r"] * c["area"] / c["d"] for c in r.cavities)

    @cached_property
    def curve(self):
        return plane_run.curve_for(self.r, _port(self.spec))

    def curve_port(self, ref: str) -> int:
        """The index of ref's port in the curve's ports (Z_board's order)."""
        return next(i for i, p in enumerate(self.curve.ports) if p.ref == ref)

    def best_part(self, d: Decap) -> dict | None:
        """The effectiveness row of group d's part with the lowest loop to the load (None: no part of d in Z_board with
        a loop to the load, l_eff_h None being no conductive path, or d has no part)."""
        rows = [e for e in _looped(self.r.effectiveness) if e["ref"] in d.refs]
        return min(rows, key=lambda e: e["l_eff_h"]) if rows and d.n > 0 else None

    def z_in(self, f: float) -> complex:
        """Z_in at the load at f: the result's own value where f is on its grid (f_max is), else from the curve where
        it has Z_board at f, else that of the nearest grid point."""
        r = self.r
        i = np.flatnonzero(r.f == f)
        if i.size:
            return complex(r.z_complex[i[0]])
        if self.curve is not None and self.curve.at_hand(np.array([f]))[0]:
            with capped():
                return complex(self.curve(np.array([f]), 1.0, 1.0, 1.0)[0])
        return complex(r.z_complex[int(np.argmin(np.abs(np.log(r.f / f))))])

    def _elements(self, f: float) -> np.ndarray:
        return z_elements(np.array([f]), self.ports, self.r.decaps, self.r.vrm or DEFAULT_VRM)[0]

    def lumped(self, f: float) -> complex:
        """The elements in parallel (VRM, capacitors, plane capacitance): Z_in without the board between them."""
        z = self._elements(f)
        return complex(1.0 / (np.sum(1.0 / z[np.isfinite(z)]) + 2j * math.pi * f * self.c_plane))

    def board(self, f: float) -> complex | None:
        """The board alone between the elements and the load at f (each part's pads and vias, the plane spreading): Z_in
        at the load with every element shorted, Z_LL - Z_LE Z_EE^-1 Z_EL (E: the curve's ports with an element). Not a
        term of Z_in in series with lumped (module docstring). None without Z_board at f (no_board says why)."""
        c, fa = self.curve, np.array([f])
        if c is None or not c.at_hand(fa)[0]:
            return None
        with capped():
            zb = c.zb(fa, 1.0)
        z_el = z_elements(fa, c.ports, c.decaps, c.vrm)
        return complex(z_in(zb, np.where(np.isfinite(z_el), 0j, z_el), c.load)[0])

    def no_board(self, f: float) -> str:
        """Why board(f) is None."""
        if self.curve is None:
            return _NO_MATRIX
        return (f"this run's plane model was swept with direct solves and has no port matrix at {eng(f, 'Hz')} (the "
                "findings run no plane solve)")

    def group_y(self, d: Decap, f: float) -> complex:
        """The admittance of group d's elements at f: at its parts' ports, or (a bank with no part) at the VRM port."""
        z = self._elements(f)
        if d.refs:
            return complex(sum(1.0 / z[i] for i, p in enumerate(self.ports) if p.ref in d.refs and np.isfinite(z[i])))
        if d.n > 0 and any(p.kind == "vrm" for p in self.ports):
            return complex(1.0 / z_decap(d, np.array([f]))[0])
        return 0j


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
    computed once per frequency (_columns: one array per term, kept in frequency order)."""

    def __init__(self, r: PdnResult, d: Decap):
        self.r, self.d = r, d
        self.f = np.empty(0)
        self.cols: tuple[np.ndarray, ...] = ()
        self.base = np.empty(0, bool)  # a point of the result's grid (or f_max), not added by refining
        self.add(np.append(r.f, r.f_max), base=True)  # f_max itself: M2 is taken there

    def _columns(self, f: np.ndarray) -> tuple[np.ndarray, ...]:
        """(y0, y1, zc) at f: the lumped node's admittance as solved, one part of d's, the series cavity term."""
        r = self.r
        y0 = 1.0 / z_vrm(r.vrm or DEFAULT_VRM, f)
        for x in r.decaps:
            y0 = y0 + 1.0 / z_decap(x, f)
        zc = np.zeros(f.size, complex)
        if r.plane is not None:
            y0 = y0 + 2j * np.pi * f * plane_capacitance(r.plane)
            zc = z_cavity(r.plane, f)
        y1 = 1.0 / z_decap(replace(self.d, n=1, mounts=()), f)  # one part (split ESL: the group's effective ESL)
        return y0, y1, zc

    def add(self, f: np.ndarray, base: bool = False) -> None:
        f = np.setdiff1d(np.asarray(f, dtype=np.float64), self.f)
        if not f.size:
            return
        new = self._columns(f)
        order = np.argsort(np.concatenate([self.f, f]))
        self.f = np.concatenate([self.f, f])[order]
        self.cols = tuple(np.concatenate([a, b])[order] for a, b in
                          zip(self.cols or (np.empty(0, complex),) * len(new), new))
        self.base = np.concatenate([self.base, np.full(f.size, base)])[order]

    def z(self, k) -> np.ndarray:
        """|Z| with k more parts: shape (F,) for a scalar k, (K, F) for K values of k."""
        y0, y1, zc = self.cols
        k = np.asarray(k, dtype=np.float64)[..., None]
        return np.abs(1.0 / (y0 + k * y1) + zc)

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


class _GrownPlane(_Grown):
    """_Grown on the plane model: |Z_in| at the load with k more parts of group d at the port `port` (an index into
    curve.ports, curve from pdn.plane.run.curve_for: the group's part with the lowest loop to the load), in parallel
    with the part there: its element, n_p = d.n / len(d.refs) parts (network.z_elements), becomes n_p + k of them,
    Z_board unchanged. With M = Z_EE + Z_el (E: the ports with an element, the load excluded), v = M^-1 Z_EL,
    w = M^-1 e_p and delta the change of p's element, Z_in(k) = Z_in + delta (Z_LE w) v_p / (1 + delta w_p)
    (Sherman-Morrison), so only Z_in, (Z_LE w) v_p, w_p and p's element are kept per frequency. On a grid_only curve
    (a run swept with direct solves) only the frequencies it holds join the grid, and no peak is refined."""

    def __init__(self, r: PdnResult, d: Decap, curve, port: int):
        self.curve, self.port = curve, port
        self.n_p = d.n / len(d.refs)
        super().__init__(r, d)

    def add(self, f: np.ndarray, base: bool = False) -> None:
        f = np.asarray(f, dtype=np.float64)
        super().add(f[self.curve.at_hand(f)], base)

    def refine(self, k: int) -> None:
        if not self.curve.grid_only:
            super().refine(k)

    def _columns(self, f: np.ndarray) -> tuple[np.ndarray, ...]:
        """(Z_in, (Z_LE w) v_p, w_p, z_p) at f (class docstring)."""
        c, p = self.curve, self.port
        with capped():
            zb = c.zb(f, 1.0)
        z_el = z_elements(f, c.ports, c.decaps, c.vrm)
        e = np.flatnonzero(np.isfinite(z_el).all(axis=0))
        e = e[e != c.load]
        j = int(np.flatnonzero(e == p)[0])
        zin, ab, wp = zb[:, c.load, c.load].copy(), np.zeros(len(f), complex), np.zeros(len(f), complex)
        step = max(1, RHS_BYTES // (16 * len(e) * (len(e) + 2)))
        for a in range(0, len(f), step):
            fs = slice(a, min(a + step, len(f)))
            m = zb[fs][:, e[:, None], e] + z_el[fs][:, e][:, :, None] * np.eye(len(e))
            rhs = np.zeros((len(m), len(e), 2), complex)
            rhs[:, :, 0], rhs[:, j, 1] = zb[fs][:, e, c.load], 1.0
            x = np.linalg.solve(m, rhs)
            row = zb[fs][:, c.load, e]
            zin[fs] -= np.einsum("fe,fe->f", row, x[..., 0])
            ab[fs] = np.einsum("fe,fe->f", row, x[..., 1]) * x[:, j, 0]
            wp[fs] = x[:, j, 1]
        return zin, ab, wp, z_el[:, p]

    def z(self, k) -> np.ndarray:
        zin, ab, wp, zp = self.cols
        k = np.asarray(k, dtype=np.float64)[..., None]
        delta = -zp * k / (self.n_p + k)
        return np.abs(zin + delta * ab / (1 + delta * wp))


def _count_fix(r: PdnResult, spec: RailSpec, f: float, d: Decap, iv: _Interval, points_to_fmax: bool,
               pm: _Plane2d | None = None) -> str:
    """1-50 MHz: the smallest count of group d (series resonance nearest f) for which the model meets
    Z_target over the whole band up to f_max. If no count up to max(100, 10 n) does, the smallest count
    that removes the interval iv without creating a violation anywhere else up to f_max; if none does,
    the levers that remain. On the plane model (pm) the parts are added next to the group's best-placed part
    (_GrownPlane); without its port matrix (the cache entry gone) the count is not computed and the fix says so; on a
    run swept with direct solves it is checked at the run's frequencies only (_grid_note). The spreading lever is the
    board alone there (_Plane2d.board), not computed without Z_board at f (and said so)."""
    zt, cap = r.z_target, max(100, 10 * d.n)
    group = f"{d.name} ({d.n} fitted, series resonance {eng(_srf(d), 'Hz')}, nearest to {eng(f, 'Hz')})"
    g, where, missing = None, "", None
    if pm is None:
        g = _Grown(r, d)
    else:
        best = pm.best_part(d)
        if best is not None:
            where = (f" next to {best['ref']}, its part with the lowest loop to {_port(spec)} "
                     f"({eng(best['l_eff_h'], 'H')})")
        if best is None and any(e["ref"] in d.refs for e in r.effectiveness):
            missing = f"none of its parts has a conductive path to {_port(spec)} in the plane model (see the warnings)"
        elif best is None:
            missing = "none of its parts is in the plane model's port matrix (see the warnings)"
        elif pm.curve is None:
            missing = _NO_MATRIX
        else:
            g = _GrownPlane(r, d, pm.curve, pm.curve_port(best["ref"]))
    if g is None:
        text = f"The count of {group} that would meet the {eng(zt, 'Ω')} target is not computed: {missing}."
        if where:
            text += f" Add them{where}."
    else:
        k, whole = g.search(cap, iv.below, iv.above)
        if whole:
            fw, zw = g.band_worst(k)
            return (f"Add {k} more of {group}{where}: with {d.n + k} parts the model meets the {eng(zt, 'Ω')} target "
                    f"over the whole band up to {eng(r.f_max, 'Hz')} (worst {eng(zw, 'Ω')} at {eng(fw, 'Hz')})."
                    f"{_grid_note(g, 'This count is')}{_unconfirmed_note(d, 'This count')}")
        if k is not None:
            left = g.over_ranges(k)
            rest = "stays over the target (see its finding)" if len(left) == 1 else \
                "stay over the target (see their findings)"
            return (f"Add {k} more of {group}{where}: with {d.n + k} parts the model removes the "
                    f"{_span(iv.lo, iv.hi)} violation without creating new ones; "
                    f"{_join([_span(a, b) for a, b in left])} {rest}.{_grid_note(g, 'This count is')}"
                    f"{_unconfirmed_note(d, 'This count')}")
        text = (f"Adding more of {group}{where}{',' if where else ''} alone does not remove this interval without "
                f"creating new violations: with each count from 1 to {cap} more, part of {_span(iv.lo, iv.hi)} stays "
                f"over the {eng(zt, 'Ω')} target or |Z| goes over it at frequencies where it is under it now."
                f"{_grid_note(g, 'These counts are')}")
    levers = [f"add capacitors of another value with their series resonance near {eng(f, 'Hz')}"]
    if _is_peak(r, f):
        levers.append("damp the peak with controlled-ESR capacitors (more ESR lowers an anti-resonance peak and "
                      "raises the minima next to it)")
    elif (pm.z_in(f) if pm is not None else _lumped(r, f)).imag > 0:  # a band edge where |Z| rises through inductance
        levers.append(f"lower the capacitors' mounting inductance (closer to {_port(spec)}, via-in-pad, shorter, "
                      "wider vias)")
    unknown = ""
    if pm is None:
        zc = _cavity_abs(r, f)
    else:
        alone = pm.board(f)
        zc = None if alone is None else abs(alone)
        if alone is None:
            why = pm.no_board(f)
            unknown = (f" The board alone between the capacitors and {_port(spec)} (their pads and vias, the plane "
                       f"spreading) is not computed{' either' if why in text else f': {why}'}.")
    if zc is not None and zc >= SPREADING_SHARE * zt:
        share = "at or over the target" if zc >= zt else f"{zc / zt * 100:.0f} % of the target"
        if pm is not None:
            levers.append(f"reduce the board between the capacitors and {_port(spec)} (their pads and vias, the plane "
                          f"spreading), which alone (every capacitor and the VRM shorted) gives {eng(zc, 'Ω')} at "
                          f"{eng(f, 'Hz')} ({share}): move them closer to {_port(spec)}, "
                          f"{_spreading_levers(_port(spec))}")
        else:
            levers.append(f"reduce the plane spreading between the capacitors and {_port(spec)}, which alone gives "
                          f"{eng(zc, 'Ω')} at {eng(f, 'Hz')} ({share}): {_spreading_levers(_port(spec))}")
    top = (f" This interval runs to the top of the band: PDN-FMAX gives what sets |Z| at {eng(r.f_max, 'Hz')}."
           if iv.top and points_to_fmax else "")
    return f"{text} Other levers: {'; '.join(levers)}.{unknown}{top}{_unconfirmed_note(d, 'This check')}"


def _grid_note(g: _Grown, what: str) -> str:
    """On a run swept with direct solves (a grid_only curve) the sentence saying that `what` ("This count is") is
    checked at the sweep's frequencies only; else ""."""
    if not (isinstance(g, _GrownPlane) and g.curve.grid_only):
        return ""
    return (f" {what} checked at the sweep's frequencies only: this run's plane model was swept with direct solves, "
            "and the findings run no plane solve between them.")


def _hf_fix(r: PdnResult, spec: RailSpec, f: float, pm: _Plane2d | None = None) -> str:
    """Above 50 MHz: the capacitors' mounting inductance and the plane spreading, in series, each with its
    numbers, against the inductance the target allows (on the plane model: _hf_fix_plane)."""
    if pm is not None:
        return _hf_fix_plane(r, spec, f, pm)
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


def _hf_fix_plane(r: PdnResult, spec: RailSpec, f: float, pm: _Plane2d) -> str:
    """_hf_fix on the plane model: Z_in at the load, the elements alone (in parallel: the capacitors' bodies, the VRM,
    the plane capacitance) and the board alone between them and the load (every element shorted; module docstring),
    each with its numbers, and the capacitors' loops to the load (effectiveness), against the inductance the target
    allows. The board alone is not computed without Z_board at f (and said so)."""
    port, zt, w = _port(spec), r.z_target, 2 * math.pi * f
    zin, zl, zc = pm.z_in(f), pm.lumped(f), pm.board(f)
    l_max = zt / w
    text = (f"Above 50 MHz inductance sets |Z|: the {eng(zt, 'Ω')} target allows ≤ {eng(l_max, 'H')} in total at "
            f"{eng(f, 'Hz')}. In the plane model |Z_in| at {port} is {eng(abs(zin), 'Ω')} ({_inductive(zin, w)}).")
    groups = [d for d in r.decaps if pm.group_y(d, f) != 0]
    if groups:
        top = max(groups, key=lambda d: abs(pm.group_y(d, f)))
        esl = _body_esl(top)
        ceff = top.c * top.derate
        srf = 1 / (2 * math.pi * math.sqrt(esl * ceff)) if ceff > 0 and esl > 0 else None
        below = (f"; below its series resonance ({eng(srf, 'Hz')}), so capacitive here"
                 if srf is not None and srf > f else "")
        unconf = (" (unconfirmed)" if not top.confirmed and any(k in (top.unconfirmed_fields or ("esl",))
                                                                for k in ("esl", "esl_body")) else "")
        text += (f" The capacitors' bodies: the elements (VRM, capacitors, plane capacitance) in parallel give "
                 f"{eng(abs(zl), 'Ω')} ({_inductive(zl, w)}); of the capacitors {top.name} carries the largest share "
                 f"({top.n} × {eng(esl, 'H')} body ESL{unconf}, {eng(esl / top.n, 'H')} in parallel{below}). Lower "
                 "it: lower-ESL packages (reverse-geometry or 3-terminal).")
    else:
        text += (f" No decoupling capacitors are modelled: the VRM and plane capacitance give {eng(abs(zl), 'Ω')} "
                 f"({_inductive(zl, w)}). Add small ceramic capacitors close to {port} with low mounting "
                 "inductance (via-in-pad, short wide vias).")
    if zc is not None:
        text += (f" The board alone between the capacitors and {port} (Z_in with every element shorted): "
                 f"{eng(abs(zc), 'Ω')} ({_inductive(zc, w)}): each capacitor's pads and vias and the plane spreading "
                 f"to {port}'s vias (the plane model's port matrix).")
    else:
        text += (f" The board alone between the capacitors and {port} (each capacitor's pads and vias, the plane "
                 f"spreading) is not computed: {pm.no_board(f)}.")
    looped = _looped(r.effectiveness)
    if looped:
        lo = min(looped, key=lambda e: e["l_eff_h"])
        hi = max(looped, key=lambda e: e["l_eff_h"])
        text += (f" The capacitors' loops to {port} run from {eng(lo['l_eff_h'], 'H')} ({lo['ref']}, "
                 f"{lo['dist_mm']:.0f} mm away) to {eng(hi['l_eff_h'], 'H')} ({hi['ref']}, {hi['dist_mm']:.0f} mm).")
    text += (f" Lower it: place the capacitors closer to {port}, use via-in-pad and shorter, wider capacitor vias; "
             f"{_spreading_levers(port)}.")
    over_l, over_c = zl.imag / w > l_max, zc is not None and zc.imag / w > l_max
    if over_l and over_c:
        text += f" Both parts are inductive and each alone is over {eng(l_max, 'H')}, so both must come down."
    elif over_l or over_c:
        part, other = ("The bodies' part", zc) if over_l else ("The board's part", zl)
        text += (f" {part} alone is over {eng(l_max, 'H')}"
                 + (", so it must come down." if other is not None and other.imag >= 0 else "."))
    elif zl.imag > 0 and zc is not None and zc.imag > 0 and zin.imag / w > l_max:
        text += (f" Neither part alone is over {eng(l_max, 'H')}, but together they are "
                 f"({eng(zin.imag / w, 'H')}): lower either or both.")
    return text


def _band_fix(r: PdnResult, spec: RailSpec, f: float, iv: _Interval, srfs: list[tuple[Decap, float]],
              points_to_fmax: bool = False, pm: _Plane2d | None = None) -> str:
    """Fix text for |Z| over target at f, the worst point of interval iv, by frequency band: <1 MHz bulk
    capacitance and VRM loop, 1-50 MHz part count (model checked over the whole band), >50 MHz mounting
    inductance and spreading. pm: the plane model's view of r (model "2d"), None for the legacy model."""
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
        return _count_fix(r, spec, f, d, iv, points_to_fmax, pm)
    return _hf_fix(r, spec, f, pm)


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


def _looped(rows: list[dict]) -> list[dict]:
    """The effectiveness rows with a loop to the load (l_eff_h not None: network.effectiveness gives None to a part
    with no conductive path to it in the plane model)."""
    return [e for e in rows if e["l_eff_h"] is not None]


def _far_findings(spec: RailSpec, r: PdnResult) -> list[tuple[str, Finding]]:
    """DECAP-FAR (plane model): a decap part whose loop to the load (effectiveness' l_eff_h) is FAR_RATIO x or more
    the median of the FAR_NEAREST other parts nearest the load (by distance; none with no other part), and only where
    its place matters (final review I3, M14.2): its loop resonance as the load sees it, 1 / (2 pi sqrt((l_eff + its
    body ESL) C derate)), at most f_max and within FAR_WINDOW of where the rail's |Z| (the sign-off curve) is over
    FAR_NEAR x the target. The loop decides what a part does around and above that resonance; far from where the rail
    is near its target, moving the part changes nothing that matters. So a bulk part beside the VRM, whose loop
    resonates below a few MHz where the VRM and the bulk keep |Z| low, is not told to move next to the load, while a
    100 nF part far from the load is, where the rail is over its target near its resonance. Chosen over comparing
    only within a value group, which would still flag the farther of two bulk parts wherever the rail stands and
    never a lone far part among others of other values."""
    port = _port(spec)
    at = {p["ref"]: p["xy_mm"] for p in r.ports}
    group = {ref: d for d in r.decaps for ref in d.refs}
    band = r.f <= r.f_max * (1 + 1e-12)
    items = []
    looped = _looped(r.effectiveness)  # a part with no conductive path to the load has no loop (module docstring)
    for e in looped:
        near = sorted((x for x in looped if x is not e), key=lambda x: x["dist_mm"])[:FAR_NEAREST]
        if not near:
            continue
        median, l = float(np.median([x["l_eff_h"] for x in near])), e["l_eff_h"]
        if not (median > 0 and l >= FAR_RATIO * median):
            continue
        ref = e["ref"]
        d = group.get(ref)
        ceff = 0.0 if d is None else d.c * d.derate
        if not (ceff > 0 and l > 0):
            continue
        f_e = 1 / (2 * math.pi * math.sqrt((l + (d.esl_body if d.esl_body is not None else d.esl)) * ceff))
        window = band & (r.f >= f_e / FAR_WINDOW) & (r.f <= f_e * FAR_WINDOW)
        z_e = float(r.z[window].max()) if f_e <= r.f_max and window.any() else 0.0
        if z_e < FAR_NEAR * r.z_target:
            continue
        why = (f"{ref} is {e['dist_mm']:.0f} mm from {port}: its loop to {port} is {eng(l, 'H')}, {l / median:.0f}× "
               f"the nearest caps. The loop runs from {port}'s pads through its vias, the planes and {ref}'s vias to "
               f"{ref}'s pads (L_eff of the plane model's port matrix at 1 MHz); above its series resonance a "
               f"capacitor decouples {port} only through it, so {ref} does little there. Its place matters here: its "
               f"loop resonates with its {eng(d.c, 'F')} at {eng(f_e, 'Hz')}, where |Z| reaches {eng(z_e, 'Ω')} "
               f"against the {eng(r.z_target, 'Ω')} target.")
        xy = at.get(ref)
        items.append(_make("DECAP-FAR", "warn", f"{ref}'s loop to {port} is high", why,
                           f"Move it closer or add vias at {port}.", eng(l, "H"),
                           f"{FAR_RATIO:g} × {eng(median, 'H')}", net=spec.net,
                           at_mm=(float(xy[0]), float(xy[1])) if xy else None, parts=(ref,)))
    return items


def pdn_findings(spec: RailSpec, r: PdnResult) -> list[Finding]:
    """The rail's PDN findings: on the legacy model's lumped node and cavity, or (r.model "2d") on the plane model's
    port matrix (module docstring)."""
    items: list[tuple[str, Finding]] = []
    pm = _Plane2d(spec, r) if r.model == "2d" else None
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
        fix = _band_fix(r, spec, iv.f, iv, srfs, points_to_fmax=fmax_fails, pm=pm)
        items.append(_make("PDN-TARGET", "fail", f"|Z| exceeds target {_where(iv.lo, iv.hi)}", why,
                           fix, eng(iv.z, "Ω"),
                           eng(zt, "Ω"), net=spec.net, f_hz=iv.f, parts=_named_refs(fix, r.decaps)))
    if fmax_fails:
        f, z = m2
        top = ivs[-1] if ivs and ivs[-1].top else _Interval(f, f, f, z, 0.0, math.inf, True)
        since = f" (over it from {eng(top.lo, 'Hz')} up)" if eng(top.lo, "Hz") != eng(f, "Hz") else ""
        if pm is not None:
            zl, zc = pm.lumped(f), pm.board(f)
            split = (f"In the plane model the elements alone (VRM, capacitor bodies and plane capacitance in parallel, "
                     f"as on an ideal board) give {eng(abs(zl), 'Ω')}")
            if zc is not None:
                split += (f", and the board alone between the capacitors and {_port(spec)} (their pads and vias, the "
                          f"plane spreading: Z_in with every element shorted) {eng(abs(zc), 'Ω')} "
                          f"({_inductive(zc, 2 * math.pi * f)}); they are two limits of Z_in, not terms in series.")
            else:
                split += (f"; the board alone between the capacitors and {_port(spec)} is not computed: "
                          f"{pm.no_board(f)}.")
        elif r.plane is not None:
            zc, zl = _cavity_abs(r, f), abs(_lumped(r, f))
            split = (f"The lumped network (VRM, capacitors, plane capacitance) contributes {eng(zl, 'Ω')} and "
                     f"the plane spreading between the capacitors and {_port(spec)}, in series with it, "
                     f"{eng(zc, 'Ω')} ({eng(zc / (2 * math.pi * f), 'H')}).")
        else:
            split = f"With no plane model, the lumped network (VRM and capacitors) sets it. {_lumped_state(srfs, f)}"
        why = (f"At the upper edge of the band, {eng(f, 'Hz')}, |Z| is {eng(z, 'Ω')} against the {eng(zt, 'Ω')} "
               f"target{since}. {split}")
        fix = _band_fix(r, spec, f, top, srfs, pm=pm)
        items.append(_make("PDN-FMAX", "fail", f"|Z| exceeds target at {eng(f, 'Hz')} (top of the band)", why,
                           fix, eng(z, "Ω"), eng(zt, "Ω"), net=spec.net, f_hz=f, parts=_named_refs(fix, r.decaps)))
    if m3 and m3[0] < r.f_max:
        f, z = m3
        if pm is not None and r.cavities:  # the plane model's largest cavity, its bounding box
            c = max(r.cavities, key=lambda c: c["area"])
            x0, y0, x1, y1 = c["bbox"]
            a, b, eps = x1 - x0, y1 - y0, c["eps_r"]
        elif pm is None and r.plane:
            a, b, eps = r.plane.a, r.plane.b, r.plane.eps_r
        else:
            a = None
        size = f" ({a * MM:.0f} x {b * MM:.0f} mm plane)" if a is not None else ""
        side = (f" (longest side under {C0 / (2 * r.f_max * math.sqrt(eps)) * MM:.0f} mm at εr "
                f"{eps:.1f})" if a is not None else "")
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
    if pm is not None:  # the plane model always computes the mounting (the switch is the legacy model's)
        items += _far_findings(spec, r) + _plane_finding(spec, r)
    elif spec.computed_mount_l:  # switch off: findings exactly as before
        items += _loop_findings(spec, r) + _plane_finding(spec, r)
    items += _fullwave_finding(spec, r)
    return _finish(items)


def _fullwave_finding(spec: RailSpec, r: PdnResult) -> list[tuple[str, Finding]]:
    """PDN-FULLWAVE (spec §6.6, §7.3): a current full-wave check that disagrees with the 2D plane model, a WARN with the
    frequency and the size of the actual disagreement and the likely causes in §6.6's order (compare.py). Its
    headline (title, value, limit, f_hz) is the rule that failed: the worst resonance (its 2D frequency, its % shift
    against the resonance limit; a resonance one model has not leads), or |Z| off the resonances (dB, at its
    frequency); when both fail, the larger violation relative to its limit, the text stating both. A full check signs
    off with the worse of the two; a quick check does not, and the fix says to run the full check. A stale check, or
    one not compared (an empty band: a CAUTION on the run), never gives one."""
    fw = r.fullwave
    c = None if fw is None or fw.get("stale") else fw.get("comparison")
    if not c or c.get("passed") or c.get("compared") is False:
        return []
    f, db = float(c["at_hz"]), float(c["max_db"])
    db_failed = db > c["db_tol"]
    moved = [(a, b, x) for a, b, x in c.get("peaks", []) if x is None or abs(x) > c["peak_tol"]]

    def one(a, b, x):
        if a is None:
            return f"a full-wave resonance at {eng(b, 'Hz')} the 2D model has not"
        if b is None:
            return f"a 2D resonance at {eng(a, 'Hz')} the full-wave has not"
        return f"the resonance at {eng(a, 'Hz')} (2D) is at {eng(b, 'Hz')} full-wave, {x * 100:+.1f} %"

    worst = max(moved, key=lambda m: math.inf if m[2] is None else abs(m[2])) if moved else None
    peak_ratio = (math.inf if worst[2] is None else abs(worst[2]) / c["peak_tol"]) if worst else 0.0
    db_ratio = db / c["db_tol"] if db_failed else 0.0
    dbs = (f"off the resonances |Z| differs by {db:.1f} dB at {eng(f, 'Hz')} ({c['worst'] or 'Z_in'}; limit "
           f"{c['db_tol']:g} dB" + (")" if db_failed else ", within it)"))
    peaks = (f"resonance frequencies differ by more than {c['peak_tol'] * 100:g} %: " + "; ".join(one(*m) for m in moved)
             if moved else f"the resonance frequencies agree within {c['peak_tol'] * 100:g} %")
    full = fw["mode"] == "full"
    lead_peak = worst is not None and peak_ratio >= db_ratio
    what = f"{peaks}; {dbs}" if lead_peak else f"{dbs}; {peaks}"
    why = (f"The full-wave {'full' if full else 'quick'} check (openEMS, from f_lo {eng(fw['f_lo'], 'Hz')}) "
           f"disagrees with the 2D plane model: {what}. Likely causes, most likely first: " + "; ".join(c["causes"])
           + ".")
    if full:
        why += " The sign-off curve is the worse of the two from f_lo up."
        fix = ("Check the causes named, most likely first; the verdict already uses the worse of the two curves, so a "
               "pass stands on both models.")
    else:
        fix = ("Run the full check (every port excited): with it the sign-off curve is the worse of the two models "
               "from f_lo up; until then the 2D curve alone signs off. Then check the causes named.")
    if lead_peak:
        a, b, x = worst
        at = a if a is not None else b
        if x is None:
            title = (f"Full-wave and 2D disagree: a resonance at {eng(at, 'Hz')} "
                     + ("only the full-wave has" if a is None else "only the 2D model has"))
            value = "no partner"
        else:
            title = f"Full-wave and 2D disagree on the resonance at {eng(at, 'Hz')}"
            value = f"{x * 100:+.1f} %"
        return [_make("PDN-FULLWAVE", "warn", title, why, fix, value, f"{c['peak_tol'] * 100:g} %", net=spec.net,
                      f_hz=at)]
    return [_make("PDN-FULLWAVE", "warn", f"Full-wave and 2D disagree at {eng(f, 'Hz')}", why, fix, f"{db:.1f} dB",
                  f"{c['db_tol']:g} dB", net=spec.net, f_hz=f)]
