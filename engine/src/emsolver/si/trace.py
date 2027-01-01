"""One trace, as clicked in KiCad: what its signal's impedance and delay are, and where its reference plane is broken.

A target of the project judges it. Without one the values are only shown: no impedance is ever assumed to be wanted.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import shapely
from shapely.geometry import LineString

from ..arcs import arc_points
from ..classify import classify
from ..findings import MM, Finding
from ..model import Board
from .crosstalk import Crosstalk
from .cuts import reference_nets
from .emission import CLOSE_DB, Antenna, Level
from .judge import PS, Verdict, judge
from .run import Piece, SiResult, _chains, check_si
from .spec import SiError, SiSpec, Target
from .suggest import pairs_of

NEEDS_TARGET = ("SI-IMPEDANCE", "SI-FAB")  # findings that hold the trace against a target


@dataclass(frozen=True)
class Question:
    """What to calculate for a net. by: "target" of the project, "name" (a pair by its two names) or "" (the net alone)."""
    net: str
    spec: SiSpec
    by: str

    @property
    def target(self) -> Target:
        return self.spec.targets[0]


def question(board: Board, net: str, project: SiSpec | None, overrides: dict | None = None,
             netclasses: dict | None = None) -> Question:
    refs = set(reference_nets(board, overrides, netclasses))
    if net not in board.nets:
        raise SiError(f"net {net} is not on the board")
    if net in refs:
        raise SiError(f"{net} is a ground or supply net: click a signal trace")
    routed = {t.net for t in board.tracks} | {a.net for a in board.arcs}
    if net not in routed:
        raise SiError(f"{net} has no track to calculate")
    base = replace(project or SiSpec(), targets=(), groups=())
    if project and (project.targets or project.groups):
        check_si(board, project)
        behind = next((c for c in _chains(board, project) if net in c), (net,))  # with the nets behind its series parts
        for name in dict.fromkeys((net, *behind)):
            for t in project.targets:
                m = next((m for m in t.members() if name in m), None)
                if m:
                    one = replace(t, pairs=(m,)) if t.kind == "diff" else replace(t, nets=m)
                    return Question(net, replace(base, targets=(one,)), "target")
    cls = classify(board, overrides or {}, netclasses or {})
    signals = [n for n in board.nets if n in routed and n not in refs and cls[n].cls not in ("power", "switching")]
    pair = next((p for p in pairs_of(signals) if net in p), None)
    shown = Target("", "diff" if pair else "single", 1.0, 1.0, () if pair else (net,), (pair,) if pair else (), confirmed=True)
    return Question(net, replace(base, targets=(shown,)), "name" if pair else "")


def answer(board: Board, q: Question, res: SiResult, item: str = "") -> tuple[dict, list[Finding]]:
    """The values for the window and the findings. item: the KiCad uuid of the track or arc that was clicked."""
    v: Verdict = judge(board, res)
    c, t, diff = v.checks[0], q.target, q.target.kind == "diff"
    judged = q.by == "target"
    own = res.signal(q.net)
    nets = t.members()[0]
    signals = list({id(s): s for n in nets for s in [res.signal(n)] if s}.values())
    layers = [x.name for x in board.stackup.copper]
    travel = own.travels[0] if own.travels else None
    accepted = {b: why for b, why in v.accepted}
    pieces = [p for s in signals for p in s.pieces]
    d = {
        "net": q.net, "nets": list(nets), "kind": t.kind, "by": q.by,
        "target": {"label": t.label, "ohm": t.ohm, "tol_pct": t.tol_pct, "confirmed": t.confirmed, "status": c.status,
                   "inside": c.passed} if judged else None,
        "z_min": _r(c.z_min, 2), "z_max": _r(c.z_max, 2), "z_mean": _r(c.z_mean, 2),
        "here": _here(board, q.net, item, own.pieces, diff),
        "layers": [_layer(name, [p for p in own.pieces if p.layer == name], diff) for name in layers
                   if any(p.layer == name for p in own.pieces)],
        "path": travel and {"from": f"{travel.path.start.ref}.{travel.path.start.number}",
                            "to": f"{travel.path.end.ref}.{travel.path.end.number}",
                            "delay_ps": _r(travel.delay * PS, 3), "length_mm": _r(travel.path.length * MM)},
        "skew_ps": _r(None if c.skew is None else c.skew * PS, 3), "skew_limit_ps": t.skew_ps if judged else None,
        "breaks": [{"net": b.net, "layer": b.layer, "at_mm": [_r(x * MM) for x in b.at], "length_mm": _r(b.length * MM),
                    "accepted": accepted.get(b)} for s in signals for b in s.breaks],
        "held": c.held,
        "drawing": [[*(_r(x * MM) for x in (*p.a, *p.b)), _r(p.width * MM), layers.index(p.layer), int(p.broken)] for p in pieces],
        "board_layers": layers,
    }
    return d, [f for f in v.findings if judged or f.rule not in NEEDS_TARGET]


def _r(x: float | None, digits: int = 4) -> float | None:
    return None if x is None else round(x, digits)


def _calculated(pieces: list[Piece], diff: bool) -> list[float]:
    return [p.z_diff if diff else p.z_single for p in pieces if p.section >= 0 and not p.in_pad and not p.broken]


def _layer(name: str, pieces: list[Piece], diff: bool) -> dict:
    z = _calculated(pieces, diff)
    planes = {}
    for p in pieces:
        if p.refs and not p.in_pad:
            r = min(p.refs, key=lambda r: r.distance)
            planes[f"{r.net} on {r.layer}"] = planes.get(f"{r.net} on {r.layer}", 0.0) + p.length
    return {"layer": name, "length_mm": _r(sum(p.length for p in pieces) * MM), "z_min": _r(min(z, default=None), 2),
            "z_max": _r(max(z, default=None), 2), "planes": sorted(planes, key=lambda k: -planes[k])}


def _here(board: Board, net: str, item: str, pieces: list[Piece], diff: bool) -> dict | None:
    """The clicked track or arc itself."""
    t = next((x for x in (*board.tracks, *board.arcs) if item and x.uuid == item and x.net == net), None)
    if t is None:
        return None
    line = LineString(arc_points(t.start, t.mid, t.end, max_err=1e-7) if hasattr(t, "mid") else [t.start, t.end])
    on = [p for p in pieces if p.layer == t.layer
          and shapely.distance(line, shapely.points((p.a[0] + p.b[0]) / 2, (p.a[1] + p.b[1]) / 2)) < t.width / 4]
    z = _calculated(on, diff)
    return {"layer": t.layer, "width_mm": _r(t.width * MM), "length_mm": _r(line.length * MM), "z_min": _r(min(z, default=None), 2),
            "z_max": _r(max(z, default=None), 2),
            "delay_ps": _r(sum(p.delay for p in on) * PS, 3), "broken_mm": _r(sum(p.length for p in on if p.broken) * MM)}


def crosstalk_dict(x: Crosstalk, rise: float | None) -> dict:
    """Shares in per cent of the neighbour's swing (of a pair: on each wire), the strongest first."""
    rows = sorted(x.neighbours, key=lambda n: -max(n.near_at(rise), n.far_at(rise))) if rise else x.neighbours
    return {
        "rise_ps": _r(rise and rise * PS, 3),
        "neighbours": [{
            "nets": list(n.nets), "layers": n.layers, "gap_mm": _r(n.gap * MM), "length_mm": _r(n.length * MM),
            "near_pct": _r(100 * float(n.near_at(rise)), 3), "far_pct": _r(100 * float(n.far_at(rise)), 3) if rise else None,
            "full_rise_ps": _r(float(n.full_rise) * PS, 2), "at_mm": [_r(v * MM) for v in n.at], "pieces": n.pieces,
        } for n in rows],
        "left_out_mm": _r(x.left_out * MM), "crowded_mm": _r(x.crowded * MM), "rough": x.rough,
    }


def emission_dict(a: Antenna, levels: list[Level] | None) -> dict:
    """levels: None when the signal's values are not known. An estimate under the limit is never called a pass."""
    worst = max(levels or [], key=lambda v: v.over, default=None)
    if worst is None or not math.isfinite(worst.field):
        estimate = None
    else:
        estimate = {"status": "over" if worst.over > 0 else "close" if worst.over > -CLOSE_DB else "below",
                    "f_mhz": _r(worst.f / 1e6, 3), "field_dbuv": _r(worst.field, 1), "limit_dbuv": worst.limit,
                    "distance_m": worst.distance, "over_db": _r(worst.over, 1), "detour_share": _r(worst.detour_share, 3)}
    why = None
    if levels is not None and estimate is None:
        why = "cut" if not a.closed else "no_plane" if a.z is None else "shielded" if levels else "no_harmonic"
    return {"exposed_mm": _r(a.exposed * MM), "shielded_mm": _r(a.shielded * MM), "loop_mm2": _r(a.area * MM ** 2),
            "breaks": [{"at_mm": [_r(v * MM) for v in d.at], "loop_mm2": None if d.area is None else _r(d.area * MM ** 2),
                        "why": d.why} for d in a.detours],
            "estimate": estimate, "why_not": why}
