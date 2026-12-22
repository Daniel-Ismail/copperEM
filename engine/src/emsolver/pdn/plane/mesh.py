"""Cut-cell mesh of the plane cavities and the sparse assembly of the coupled system (spec §4.1, §5.1, §5.2).

Mesh. Each cavity's polygon (Cavity.poly) first has its attached vias' antipads filled back (§4.1): every interior
ring of the polygon that contains the centre of a via node attached to that cavity (a port's, a path island's entry or
a stitch's) and encloses less than ANTIPAD_MAX_AREA is filled. The polygon is the overlap of the two plates' fills, so
that ring is the hole around the via in either plate (or in both, merged): the via then couples at its barrel radius
(§5.3). Larger
holes (plane splits, slots) and holes with no attached via in them (other nets' vias) stay. The filled polygon is then
grown by the cavity's fringing extension Cavity.edge_m (cavities.py; 0 for a cavity as drawn): each part's outer
outline out by it, each remaining hole with no drill through it in by it (a via clearance, Cavity.drilled_holes, is
not a free edge), a hole the shrink would close or split left as it is (_grown; a part whose grown copper would not
be one polygon is meshed as drawn, with a CAUTION note the run reports), each part on its own (islands closer than
2 edge_m are not merged: no face links two parts). Each part, grown, (an island) is then rasterised on its
own by dc.grid.rasterize (coverage per cell, copper length per cell face) on one square lattice of pitch h shared by
all cavities (anchored at their common lower-left corner, so a via lies in the same lattice cell of every cavity and
part). A cavity's lattice is the window of it over the cavity's
bounds (lower-left corner x0, y0; nx x ny cells); a part's grid (grids[p]) covers only the window of its cavity's
lattice that the part's bounds reach: from the lattice's cell part_ij0[p] = (i0, j0), so its x0 is the cavity's
x0 + i0 h (y0 likewise), its nx x ny cells the part's, and the lattice's cell (i, j) is its cell (i - i0, j - j0).
Memory then scales with the cavity's cells (each island's window is about its own size), not with parts x cells: a
BGA field's merged antipads leave hundreds of islands in one cavity. A cell that holds copper of two parts (a split
narrower than a cell) has an unknown in each, and no face links two parts, so islands stay apart at any h. A part
that gets no unknown (a sliver) is left out. part_polys[p] is part p's polygon (its island, antipads filled back, not
grown): which part's copper holds a point, where a cell holds two (a plane map), and which part a via is placed in.

Unknowns. One per cell of a part with coverage >= MIN_COVERAGE or copper on one of its faces (>= MIN_FACE of h), as the
DC network (dc.network). Part p's unknowns are part_offsets[p]:part_offsets[p + 1], row-major over its grid (grids[p],
its window); node_index[p] maps the window's cells to them (-1: no unknown; shape (ny, nx) of grids[p]) and
part_cavity[p] is its cavity. Anything that needs a part's cells on the cavity's lattice (nearfield.py's cell offsets, a
plane map) adds part_ij0[p] to the window's (i, j). The parts of a cavity are consecutive (cavity order, then the order
of its filled polygon's parts), so cavity k's unknowns are offsets[k]:offsets[k + 1]. part_of and cavity_of give each
unknown's part and cavity (Cavity.index, which is its position in `cavities`). With V the cavity voltage
V(rail plate) - V(reference plate) per unknown and i the via node currents (columns of b), the system at angular
frequency w is

    [ diag(eps0 eps_r,k (1 - j tan_d,k) * j w * c_geom) + k_geom / Z'_k(w) + couplings / (j w) ] V = b i,

the material factors per cavity (cavity_of) applied by the caller, and the via node voltages are b^T V.
- c_geom: coverage h^2 / d_k per unknown (its share of the plate pair's capacitance over eps0 eps_r).
- k_geom: for each pair of neighbouring unknowns of one part, w_ab = copper length of their shared face / h (the
  part's LayerGrid.fx, fy: cut-cell finite volumes, exact for a strip at any angle), assembled as the Laplacian
  sum w_ab (e_a - e_b)(e_a - e_b)^T; no link between parts (nor cavities). Its null space is the constant per
  connected set of unknowns: one per part, or more where the rasterisation breaks a part (a neck under MIN_FACE).
- b (N x V): column j is vias[j]'s current, vias[j].sign (ViaNode.sign: physical) spread bilinearly over the
  unknowns of the 4 cell centres around the via's true centre that k_geom connects to the via's own cell (Node
  placement): up to 4 nonzeros per column, all in the via's part, of the sign of vias[j] and summing to it.
- couplings: a stitch carries one current I_k per run k (Stitch.run: the via between consecutive plates of its own
  net that it is connected to), through that run's nodes in series: u_k^T V = -j w L_k I_k, u_k = sum of b_j over
  the columns j of run k's nodes (each node's sign spread bilinearly, the same sources as b: the run reads its nodes'
  voltages b_j^T V as a port does, and I_k enters at node j as b_j I_k), L_k the sum of Stitch.plate_l between
  consecutive nodes of run k. Each run adds u_k u_k^T / L_k (positive semidefinite, rank 1; up to 4 unknowns per
  node, so at most 64 nonzeros for a two-node run: thousands of stitches stay sparse). It ties the via's own-net
  plates at the via, never two plates of the other net. plate_l entries between two runs (the connected plate's
  segment) are in no L_k. A run with fewer than two attached nodes (one cavity there, or a node left out below)
  relates no two cavity voltages and adds nothing: a one-node term would put L_k across that cavity, rail plate to
  reference plate, a connection the via does not make. Stitch.run () is one run (a stitch tied to two plates:
  u u^T / sum(plate_l)).
- run_cols, run_l: the same runs (those with two or more attached nodes) as currents of their own, for a solve that
  keeps I_k as an unknown (direct.py: the near-field correction reaches stitch columns only that way). Column k of
  run_cols (V x R, 0/1) marks the columns of run k's attached nodes, run_l[k] is its L_k; so U = b run_cols has the
  u_k as columns and couplings = U diag(1 / run_l) U^T.
- vias: every attached via node, the ports' first (port order, Port.nodes order), then the path islands' entries
  (island order, PathIsland.entries order: paths.find_islands' port islands, then find_bridges' bridges), then the
  stitches'; port_of[j] is the index in `ports` of column j's port, len(ports) + i for an entry of island i (a port
  column: >= 0, so every consumer of the port columns, port_columns, direct.py, modal.py, counts it), -1 for a stitch
  node. port_plate_l[j] is Port.plate_l of a port node (its barrel through the near plate, in series with its
  branch), PathIsland.plate_l of an entry, 0 for a stitch node. An entry on a via that is also a port's or a
  stitch's node in that cavity shares its node (below), with a column of its own. A pad node (ports.py rule A: a
  port's pad lying on the cavity's rail plate, ViaNode.pad, plate_l 0) is a column as a via node is, at the pad's
  centre: placed and spread the same way, and a hole of the plate around that centre (a thermal relief's knockout)
  filled back as an antipad is.
- node_of: (via key, cavity index) -> the unknown of the via's cell in its part (Node placement), for anything that
  needs one unknown per node; b (and the couplings) spread the node over up to 4. (key, cavity) names one node
  (ports.py), shared by every column on it (two ports listing one via node share its unknown and its spread, each
  with its own column).

Node placement. A via node is placed in the part of its cavity that contains its centre, else (a via in a split, or
outside the overlap) in the nearest part (distance to the part's polygon); parts whose distances agree within
NEAREST_TIE_M (1 um) are a tie, won by the largest part (ruling R3b.3: a sliver a few nm nearer than the plate beside
it, or holding the point by a hair, does not take it); of parts of one area (compared on the AREA_TIE_M2 grid: mirrored
antipad slivers differ by rounding) the nearest wins, then the first. The parts are the kept ones (a
part with no unknown is left out). An island entry whose own piece (the part of the cavity's filled polygon that the
same rule gives over every part, as paths._Pieces places it) was left out (a sliver below the mesh's resolution) is
placed by that rule in the nearest kept part, with an INFO note "path island <key>: entry at (x, y) mm attaches to the
nearest kept plate part (its own piece is below the mesh's resolution)" (ruling R3b.4), in place of the UNVALIDATED
note below (it lies in the overlap; a port's or a stitch's node there keeps that note); everything below is on the
part's grid: the via's cell, its offset in it and the cell centres are found on the cavity's lattice, then taken
into the part's window (part_ij0); a cell outside the window is one with no unknown of the part. node_of: the cell
containing the via's centre. Where that cell has no unknown (no copper of the part after the antipad fill-back: a via in
a notch at the plate edge, or in a split), it maps to the nearest cell with one whose centre is within SNAP_CELLS * h of
the via, with an UNVALIDATED note; with none that near it is left out (no column, no node_of entry, its stitch run
coupled over the run's other nodes), with an UNVALIDATED note naming it. b: an attached node's current is spread over
the 4 cell centres around its true centre with the standard bilinear weights ((1 - tx)(1 - ty), tx (1 - ty),
(1 - tx) ty, tx ty; tx, ty its offset from the lower-left of those centres, in cells), so the lattice sees the via at
its true position, not at a cell centre: the weights' centroid is the via, and away from it the lattice field matches a
source there to O(h^2 / s^2) (nearfield.py corrects the near field). Only cells connected to the via's own cell c0 (the
one containing its centre) take current: c0; each of the two face neighbours of c0 among the 4 where k_geom links it to
c0; the diagonal one where k_geom links it to a kept face neighbour. A cell off the grid, with no copper of the part, or
across a face with no copper (a split or slot over that face, even one inside the via's island) takes none, and the kept
weights are renormalised to sum to 1. Weights below W_MIN are dropped (a via on a cell centre or face takes 1 or 2
cells). Where c0 is no unknown (the node was moved), the column is the single cell node_of (weight 1). A slot narrower
than a cell that lies inside one cell (no face under it) is not seen at all: that cell's single unknown bridges it (an
accuracy matter, not a topology one, left to the h / h2 convergence check).

auto_h (§5.2): the smallest of lambda / 20 in the dielectric at the top frequency (the cavity of highest eps_r), the
narrowest neck / 3 and H_MAX (1 mm: a plain plane at 1 GHz would otherwise get ~7 mm cells), then floored at 5 x the
largest radius of the port and stitch vias and the path islands' via entries (ruling R4.10: a real barrel) up to
H_FLOOR_R_MAX (0.5 mm) and at H_MIN (0.1 mm); larger plated holes (mounting holes) do not set the floor, nor do pad
nodes (ruling R2.2: a pad's equivalent radius is a port's size, not a via's; its negative near-field self term is its
physics, nearfield.py: a 0.6 x 0.8 mm 0R link pad, r = 0.31 mm, would take Kria's floor from 0.75 mm to 1.56 mm) or
plate-edge entries (a contact strip, ViaNode.edge). The floor applies after the cap, so it may exceed H_MAX. The parts'
areas are build_system's, every attached node's antipad (the islands' entries too) filled back. The neck proxy is
2 A / P per part (A its area, P its perimeter: the width of a long strip, half the side of a square), with holes below
ANTIPAD_MAX_AREA left out of both (antipads are not necks; thousands of them would otherwise set the cell size); the
smallest over the parts of all cavities, the parts as the mesh makes them (attached vias' antipads filled back, so
copper left inside one is no part of its own). Only parts of at least NECK_MIN_AREA (1 mm^2) that build_system would
mesh count: a smaller island carries negligible capacitance (its neck is left under-resolved), and a part with no
unknown at the h its neck would give (after the floor) is dropped there (a sliver), so it is passed over for the next
narrowest. Without these a 2 um sliver beside a plane would set the floor, or with no via up to H_FLOOR_R_MAX a cell of
under 1 um.

Units: m, m^2, H.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
import scipy.sparse as sp
import shapely
from shapely.geometry import MultiPolygon, Polygon

from ...constants import C0
from ...dc.grid import LayerGrid, grid_shape, rasterize
from ...dc.network import MIN_COVERAGE, MIN_FACE
from ...notes import CAUTION, INFO, UNVALIDATED, Note
from .cavities import Cavity, _polygons, hole_key
from .ports import Port, Stitch, ViaNode, is_pad_node

if TYPE_CHECKING:  # paths.py imports this module (its placement helpers): no import at run time
    from .paths import PathIsland

SUB = 16  # scanlines per cell row: partial-row coverage quantised to 1/16 (planes have no thin features)
ANTIPAD_MAX_AREA = 4e-6  # m^2: a hole around an attached via below this is its antipad (filled back); above, a split
SNAP_CELLS = 1.5  # a via over no copper attaches to the nearest copper cell centre within this many cells
W_MIN = 1e-9  # bilinear weights below this are dropped (rounding: a via on a cell centre takes one cell, not 4)
H_FLOOR_RADII = 5.0  # h >= this x the largest via radius up to H_FLOOR_R_MAX (near-field self terms >= 0, §5.2)
H_FLOOR_R_MAX = 0.5e-3  # m: vias up to this radius set the floor; larger plated holes (mounting holes) do not
H_MAX = 1e-3  # m: the largest auto_h cell (before the floor)
H_MIN = 0.1e-3  # m: the smallest auto_h cell, whatever the necks and the floor
NECK_MIN_AREA = 1e-6  # m^2: parts (islands) smaller than this do not set auto_h's neck (negligible capacitance)
NEAREST_TIE_M = 1e-6  # m: parts whose distances to a point agree within this are a tie, won by the largest (R3b.3)
AREA_TIE_M2 = 1e-15  # m^2: areas are compared on this grid (congruent parts' areas differ by rounding, ~1e-24 m^2)
CELLS_PER_WAVELENGTH = 20
CELLS_PER_NECK = 3

_X_LINKS = ((slice(None), slice(None, -1)), (slice(None), slice(1, None)))  # (j, i) - (j, i + 1)
_Y_LINKS = ((slice(None, -1), slice(None)), (slice(1, None), slice(None)))  # (j, i) - (j + 1, i)


@dataclass
class PlaneSystem:
    h: float
    cavities: list[Cavity]
    grids: list[LayerGrid]  # one per part (island; antipads filled back): its window of its cavity's lattice
    node_index: list[np.ndarray]  # per part, over its window (grids[p].ny, grids[p].nx): unknown of each cell, -1: none
    part_polys: list[Polygon]  # per part: its island's copper (antipads filled back; rasterised grown by edge_m)
    part_ij0: np.ndarray  # (n_parts, 2) window's first lattice cell (i0, j0): lattice (i, j) is window (i - i0, j - j0)
    part_cavity: np.ndarray  # (n_parts,) Cavity.index of each part; the parts of a cavity are consecutive
    part_offsets: np.ndarray  # (n_parts + 1,) first unknown of each part
    offsets: np.ndarray  # (n_cav + 1,) first unknown of each cavity (its parts' unknowns, contiguous)
    part_of: np.ndarray  # (N,) part of each unknown
    cavity_of: np.ndarray  # (N,) Cavity.index (= position in cavities) of each unknown
    c_geom: np.ndarray  # (N,) coverage h^2 / d (multiply by eps0 eps_r (1 - j tan_d) of its cavity)
    k_geom: sp.csr_matrix  # (N, N) Laplacian of face_len / h links per part (divide by Z' of its cavity)
    couplings: sp.csr_matrix  # (N, N) sum over stitch runs of u u^T / L_run, u its columns of b summed (x 1 / (j w))
    run_cols: sp.csr_matrix  # (V, R) 0/1: the columns of each stitch run with >= 2 attached nodes (couplings' runs)
    run_l: np.ndarray  # (R,) L_run of each, H: couplings = U diag(1 / run_l) U^T, U = b @ run_cols
    node_of: dict[tuple[str, int], int]  # (via key, cavity index) -> unknown of its cell in its part (b: up to 4)
    vias: list[ViaNode]  # every attached via node: ports first (port order), then island entries, then stitches
    port_of: np.ndarray  # (V,) index in `ports` of each column's port, len(ports) + i for island i's entries, -1 for a
    # stitch node
    port_plate_l: np.ndarray  # (V,) Port.plate_l of each port node (PathIsland.plate_l of an entry), H; 0 for a stitch
    b: sp.csr_matrix  # (N, V) incidence: column j spreads vias[j].sign bilinearly over <= 4 linked unknowns of a part
    notes: list[Note]  # vias attached at the nearest copper or left out; island entries moved off a dropped piece


def _fill_antipads(poly: MultiPolygon, xy: np.ndarray) -> MultiPolygon:
    """poly with every interior ring that contains one of the points xy and encloses less than ANTIPAD_MAX_AREA
    filled."""
    if not len(xy):
        return poly
    pts = shapely.points(xy)
    parts, changed = [], False
    for part in poly.geoms:
        n = shapely.get_num_interior_rings(part)
        if n:
            rings = shapely.get_interior_ring(part, np.arange(n))
            holes = shapely.polygons(rings)
            fill = np.zeros(n, dtype=bool)
            fill[shapely.STRtree(holes).query(pts, predicate="within")[1]] = True
            fill &= shapely.area(holes) < ANTIPAD_MAX_AREA
            if fill.any():
                part = shapely.polygons(part.exterior, holes=rings[~fill])
                changed = True
        parts.append(part)
    # a filled hole may hold an island of the polygon: the union merges it
    return _polygons(shapely.union_all(parts)) if changed else poly


def _unknown_cells(g: LayerGrid) -> np.ndarray:
    """(ny, nx) bool: the cells that get an unknown (coverage, or copper on a face), as dc.network."""
    m = g.coverage >= MIN_COVERAGE
    fx, fy = g.fx >= MIN_FACE, g.fy >= MIN_FACE
    m[:, :-1] |= fx
    m[:, 1:] |= fx
    m[:-1, :] |= fy
    m[1:, :] |= fy
    return m


def _links(g: LayerGrid, idx: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(a, b, w) of every link between neighbouring unknowns: w = face copper length / h."""
    la, lb, lw = [], [], []
    for (a_sl, b_sl), face in ((_X_LINKS, g.fx), (_Y_LINKS, g.fy)):
        m = face >= MIN_FACE
        la.append(idx[a_sl][m])
        lb.append(idx[b_sl][m])
        lw.append(face[m].astype(np.float64))
    return np.concatenate(la), np.concatenate(lb), np.concatenate(lw)


def _place(g: LayerGrid, idx: np.ndarray, ij0: tuple[int, int], origin: tuple[float, float],
           xy: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Unknown of each point (-1: no copper cell within SNAP_CELLS h) and whether it was moved off its own cell. g and
    idx are a part's window, from cell ij0 of its cavity's lattice (lower-left corner `origin`); cells and centres are
    found on the lattice, then taken into the window."""
    i = np.floor((xy[:, 0] - origin[0]) / g.h).astype(np.int64) - ij0[0]
    j = np.floor((xy[:, 1] - origin[1]) / g.h).astype(np.int64) - ij0[1]
    inside = (i >= 0) & (i < g.nx) & (j >= 0) & (j < g.ny)
    out = np.full(len(xy), -1, dtype=np.int64)
    out[inside] = idx[j[inside], i[inside]]
    moved = out < 0
    reach = math.ceil(SNAP_CELLS) + 1
    xc = origin[0] + (np.arange(ij0[0], ij0[0] + g.nx) + 0.5) * g.h
    yc = origin[1] + (np.arange(ij0[1], ij0[1] + g.ny) + 0.5) * g.h
    for t in np.flatnonzero(moved):
        j0, j1 = max(0, j[t] - reach), min(g.ny, j[t] + reach + 1)
        i0, i1 = max(0, i[t] - reach), min(g.nx, i[t] + reach + 1)
        if j0 >= j1 or i0 >= i1:
            continue
        ids = idx[j0:j1, i0:i1]
        dist = np.hypot(xc[i0:i1][None, :] - xy[t, 0], yc[j0:j1][:, None] - xy[t, 1])
        ok = (ids >= 0) & (dist <= SNAP_CELLS * g.h * (1 + 1e-9))
        if ok.any():
            k = np.lexsort((ids[ok], dist[ok]))[0]  # nearest; ties to the lowest unknown
            out[t] = ids[ok][k]
    return out, moved


def _linked(face: np.ndarray, j: np.ndarray, i: np.ndarray) -> np.ndarray:
    """Whether k_geom links the two cells on face[j, i] (LayerGrid.fx or fy; False off the array)."""
    ok = (j >= 0) & (j < face.shape[0]) & (i >= 0) & (i < face.shape[1])
    out = np.zeros(len(j), dtype=bool)
    out[ok] = face[j[ok], i[ok]] >= MIN_FACE
    return out


def _bilinear(g: LayerGrid, idx: np.ndarray, ij0: tuple[int, int], origin: tuple[float, float],
              xy: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(n, 4) unknowns and weights of each point spread bilinearly over the 4 cell centres around it, kept where
    k_geom connects them to the point's own cell and renormalised over those (module docstring); unknown -1 where the
    weight is 0, a row of none where the point's own cell is no unknown. Columns: own cell, x and y face neighbours,
    diagonal. g, idx, ij0 and origin as _place: the weights come from the point's position on the cavity's lattice."""
    z = (xy - origin) / g.h
    c = np.floor(z).astype(np.int64)  # own cell (i, j) on the lattice: the one containing the point, as _place
    f = z - c - 0.5  # offset from its centre, in cells
    s = np.where(f >= 0, 1, -1)  # towards the other 3 centres
    t = np.abs(f)
    c -= ij0  # into the part's window
    ci, cj, si, sj, tx, ty = c[:, 0], c[:, 1], s[:, 0], s[:, 1], t[:, 0], t[:, 1]
    ii = np.c_[ci, ci + si, ci, ci + si]
    jj = np.c_[cj, cj, cj + sj, cj + sj]
    w = np.c_[(1 - tx) * (1 - ty), tx * (1 - ty), (1 - tx) * ty, tx * ty]
    inside = (ii >= 0) & (ii < g.nx) & (jj >= 0) & (jj < g.ny)
    unk = np.full(ii.shape, -1, dtype=np.int64)
    unk[inside] = idx[jj[inside], ii[inside]]
    ilo, jlo = np.minimum(ci, ci + si), np.minimum(cj, cj + sj)  # the faces between them
    keep = np.zeros(ii.shape, dtype=bool)
    keep[:, 0] = unk[:, 0] >= 0
    keep[:, 1] = keep[:, 0] & _linked(g.fx, cj, ilo)
    keep[:, 2] = keep[:, 0] & _linked(g.fy, jlo, ci)
    keep[:, 3] = (keep[:, 1] & _linked(g.fy, jlo, ci + si)) | (keep[:, 2] & _linked(g.fx, cj + sj, ilo))
    w[~keep | (w < W_MIN)] = 0.0
    total = w.sum(axis=1, keepdims=True)
    np.divide(w, total, out=w, where=total > 0)
    unk[w == 0] = -1
    return unk, w


def _lattice(poly: MultiPolygon, anchor: tuple[float, float], h: float) -> tuple[float, float, int, int]:
    """(x0, y0, nx, ny): the window of the lattice of pitch h anchored at `anchor` that poly's bounds reach (a cavity's
    lattice)."""
    minx, miny, maxx, maxy = poly.bounds
    x0 = anchor[0] + math.floor((minx - anchor[0]) / h) * h
    y0 = anchor[1] + math.floor((miny - anchor[1]) / h) * h
    return (x0, y0, *grid_shape((x0, y0, maxx, maxy), h))


def _rasterize_part(part: Polygon, lattice: tuple[float, float, int, int], h: float,
                    layer: str) -> tuple[LayerGrid, tuple[int, int]]:
    """part rasterised on its cavity's lattice (x0, y0, nx, ny) at pitch h, over the window of cells its bounds reach
    only, and that window's first cell (i0, j0) on the lattice (the grid's cell (i, j) is the lattice's
    (i0 + i, j0 + j))."""
    x0, y0, nx, ny = lattice
    minx, miny, maxx, maxy = part.bounds
    i0 = min(max(math.floor((minx - x0) / h), 0), nx - 1)
    j0 = min(max(math.floor((miny - y0) / h), 0), ny - 1)
    w = rasterize(part, (x0 + i0 * h, y0 + j0 * h, maxx, maxy), h, SUB, layer)
    wx, wy = min(w.nx, nx - i0), min(w.ny, ny - j0)  # rounding at the lattice's far edge: clipped to it
    g = LayerGrid(layer, w.x0, w.y0, h, wx, wy, w.coverage[:wy, :wx], w.fx[:wy, :wx - 1], w.fy[:wy - 1, :wx])
    return g, (i0, j0)


def _grown(part: Polygon, dl: float, drilled: frozenset = frozenset()) -> tuple[Polygon, bool]:
    """(A part with its outer outline moved out by dl and each of its holes shrunk by dl (fringing: Cavity.edge_m,
    cavities.py), mitred corners, whether it was left as drawn instead); the part itself for dl <= 0. A hole a drill
    passes through (its hole_key in `drilled`, Cavity.drilled_holes) is not a free edge and keeps its outline, as does
    a hole the shrink would close or split (a slot narrower than 2 dl: the copper either side stays apart); a result
    that is not one polygon (degenerate holes) leaves the part as drawn (True: _meshed notes it)."""
    if dl <= 0:
        return part, False
    holes = []
    for ring in part.interiors:
        hole = Polygon(ring)
        small = hole if hole_key(ring) in drilled else hole.buffer(-dl, join_style="mitre")
        holes.append(small if small.geom_type == "Polygon" and not small.is_empty else hole)
    shell = Polygon(part.exterior).buffer(dl, join_style="mitre")
    out = _polygons(shell.difference(shapely.union_all(holes)) if holes else shell)
    return (out.geoms[0], False) if len(out.geoms) == 1 else (part, True)


def _attached_polys(cavities: list[Cavity], xy: list[list[tuple[float, float]]]) -> list[MultiPolygon]:
    """Each cavity's polygon with the antipads around the points xy[k] (its attached via nodes) filled back."""
    return [_fill_antipads(c.poly, np.asarray(p, dtype=float).reshape(-1, 2)) for c, p in zip(cavities, xy)]


def _meshed(cavities: list[Cavity], polys: list[MultiPolygon]) -> tuple[list[MultiPolygon], list[Note]]:
    """The polygons the mesh rasterises: each part of polys[k] grown by cavity k's fringing extension (_grown), one
    grown polygon per part, in the same order (not merged: islands closer than 2 edge_m stay distinct parts); and a
    CAUTION note per cavity with a part _grown left as drawn (its plane capacitance there without the extension)."""
    out, notes = [], []
    for c, poly in zip(cavities, polys):
        grown = [_grown(part, c.edge_m, c.drilled_holes) for part in poly.geoms]
        out.append(MultiPolygon([g for g, _ in grown]))
        if n := sum(drawn for _, drawn in grown):
            notes.append(Note(f"cavity {c.upper}/{c.lower}: {n} part(s) of its copper could not be grown by the "
                              f"fringing extension ({c.edge_m * 1e3:.3g} mm) and are meshed as drawn (their plane "
                              "capacitance reads a little low)", CAUTION))
    return out, notes


def _nearest_part(parts: list[Polygon], xy: np.ndarray) -> np.ndarray:
    """Index in `parts` (not empty) of the part containing each point, else the nearest; parts whose distances to the
    point agree within NEAREST_TIE_M are a tie, won by the largest (ruling R3b.3: a sliver a few nm nearer than the
    plate beside it does not take the point); of equal areas (on the AREA_TIE_M2 grid), the nearest, then the first."""
    xy = np.asarray(xy, dtype=float).reshape(-1, 2)
    out = np.zeros(len(xy), dtype=np.int64)
    if not len(xy):
        return out
    tree = shapely.STRtree(parts)
    pts = shapely.points(xy)
    (at, _), dist = tree.query_nearest(pts, return_distance=True, all_matches=False)  # one per point
    d = np.empty(len(xy))
    d[at] = dist
    inp, hit = tree.query(pts, predicate="dwithin", distance=d + NEAREST_TIE_M)
    geoms = np.asarray(parts, dtype=object)
    area = np.round(shapely.area(geoms) / AREA_TIE_M2)
    dist = shapely.distance(geoms[hit], pts[inp])
    order = np.lexsort((hit, dist, -area[hit], inp))  # per point: the largest, then the nearest, then the first
    inp, hit = inp[order], hit[order]
    lead = np.r_[True, inp[1:] != inp[:-1]]
    out[inp[lead]] = hit[lead]
    return out


def build_system(cavities: list[Cavity], ports: list[Port], stitches: list[Stitch], h: float,
                 islands: Sequence[PathIsland] = ()) -> PlaneSystem:
    """The coupled sparse system of `cavities` (find_cavities) at cell size h (m), with the via nodes of `ports` and
    `stitches` (find_ports) and the entries of `islands` (paths.find_islands' port islands, then find_bridges'
    bridges) attached (module docstring). Cavity.index must be the cavity's position in `cavities`, as find_cavities
    makes it."""
    if [c.index for c in cavities] != list(range(len(cavities))):
        raise ValueError("build_system: Cavity.index must equal its position in cavities (find_cavities order)")
    cols: list[tuple[ViaNode, int, float]] = []  # (node, port index or -1, plate_l)
    for pi, p in enumerate(ports):
        if len(p.plate_l) != len(p.nodes):
            raise ValueError(f"port {p.name}: {len(p.plate_l)} plate_l for {len(p.nodes)} nodes")
        cols.extend((n, pi, float(lp)) for n, lp in zip(p.nodes, p.plate_l))
    entry_of: dict[tuple[str, int], list[str]] = {}  # (key, cavity) of each island entry -> its islands' keys
    for ii, isl in enumerate(islands):
        if len(isl.plate_l) != len(isl.entries) or not isl.entries:
            raise ValueError(f"path island {isl.key}: {len(isl.plate_l)} plate_l for {len(isl.entries)} entries")
        cols.extend((n, len(ports) + ii, float(lp)) for n, lp in zip(isl.entries, isl.plate_l))
        for n in isl.entries:
            entry_of.setdefault((n.key, n.cavity), []).append(isl.key)
    for s in stitches:
        if len(s.plate_l) != len(s.nodes) - 1:
            raise ValueError(f"stitch {s.key}: {len(s.plate_l)} plate_l for {len(s.nodes)} nodes")
        if s.run and (len(s.run) != len(s.nodes) or list(s.run) != sorted(s.run)):
            raise ValueError(f"stitch {s.key}: run {s.run} is not one non-decreasing index per node "
                             f"({len(s.nodes)} nodes)")
        cols.extend((n, -1, 0.0) for n in s.nodes)
    at: list[dict[str, tuple[float, float]]] = [{} for _ in cavities]  # per cavity: via key -> centre
    plain = {(n.key, n.cavity) for n, pi, _ in cols if pi < len(ports)}  # a port's or a stitch's node
    for n, _, _ in cols:
        at[n.cavity].setdefault(n.key, n.xy)

    polys = _attached_polys(cavities, [list(xy.values()) for xy in at])
    meshed, grow_notes = _meshed(cavities, polys)
    anchor = (min(p.bounds[0] for p in meshed), min(p.bounds[1] for p in meshed))
    grids: list[LayerGrid] = []
    node_index: list[np.ndarray] = []
    parts: list[list[Polygon]] = [[] for _ in cavities]  # per cavity: the polygon of each of its parts
    part_geom: list[list[int]] = [[] for _ in cavities]  # per cavity: each kept part's position in polys[k].geoms
    first: list[int] = []  # per cavity: its first part
    origin: list[tuple[float, float]] = []  # per cavity: its lattice's lower-left corner
    part_cavity: list[int] = []
    part_ij0: list[tuple[int, int]] = []
    offsets, part_offsets = [0], [0]
    for c, poly, grown in zip(cavities, polys, meshed):
        first.append(len(grids))
        lattice = _lattice(grown, anchor, h)
        origin.append(lattice[:2])
        for q, (part, gpart) in enumerate(zip(poly.geoms, grown.geoms)):
            g, ij0 = _rasterize_part(gpart, lattice, h, f"{c.upper}/{c.lower}")
            m = _unknown_cells(g)
            if not m.any():  # a sliver under MIN_COVERAGE with no face copper: nothing to attach to
                continue
            idx = np.full((g.ny, g.nx), -1, dtype=np.int64)
            idx[m] = np.arange(part_offsets[-1], part_offsets[-1] + int(m.sum()))
            grids.append(g)
            node_index.append(idx)
            parts[c.index].append(part)
            part_geom[c.index].append(q)
            part_cavity.append(c.index)
            part_ij0.append(ij0)
            part_offsets.append(part_offsets[-1] + int(m.sum()))
        offsets.append(part_offsets[-1])
    n_unk = offsets[-1]

    c_geom = np.zeros(n_unk)
    ka, kb, kw = [], [], []
    for k, g, idx in zip(part_cavity, grids, node_index):
        m = idx >= 0
        c_geom[idx[m]] = g.coverage[m].astype(np.float64) * h * h / cavities[k].d
        a, b, w = _links(g, idx)
        ka += [a, b, a, b]
        kb += [b, a, a, b]
        kw += [-w, -w, w, w]
    k_geom = sp.csr_matrix((np.concatenate(kw), (np.concatenate(ka), np.concatenate(kb))), shape=(n_unk, n_unk))

    node_of: dict[tuple[str, int], int] = {}
    spread: dict[tuple[str, int], tuple[np.ndarray, np.ndarray]] = {}  # (key, cavity) -> b's unknowns and weights
    notes: list[Note] = list(grow_notes)
    for c in cavities:
        keys = list(at[c.index])
        if not keys:
            continue
        xy = np.array([at[c.index][key] for key in keys], dtype=float)
        unk = np.full(len(keys), -1, dtype=np.int64)
        moved = np.ones(len(keys), dtype=bool)
        cells = np.full((len(keys), 4), -1, dtype=np.int64)
        weights = np.zeros((len(keys), 4))
        dropped = np.zeros(len(keys), dtype=bool)  # an island entry whose own piece has no unknown (R3b.4)
        if parts[c.index]:  # else no copper at all: every node left out, noted
            home = first[c.index] + _nearest_part(parts[c.index], xy)  # the part the via is in, else the nearest
            entries = np.array([(key, c.index) in entry_of for key in keys])
            if entries.any() and len(part_geom[c.index]) < len(polys[c.index].geoms):  # a piece was dropped
                own = _nearest_part(list(polys[c.index].geoms), xy[entries])  # as paths._Pieces places the entry
                dropped[entries] = ~np.isin(own, part_geom[c.index])
            for q in np.unique(home):
                at_q = home == q
                window = grids[q], node_index[q], part_ij0[q], origin[c.index]
                unk[at_q], moved[at_q] = _place(*window, xy[at_q])
                cells[at_q], weights[at_q] = _bilinear(*window, xy[at_q])
        pair = f"{c.upper}/{c.lower}"
        for key, p, u, mv, cu, cw, dr in zip(keys, xy, unk, moved, cells, weights, dropped):
            if u >= 0:
                node_of[(key, c.index)] = int(u)
                on = cw > 0
                spread[(key, c.index)] = (cu[on], cw[on]) if on.any() else (np.array([u]), np.ones(1))
                if dr:
                    notes += [Note(f"path island {ik}: entry at ({_mm(p[0])}, {_mm(p[1])}) mm attaches to the "
                                   "nearest kept plate part (its own piece is below the mesh's resolution)", INFO)
                              for ik in entry_of[(key, c.index)]]
                if mv and not (dr and (key, c.index) not in plain):  # an entry alone: the INFO is its note
                    notes.append(Note(f"via {key} lies outside the {pair} plane overlap: attached at the nearest "
                                      "copper", UNVALIDATED))
            else:
                notes.append(Note(f"via {key} lies outside the {pair} plane overlap, no copper within "
                                  f"{SNAP_CELLS * h * 1e3:.3g} mm: not attached (left out of the plane model)",
                                  UNVALIDATED))

    kept = [(n, pi, lp) for n, pi, lp in cols if (n.key, n.cavity) in node_of]
    on = [spread[(n.key, n.cavity)] for n, _, _ in kept]
    rows = np.concatenate([u for u, _ in on] or [np.zeros(0, dtype=np.int64)])
    vals = np.concatenate([n.sign * w for (n, _, _), (_, w) in zip(kept, on)] or [np.zeros(0)])
    b = sp.csr_matrix((vals, (rows, np.repeat(np.arange(len(kept)), [len(u) for u, _ in on]))),
                      shape=(n_unk, len(kept)))

    ca, cb, cw = [], [], []
    run_rows: list[list[int]] = []  # per run with >= 2 attached nodes: their columns of b
    run_l: list[float] = []
    col = sum(pi >= 0 for _, pi, _ in kept)  # the stitches' columns follow the ports' and the island entries', in
    # stitch and node order
    for s in stitches:
        run = s.run or (0,) * len(s.nodes)
        attached = [(n.key, n.cavity) in spread for n in s.nodes]
        col_of = np.cumsum([col, *attached])[:-1]  # column of each node, where attached
        col += sum(attached)
        for k in dict.fromkeys(run):
            members = [i for i, r in enumerate(run) if r == k]  # consecutive
            nodes = [s.nodes[i] for i in members if attached[i]]
            if len(nodes) < 2:
                continue
            # u = sum of the run's columns of b: each node's spread times its sign (nodes in different cavities)
            u = np.concatenate([spread[(n.key, n.cavity)][0] for n in nodes])
            uw = np.concatenate([n.sign * spread[(n.key, n.cavity)][1] for n in nodes])
            lk = sum(s.plate_l[i] for i in members[:-1])
            ca.append(np.repeat(u, len(u)))
            cb.append(np.tile(u, len(u)))
            cw.append(np.outer(uw, uw).ravel() / lk)
            run_rows.append([int(col_of[i]) for i in members if attached[i]])
            run_l.append(float(lk))
    couplings = (sp.csr_matrix((np.concatenate(cw), (np.concatenate(ca), np.concatenate(cb))), shape=(n_unk, n_unk))
                 if ca else sp.csr_matrix((n_unk, n_unk)))
    run_cols = sp.csr_matrix((np.ones(sum(map(len, run_rows))),
                              (np.concatenate(run_rows or [[]]).astype(np.int64),
                               np.repeat(np.arange(len(run_rows)), [len(r) for r in run_rows]))),
                             shape=(len(kept), len(run_rows)))

    part_offsets_a = np.array(part_offsets, dtype=np.int64)
    part_cavity_a = np.array(part_cavity, dtype=np.int64)
    return PlaneSystem(
        h=h, cavities=list(cavities), grids=grids, node_index=node_index, part_polys=[q for qs in parts for q in qs],
        part_ij0=np.array(part_ij0, dtype=np.int64).reshape(-1, 2), part_cavity=part_cavity_a,
        part_offsets=part_offsets_a, offsets=np.array(offsets, dtype=np.int64),
        part_of=np.repeat(np.arange(len(grids)), np.diff(part_offsets_a)),
        cavity_of=np.repeat(part_cavity_a, np.diff(part_offsets_a)), c_geom=c_geom, k_geom=k_geom,
        couplings=couplings, run_cols=run_cols, run_l=np.array(run_l, dtype=np.float64), node_of=node_of,
        vias=[n for n, _, _ in kept],
        port_of=np.array([pi for _, pi, _ in kept], dtype=np.int64),
        port_plate_l=np.array([lp for _, _, lp in kept], dtype=np.float64), b=b, notes=notes)


def _mm(v: float) -> str:
    """A coordinate in m as the notes give it: mm, 3 significant digits (rounding noise and -0 dropped)."""
    return f"{round(v * 1e3, 4) + 0.0:.3g}"


def _neck(part: Polygon) -> float:
    """2 A / P of one part, its holes below ANTIPAD_MAX_AREA left out of A and P (module docstring)."""
    n = shapely.get_num_interior_rings(part)
    rings = shapely.get_interior_ring(part, np.arange(n))
    holes = shapely.polygons(rings)
    big = shapely.area(holes) >= ANTIPAD_MAX_AREA
    area = float(shapely.area(shapely.polygons(part.exterior))) - float(shapely.area(holes[big]).sum())
    perimeter = float(part.exterior.length) + float(shapely.length(rings[big]).sum())
    return 2 * area / perimeter


def h_floor(ports: list[Port], stitches: list[Stitch], islands: Sequence[PathIsland] = ()) -> float:
    """The smallest cell size (m) auto_h gives: 5 x the largest radius up to H_FLOOR_R_MAX among the via nodes of
    `ports` and `stitches` and the via entries of `islands` (every near-field self correction >= 0, spec §5.2; pad
    nodes left out, ruling R2.2; a plate-edge entry, ViaNode.edge, is a contact strip, not a barrel, and is left out
    too, ruling R4.10), and at least H_MIN."""
    nodes = [n for p in ports for n in p.nodes] + [n for s in stitches for n in s.nodes]
    nodes += [n for isl in islands for n in isl.entries if not n.edge]
    return max(H_MIN, H_FLOOR_RADII * max((n.r for n in nodes if n.r <= H_FLOOR_R_MAX and not is_pad_node(n)),
                                          default=0.0))


@dataclass(frozen=True)
class AutoH:
    """auto_h's cell size with what set it, for a run to judge the mesh before building it (plane.run: N3)."""
    h: float  # m
    cells: float  # the unknowns a mesh at h would have, estimated: the meshed parts' area / h^2 over the cavities
    island: tuple[int, Polygon, float] | None  # (cavity index, part, its neck 2 A / P) when a neck set h, else None
    why: str  # what set h: "neck", "floor" (h_floor), "wavelength" or "H_MAX"


def auto_h(cavities: list[Cavity], ports: list[Port], stitches: list[Stitch], f_top: float,
           islands: Sequence[PathIsland] = ()) -> float:
    """Cell size (m) for `cavities` up to f_top (Hz): min(lambda / 20 in the highest-eps_r dielectric, narrowest
    neck / 3 over the parts of the cavities (as build_system makes them, the path islands' entries attached) of at
    least NECK_MIN_AREA that build_system would mesh, H_MAX), floored at h_floor (spec §5.2; module docstring)."""
    return auto_h_of(cavities, ports, stitches, f_top, islands).h


def auto_h_of(cavities: list[Cavity], ports: list[Port], stitches: list[Stitch], f_top: float,
              islands: Sequence[PathIsland] = ()) -> AutoH:
    """auto_h with the island whose neck set it (if one did) and the mesh's unknowns estimated (AutoH)."""
    nodes = [n for p in ports for n in p.nodes] + [n for s in stitches for n in s.nodes]
    nodes += [n for isl in islands for n in isl.entries]  # attached as build_system attaches them
    xy: dict[int, list[tuple[float, float]]] = {c.index: [] for c in cavities}
    for n in nodes:
        xy.get(n.cavity, []).append(n.xy)
    polys, _ = _meshed(cavities, _attached_polys(cavities, [xy[c.index] for c in cavities]))  # build_system notes
    anchor = (min(p.bounds[0] for p in polys), min(p.bounds[1] for p in polys))  # build_system's lattice
    area = sum(p.area for p in polys)
    lam = C0 / (f_top * math.sqrt(max(c.eps_r for c in cavities)))
    top = min(lam / CELLS_PER_WAVELENGTH, H_MAX)
    floor = h_floor(ports, stitches, islands)
    necks = [(_neck(part), k, part) for k, poly in enumerate(polys) for part in poly.geoms
             if part.area >= NECK_MIN_AREA]
    for neck, k, part in sorted(necks, key=lambda e: e[0]):  # narrowest first
        if neck / CELLS_PER_NECK >= top:
            break
        h = max(neck / CELLS_PER_NECK, floor)
        if _unknown_cells(_rasterize_part(part, _lattice(polys[k], anchor, h), h, "")[0]).any():
            return AutoH(h, area / h ** 2, (k, part, neck), "neck" if h > floor else "floor")
        # else build_system would drop the part at the h it sets (a sliver with no unknown): passed over
    h = max(top, floor)
    return AutoH(h, area / h ** 2, None, "floor" if floor >= top else "H_MAX" if top == H_MAX else "wavelength")
