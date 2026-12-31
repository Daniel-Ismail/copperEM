"""The signal integrity results for the app, for a file, and as the sign-off page."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .. import __version__
from ..findings import MM
from ..model import Board
from ..notes import note_dict
from ..report import _CSP, _CSS, LIVE_REASON, _e, _findings, _kv, _table, _warning_list
from .field import CONVERGENCE_TOL
from .judge import PS, Check, Verdict
from .run import EPS_VAR, THICKNESS_VAR, WIDTH_VAR, SiResult

FORMAT = 1  # of signals.json
STATUS = {"pass": "Pass", "warn": "Pass with a warning", "fail": "Fail", "held": "Not signed off"}
_UM = 1e6


def _r(v: float | None, n: int = 4) -> float | None:
    return None if v is None else round(v, n)


def _rect(r) -> list[float]:
    return [round(v * _UM, 2) for v in (r.x0, r.z0, r.x1, r.z1)]


def _check(c: Check) -> dict:
    return {"kind": c.kind, "label": c.label, "nets": list(c.nets), "status": c.status, "passed": c.passed, "held": c.held,
            "warnings": c.warnings, "z_min": _r(c.z_min, 2), "z_max": _r(c.z_max, 2), "z_mean": _r(c.z_mean, 2),
            "out": [{"net": s.net, "layer": s.layer, "at_mm": [_r(v * MM) for v in s.at], "length_mm": _r(s.length * MM),
                     "z": _r(s.z, 2), "rho": _r(s.rho, 6)} for s in c.out],
            "rho": _r(c.rho, 6), "rho_limit": _r(c.rho_limit, 6),
            "skew_ps": _r(None if c.skew is None else c.skew * PS), "skew_passed": c.skew_passed,
            "delay_ps": _r(None if c.delay is None else c.delay * PS, 3),
            "length_mm": _r(None if c.length is None else c.length * MM),
            "spread": None if c.spread is None else _r(c.spread * _scale(c)),
            "unit": c.unit, "rows": [{"nets": list(r.nets), "start": r.start, "end": r.end,
                                        "delay_ps": _r(None if r.delay is None else r.delay * PS, 3),
                                        "length_mm": _r(None if r.length is None else r.length * MM),
                                        "off": None if r.off is None else _r(r.off * _scale(c))} for r in c.rows]}


def _scale(c: Check) -> float:
    return PS if c.unit == "ps" else MM


def si_dict(board: Board, res: SiResult, v: Verdict) -> dict:
    """The result in mm, um, ohm and ps. pieces: one row per piece of `fields`."""
    layers = [c.name for c in board.stackup.copper]
    nets = []
    for s in res.signals:
        for n in s.nets:
            own = [p for p in s.pieces if p.net == n]
            nets.append({"net": n, "signal": list(s.nets), "pieces": [
                [*(_r(c * MM) for c in (*p.a, *p.b)), _r(p.width * MM), layers.index(p.layer), _r(p.z_single, 2), _r(p.z_diff, 2),
                 _r(p.delay * PS), p.section, p.own, int(p.in_pad) + 2 * p.coupled + 4 * p.broken] for p in own]})
    paths = [{"nets": list(s.nets), "ends": [
        {"start": f"{t.path.start.ref}.{t.path.start.number}", "end": f"{t.path.end.ref}.{t.path.end.number}",
         "delay_ps": _r(t.delay * PS, 3), "length_mm": _r(t.path.length * MM), "package_ps": _r(t.package * PS, 3),
         "vias_mm": _r(t.via_length * MM), "by_layer_mm": {k: _r(x * MM) for k, x in t.by_layer.items()},
         "steps": [{"kind": x.kind, "net": x.net, "layer": x.layer, **({"layer2": x.layer2} if x.layer2 else {}),
                    **({"ref": x.ref} if x.ref else {}), "length_mm": _r(x.length * MM), "width_mm": _r(x.width * MM),
                    "edge": e} for e, x in zip(t.path.edges, t.path.steps)],
         "stubs": [{"length_mm": _r(x.length * MM), "at_mm": [_r(c * MM) for c in x.at], "end": x.end, "kind": x.kind}
                   for x in t.path.stubs]} for t in s.travels],
        "unreached": [{"pin": p, "why": w} for p, w in s.unreached],
        "breaks": [{"net": b.net, "layer": b.layer, "at_mm": [_r(c * MM) for c in b.at], "length_mm": _r(b.length * MM)}
                   for b in s.breaks]} for s in res.signals]
    sections = [{"signals": [_rect(r) for r in s.signals], "refs": [_rect(r) for r in s.refs],
                 "slabs": [[round(a * _UM, 2), round(b * _UM, 2), e] for a, b, e in s.slabs],
                 "coats": [[round(c.z * _UM, 2), round(c.t * _UM, 2), c.eps_r, c.up] for c in s.coats],
                 "z0": [_r(q.z0, 2) for q in f.lines()], "eps_eff": [_r(q.eps_eff) for q in f.lines()],
                 "c_pf_m": [[_r(x * 1e12, 3) for x in row] for row in f.c.tolist()],
                 "l_nh_m": [[_r(x * 1e9, 3) for x in row] for row in f.inductance().tolist()],
                 "delta": _r(f.delta, 5), "converged": f.converged} for s, f in zip(res.sections, res.solved)]
    return {"signed": v.signed, "checks": [_check(c) for c in v.checks], "findings": [f.to_dict() for f in v.findings],
            "layers": layers, "nets": nets, "paths": paths, "sections": sections,
            "fields": ["x0", "y0", "x1", "y1", "width", "layer", "z", "z_diff", "delay_ps", "section", "own", "flags"],
            "layer_delay_ps_mm": {k: _r(x * PS / MM) for k, x in res.layer_delay.items()},
            "references": res.refs, "accepted": [{"net": b.net, "layer": b.layer, "at_mm": [_r(c * MM) for c in b.at],
                                                  "length_mm": _r(b.length * MM), "reason": r} for b, r in v.accepted],
            "unused_accepted": [{"net": a.net, "layer": a.layer, "x_mm": a.x_mm, "y_mm": a.y_mm} for a in v.unused],
            "warnings": [note_dict(w) for w in res.warnings]}


def save_signals(f: Path, board: Board, res: SiResult, v: Verdict) -> Path:
    """Every cross-section's capacitance and inductance per metre and every net's path (docs/signals-json.md)."""
    head = {"format": FORMAT, "engine": __version__, "board": Path(board.source_path).name, "sha256": board.sha256}
    f.write_text(json.dumps({**head, **si_dict(board, res, v)}, separators=(",", ":")), encoding="utf-8")
    return f


# ---- the page --------------------------------------------------------------------------------------------------------

def overall(v: Verdict) -> tuple[str, str]:
    """(PASS | FAIL | NOT SIGNED OFF, one line why)."""
    n = {s: sum(c.status == s for c in v.checks) for s in STATUS}
    if n["fail"]:
        return "FAIL", f"{n['fail']} of {len(v.checks)} checks fail."
    if n["held"] or not v.checks:
        return "NOT SIGNED OFF", f"{n['held']} of {len(v.checks)} checks cannot be signed off yet; the table says why."
    tail = f", {n['warn']} of them with a warning" if n["warn"] else ""
    look = sum(f.severity == "warn" for f in v.findings)
    return "PASS", f"All {len(v.checks)} checks pass{tail}." + (
        f" {look} finding{'s' * (look > 1)} to look at below." if look else "")


def _num(x: float | None, k: float = 1.0, digits: int = 1) -> str:
    return "-" if x is None else f"{x * k:.{digits}f}"


def _status(c: Check) -> str:
    more = "; ".join([*c.held, *c.warnings])
    cls = {"fail": "bad", "held": "pending"}.get(c.status, "")
    return f'<span class="{cls}">{STATUS[c.status]}</span>' + (f"<br>{_e(more)}" if more else "")


def _impedance_table(res: SiResult, v: Verdict) -> str:
    rows = []
    by_label = {t.label: t for t in res.spec.targets}
    for c in v.checks:
        if c.kind != "impedance":
            continue
        t = by_label[c.label]
        rise = f", rise {t.rise_ps:g} ps" if t.rise_ps else ""
        rows.append([" / ".join(map(_e, c.nets)), f"{_e(c.label)}: {t.ohm:g} Ω {'diff ' if t.kind == 'diff' else ''}±{t.tol_pct:g} %{rise}",
                     f"{_num(c.z_min)} to {_num(c.z_max)}", _num(sum(s.length for s in c.out), MM, 2) if c.out else "0",
                     _num(c.delay, PS), _num(c.length, MM, 2),
                     _num(c.skew, PS, 2) + (f" (max {t.skew_ps:g})" if t.skew_ps is not None else "") if t.kind == "diff" else "",
                     _status(c)])
    if not rows:
        return "<p>No impedance target was set.</p>"
    return _table(["Net", "Target", "Impedance (Ω)", "Outside (mm)", "Delay (ps)", "Length (mm)", "Skew (ps)", "Status"], rows,
                  (2, 3, 4, 5, 6))


def _match_tables(res: SiResult, v: Verdict) -> str:
    out = []
    by_name = {g.name: g for g in res.spec.groups}
    for c in v.checks:
        if c.kind != "match":
            continue
        g = by_name[c.label]
        k, digits = (PS, 2) if g.unit == "ps" else (MM, 3)
        rows = [[" / ".join(map(_e, r.nets)), f"{_e(r.start)} to {_e(r.end)}", _num(r.delay, PS, 2), _num(r.length, MM, 3),
                 "-" if r.off is None else f"{r.off * k:+.{digits}f}"] for r in c.rows]
        ref = f", against {_e(g.reference)}" if g.reference else ""
        out.append(f"<h3>{_e(g.name)}</h3><p>Largest difference {_num(c.spread, k, digits)} {g.unit}, limit {g.limit:g} {g.unit}{ref}. "
                   f"{_status(c)}</p>" + _table(["Net", "Path", "Delay (ps)", "Length (mm)", f"Off ({g.unit})"], rows, (2, 3, 4)))
    return "".join(out) or "<p>No matching group was set.</p>"


def render_si_report(board: Board, project_name: str, res: SiResult, v: Verdict, generated_at: str) -> str:
    word, reason = overall(v)
    spec = res.spec
    rough = [s for s in res.solved if not s.converged]
    masks = [m for m in (board.stackup.mask_top, board.stackup.mask_bottom) if m]
    mask = "none in the stackup" if not masks else (
        f"εr {spec.mask_eps_r:g}, entered" if spec.mask_eps_r else
        f"εr {masks[0].eps_r:g}, {'assumed (KiCad default)' if masks[0].assumed else 'from the board file'}")
    dies = sum(1 for s in res.signals for t in s.travels if not t.package)
    package = "in the delay where KiCad has it" + (f"; missing on {dies} paths" if dies else "")
    delays = ", ".join(f"{_e(k)} {x * PS / MM:.3f}" for k, x in res.layer_delay.items())
    accepted = "".join(f"<li>{_e(b.net)} on {_e(b.layer)} at ({b.at[0] * MM:.2f}, {b.at[1] * MM:.2f}) mm, {b.length * MM:.2f} mm: "
                       f"{_e(r)}</li>" for b, r in v.accepted)
    unused = "".join(f"<li>{_e(a.net)} on {_e(a.layer)} at ({a.x_mm:.2f}, {a.y_mm:.2f}) mm: no break there any more, take it out.</li>"
                     for a in v.unused)
    source = f"LIVE from KiCad: {LIVE_REASON}" if board.live else "KiCad board file"
    body = f"""<h1>Signal integrity sign-off report</h1>
<div class="meta"><span>Project <b>{_e(project_name)}</b></span><span>Generated {_e(generated_at)}</span></div>
{_kv([("Source", _e(source)), ("Board file", _e(Path(board.source_path).name)), ("Input SHA-256", f'<span class="n">{_e(board.sha256)}</span>'),
      ("Engine version", f'<span class="n">emsolver {_e(__version__)}</span>')])}
<h2>Verdict</h2>
<div class="verdict {word.replace(' ', '-')}"><div class="word">{word}</div><div>{_e(reason)}</div></div>
<h2>Impedance</h2>{_impedance_table(res, v)}
<h2>Matching</h2>{_match_tables(res, v)}
<h2>Findings</h2>{_findings(v.findings)}
<h2>Accepted broken planes</h2>{f"<ul>{accepted}{unused}</ul>" if accepted or unused else "<p>None.</p>"}
<h2>How it was calculated</h2>
{_kv([("Method", "2D quasi-static field solution of each cross-section cut from the board's copper"),
      ("Cross-sections", f"{len(res.sections)}, each settled within {CONVERGENCE_TOL * 100:g} % between two meshes"
       + (f'; <span class="bad">{len(rough)} did not settle</span>' if rough else "")),
      ("Reference nets", _e(", ".join(res.refs)) or "none"),
      ("Solder mask", _e(mask)),
      ("Etch difference", f"{spec.etch_um:g} µm" if spec.etch_um else "none entered: traces are rectangular"),
      ("Series parts", _e(", ".join(spec.series)) or "none"),
      ("Package delay", _e(package)),
      ("Delay per layer (ps/mm)", delays or "-"),
      ("Fab variation", f"dielectric thickness and trace width ±{THICKNESS_VAR * 100:g} % ({WIDTH_VAR * 100:g} %), dielectric constant "
       f"±{EPS_VAR * 100:g} %, as a root sum of squares; it gives a warning, not a fail")])}
<h3>Left out</h3><ul><li>Skin effect: it raises the impedance by about 1 % at 1 GHz and 3 % at 100 MHz.</li>
<li>Neighbouring signals: a finding names those nearer than one trace width.</li>
<li>Vias: their length counts, their pads do not, so a via's delay reads low.</li>
<li>Bends, connectors and losses.</li>
<li>The method is checked against exact solutions and openEMS, not yet against a measured board.</li></ul>
<h2>Warnings</h2>{_warning_list(res.warnings)}
"""
    return (f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
            f'<meta http-equiv="Content-Security-Policy" content="{_CSP}"><title>Signal integrity: {_e(project_name)}: {word}</title>'
            f"<style>{_CSS}</style></head><body>{body}</body></html>\n")


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
