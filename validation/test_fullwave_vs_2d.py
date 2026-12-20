"""Validation case 7 (spec §8): the 2D plane model against openEMS's full check, end to end, on two shapes where the
plane's shape matters: an L (30 x 30 mm less a 15 x 15 mm corner) and a 30 x 20 mm plane with a 10 x 1 mm slot
through both plates between the ports.

Each board is plane_pair_board's 4-layer stack (F.Cu | 0.1 mm | GND In1 | 0.2 mm FR-4, eps_r 4.3, tan_d 0.02 | VDD
In2 | 0.1 mm | B.Cu) with two two-pad parts on F.Cu, a through via in each 0.5 mm pad, 1 mm pitch: the sign-off load
U1 and the decap C1, one on each arm of the L, one on each side of the slot. The production path throughout: the 2D
run (run_pdn_plane, its sweep to F_TOP_2D, so its mesh holds past the band's top by compare.MATCH: the peaks and
the mask are searched for that far, rule 3 of compare.py), the full-wave model of the same
ports (build_fw_model: pad-plane ports at the pads), its mesh (build_mesh), R_t default_r_t, both ports excited
(run_excitations, the cache), Z = V I^-1 (compare.fw_result) and the run again with the full-wave result
(run_pdn_plane(fullwave=...): compare.compare on the terminated responses, the strap loop added to the 2D ports,
board_facts for the causes). Spec §6.6's thresholds: resonances within 3 %, |Z| within 2 dB off them, over [f_lo,
min(F_TOP, 3 F_MAX)]. The quick check (the load's run alone) is compared too and recorded beside it.

Case 7 does not gate (spec §8, R20.15): the test stores the §6.6 verdict whether it passes or not and asserts only that
the record reproduces; fullwave_validated needs case 6 alone, and plane.validated.fullwave_agreement reports these.

Each verdict is checked against the committed record, fw_cases.json ("7_lshape", "7_slot"), or with
EMSOLVER_RECORD_FW_CASES=1 recorded there from fresh runs, whether it passes or not (test_fullwave_rect: settle,
check_reproduced, record_case and their drift tolerances). On each mesh preset (spec §6.7; test_fullwave_rect's module
docstring): Fine to its bound as recorded before presets, Standard and Fast with the ring-down stop, under "presets"
in the record; EMSOLVER_FW_PRESETS picks them. A run from scratch: see the README for its time."""

from __future__ import annotations

import json
import os
import threading
import time

import numpy as np
import pytest
from cases import plane_pair_board
from emsolver.pdn.elements import Decap, Vrm
from emsolver.pdn.fullwave.cache import FwCache
from emsolver.pdn.fullwave.compare import MATCH, fw_result
from emsolver.pdn.fullwave.geometry import build_fw_model
from emsolver.pdn.fullwave.locate import locate_openems
from emsolver.pdn.fullwave.mesh import build_mesh
from emsolver.pdn.fullwave.runner import default_r_t, run_excitations
from emsolver.pdn.plane import run as pr
from emsolver.project import RailSpec
from test_fullwave_rect import (
    preset_params,
    preset_settings,
    require_cached,
    run_cache,
    settle,
)

pytestmark = pytest.mark.openems

MM = 1e-3
D = 0.2 * MM
F_TOP = 4e9  # the full-wave's pulse and mesh
F_LO = 3e8
F_MAX = 1e9  # the band's top: 3 F_MAX
F_TOP_2D = F_TOP  # the 2D sweep's top: at least 3 F_MAX (1 + compare.MATCH), 3.45 GHz
GRID = 400
SPEC = RailSpec("VDD", 1.0, "", [("U1", 1.0)], port_ref="U1")
DECAPS = [Decap("C1 group 100n 0402", 1, 100e-9, 0.02, 0.4e-9, 1.0, "datasheet", True, ("C1",))]
VRM = Vrm(1e-3, 1e-9, "datasheet")


def _part(ref: str, kind: str, x_mm: float, y_mm: float) -> dict:
    return {"ref": ref, "kind": kind, "at": (x_mm * MM, y_mm * MM), "pkg": "0402",
            "pins": [(-0.5 * MM, 0.0, "VDD", True), (0.5 * MM, 0.0, "GND", True)]}


def _mm(points):
    return [(x * MM, y * MM) for x, y in points]


BOARDS = {
    "7_lshape": lambda: plane_pair_board(a=0.0, b=0.0, d=D, outline=_mm([(0, 0), (30, 0), (30, 15), (15, 15), (15, 30),
                                                                          (0, 30)]),
                                         parts=[_part("U1", "load", 25, 7), _part("C1", "decap", 7, 25)]),
    "7_slot": lambda: plane_pair_board(a=30 * MM, b=20 * MM, d=D, holes=[_mm([(10, 9.5), (20, 9.5), (20, 10.5),
                                                                              (10, 10.5)])],
                                       parts=[_part("U1", "load", 15, 5), _part("C1", "decap", 15, 15)]),
}


def _grid_2d() -> np.ndarray:
    """The production grid (1e5 .. 1e9 Hz, 80 per decade) carried on to F_TOP_2D at the same density."""
    g = pr.default_grid()
    n = round(80 * float(np.log10(F_TOP_2D / g.max())))
    return np.unique(np.concatenate([g, np.geomspace(g.max(), F_TOP_2D, n + 1)]))


@pytest.mark.parametrize("preset", preset_params())
@pytest.mark.parametrize("case", list(BOARDS))
def test_fullwave_against_the_2d_model(case, preset, tmp_path):
    exe = locate_openems()
    if exe is None:
        pytest.skip("openEMS not found (EMSOLVER_OPENEMS or PATH; tools/openems/build.sh)")
    board = BOARDS[case]()
    pr.clear_cache()
    grid = _grid_2d()
    assert grid.max() >= 3 * F_MAX * (1 + MATCH)
    base = pr.run_pdn_plane(board, SPEC, DECAPS, VRM, 0.05, F_MAX, grid)
    plane = pr.plane_entry(board, SPEC, DECAPS, float(grid.max()))
    m = build_fw_model(board, SPEC, plane.ports, preset=preset)
    mesh = build_mesh(m, F_TOP)
    s = preset_settings(preset, r_t=default_r_t(m), f_top=F_TOP, f_lo=F_LO)
    cache = run_cache()
    key = FwCache.key(m, mesh, s.r_t, s.f_top, f_lo=s.f_lo, debye=s.debye, end_db=s.end_db, version=exe.version,
                      stop_db=s.stop_db)
    names = [n for n, _, _ in m.ports]
    cached = all(cache.get(key, k) is not None for k in range(len(names)))
    require_cached(cached)  # EMSOLVER_RECORD_FROM_CACHE=1: stop here rather than simulate
    t0 = time.perf_counter()
    runs = run_excitations(exe, m, mesh, s, list(range(len(names))), cache=cache, threads=os.cpu_count() or 1,
                           progress=lambda _: None, cancel=threading.Event(), workroot=tmp_path,
                           time_limit_s=None)  # the record is of the mesh, not of the time limit
    wall = time.perf_counter() - t0
    f = np.geomspace(F_LO, F_TOP, GRID)
    full = fw_result(runs, key=key, mode="full", f=f, r_t=s.r_t, f_top=F_TOP, strap_l=m.strap_l, cells=mesh.cells,
                     preset=preset)
    load = names.index("U1")
    quick = fw_result([runs[load]], key=key, mode="quick", f=f, r_t=s.r_t, f_top=F_TOP, strap_l=m.strap_l,
                      cells=mesh.cells, preset=preset)
    r = pr.run_pdn_plane(board, SPEC, DECAPS, VRM, 0.05, F_MAX, grid, fullwave=full)
    rq = pr.run_pdn_plane(board, SPEC, DECAPS, VRM, 0.05, F_MAX, grid, fullwave=quick)
    c, cq = r.fullwave["comparison"], rq.fullwave["comparison"]
    above = r.f >= full.f_lo
    entry = {**{k: c[k] for k in ("passed", "peaks", "max_db", "at_hz", "worst", "peak_tol", "db_tol", "band",
                                  "judged", "causes")},
             "openems": exe.version, "reference": "the 2D plane model (run_pdn_plane), the same ports and R_t",
             "quick": {k: cq[k] for k in ("passed", "peaks", "max_db", "at_hz", "worst")},
             "signoff_fullwave_share": float(np.mean(np.array(r.fullwave["source"])[above] == "fullwave")),
             "ports": names, "cells": mesh.cells, "runs": len(runs), "f_lo": full.f_lo, "f_top": F_TOP,
             "r_t": s.r_t, "rung_down": full.rung_down, "steps": [x.steps for x in runs], "dt": runs[0].dt,
             "wall_s": wall, "from_cache": cached,
             **({} if preset == "fine" else {"ended": [x.ended for x in runs]})}
    print(json.dumps(entry, indent=1))
    settle(case, entry, cached, preset)
    assert r.fullwave["used"] and not rq.fullwave["used"] and base.fullwave is None
    assert np.all(r.z[above] >= np.abs(r.z_complex[above]) * (1 - 1e-12))  # the worse of the two from f_lo up
    # The §6.6 verdict is recorded (entry["passed"], and settle checked the record reproduces it) but does not gate:
    # case 7 is the 2D model's agreement with full-wave, a known limit (spec §8, R20.15); case 6 gates.
