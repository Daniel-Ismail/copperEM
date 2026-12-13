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
