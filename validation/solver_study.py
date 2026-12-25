"""Solver studies 1 and 2, the field solver's side (plate-field-solve, rulings R4.8 and R4.13; the cases, the FastHenry
decks and the decision rules are tools/fasthenry/solver_study.py's): each study case built as
validation/test_local_cases.py builds
a deck's board (path_board, its first port as the plane run classifies it, window.whole_board with its far short, no
body strip) and solved by peec.field_solve at the levels FIELD_MM, one level per invocation, each recorded in
tools/fasthenry/solver_study.json under "field" (<case>_g<g>: g, cells, filaments, iterations, seconds, peak MB, L).

    python3 validation/solver_study.py study_p4 0.1 --budget-gb 2    # one case at one level (mm)
    python3 validation/solver_study.py study_bridge 0.025 --budget-gb 6  # study 2's cases alike
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
import time
from pathlib import Path

from emsolver.constants import PLATING_DEFAULT_M
from emsolver.pdn.plane import paths
from emsolver.pdn.plane.local import peec, window
from emsolver.pdn.plane.validated import _path_ports, path_board

ROOT = Path(__file__).resolve().parents[1]
MM = 1e-3


def _driver():
    spec = importlib.util.spec_from_file_location("fasthenry_solver_study", ROOT / "tools" / "fasthenry" /
                                                  "solver_study.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


study = _driver()


def board(name: str):
    """(window Board, WindowSpec) of study case `name`, solved whole: test_local_cases._deck's construction (the body
    strip where the case draws one). A gate case's (tools/fasthenry/solver_study.py GATE_CASES) builds alike, for
    Task 7: this file solves none (held out; its command line takes the study cases alone)."""
    case = {"geometry": study.CASES[name]}
    brd, spec, cavs, every, _, islands = _path_ports(case)
    ports, _ = paths.find_reliefs(brd, spec, cavs, every[:len(case["geometry"]["ports"])], islands)
    shorts = tuple(window.Short((x * MM, y * MM), next(c.index for c in cavs if {c.upper, c.lower} == {la, lb}),
                                drill / 2 * MM + PLATING_DEFAULT_M)
                   for x, y, drill, la, lb in case["geometry"]["shorts"])
    return window.whole_board(path_board(case), spec, cavs, ports[0], "body" in case["geometry"], shorts)


def _available_bytes() -> float:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) * 1024.0
    return 0.0


def solve(name: str, g_mm: float, budget_gb: float) -> dict:
    """field_solve of case `name` at pitch g_mm (two-level preconditioner, RESID_TOL), recorded. Refused before it
    starts where peak_bytes' estimate passes budget_gb or the memory available."""
    try:
        import resource  # Unix only: imported here so that Windows can import this file
    except ImportError as e:
        raise RuntimeError("FastHenry recording runs on Linux or macOS only") from e
    t0 = time.time()
    wb, ws = board(name)
    built = time.time() - t0
    g = g_mm * MM
    est = peec.peak_bytes(wb, ws, g)
    avail = _available_bytes()
    print(f"{name} g {g_mm:g} mm: estimate {est / 1e9:.2f} GB; budget {budget_gb:g} GB, available "
          f"{avail / 1e9:.2f} GB", flush=True)
    if est > budget_gb * 1e9 or est > avail:
        raise SystemExit(f"{name} g {g_mm:g} mm: not started: the estimate passes the budget or the memory free")
    t1 = time.time()
    sol = peec.field_solve(wb, ws, g)
    seconds = time.time() - t1
    peak_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
    entry = {"case": name, "g_mm": g_mm, "cells": sol.cells, "filaments": sol.filaments, "nodes": sol.nodes,
             "loops": sol.loops, "iterations": sol.iterations, "residual": sol.residual, "precond": sol.precond,
             "coarse": sol.coarse, "seconds": round(seconds, 1), "board_seconds": round(built, 1),
             "peak_mb": int(peak_mb), "estimate_mb": round(est / 2 ** 20), "fft_workers": peec._fft_workers(),
             "z_ohm": [sol.z.real, sol.z.imag], "l_ph": sol.l * 1e12,
             "finished": time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime())}
    study.record("field", f"{name}_g{study._tag(g_mm)}", entry)
    print(f"{name} g {g_mm:g} mm: L {entry['l_ph']:.3f} pH, {sol.cells} cells, {sol.iterations} iterations, "
          f"{seconds:.0f} s, peak {peak_mb} MB", flush=True)
    return entry


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("case", choices=sorted(study.STUDY_CASES))
    ap.add_argument("g_mm", type=float, choices=study.FIELD_MM)
    ap.add_argument("--budget-gb", type=float, required=True, help="the most memory the solve may take")
    a = ap.parse_args(argv)
    solve(a.case, a.g_mm, a.budget_gb)
    return 0


if __name__ == "__main__":
    sys.exit(main())

