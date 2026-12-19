"""Rectilinear graded FDTD mesh for the full-wave check (spec §6.3)."""

from __future__ import annotations

import re
from dataclasses import replace

import numpy as np
import pytest
from cases import plane_pair_board
from emsolver.constants import C0
from emsolver.model import CopperLayer, Stackup, Via
from emsolver.pdn.fullwave import FullwaveError
from emsolver.pdn.fullwave.geometry import MIN_SPACE_M, antipad_half, build_fw_model
from emsolver.pdn.fullwave.mesh import RATIO, FwMesh, build_mesh
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.ports import find_ports
from emsolver.project import RailSpec
from test_fullwave_geometry import SPEC, _decap, _ic, _model, _vrm

MM = 1e-3
F_TOP = 3e9


def _board(**kw):
    return plane_pair_board(a=20 * MM, b=16 * MM, d=0.2 * MM, eps_r=4.3,
                            parts=[_decap("C1", 5, 8), _ic("U1", 14, 8), _vrm("U2", 3, 3)], **kw)


def _thin_copper(board, t=17e-6):  # 1/2 oz inner layers, as the demo board: thinner than min_space
    st = board.stackup
    copper = [CopperLayer(c.name, c.index, t if c.name.startswith("In") else c.thickness) for c in st.copper]
    return replace(board, stackup=Stackup(copper, st.dielectrics))


def _has_line(lines, v, tol=1e-12):
    return np.min(np.abs(lines - v)) <= tol


def test_three_cells_per_dielectric():
    for board in (_board(), _thin_copper(_board())):
        m, _ = _model(board)
        mesh = build_mesh(m, F_TOP)
        for z0, z1, _, _ in m.dielectrics:
            # the faces are lines, exactly: the stack is never merged or moved (a plate moved by half a 17 um copper
            # layer would change the cavity by several %)
            assert _has_line(mesh.z, z0) and _has_line(mesh.z, z1)
            inside = mesh.z[(mesh.z > z0 + 1e-12) & (mesh.z < z1 - 1e-12)]
            assert len(inside) >= 2, (z0, z1, inside)
        for _, _, z0, z1 in m.metals:
            assert _has_line(mesh.z, z0) and _has_line(mesh.z, z1)


def test_lambda_over_20_xy():
    m, _ = _model(_board())
    for f_top in (1e9, F_TOP):
        mesh = build_mesh(m, f_top)
        step = C0 / (f_top * np.sqrt(4.3)) / 20
        assert np.max(np.diff(mesh.x)) <= step * (1 + 1e-9)
        assert np.max(np.diff(mesh.y)) <= step * (1 + 1e-9)
        assert np.max(np.diff(mesh.z)) <= step * (1 + 1e-9)
    # the domain holds the board with an air margin on every side
    mesh = build_mesh(m, F_TOP)
    assert mesh.x[0] < 0 and mesh.x[-1] > 20 * MM and mesh.y[0] < 0 and mesh.y[-1] > 16 * MM
    top = max(z1 for _, z1, _, _ in m.dielectrics)
    assert mesh.z[0] < 0 and mesh.z[-1] > top + 2 * 50e-6


def test_lines_merged_below_min_space():
    """Two stitching vias 10 um apart give face lines 10 um apart: merged into one, and no two x or y lines end up
    closer than min_space."""
    base = _board()
    stitch = [Via("GND", (10 * MM, 4 * MM), 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu")),
              Via("GND", (10.01 * MM, 4 * MM), 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu"))]
    board = replace(base, vias=[*base.vias, *stitch])
    cavities, _ = find_cavities(board, SPEC.net, SPEC.ref_net)
    ports, _, _ = find_ports(board, SPEC, cavities, ["C1"])
    for min_space in (20e-6, 50e-6):
        m = build_fw_model(board, SPEC, ports, min_space=min_space)
        mesh = build_mesh(m, F_TOP)
        for lines in (mesh.x, mesh.y):
            assert np.min(np.diff(lines)) >= min_space * (1 - 1e-9)
        s = next(v[2] for v in m.vias if abs(v[0] - 10 * MM) < 1e-9)
        lo, hi = 10 * MM - s / 2, 10.01 * MM - s / 2  # the two vias' left faces, 10 um apart: one line between
        assert len(mesh.x[(mesh.x >= lo - 1e-9) & (mesh.x <= hi + 1e-9)]) == 1


def test_cell_cap_message():
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    cells = len(mesh.x) * len(mesh.y) * len(mesh.z)
    assert mesh.cells == cells
    with pytest.raises(FullwaveError, match="pick a region or a coarser mesh") as err:
        build_mesh(m, F_TOP, cell_cap=cells - 1)
    assert f"{cells:,} cells" in str(err.value)
    assert re.search(r"cap", str(err.value))
    assert build_mesh(m, F_TOP, cell_cap=cells).cells == cells


def test_features_on_lines():
    """Plate edges, via faces (and their antipads in the planes), strap edges and port boxes are mesh lines."""
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    for v in (0.0, 20 * MM):
        assert _has_line(mesh.x, v)
    for v in (0.0, 16 * MM):
        assert _has_line(mesh.y, v)
    for x, y, s, z0, z1 in m.vias:
        for lines, c in ((mesh.x, x), (mesh.y, y)):
            assert _has_line(lines, c - s / 2) and _has_line(lines, c + s / 2)
        assert _has_line(mesh.z, z0) and _has_line(mesh.z, z1)
    for x, y, s, z0, z1 in m.vias:
        if z0 < 1e-12:  # a barrel through the planes (not a strap post): its antipad faces too
            a = antipad_half(s)
            assert _has_line(mesh.x, x - a) and _has_line(mesh.x, x + a)
    for _, (x0, y0, z0, x1, y1, z1), _ in m.ports:
        assert all(_has_line(mesh.x, v) for v in (x0, x1))
        assert all(_has_line(mesh.y, v) for v in (y0, y1))
        assert all(_has_line(mesh.z, v) for v in (z0, z1))
    for _, _, z in m.straps:
        assert _has_line(mesh.z, z)


def test_graded():
    """Neighbouring cells differ by at most RATIO (1.5) wherever the features leave room to grade."""
    assert RATIO == 1.5
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    for lines in (mesh.x, mesh.y, mesh.z):
        d = np.diff(lines)
        r = np.maximum(d[1:] / d[:-1], d[:-1] / d[1:])
        assert np.max(r) <= RATIO * (1 + 1e-6), np.max(r)


def test_mesh_deterministic():
    m, _ = _model(_board())
    a, b = build_mesh(m, F_TOP), build_mesh(m, F_TOP)
    assert isinstance(a, FwMesh)
    for u, v in ((a.x, b.x), (a.y, b.y), (a.z, b.z)):
        assert u.dtype == np.float64 and np.array_equal(u, v)
        assert np.all(np.diff(u) > 0)


def test_mesh_at_the_models_min_space_only():
    """M17.11: the stacked straps are checked at the model's min_space (a neck narrower than 2 min_space is cut), so
    the mesh merges lines at that same distance: build_mesh uses the model's min_space and refuses another one."""
    m, _ = _model(_board())
    assert m.min_space == MIN_SPACE_M
    assert np.array_equal(build_mesh(m, F_TOP).x, build_mesh(m, F_TOP, min_space=MIN_SPACE_M).x)
    with pytest.raises(FullwaveError, match=r"min_space of 50 um.*checked at 20 um"):
        build_mesh(m, F_TOP, min_space=50e-6)


# ---- refinement at concave plate corners and narrow plate features (Task 19 fix, ruling R19.5) -------------------

F_TOP_7 = 4e9  # validation case 7's
SPEC_7 = RailSpec("VDD", 1.0, "", [("U1", 1.0)], port_ref="U1")


def _two_pad(ref, kind, x, y):
    return {"ref": ref, "kind": kind, "at": (x * MM, y * MM), "pkg": "0402",
            "pins": [(-0.5 * MM, 0.0, "VDD", True), (0.5 * MM, 0.0, "GND", True)]}


def _lshape():
    """Validation case 7's L: 30 x 30 mm less a 15 x 15 mm corner, the concave plate corner at (15, 15) mm."""
    pts = [(0, 0), (30, 0), (30, 15), (15, 15), (15, 30), (0, 30)]
    return plane_pair_board(a=0.0, b=0.0, d=0.2 * MM, outline=[(x * MM, y * MM) for x, y in pts],
                            parts=[_two_pad("U1", "load", 25, 7), _two_pad("C1", "decap", 7, 25)])


def _slot():
    """Validation case 7's slot board: 30 x 20 mm, a 10 x 1 mm slot through both plates at y 9.5-10.5 mm."""
    hole = [(10 * MM, 9.5 * MM), (20 * MM, 9.5 * MM), (20 * MM, 10.5 * MM), (10 * MM, 10.5 * MM)]
    return plane_pair_board(a=30 * MM, b=20 * MM, d=0.2 * MM, holes=[hole],
                            parts=[_two_pad("U1", "load", 15, 5), _two_pad("C1", "decap", 15, 15)])


def _base_cell(f_top):
    return C0 / (f_top * np.sqrt(4.3)) / 20


def _cells_over(lines, lo, hi):
    d = np.diff(lines)
    return d[(lines[1:] > lo + 1e-12) & (lines[:-1] < hi - 1e-12)]


def test_refined_at_a_concave_plate_corner():
    """The field of a plate is singular at a concave (re-entrant) corner: there the mesh has cells of at most h /
    CORNER_DIV within CORNER_ZONE h of the corner (x and y), h the base cell (lambda / 20 at f_top), graded back to h by
    at most RATIO. On case 7's L, (15, 15) mm: with 1.8 mm cells there its first mode read 4.3 % high against the 2D
    model and the analytic segmentation (the mesh study of Task 19's fix: 2.6 % at 0.45 mm)."""
    from emsolver.pdn.fullwave.mesh import CORNER_DIV, CORNER_ZONE

    m, _ = _model(_lshape(), spec=SPEC_7, decaps=("C1",))
    mesh = build_mesh(m, F_TOP_7)
    h = _base_cell(F_TOP_7)
    c, r = 15 * MM, CORNER_ZONE * h
    for lines in (mesh.x, mesh.y):
        near = _cells_over(lines, c - r, c + r)
        assert near.size >= 2 * CORNER_DIV and near.max() <= h / CORNER_DIV * (1 + 1e-9), near
        around = _cells_over(lines, c - 4 * h, c + 4 * h)  # no via near the corner: graded freely
        assert np.max(np.maximum(around[1:] / around[:-1], around[:-1] / around[1:])) <= RATIO * (1 + 1e-6)
        assert np.max(np.diff(lines)) <= h * (1 + 1e-9)


def test_three_cells_across_a_narrow_slot():
    """A narrow plate feature (two facing plate edges less than CELLS_ACROSS base cells apart: a slot, a neck) gets at
    least CELLS_ACROSS cells across: case 7's 1 mm slot had one 1 mm cell (h 1.8 mm), and its ends are concave plate
    corners, refined as such."""
    from emsolver.pdn.fullwave.mesh import CELLS_ACROSS, CORNER_DIV

    assert CELLS_ACROSS == 3
    m, _ = _model(_slot(), spec=SPEC_7, decaps=("C1",))
    mesh = build_mesh(m, F_TOP_7)
    h = _base_cell(F_TOP_7)
    across = _cells_over(mesh.y, 9.5 * MM, 10.5 * MM)
    assert across.size >= CELLS_ACROSS and _has_line(mesh.y, 9.5 * MM) and _has_line(mesh.y, 10.5 * MM)
    for x in (10 * MM, 20 * MM):  # the slot's ends
        assert _cells_over(mesh.x, x - h / 2, x + h / 2).max() <= h / CORNER_DIV * (1 + 1e-9)


def test_no_refinement_on_a_rectangle_or_at_antipads():
    """A rectangular plate has no concave corner and no narrow feature: its mesh is the plain graded one (case 6's
    runs stay valid). The square antipads of the vias (other-net barrels through a plate) are holes with concave
    corners too, here 1.25 mm across (a 0.8 mm drill): they are the vias' own lines (mesh.py), never refined as
    corners; nor are the pads and escapes on the outer layers (only the cavity plates count)."""
    from emsolver.pdn.fullwave.mesh import refinement_zones

    big = plane_pair_board(a=20 * MM, b=16 * MM, d=0.2 * MM, vias=[Via("VDD", (6 * MM, 6 * MM), 1.2 * MM, 0.8 * MM,
                                                                        ("F.Cu", "B.Cu")),
                                                                    Via("GND", (12 * MM, 9 * MM), 1.2 * MM, 0.8 * MM,
                                                                        ("F.Cu", "B.Cu"))],
                           parts=[_decap("C1", 5, 12), _ic("U1", 14, 8)])
    m, _ = _model(big)
    assert 2 * antipad_half(max(s for _, _, s, _, _ in m.vias)) > 1 * MM
    h = _base_cell(F_TOP)
    assert refinement_zones(m, h) == ([], [])
    m_l, _ = _model(_lshape(), spec=SPEC_7, decaps=("C1",))
    zx, zy = refinement_zones(m_l, _base_cell(F_TOP_7))
    assert [(a, b) for a, b, _ in zx] == [pytest.approx((15 * MM - _base_cell(F_TOP_7), 15 * MM + _base_cell(F_TOP_7)))]
    assert len(zy) == 1
