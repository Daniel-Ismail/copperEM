"""Results on disk: results.npz (arrays) + manifest.json (numbers, provenance, validation status).

The manifest is deterministic: no timestamps, sorted keys, shortest-repr floats, and a hash of
the array contents instead of the zip file (zip entries carry times)."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict
from pathlib import Path

import numpy as np

from . import __version__
from .dc.run import CELLS_ACROSS, CONVERGENCE_TOL, CU_THICKNESS_TOL, DcResult
from .notes import UNVALIDATED, concerns, note_dict, severity_of
from .pdn.fullwave.compare import source_ranges
from .pdn.run import DERATE_CORNERS, EPS_CORNERS, ESL_CORNERS, PdnResult


def _clean(x):
    if isinstance(x, float):
        return None if not math.isfinite(x) else x
    if isinstance(x, (np.floating,)):
        return _clean(float(x))
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, dict):
        return {str(k): _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    return x


def _dc_entry(r: DcResult) -> dict:
    s = r.solution
    g = s.grids[0]
    return {"converged": r.converged, "delta": r.delta, "h_used": r.h_used, "history": r.history,
            "max_drop_v": s.max_drop, "band_v": [x if math.isfinite(x) else None for x in r.band], "budget_v": r.budget_v, "passed": r.passed,
            "load_drops_v": s.load_drops, "pad_drops_v": s.pad_drops,
            "via_current_max_a": s.via_current_max,
            "grid": {"x0": g.x0, "y0": g.y0, "h": g.h, "nx": g.nx, "ny": g.ny, "layers": [x.layer for x in s.grids]},
            "warnings": [note_dict(w) for w in r.warnings], **({} if r.tree is None else {"tree": _outcome(r.tree)}),
            **({} if r.local is None else {"fine_grid_check": asdict(r.local)})}


def _outcome(t) -> dict:
    from .power.findings import outcome_dict

    return outcome_dict(t)


def _pdn_entry(r: PdnResult) -> dict:
    over = r.markers["M1"]
    p = r.plane
    return {"z_target": r.z_target, "f_max": r.f_max, "markers": r.markers, "passed": over is None,
            "unconfirmed": r.unconfirmed, "warnings": [note_dict(w) for w in r.warnings], "ref_net": r.ref_net,
            "decaps": [{"name": d.name, "n": d.n, "c": d.c, "esr": d.esr, "esl": d.esl, "derate": d.derate,
                        "source": d.source, "confirmed": d.confirmed, "unconfirmed_fields": list(d.unconfirmed_fields),
                        "refs": list(d.refs), **({"esl_body": d.esl_body, "mounts": list(d.mounts)} if d.mounts else {})}
                       for d in r.decaps],
            **({"mounts": r.mounts, "mount_validated": list(r.mount_validated)} if r.mount_validated is not None
               else {}),
            "vrm": None if r.vrm is None else {"r": r.vrm.r, "l": r.vrm.l, "source": r.vrm.source},
            "plane": None if p is None else {"a": p.a, "b": p.b, "d": p.d, "eps_r": p.eps_r, "tan_d": p.tan_d,
                                             "port": list(p.port), "area": p.area},
            **(_plane_entry(r) if r.model == "2d" else {})}


PORT_FIELDS = ("name", "kind", "ref", "connection", "path_mm", "path_r_ohm", "path_l_h", "entries", "shared_with",
               "relief", "plate_pads", "local_h", "local")


def held(p: dict) -> bool:
    """Whether a PdnResult.ports row's relief and plate_pads hold its rail: unless the local field solve corrected
    the port (local "corrected", design 2026-12-23-plate-field-solve §7, Flags), they stand as classification only."""
    return p.get("local") != "corrected"


def relief_held(refs) -> str:
    """The parts whose ports are in the relief form (a pad that reaches its plate only through a thermal relief,
    paths.find_reliefs), named once each in their order, as a hold reason: report.verdict's words, ruling R10.3."""
    refs = list(dict.fromkeys(refs))
    verb = "reaches its plate" if len(refs) == 1 else "reach their plates"
    return f"{', '.join(refs)} {verb} through a thermal relief"


def plate_pad_held(refs) -> str:
    """The parts whose ports are in the plate-pad form (a part with no body strip whose pad lies on its plate,
    paths.find_plate_pads), named once each in their order, as a hold reason: report.verdict's words,
    as relief_held."""
    refs = list(dict.fromkeys(refs))
    if len(refs) == 1:
        return f"{refs[0]} has a pad on its plate"
    return f"{', '.join(refs)} have pads on their plates"


def _plane_entry(r: PdnResult) -> dict:
    """The plane model's fields of a rail's PDN entry (a legacy-model entry has none): the model, the sign-off mesh's
    h, convergence, the validation gate's state, the ports of its port matrix with how each reaches the planes
    (PORT_FIELDS of PdnResult.ports: a path port's path fields too), and the full-wave check (_fullwave_entry; None
    without one)."""
    q = r.quality
    return {"plane_model": r.model, "h_m": q.h if q.h2 is None else q.h2, "converged": q.converged,
            "plane_validated": list(r.validated) if r.validated is not None else None,
            "ports": [{k: p[k] for k in PORT_FIELDS if k in p} for p in r.ports],
            "fullwave": None if r.fullwave is None else _fullwave_entry(r)}


def _fullwave_entry(r: PdnResult) -> dict:
    """The full-wave check in the manifest (spec §6.6, §7.3): its hash (key), mode, whether it is stale and whether it
    set the sign-off curve (used), its band, terminations, ports, runs, cells, ring-down, the full-wave validation
    state, the comparison's pass/flag with its peaks, worst |Z| difference and causes (compared False with the reason
    when it could not be: an empty band; judged, where |Z| was judged), and the engine behind each part of the
    sign-off curve as frequency ranges [kind, f_from, f_to] ("2d" | "fullwave")."""
    fw = r.fullwave
    c = fw["comparison"]
    return {"key": fw["key"], "mode": fw["mode"], "stale": fw["stale"], "used": fw["used"], "f_lo_hz": fw["f_lo"],
            "f_top_hz": fw["f_top"], "r_t_ohm": fw["r_t"], "ports": list(fw["ports"]), "runs": fw["runs"],
            "cells": fw["cells"], "rung_down": fw["rung_down"], "validated": list(fw["validated"]),
            "comparison": None if c is None else {**{k: c[k] for k in ("passed", "max_db", "at_hz", "peaks", "band",
                                                                        "worst", "peak_tol", "db_tol", "causes")},
                                                   "compared": c.get("compared", True), "reason": c.get("reason", ""),
                                                   "judged": c.get("judged")},
            "sources": [[k, a, b] for k, a, b in source_ranges(r.f, fw["source"] if fw["used"] else None)]}


def validation_status(dc: dict[str, DcResult], pdn: dict[str, PdnResult], board_warnings=()) -> str:
    """"validated" only when no unvalidated-level condition applies; otherwise "unvalidated: "
    and every reason. Board warnings that concern one net (unfilled zones) count when that net is
    solved: a rail's net or its PDN reference net. A PDN result with a port in the relief form (a ports row with
    "relief") is not validated either (ruling R10.3: the 2D model reads that form low against FastHenry), nor one with
    a port in the plate-pad form (a ports row with "plate_pads", paths.find_plate_pads: read low as well), unless the
    local field solve corrected the port (held)."""
    reasons = []
    solved = set(dc) | set(pdn) | {r.ref_net for r in pdn.values() if r.ref_net}
    solved |= {n for r in dc.values() if r.tree is not None for n in r.tree.nets}  # a rail in the tree hangs on all of it
    for w in board_warnings:
        if concerns(w, solved):
            reasons.append(f"input: {w}")
    for net, r in dc.items():
        flagged = [w for w in r.warnings if severity_of(w) == UNVALIDATED]
        if not r.converged and not any("converge" in w for w in flagged):
            reasons.append(f"DC {net} not converged")
        reasons += [f"DC {net}: {w}" for w in flagged]
    for net, r in pdn.items():
        if r.unconfirmed:
            reasons.append(f"PDN {net}: {len(r.unconfirmed)} unconfirmed model input(s) ({', '.join(r.unconfirmed)})")
        flagged = [w for w in r.warnings if severity_of(w) == UNVALIDATED]
        if r.plane is None and r.model != "2d" and not flagged:
            reasons.append(f"PDN {net}: no plane cavity model")
        reasons += [f"PDN {net}: {w}" for w in flagged]
        if relief := [p["ref"] for p in r.ports if p.get("relief") and held(p)]:
            reasons.append(f"PDN {net}: {relief_held(relief)}")
        if plate := [p["ref"] for p in r.ports if p.get("plate_pads") and held(p)]:
            reasons.append(f"PDN {net}: {plate_pad_held(plate)}")
    reasons = list(dict.fromkeys(reasons))
    return "validated" if not reasons else "unvalidated: " + "; ".join(reasons)


def save_results(out_dir: str | Path, project, board, dc: dict[str, DcResult], pdn: dict[str, PdnResult],
                 classification: dict | None = None) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    arrays: dict[str, np.ndarray] = {}
    for net, r in dc.items():
        s = r.solution
        for li, g in enumerate(s.grids):
            arrays[f"{net}/dc/{g.layer}/drop_v"] = s.drop_map(li).astype(np.float32)
            arrays[f"{net}/dc/{g.layer}/j_a_per_m"] = s.j[li].astype(np.float32)
        # one entry per via / plated-hole barrel segment (parallel arrays)
        v = s.vias
        arrays[f"{net}/dc/vias/name"] = np.array([x.name for x in v], dtype=str)
        arrays[f"{net}/dc/vias/x_m"] = np.array([x.x for x in v], dtype=np.float64)
        arrays[f"{net}/dc/vias/y_m"] = np.array([x.y for x in v], dtype=np.float64)
        arrays[f"{net}/dc/vias/from_layer"] = np.array([x.from_layer for x in v], dtype=str)
        arrays[f"{net}/dc/vias/to_layer"] = np.array([x.to_layer for x in v], dtype=str)
        arrays[f"{net}/dc/vias/current_a"] = np.array([x.current for x in v], dtype=np.float64)
        arrays[f"{net}/dc/vias/connected"] = np.array([x.connected for x in v], dtype=bool)
    for net, r in pdn.items():
        arrays[f"{net}/pdn/f"] = r.f
        arrays[f"{net}/pdn/z"] = r.z
        arrays[f"{net}/pdn/z_lo"] = r.z_lo
        arrays[f"{net}/pdn/z_hi"] = r.z_hi
    np.savez_compressed(out / "results.npz", **arrays)
    h = hashlib.sha256()
    for k in sorted(arrays):
        h.update(k.encode())
        h.update(np.ascontiguousarray(arrays[k]).tobytes())
    warnings = list(board.warnings)
    manifest = {
        "engine_version": __version__,
        "input_sha256": board.sha256,
        "project_sha256": project.sha256,
        "results_sha256": h.hexdigest(),
        "settings": {"rails": [r.settings() for r in project.rails],
                     "dc": {"convergence_tol": CONVERGENCE_TOL, "cells_across": CELLS_ACROSS,
                            "cu_thickness_tol": CU_THICKNESS_TOL},
                     "pdn": {"esl_corners": ESL_CORNERS, "derate_corners": DERATE_CORNERS,
                             "eps_corners": EPS_CORNERS}},
        "rails": {net: {"dc": _dc_entry(dc[net]) if net in dc else None,
                        "pdn": _pdn_entry(pdn[net]) if net in pdn else None} for net in sorted({*dc, *pdn})},
        "classification": {n: {"class": c.cls, "rule": c.rule, "reason": c.reason, "confirmed": c.confirmed}
                           for n, c in (classification or {}).items()},
        "validation_status": validation_status(dc, pdn, board.warnings),
        "warnings": [note_dict(w) for w in warnings],
    }
    text = json.dumps(_clean(manifest), sort_keys=True, indent=1, ensure_ascii=False, allow_nan=False)
    (out / "manifest.json").write_text(text + "\n", encoding="utf-8")
    return out / "manifest.json"
