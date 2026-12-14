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
