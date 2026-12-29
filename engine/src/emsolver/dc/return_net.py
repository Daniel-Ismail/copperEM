"""DC solve of the return (reference) net of one rail.

The return network is linear and symmetric, so it is solved as a rail on the reference net: the
source's reference pads held at 0 V, every load's reference pads drawing that load's current.
That gives potentials of opposite sign to the physical return (the physical GND potential rises
toward the loads). We report magnitudes for the rise and negate via-segment currents so a
positive current points along the physical return flow (load to source). `j` grids are
magnitudes and are left as they are.

Return source. A buck's rail starts at its output inductor (or at a 0R link behind it), which has no pad on the reference
net. The rail's return_ref then names the part whose reference pads are the 0 V: the regulator that makes the supply.
Its ground is the point the regulator holds the output against, so the rise above it is what the load loses.

For one rail alone, taking the whole load current back into the regulator's pads reads the rise slightly high, never low.
Other rails' return currents in the same copper are not included, and they can raise the real value above it. In a switching
regulator a part I_in of the current really goes on through the reference net to the input supply. That is the solved
case plus a current I_in fed in at the regulator's pads and taken out at the input; a current fed in at one point makes
that point the highest of the net, so the addition can only lower the load's potential relative to the regulator.

An output capacitor is refused as return source: it carries no direct current, and being nearer to the load it would
read the rise too low.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace

from ..model import Board
from ..notes import Note, severity_of
from ..project import RailSpec
from .network import DcSetupError, Rail, Terminal
from .run import DcResult, _suggest, run_dc

_CAPACITOR = re.compile(r"^C\d")


@dataclass(frozen=True)
class ReturnResult:
    net: str  # the reference net solved
    dc: DcResult  # solved as a rail on the reference net; via currents already in physical (return) direction
    load_rise_v: dict[str, float]  # per sink ref: worst GND rise at its reference pads, V (>= 0)
    pad_rise_v: dict[str, float]  # "U1.B2" -> V
    source_ref: str = ""  # the part whose reference pads are this solve's 0 V


def check_return_source(board: Board, spec: RailSpec) -> None:
    """Raise DcSetupError when the return source the user gave cannot be one; nothing to check when none is given."""
    ref = spec.return_ref
    if not ref:
        return
    nets = {p.net for p in board.pads if p.ref == ref and p.net}
    if not nets and ref not in {f.ref for f in board.footprints}:
        on_ref = sorted({p.ref for p in board.pads if p.net == spec.ref_net})
        raise DcSetupError(f"return source {ref} not found on the board{_suggest(ref, on_ref)}")
    if spec.ref_net not in nets:
        raise DcSetupError(f"return source {ref} has no pad on net '{spec.ref_net}' "
                           f"(its nets: {', '.join(sorted(nets)) or 'none'})")
    if _CAPACITOR.match(ref):
        raise DcSetupError(f"return source {ref} is a capacitor, which carries no direct current: give the regulator "
                           "that makes this supply")
    if ref in {r for r, _ in spec.sinks}:
        raise DcSetupError(f"return source {ref} is also a sink of this rail: its ground rise would read 0 V")


def return_rail(board: Board, spec: RailSpec) -> tuple[Rail | None, str | None]:
    """The reference-net rail for `spec`, or (None, reason) when a terminal has no pad on the reference net."""
    try:
        check_return_source(board, spec)
    except DcSetupError as e:
        return None, str(e)
    on_ref = {p.ref for p in board.pads if p.net == spec.ref_net}
    source = spec.return_ref or spec.source_ref
    if source not in on_ref:
        return None, (f"{source} has no pad on net '{spec.ref_net}': set the return source to the regulator that makes "
                      "this supply")
    for ref, _ in spec.sinks:
        if ref not in on_ref:
            return None, f"{ref} has no pad on net '{spec.ref_net}': the return path cannot be solved"
    rail = Rail(spec.ref_net, Terminal(source, voltage=0.0),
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
    return ReturnResult(spec.ref_net, dc, dict(sol.load_drops), dict(sol.pad_drops), rail.source.ref), None


def _relabel(w: str, ref_net: str) -> Note:
    """run_dc's warning in return wording: "GND return: ... max GND rise ..." (severity and net kept)."""
    text = str(w).replace("max drop", f"max {ref_net} rise")
    return Note(f"{ref_net} return: {text}", severity_of(w), getattr(w, "net", ""))
