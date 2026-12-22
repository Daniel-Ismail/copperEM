"""Cut-cell mesh of the plane cavities and the sparse assembly of the coupled system (spec §4.1, §5.1, §5.2).

Cavities are built directly (rectangles, a rotated strip, holes, islands) except where the test needs the port search
(find_ports on validation/cases.py's plane_pair_board and six-layer boards). Each part (island) of a cavity has its own
grid over its window of the cavity's lattice (from cell part_ij0); cells below are on the cavity's lattice (a cavity of
one part has its window at (0, 0)). Units: m; MM converts.
"""

from __future__ import annotations

import math
import time
from dataclasses import replace

import numpy as np
import pytest
import scipy.sparse as sp
from cases import fill_around, plane_pair_board, six_layer_gnd_vdd_gnd, six_layer_gnd_vdd_gnd_vdd_gnd
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import spsolve
from shapely import affinity
from shapely.geometry import MultiPolygon, Point, Polygon, box
from shapely.ops import unary_union

from emsolver.constants import C0, EPS0, MU0, PLATING_DEFAULT_M
from emsolver.dc.grid import rasterize
from emsolver.model import Via, Zone
from emsolver.notes import CAUTION, INFO, UNVALIDATED
from emsolver.pdn.mounting import microstrip_l_per_m
from emsolver.pdn.plane import mesh
from emsolver.pdn.plane.cavities import Cavity, find_cavities
from emsolver.pdn.plane.mesh import H_MIN, SUB, auto_h, build_system
from emsolver.pdn.plane.network import port_columns
from emsolver.pdn.plane.paths import PathIsland
from emsolver.pdn.plane.ports import Port, Stitch, ViaNode, find_ports
from emsolver.project import RailSpec

MM = 1e-3
D = 0.2e-3
T_CU = 35e-6
R_BARREL = 0.1 * MM + PLATING_DEFAULT_M


def cavity(shape, index=0, upper="In1.Cu", lower="In2.Cu", d=D, eps_r=4.3) -> Cavity:  # rail lower, reference upper
    mp = shape if isinstance(shape, MultiPolygon) else MultiPolygon([shape])
    return Cavity(index, upper, lower, lower, upper, d, eps_r, 0.02, T_CU, T_CU, mp, float(mp.area), ())


def node(key, cav, x_mm, y_mm, r=R_BARREL, sign=1, net="VDD") -> ViaNode:
    return ViaNode(key, net, cav, (x_mm * MM, y_mm * MM), r, sign)


def port(name, *nodes, plate_l=None) -> Port:
    return Port(name, "decap", name, nodes[0].xy, "F.Cu", tuple(nodes), tuple(plate_l or [1e-12] * len(nodes)), ())


def cavity_area(s, k):  # copper area of cavity k's unknowns: c_geom = coverage h^2 / d
    return s.c_geom[s.offsets[k]:s.offsets[k + 1]].sum() * s.cavities[k].d


def test_total_capacitance():  # sum C = eps0 eps_r A / d within 0.5 % on a 50 x 40 mm pair at h = 1 mm
    """Cavity 0 sits on the lattice; cavity 1 is shifted off it by (0.37, 0.61) mm and has a 10 mm round split (a
    hole above 4 mm2: kept), so its border and the hole are cut cells."""
    c0 = cavity(box(0, 0, 50 * MM, 40 * MM))
    shifted = box(0.37 * MM, 0.61 * MM, 50.37 * MM, 40.61 * MM).difference(Point(30.3 * MM, 20.1 * MM).buffer(5 * MM))
    c1 = cavity(shifted, 1, "In2.Cu", "In3.Cu", d=0.1e-3, eps_r=3.8)
    s = build_system([c0, c1], [], [], 1 * MM)
    assert s.h == 1 * MM and s.offsets[0] == 0 and s.offsets[-1] == len(s.c_geom) == s.k_geom.shape[0]
    for k, c in enumerate([c0, c1]):
        total = EPS0 * c.eps_r * s.c_geom[s.offsets[k]:s.offsets[k + 1]].sum()
        assert total == pytest.approx(EPS0 * c.eps_r * c.area / c.d, rel=5e-3)
    assert (s.cavity_of == np.repeat([0, 1], np.diff(s.offsets))).all()
    # one lattice for every cavity: cavity 1's grid starts on cavity 0's grid lines
    g0, g1 = s.grids
    assert (g1.x0 - g0.x0) / s.h == pytest.approx(round((g1.x0 - g0.x0) / s.h), abs=1e-9)
    assert (g1.y0 - g0.y0) / s.h == pytest.approx(round((g1.y0 - g0.y0) / s.h), abs=1e-9)


def test_laplacian_nullspace_per_island():  # k_geom @ ones == 0 per island; rank N - n_islands
    """Cavity 0 has two islands (one rotated 20 degrees: cut cells), cavity 1 one, on top of them: three islands, no
    link between cavities."""
    two = MultiPolygon([box(0, 0, 10 * MM, 6 * MM),
                        affinity.rotate(box(14 * MM, 0, 24 * MM, 5 * MM), 20, origin="center")])
    c1 = cavity(box(1.3 * MM, 0.4 * MM, 13.3 * MM, 8.4 * MM), 1, "In2.Cu", "In3.Cu")
    s = build_system([cavity(two), c1], [], [], 1 * MM)
    k = s.k_geom
    n = k.shape[0]
    assert abs(k - k.T).max() == 0
    assert np.abs(k @ np.ones(n)).max() < 1e-12 * abs(k).max()
    offdiag = k - np.diag(k.diagonal())
    assert offdiag.max() <= 0
    n_islands, labels = connected_components(k, directed=False)
    assert n_islands == 3
    assert all(len(set(s.cavity_of[labels == i])) == 1 for i in range(n_islands))
    assert np.linalg.matrix_rank(k.toarray()) == n - n_islands
    # one part (grid) per island, the parts of a cavity consecutive, each island one part
    assert len(s.grids) == len(s.node_index) == 3 and list(s.part_cavity) == [0, 0, 1]
    assert (s.part_of == np.repeat(np.arange(3), np.diff(s.part_offsets))).all()
    assert all(len(set(s.part_of[labels == i])) == 1 for i in range(n_islands))
    assert list(s.offsets) == [0, s.part_offsets[2], n] and s.part_offsets[0] == 0 and s.part_offsets[-1] == n


def _two_islands(gap_lo, gap_hi):  # 20 x 10 mm, split along y at x in [gap_lo, gap_hi] mm: one cavity, two islands
    return cavity(MultiPolygon([box(0, 0, gap_lo * MM, 10 * MM), box(gap_hi * MM, 0, 20 * MM, 10 * MM)]))


def _local(s, p, i, j):  # cell (i, j) of the cavity's lattice as an index (row, column) of part p's window; None off it
    i, j = i - s.part_ij0[p][0], j - s.part_ij0[p][1]
    return (j, i) if 0 <= i < s.grids[p].nx and 0 <= j < s.grids[p].ny else None


def _unknown(s, p, i, j):  # unknown of part p at cell (i, j) of the cavity's lattice; -1 for none (or off its window)
    at = _local(s, p, i, j)
    return -1 if at is None else int(s.node_index[p][at])


def _part(s, x_mm, y_mm):  # the part whose grid has copper in the cell of (x, y) mm (away from a split: one part)
    i, j = math.floor(x_mm * MM / s.h), math.floor(y_mm * MM / s.h)
    (p,) = [p for p in range(len(s.grids)) if (at := _local(s, p, i, j)) is not None and s.grids[p].coverage[at] > 0]
    return p


def test_split_inside_one_cell_keeps_the_islands_apart():
    """A 0.3 mm split at x in [10.1, 10.4] mm lies inside cell column 10 at h = 1 mm. Each island (a part of the
    cavity's polygon) is rasterised on its own, on the cavity's lattice: column 10 gets an unknown in each part, with no
    link between them, so k_geom has two components (rank N - 2) and each island its own capacitance (area / d)."""
    s = build_system([_two_islands(10.1, 10.4)], [], [], 1 * MM)
    n = s.offsets[-1]
    assert len(s.grids) == len(s.node_index) == 2 and list(s.part_cavity) == [0, 0]
    assert s.part_offsets[0] == 0 and s.part_offsets[-1] == n and list(s.offsets) == [0, n]
    assert (s.part_of == np.repeat([0, 1], np.diff(s.part_offsets))).all() and (s.cavity_of == 0).all()
    left, right = _part(s, 2, 5), _part(s, 18, 5)
    assert {left, right} == {0, 1}
    # each part's window of the cavity's lattice (20 x 10 cells from (0, 0)): columns 0..10 and 10..19
    assert [tuple(s.part_ij0[p]) for p in (left, right)] == [(0, 0), (10, 0)]
    assert [(s.grids[p].nx, s.grids[p].ny) for p in (left, right)] == [(11, 10), (10, 10)]
    assert all((g.x0, g.y0) == pytest.approx((i0 * s.h, j0 * s.h), abs=1e-15) for g, (i0, j0) in zip(s.grids,
                                                                                                     s.part_ij0))
    assert all(_unknown(s, p, 10, j) >= 0 for p in (left, right) for j in range(10))
    n_islands, labels = connected_components(s.k_geom, directed=False)
    assert n_islands == 2 and all(len(set(labels[s.part_of == p])) == 1 for p in (0, 1))
    assert np.linalg.matrix_rank(s.k_geom.toarray()) == n - 2
    for p, area in ((left, 10.1 * 10 * MM**2), (right, 9.6 * 10 * MM**2)):
        assert s.c_geom[s.part_offsets[p]:s.part_offsets[p + 1]].sum() * D == pytest.approx(area, abs=0.01 * MM**2)


def test_via_spread_stays_in_its_island():
    """A 0.3 mm split at x in [9.9, 10.2] mm covers the face between cell columns 9 and 10 at h = 1 mm. Vias 0.3 and
    0.2 mm left of it (x = 9.6 and 9.7 mm) are in the left island: their columns of b put no weight in the right one
    (bilinear over every unknown around them they put 10 and 20 % there) and sum to their sign; the rest is
    renormalised (V0: 0.72, 0.18 -> 0.8, 0.2). V2, inside the right island (its window from cell column 10), takes
    the plain bilinear weights of its 4 cells on the cavity's lattice."""
    vias = [node("V0", 0, 9.6, 5.3), node("V1", 0, 9.7, 2.3, sign=-1), node("V2", 0, 14.3, 6.8)]
    s = build_system([_two_islands(9.9, 10.2)], [port(f"P{k}", v) for k, v in enumerate(vias)], [], 1 * MM)
    left, right = _part(s, 2, 5), _part(s, 18, 5)
    assert connected_components(s.k_geom, directed=False)[0] == 2 and {left, right} == {0, 1}
    b = s.b.tocsc()
    for j, (v, p) in enumerate(zip(vias, (left, left, right))):
        assert (s.part_of[b[:, [j]].indices] == p).all() and s.part_of[s.node_of[(v.key, 0)]] == p
        assert b[:, [j]].sum() == pytest.approx(v.sign, abs=1e-12)
    assert _column(s, 0, left) == pytest.approx({(9, 5): 0.8, (9, 4): 0.2}, abs=1e-12)
    assert _column(s, 1, left) == pytest.approx({(9, 2): -0.8, (9, 1): -0.2}, abs=1e-12)
    assert tuple(s.part_ij0[right]) == (10, 0)
    assert _column(s, 2, right) == pytest.approx(_bilinear(14.3 * MM, 6.8 * MM, 1 * MM), abs=1e-12)
    assert len(_column(s, 2, right)) == 4 and s.node_of[("V2", 0)] == _unknown(s, right, 14, 6)
    assert s.notes == []


def test_via_spread_respects_slots_within_one_island():
    """One island (one part) at h = 1 mm with cuts that remove face links between cells that stay unknowns. The
    spread keeps the via's own cell, a face neighbour only where k_geom links it to that cell, the diagonal only where
    k_geom links it to a kept face neighbour; renormalised.
    - A 0.3 mm slot from the bottom edge to y = 12 mm at x in [9.9, 10.2] mm covers the faces between columns 9 and 10
      in rows 0..11: vias beside it on either side put no weight across it.
    - Past the slot's end, at (9.6, 12.3) mm, every link is there: the plain bilinear weights (the diagonal through
      the face neighbour above the slot's end).
    - An L-shaped cut cuts both faces of the diagonal cell of a via at (4.6, 15.3) mm, not the via cell's own: the
      diagonal is left out, the three others renormalised."""
    slot = box(9.9 * MM, 0, 10.2 * MM, 12 * MM)
    ell = box(4.9 * MM, 12 * MM, 5.1 * MM, 15.1 * MM).union(box(4.9 * MM, 14.9 * MM, 8 * MM, 15.1 * MM))
    shape = box(0, 0, 20 * MM, 20 * MM).difference(slot).difference(ell)
    vias = [node("V0", 0, 9.6, 5.3), node("V1", 0, 10.4, 7.6, sign=-1), node("V2", 0, 9.6, 12.3),
            node("V3", 0, 4.6, 15.3)]
    s = build_system([cavity(shape)], [port(f"P{k}", v) for k, v in enumerate(vias)], [], 1 * MM)
    assert len(s.grids) == 1 and connected_components(s.k_geom, directed=False)[0] == 1
    assert all(s.node_index[0][j, i] >= 0 for i, j in ((10, 5), (10, 4), (9, 7), (9, 8), (5, 14)))  # cut off, kept
    assert _column(s, 0) == pytest.approx({(9, 5): 0.8, (9, 4): 0.2}, abs=1e-12)
    assert _column(s, 1) == pytest.approx({(10, 7): -0.9, (10, 8): -0.1}, abs=1e-12)
    assert _column(s, 2) == pytest.approx(_bilinear(9.6 * MM, 12.3 * MM, 1 * MM), abs=1e-12)
    assert len(_column(s, 2)) == 4
    assert _column(s, 3) == pytest.approx({(4, 15): 0.72 / 0.98, (5, 15): 0.08 / 0.98, (4, 14): 0.18 / 0.98},
                                          abs=1e-12)
    assert s.b.sum(axis=0).A1 == pytest.approx([1, -1, 1, 1], abs=1e-12) and s.notes == []


def test_via_in_the_split_placed_in_the_nearest_island():
    """A via whose centre lies in the split (in neither island) is placed in the nearest part, and then as any via
    is: in a [9.9, 10.2] mm split at h = 1 mm, V0 at x = 10.0 mm is 0.1 mm from the left island and 0.2 mm from the
    right; its cell (column 10) has no copper of the left island, so it is attached at the left island's nearest
    cell (9, 5), noted, one cell. V1 at x = 10.15 mm is nearest the right island, which has copper in its cell: placed
    there, no note (as a via over a cut cell), one cell (the cell left of it is the other island's)."""
    vias = [node("V0", 0, 10.0, 5.5), node("V1", 0, 10.15, 2.5)]
    s = build_system([_two_islands(9.9, 10.2)], [port(f"P{k}", v) for k, v in enumerate(vias)], [], 1 * MM)
    left, right = _part(s, 2, 5), _part(s, 18, 5)
    assert tuple(s.part_ij0[right]) == (10, 0)  # the right island's window starts at its cell column 10
    assert _unknown(s, left, 10, 5) < 0 and _unknown(s, right, 10, 5) >= 0
    assert s.node_of == {("V0", 0): _unknown(s, left, 9, 5), ("V1", 0): _unknown(s, right, 10, 2)}
    assert _column(s, 0, left) == {(9, 5): 1.0} and _column(s, 1, right) == {(10, 2): 1.0}
    assert s.notes == ["via V0 lies outside the In1.Cu/In2.Cu plane overlap: attached at the nearest copper"]
    assert s.notes[0].severity == UNVALIDATED


def test_part_windows_bounded_for_many_islands():
    """A 21 x 21 field of 0.42 mm antipads at 0.8 mm pitch on a 40 x 30 mm plane: they merge, leaving 20 x 20 copper
    islands between them, 401 parts with the plane (a 1000-ball BGA in small). At h = 0.5 mm the cavity's lattice is
    80 x 60 cells. Each part's grid covers only its window of that lattice, so the parts' cells add up to the plane's
    80 x 60 and a few per island, under 2 x the lattice's, not 401 x. Each window lies in the lattice and starts on
    it, and together they hold all of the copper (their coverage, put back on the lattice, is the whole cavity's). A
    via at a cell centre in the island around (12.8, 10.8) mm, whose window starts at its cell (25, 21), is placed
    there: its column of b is that one cell of the island's part, no note."""
    h = 0.5 * MM
    discs = unary_union([Point((10 + 0.8 * i) * MM, (8 + 0.8 * j) * MM).buffer(0.42 * MM) for i in range(21)
                         for j in range(21)])
    shape = box(0, 0, 40 * MM, 30 * MM).difference(discs)
    assert len(shape.geoms) == 401
    s = build_system([cavity(shape)], [port("C1", node("V0", 0, 12.75, 10.75))], [], h)
    nx, ny = 80, 60
    assert len(s.grids) == len(s.node_index) == len(s.part_ij0) == 401 and s.part_ij0.shape == (401, 2)
    cells = sum(g.nx * g.ny for g in s.grids)
    assert nx * ny < cells <= 2 * nx * ny
    cov = np.zeros((ny, nx))
    for g, idx, (i0, j0) in zip(s.grids, s.node_index, s.part_ij0):
        assert idx.shape == (g.ny, g.nx) and 0 <= i0 <= nx - g.nx and 0 <= j0 <= ny - g.ny
        assert (g.x0, g.y0) == pytest.approx((i0 * h, j0 * h), abs=1e-15)
        cov[j0:j0 + g.ny, i0:i0 + g.nx] += g.coverage
    assert cov == pytest.approx(rasterize(shape, (0, 0, 40 * MM, 30 * MM), h, SUB).coverage, abs=1e-6)
    p = s.part_of[s.node_of[("V0", 0)]]
    assert tuple(s.part_ij0[p]) == (25, 21) and s.node_of[("V0", 0)] == _unknown(s, p, 25, 21)
    assert _column(s, 0, p) == {(25, 21): 1.0} and s.notes == []


def test_rotated_rectangle_cut_cell():  # 30° rotated 40 x 4 mm strip: two-port DC inductance vs mu0 d L / w within 2 %
    """The strip's ends are the two ports, each its last 2 mm of cells tied (36 mm apart): the DC inductance between
    them is mu0 d R, R the resistance in squares of the network whose links conduct face length / h (cut cell)."""
    theta = math.radians(30)
    ox, oy = 3.1 * MM, 1.7 * MM
    strip = affinity.translate(affinity.rotate(box(0, -2 * MM, 40 * MM, 2 * MM), 30, origin=(0, 0)), ox, oy)
    s = build_system([cavity(strip)], [], [], 0.2 * MM)
    g, idx = s.grids[0], s.node_index[0]
    xc, yc = g.centers()
    jj, ii = np.nonzero(idx >= 0)
    along = np.empty(s.offsets[-1])
    along[idx[jj, ii]] = (xc[ii] - ox) * math.cos(theta) + (yc[jj] - oy) * math.sin(theta)
    a, b = along < 2 * MM, along > 38 * MM
    inner = ~(a | b)
    k = s.k_geom.tocsr()
    v = np.zeros(len(along))
    v[a] = 1.0
    v[inner] = spsolve(k[inner][:, inner].tocsc(), -(k[inner][:, a] @ v[a]))
    current = (k @ v)[a].sum()
    assert MU0 * D / current == pytest.approx(MU0 * D * 36 * MM / (4 * MM), rel=0.02)


def test_attached_antipad_filled_others_kept():
    """20 x 20 mm, two cavities of one shape with three holes: a 0.8 mm antipad at (5, 5) mm around a port via
    attached in cavity 0 only (filled back there, kept in cavity 1), a 0.8 mm antipad at (15, 5) with no attached via
    (kept), and a 3 x 3 mm split at (10, 15) with a stitch via in it (kept: 9 mm2 is a split, not an antipad)."""
    ap1 = Point(5 * MM, 5 * MM).buffer(0.4 * MM)
    ap2 = Point(15 * MM, 5 * MM).buffer(0.4 * MM)
    split = box(8.5 * MM, 13.5 * MM, 11.5 * MM, 16.5 * MM)
    shape = box(0, 0, 20 * MM, 20 * MM).difference(ap1).difference(ap2).difference(split)
    st = Stitch("V9", (node("V9", 0, 10, 15, net="GND"), node("V9", 1, 10, 15, sign=-1, net="GND")), (5e-12,))
    s = build_system([cavity(shape), cavity(shape, 1, "In2.Cu", "In3.Cu")], [port("C1", node("V0", 0, 5, 5))],
                     [st], 0.5 * MM)
    full = 20 * MM * 20 * MM
    assert cavity_area(s, 0) == pytest.approx(full - ap2.area - split.area, abs=0.01 * MM**2)
    assert cavity_area(s, 1) == pytest.approx(full - ap1.area - ap2.area - split.area, abs=0.01 * MM**2)
    # (5, 5) mm is a grid corner at h = 0.5 mm: the four cells around it
    assert (s.grids[0].coverage[9:11, 9:11] == 1).all() and (s.grids[1].coverage[9:11, 9:11] < 1).all()
    assert (s.grids[0].coverage[9:11, 29:31] < 1).all()  # (15, 5): no attached via, its antipad stays
    assert (s.grids[0].coverage[28:32, 18:22] == 0).all()  # the split stays


def test_auto_h_floor():  # largest attached via r = 0.2 mm -> h >= 1.0 mm
    """The floor is 5 x the largest radius of the port and stitch vias up to 0.5 mm; larger plated holes (a mounting
    hole tied to GND) do not set it. It applies after the 1 mm cap, so it may exceed it."""
    c = cavity(box(0, 0, 50 * MM, 40 * MM))
    c1 = cavity(box(0, 0, 50 * MM, 40 * MM), 1, "In2.Cu", "In3.Cu")
    ports = [port("C1", node("V0", 0, 10, 10, r=0.2 * MM)), port("C2", node("V1", 0, 20, 10, r=0.1 * MM))]
    assert C0 / (10e9 * math.sqrt(4.3)) / 20 < 0.75 * MM  # lambda / 20 at 10 GHz, under the floor
    assert auto_h([c], ports, [], 10e9) == pytest.approx(1.0 * MM, rel=1e-12)

    def stitch(key, r):
        return Stitch(key, (node(key, 0, 30, 30, r=r, net="GND"), node(key, 1, 30, 30, r=r, sign=-1, net="GND")),
                      (5e-12,))

    mounting = stitch("H1", 1.6 * MM)  # an M3 plated mounting hole on GND
    assert auto_h([c, c1], ports, [mounting], 10e9) == pytest.approx(1.0 * MM, rel=1e-12)
    assert auto_h([c, c1], ports, [mounting, stitch("V5", 0.25 * MM)], 10e9) == pytest.approx(1.25 * MM, rel=1e-12)
    assert auto_h([c, c1], [port("J1", node("H2", 0, 5, 5, r=0.6 * MM))], [mounting], 1e9) == pytest.approx(1.0 * MM)
    assert auto_h([c], [port("J1", node("H2", 0, 5, 5, r=0.5 * MM))], [], 1e9) == pytest.approx(2.5 * MM)


def test_pad_nodes_do_not_set_the_floor():
    """Ruling R2.2: a pad node's radius (find_ports' rule A: a pad's equivalent radius, 0.39 mm for an 0603 0R link's
    0.8 x 0.95 mm pad) is a port's size, not a via's, so it does not set h_floor: the vias' 0.1 mm does (0.5 mm),
    at 20 GHz too (lambda / 20 = 0.36 mm, under it)."""
    c = cavity(box(0, 0, 50 * MM, 40 * MM))
    pad = port("R1", replace(node("PR1.2", 0, 10, 10, r=0.2235 * 1.75 * MM), pad=True), plate_l=[0.0])
    via = port("C1", node("V0", 0, 20, 10, r=0.1 * MM))
    assert mesh.h_floor([port("R1", replace(pad.nodes[0], pad=False))], []) > 1.9 * MM  # a via of that radius sets it
    assert mesh.h_floor([pad, via], []) == pytest.approx(0.5 * MM, rel=1e-12)
    assert mesh.h_floor([pad], []) == H_MIN
    assert auto_h([c], [pad, via], [], 20e9) == pytest.approx(0.5 * MM, rel=1e-12)


def test_island_via_entries_set_the_floor():
    """Ruling R4.10: h_floor and auto_h_of take the path islands. A via entry is a real barrel (its radius sets the
    floor as a port's via does); a plate-edge entry (ViaNode.edge: a contact strip, r its length / 4) does not. Every
    entry's antipad is filled back in auto_h_of's estimate, as build_system fills it."""
    c = cavity(box(0, 0, 50 * MM, 40 * MM))
    via = port("C1", node("V0", 0, 20, 10, r=0.1 * MM))
    barrel = _island("IVDD.0", ["R1"], [node("V7", 0, 10, 10, r=0.2 * MM)])
    strip = _island("IVDD.1", ["R2"], [replace(node("EIVDD.1.0", 0, 30, 10, r=0.25 * MM), edge=True)])
    assert mesh.h_floor([via], [], [barrel]) == pytest.approx(1.0 * MM, rel=1e-12)
    assert mesh.h_floor([via], [], [strip]) == pytest.approx(0.5 * MM, rel=1e-12)
    assert mesh.h_floor([via], [], [barrel, strip]) == pytest.approx(1.0 * MM, rel=1e-12)
    assert auto_h([c], [via], [], 20e9, [barrel]) == pytest.approx(1.0 * MM, rel=1e-12)  # lambda / 20 = 0.36 mm
    assert auto_h([c], [via], [], 20e9, [strip]) == pytest.approx(0.5 * MM, rel=1e-12)
    hole = box(29.7 * MM, 9.7 * MM, 30.3 * MM, 10.3 * MM)  # the strip entry's antipad
    holed = cavity(box(0, 0, 50 * MM, 40 * MM).difference(hole))
    bare, filled = mesh.auto_h_of([holed], [via], [], 1e9), mesh.auto_h_of([holed], [via], [], 1e9, [strip])
    assert filled.cells * filled.h ** 2 - bare.cells * bare.h ** 2 == pytest.approx(hole.area, rel=1e-9)


def test_auto_h_wavelength_neck_and_cap():
    """min(lambda / 20 in the worst cavity's dielectric, the narrowest neck / 3, 1 mm); the neck proxy 2 A / P (a
    long strip's width), antipads (holes below 4 mm2) left out of it."""
    c = cavity(box(0, 0, 50 * MM, 40 * MM))
    low = cavity(box(0, 0, 50 * MM, 40 * MM), 1, "In2.Cu", "In3.Cu", eps_r=3.5)
    small = [port("C1", node("V0", 0, 10, 10, r=0.1 * MM))]
    assert auto_h([c], small, [], 1e9) == pytest.approx(1.0 * MM, rel=1e-12)  # plain FR-4 plane: 1 mm, not 7.2 mm
    assert C0 / (1e9 * math.sqrt(4.3)) / 20 > 7 * MM
    assert auto_h([c, low], small, [], 10e9) == pytest.approx(C0 / (10e9 * math.sqrt(4.3)) / 20, rel=1e-12)
    strip = cavity(box(0, 0, 50 * MM, 3 * MM), 1, "In2.Cu", "In3.Cu")
    neck = 2 * (50 * 3) / (2 * (50 + 3)) * MM
    assert auto_h([c, strip], small, [], 1e9) == pytest.approx(neck / 3, rel=1e-12)
    holes = [Point((2 + 1.5 * k) * MM, 1.5 * MM).buffer(0.3 * MM).exterior.coords for k in range(30)]
    holey = cavity(Polygon(box(0, 0, 50 * MM, 3 * MM).exterior.coords, holes), 1, "In2.Cu", "In3.Cu")
    assert auto_h([c, holey], small, [], 1e9) == pytest.approx(neck / 3, rel=1e-12)
    slot = cavity(box(0, 0, 50 * MM, 40 * MM).difference(box(2 * MM, 2 * MM, 48 * MM, 38 * MM)))  # a 2 mm frame
    frame = 2 * (50 * 40 - 46 * 36) / (2 * (50 + 40) + 2 * (46 + 36)) * MM
    assert auto_h([slot], small, [], 1e9) == pytest.approx(frame / 3, rel=1e-12)


def test_auto_h_neck_per_part():
    """The neck is taken per part (island) of each cavity and the smallest kept: a 3 mm strip beside a 50 x 40 mm
    plane in one cavity sets it (over the two parts together 2 A / P = 15 mm). The parts are those of the mesh: the
    polygon with its attached vias' antipads filled back, so a copper disc left inside an attached via's antipad ring
    (its own part before the fill, 2 A / P = its 0.25 mm radius) is merged and sets nothing (the via's 0.5 mm floor
    would otherwise be the cell)."""
    small = [port("C1", node("V0", 0, 10, 10, r=0.1 * MM))]
    two = cavity(MultiPolygon([box(0, 0, 50 * MM, 40 * MM), box(0, 45 * MM, 50 * MM, 48 * MM)]))
    neck = 2 * (50 * 3) / (2 * (50 + 3)) * MM
    assert auto_h([two], small, [], 1e9) == pytest.approx(neck / 3, rel=1e-12)
    ring = Point(10 * MM, 10 * MM).buffer(0.4 * MM).difference(Point(10 * MM, 10 * MM).buffer(0.25 * MM))
    ringed = cavity(box(0, 0, 50 * MM, 40 * MM).difference(ring))
    assert len(ringed.poly.geoms) == 2
    assert auto_h([ringed], small, [], 1e9) == pytest.approx(1.0 * MM, rel=1e-12)
    assert len(build_system([ringed], small, [], 1 * MM).grids) == 1  # the same fill: one part


def test_auto_h_ignores_slivers_and_never_below_h_min(monkeypatch):
    """Only parts of at least 1 mm2 that build_system would mesh set the neck, and h >= H_MIN = 0.1 mm.
    - A 2 um x 2 mm sliver beside a 50 x 40 mm plane (2 A / P = 2 um) leaves h at 1 mm, with a 0.15 mm via (whose
      0.75 mm floor it set before) or with a 0.6 mm one (no floor: h was 0.67 um). So does a 0.8 x 0.8 mm island.
    - A 0.2 x 10 mm strip (2 mm2, neck 0.196 mm: 65 um cells) with no via of r <= 0.5 mm gets H_MIN.
    - A part build_system would drop (no unknown at the h it would set) is passed over: with the area threshold
      lifted, a 0.5 um wide sliver gets no unknown at the 0.75 mm floor (face copper < MIN_FACE h, coverage under
      MIN_COVERAGE) and leaves h at 1 mm, where the 2 um one (meshed at 0.75 mm) sets the floor."""
    plane = box(0, 0, 50 * MM, 40 * MM)
    sliver = box(0, 40.5 * MM, 2 * MM, 40.502 * MM)
    small, large = [port("C1", node("V0", 0, 10, 10, r=r)) for r in (0.15 * MM, 0.6 * MM)]
    for vias in ([small], [large]):
        assert auto_h([cavity(MultiPolygon([plane, sliver]))], vias, [], 1e9) == pytest.approx(1.0 * MM, rel=1e-12)
        assert auto_h([cavity(MultiPolygon([plane, box(0, 45 * MM, 0.8 * MM, 45.8 * MM)]))], vias, [],
                      1e9) == pytest.approx(1.0 * MM, rel=1e-12)
    assert H_MIN == 0.1 * MM
    strip = cavity(box(0, 0, 10 * MM, 0.2 * MM))
    assert 2 * (10 * 0.2) / (2 * (10 + 0.2)) * MM / 3 < H_MIN
    assert auto_h([strip], [large], [], 1e9) == pytest.approx(H_MIN, rel=1e-12)

    monkeypatch.setattr(mesh, "NECK_MIN_AREA", 0.0)
    thin = cavity(MultiPolygon([plane, box(0, 40.3 * MM, 2 * MM, 40.3005 * MM)]))
    assert len(build_system([thin], [small], [], 0.75 * MM).grids) == 1  # dropped at 0.75 mm
    assert auto_h([thin], [small], [], 1e9) == pytest.approx(1.0 * MM, rel=1e-12)
    assert len(build_system([cavity(MultiPolygon([plane, sliver]))], [small], [], 0.75 * MM).grids) == 2
    assert auto_h([cavity(MultiPolygon([plane, sliver]))], [small], [], 1e9) == pytest.approx(0.75 * MM, rel=1e-12)


def test_incidence_and_stitch_coupling():
    """Columns: the port nodes (port order), then the stitch nodes. Two ports on one (via, cavity) share its unknown
    in two columns. A stitch (one run here) adds u u^T / sum(plate_l), u the sum of its nodes' columns of b (each its
    sign spread bilinearly, as b): 64 nonzeros for V9's two nodes off the cell centres, 9 for V8's three on one. So
    the run's KVL reads its nodes' voltages where b does: in a field linear over each plate, at the via's true centre
    (bilinear interpolation is exact there), not at its nearest cell centre. port_plate_l is the port's, 0 on stitch
    columns."""
    sq = box(0, 0, 10 * MM, 10 * MM)
    cavs = [cavity(sq), cavity(sq, 1, "In2.Cu", "In3.Cu"), cavity(sq, 2, "In3.Cu", "In4.Cu")]
    p1 = port("C1", node("V0", 0, 2.2, 2.2), node("V1", 0, 7.7, 2.2), plate_l=[3e-12, 4e-12])
    p2 = port("U1", node("V0", 0, 2.2, 2.2), plate_l=[3e-12])
    s2 = Stitch("V9", (node("V9", 0, 5.1, 6.3, net="GND"), node("V9", 1, 5.1, 6.3, sign=-1, net="GND")), (5e-12,))
    s3 = Stitch("V8", (node("V8", 0, 8.5, 8.5, net="GND"), node("V8", 1, 8.5, 8.5, sign=-1, net="GND"),
                       node("V8", 2, 8.5, 8.5, net="GND")), (2e-12, 6e-12))
    s = build_system(cavs, [p1, p2], [s2, s3], 1 * MM)
    assert [(v.key, v.cavity) for v in s.vias] == [("V0", 0), ("V1", 0), ("V0", 0), ("V9", 0), ("V9", 1), ("V8", 0),
                                                   ("V8", 1), ("V8", 2)]
    assert list(s.port_of) == [0, 0, 1, -1, -1, -1, -1, -1]
    assert list(s.port_plate_l) == [3e-12, 4e-12, 3e-12, 0, 0, 0, 0, 0]
    u = s.node_of
    assert len(u) == 7
    assert u[("V0", 0)] == s.node_index[0][2, 2] and u[("V1", 0)] == s.node_index[0][2, 7]
    assert u[("V9", 1)] == s.node_index[1][6, 5] and u[("V8", 2)] == s.node_index[2][8, 8]
    b = s.b.toarray()
    assert b.shape == (s.offsets[-1], 8)
    assert b.sum(axis=0) == pytest.approx([1, 1, 1, 1, -1, 1, -1, 1], abs=1e-12)  # each column sums to its sign
    assert list(np.diff(s.b.tocsc().indptr)) == [4, 4, 4, 4, 4, 1, 1, 1]  # bilinear; V8 on a cell centre
    rows = [u[(v.key, v.cavity)] for v in s.vias]
    assert all(abs(b[r, j]) == np.abs(b[:, j]).max() for j, r in enumerate(rows))  # node_of: the nearest cell
    assert np.array_equal(b[:, 0], b[:, 2])  # two ports on one (via, cavity): one spread
    expected = np.zeros((s.offsets[-1],) * 2)
    for cols, st in (([3, 4], s2), ([5, 6, 7], s3)):
        run = b[:, cols].sum(axis=1)
        expected += np.outer(run, run) / sum(st.plate_l)
    assert np.allclose(s.couplings.toarray(), expected, rtol=1e-12, atol=0)
    assert s.couplings.nnz == 8 * 8 + 3 * 3 and s.notes == []

    def field(k, x, y):  # V of cavity k, linear over the plate (x, y in m)
        return (k + 1) * (1.0 + 0.3 * x / MM - 0.7 * y / MM)

    v = np.zeros(s.offsets[-1])
    assert list(s.part_cavity) == [0, 1, 2]  # one part per cavity
    for g, idx, k in zip(s.grids, s.node_index, s.part_cavity):
        xc, yc = g.centers()
        jj, ii = np.nonzero(idx >= 0)
        v[idx[jj, ii]] = field(k, xc[ii], yc[jj])
    i = s.couplings @ v
    kvl = (field(0, 5.1 * MM, 6.3 * MM) - field(1, 5.1 * MM, 6.3 * MM)) / 5e-12  # V9: +1 in cavity 0, -1 in cavity 1
    into = [i[s.b[:, [j]].nonzero()[0]].sum() for j in (3, 4)]  # V9's cells: none of V8's
    assert into == pytest.approx([kvl, -kvl], rel=1e-9)


def _bilinear(x, y, h):  # {(i, j): w} of the 4 cell centres around (x, y) on a grid anchored at 0 (zero w left out)
    u, v = x / h - 0.5, y / h - 0.5
    i0, j0 = math.floor(u), math.floor(v)
    tx, ty = u - i0, v - j0
    return {(i0 + di, j0 + dj): wx * wy for di, wx in ((0, 1 - tx), (1, tx)) for dj, wy in ((0, 1 - ty), (1, ty))
            if wx * wy > 1e-9}


def _column(s, j, part=0):  # {(i, j): value} of column j of b, all on the cells of one part, on the cavity's lattice
    col = s.b.tocsc()[:, [j]]
    jj, ii = np.nonzero(s.node_index[part] >= 0)
    i0, j0 = s.part_ij0[part]
    cell = {int(s.node_index[part][a, c]): (int(c + i0), int(a + j0)) for a, c in zip(jj, ii)}
    return {cell[int(r)]: float(v) for r, v in zip(col.indices, col.data)}


def test_bilinear_via_incidence():
    """Each column of b spreads its via's sign over the 4 cell centres around the via's true position, standard
    bilinear weights: they sum to the sign, at most 4 nonzeros, and (in the interior) their centroid is the via. A
    via on a cell centre takes one cell, on a face between two centres two. node_of stays the nearest cell."""
    rng = np.random.default_rng(3)
    xy = rng.uniform(2, 18, size=(200, 2))
    vias = [node(f"V{k}", 0, x, y, sign=int(rng.choice([-1, 1]))) for k, (x, y) in enumerate(xy)]
    vias += [node("C", 0, 7.5, 9.5), node("F", 0, 7.0, 9.5, sign=-1)]  # a cell centre; the face between two
    h = 1 * MM
    s = build_system([cavity(box(0, 0, 20 * MM, 20 * MM))], [port(f"P{k}", v) for k, v in enumerate(vias)], [], h)
    b = s.b.tocsc()
    assert (np.diff(b.indptr) <= 4).all() and b.shape[1] == len(vias)
    assert b.sum(axis=0).A1 == pytest.approx([v.sign for v in vias], abs=1e-12)
    xc, yc = s.grids[0].centers()
    for j, v in enumerate(vias):
        col = _column(s, j)
        assert all(np.sign(w) == v.sign for w in col.values())
        assert col == pytest.approx({c: v.sign * w for c, w in _bilinear(*v.xy, h).items()}, abs=1e-12)
        centroid = sum(abs(w) * np.array([xc[i], yc[jj]]) for (i, jj), w in col.items())
        assert centroid == pytest.approx(v.xy, abs=1e-12)
        i, jj = math.floor(v.xy[0] / h), math.floor(v.xy[1] / h)
        assert s.node_of[(v.key, 0)] == s.node_index[0][jj, i]
    assert _column(s, len(vias) - 2) == {(7, 9): 1.0}
    assert _column(s, len(vias) - 1) == pytest.approx({(6, 9): -0.5, (7, 9): -0.5}, abs=1e-12)
    assert s.notes == []


def test_via_near_plane_edge_renormalised():
    """h = 1 mm on a 20 x 20 mm plane with a 3 x 3 mm split on grid lines (8..11 mm). A via 0.3 mm inside the left
    edge has two of its 4 cell centres off the grid: its weights are renormalised over the two that are unknowns. A
    via 0.3 mm from the split has two of its 4 in the split (no unknown): renormalised the same way. Both lie on
    copper: no note."""
    shape = box(0, 0, 20 * MM, 20 * MM).difference(box(8 * MM, 8 * MM, 11 * MM, 11 * MM))
    s = build_system([cavity(shape)], [port("C1", node("V0", 0, 0.3, 7.8)), port("C2", node("V1", 0, 7.7, 9.4))],
                     [], 1 * MM)
    assert (s.node_index[0][8:11, 8:11] < 0).all() and s.node_index[0][7, 0] >= 0
    # V0: x-weights 0.2 (column -1, off the grid) and 0.8 (column 0); y-weights 0.7 (row 7) and 0.3 (row 8)
    assert _column(s, 0) == pytest.approx({(0, 7): 0.7, (0, 8): 0.3}, abs=1e-12)
    # V1: x 0.8 (column 7), 0.2 (column 8: the split); y 0.1 (row 8), 0.9 (row 9) -> 0.08, 0.72 renormalised
    assert _column(s, 1) == pytest.approx({(7, 8): 0.1, (7, 9): 0.9}, abs=1e-12)
    assert s.b.sum(axis=0).A1 == pytest.approx([1, 1], abs=1e-12)
    assert s.node_of == {("V0", 0): s.node_index[0][7, 0], ("V1", 0): s.node_index[0][9, 7]} and s.notes == []


def _plate_l(r_antipad):  # a barrel through a 35 um plate in an antipad of radius r_antipad
    return MU0 * T_CU / (2 * math.pi) * math.log(r_antipad / R_BARREL)


def test_stitch_couplings_per_own_net_run():
    """GND In1 / VDD In2 / GND In3 / VDD In4 / GND B.Cu. A GND through via at (10, 10) mm is connected to In1, In3
    and B.Cu and passes VDD In2 and VDD In4 in 0.8 and 1.2 mm square antipads: one Stitch over the four cavities in
    two runs, In1 -> In3 (cavities In1/In2, In2/In3; In2's plate segment in series) and In3 -> B.Cu (In3/In4,
    In4/B.Cu; In4's). Each run adds u u^T / L of its own (u the sum of its nodes' columns of b: at (10, 10) mm, a cell
    corner, each node spreads over 4 cells), so the via ties GND In1 to In3 and In3 to B.Cu and never a VDD plate to
    the other (no term through In3's segment, where the via is tied to the plate). The plate potentials are probed
    level over each plate, and a cavity's current is the sum over its unknowns (the node's 4 cells)."""
    x, y, a2, a4 = 10 * MM, 10 * MM, 0.4 * MM, 0.6 * MM
    board = six_layer_gnd_vdd_gnd_vdd_gnd(stitch=[(x, y)])
    vdd = {layer: Zone("VDD", layer, fill_around(x - a, y - a, x + a, y + a)) for layer, a in (("In2.Cu", a2),
                                                                                             ("In4.Cu", a4))}
    board = replace(board, zones=[vdd.get(z.layer, z) if z.net == "VDD" else z for z in board.zones])
    cavs, _ = find_cavities(board, "VDD", "GND")
    assert [(c.upper, c.lower) for c in cavs] == [("In1.Cu", "In2.Cu"), ("In2.Cu", "In3.Cu"), ("In3.Cu", "In4.Cu"),
                                                  ("In4.Cu", "B.Cu")]
    ports, stitches, _ = find_ports(board, RailSpec("VDD", 1.0, "", []), cavs, [])
    assert ports == [] and [st.key for st in stitches] == ["V0"]
    st = stitches[0]
    assert [(n.cavity, n.sign) for n in st.nodes] == [(0, 1), (1, -1), (2, 1), (3, -1)]
    assert st.run == (0, 0, 1, 1)
    l2, l3, l4 = _plate_l(a2), _plate_l(R_BARREL + 0.2 * MM), _plate_l(a4)  # In3: connected, no antipad
    assert st.plate_l == pytest.approx((l2, l3, l4), rel=1e-6)

    s = build_system(cavs, [], stitches, 1 * MM)
    n = s.offsets[-1]
    assert [(v.key, v.cavity) for v in s.vias] == [("V0", k) for k in range(4)]
    b = s.b.toarray()
    expected = np.zeros((n, n))
    for cols, lr in (([0, 1], st.plate_l[0]), ([2, 3], st.plate_l[2])):
        run = b[:, cols].sum(axis=1)
        expected += np.outer(run, run) / lr
    assert np.allclose(s.couplings.toarray(), expected, rtol=1e-12, atol=0) and s.couplings.nnz == 2 * 8 * 8

    def currents(p1, p2, p3, p4, p5):  # plate potentials In1, In2, In3, In4, B.Cu -> current into each cavity
        v = np.array([p2 - p1, p2 - p3, p4 - p3, p4 - p5])[s.cavity_of]  # V = V(rail) - V(ref), level per cavity
        i = s.couplings @ v
        return np.array([i[s.cavity_of == k].sum() for k in range(4)])

    # GND plates level: no current (to rounding, 1e-12 of 1 V / L_In2), though VDD In2 != In4
    assert np.abs(currents(0.0, 1.0, 0.0, -2.0, 0.0)).max() < 1e-12 / l2
    d3 = 1e-3  # GND In3 raised: In1 -> In3 carries d3 / L_In2, In3 -> B.Cu d3 / L_In4
    assert currents(0.0, 1.0, d3, -2.0, 0.0) == pytest.approx([d3 / l2, -d3 / l2, -d3 / l4, d3 / l4], rel=1e-6)


def test_two_node_stitch_unchanged_and_one_node_runs_add_nothing():
    """GND In1 / VDD In2 / GND In3: a GND stitch In1 -> In3 is one run, u u^T / plate_l (u the sum of its two columns
    of b; the vias sit on cell corners, 4 cells per node: 64 nonzeros). A run left with one node (its other cavity
    not there, or its node left out) constrains no cavity voltage difference: a one-node term would put the run's L
    across that cavity, rail plate to reference plate, a short the via does not make. So a stitch whose two nodes lie
    in different runs (In2/In3 and In3/In4 of a via tied to In3) adds nothing; a run of two keeps its term over the
    plate segments between its nodes only."""
    x, y = 10 * MM, 10 * MM
    board = six_layer_gnd_vdd_gnd(stitch=[(x, y)])
    cavs, _ = find_cavities(board, "VDD", "GND")
    _, stitches, _ = find_ports(board, RailSpec("VDD", 1.0, "", []), cavs, [])
    st = stitches[0]
    assert len(stitches) == 1 and st.run == (0, 0)
    s = build_system(cavs, [], stitches, 1 * MM)
    run = s.b.toarray().sum(axis=1)  # its two columns
    assert np.allclose(s.couplings.toarray(), np.outer(run, run) / st.plate_l[0], rtol=1e-12, atol=0)
    assert s.couplings.nnz == 8 * 8

    sq = box(0, 0, 10 * MM, 10 * MM)
    four = [cavity(sq), cavity(sq, 1, "In2.Cu", "In3.Cu"), cavity(sq, 2, "In3.Cu", "In4.Cu"),
            cavity(sq, 3, "In4.Cu", "B.Cu")]
    split = Stitch("V1", (node("V1", 1, 5, 5, sign=-1, net="GND"), node("V1", 2, 5, 5, net="GND")), (6e-12,), (0, 1))
    assert build_system(four, [], [split], 1 * MM).couplings.nnz == 0
    three = Stitch("V2", (node("V2", 0, 5, 5, net="GND"), node("V2", 1, 5, 5, sign=-1, net="GND"),
                          node("V2", 2, 5, 5, net="GND")), (2e-12, 6e-12), (0, 0, 1))
    s = build_system(four, [], [three], 1 * MM)
    run = s.b.toarray()[:, :2].sum(axis=1)  # the columns of its first run's two nodes
    assert np.allclose(s.couplings.toarray(), np.outer(run, run) / 2e-12, rtol=1e-12, atol=0)
    assert s.couplings.nnz == 8 * 8
    with pytest.raises(ValueError, match="run"):
        build_system(four, [], [Stitch("V3", split.nodes, (6e-12,), (0,))], 1 * MM)


def test_run_columns_reproduce_couplings():
    """run_cols marks the columns of each run that adds a coupling term (two or more attached nodes) and run_l is its
    L, so couplings == U diag(1 / run_l) U^T with U = b run_cols (the ΔL = 0 form the direct solve reduces to). Four
    cavities, a port first (its column in no run), then: a stitch of two runs (0, 0, 1, 1), a stitch whose two nodes
    lie in different runs (no run), a three-node stitch whose run 0 keeps two nodes (one run), and a two-node stitch
    whose second node is left out (in a split: no run, its other column kept)."""
    sq = box(0, 0, 10 * MM, 10 * MM)
    holed = sq.difference(box(6.5 * MM, 6.5 * MM, 9.5 * MM, 9.5 * MM))  # 3 x 3 mm split around (8, 8) mm
    four = [cavity(sq), cavity(sq, 1, "In2.Cu", "In3.Cu"), cavity(sq, 2, "In3.Cu", "In4.Cu"),
            cavity(holed, 3, "In4.Cu", "B.Cu")]
    gnd = {"net": "GND"}
    two_runs = Stitch("V1", (node("V1", 0, 2.3, 2.6, **gnd), node("V1", 1, 2.3, 2.6, sign=-1, **gnd),
                             node("V1", 2, 2.3, 2.6, **gnd), node("V1", 3, 2.3, 2.6, sign=-1, **gnd)),
                      (2e-12, 3e-12, 5e-12), (0, 0, 1, 1))
    split = Stitch("V2", (node("V2", 1, 5.2, 5.4, sign=-1, **gnd), node("V2", 2, 5.2, 5.4, **gnd)), (6e-12,), (0, 1))
    three = Stitch("V3", (node("V3", 0, 7.1, 2.2, **gnd), node("V3", 1, 7.1, 2.2, sign=-1, **gnd),
                          node("V3", 2, 7.1, 2.2, **gnd)), (2e-12, 7e-12), (0, 0, 1))
    dropped = Stitch("V4", (node("V4", 2, 8, 8, **gnd), node("V4", 3, 8, 8, sign=-1, **gnd)), (4e-12,))
    s = build_system(four, [port("C1", node("V0", 0, 4.4, 6.6))], [two_runs, split, three, dropped], 1 * MM)
    assert [(v.key, v.cavity) for v in s.vias] == [("V0", 0), *(("V1", k) for k in range(4)), ("V2", 1), ("V2", 2),
                                                   ("V3", 0), ("V3", 1), ("V3", 2), ("V4", 2)]
    assert s.run_cols.shape == (11, 3) and set(s.run_cols.data) == {1.0}
    assert [sorted(s.run_cols[:, [k]].nonzero()[0]) for k in range(3)] == [[1, 2], [3, 4], [7, 8]]
    assert s.run_l == pytest.approx([2e-12, 5e-12, 2e-12], rel=1e-15)
    u = s.b @ s.run_cols
    assert np.allclose(s.couplings.toarray(), (u @ sp.diags(1 / s.run_l) @ u.T).toarray(), rtol=1e-12, atol=0)
    assert np.array_equal(s.couplings.toarray() != 0, (u @ u.T).toarray() != 0)

    bare = build_system(four[:1], [port("C1", node("V0", 0, 4.4, 6.6))], [], 1 * MM)  # no stitch: R = 0
    assert bare.run_cols.shape == (1, 0) and bare.run_l.shape == (0,)


def test_via_outside_overlap_attached_at_nearest_copper_or_dropped():
    """h = 1 mm. A port via in a notch at the plate edge (its cell has no copper; copper 1.04 mm away) is attached
    at the nearest copper cell, noted. A stitch via in the middle of a 3 x 3 mm split (no copper within 1.5 h) is
    left out in both cavities, noted, with its coupling."""
    shape = (box(0, 0, 20 * MM, 20 * MM).difference(box(18.5 * MM, 8.5 * MM, 20 * MM, 11.5 * MM))
             .difference(box(8.5 * MM, 13.5 * MM, 11.5 * MM, 16.5 * MM)))
    st = Stitch("V7", (node("V7", 0, 10, 15, net="GND"), node("V7", 1, 10, 15, sign=-1, net="GND")), (5e-12,))
    s = build_system([cavity(shape), cavity(shape, 1, "In2.Cu", "In3.Cu")], [port("C1", node("V0", 0, 19.5, 10.2))],
                     [st], 1 * MM)
    assert s.grids[0].coverage[10, 19] == 0 and s.node_index[0][10, 18] >= 0
    assert s.node_of == {("V0", 0): s.node_index[0][10, 18]}  # cell centre (18.5, 10.5) mm
    assert [(v.key, v.cavity) for v in s.vias] == [("V0", 0)] and list(s.port_of) == [0]
    assert s.b.shape == (s.offsets[-1], 1) and s.couplings.nnz == 0
    # none of the 4 cell centres around it has an unknown: the single snapped cell
    assert s.b.nnz == 1 and s.b[s.node_index[0][10, 18], 0] == 1.0
    assert "via V0 lies outside the In1.Cu/In2.Cu plane overlap: attached at the nearest copper" in s.notes
    dropped = [n for n in s.notes if "V7" in n]
    assert len(dropped) == 2 and all("not attached" in n for n in dropped)
    assert any("In2.Cu/In3.Cu" in n for n in dropped)
    assert all(n.severity == UNVALIDATED for n in s.notes) and len(s.notes) == 3


def _decap(ref, x, y):  # 0402-like on F.Cu: VDD pad left, GND pad right, 1 mm apart, a via in each pad
    return {"ref": ref, "kind": "decap", "at": (x * MM, y * MM), "pkg": "Capacitor_SMD:C_0402_1005Metric",
            "value": "100n", "pins": [(-0.5 * MM, 0.0, "VDD", True), (0.5 * MM, 0.0, "GND", True)]}


def test_port_plate_l_from_the_near_plate_antipad():
    """plane_pair_board (GND In1, VDD In2): C1's VDD via at (19.5, 20) mm passes GND In1 (its near plate) in a 0.8 mm
    square antipad, then enters the cavity. Its port_plate_l is mu0 t / (2 pi) ln(0.4 mm / r) and, the via in the pad
    of a two-pad part, the via-in-pad term (Task 20d item 3, empirical, ports.py): [L'(0.5 mm, 0.335 mm) - L'(0.5 mm,
    0.1 mm)] * (0.125 mm + 0.19 * (0.4 - 0.2) mm), the pad 0.5 mm across the body, the via's pad 0.2 mm; the antipad
    is a hole of the cavity, filled back (the via is attached)."""
    x, y, a = 19.5 * MM, 20 * MM, 0.4 * MM
    board = plane_pair_board(a=0.05, b=0.04, d=D, parts=[_decap("C1", 20, 20)])
    gnd = Zone("GND", "In1.Cu", fill_around(x - a, y - a, x + a, y + a))
    board = replace(board, zones=[gnd if z.net == "GND" else z for z in board.zones])
    cavs, _ = find_cavities(board, "VDD", "GND", fringing=False)  # the copper as drawn: the filled-back area exact
    assert cavs[0].area == pytest.approx(0.05 * 0.04 - (2 * a) ** 2, rel=1e-9)
    ports, stitches, _ = find_ports(board, RailSpec("VDD", 1.0, "", []), cavs, ["C1"])
    assert [(n.key, n.xy) for n in ports[0].nodes] == [("V0", pytest.approx((x, y)))] and stitches == []
    s = build_system(cavs, ports, stitches, 1 * MM)
    strip = (microstrip_l_per_m(0.5 * MM, 0.335 * MM) - microstrip_l_per_m(0.5 * MM, 0.1 * MM)) * \
        (0.125 * MM + 0.19 * (a - 0.2 * MM))
    assert s.port_plate_l == pytest.approx([MU0 * T_CU / (2 * math.pi) * math.log(a / R_BARREL) + strip], rel=1e-9)
    assert cavity_area(s, 0) == pytest.approx(0.05 * 0.04, rel=1e-9)  # the antipad is filled back


def test_fringing_grows_free_edges_and_keeps_drilled_holes():
    """Task 20d (fringing): the mesh grows the outline by edge_m and shrinks a cut-out (no drill in it) by edge_m, but a
    hole a via passes through (a clearance of a via the cavity does not attach: here a SIG via) is not a free edge and
    keeps its outline (Cavity.drilled_holes)."""
    cut = [(10 * MM, 10 * MM), (14 * MM, 10 * MM), (14 * MM, 12 * MM), (10 * MM, 12 * MM)]
    clear = [(30 * MM, 20 * MM), (31 * MM, 20 * MM), (31 * MM, 21 * MM), (30 * MM, 21 * MM)]
    board = plane_pair_board(a=0.05, b=0.04, d=D, holes=[cut, clear])
    sig = Via("SIG", (30.5 * MM, 20.5 * MM), 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu"))
    board = replace(board, vias=[*board.vias, sig], nets=[*board.nets, "SIG"])
    cav = find_cavities(board, "VDD", "GND")[0][0]
    dl = cav.edge_m
    assert dl > 0
    (grown_poly,), notes = mesh._meshed([cav], [cav.poly])
    grown = grown_poly.geoms[0]
    assert notes == []
    holes = sorted((Polygon(r) for r in grown.interiors), key=lambda h: h.bounds[0])
    assert holes[0].area == pytest.approx((4 * MM - 2 * dl) * (2 * MM - 2 * dl), rel=1e-9)  # the cut-out shrinks
    assert holes[1].area == pytest.approx(1 * MM * 1 * MM, rel=1e-9)  # the via's clearance is kept
    assert grown.exterior.bounds == pytest.approx((-dl, -dl, 0.05 + dl, 0.04 + dl), abs=1e-12)


def test_fringing_part_left_as_drawn_is_noted(monkeypatch):
    """Review M3 (Task 20d): a part whose grown outline is not one polygon (here four cut-outs whose shrunk bars still
    close a frame round an island of copper) is meshed as drawn, and the run says so: a CAUTION note per cavity from
    _meshed, which build_system passes on in its notes."""
    bars = [box(5 * MM, 14 * MM, 15 * MM, 15 * MM), box(5 * MM, 5 * MM, 15 * MM, 6 * MM),
            box(5 * MM, 5 * MM, 6 * MM, 15 * MM), box(14 * MM, 5 * MM, 15 * MM, 15 * MM)]
    part = Polygon(box(0, 0, 20 * MM, 20 * MM).exterior, [b.exterior for b in bars])  # holes overlap: degenerate
    cav = replace(cavity(part), edge_m=0.05 * MM)
    (grown,), notes = mesh._meshed([cav], [cav.poly])
    assert grown.geoms[0].equals_exact(part, 0)  # as drawn
    assert len(notes) == 1 and notes[0].severity == CAUTION and "In1.Cu/In2.Cu" in notes[0] and "as drawn" in notes[0]
    # build_system reports it: any part _grown leaves as drawn is in the system's notes
    plain = replace(cavity(box(0, 0, 20 * MM, 20 * MM)), edge_m=0.05 * MM)
    monkeypatch.setattr(mesh, "_grown", lambda p, dl, drilled=frozenset(): (p, True))
    s = build_system([plain], [port("P", node("V", 0, 10, 10))], [], 1 * MM)
    assert any(n.severity == CAUTION and "as drawn" in n for n in s.notes)


def test_ten_thousand_stitching_vias_sparse():  # 100 x 80 mm, 10 000 stitches: nnz <= 64 * 10_000, build < 5 s
    """GND In1 / VDD In2 / GND In3: 10 000 GND stitches (125 x 80 at 0.8 x 1 mm pitch) through 0.6 mm square
    antipads in the VDD plate, holes of both cavities, all filled back; h = 0.5 mm. A two-node run couples the 4 + 4
    cells of its nodes' bilinear spreads: at most 64 nonzeros."""
    xs, ys = np.meshgrid((np.arange(125) + 0.5) * 0.8 * MM, (np.arange(80) + 0.5) * MM)
    pts = np.c_[xs.ravel(), ys.ravel()]
    a = 0.3 * MM
    shape = Polygon([(0, 0), (100 * MM, 0), (100 * MM, 80 * MM), (0, 80 * MM)],
                    [[(x - a, y - a), (x + a, y - a), (x + a, y + a), (x - a, y + a)] for x, y in pts])
    cavs = [cavity(shape), cavity(shape, 1, "In2.Cu", "In3.Cu")]
    stitches = [Stitch(f"V{k}", (ViaNode(f"V{k}", "GND", 0, (x, y), R_BARREL, 1),
                                 ViaNode(f"V{k}", "GND", 1, (x, y), R_BARREL, -1)), (5e-12,))
                for k, (x, y) in enumerate(pts)]
    t0 = time.perf_counter()
    s = build_system(cavs, [], stitches, 0.5 * MM)
    elapsed = time.perf_counter() - t0
    assert s.couplings.nnz <= 64 * 10_000
    assert elapsed < 5.0
    assert len(s.vias) == 20_000 and s.b.nnz <= 4 * 20_000 and s.notes == []
    assert cavity_area(s, 0) == pytest.approx(100 * MM * 80 * MM, rel=1e-9)  # every antipad filled back
    c = s.couplings
    assert abs(c - c.T).max() == 0
    x = np.random.default_rng(0).standard_normal(c.shape[0])
    assert x @ (c @ x) >= 0


# ---- path islands (Task 4) -------------------------------------------------------------------------------------------

def _island(key, ports, entries, plate_l=None):  # a PathIsland whose R and L do not matter here (diagonal)
    t = len(ports) + len(entries) - 1
    return PathIsland(key, entries[0].net, tuple(ports), tuple(entries), tuple(plate_l or (0.0,) * len(entries)),
                      1e-3 * np.eye(t), 1e-9 * np.eye(t), T_CU, (1e-3,) * len(ports), (1e-9,) * len(ports),
                      (1.0,) * len(ports), ())


def _path_port(name):  # a port with no node: its pads reach the planes through a path island
    return Port(name, "decap", name, (0.0, 0.0), "F.Cu", (), (), (), "path")


def test_island_entries_are_port_columns():
    """build_system(..., islands): each island's entries are columns after the ports' and before the stitches',
    port_of len(ports) + its island's index (>= 0: every consumer of the port columns counts them), port_plate_l its
    PathIsland.plate_l, in node_of, and placed and spread as any node; port_columns maps them. A bridge (ports ())
    is an island like any. An entry on a via that is also a stitch's node in that cavity shares its node: one unknown
    and one spread, two columns, the port column the one port_columns gives. An entry's antipad is filled back, as an
    attached via's (paths._Pieces assumes so)."""
    sq = box(0, 0, 10 * MM, 10 * MM)
    holed = sq.difference(box(7.2 * MM, 7.2 * MM, 7.8 * MM, 7.8 * MM))  # V3's antipad in cavity 0
    cavs = [cavity(holed), cavity(sq, 1, "In2.Cu", "In3.Cu")]
    c1 = port("C1", node("V0", 0, 2.2, 2.2), plate_l=[3e-12])
    isl = _island("IVDD.0", ["C2"], [node("EIVDD.0.0", 0, 5.3, 5.6), node("V3", 0, 7.5, 7.5)], plate_l=[0.0, 2e-12])
    bridge = _island("BVDD.0", [], [node("EBVDD.0.0", 1, 1.5, 8.5), node("EBVDD.0.1", 1, 8.5, 1.5)])
    st = Stitch("V3", (node("V3", 0, 7.5, 7.5), node("V3", 1, 7.5, 7.5, sign=-1)), (5e-12,))
    s = build_system(cavs, [c1, _path_port("C2")], [st], 1 * MM, islands=[isl, bridge])
    assert [(v.key, v.cavity) for v in s.vias] == [("V0", 0), ("EIVDD.0.0", 0), ("V3", 0), ("EBVDD.0.0", 1),
                                                   ("EBVDD.0.1", 1), ("V3", 0), ("V3", 1)]
    assert list(s.port_of) == [0, 2, 2, 3, 3, -1, -1]
    assert list(s.port_plate_l) == [3e-12, 0.0, 2e-12, 0.0, 0.0, 0.0, 0.0]
    assert {("EIVDD.0.0", 0), ("V3", 0), ("EBVDD.0.0", 1), ("EBVDD.0.1", 1), ("V3", 1)} <= set(s.node_of)
    assert port_columns(s) == {("V0", 0): 0, ("EIVDD.0.0", 0): 1, ("V3", 0): 2, ("EBVDD.0.0", 1): 3,
                               ("EBVDD.0.1", 1): 4}
    b = s.b.toarray()
    assert b.sum(axis=0) == pytest.approx([1, 1, 1, 1, 1, 1, -1], abs=1e-12)
    assert np.array_equal(b[:, 2], b[:, 5])  # the entry and the stitch on V3 in cavity 0: one node
    assert _column(s, 1) == pytest.approx(_bilinear(5.3 * MM, 5.6 * MM, 1 * MM), abs=1e-12)
    assert s.run_cols.toarray()[:, 0].tolist() == [0, 0, 0, 0, 0, 1, 1]  # the stitch run: its own columns
    assert cavity_area(s, 0) == pytest.approx(100 * MM ** 2, rel=1e-9) and s.notes == []
    with pytest.raises(ValueError, match="IVDD.0"):
        build_system(cavs, [c1], [st], 1 * MM, islands=[replace(isl, plate_l=(0.0,))])


def test_nearest_part_tie_goes_to_the_largest_part():
    """Ruling R3b.3: node placement's nearest part, where two parts' distances agree within 1 um, is the larger (a
    tie no longer goes to the first part: Kria's C39 sat on a 0.0063 mm2 sliver by 0.3 nm). A 0.3 mm strip 0.2 mm
    right of a 10 x 10 mm plate, the strip first: a node 0.8 um nearer the strip ties and takes the plate, one 1.2
    um nearer takes the strip, one inside the strip takes it. build_system places the first in the plate's part (its
    own cell has no copper of it: attached at the plate's nearest cell, noted) and the second in the strip's. Between
    parts of one area (to AREA_TIE_M2: Kria's mirrored antipad slivers differ by rounding) the nearer wins, then the
    first."""
    plate = box(0, 0, 10 * MM, 10 * MM)
    strip = box(10.2 * MM, 0, 10.5 * MM, 10 * MM)
    x_mid = 10.1 * MM
    xy = np.array([[x_mid + 0.4e-6, 5 * MM], [x_mid + 0.6e-6, 6 * MM], [x_mid - 0.6e-6, 4 * MM],
                   [10.2 * MM + 0.1e-6, 3 * MM]])
    assert list(mesh._nearest_part([strip, plate], xy)) == [1, 0, 1, 0]
    assert list(mesh._nearest_part([plate, strip], xy)) == [0, 1, 0, 1]
    exact = np.array([[x_mid, 5 * MM]])  # an exact tie: the larger part, whichever comes first
    assert mesh._nearest_part([strip, plate], exact)[0] == 1 and mesh._nearest_part([plate, strip], exact)[0] == 0
    # congruent slivers (equal areas but for rounding, as Kria's mirrored antipad slivers): the nearer, then the first
    left = box(20 * MM, 0, 20.04 * MM, 0.07 * MM)
    right = affinity.translate(left, 0.65 * MM)
    near_right = np.array([[20.345 * MM + 0.3e-6, 0.035 * MM], [20.345 * MM - 0.3e-6, 0.035 * MM]])
    assert list(mesh._nearest_part([left, right], near_right)) == [1, 0]
    assert list(mesh._nearest_part([right, left], near_right)) == [0, 1]
    assert mesh._nearest_part([left, right], np.array([[20.345 * MM, 0.035 * MM]]))[0] == 0  # exact: the first
    vias = [node("V0", 0, *(xy[0] / MM)), node("V1", 0, *(xy[1] / MM))]
    s = build_system([cavity(MultiPolygon([strip, plate]))], [port(f"P{k}", v) for k, v in enumerate(vias)], [],
                     1 * MM)
    assert len(s.grids) == 2 and s.grids[1].coverage.sum() > s.grids[0].coverage.sum()  # part 1: the plate
    assert s.part_of[s.node_of[("V0", 0)]] == 1 and s.part_of[s.node_of[("V1", 0)]] == 0
    attached = "via V0 lies outside the In1.Cu/In2.Cu plane overlap: attached at the nearest copper"
    assert [n for n in s.notes if "V0" in n] == [attached]
    assert not any("V1" in n for n in s.notes)


def test_entry_on_a_dropped_piece_attaches_to_the_nearest_kept_part():
    """Ruling R3b.4: an island entry whose own piece (the part of its cavity's polygon that holds it, by
    mesh._nearest_part over every part, as paths._Pieces places it) is a sliver the mesh drops at its h (no cell at
    MIN_COVERAGE, no face copper: a 0.5 um x 0.5 mm sliver at h = 1 mm) attaches to the nearest kept part by the same
    rule, and an INFO note says so, naming the island and the entry's position. A port's node on that sliver is
    placed the same way, without it."""
    plate = box(0, 0, 10 * MM, 10 * MM)
    sliver = box(10.2 * MM, 5 * MM, 10.2005 * MM, 5.5 * MM)
    isl = _island("IVDD.0", ["C2"], [node("EIVDD.0.0", 0, 10.20025, 5.25)])
    s = build_system([cavity(MultiPolygon([plate, sliver]))], [port("C1", node("V5", 0, 10.20025, 5.4)),
                                                              _path_port("C2")], [], 1 * MM, islands=[isl])
    assert len(s.grids) == 1  # the sliver has no unknown: dropped
    assert {("EIVDD.0.0", 0), ("V5", 0)} <= set(s.node_of)
    info = [n for n in s.notes if n.severity == INFO]
    assert info == [("path island IVDD.0: entry at (10.2, 5.25) mm attaches to the nearest kept plate part (its own "
                     "piece is below the mesh's resolution)")]
    # the INFO is the entry's note (it lies in the overlap, on a piece too thin to mesh); the port's node keeps its own
    assert not any("EIVDD.0.0" in n for n in s.notes) and any("via V5" in n and n.severity == UNVALIDATED
                                                             for n in s.notes)
