"""Sign-off report: one self-contained HTML page for a rail's DC and PDN results.

The page is what gets filed with a design review, so it states its assumptions, model sources,
convergence, validation status and findings, and its verdict is never PASS while anything is
pending confirmation or unvalidated (spec section 4). It has no scripts, no web fonts and no
network references, prints on A4, and depends only on its inputs: `generated_at` is passed in.
"""

from __future__ import annotations

import base64
import math
import re
from html import escape
from pathlib import Path

import numpy as np

from . import __version__
from .dc.run import CELLS_ACROSS, CONVERGENCE_TOL, CU_THICKNESS_TOL, DcResult
from .classify import Classification, classify
from .dc.return_net import ReturnResult
from .findings import RAIL, RAIL_RETURN, Finding, band_note, budget_mode, budget_passed, dc_findings, eng, load_totals, pdn_findings
from .model import Board
from .notes import UNVALIDATED, severity_of
from .pngmap import png_rgba, turbo
from .pdn.decap_detect import MOUNTING_L
from .pdn.fullwave.compare import source_ranges
from .pdn.mounting import FORMULA_SOURCES
from .pdn.fullwave.presets import PRESET_NAMES
from .pdn.plane.local import correct as local_correct
from .pdn.plane.run import GUARD_TOL, LOCAL_KINDS
from .pdn.plane.paths import plate_pad_miss, relief_miss
from .pdn.plane.validated import agreement_line, fullwave_agreement
from .pdn.run import PdnResult
from .pipeline import DEFAULT_VRM
from .project import RailSpec
from .results import held, plate_pad_held, relief_held, validation_status

MM = 1e3
PENDING = "pending confirmation"


# ---- PNG and colormap ------------------------------------------------------------------------
# The report is opened in the desktop app's print window (file://): it may use inline styles and data: images and nothing
# else, so a board string that slipped past escaping still cannot run a script or fetch anything.
_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'"


def _drop_png(drop_v: np.ndarray, vmax_mv: float) -> str:
    """Data URI of a drop map in mV on the Turbo colormap from 0 to vmax; no copper (NaN) is transparent."""
    mv = drop_v * 1e3
    rgba = np.zeros(mv.shape + (4,), np.uint8)
    ok = np.isfinite(mv)
    rgba[..., :3] = turbo(np.where(ok, mv, 0.0) / vmax_mv)
    rgba[..., 3] = np.where(ok, 255, 0)
    return "data:image/png;base64," + base64.b64encode(png_rgba(rgba)).decode("ascii")


# ---- verdict ---------------------------------------------------------------------------------
LIVE_REASON = "solved live from KiCad (board not saved)"


def verdict(findings: list[Finding], dc: DcResult, pdn: PdnResult, status: str, *,
            class_confirmed: bool, budget_mode: str = RAIL, return_error: str | None = None,
            load_total_v: dict[str, float] | None = None, live: bool = False) -> tuple[str, str]:
    """(PASS | FAIL | NOT SIGNED OFF, one-line reason). A live board (read from a running KiCad, maybe unsaved)
    is never signed off: NOT SIGNED OFF unless FAIL. PASS needs a passed DC check, no PDN-TARGET or
    PDN-FMAX finding, nothing pending confirmation, a validated result and the rail net's class confirmed by the user
    (the app's rule, R27/R65: an automatic classification is not a sign-off). With budget_mode "rail+return" the DC
    check is every load's rail drop + own GND rise (`load_total_v`) against the budget; without a return result it is
    not evaluated and the reason says why (`return_error`): never a silent fallback to the rail drop alone. A port of
    the rail's port model in the relief form (a PdnResult.ports row with "relief": a port with a pad that reaches its
    plate only through a thermal relief, whatever its connection form, paths.find_reliefs, rulings R8.7, R8.11, R10.2;
    the 2D model reads that form low against FastHenry) makes it NOT SIGNED OFF unless FAIL, naming the port; so does
    a port in the plate-pad form (a row with "plate_pads": a part with no body strip whose pad lies on its plate,
    paths.find_plate_pads; read low as well), its reason after the relief form's."""
    findings = [f for f in findings if f.rule != "GND-RISE-COMBINED"]  # information only, never in a verdict
    fails = [f for f in findings if f.severity == "fail"]
    pdn_fail = [f for f in findings if f.rule in ("PDN-TARGET", "PDN-FMAX")]
    passed = budget_passed(dc, budget_mode, load_total_v)
    with_rise = budget_mode == RAIL_RETURN and load_total_v is not None
    no_return = budget_mode == RAIL_RETURN and load_total_v is None
    if fails or passed is False or pdn.markers.get("M1") is not None:
        parts = []
        if dc.tree is not None and passed is False:
            parts += _tree_fails(dc)
        elif passed is False or any(f.rule in ("DC-DROP", "GND-RISE") for f in fails):
            if with_rise:
                ref = max(load_total_v, key=load_total_v.get)
                parts.append(f"DC drop + GND rise {eng(load_total_v[ref], 'V')} at {ref} exceeds the budget"
                             + (f" of {eng(dc.budget_v, 'V')}" if dc.budget_v is not None else ""))
            else:
                parts.append(f"DC drop {eng(dc.solution.max_drop, 'V')} exceeds the budget"
                             + (f" of {eng(dc.budget_v, 'V')}" if dc.budget_v is not None else ""))
        if pdn_fail or pdn.markers.get("M1") is not None:
            parts.append(f"|Z| exceeds the {eng(pdn.z_target, 'Ω')} target")
        if not parts:
            parts.append(f"{len(fails)} finding(s) of severity fail")
        if no_return:
            parts.append(f"GND return not solved: {return_error or 'no return result'}")
        return "FAIL", "; ".join(parts) + "."
    dc_why = ((f"GND return not solved: {return_error or 'no return result'}",) if no_return
              else () if passed is True else ("the DC budget was not evaluated",))
    reasons = _reasons(pdn, status, live=live, dc=dc_why, class_confirmed=class_confirmed)
    if reasons:
        return "NOT SIGNED OFF", "Checks pass, but " + "; ".join(reasons) + "."
    dc_part = (f"worst-case total drop {eng(max(load_total_v.values()), 'V')}" if dc.tree is not None else
               f"DC drop + GND rise {eng(max(load_total_v.values()), 'V')}" if with_rise
               else f"DC drop {eng(dc.solution.max_drop, 'V')}")
    return "PASS", (f"{dc_part} within the {eng(dc.budget_v, 'V')} budget, |Z| within "
                    f"{eng(pdn.z_target, 'Ω')} up to {eng(pdn.f_max, 'Hz')}, all models confirmed, result validated.")


def _tree_fails(dc: DcResult) -> list[str]:
    """Why a rail solved in the power tree fails its DC check."""
    t = dc.tree
    out, worst = list(t.problems), t.worst
    if worst.total_v > t.budget_v:
        out.append(f"worst-case total drop {eng(worst.total_v, 'V')} at {worst.ref} exceeds the budget of "
                   f"{eng(t.budget_v, 'V')}")
    high = max(t.loads.values(), key=lambda x: x.above_v)
    if high.above_v > t.budget_v:
        out.append(f"{high.ref} can be {eng(high.above_v, 'V')} above its nominal voltage, more than the budget of "
                   f"{eng(t.budget_v, 'V')}")
    return out


def verdict_label(word: str, findings: list[Finding]) -> str:
    """The verdict as the report and the app show it: a PASS with warn findings (VIA-CURRENT, DC-BAND, ...) reads
    `PASS · N warnings`, so a pass with something to look at never reads like a clean one."""
    n = sum(1 for f in findings if f.severity == "warn" and f.rule != "GND-RISE-COMBINED")
    return f"{word} · {n} warning{'s' if n != 1 else ''}" if word == "PASS" and n else word


def rail_class(board: Board, spec: RailSpec, overrides: dict[str, str] | None) -> Classification | None:
    """The rail net's classification with the project's overrides (an override is the user's confirmation)."""
    return classify(board, overrides or {}).get(spec.net)


def _reasons(pdn: PdnResult, status: str, *, live: bool, dc: tuple[str, ...] = (),
             class_confirmed: bool = True) -> list[str]:
    """verdict's NOT SIGNED OFF reasons, in its order: a live board, the ports in the relief form, those in the
    plate-pad form (neither where the local field solve corrected the port: results.held), the DC check's (`dc`),
    unconfirmed models, a status that is not validated, the rail net's class unconfirmed."""
    reasons = [LIVE_REASON] if live else []
    if relief := [p["ref"] for p in pdn.ports if p.get("relief") and held(p)]:
        reasons.append(f"{relief_held(relief)}, a form the 2D model reads low against FastHenry ({relief_miss()})")
    if plate := [p["ref"] for p in pdn.ports if p.get("plate_pads") and held(p)]:
        reasons.append(f"{plate_pad_held(plate)}, a form the 2D model reads low against FastHenry ({plate_pad_miss()})")
    reasons += dc
    if pdn.unconfirmed:
        reasons.append(f"{PENDING}: {', '.join(pdn.unconfirmed)}")
    if status != "validated":
        reasons.append(status if status.startswith("unvalidated") else f"unvalidated: {status}")
    if not class_confirmed:
        reasons.append("net class not confirmed (classified automatically)")
    return reasons


def pdn_hold_reasons(pdn: PdnResult, status: str, *, live: bool = False) -> list[str]:
    """The reasons that hold the rail's PDN result from a sign-off, within its target or not, in verdict's own words
    and order: a live board, the ports in the relief form and in the plate-pad form, unconfirmed models, a status
    (validation_status of the PDN result alone) that is not validated. The DC check and the rail net's class are not
    among them (the app confirms the class itself). Empty for a result that can be signed off; the pdn wire sends it
    as `hold` (docs/rpc.md, ruling R10.3), so the app holds a rail on the report's reasons."""
    return _reasons(pdn, status, live=live)


def pdn_held(board: Board, spec: RailSpec, pdn: PdnResult, overrides: dict[str, str] | None = None) -> bool:
    """Whether the rail's PDN result cannot be signed off, within its target or not: a reason of pdn_hold_reasons (a
    live board, a port in the relief form or the plate-pad form, unconfirmed models, a PDN result that is not
    validated) or the rail net's class unconfirmed. The DC check and its validation do not count."""
    cls = rail_class(board, spec, overrides)
    status = validation_status({}, {spec.net: pdn}, board.warnings)
    return bool(pdn_hold_reasons(pdn, status, live=board.live)) or not (cls and cls.confirmed)


def assess(board: Board, spec: RailSpec, dc: DcResult, pdn: PdnResult,
           overrides: dict[str, str] | None = None, *, ret: ReturnResult | None = None,
           return_error: str | None = None) -> tuple[list[Finding], str, str, str]:
    """(findings, validation status, verdict, reason) of one solved rail. `overrides`: the project's class overrides;
    without one for the rail net its class is unconfirmed and the verdict is not PASS. `ret` / `return_error`: the
    rail's GND return result, or why it was not solved; they count only with the switch gnd_in_budget on."""
    findings = dc_findings(board, spec, dc, ret) + pdn_findings(spec, pdn)
    mode, totals = budget_mode(spec), load_totals(spec, dc, ret)
    dcs = {spec.net: dc}
    if totals is not None:  # in the budget: the return's own convergence and warnings count too
        dcs[f"{spec.ref_net} return"] = ret.dc
    status = validation_status(dcs, {spec.net: pdn}, board.warnings)
    if mode == RAIL_RETURN and ret is None and return_error is None:
        return_error = "the return solve was not run"
    cls = rail_class(board, spec, overrides)
    return (findings, status, *verdict(findings, dc, pdn, status, class_confirmed=bool(cls and cls.confirmed),
                                       budget_mode=mode, return_error=return_error, load_total_v=totals,
                                       live=board.live))


# ---- Z(f) plot (inline SVG, log-log) ---------------------------------------------------------
_W, _H, _L, _R, _T, _B = 720, 340, 62, 14, 14, 40


def _decade_ticks(lo: float, hi: float) -> list[float]:
    return [10.0 ** k for k in range(math.ceil(math.log10(lo) - 1e-9), math.floor(math.log10(hi) + 1e-9) + 1)]


def _n(x: float) -> str:
    return f"{x:.2f}"


def _anchor(x: float) -> str:
    """Keep the label of a tick near an edge of the plot inside the drawing."""
    return "start" if x < _L + 24 else "end" if x > _W - _R - 24 else "middle"


def z_plot_svg(r: PdnResult) -> str:
    """|Z| (line), the tolerance band z_lo..z_hi, Z_target (solid up to f_max, dashed beyond) and
    markers M1-M3, on log-log axes."""
    f = r.f
    zs = np.concatenate([r.z_lo, r.z_hi, r.z, [r.z_target]])
    f_lo, f_hi = float(f.min()), float(f.max())
    z_lo = 10.0 ** math.floor(math.log10(float(zs[zs > 0].min())))
    z_hi = 10.0 ** math.ceil(math.log10(float(zs.max())))
    lf0, lf1, lz0, lz1 = math.log10(f_lo), math.log10(f_hi), math.log10(z_lo), math.log10(z_hi)

    def X(v: float) -> float:
        return _L + (math.log10(v) - lf0) / (lf1 - lf0) * (_W - _L - _R)

    def Y(v: float) -> float:
        return _T + (lz1 - math.log10(max(v, z_lo))) / (lz1 - lz0) * (_H - _T - _B)

    def pts(fs, zv) -> str:
        return " ".join(f"{_n(X(a))},{_n(Y(b))}" for a, b in zip(fs, zv))

    o = [f'<svg class="zplot" viewBox="0 0 {_W} {_H}" xmlns="http://www.w3.org/2000/svg" role="img" '
         f'aria-label="PDN impedance against frequency">']
    for t in _decade_ticks(f_lo, f_hi):
        o.append(f'<line class="grid" x1="{_n(X(t))}" y1="{_T}" x2="{_n(X(t))}" y2="{_H - _B}"/>'
                 f'<text class="tick" x="{_n(X(t))}" y="{_H - _B + 14}" text-anchor="{_anchor(X(t))}">{escape(eng(t, "Hz"))}</text>')
    for t in _decade_ticks(z_lo, z_hi):
        o.append(f'<line class="grid" x1="{_L}" y1="{_n(Y(t))}" x2="{_W - _R}" y2="{_n(Y(t))}"/>'
                 f'<text class="tick" x="{_L - 6}" y="{_n(Y(t) + 3.5)}" text-anchor="end">{escape(eng(t, "Ω"))}</text>')
    o.append(f'<rect class="frame" x="{_L}" y="{_T}" width="{_W - _L - _R}" height="{_H - _T - _B}"/>')
    o.append(f'<polygon class="band" points="{pts(f, r.z_hi)} {pts(f[::-1], r.z_lo[::-1])}"/>')
    o.append(f'<polyline class="z" points="{pts(f, r.z)}"/>')
    xe = X(min(max(r.f_max, f_lo), f_hi))
    o.append(f'<line class="target" x1="{_L}" y1="{_n(Y(r.z_target))}" x2="{_n(xe)}" y2="{_n(Y(r.z_target))}"/>')
    if xe < _W - _R - 0.5:
        o.append(f'<line class="target dashed" x1="{_n(xe)}" y1="{_n(Y(r.z_target))}" x2="{_W - _R}" '
                 f'y2="{_n(Y(r.z_target))}"/>')
    for name in ("M1", "M2", "M3"):
        m = r.markers.get(name)
        if m is None or not (f_lo <= m[0] <= f_hi):
            continue
        x, y = X(m[0]), Y(m[1])
        o.append(f'<circle class="marker {name}" cx="{_n(x)}" cy="{_n(y)}" r="4"/>'
                 f'<text class="mlabel" x="{_n(x + 7)}" y="{_n(y - 6)}">{name}</text>')
    o.append(f'<text class="axis" x="{(_L + _W - _R) / 2:.0f}" y="{_H - 6}" text-anchor="middle">frequency</text>')
    o.append(f'<text class="axis" transform="translate(12 {(_T + _H - _B) / 2:.0f}) rotate(-90)" '
             f'text-anchor="middle">|Z|</text></svg>')
    return "".join(o)


def _legend_svg(vmax_mv: float) -> str:
    stops = "".join(f'<stop offset="{i / 10:.1f}" stop-color="#{"".join(f"{c:02x}" for c in turbo(i / 10))}"/>'
                    for i in range(11))
    return (f'<svg class="legend" viewBox="0 0 260 38" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Turbo colormap from 0 to {vmax_mv:.1f} mV">'
            f'<defs><linearGradient id="turbo">{stops}</linearGradient></defs>'
            f'<rect x="1" y="1" width="258" height="14" fill="url(#turbo)" stroke="#888"/>'
            f'<text x="1" y="30" class="tick">0.0 mV (min)</text>'
            f'<text x="259" y="30" class="tick" text-anchor="end">{vmax_mv:.1f} mV (max)</text></svg>')


# ---- sections --------------------------------------------------------------------------------
def _e(x) -> str:
    return escape(str(x), quote=True)


def _table(head: list[str], rows: list[list[str]], num: tuple[int, ...] = ()) -> str:
    th = "".join(f"<th>{h}</th>" for h in head)
    body = "".join("<tr>" + "".join(f'<td class="{"n" if i in num else ""}">{c}</td>' for i, c in enumerate(r)) + "</tr>"
                   for r in rows)
    return f"<table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>"


def _kv(rows: list[tuple[str, str]]) -> str:
    return "<table class=\"kv\">" + "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in rows) + "</table>"


def _class_text(c: Classification | None) -> str:
    if c is None:
        return f'<span class="pending">{PENDING}</span>: not classified'
    if c.confirmed:
        return f"{_e(c.cls)}, confirmed by the user"
    return f'{_e(c.cls)}, classified automatically ({_e(c.reason)}): <span class="pending">{PENDING}</span>'


def _assumptions(board: Board, spec: RailSpec, cls: Classification | None) -> str:
    sinks = ", ".join(f"{_e(ref)} {eng(a, 'A')}"
                      + (f' <span class="pending">{PENDING}</span>: {_e(spec.assumed[ref])}' if ref in spec.assumed else "")
                      for ref, a in spec.sinks)
    step = eng(spec.load_step_a, "A") if spec.load_step_a else "not set (half the sink current is used)"
    rail = _kv([
        ("Rail net", f'<span class="n">{_e(spec.net)}</span> at {eng(spec.voltage, "V")}, reference net {_e(spec.ref_net)}'),
        ("Net class", _class_text(cls)),
        ("Source / sinks", f"{_e(spec.source_ref)} / {sinks}"),
        ("GND return source", f"{_e(spec.return_ref)}: its {_e(spec.ref_net)} pads are the 0 V of the return"
         if spec.return_ref else f"{_e(spec.source_ref)}, the rail's source"),
        ("PDN port", _e(spec.port_ref or spec.sinks[0][0])),
        ("DC budget", f"{spec.budget_pct:g} % of {eng(spec.voltage, 'V')} = {eng(spec.voltage * spec.budget_pct / 100, 'V')}"),
        ("Ripple allowed / load step", f"{spec.ripple_pct:g} % / {step}"),
        ("Z target up to", eng(spec.fmax_hz, "Hz")),
        ("Copper temperature", f"{spec.temp_c:g} °C; copper thickness tolerance ±{CU_THICKNESS_TOL * 100:g} % gives the DC band"),
    ])
    cu = [[_e(c.name), f"{c.thickness * 1e6:.1f} µm"] for c in board.stackup.copper]
    di = [[f"{_e(board.stackup.copper[i].name)} / {_e(board.stackup.copper[i + 1].name)}", f"{d.thickness * 1e6:.1f} µm",
           f"{d.eps_r:g}", f"{d.loss_tangent:g}"] for i, d in enumerate(board.stackup.dielectrics)]
    return (rail + "<h3>Stackup</h3>" + _table(["Copper layer", "Thickness"], cu, (1,))
            + _table(["Dielectric between", "Thickness", "εr", "tan δ"], di, (1, 2, 3)))


def _mount_range(ls: list[float]) -> str:
    lo, hi = min(ls), max(ls)
    return eng(lo, "H") if eng(lo, "H") == eng(hi, "H") else f"{eng(lo, 'H')} to {eng(hi, 'H')}"


def _split_cells(r: PdnResult, d) -> list[str]:
    """body ESL and mount L cells of group d: the split values, or for a group whose total ESL is given (or a bank
    added in the project) the computed mounting L it does not use, for comparison."""
    if d.mounts:
        return [eng(d.esl_body, "H"), _mount_range(list(d.mounts))]
    computed = [m["mount_h"] for m in r.mounts if m["group"] == d.name and m["mount_h"] is not None]
    return ["total given", f"not used (computed {_mount_range(computed)})" if computed else "not used"]


def _model_sources_plane(r: PdnResult) -> str:
    """The decap groups as the plane model attaches them: each part's body ESL (a typed total ESL used whole, noted
    in the warnings); the mounting is the board's (Plane model section)."""
    rows = []
    for d in r.decaps:
        state = ("confirmed" if d.confirmed else
                 f'<span class="pending">{PENDING}</span>: {_e(", ".join(d.unconfirmed_fields) or "model")}')
        body = eng(d.esl_body, "H") if d.esl_body is not None else f"{eng(d.esl, 'H')} total, used whole"
        rows.append([_e(d.name), str(d.n), eng(d.c, "F"), eng(d.esr, "Ω"), body, f"{d.derate:.2f}", _e(d.source),
                     state])
    vrm = r.vrm or DEFAULT_VRM
    vstate = f'<span class="pending">{PENDING}</span>' if "VRM model" in r.unconfirmed else "confirmed"
    return (_table(["Decap group", "n", "C", "ESR", "body ESL", "derate", "source", "status"], rows, (1, 2, 3, 4, 5))
            + _kv([("Mounting L model", ("computed from the board for every part: each port's branch network (pads, "
                                         "escapes and vias down to the near plane) in the plane model's port matrix "
                                         "(see Plane model); a part whose search failed takes the flat "
                                         f"{eng(MOUNTING_L, 'H')} (see warnings). Element per part: ESR + body ESL + "
                                         "C × derate.")),
                   ("VRM model", (f'<span class="n">{eng(vrm.r, "Ω")}, {eng(vrm.l, "H")}</span>, source '
                                  f'{_e(vrm.source)}: {vstate}'))]))


def _count(n: int, word: str) -> str:
    return f"{n} {word}" + ("s" if n != 1 and word != "VRM" else "")


CONNECTION = {"vias": "vias", "on_plate": "on its pad", "path": "path"}  # PdnResult.ports' connection, as the report
# names it


def _port_row(p: dict) -> list[str]:
    """A row of the plane model's port table: the port, its kind, how it reaches the planes (CONNECTION) and, for a
    path port, its length (with the ports it shares its copper with), R and L; "-" in those for the others."""
    if p.get("connection") != "path":
        return [_e(p["name"]), _e(p["kind"]), CONNECTION.get(p.get("connection", "vias"), "vias"), "-", "-", "-"]
    shared = f", shared with {_e(', '.join(p['shared_with']))}" if p["shared_with"] else ""
    return [_e(p["name"]), _e(p["kind"]), "path", f"{p['path_mm']:.1f} mm{shared}", eng(p["path_r_ohm"], "Ω"),
            eng(p["path_l_h"], "H")]


def _plane_model(spec: RailSpec, r: PdnResult) -> str:
    """The plane model's section: cavities, ports, mesh and convergence, the modal sweep's guard, the validation state,
    the decap effectiveness table at the cursor (M1, else f_max; a part with no conductive path to the load, l_eff_h
    None, reads "-" in L_eff and comes last) and the port table (_port_row: how each port reaches the planes, its
    vias, its pad on a plate, or a path through copper outside the plates with its length, R and L)."""
    q = r.quality
    port = spec.port_ref or spec.sinks[0][0]
    cav = [[_e(f"{c['upper']}/{c['lower']}"), _e(f"{c['rail_layer']} / {c['ref_layer']}"), eng(c["d"], "m"),
            f"{c['eps_r']:.2f}", f"{c['tan_d']:.3g}", f"{c['area'] * 1e6:.1f} mm²"] for c in r.cavities]
    kinds = [p["kind"] for p in r.ports]
    bad = '<span class="bad">NOT CONVERGED</span>'
    if q.h2 is None:
        conv = f"no convergence pair (h = {eng(q.h, 'm')} only): {bad}"
    elif q.delta is None:
        conv = f"h = {eng(q.h, 'm')} against {eng(q.h2, 'm')}: {_e(port)} is not in the coarser mesh: {bad}"
    else:
        shift = f"{q.peak_shift * 100:.3f} %" if math.isfinite(q.peak_shift) else "peaks in one mesh only"
        conv = (f"h = {eng(q.h, 'm')} against {eng(q.h2, 'm')} (ρ = {q.rho:.3g}): Δ|Z_in| {q.delta * 100:.2f} %, "
                f"peak shift {shift}: " + ("converged" if q.converged else bad))
    guard = (f"{q.modes} modes, worst difference from the direct solves {q.guard_err * 100:.2g} % (tolerance "
             f"{GUARD_TOL * 100:g} %)" if q.modes else "direct solves at every frequency")
    ok, why = r.validated or (False, "not evaluated")
    state = "confirmed (validation cases pass)" if ok else f'<span class="pending">{PENDING}</span>: validation fails'
    out = ("<p>Z(f) is Z_in at the sign-off port from the 2D plane-pair model of the real plane shapes: the board's "
           "port matrix at every decap, load and VRM pad, the parts attached as circuits.</p>"
           + _table(["Cavity", "Rail / reference plate", "d", "εr", "tan δ", "Area"], cav, (2, 3, 4, 5))
           + _kv([("Ports", (f"{len(r.ports)} in the port matrix ({_count(kinds.count('decap'), 'decap')}, "
                             f"{_count(kinds.count('load'), 'load')}, {_count(kinds.count('vrm'), 'VRM')}); sign-off "
                             f"port {_e(port)}")),
                  ("Mesh", (f'<span class="n">h = {eng(q.h if q.h2 is None else q.h2, "m")}</span> (sign-off), '
                            f"{q.unknowns} unknowns; solve time {q.solve_s:.1f} s")),
                  ("Convergence", f'<span class="n">{conv}</span>'),
                  ("Modal sweep guard", f'<span class="n">{guard}</span>'),
                  ("Plane model validation", f"{state}: {_e(why)}"), *_local_gates(r)]))
    m1 = r.markers.get("M1")
    cursor = m1[0] if m1 else r.f_max
    no_path = '<span title="no conductive path to the load in the plane model">-</span>'
    rows = [[_e(e["ref"]), f"{e['dist_mm']:.1f} mm", no_path if e["l_eff_h"] is None else eng(e["l_eff_h"], "H"),
             _share(e["share"]), eng(e["dz_removed_ohm"], "Ω") if e["dz_removed_ohm"] is not None else "-"]
            for e in sorted(r.effectiveness, key=lambda e: (e["l_eff_h"] is None, e["l_eff_h"] or 0.0))]
    none = (f" L_eff -: the part has no conductive path to {_e(port)} in the plane model (it couples to it only "
            "through the plane capacitance)." if any(e["l_eff_h"] is None for e in r.effectiveness) else "")
    out += (f"<h3>Decap effectiveness</h3><p>L_eff: the loop inductance from {_e(port)}'s pads to the part's at 1 MHz; "
            f"share: the current through the part per 1 A drawn at {_e(port)} at {eng(cursor, 'Hz')} "
            f"({'M1' if m1 else 'f_max'}), in A/A (parts that ring against each other can carry more than the 1 A); "
            f"ΔZ: the change of the worst |Z_in| in the band (up to f_max, {eng(r.f_max, 'Hz')}) with the part "
            f"removed (positive: it helps).{none}</p>"
            + _table(["Part", f"Distance to {_e(port)}", f"L_eff to {_e(port)}", f"Share at {eng(cursor, 'Hz')} (A/A)",
                      "Change of the worst |Z| in band if removed"], rows, (1, 2, 3, 4)))
    out += ("<h3>Ports</h3><p>Connection: how each port of the port matrix reaches the planes: its vias, its pad on a "
            "plate, or a path through copper outside the plates (traces, pours and vias to the plates), its length "
            "weighted by its current, and its R (DC) and L in series with the port.</p>"
            + _table(["Port", "Kind", "Connection", "Path", "Path R", "Path L"], [_port_row(p) for p in r.ports],
                     (3, 4, 5)))
    return out


# local_validated's reasons with a number it could not measure (inf or nan in local_cases.json): (pattern, words)
_UNMEASURED = ((re.compile(r"(corrected 2D|field solve) [+-]?(?:inf|nan) % vs FastHenry"),
                r"\1 vs FastHenry not computed"),
               (re.compile(r"ΔL moves [+-]?(?:inf|nan) % of L_2D\(W\) under (.+?), tolerance"),
                r"ΔL's change under \1 not computed, tolerance"),
               (re.compile(r"(?<![\w.])[+-]?(?:inf|nan) %"), "not computed"))


def local_gate_reason(why: str) -> str:
    """A reason of the local gate (local.correct.local_validated) as the report gives it (ruling R8.1): a number the
    gate could not measure, recorded as inf (or nan), reads "not computed", never "+inf %"; the rest as given."""
    for pattern, words in _UNMEASURED:
        why = pattern.sub(words, why)
    return why


def _local_gates(r: PdnResult) -> list[tuple[str, str]]:
    """The plane model section's "Local field solve validation" line, on a rail with a port of the local correction
    set (a row with `local`): each kind's recorded FastHenry gate (local.correct.local_validated), with its own reason
    where it has not passed (local_gate_reason; the rows and warnings say only that it has not, ruling R8.1). None on
    a rail with no such port."""
    if not any("local" in p for p in r.ports):
        return []
    parts = []
    for kind, words in LOCAL_KINDS.items():
        ok, why = local_correct.local_validated(kind)
        parts.append(f"{words} parts: " + ("passed (every FastHenry case within its tolerance)" if ok else
                                           f"not passed, so not corrected ({_e(local_gate_reason(why))})"))
    return [("Local field solve validation", "; ".join(parts))]


def _share(x: float) -> str:
    """A share in A/A as the app's decap table shows it (R9.8): two decimals, one from 10 A/A."""
    return f"{x:.1f}" if x >= 10 else f"{x:.2f}"


def _judged(c: dict) -> str:
    """" (|Z| judged over a – b)" where rule 3 of the comparison trimmed the band's ends (compare.py), "" where it did
    not; where it left none of the band (an empty range), that |Z| was not judged: the resonances alone."""
    j = c.get("judged")
    if not j or (math.isclose(j[0], c["band"][0], rel_tol=1e-9) and math.isclose(j[1], c["band"][1], rel_tol=1e-9)):
        return ""
    if j[1] <= j[0]:
        return " (|Z| not judged: rule 3 leaves none of the band, so the resonances alone)"
    return f" (|Z| judged over {eng(j[0], 'Hz')} – {eng(j[1], 'Hz')})"


def _fullwave(r: PdnResult) -> str:
    """The full-wave section (spec §7.2, §7.3): the check, its mesh, runs and f_lo, the comparison with the 2D model
    and its verdict and causes, the full-wave validation state, and which engine set each part of the sign-off curve."""
    fw = r.fullwave
    full = fw["mode"] == "full"
    what = (f"full check ({_count(fw['runs'], 'run')}, every port excited)" if full else
            f"quick check ({_count(fw['runs'], 'run')}, the sign-off load excited, every other port terminated)")
    rows = [("Check", f"{what}; R_t {eng(fw['r_t'], 'Ω')} on every port"),
            ("Mesh", f'<span class="n">{fw["cells"]:,} cells</span>, {len(fw["ports"])} ports'),
            ("Band", f'<span class="n">from f_lo {eng(fw["f_lo"], "Hz")} to {eng(fw["f_top"], "Hz")}</span>'
                     + ("" if fw["rung_down"] else ' <span class="pending">(a run did not ring down)</span>'))]
    if fw["stale"]:
        rows.append(("State", '<span class="bad">STALE</span>: the board changed since the full-wave ran; not used'))
        return "<p>openEMS full-wave check of the same ports (spec §6).</p>" + _kv(rows)
    c = fw["comparison"]
    if c is None:
        rows.append(("Comparison", "not compared (see the notes)"))
    elif c.get("compared") is False:
        rows.append(("Comparison", f'<span class="pending">not compared</span>: {_e(c.get("reason") or "")}'))
        c = None
    else:
        word = "agree" if c["passed"] else '<span class="bad">DISAGREE</span>'
        rows.append(("Comparison", (f'{word}: off the resonances |Z| differs by up to <span class="n">'
                                    f'{c["max_db"]:.1f} dB</span> at {eng(c["at_hz"], "Hz")} '
                                    f'({_e(c["worst"] or "Z_in")}'
                                    f'; limit {c["db_tol"]:g} dB), the resonance frequencies by the table below (limit '
                                    f'{c["peak_tol"] * 100:g} %), over {eng(c["band"][0], "Hz")} – '
                                    f'{eng(c["band"][1], "Hz")}' + _judged(c))))
    ok, why = fw["validated"]
    rows.append(("Full-wave validation", ("confirmed: " if ok else f'<span class="pending">{PENDING}</span>: ')
                 + _e(why)))
    lines = [f"{preset}: {agreement_line(row)}" for preset in PRESET_NAMES[::-1] for row in fullwave_agreement(preset)]
    if lines:  # R20.15: the 2D model's agreement with full-wave is a known limit, not a gate (validation case 7)
        rows.append(("2D vs full-wave (known limit)", "<br>".join(_e(x) for x in lines)))
    if fw["used"]:
        parts = [f"{'full-wave' if k == 'fullwave' else '2D plane model'} {eng(a, 'Hz')} – {eng(b, 'Hz')}"
                 for k, a, b in source_ranges(r.f, fw["source"])]
        sign = "the worse of the two models from f_lo up: " + "; ".join(_e(x) for x in parts)
    elif full:
        sign = "the 2D plane model signs off (the full check was not compared: see the notes)"
    else:
        sign = ("the 2D plane model signs off (a quick check only: run the full check for a verdict on the worse of "
                "the two models)")
    rows.append(("Sign-off curve", sign))
    out = "<p>openEMS full-wave check of the same ports (spec §6).</p>" + _kv(rows)
    if c is not None and c["peaks"]:
        def hz(x):
            return eng(x, "Hz") if x is not None else "none"

        prow = [[hz(a), hz(b), f"{x * 100:+.2f} %" if x is not None else "no partner"]
                for a, b, x in c["peaks"]]
        out += "<h3>Resonances</h3>" + _table(["2D", "Full-wave", "Difference"], prow, (0, 1, 2))
    if c is not None and c["causes"]:
        out += "<h3>Likely causes, most likely first</h3><ol>" + "".join(f"<li>{_e(x)}</li>" for x in c["causes"])
        out += "</ol>"
    if fw.get("notes"):
        out += "<h3>Notes</h3>" + _warning_list(fw["notes"])
    return out


def _model_sources(r: PdnResult) -> str:
    if r.model == "2d":
        return _model_sources_plane(r)
    split = r.mount_validated is not None  # switch computed_mount_l: ESL = body + computed mounting L
    rows = []
    for d in r.decaps:
        state = ("confirmed" if d.confirmed else
                 f'<span class="pending">{PENDING}</span>: {_e(", ".join(d.unconfirmed_fields) or "model")}')
        row = [_e(d.name), str(d.n), eng(d.c, "F"), eng(d.esr, "Ω"), eng(d.esl, "H")]
        if split:
            row += _split_cells(r, d)
        rows.append(row + [f"{d.derate:.2f}", _e(d.source), state])
    vrm = r.vrm or DEFAULT_VRM
    vstate = f'<span class="pending">{PENDING}</span>' if "VRM model" in r.unconfirmed else "confirmed"
    if split:
        out = _table(["Decap group", "n", "C", "ESR", "ESL", "body ESL", "mount L", "derate", "source", "status"],
                     rows, (1, 2, 3, 4, 5, 6, 7))
        ok, why = r.mount_validated
        state = "confirmed (validation cases pass)" if ok else f'<span class="pending">{PENDING}</span>: validation fails'
        fell = [m["ref"] for m in r.mounts if m["error"] is not None and m["group"] in
                {d.name for d in r.decaps if d.mounts}]
        out += _kv([
            ("Computed mounting L", f"{state}: {_e(why)}"),
            ("Mounting L model", "ESL = body ESL (the project's esl_body_h when given, else the package table: an "
                                 "unconfirmed default) + mounting L computed per part "
                                 "from the pads, escapes and vias to the plane pair; the parts of a group in parallel, each "
                                 f"with its own L. Not modelled: plane spreading from each decap to the load (every decap "
                                 f"is lumped at one node). Formula sources: {_e(FORMULA_SOURCES)}"),
            ("Flat default mounting L", ("none" if not fell else
                                         f"{_e(', '.join(fell))}: {eng(MOUNTING_L, 'H')} (see warnings)")),
        ])
    else:
        out = _table(["Decap group", "n", "C", "ESR", "ESL", "derate", "source", "status"], rows, (1, 2, 3, 4, 5))
    out += _kv([("VRM model", f'<span class="n">{eng(vrm.r, "Ω")}, {eng(vrm.l, "H")}</span>, source {_e(vrm.source)}: {vstate}')])
    return out


def _fine_grid(dc: DcResult) -> str:
    c = dc.local
    return (f"{c.delta * 100:.2f} % with h = {eng(c.h, 'm')} around the pads of {_e(', '.join(c.refs))} "
            f"({c.outside * 100:.2f} % from the copper elsewhere), tolerance {CONVERGENCE_TOL * 100:g} %")


def _convergence(dc: DcResult, pdn: PdnResult) -> str:
    if dc.tree is not None:  # one check for the whole loss of each load, over every net it passes
        delta = f"{dc.delta * 100:.2f} %" if math.isfinite(dc.delta) else "not a number"
        return _kv([("DC mesh of this net", f'<span class="n">h = {eng(dc.h_used, "m")}</span>'),
                    ("Largest change of a load's total Δ", f'<span class="n">{delta}</span>, tolerance '
                     f"{CONVERGENCE_TOL * 100:g} % (changes of the supply and of the ground added as sizes)"),
                    ("DC state", "converged" if dc.converged else '<span class="bad">NOT CONVERGED</span>'), _sweep(pdn)])
    hist = " → ".join(f"{eng(h, 'm')}: {eng(v, 'V')}" for h, v in dc.history)
    state = "converged" if dc.converged else '<span class="bad">NOT CONVERGED</span>'
    delta = f"{dc.delta * 100:.2f} %" if math.isfinite(dc.delta) else "none (cell limit stopped refinement)"
    fine = []
    if dc.local is not None:
        delta = f"{dc.local.grid_delta * 100:.2f} %"
        fine = [("Fine-grid check Δ", f'<span class="n">{_fine_grid(dc)}</span>')]
    grid = _kv([
        ("DC mesh", f'<span class="n">h = {eng(dc.h_used, "m")}</span> (starting from the net extent / {CELLS_ACROSS}, refined by 2)'),
        ("Change at the last refinement Δ", f'<span class="n">{delta}</span>, tolerance {CONVERGENCE_TOL * 100:g} %'),
        *fine,
        ("DC state", state),
        ("Solve history (h: max drop)", f'<span class="n">{_e(hist)}</span>'),
        ("DC drop band (copper ±10 %)", f'<span class="n">{eng(dc.band[0], "V")} to '
         + (f'{eng(dc.band[1], "V")}</span>' if math.isfinite(dc.band[1]) else "a supply that collapses</span>")),
        _sweep(pdn),
    ])
    return grid


def _sweep(pdn: PdnResult) -> tuple[str, str]:
    return ("PDN sweep", f'<span class="n">{len(pdn.f)} points, {eng(float(pdn.f.min()), "Hz")} to '
                         f'{eng(float(pdn.f.max()), "Hz")}</span>, refined around every local maximum of |Z|')


def _warning_list(ws) -> str:
    if not ws:
        return "<p>None.</p>"
    return "<ul>" + "".join(f'<li class="sev-{_e(severity_of(w))}"><b>{_e(severity_of(w))}</b>: {_e(w)}</li>' for w in ws) + "</ul>"


def _findings(fs: list[Finding]) -> str:
    if not fs:
        return "<p>No findings.</p>"
    out = []
    for f in fs:
        where = []
        if f.layer:
            where.append(_e(f.layer))
        if f.at_mm:
            where.append(f"({f.at_mm[0]:.1f}, {f.at_mm[1]:.1f}) mm")
        if f.f_hz:
            where.append(eng(f.f_hz, "Hz"))
        out.append(
            f'<div class="finding sev-{_e(f.severity)}"><div class="fh"><span class="badge">{_e(f.severity.upper())}</span> '
            f'<span class="n">{_e(f.id)}</span> {_e(f.title)}</div>'
            f'<div class="fv n">{_e(f.value)} against {_e(f.limit)}' + (f" · {' · '.join(where)}" if where else "") + "</div>"
            f"<p><b>Why.</b> {_e(f.why)}</p><p><b>Fix.</b> {_e(f.fix)}</p></div>")
    return "".join(out)


def _drop_maps(dc: DcResult, board: Board) -> str:
    """One map per copper layer of the board, in stackup order; a layer with no copper of the net has an
    empty (transparent) map, so every layer is visibly accounted for."""
    s = dc.solution
    by_layer = {g.layer: s.drop_map(i) for i, g in enumerate(s.grids)}
    finite = np.concatenate([m[np.isfinite(m)] for m in by_layer.values()]) if by_layer else np.empty(0)
    vmax = float(finite.max() * 1e3) if finite.size else 1.0
    vmax = vmax if vmax > 0 else 1.0
    shape = s.grids[0].ny, s.grids[0].nx
    figs = []
    for c in board.stackup.copper:
        m = by_layer.get(c.name)
        cap = (f"{m.shape[1]} × {m.shape[0]} cells of {eng(s.grids[0].h, 'm')}" if m is not None
               else "no copper of this net")
        m = np.full(shape, np.nan) if m is None else m
        figs.append(f'<figure><img src="{_drop_png(m, vmax)}" width="{m.shape[1]}" height="{m.shape[0]}" '
                    f'alt="IR drop map of {_e(c.name)}"/><figcaption>{_e(c.name)}: {cap}</figcaption></figure>')
    return (f'<p>Drop from the source in mV, Turbo colormap, one scale for every layer; transparent where there is '
            f'no copper.</p>{_legend_svg(vmax)}<div class="maps">{"".join(figs)}</div>')


_CSS = """
@page { size: A4; margin: 14mm }
* { box-sizing: border-box }
body { font: 10pt/1.4 system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; color: #111; margin: 0 auto; max-width: 182mm; padding: 6mm }
.n, td.n, .fv, code { font-family: ui-monospace, "SF Mono", "Cascadia Mono", Consolas, "DejaVu Sans Mono", monospace; font-size: 9pt }
h1 { font-size: 17pt; margin: 0 0 2mm } h2 { font-size: 12pt; margin: 6mm 0 2mm; border-bottom: 1px solid #999; padding-bottom: 1mm; break-after: avoid }
h3 { font-size: 10pt; margin: 4mm 0 1mm; break-after: avoid }
table { border-collapse: collapse; width: 100%; margin: 1mm 0 2mm; break-inside: avoid }
th, td { border: 1px solid #bbb; padding: 1mm 2mm; text-align: left; vertical-align: top } th { background: #eee; font-weight: 600 }
td.n { text-align: right } table.kv th { width: 42mm }
.verdict { border: 3px solid #555; padding: 3mm 4mm; margin: 3mm 0; break-inside: avoid }
.verdict .word { font-size: 24pt; font-weight: 700; letter-spacing: .04em }
.verdict.FAIL { border-color: #b3261e; background: #fdecea } .verdict.FAIL .word { color: #b3261e }
.verdict.PASS { border-color: #1e7b34; background: #e9f6ec } .verdict.PASS .word { color: #1e7b34 }
.verdict.NOT-SIGNED-OFF { border-color: #9a6700; background: #fff4d6 } .verdict.NOT-SIGNED-OFF .word { color: #7a5200 }
.pending { color: #7a5200; font-weight: 600 } .bad { color: #b3261e; font-weight: 700 }
.badge { display: inline-block; border: 1px solid #555; padding: 0 1.5mm; font-size: 8pt; font-weight: 700 }
.unvalidated-badge { display: inline-block; background: #7a5200; color: #fff; padding: 0 2mm; font-weight: 700; font-size: 8pt }
.finding { border-left: 4px solid #888; padding: 1mm 3mm; margin: 2mm 0; break-inside: avoid }
.finding.sev-fail { border-color: #b3261e } .finding.sev-warn { border-color: #9a6700 } .finding.sev-info { border-color: #4a6fa5 }
.finding p { margin: 1mm 0 } .fh { font-weight: 600 } .fv { color: #333 }
ul { margin: 1mm 0; padding-left: 5mm } li { margin: .5mm 0 } .sev-unvalidated b { color: #7a5200 }
svg.zplot { width: 100%; height: auto; break-inside: avoid; font-family: system-ui, sans-serif }
.zplot .grid { stroke: #ddd } .zplot .frame { fill: none; stroke: #666 } .zplot .band { fill: #4a6fa5; fill-opacity: .18; stroke: none }
.zplot .z { fill: none; stroke: #1b4f9c; stroke-width: 1.6 } .zplot .target { stroke: #b3261e; stroke-width: 1.4 } .zplot .dashed { stroke-dasharray: 6 4 }
.zplot .marker { fill: #fff; stroke: #111; stroke-width: 1.5 } .zplot .M1 { fill: #b3261e } .zplot .M2 { fill: #1b4f9c } .zplot .M3 { fill: #7a5200 }
.zplot .tick { font-size: 10px; fill: #333 } .zplot .mlabel, .zplot .axis { font-size: 11px; fill: #111 }
svg.legend { width: 70mm; height: auto; display: block; margin: 1mm 0 } svg.legend .tick { font: 9px ui-monospace, Consolas, monospace; fill: #333 }
.maps { display: flex; flex-wrap: wrap; gap: 4mm } figure { margin: 0; break-inside: avoid; max-width: 86mm }
figure img { max-width: 86mm; height: auto; image-rendering: pixelated; border: 1px solid #999; background: #001023 } figcaption { font-size: 8.5pt; color: #333 }
.meta { color: #333 } .meta span { margin-right: 4mm }
"""


def _budget_mode_line(spec: RailSpec, ret: ReturnResult | None, return_error: str | None) -> str:
    if budget_mode(spec) == RAIL:
        return "Budget mode: rail drop only (Include GND return in budget: off)."
    state = (f"return net {_e(ret.net)} solved" if ret is not None else
             f'<span class="bad">GND return not solved: {_e(return_error or "the return solve was not run")}</span>')
    return (f"Budget mode: rail drop + GND rise of this rail's own return (Include GND return in budget: on); "
            f"{state}.")


def _drop_table(spec: RailSpec, dc: DcResult, ret: ReturnResult | None) -> str:
    """Per load: current, rail drop, GND rise and their total; the GND columns count only in the rail+return mode."""
    totals = load_totals(spec, dc, ret)
    on = budget_mode(spec) == RAIL_RETURN
    rows = []
    for ref, amps in spec.sinks:
        drop = dc.solution.load_drops.get(ref)
        if drop is None:
            continue
        if totals is not None:
            rise, total = eng(ret.load_rise_v[ref], "V"), eng(totals[ref], "V")
        elif on:
            rise, total = '<span class="bad">not solved</span>', "-"
        else:
            rise, total = "not in budget", eng(drop, "V")
        rows.append([_e(ref), eng(amps, "A"), eng(drop, "V"), rise, total])
    return _table(["Load", "Current", "Rail drop", "GND rise", "Total"], rows, (1, 2, 3, 4))


def _tree_section(spec: RailSpec, dc: DcResult) -> str:
    """The rail's worst case in the power tree, load by load."""
    t = dc.tree
    rows = [[_e(x.ref) + (" (calculated input current)" if x.calculated else ""), eng(x.copper_v, "V"), eng(x.links_v, "V"),
             eng(x.ground_v, "V") + (" (not counted)" if x.ground_v < 0 else ""), eng(x.offset_v, "V"),
             f"<b>{eng(x.total_v, 'V')}</b>", eng(x.above_v, "V"), _e(", ".join(x.at_min)) or "none"]
            for x in t.loads.values()]
    return (f"<p>Solved in the power tree with every other rail on {_e(spec.ref_net)}. Fed by {_e(t.feeder)}, set to "
            f"{eng(t.set_v, 'V')}; 0 V is {_e(t.reference)}'s {_e(spec.ref_net)} pads. Each load is checked at its own worst "
            "combination of load currents and converter efficiencies, an upper bound. The maps show full load.</p>"
            + (f"<p>Ignored by the user, their current is not in this result: {_e(', '.join(t.ignored))}.</p>" if t.ignored else "")
            + _table(["Load", "Supply copper", "Series parts", f"{_e(spec.ref_net)} rise", "Set-point offset", "Total",
                      "Highest above nominal", "Loads at lowest current"], rows, (1, 2, 3, 4, 5, 6)))


def _return_convergence(spec: RailSpec, ret: ReturnResult | None, return_error: str | None) -> str:
    if budget_mode(spec) == RAIL:
        return ""
    if ret is None:
        text = f'<span class="bad">not solved</span>: {_e(return_error or "the return solve was not run")}'
    else:
        r = ret.dc
        delta = f"Δ {(r.delta if r.local is None else r.local.grid_delta) * 100:.2f} %" if math.isfinite(r.delta) else "Δ none (cell limit stopped refinement)"
        text = (f'<span class="n">h = {eng(r.h_used, "m")}, {delta}{"" if r.local is None else "; fine-grid check " + _fine_grid(r)}</span>, '
                + ("converged" if r.converged else '<span class="bad">NOT CONVERGED</span>'))
    return _kv([(f"GND return ({_e(spec.ref_net)}) mesh", text)])


def _return_warnings(spec: RailSpec, ret: ReturnResult | None) -> str:
    return f"<h3>GND return</h3>{_warning_list(ret.dc.warnings)}" if ret and budget_mode(spec) == RAIL_RETURN else ""


def render_report(board: Board, project_name: str, spec: RailSpec, dc: DcResult, pdn: PdnResult,
                  generated_at: str, overrides: dict[str, str] | None = None, *, ret: ReturnResult | None = None,
                  return_error: str | None = None) -> str:
    """The sign-off report as one self-contained HTML page. `overrides`: the project's class overrides (R65).
    `ret` / `return_error`: the rail's GND return result or why it was not solved (they count with gnd_in_budget)."""
    findings, status, word, reason = assess(board, spec, dc, pdn, overrides, ret=ret, return_error=return_error)
    passed = budget_passed(dc, budget_mode(spec), load_totals(spec, dc, ret))
    label = verdict_label(word, findings)
    band = band_note(spec, dc, load_totals(spec, dc, ret))
    dc_warnings = [*dc.warnings, band] if band is not None else dc.warnings
    ret_warnings = ret.dc.warnings if ret and budget_mode(spec) == RAIL_RETURN else []
    unval = [w for w in [*board.warnings, *dc.warnings, *ret_warnings, *pdn.warnings] if severity_of(w) == UNVALIDATED]
    board_file = Path(board.source_path).name
    source = (f"LIVE from KiCad (unsaved edits possible), snapshot {board_file}" if board.live else "KiCad board file")
    ok_status = status == "validated"
    status_html = ('<p><b>validated</b>: no assumption outside the validated range applies.</p>' if ok_status else
                   '<p><span class="unvalidated-badge">UNVALIDATED</span> '
                   f'{_e(status.removeprefix("unvalidated: "))}</p>')
    unval_html = ("<h3>Unvalidated warnings</h3>" + _warning_list(unval)) if unval else ""
    dc_line = (f'<p class="n">Max drop {eng(dc.solution.max_drop, "V")} (band {eng(dc.band[0], "V")} to '
               f'{eng(dc.band[1], "V")}) against a budget of {eng(dc.budget_v, "V")} at '
               f'{_e(max(dc.solution.load_drops, key=dc.solution.load_drops.get)) if dc.solution.load_drops else "-"}: '
               f'{"pass" if passed else "fail" if passed is False else "not evaluated"}'
               f'{"" if dc.converged else "; NOT CONVERGED"}.</p>') if dc.budget_v is not None else ""
    if dc.tree is not None:
        w = dc.tree.worst
        dc_line = (f'<p class="n">Worst-case total drop {eng(w.total_v, "V")} at {_e(w.ref)} against a budget of '
                   f'{eng(dc.budget_v, "V")}: {"pass" if passed else "fail"}{"" if dc.converged else "; NOT CONVERGED"}.</p>'
                   f'{_tree_section(spec, dc)}')
    else:
        dc_line = f"<p>{_budget_mode_line(spec, ret, return_error)}</p>{dc_line}{_drop_table(spec, dc, ret)}"
    m1, m2, m3 = (pdn.markers.get(k) for k in ("M1", "M2", "M3"))
    marks = [f"M1 worst over target: " + (f"{eng(m1[1], 'Ω')} at {eng(m1[0], 'Hz')}" if m1 else "none"),
             f"M2 at {eng(pdn.f_max, 'Hz')}: {eng(m2[1], 'Ω')}" if m2 else "M2: none",
             "M3 first plane mode: " + (f"{eng(m3[0], 'Hz')} ({eng(m3[1], 'Ω')})" if m3 else "no plane model")]
    cls = word.replace(" ", "-")
    plane = f"<h2>Plane model</h2>{_plane_model(spec, pdn)}\n" if pdn.model == "2d" else ""
    if pdn.fullwave is not None:
        plane += f"<h2>Full-wave check</h2>{_fullwave(pdn)}\n"
    body = f"""<h1>EM Solver sign-off report</h1>
<div class="meta"><span>Project <b>{_e(project_name)}</b></span><span>Rail <b class="n">{_e(spec.net)}</b></span><span>Generated {_e(generated_at)}</span></div>
{_kv([("Source", _e(source)), ("Board file", _e(board_file)), ("Input SHA-256", f'<span class="n">{_e(board.sha256)}</span>'),
      ("Engine version", f'<span class="n">emsolver {_e(__version__)}</span>'), ("Generated at", _e(generated_at))])}
<h2>Verdict</h2>
<div class="verdict {cls}"><div class="word">{label}</div><div>{_e(reason)}</div></div>
<h2>Assumptions</h2>{_assumptions(board, spec, rail_class(board, spec, overrides))}
<h2>Model sources</h2>{_model_sources(pdn)}
<h2>Convergence</h2>{_convergence(dc, pdn)}{"" if dc.tree else _return_convergence(spec, ret, return_error)}
{plane}<h2>Validation status</h2>{status_html}{unval_html}
<h2>Results</h2><h3>DC IR drop</h3>{dc_line}{_drop_maps(dc, board)}
<h3>PDN impedance</h3><p class="n">Z target {eng(pdn.z_target, 'Ω')}, solid up to {eng(pdn.f_max, 'Hz')} and dashed beyond; band = tolerance corners (ESL, derating, εr). {_e(' · '.join(marks))}.</p>{z_plot_svg(pdn)}
<h2>Findings</h2>{_findings(findings)}
<h2>Warnings</h2><h3>Board</h3>{_warning_list(board.warnings)}<h3>DC</h3>{_warning_list(dc_warnings)}{_return_warnings(spec, ret)}<h3>PDN</h3>{_warning_list(pdn.warnings)}
"""
    return (f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
            f'<meta http-equiv="Content-Security-Policy" content="{_CSP}"><title>Sign-off report: {_e(project_name)} '
            f'{_e(spec.net)}: {label}</title><style>{_CSS}</style></head><body>{body}</body></html>\n')
