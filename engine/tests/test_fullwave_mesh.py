"""Rectilinear graded FDTD mesh for the full-wave check (spec §6.3)."""

from __future__ import annotations

import re
from dataclasses import replace

import numpy as np
import pytest
from cases import plane_pair_board
from test_fullwave_geometry import SPEC, _decap, _ic, _model, _vrm

from emsolver.constants import C0
from emsolver.model import CopperLayer, Stackup, Via
from emsolver.pdn.fullwave import FullwaveError
from emsolver.pdn.fullwave.geometry import MIN_SPACE_M, antipad_half, build_fw_model
from emsolver.pdn.fullwave.mesh import RATIO, FwMesh, build_mesh
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.ports import find_ports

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
