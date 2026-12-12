import math

import numpy as np
import pytest
from cases import strip_board, strip_board_sink_on_island, strip_board_with_island
from shapely.geometry import LineString, box

from emsolver.constants import RHO_CU_20
from emsolver.dc import DcSetupError, rasterize, solve_dc_once
from emsolver.dc import network


def test_coverage_full_and_half():
    g = rasterize(box(0, 0, 1e-3, 1e-3), (0, 0, 2e-3, 1e-3), h=0.5e-3)
    assert g.coverage.shape == (2, 4)
    assert g.coverage[:, :2].min() == 1.0 and g.coverage[:, 2:].max() == 0.0


def test_coverage_partial_and_thin_horizontal_track():
    g = rasterize(box(0, 0, 0.75e-3, 1e-3), (0, 0, 1e-3, 1e-3), h=0.5e-3)
    assert g.coverage[0].tolist() == pytest.approx([1.0, 0.5])
    # 0.05 mm horizontal track on a 0.5 mm grid must not fall between sample lines
    thin = LineString([(0, 0.26e-3), (1e-3, 0.26e-3)]).buffer(0.025e-3, cap_style="flat")
    g2 = rasterize(thin, (0, 0, 1e-3, 1e-3), h=0.5e-3, sub=20)
    assert g2.coverage[0].tolist() == pytest.approx([0.1, 0.1], rel=0.05)


def test_strip_drop_and_current_density():
    b, rail = strip_board(L=20e-3, w=1e-3, t=35e-6)
    sol = solve_dc_once(b, rail, h=0.1e-3)
    assert sol.max_drop == pytest.approx(RHO_CU_20 * (20e-3 - 0.1e-3) / (1e-3 * 35e-6), rel=1e-9)
    assert sol.load_drops == {"J2": pytest.approx(sol.max_drop)}
    mid = sol.j[0][5, 100]  # A/m of width: 1 A over 1 mm
    assert mid == pytest.approx(1.0 / 1e-3, rel=1e-6)


def test_floating_island_excluded_and_warned():
    b, rail = strip_board_with_island()
    sol = solve_dc_once(b, rail, 0.1e-3)
    assert any("island" in w for w in sol.warnings) and math.isfinite(sol.max_drop)


def test_sink_on_island_is_error():
    with pytest.raises(DcSetupError, match="not connected to source"):
        solve_dc_once(*strip_board_sink_on_island(), 0.1e-3)


def test_cell_cap(monkeypatch):
    monkeypatch.setattr(network, "MAX_CELLS_PER_LAYER", 20_000)
    sol = solve_dc_once(*strip_board(1.0, 0.5, 35e-6), h=1e-6)  # would be 5e11 cells
    assert sol.grids[0].nx * sol.grids[0].ny <= 20_000 and any("cell size raised" in w for w in sol.warnings)
    assert np.isfinite(sol.max_drop)


def test_iterative_path_is_deterministic(monkeypatch):
    monkeypatch.setattr(network, "DIRECT_SOLVE_MAX", 100)  # force the AMG-preconditioned CG path
    b, rail = strip_board(20e-3, 1e-3, 35e-6)
    s1, s2 = solve_dc_once(b, rail, 0.05e-3), solve_dc_once(b, rail, 0.05e-3)
    assert s1.v.tobytes() == s2.v.tobytes()
    assert s1.max_drop == pytest.approx(RHO_CU_20 * 19.9e-3 / (1e-3 * 35e-6), rel=1e-6)


def test_initial_guess_does_not_change_the_answer(monkeypatch):
    monkeypatch.setattr(network, "DIRECT_SOLVE_MAX", 100)
    b, rail = strip_board(20e-3, 1e-3, 35e-6)
    coarse = solve_dc_once(b, rail, 0.1e-3)
    plain = solve_dc_once(b, rail, 0.05e-3)
    seeded = solve_dc_once(b, rail, 0.05e-3, guess=coarse)
    assert seeded.max_drop == pytest.approx(plain.max_drop, rel=1e-7)
    assert seeded.iterations < plain.iterations
