"""One rail from project settings to DC and PDN results (shared by the CLI and the RPC server)."""

from __future__ import annotations

from dataclasses import replace

from .dc import Rail, Terminal, run_dc
from .dc.run import DcResult, check_rail
from .model import Board
from .pdn import Decap, Vrm, detect_decaps, run_pdn
from .pdn.run import PdnResult, check_pdn
from .project import ProjectError, RailSpec

DEFAULT_VRM = Vrm(1e-3, 1e-9, "default")
_DECAP_FIELDS = {"esr_ohm": "esr", "esl_h": "esl", "c_f": "c", "derate": "derate", "n": "n"}


def rail_of(spec: RailSpec) -> Rail:
    return Rail(spec.net, Terminal(spec.source_ref, voltage=spec.voltage),
                [Terminal(ref, current=cur) for ref, cur in spec.sinks], spec.temp_c)


def apply_decap_overrides(detected: list[Decap], overrides: list[dict]) -> list[Decap]:
    """Replace fields of detected groups by name, or add new banks (bulk, VRM output caps)."""
    by_name = {d.name: d for d in detected}
    order = [d.name for d in detected]
    for o in overrides:
        name = o.get("name")
        if not isinstance(name, str):
            raise ProjectError("each [[rail.decap]] needs a 'name'")
        src = str(o.get("source", "user"))
        confirmed = bool(o.get("confirmed", src in ("user", "vendor", "datasheet")))
        changes = {attr: (int(o[k]) if attr == "n" else float(o[k])) for k, attr in _DECAP_FIELDS.items() if k in o}
        if name in by_name:
            by_name[name] = replace(by_name[name], source=src, confirmed=confirmed, **changes)
        else:
            missing = [k for k in ("c_f", "esr_ohm", "esl_h") if k not in o]
            if missing:
                raise ProjectError(f"decap '{name}' is not on the board, so it needs {', '.join(missing)}")
            by_name[name] = Decap(name, int(o.get("n", 1)), float(o["c_f"]), float(o["esr_ohm"]), float(o["esl_h"]),
                                  float(o.get("derate", 1.0)), src, confirmed)
            order.append(name)
    return [by_name[n] for n in order]


def check_spec(board: Board, spec: RailSpec) -> None:
    """Every name in the rail must match the board (raises DcSetupError naming close matches)."""
    check_rail(board, rail_of(spec))
    check_pdn(board, spec.net, spec.ref_net, spec.port_ref)


def run_rail(board: Board, spec: RailSpec) -> tuple[DcResult, PdnResult]:
    check_spec(board, spec)  # fail before the DC solve, not after it
    dc = run_dc(board, rail_of(spec), budget_v=spec.voltage * spec.budget_pct / 100)
    decaps = apply_decap_overrides(detect_decaps(board, spec.net, spec.ref_net), spec.decap_overrides)
    vrm = Vrm(*spec.vrm) if spec.vrm else DEFAULT_VRM
    load_step = spec.load_step_a or 0.5 * sum(c for _, c in spec.sinks)
    pdn = run_pdn(board, spec.net, spec.ref_net, spec.port_ref, decaps, vrm, spec.voltage, spec.ripple_pct / 100,
                  load_step, spec.fmax_hz)
    return dc, pdn
