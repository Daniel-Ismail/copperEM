"""What is wrong with a rail solved in the power tree, why, and what to change; and its wire form."""

from __future__ import annotations

from dataclasses import replace

from ..dc.return_net import ReturnResult
from ..dc.run import CU_THICKNESS_TOL, DcResult
from ..findings import MM, Finding, _copper_current, _finish, _hotspot, _make, _nearby_vias, _pt, _via_current, \
    _zone_fill_findings, eng
from ..model import Board
from ..project import RailSpec
from .solve import LoadOutcome, RailOutcome, TreeResult
from .tree import tree_to_dict


def tree_spec(spec: RailSpec, res: TreeResult) -> RailSpec:
    """The rail as the tree solved it: fed by the tree's part, the ground above its converter's reference in the budget, and
    the calculated currents of the converters it feeds in place of typed ones."""
    dc, _ = res.rails[spec.net]
    t: RailOutcome = dc.tree
    typed = dict(spec.sinks)
    sinks = [(ref, res.currents[spec.net][ref] if x.calculated else typed.get(ref, 0.0)) for ref, x in t.loads.items()]
    return replace(spec, source_ref=t.feeder, return_ref=t.reference, sinks=sinks, gnd_in_budget=True, temp_c=res.temp_c)


def parts_text(x: LoadOutcome, ground: str) -> str:
    """The parts of a load's worst case, those that are zero left out."""
    out = [f"{eng(x.copper_v, 'V')} in the supply copper"]
    if x.links_v:
        out.append(f"{eng(x.links_v, 'V')} in series parts")
    if x.ground_v > 0:
        out.append(f"{eng(x.ground_v, 'V')} of {ground} rise")
    if x.offset_v:
        out.append(f"{eng(x.offset_v, 'V')} because the supply is set {'below' if x.offset_v > 0 else 'above'} the rail's nominal")
    return ", ".join(out[:-1]) + (" and " if len(out) > 1 else "") + out[-1]


def _largest(x: LoadOutcome, spec: RailSpec, at: str, near: str) -> str:
    """What to change first: the largest part of the loss."""
    parts = {"copper": x.copper_v, "links": x.links_v, "ground": x.ground_v, "offset": x.offset_v}
    top = max(parts, key=parts.get)
    return {"copper": f"The supply copper takes the most: widen it where the current crowds{near}, or take the converter's "
                      f"feedback nearer to {x.ref}.",
            "links": f"The series parts take the most: use a lower resistance, or take the converter's feedback from behind "
                     "them.",
            "ground": f"The {spec.ref_net} rise takes the most: add {spec.ref_net} vias at {x.ref} and widen the "
                      f"{spec.ref_net} copper between it and {at}.",
            "offset": f"The supply is set {eng(x.offset_v, 'V')} below the rail's nominal voltage: set it to the "
                      "nominal, or correct the rail's voltage."}[top]


def tree_findings(board: Board, spec: RailSpec, dc: DcResult, ret: ReturnResult) -> list[Finding]:
    t: RailOutcome = dc.tree
    items = []
    s = dc.solution
    hot = _hotspot(dc)
    conn = [v for v in s.vias if v.connected]
    top = max(conn, key=lambda v: abs(v.current)) if conn else None
    near = f" ({hot[0]} near {_pt(hot[1], hot[2])})" if hot else ""
    place = {"net": spec.net, "layer": hot[0] if hot else None, "vias": _nearby_vias(conn, top, hot)}
    for text in t.problems:
        items.append(_make("TREE-HEADROOM", "fail", f"The converter of {spec.net} cannot hold its output", text + ".",
                           "Raise its input voltage, lower the drop in front of it, or choose a converter for this range.",
                           "", "", net=spec.net))
    for ref, x in t.loads.items():
        pad = next((p for p in board.pads if p.ref == ref and p.net == spec.net), None)
        at = (pad.center[0] * MM, pad.center[1] * MM) if pad else None
        least = f" This worst case has {', '.join(x.at_min)} at the lowest current." if x.at_min else ""
        if x.total_v > t.budget_v:
            items.append(_make(
                "DC-DROP", "fail", f"Total drop at {ref} exceeds budget",
                f"At its worst load combination {ref} loses {eng(x.total_v, 'V')} against a budget of "
                f"{eng(t.budget_v, 'V')} ({spec.budget_pct:g} % of {spec.voltage:g} V): {parts_text(x, spec.ref_net)}.{least}",
                _largest(x, spec, t.reference, near), eng(x.total_v, "V"), eng(t.budget_v, "V"), at_mm=at, parts=(ref,),
                **place))
        elif x.thin_copper_v > t.budget_v:
            items.append(_make(
                "DC-BAND", "warn", f"Total drop at {ref} passes only at nominal copper",
                f"The worst case of {eng(x.total_v, 'V')} passes, but with copper {CU_THICKNESS_TOL * 100:g} % thinner it is "
                + (eng(x.thin_copper_v, "V") if x.thin_copper_v < float("inf") else "a supply that collapses")
                + f" against {eng(t.budget_v, 'V')}, so the pass depends on fab copper.",
                _largest(x, spec, t.reference, near), eng(x.thin_copper_v, "V"), eng(t.budget_v, "V"), at_mm=at, parts=(ref,),
                **place))
        if x.above_v > t.budget_v:
            items.append(_make(
                "TREE-RISE", "fail", f"{ref} can sit too far above its nominal voltage",
                f"At light load elsewhere {ref} can be {eng(x.above_v, 'V')} above {spec.voltage:g} V, more than the budget of "
                f"{eng(t.budget_v, 'V')}: the sense point is behind it, or the ground at {ref} falls below {t.reference}'s.",
                f"Take the converter's feedback nearer to {ref}, or shorten the copper between {ref} and the sense point.",
                eng(x.above_v, "V"), eng(t.budget_v, "V"), at_mm=at, parts=(ref,), **place))
    g = ret.dc.solution
    items += _via_current(board, s.vias) + _copper_current(board, s, spec.net)
    items += _via_current(board, g.vias, " (shared ground)") + _copper_current(board, g, spec.ref_net, " (shared ground)")
    items += _zone_fill_findings(board, spec)
    return _finish(items)


# ---- wire ------------------------------------------------------------------------------------------------------------

def load_dict(x: LoadOutcome) -> dict:
    return {"ref": x.ref, "total_v": x.total_v, "copper_v": x.copper_v, "links_v": x.links_v, "ground_v": x.ground_v,
            "offset_v": x.offset_v, "above_v": x.above_v, "thin_copper_v": _finite(x.thin_copper_v),
            "delta": _finite(x.delta), "calculated": x.calculated, "at_min": list(x.at_min)}


def outcome_dict(t: RailOutcome) -> dict:
    return {"feeder": t.feeder, "set_v": t.set_v, "reference": t.reference, "budget_v": t.budget_v, "passed": t.passed,
            "loads": [load_dict(x) for x in t.loads.values()], "problems": list(t.problems),
            "ignored": list(t.ignored)}


def tree_dict(res: TreeResult) -> dict:
    """The tree's operating point at full load and each rail's outcome."""
    return {"tree": tree_to_dict(res.tree), "temp_c": res.temp_c, "supply_a": res.supply_a,
            "converters": [{"ref": c.ref, "kind": c.kind, "out_net": c.out_net, "v_in": c.v_in, "i_in": c.i_in,
                            "i_out": c.i_out, "ground_a": c.ground_a, "loss_w": c.loss_w, "v_in_min": c.v_in_min,
                            "v_in_max": c.v_in_max} for c in res.converters],
            "links": [dict(x) for x in res.links],
            "rails": {net: outcome_dict(dc.tree) for net, (dc, _) in res.rails.items()}}


def _finite(x: float) -> float | None:
    return x if abs(x) < float("inf") and x == x else None
