"""DC solve of the return (reference) net of one rail.

The return network is linear and symmetric, so it is solved as a rail on the reference net: the
source's reference pads held at 0 V, every load's reference pads drawing that load's current.
That gives potentials of opposite sign to the physical return (the physical GND potential rises
toward the loads). We report magnitudes for the rise and negate via-segment currents so a
positive current points along the physical return flow (load to source). `j` grids are
magnitudes and are left as they are.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from ..model import Board
from ..notes import Note, severity_of
from ..project import RailSpec
from .network import DcSetupError, Rail, Terminal
from .run import DcResult, run_dc


@dataclass(frozen=True)
class ReturnResult:
    net: str  # the reference net solved
    dc: DcResult  # solved as a rail on the reference net; via currents already in physical (return) direction
    load_rise_v: dict[str, float]  # per sink ref: worst GND rise at its reference pads, V (>= 0)
    pad_rise_v: dict[str, float]  # "U1.B2" -> V
    source_ref: str = ""  # the part whose reference pads are this solve's 0 V


def return_rail(board: Board, spec: RailSpec) -> tuple[Rail | None, str | None]:
    """The reference-net rail for `spec`, or (None, reason) when a terminal has no pad on the reference net."""
    on_ref = {p.ref for p in board.pads if p.net == spec.ref_net}
    for ref in [spec.source_ref, *(r for r, _ in spec.sinks)]:
        if ref not in on_ref:
            return None, f"{ref} has no pad on net '{spec.ref_net}': the return path cannot be solved"
    rail = Rail(spec.ref_net, Terminal(spec.source_ref, voltage=0.0),
                [Terminal(ref, current=cur) for ref, cur in spec.sinks], spec.temp_c)
    return rail, None


def run_return(board: Board, spec: RailSpec, h0: float | None = None,
               progress: Callable[[dict], None] | None = None) -> tuple[ReturnResult | None, str | None]:
    """Solve the return net. Returns (None, reason) when it cannot be solved; never raises for setup problems."""
    rail, reason = return_rail(board, spec)
    if rail is None:
        return None, reason
    try:
        dc = run_dc(board, rail, h0, None, progress)
    except DcSetupError as e:
        return None, f"return net '{spec.ref_net}': {e}"
    sol = dc.solution
    vias = [replace(v, current=-v.current if v.current else 0.0) for v in sol.vias]
    sol = replace(sol, via_currents=-sol.via_currents + 0.0, vias=vias)
    dc = replace(dc, solution=sol, warnings=[_relabel(w, spec.ref_net) for w in dc.warnings])
    return ReturnResult(spec.ref_net, dc, dict(sol.load_drops), dict(sol.pad_drops), spec.source_ref), None


def _relabel(w: str, ref_net: str) -> Note:
    """run_dc's warning in return wording: "GND return: ... max GND rise ..." (severity and net kept)."""
    text = str(w).replace("max drop", f"max {ref_net} rise")
    return Note(f"{ref_net} return: {text}", severity_of(w), getattr(w, "net", ""))
