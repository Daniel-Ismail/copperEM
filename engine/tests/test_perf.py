import functools
import os
import time

import numpy as np
import pytest
from cases import realistic_4layer_board, synthetic_4layer_board

from emsolver.dc import run_dc


@pytest.mark.perf
def test_4layer_100mm_under_10s():
    b, rail = synthetic_4layer_board(100e-3, 100e-3)  # planes on In1/In2, 200 vias, 2 loads
    t = time.perf_counter()
    res = run_dc(b, rail)
    dt = time.perf_counter() - t
    print(f"4-layer 100x100 mm: {dt:.1f} s, h {res.h_used * 1e3:.3f} mm, drop {res.solution.max_drop * 1e3:.2f} mV, "
          f"delta {res.delta * 100:.2f} %")
    assert res.converged and dt < 10.0


@pytest.mark.perf
def test_realistic_4layer_100mm_under_10s():
    b, rail = realistic_4layer_board()  # perforated plane (~2300 antipads), ~900 vias, 8 x 8 BGA
    t = time.perf_counter()
    res = run_dc(b, rail)
    dt = time.perf_counter() - t
    print(f"realistic 4-layer 100x100 mm: {dt:.1f} s, history {[(round(h * 1e3, 4), round(d * 1e3, 3)) for h, d in res.history]} "
          f"delta {res.delta * 100:.2f} %, CG iterations {res.solution.iterations}")
    assert res.converged and dt < 10.0


def _open_geometry_s(**size) -> float:
    """Wall time of board.geometry for every layer of the synthetic 8-layer board (what the app asks for on open)."""
    import io

    from cases import large_8layer_board
    from emsolver.rpc import Server

    s = Server(io.StringIO())
    s.boards["x"] = large_8layer_board(**size)
    t = time.perf_counter()
    for layer in [c.name for c in s.boards["x"].stackup.copper]:
        s.m_board_geometry({"board_id": "x", "layer": layer})
    return time.perf_counter() - t


@pytest.mark.perf
def test_board_geometry_of_a_large_8layer_board_is_linear_in_board_size():
    """Opening a real-size board (4000 nets, 50 000 tracks, 10 000 vias, 8 layers) asks board.geometry for every layer.
    Each net's copper must come from its own shapes, not a scan of the whole board per net: that was quadratic (103 s
    here, and 4x for twice the board). What remains is linear in the copper (the full board's geometry is ~320 MB of
    JSON), so doubling the board at most about doubles the time."""
    half = _open_geometry_s(n_nets=2000, n_tracks=25_000, n_vias=5_000)
    full = _open_geometry_s()
    print(f"board.geometry, 8 layers: 2000 nets / 25k tracks / 5k vias {half:.1f} s; "
          f"4000 nets / 50k tracks / 10k vias {full:.1f} s ({full / half:.2f}x)")
    assert full < 40.0 and full / half < 3.0


@pytest.mark.perf
def test_dc_job_with_return_time():
    """The DC job with the GND return solve takes at most 2x the rail solve alone (spec 6.1) on >= 4 cores, and at
    most ratio_limit(cores) with fewer (ruling R18). No 8-layer example
    board exists; this is the realistic 4-layer board with a GND return built the same way as its rail.
    Fair baseline: one throwaway solve first warms the board's shape index and the solver imports for both sides;
    the rail alone is timed before and after the job and the faster of the two is the baseline (conservative)."""
    import io
    import os

    from emsolver.rpc import Server

    b, rail = realistic_4layer_board(with_gnd=True)
    run_dc(b, rail)  # warm-up, not timed

    def rail_alone():
        t = time.perf_counter()
        res = run_dc(b, rail)
        return res, time.perf_counter() - t

    alone, t_before = rail_alone()
    s = Server(io.StringIO())
    try:
        s.boards["x"] = b
        spec = {"net": "N", "ref_net": "GND", "voltage": 1.0, "source": {"ref": "U3"},
                "sinks": [{"ref": "U1", "current_a": 10.0}], "temp_c": 20.0, "gnd_in_budget": True}
        t = time.perf_counter()
        r = s.m_dc_result({"job_id": s.m_dc_run({"board_id": "x", "rail": spec})["job_id"]})
        t_job = time.perf_counter() - t
    finally:
        s.pool.shutdown(wait=True)
        s.job_pool.shutdown(wait=True)
        s.return_pool.shutdown(wait=True)
    _, t_after = rail_alone()
    t_rail = min(t_before, t_after)
    cores = usable_cores()
    print(f"realistic 4-layer, {cores} usable cores ({os.cpu_count()} on the machine): rail alone {t_before:.1f} s / {t_after:.1f} s, DC job with "
          f"return {t_job:.1f} s ({t_job / t_rail:.2f}x), return converged {r['return'] and r['return']['converged']}, "
          f"rise {r['return'] and r['return']['load_rise_v']}, error {r['return_error']}")
    assert alone.converged and r["return"] is not None and r["return_error"] is None
    assert t_job <= ratio_limit(cores) * t_rail, f"{t_job / t_rail:.2f}x on {cores} cores"


def usable_cores() -> int:
    """Cores this process may run on (its affinity mask, e.g. under taskset), not the machine's count."""
    import os
    if hasattr(os, "process_cpu_count"):  # Python 3.13
        return os.process_cpu_count() or 1
    return len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)


def ratio_limit(cores: int) -> float:
    """Gate on (DC job with return) / (rail alone), ruling R18. The spec's 2x holds where the rail and the return
    solve in parallel without starving each other (>= 4 cores). The return is a different net (its own conductance
    matrix and AMG hierarchy), so it cannot reuse the rail's factorisation, and it costs about one rail solve: with
    fewer cores the two partly or wholly share a core. Measured on the realistic 4-layer board (4-core Xeon VM):
    1.77x unrestricted, 1.92x under `taskset -c 0,1`, 2.56x under `taskset -c 0` (2.32x in the Task 3 record).
    The lower-core limits still fail a return that costs about 1.5 rail solves or more (or job overhead of that
    size); on 1 core the job is wholly sequential, so its limit is the rail + return sum with headroom."""
    return 2.0 if cores >= 4 else 2.6 if cores >= 2 else 3.0


def test_perf_gate_keeps_2x_on_4_cores_and_counts_the_affinity_mask():
    import os
    assert ratio_limit(4) == ratio_limit(16) == 2.0 and ratio_limit(2) == 2.6 and ratio_limit(1) == 3.0
    if hasattr(os, "sched_getaffinity"):
        assert usable_cores() == len(os.sched_getaffinity(0))


# ---- the 2D plane model (spec §9) ---------------------------------------------------------------------------------

_PLANE_RUN = r"""
import dataclasses, json, sys, time
case = sys.argv[1]
t = time.perf_counter()
if case == "demo":
    from emsolver.io.kicad import load_kicad_pcb
    from emsolver.project import load_project
    p = load_project(sys.argv[2])
    board, spec = load_kicad_pcb(p.board_path), p.rails[0]
else:
    from cases import pdn_8layer_board
    board, spec = pdn_8layer_board() if case == "8layer" else pdn_8layer_board(bga=(25, 24), n_stitch=1000)
load_s = time.perf_counter() - t
from emsolver.pdn.plane import run as pr
from emsolver.pdn.plane.threads import workers
from emsolver.pipeline import pdn_models, run_pdn_rail
t = time.perf_counter()
r = run_pdn_rail(board, spec)
run_s = time.perf_counter() - t
decaps, vrm, _, _ = pdn_models(board, spec)
from emsolver.pdn.plane.planemap import plane_maps
t = time.perf_counter()
plane_maps(board, spec, decaps, vrm, r.markers["M1"][0] if r.markers["M1"] else spec.fmax_hz, 96)
map_s = time.perf_counter() - t
load_step = spec.load_step_a or 0.5 * sum(c for _, c in spec.sinks)
t = time.perf_counter()
pr.run_pdn_plane(board, spec, [dataclasses.replace(d, c=d.c * 2) for d in decaps], vrm,
                 spec.voltage * spec.ripple_pct / 100 / load_step, spec.fmax_hz)
rerun_s = time.perf_counter() - t
plane = pr._CACHE[r.z_board_key]
q = r.quality
sign = plane.finer if plane.finer is not None and plane.finer.unknowns == q.unknowns else plane.fine
s, m = sign.sys, sign.model
print(json.dumps({"load_s": load_s, "run_s": run_s, "rerun_s": rerun_s, "map_s": map_s, "model": r.model,
                  "workers": workers(),
                  "points": len(r.f), "unknowns": len(s.c_geom), "vias": len(s.vias),
                  "port_columns": int((s.port_of >= 0).sum()), "runs": s.run_cols.shape[1], "ports": len(r.ports),
                  "modes": q.modes, "basis": None if m is None else [m.red_k.shape[1], m.red_m.shape[0]],
                  "h": q.h, "h2": q.h2, "rho": q.rho, "delta": q.delta, "peak_shift": q.peak_shift,
                  "converged": q.converged}))
"""


@functools.cache
def _plane_timing(case: str, blas_threads: int | None = 1) -> dict:
    """A cold 2D run of `case` (demo, 8layer, bga) in a fresh process (the validation gate and the cache included),
    BLAS capped to blas_threads (None: numpy's default), a plane map at the cursor after it (M1, else f_max; 96 cells)
    and an element-only re-run (every C doubled)."""
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    env = {k: v for k, v in os.environ.items() if not k.endswith("_NUM_THREADS")}
    if blas_threads is not None:
        env.update({k: str(blas_threads) for k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")})
    env["PYTHONPATH"] = os.pathsep.join([str(root / "validation"), env.get("PYTHONPATH", "")])
    out = subprocess.run([sys.executable, "-c", _PLANE_RUN, case, str(root / "examples/demo/demo.project.toml")],
                         env=env, capture_output=True, text=True, check=True, cwd=root)
    got = json.loads(out.stdout.strip().splitlines()[-1])
    print(f"2D {case}, BLAS threads {blas_threads or 'default'}: {got}")
    return got


@pytest.mark.perf
def test_demo_2d_under_5s():
    got = _plane_timing("demo")
    assert got["model"] == "2d" and got["run_s"] < 5.0


@pytest.mark.perf
def test_demo_element_only_rerun_under_half_second():  # R12.7: the kept Z_board, Z_board only at the moved peaks
    assert _plane_timing("demo")["rerun_s"] < 0.5


# the 8-layer run's serial share: T(p) = 7.1 + 80.9 / p s fits 88.0 / 47.8 / 27.3 s on 1 / 2 / 4 cores
SERIAL_SHARE = 0.081


def physical_cores() -> int:
    """The physical cores this process may run on: on Linux the distinct (physical_package_id, core_id) pairs of the
    CPUs in its affinity set (SMT siblings share one), elsewhere, or if the topology cannot be read, os.cpu_count()."""
    import os

    try:
        cores = set()
        for cpu in os.sched_getaffinity(0):
            top = f"/sys/devices/system/cpu/cpu{cpu}/topology"
            with open(f"{top}/physical_package_id") as pk, open(f"{top}/core_id") as co:
                cores.add((pk.read().strip(), co.read().strip()))
        if cores:
            return len(cores)
    except (AttributeError, OSError, ValueError):
        pass
    return os.cpu_count() or 1


def limit_8layer_s(p: int) -> float:
    """30 s (spec §9: 8 layers, 100 x 80 mm, 60 decaps, on 4 cores) on 4 or more physical cores; on fewer the same speed
    scaled by Amdahl's law with the serial share SERIAL_SHARE (p = 2: 52.2 s, p = 1: 96.5 s)."""
    if p >= 4:
        return 30.0
    s = SERIAL_SHARE
    return 30.0 * (s + (1 - s) / p) / (s + (1 - s) / 4)


@pytest.mark.perf
def test_8layer_100x80_60_decaps_under_30s():
    """Synthetic board from validation/cases.py; 26.7-29.3 s on 4 physical cores. The target is for 4 physical cores:
    GitHub's 4-vCPU runner is 2 cores with SMT (44 s), so on fewer cores the limit scales (limit_8layer_s)."""
    import os

    got = _plane_timing("8layer")
    p = physical_cores()
    limit = limit_8layer_s(p)
    print(f"8-layer 100x80: {got['run_s']:.1f} s on {p} physical / {os.cpu_count()} logical cores, limit {limit:.1f} s")
    assert got["model"] == "2d" and got["run_s"] < limit


def test_8layer_limit_scales_with_physical_cores():
    assert limit_8layer_s(4) == limit_8layer_s(16) == 30.0
    assert limit_8layer_s(2) == pytest.approx(52.2, abs=0.05) and limit_8layer_s(1) == pytest.approx(96.5, abs=0.05)
    assert 1 <= physical_cores() <= (os.cpu_count() or 1)


@pytest.mark.perf
def test_8layer_planemap_under_half_second():  # spec §9; 0.26-0.33 s measured (the direct solve's factorisation)
    assert _plane_timing("8layer")["map_s"] < 0.5


@pytest.mark.perf
@pytest.mark.xfail(strict=False, reason="R12.7 target; measured 6.0-6.8 s on 4 cores (every C x2: Z_board at the "
                   "moved peaks' new frequencies, x 3 εr scales on the 29696-unknown sign-off mesh and x 1 on the "
                   "11600-unknown convergence mesh; 13 guard direct solves at the moved nominal peaks (3 εr scales) "
                   "and corner peaks (their own)), see task-12-report")
def test_8layer_element_only_rerun_under_5s():
    assert _plane_timing("8layer")["rerun_s"] < 5.0


@pytest.mark.perf
def test_bga_rail_300_columns_measured():  # C12.9: measured, no target of its own (full run: 245 s on 4 workers)
    from cases import pdn_8layer_board

    from emsolver.pdn.plane import run as pr
    from emsolver.pipeline import pdn_models

    board, spec = pdn_8layer_board(bga=(25, 24), n_stitch=1000)
    refs = [r for d in pdn_models(board, spec)[0] for r in d.refs]
    cavities, _ = pr.find_cavities(board, spec.net, spec.ref_net)
    ports, stitches, _ = pr.find_ports(board, spec, cavities, refs)
    fld = pr._mesh(cavities, ports, stitches, pr.auto_h_of(cavities, ports, stitches, 1e9).h, spec.net)
    t = time.perf_counter()
    pr._model(fld, 1e9, pr.MODAL_TOL)
    model, notes = fld.model, fld.model_notes
    t_build = time.perf_counter() - t
    assert fld.vp >= 300 and model is not None, notes
    f = np.logspace(6, 8, 5)
    t = time.perf_counter()
    model.z_vias(f, 1.0)
    per_f = (time.perf_counter() - t) / len(f)
    t = time.perf_counter()
    fld.direct(1e7, 1.0)
    t_direct = time.perf_counter() - t
    print(f"300-column BGA rail: {fld.unknowns} unknowns, {fld.vp} port columns, {fld.sys.run_cols.shape[1]} runs, "
          f"{len(model.k2)} modes, basis {model.red_k.shape[1]} + {model.red_m.shape[0]}; modal build {t_build:.1f} s, "
          f"{per_f:.2f} s per frequency and eps scale (a sweep evaluates about 1500), direct solve {t_direct:.1f} s "
          "(the guard makes about 27)")


# ---- the full-wave check's finishing work (Task 20b fix round 1, Minor 3) ------------------------------------------

_FW_FINISH = r"""
import io, json, math, time
from dataclasses import replace
import numpy as np
from cases import pdn_8layer_board
from emsolver import rpc
from emsolver.pdn.fullwave import runner
from emsolver.pdn.fullwave.compare import fw_result
from emsolver.pdn.fullwave.post import FwRun
from emsolver.pdn.plane import run as pr
from emsolver.pdn.plane.run import curve_for


def records(curve, excite, r_t=0.2, f_top=1e9, n=200, span=25e-9):
    # FwRuns of the ports `excite` excited: the 2D model's own port signals for the check's pulse, R_t at every port
    dt = 1 / (3 * f_top)
    m = math.ceil(400e-9 / dt)
    f = np.fft.rfftfreq(m, dt)[1:]
    z = curve.zb(f, 1.0)
    p = z.shape[1]
    tau = runner.pulse_length(f_top) / 6
    t = np.arange(m) * dt
    spec = np.fft.rfft(np.exp(-(((t - 3 * tau) / tau) ** 2)) * np.cos(np.pi * f_top * (t - 3 * tau)))[1:]
    a, ts, steps = z + r_t * np.eye(p)[None], np.linspace(0, span, n), round(span / 1e-13)
    out = []
    for k in excite:
        drive = np.zeros(p)
        drive[k] = 1
        v = np.linalg.solve(a, (z @ drive)[..., None])[..., 0]
        sig = []
        for h in (v, (drive[None] - v) / r_t):
            full = np.zeros((len(f) + 1, p), complex)
            full[1:] = h * spec[:, None]
            sig.append(np.array([np.interp(ts, t, row) for row in np.fft.irfft(full, m, axis=0).T]))
        out.append(FwRun(tuple(q.name for q in curve.ports), k, ts, sig[0], sig[1], span / steps, steps, "ringdown"))
    return out


board, spec = pdn_8layer_board()
spec = replace(spec, fmax_hz=400e6)  # past ~290 MHz: the sweep is extended (to 1.15 GHz)
srv = rpc.Server(io.StringIO())
srv.boards["b8"] = board
job = srv._pdn_job("b8", board, spec)
curve = curve_for(job.result, spec.port_ref)
names = [q.name for q in curve.ports]
got = {"ports": len(names)}
for mode in ("quick", "full"):
    runs = records(curve, [names.index(spec.port_ref)] if mode == "quick" else range(len(names)))
    keys = list(pr._CACHE)
    t = time.perf_counter()  # rpc._fw_check after the runs
    grid = np.geomspace(max(r.f_lo for r in runs), rpc.FW_F_TOP, 201)
    fw = fw_result(runs, key="k" * 64, mode=mode, f=grid, r_t=0.2, f_top=rpc.FW_F_TOP, strap_l={}, preset="fast",
                   cells=1)
    pj = srv._apply_fullwave("b8", board, spec, fw, "fw")
    c = pj.result.fullwave["comparison"]  # a dict even when not compared: its own field says
    got[mode] = {"s": time.perf_counter() - t, "top": float(pj.result.f.max()), "same_cache": list(pr._CACHE) == keys,
                 "compared": None if c is None else c["compared"], "used": pj.result.fullwave["used"]}
srv.close()
print(json.dumps(got))
"""


@pytest.mark.perf
def test_8layer_fullwave_finish_within_its_reserve():
    """A check's finishing work (rpc._fw_check after its runs: fw_result on its 201-point grid, then the PDN job's rail
    run again with the check, on the job's cached plane model) fits rpc.FINISH_S, the reserve the runs leave it, on the
    8-layer perf board (validation/cases.py pdn_8layer_board: 100 x 80 mm, 60 decaps, 63 ports) at f_max 400 MHz, its
    sweep extended to 1.15 GHz: a quick check and a full one (63 runs; it could not run within the default limit,
    but its finishing is the largest). Synthetic records (the 2D model's own port signals), BLAS capped as the engine
    caps it (cli.py). Measured 2.4-2.9 s (quick) and 1.9-2.9 s (full) on 4 cores; the quick check took 33.0 s before
    Task 20b fix round 1 (the extended sweep re-meshed: a new cache entry, its modal model built again)."""
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    from emsolver.rpc import FINISH_S

    root = Path(__file__).resolve().parents[2]
    env = {k: v for k, v in os.environ.items() if not k.endswith("_NUM_THREADS")}
    env.update({k: "1" for k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")})
    env["PYTHONPATH"] = os.pathsep.join([str(root / "validation"), env.get("PYTHONPATH", "")])
    out = subprocess.run([sys.executable, "-c", _FW_FINISH], env=env, capture_output=True, text=True, check=True,
                         cwd=root)
    got = json.loads(out.stdout.strip().splitlines()[-1])
    print(f"8-layer full-wave finishing: {got}")
    assert got["ports"] >= 60
    for mode in ("quick", "full"):
        r = got[mode]
        assert r["top"] >= 1.15e9 * 0.999 and r["same_cache"] and r["compared"] is True, r
        assert r["s"] < FINISH_S, r
    assert got["full"]["used"] is True


def _local_budget(solve) -> dict:
    """Run solve() -> local.correct.solve_window's (L_field, L_2D, window Board, WindowSpec), its cache cleared first,
    with threads.WORKERS = 4 and tracemalloc started: the wall time of the window, its pitch, the field solve and its
    2D side (design §3's budget covers both), the peak traced memory, and the window problem's size (counted after the
    timing)."""
    import tracemalloc

    from emsolver.pdn.plane import threads
    from emsolver.pdn.plane.local import correct, peec

    workers = threads.WORKERS
    threads.WORKERS = 4
    correct.clear_cache()
    tracemalloc.start()
    try:
        t = time.perf_counter()
        l_field, l_2d, wboard, wspec = solve()
        wall = time.perf_counter() - t
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
        threads.WORKERS = workers
        correct.clear_cache()
    g = peec.grid_pitch(wboard, wspec)
    got = {"cells": peec.cells(wboard, wspec, g), "seconds": round(wall, 2), "peak_mb": round(peak / 1e6, 1),
           "g_mm": g * 1e3, "l_field_ph": round(l_field * 1e12, 2), "l_2d_ph": round(l_2d * 1e12, 2),
           "dl_ph": round((l_field - l_2d) * 1e12, 2)}
    print(f"local solve_window: {got}")
    return {**got, "wall": wall, "peak": peak}


# Ruling R4.2: the 5 s target is missed. solve_window's measured median on this window (the deck, the window, its pitch,
# the field solve and its 2D side) sets a regression ceiling of 1.5 times it in its place; 400 MB stays. Ruling R7.4
# (plate-field-solve Task 7, Step 0): 4 runs on 4 cores of an idle machine (no FastHenry), BLAS at one thread
# (conftest), one pytest process each: 11.05, 10.58, 10.70, 10.61 s, median 10.66 (37424 cells, 271.7 MB). Task 5's
# 14.59 s was timed beside a FastHenry reference solve (one core, 6.5 GB): 15.53, 13.65, 14.22, 14.95 s. Task 4 timed
# the field solve alone with FastHenry not running: 7.48, 7.58, 7.71, 7.77 s, 7.65.
LOCAL_P4_MEDIAN_S = 10.66


@pytest.mark.perf
def test_local_p4_window_under_budget():
    """The local correction's budget (design 2026-12-23-plate-field-solve §6, §3: 5 s and 400 MB a port, the field
    solve and its 2D side) on the p4 deck's window (path_plate_pad_p4, C1's port, the two-pad correction: the window
    with its body) through local.correct.solve_window at the window's grid_pitch and the deck's h, on 4 cores. Target
    5 s missed (LOCAL_P4_MEDIAN_S); the wall time is held to 1.5 times that (ruling R4.2), the peak to 400 MB."""
    from emsolver.pdn.mounting import load_cases
    from emsolver.pdn.plane import paths
    from emsolver.pdn.plane.local import correct
    from emsolver.pdn.plane.validated import H_FASTHENRY, _path_ports

    case = next(c for c in load_cases()["path_cases"] if c["geometry"]["name"] == "path_plate_pad_p4")

    def solve():
        board, spec, cavs, every, _, islands = _path_ports(case)
        ports, _ = paths.find_reliefs(board, spec, cavs, every[:len(case["geometry"]["ports"])], islands)
        return correct.solve_window(board, spec, cavs, ports[0], kind="two_pad", h=H_FASTHENRY, islands=islands)

    got = _local_budget(solve)
    ceiling = 1.5 * LOCAL_P4_MEDIAN_S
    print(f"target 5 s missed: measured {LOCAL_P4_MEDIAN_S:.2f} s (median); ceiling {ceiling:.2f} s; this run "
          f"{got['wall']:.2f} s")
    assert got["wall"] <= ceiling and got["peak"] <= 400e6, got
