"""run_dc: input checks, mesh convergence (h, h/2, h/4, then the fine-grid check), copper-thickness band, budget."""

from __future__ import annotations

import difflib
import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from ..geometry import net_copper
from ..model import Board
from ..notes import CAUTION, UNVALIDATED, Note
from .local import GAP_CURRENT, LocalCheck, local_check
from .loading import copper_share
from .network import DcSetupError, DcSolution, Rail, solve_dc_once

CONVERGENCE_TOL = 0.02
MIN_REFINEMENT = 1.9  # h_prev / h_new below this (cell cap) is not a convergence test
CELLS_ACROSS = 300
H_MIN, H_MAX = 0.05e-3, 0.5e-3
CU_THICKNESS_TOL = 0.10


@dataclass
class DcResult:
    solution: DcSolution  # finest solve
    converged: bool
    delta: float  # relative change of max drop at the last genuine refinement (NaN if none); local.delta if that decided
    h_used: float
    history: list[tuple[float, float]]  # (h, max_drop) per solve
    band: tuple[float, float]  # max drop at copper thickness +10 % / -10 %
    budget_v: float | None = None
    passed: bool | None = None
    warnings: list[str] = field(default_factory=list)
    # set when the rail was solved in a power tree (power.solve.RailOutcome): its budget check is the tree's worst case;
    # `solution` is then the map at full load, and `band` the worst load's total at nominal and at thin copper
    tree: object | None = None
    local: LocalCheck | None = None  # the fine-grid check, when the board's own refinements did not settle the drop


def _suggest(name: str, candidates: list[str]) -> str:
    close = difflib.get_close_matches(name, candidates, n=3, cutoff=0.4)
    return f"; did you mean {', '.join(close)}?" if close else ""


def check_rail(board: Board, rail: Rail) -> None:
    """Raise DcSetupError with a helpful message if the rail does not match the board."""
    if rail.net not in board.nets:
        raise DcSetupError(f"net '{rail.net}' not found on the board{_suggest(rail.net, board.nets)}")
    refs = sorted({p.ref for p in board.pads} | {f.ref for f in board.footprints})
    on_net = sorted({p.ref for p in board.pads if p.net == rail.net})
    for t in [rail.source, *rail.sinks]:
        if t.ref not in refs:
            pool = on_net + [r for r in refs if r not in on_net]
            raise DcSetupError(f"{t.ref} not found on the board{_suggest(t.ref, pool)}")
        if t.ref not in on_net:
            nets = sorted({p.net for p in board.pads if p.ref == t.ref and p.net})
            raise DcSetupError(f"{t.ref} has no pad on net '{rail.net}' (its nets: {', '.join(nets) or 'none'})")
    if rail.source.voltage is None:
        raise DcSetupError(f"source {rail.source.ref} needs a voltage")
    for t in rail.sinks:
        if t.current is None or t.current < 0:
            raise DcSetupError(f"sink {t.ref} needs a current >= 0 A")
    if not any(t.current > 0 for t in rail.sinks):
        raise DcSetupError("every sink current is 0 A: give each load its current (a zero drop would mean nothing)")


def auto_h(board: Board, net: str, net_cu: dict | None = None) -> float:
    """Starting cell size: the net's largest copper extent / 300, clamped to [0.05, 0.5] mm."""
    ext = 0.0
    for g in (net_copper(board, net) if net_cu is None else net_cu).values():
        if not g.is_empty:
            x0, y0, x1, y1 = g.bounds
            ext = max(ext, x1 - x0, y1 - y0)
    return min(H_MAX, max(H_MIN, ext / CELLS_ACROSS))


def run_dc(board: Board, rail: Rail, h0: float | None = None, budget_v: float | None = None,
           progress: Callable[[dict], None] | None = None) -> DcResult:
    """Solve at h0 and h0/2 (and h0/4 if needed). Converged when the max drop changes < 2 %.
    If it still changes more after h0/4, the fine-grid check (dc/local.py) decides against the same limit.
    progress, if given, is called before each solve with {"step", "steps", "h"}."""
    check_rail(board, rail)
    net_cu = net_copper(board, rail.net)  # built once for every solve of this run
    h = h0 if h0 is not None else auto_h(board, rail.net, net_cu)
    if progress:
        progress({"step": 1, "steps": 3, "h": h})
    history: list[tuple[float, float]] = []
    warnings: list[str] = []
    sol = solve_dc_once(board, rail, h, net_cu=net_cu)
    history.append((sol.h, sol.max_drop))
    converged, delta, capped = False, math.nan, False
    for k in range(2):
        if progress:
            progress({"step": k + 2, "steps": 3, "h": sol.h / 2})
        finer = solve_dc_once(board, rail, sol.h / 2, guess=sol, net_cu=net_cu, keep=True)
        history.append((finer.h, finer.max_drop))
        if sol.h / finer.h < MIN_REFINEMENT:
            # The cell cap kept the grid (nearly) as coarse as before: comparing the two solves
            # says nothing about discretisation error, so it is not a convergence test.
            capped = True
            sol = finer
            break
        before = sol
        delta = abs(finer.max_drop - sol.max_drop) / abs(finer.max_drop) if finer.max_drop else 0.0
        sol = finer
        if delta < CONVERGENCE_TOL:
            converged = True
            break
    local = None
    if not converged and not capped:
        if progress:
            progress({"step": 4, "steps": 4, "h": sol.h / 4})
        local = local_check(board, rail, before, sol, net_cu, delta)
        if local is not None and local.settled(CONVERGENCE_TOL):
            converged, delta = True, local.delta
            warnings.append(Note(
                f"mesh convergence rests on the fine-grid check: max drop changed {local.grid_delta * 100:.1f} % at the "
                f"last refinement of the whole net, but {local.delta * 100:.1f} % (limit {CONVERGENCE_TOL * 100:.0f} %) with "
                f"cells of {local.h * 1e3:.2g} mm around the pads of {', '.join(local.refs)}", CAUTION))
    sol = replace(sol, network=None)  # large, and needed by the check alone
    if capped:
        warnings.append(Note(f"refinement stopped by the cell limit at h = {sol.h * 1e3:.4g} mm before "
                             "convergence was shown; result is not sign-off grade", UNVALIDATED))
    elif not converged:
        tried = "" if local is None else (f"; the fine-grid check leaves {local.delta * 100:.1f} %, {local.outside * 100:.1f} % "
                                          f"of it away from the pads of {', '.join(local.refs)}")
        if local is not None and local.gap >= GAP_CURRENT:
            tried += f", where a gap narrower than a cell may be bridged by {local.gap * 100:.0f} % of a load's current"
        warnings.append(Note(f"mesh not converged: max drop changed {delta * 100:.1f} % at the last refinement "
                             f"(limit {CONVERGENCE_TOL * 100:.0f} %){tried}; result is not sign-off grade", UNVALIDATED))
    for w in sol.warnings:
        if w not in warnings:
            warnings.append(w)
    sol = replace(sol, loading=copper_share(board, sol, net_cu))
    # Drop is proportional to 1/sigma*t for current-driven loads, so the copper thickness band
    # (+/-10 %) is exact without re-solving.
    d = sol.max_drop
    band = (d / (1 + CU_THICKNESS_TOL), d / (1 - CU_THICKNESS_TOL))
    passed = None if budget_v is None else bool(d <= budget_v)
    if budget_v is not None and band[0] <= budget_v < band[1]:
        warnings.append(Note("the budget lies inside the copper-thickness tolerance band: pass depends on fab "
                             "copper", CAUTION))
    return DcResult(sol, converged, delta, sol.h, history, band, budget_v, passed, warnings,
                    local=local)
