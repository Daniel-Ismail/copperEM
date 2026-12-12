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
from .dc.run import DcResult
from .model import Board
from .pdn.cavity import plane_capacitance, z_cavity
from .pdn.elements import Decap, z_decap, z_vrm
from .pdn.run import MAX_REFINE_ROUNDS, PEAK_RTOL, PdnResult, _first_violation, _local_maxima, _z_total
from .pipeline import DEFAULT_VRM
from .project import RailSpec

MM = 1e3
MIL = 25.4e-6  # m
VIA_DT_C = 10.0
F_BULK_MAX = 1e6  # below: bulk capacitance and the VRM loop set |Z|
F_MID_MAX = 50e6  # above: mounting inductance and plane spreading set |Z|
SPREADING_SHARE = 0.5  # |Z_cavity| at the failing frequency from this share of Z_target on: name spreading as a lever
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


def _named(groups: list[tuple[Decap, float]]) -> str:
    names = [f"{d.name} (series resonance {eng(s, 'Hz')})" for d, s in groups]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


class _Grown:
    """|Z| on a growing frequency grid with k more parts of group d (the rest of the model as solved).
    Only d's admittance changes with k, so the other lumped elements and the series cavity term are
    computed once per frequency."""

    def __init__(self, r: PdnResult, d: Decap):
        self.r, self.d = r, d
        self.f = np.empty(0)
        self.y0 = self.y1 = self.zc = np.empty(0, complex)
        self.add(np.append(r.f, r.f_max))  # f_max itself: M2 is taken there

    def add(self, f: np.ndarray) -> None:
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
        y1 = 1.0 / z_decap(replace(self.d, n=1), f)  # one part
        order = np.argsort(np.concatenate([self.f, f]))
        self.f = np.concatenate([self.f, f])[order]
        self.y0, self.y1, self.zc = (np.concatenate([a, b])[order] for a, b in
                                     ((self.y0, y0), (self.y1, y1), (self.zc, zc)))

    def z(self, k) -> np.ndarray:
        """|Z| with k more parts: shape (F,) for a scalar k, (K, F) for K values of k."""
        k = np.asarray(k, dtype=np.float64)[..., None]
        return np.abs(1.0 / (self.y0 + k * self.y1) + self.zc)

    def refine(self, k: int) -> None:
        """Bracket every local maximum of the k curve to PEAK_RTOL, as run_pdn does for its curve (a
        fixed grid reads a high-Q anti-resonance low); the new points join the grid."""
        step = np.log1p(PEAK_RTOL)
        for _ in range(MAX_REFINE_ROUNDS):
            lf = np.log(self.f)
            new = [(lf[i] + lf[j]) / 2 for i in _local_maxima(self.z(k)) for j in (i - 1, i + 1)
                   if abs(lf[j] - lf[i]) > step]
            if not new:
                return
            self.add(np.exp(np.unique(new)))

    def band_worst(self, k: int) -> tuple[float, float]:
        """(f, |Z|) of the highest point up to f_max with k more parts."""
        band = self.f <= self.r.f_max
        z = self.z(k)[band]
        i = int(np.argmax(z))
        return float(self.f[band][i]), float(z[i])

    def search(self, cap: int) -> tuple[int, bool]:
        """(smallest k in 1..cap whose curve meets Z_target up to f_max, True), or, if none does, (the k
        with the lowest worst point up to f_max, False). A grid point over the target is a real
        violation, so only the chosen k needs its peaks refined; once refined it is re-checked with
        every other k on the finer grid."""
        ks = np.arange(1, cap + 1)
        refined: set[int] = set()
        while True:
            worst = self.z(ks)[:, self.f <= self.r.f_max].max(axis=1)
            ok = np.flatnonzero(worst <= self.r.z_target)
            k = int(ks[ok[0]] if ok.size else ks[np.argmin(worst)])
            if k in refined:
                return k, _first_violation(self.f, self.z(k), self.r.z_target, self.r.f_max) is None
            self.refine(k)
            refined.add(k)


def _count_fix(r: PdnResult, spec: RailSpec, f: float, d: Decap) -> str:
    """1-50 MHz: the smallest count of group d (series resonance nearest f) for which the model meets
    Z_target over the whole band up to f_max; if no count up to max(100, 10 n) does, where the band's
    worst point goes at best, and the levers that remain."""
    zt, cap = r.z_target, max(100, 10 * d.n)
    g = _Grown(r, d)
    k, clears = g.search(cap)
    fw, zw = g.band_worst(k)
    group = f"{d.name} ({d.n} fitted, series resonance {eng(_srf(d), 'Hz')}, nearest to {eng(f, 'Hz')})"
    if clears:
        return (f"Add {k} more of {group}: with {d.n + k} parts the model meets the {eng(zt, 'Ω')} target over "
                f"the whole band up to {eng(r.f_max, 'Hz')} (worst {eng(zw, 'Ω')} at {eng(fw, 'Hz')})."
                f"{_unconfirmed_note(d, 'This count')}")
    f0, z0 = g.band_worst(0)
    text = (f"Adding more of {group} alone does not clear the band: with any of 1 to {cap} more, |Z| still "
            f"exceeds the {eng(zt, 'Ω')} target somewhere up to {eng(r.f_max, 'Hz')}. With {k} more ({d.n + k} "
            f"parts), the count with the lowest worst point, the band's worst point is {eng(zw, 'Ω')} at "
            f"{eng(fw, 'Hz')} (now {eng(z0, 'Ω')} at {eng(f0, 'Hz')}).")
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
    return f"{text} Other levers: {'; '.join(levers)}.{_unconfirmed_note(d, 'This check')}"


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
        unconf = " (unconfirmed)" if not top.confirmed and "esl" in (top.unconfirmed_fields or ("esl",)) else ""
        text += (f" Capacitor mounting inductance: the lumped network (VRM, capacitors, plane capacitance) gives "
                 f"{eng(abs(zl), 'Ω')} ({_inductive(zl, w)}); of the capacitors {top.name} carries the largest "
                 f"share ({top.n} × {eng(top.esl, 'H')} ESL including mounting{unconf}, "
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


def _band_fix(r: PdnResult, spec: RailSpec, f: float, srfs: list[tuple[Decap, float]]) -> str:
    """Fix text for |Z| over target at f, by frequency band: <1 MHz bulk capacitance and VRM loop,
    1-50 MHz part count (model checked over the whole band), >50 MHz mounting inductance and spreading."""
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
        return _count_fix(r, spec, f, d)
    return _hf_fix(r, spec, f)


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
                           _band_fix(r, spec, f, srfs), eng(z, "Ω"), eng(zt, "Ω"), net=spec.net, f_hz=f))
    if m2 and m2[1] > zt:
        f, z = m2
        if r.plane is not None:
            zc, zl = _cavity_abs(r, f), abs(_lumped(r, f))
            split = (f"The lumped network (VRM, capacitors, plane capacitance) contributes {eng(zl, 'Ω')} and "
                     f"the plane spreading between the capacitors and {_port(spec)}, in series with it, "
                     f"{eng(zc, 'Ω')} ({eng(zc / (2 * math.pi * f), 'H')}).")
        else:
            split = f"With no plane model, the lumped network (VRM and capacitors) sets it. {_lumped_state(srfs, f)}"
        why = (f"At the upper edge of the band, {eng(f, 'Hz')}, |Z| is {eng(z, 'Ω')} against the {eng(zt, 'Ω')} "
               f"target. {split}")
        items.append(_make("PDN-FMAX", "fail", f"|Z| exceeds target at {eng(f, 'Hz')} (top of the band)", why,
                           _band_fix(r, spec, f, srfs), eng(z, "Ω"), eng(zt, "Ω"), net=spec.net, f_hz=f))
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
                "is excluded from sign-off until then.", fields, "confirmed", net=spec.net))
    return _finish(items)
