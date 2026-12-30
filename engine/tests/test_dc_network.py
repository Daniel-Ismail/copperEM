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


def test_face_lengths():
    # copper edge exactly on a face line: no copper on that face; a 45-degree band crossing a face
    g = rasterize(box(0, 0, 1e-3, 0.5e-3), (0, 0, 1e-3, 1e-3), h=0.5e-3)
    assert g.fx.tolist() == [[1.0], [0.0]] and g.fy.tolist() == [[0.0, 0.0]]
    band = LineString([(0, 0), (1e-3, 1e-3)]).buffer(0.05e-3, cap_style="flat")
    g2 = rasterize(band, (0, 0, 1e-3, 1e-3), h=0.5e-3)
    # the band (0.1 mm wide) crosses the face x = 0.5 mm over 0.1 * sqrt(2) mm, split between two rows
    assert g2.fx.sum() * 0.5e-3 == pytest.approx(0.1e-3 * math.sqrt(2), rel=1e-5)  # float32 storage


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


def test_disconnected_sink_error_points_at_unfilled_zones():
    from dataclasses import replace

    from emsolver.notes import UNVALIDATED, Note

    b, rail = strip_board_sink_on_island()
    refill = "zone {}/In1.Cu has no fill: refill zones in KiCad (B) and save before solving"
    b = replace(b, warnings=[Note(refill.format("GND"), UNVALIDATED, "GND"), Note(refill.format("N"), UNVALIDATED, "N")])
    with pytest.raises(DcSetupError, match="not connected to source") as e:
        solve_dc_once(b, rail, 0.1e-3)
    assert refill.format("N") in str(e.value) and "GND" not in str(e.value)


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


def _bga_board(pitch, dia, off, n=6, size=20e-3):
    """Plane with a source pad near one corner and an n x n BGA sink (U1) whose balls may be
    smaller than a cell, so neighbouring balls of the same sink share cells."""
    from cases import _rect_ring, board_with
    from emsolver.dc import Rail, Terminal
    from emsolver.model import Pad, Zone

    pads = [Pad("U3", "1", "N", ("F.Cu",), "rect", (2e-3, 2e-3), (2e-3, 2e-3), 0.0)]
    for i in range(n):
        for j in range(n):
            pads.append(Pad("U1", f"{i}_{j}", "N", ("F.Cu",), "circle",
                            (12e-3 + off[0] + i * pitch, 12e-3 + off[1] + j * pitch), (dia, dia), 0.0))
    b = board_with(pads=pads, zones=[Zone("N", "F.Cu", [_rect_ring(0, 0, size, size)])])
    return b, Rail("N", Terminal("U3", voltage=1.0), [Terminal("U1", current=5.0)])


@pytest.mark.parametrize("pitch,dia", [(0.4e-3, 0.2e-3), (0.5e-3, 0.25e-3)])
@pytest.mark.parametrize("off", [(0.0, 0.0), (0.07e-3, 0.11e-3), (0.13e-3, 0.02e-3)])
@pytest.mark.parametrize("h", [1e-3 / 3, 1e-3 / 6])
def test_fine_pitch_bga_balls_sharing_cells(pitch, dia, off, h):
    b, rail = _bga_board(pitch, dia, off)
    sol = solve_dc_once(b, rail, h)
    assert len(sol.pad_drops) == 36 and sol.max_drop > 0
    assert sol.i_source == pytest.approx(5.0, rel=1e-9)  # every ball's current reaches the source


def test_sink_overlapping_another_terminal_is_still_an_error():
    from emsolver.dc import Rail, Terminal
    from emsolver.model import Pad

    b, _ = _bga_board(0.4e-3, 0.2e-3, (0.0, 0.0))
    u2 = Pad("U2", "1", "N", ("F.Cu",), "circle", (12.2e-3, 12e-3), (0.2e-3, 0.2e-3), 0.0)  # between two U1 balls
    from cases import board_with
    b2 = board_with(pads=[*b.pads, u2], zones=b.zones, stackup=b.stackup)
    rail = Rail("N", Terminal("U3", voltage=1.0), [Terminal("U1", current=5.0), Terminal("U2", current=1.0)])
    with pytest.raises(DcSetupError, match=r"sink U2 pad 1 overlaps .*sink U1"):
        solve_dc_once(b2, rail, 1e-3 / 3)


def _via_between(left_ref, right_ref, rail_sinks):
    """Plane with a 1 mm drill via at (5, 5) mm; pads `left_ref` and `right_ref` both reach into
    its barrel circle, so the via's equipotential disc touches both."""
    from cases import _rect_ring, board_with
    from emsolver.dc import Rail, Terminal
    from emsolver.model import Pad, Via, Zone

    pads = [Pad("J1", "1", "N", ("F.Cu",), "rect", (1e-3, 1e-3), (1e-3, 1e-3), 0.0),
            Pad(left_ref, "1", "N", ("F.Cu",), "rect", (4.6e-3, 5e-3), (0.6e-3, 0.6e-3), 0.0),
            Pad(right_ref, "2", "N", ("F.Cu",), "rect", (5.4e-3, 5e-3), (0.6e-3, 0.6e-3), 0.0)]
    vias = [Via("N", (5e-3, 5e-3), 1.4e-3, 1.0e-3, ("F.Cu", "B.Cu"))]
    b = board_with(pads=pads, vias=vias, zones=[Zone("N", "F.Cu", [_rect_ring(0, 0, 10e-3, 10e-3)])])
    return b, Rail("N", Terminal("J1", voltage=1.0), [Terminal(r, current=c) for r, c in rail_sinks])


def test_via_disc_joining_two_terminals_is_an_error():
    b, rail = _via_between("U1", "U2", [("U1", 1.0), ("U2", 1.0)])
    with pytest.raises(DcSetupError, match=r"via at \(5\.000, 5\.000\) mm joins sink U1 and sink U2"):
        solve_dc_once(b, rail, 0.25e-3)


def test_via_disc_joining_pads_of_one_terminal_merges_them():
    b, rail = _via_between("U1", "U1", [("U1", 2.0)])
    sol = solve_dc_once(b, rail, 0.25e-3)
    assert sol.pad_drops["U1.1"] == sol.pad_drops["U1.2"] and sol.i_source == pytest.approx(2.0, rel=1e-9)



def _fractured_plate(slit_x):
    """10 x 4 mm plate with a 2 x 1 mm hole, stored KiCad-style as one outline: the hole is
    joined to the top edge by a 0.1 um wide slit at x = slit_x. Contacts at both ends."""
    from shapely.geometry import box
    from cases import board_with
    from emsolver.model import Pad, Zone

    slit = box(slit_x - 0.05e-6, 0, slit_x + 0.05e-6, 1.5e-3)
    fill = box(0, 0, 10e-3, 4e-3).difference(box(4e-3, 1.5e-3, 6e-3, 2.5e-3)).difference(slit)
    assert fill.geom_type == "Polygon" and not fill.interiors
    pads = [Pad("J1", "1", "N", ("F.Cu",), "rect", (0.25e-3, 2e-3), (0.5e-3, 4e-3), 0.0),
            Pad("J2", "1", "N", ("F.Cu",), "rect", (9.75e-3, 2e-3), (0.5e-3, 4e-3), 0.0)]
    return board_with(pads=pads, zones=[Zone("N", "F.Cu", [list(fill.exterior.coords)[:-1]])])


def test_fracture_slit_on_a_face_line_does_not_cut_the_plane():
    from emsolver.geometry import copper

    rail = strip_board(1e-3, 1e-3, 35e-6)[1]  # J1 -> J2, 1 A
    on_face = _fractured_plate(5.0e-3)  # x = 5 mm is a face line at h = 0.1 mm
    off_face = _fractured_plate(5.03e-3)
    assert len(copper(on_face, "F.Cu", "N").geoms[0].interiors) == 1  # the slit is closed: a plain hole
    r_on = solve_dc_once(on_face, rail, 0.1e-3).max_drop
    r_off = solve_dc_once(off_face, rail, 0.1e-3).max_drop
    assert r_on == pytest.approx(r_off, rel=5e-3)


def test_declared_scipy_floor_has_cg_rtol():  # _solve_spd calls cg(rtol=...), new in SciPy 1.12
    import tomllib
    from pathlib import Path

    deps = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text())["project"]["dependencies"]
    floor = next(d for d in deps if d.replace(" ", "").startswith("scipy>="))
    assert tuple(int(x) for x in floor.split(">=")[1].split(".")[:2]) >= (1, 12)


def test_columns_equal_the_single_solve():
    from emsolver.dc import Rail, Terminal
    from tree_board import tree_board

    b = tree_board({"N": [("J1", 0), ("U1", 5e-3), ("U2", 9e-3)]}, [("J1", 0)])
    at = lambda a, c: Rail("N", Terminal("J1", voltage=0.0), [Terminal("U1", a), Terminal("U2", c)])
    s = solve_dc_once(b, at(0.7, -0.2), 0.1e-3, columns=[{"U1": 1.0}, {"U2": 1.0}])
    assert [r for r, _ in s.pad_rows] == ["U1", "U2"]
    got = s.column_drops @ [0.7, -0.2]
    assert got.tolist() == pytest.approx([s.load_drops["U1"], s.load_drops["U2"]], rel=1e-9)
    assert solve_dc_once(b, at(0.7, -0.2), 0.1e-3).load_drops == s.load_drops


def test_iterative_columns_equal_the_single_solve(monkeypatch):
    monkeypatch.setattr(network, "DIRECT_SOLVE_MAX", 10)
    b, rail = strip_board(20e-3, 1e-3, 35e-6)
    s = solve_dc_once(b, rail, 0.1e-3, columns=[{"J2": 1.0}, {}])
    assert s.column_drops[0].tolist() == pytest.approx([s.max_drop, 0.0], rel=1e-7)


def test_tied_terminal_has_one_potential_and_unequal_pad_currents():
    from emsolver.dc import Rail, Terminal
    from tree_board import tree_board

    b = tree_board({"N": [("J1", 0), ("U1", 5e-3), ("U1", 15e-3)]}, [("J1", 0)])
    def solve(tied):
        return solve_dc_once(b, Rail("N", Terminal("J1", voltage=0.0), [Terminal("U1", 1.0, tied=tied)]), 0.1e-3)
    free, tied = solve(False), solve(True)
    assert len(set(tied.pad_drops.values())) == 1
    assert tied.max_drop < free.max_drop  # the near pad takes all of the current: only the first 5 mm drop


def test_overlapping_parts_join_only_when_asked():
    from emsolver.dc import Rail, Terminal
    from tree_board import tree_board

    b = tree_board({"N": [("J1", 0), ("U1", 5e-3), ("U2", 5.1e-3)]}, [("J1", 0)])
    rail = Rail("N", Terminal("J1", voltage=0.0), [Terminal("U1", 1.0), Terminal("U2", 1.0)])
    with pytest.raises(DcSetupError, match="cannot be told apart"):
        solve_dc_once(b, rail, 0.5e-3)
    s = solve_dc_once(b, rail, 0.5e-3, merge=True)
    assert s.load_drops["U1"] == s.load_drops["U2"] and any("solved as one point" in w for w in s.warnings)
