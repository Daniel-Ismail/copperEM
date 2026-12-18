import time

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
