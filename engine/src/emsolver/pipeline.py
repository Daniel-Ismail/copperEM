"""One rail from project settings to DC and PDN results (shared by the CLI and the RPC server)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from .dc import Rail, Terminal, run_dc
from .dc.return_net import check_return_source
from .dc.run import DcResult, check_rail
from .model import Board
from .notes import UNVALIDATED, Note
from .pdn import Decap, Vrm, detect_decaps, run_pdn
from .pdn.decap_detect import decaps_with_mounting, override_confirmed
from .pdn.fullwave.compare import FwResult
from .pdn.plane.run import run_pdn_plane
from .pdn.run import PdnResult, check_pdn
from .project import ProjectError, RailSpec

DEFAULT_VRM = Vrm(1e-3, 1e-9, "default")
_DECAP_FIELDS = {"esr_ohm": "esr", "esl_h": "esl", "c_f": "c", "derate": "derate", "n": "n"}
_MODEL_FIELDS = ("c", "esr", "esl", "derate")


def rail_of(spec: RailSpec) -> Rail:
    return Rail(spec.net, Terminal(spec.source_ref, voltage=spec.voltage),
                [Terminal(ref, current=cur) for ref, cur in spec.sinks], spec.temp_c)


def assumed_note(spec: RailSpec) -> list[Note]:
    """The note that holds a result solved with load currents the user has not confirmed; [] without one."""
    refs = [ref for ref, a in spec.sinks if ref in spec.assumed and a > 0]
    return [Note(f"load currents of {spec.net} not confirmed: {', '.join(refs)}", UNVALIDATED, spec.net)] if refs else []


def apply_decap_overrides(detected: list[Decap], overrides: list[dict]) -> list[Decap]:
    """Replace fields of detected groups by name, or add new banks (bulk, VRM output caps).

    Confirmation is per field: an override confirms only the model fields it gives (c, esr, esl,
    derate), and only when its source is confirmed. A group (or new bank) is confirmed when none
    of the four is left unconfirmed; a new bank without a derate keeps the default 1.0 unconfirmed. esl_body_h
    (body ESL) is not applied here: decaps_with_mounting uses it with the switch computed_mount_l, and an override
    that gives nothing else is skipped, so with the switch off it changes nothing in the legacy model (the plane
    model always uses it: pdn.plane.run._element_decaps)."""
    by_name = {d.name: d for d in detected}
    order = [d.name for d in detected]
    for o in overrides:
        name = o.get("name")
        if not isinstance(name, str):
            raise ProjectError("each [[rail.decap]] needs a 'name'")
        if name in by_name and "esl_body_h" in o and not any(k in o for k in _DECAP_FIELDS):
            continue  # only a body ESL: decaps_with_mounting applies it with the switch on, ignored with it off
        src = str(o.get("source", "user"))
        ok = override_confirmed(o)
        changes = {attr: (int(o[k]) if attr == "n" else float(o[k])) for k, attr in _DECAP_FIELDS.items() if k in o}
        given = {attr for attr in changes if attr in _MODEL_FIELDS}
        if name in by_name:
            old = set(by_name[name].unconfirmed_fields)
        else:
            missing = [k for k in ("c_f", "esr_ohm", "esl_h") if k not in o]
            if missing:
                raise ProjectError(f"decap '{name}' is not on the board, so it needs {', '.join(missing)}")
            old = {"derate"}
            by_name[name] = Decap(name, 1, 0.0, 0.0, 0.0, 1.0, src, False)
            order.append(name)
        left = tuple(f for f in _MODEL_FIELDS if f in ((old - given) if ok else (old | given)))
        by_name[name] = replace(by_name[name], source=src, confirmed=not left, unconfirmed_fields=left, **changes)
    return [by_name[n] for n in order]


def pdn_models(board: Board, spec: RailSpec) -> tuple[list[Decap], Vrm, list[dict] | None, list[str]]:
    """The rail's decap groups (detected, with the project's overrides; ESL split into body + computed mounting L
    with the switch computed_mount_l), VRM model, the mount records (None with the switch off) and their warnings:
    pass the last two to run_pdn as mounts / mount_warnings."""
    decaps = apply_decap_overrides(detect_decaps(board, spec.net, spec.ref_net), spec.decap_overrides)
    decaps, mounts, warnings = decaps_with_mounting(board, spec, decaps)
    vrm = Vrm(*spec.vrm) if spec.vrm else DEFAULT_VRM
    return decaps, vrm, (mounts if spec.computed_mount_l else None), warnings


def check_spec(board: Board, spec: RailSpec) -> None:
    """Every name in the rail must match the board (raises DcSetupError naming close matches)."""
    check_rail(board, rail_of(spec))
    check_return_source(board, spec)
    check_pdn(board, spec.net, spec.ref_net, spec.port_ref)


def run_pdn_rail(board: Board, spec: RailSpec, progress: Callable[[dict], None] | None = None, *,
                 fullwave: FwResult | None = None) -> PdnResult:
    """The rail's PDN result on its plane_model: "2d" the plane model (pdn.plane.run.run_pdn_plane), "cavity" the
    legacy lumped model (pdn.run.run_pdn), each with the rail's decap and VRM models (pdn_models). progress: the plane
    model's phase reports. fullwave: the rail's full-wave check (compare.FwResult, run_pdn_plane's: compared and, a
    current full check, signing off with the 2D model); the legacy model has none (it is never given one)."""
    r = _run_pdn_rail(board, spec, progress, fullwave)
    half = 0.5 * sum(c for _, c in spec.sinks)
    follows = not spec.load_step_a or abs(spec.load_step_a - half) <= 1e-9 * half  # a step the user gave rests on no load
    return replace(r, warnings=[*r.warnings, *assumed_note(spec)]) if follows and spec.assumed else r


def _run_pdn_rail(board: Board, spec: RailSpec, progress, fullwave) -> PdnResult:
    decaps, vrm, mounts, mount_warnings = pdn_models(board, spec)
    load_step = spec.load_step_a or 0.5 * sum(c for _, c in spec.sinks)
    if spec.plane_model == "cavity":
        return run_pdn(board, spec.net, spec.ref_net, spec.port_ref, decaps, vrm, spec.voltage,
                       spec.ripple_pct / 100, load_step, spec.fmax_hz, mounts=mounts, mount_warnings=mount_warnings)
    z_target = spec.voltage * (spec.ripple_pct / 100) / load_step  # as run_pdn
    return run_pdn_plane(board, spec, decaps, vrm, z_target, spec.fmax_hz, progress=progress, mounts=mounts,
                         mount_warnings=mount_warnings, fullwave=fullwave)


def run_power_tree(board: Board, tree, rails: list[RailSpec], overrides: dict | None = None,
                   netclasses: dict | None = None, progress: Callable[[dict], None] | None = None,
                   jumpers: dict[str, str] | None = None):
    """The project's power tree solved with what detection still finds missing counted against it: (TreeResult, {net: the
    rail as the tree solved it}) (power.solve.run_tree, power.findings.tree_spec)."""
    from .power.detect import open_parts
    from .power.findings import tree_spec
    from .power.solve import run_tree

    left = [x.label for x in open_parts(board, tree, rails, overrides, netclasses, jumpers)]
    res = run_tree(board, tree, rails, progress, left)
    return res, {r.net: tree_spec(r, res) for r in rails if r.net in res.rails}


def run_rail(board: Board, spec: RailSpec) -> tuple[DcResult, PdnResult]:
    check_spec(board, spec)  # fail before the DC solve, not after it
    dc = run_dc(board, rail_of(spec), budget_v=spec.voltage * spec.budget_pct / 100)
    dc = replace(dc, warnings=[*dc.warnings, *assumed_note(spec)])
    return dc, run_pdn_rail(board, spec)
