"""Cells with several pieces of copper in them (dc/pieces.py): a gap narrower than a cell must still separate them."""

import numpy as np
import pytest
from shapely import affinity
from shapely.geometry import box
from shapely.ops import unary_union

from cases import _hole_free
from emsolver.dc import DcSetupError, run_dc, solve_dc_once
from emsolver.dc.network import assemble
from emsolver.model import Track, Via, Zone
from test_dc_local import _pad, _rail, board_with


def _zone(copper, layer="F.Cu"):
    """A zone fill from copper drawn in mm."""
    return Zone("N", layer, [[(x * 1e-3, y * 1e-3) for x, y in ring] for ring in _hole_free(copper)])


def _slit_plane(gap, angle=0.0):
    """40 x 20 mm of copper, cut by a slit that leaves 4 mm or so at one end, a pad on each side."""
    plane = box(0, 0, 40, 20)
    if gap:
        plane = plane.difference(affinity.rotate(box(20 - gap / 2, -10, 20 + gap / 2, 16), angle, origin=(20, 16)))
    return board_with(pads=[_pad("J1", 5e-3, 5e-3, 1e-3), _pad("U1", 35e-3, 5e-3, 1e-3)], zones=[_zone(plane)]), _rail(("U1", 1.0))


@pytest.mark.parametrize("angle", [0, 7, 45])
def test_a_slit_narrower_than_the_cells_keeps_its_sides_apart(angle):
    """0.05 mm of slit under cells of 0.5 and 0.25 mm. With one node per cell it vanished: 1.09 mV instead of 1.9 or 2.2,
    at both cell sizes, so the halving rule passed it. Reference: cells smaller than the slit."""
    board, rail = _slit_plane(0.05, angle)
    fine = solve_dc_once(board, rail, 0.045e-3).max_drop
    whole = solve_dc_once(*_slit_plane(0), 0.25e-3).max_drop
    assert fine > 1.7 * whole
    for h in (0.5e-3, 0.25e-3):
        assert solve_dc_once(board, rail, h).max_drop == pytest.approx(fine, rel=0.03)
    res = run_dc(board, rail)
    assert res.converged and res.solution.max_drop == pytest.approx(fine, rel=0.02)


def test_sides_cut_apart_completely_are_not_connected():
    plane = unary_union([box(0, 0, 19.99, 20), box(20.01, 0, 40, 20)])
    board = board_with(pads=[_pad("J1", 5e-3, 5e-3, 1e-3), _pad("U1", 35e-3, 5e-3, 1e-3)], zones=[_zone(plane)])
    for h in (0.5e-3, 0.3e-3):
        with pytest.raises(DcSetupError, match="not connected to source"):
            solve_dc_once(board, _rail(("U1", 1.0)), h)


def test_a_rounding_gap_between_abutting_fills_stays_closed():
    """Two fills 0.1 um apart are one piece of copper on the board (geometry.net_copper)."""
    plane = [_zone(box(0, 0, 19.9999, 20)), _zone(box(20, 0, 40, 20))]
    pads = [_pad("J1", 5e-3, 5e-3, 1e-3), _pad("U1", 35e-3, 5e-3, 1e-3)]
    split = solve_dc_once(board_with(pads=pads, zones=plane), _rail(("U1", 1.0)), 0.3e-3).max_drop
    assert split == pytest.approx(solve_dc_once(*_slit_plane(0), 0.3e-3).max_drop, rel=1e-3)


def test_current_is_conserved_and_the_faces_add_up():
    """The links of a face shared by several pieces carry the face's own conductance together, and the map's current
    through any column of cells is the load's."""
    board, rail = _slit_plane(0.05, 7)
    net = assemble(board, rail, 0.25e-3)
    assert net.split.pieces
    sol = solve_dc_once(board, rail, 0.25e-3)
    assert sol.i_source == pytest.approx(1.0, rel=1e-6)
    sigma_t = net.sigma * board.stackup.layer("F.Cu").thickness
    faces = np.concatenate([f[m] for g in net.grids for f, m in zip((g.fx, g.fy), net.link_masks)])
    plain = np.ones(len(faces), dtype=bool)  # away from the terminals, whose links are shortened
    got = np.bincount(net.face_of, net.gl[: net.n_inplane], minlength=len(faces)) / sigma_t
    plain &= np.isclose(got, faces, rtol=1e-5)
    assert (~plain).sum() < 100 and len(np.unique(net.face_of)) == len(faces)


def test_a_via_joins_the_piece_it_stands_on():
    """A track on the plane's layer runs 0.03 mm beside it. The via is on the track, so the plane is not fed by it."""
    plane, strip = box(0, 0, 30, 9.9), box(0, 9.93, 30, 10.1)
    lower = Track("B.Cu", "N", (2e-3, 10.015e-3), (28e-3, 10.015e-3), 0.17e-3)
    vias = [Via("N", (28e-3, 10.015e-3), 0.17e-3, 0.1e-3, ("F.Cu", "B.Cu")),
            Via("N", (2e-3, 10.015e-3), 0.17e-3, 0.1e-3, ("F.Cu", "B.Cu"))]
    for target, joined in ((10.015e-3, True), (5e-3, False)):
        board = board_with(pads=[_pad("J1", 1e-3, 10.015e-3, 0.15e-3), _pad("U1", 29e-3, target, 0.15e-3)],
                           zones=[_zone(unary_union([plane, strip]))], tracks=[lower], vias=vias)
        if joined:
            want = solve_dc_once(board, _rail(("U1", 1.0)), 0.025e-3).max_drop
            assert solve_dc_once(board, _rail(("U1", 1.0)), 0.25e-3).max_drop == pytest.approx(want, rel=0.05)
        else:
            with pytest.raises(DcSetupError, match="not connected to source"):
                solve_dc_once(board, _rail(("U1", 1.0)), 0.25e-3)


def test_several_columns_see_the_slit_too():
    """The power tree's unit solves (columns) use the same network."""
    board, rail = _slit_plane(0.05)
    sol = solve_dc_once(board, rail, 0.25e-3, columns=[{"U1": 2.0}], merge=True)
    assert sol.column_drops.max() == pytest.approx(2 * sol.max_drop, rel=1e-6)
    assert sol.max_drop > 1.7 * solve_dc_once(*_slit_plane(0), 0.25e-3).max_drop
