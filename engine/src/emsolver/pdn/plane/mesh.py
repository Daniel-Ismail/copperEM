"""Cut-cell mesh of the plane cavities and the sparse assembly of the coupled system (spec §4.1, §5.1, §5.2).

Mesh. Each cavity's polygon (Cavity.poly) is rasterised by dc.grid.rasterize (coverage per cell, copper length per
cell face) on one square lattice of pitch h shared by all cavities (anchored at their common lower-left corner, so a
via lies in the same cell of every cavity). Before that its attached vias' antipads are filled back (§4.1): every
interior ring of the polygon that contains the centre of a via node attached to that cavity (a port's or a stitch's)
and encloses less than ANTIPAD_MAX_AREA is filled. The polygon is the overlap of the two plates' fills, so that ring is
the hole around the via in either plate (or in both, merged): the via then couples at its barrel radius (§5.3). Larger
holes (plane splits, slots) and holes with no attached via in them (other nets' vias) stay.

Unknowns. One per cell with coverage >= MIN_COVERAGE or copper on one of its faces (>= MIN_FACE of h), as the DC
network (dc.network). Cavity k's unknowns are offsets[k]:offsets[k + 1], row-major over its grid; node_index[k] maps
its cells to them (-1: no unknown) and cavity_of gives each unknown's cavity (Cavity.index, which is its position
in `cavities`). With V the cavity voltage V(rail plate) - V(reference plate) per unknown and i the via node currents
(columns of b), the system at angular frequency w is

    [ diag(eps0 eps_r,k (1 - j tan_d,k) * j w * c_geom) + k_geom / Z'_k(w) + couplings / (j w) ] V = b i,

the material factors per cavity (cavity_of) applied by the caller, and the via node voltages are b^T V.
- c_geom: coverage h^2 / d_k per unknown (its share of the plate pair's capacitance over eps0 eps_r).
- k_geom: for each pair of neighbouring unknowns of one cavity, w_ab = copper length of their shared face / h
  (LayerGrid.fx, fy: cut-cell finite volumes, exact for a strip at any angle), assembled as the Laplacian
  sum w_ab (e_a - e_b)(e_a - e_b)^T; no link between cavities. Its null space is the constant per island.
- b (N x V): column j is vias[j]'s current, vias[j].sign (ViaNode.sign: physical) spread bilinearly over the
  unknowns of the 4 cell centres around the via's true centre (Node placement): up to 4 nonzeros per column, of the
  sign of vias[j] and summing to it.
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
- vias: every attached via node, the ports' first (port order, Port.nodes order), then the stitches'; port_of[j] is
  the index in `ports` of column j's port, -1 for a stitch node. port_plate_l[j] is Port.plate_l of a port node (its
  barrel through the near plate, in series with its branch), 0 for a stitch node.
- node_of: (via key, cavity index) -> the unknown of the via's nearest cell (Node placement), for anything that needs
  one unknown per node; b (and the couplings) spread the node over up to 4. (key, cavity) names one node (ports.py),
  shared by every column on it (two ports listing one via node share its unknown and its spread, each with its own
  column).

Node placement. node_of: a via node maps to the cell containing its centre. Where that cell has no unknown (no copper
after the antipad fill-back: a via in a notch at the plate edge, or in a split), it maps to the nearest cell with one
whose centre is within SNAP_CELLS * h of the via, with an UNVALIDATED note; with none that near it is left out (no
column, no node_of entry, its stitch run coupled over the run's other nodes), with an UNVALIDATED note naming it.
b: an attached node's current is spread over the 4 cell centres around its true centre with the standard bilinear
weights ((1 - tx)(1 - ty), tx (1 - ty), (1 - tx) ty, tx ty; tx, ty its offset from the lower-left of those centres, in
cells), so the lattice sees the via at its true position, not at a cell centre: the weights' centroid is the via, and
away from it the lattice field matches a source there to O(h^2 / s^2) (nearfield.py corrects the near field). Weights
below W_MIN are dropped (a via on a cell centre or face takes 1 or 2 cells). Those of the 4 cells that are no unknown
of the cavity (off the grid, no copper: next to a plate edge or a split) are left out and the rest renormalised to
sum to 1. With none of the 4 an unknown, the column is the single cell node_of (weight 1).

auto_h (§5.2): the smallest of lambda / 20 in the dielectric at the top frequency (the cavity of highest eps_r), the
narrowest neck / 3 and H_MAX (1 mm: a plain plane at 1 GHz would otherwise get ~7 mm cells), then floored at 5 x the
largest radius of the port and stitch vias up to H_FLOOR_R_MAX (0.5 mm); larger plated holes (mounting holes) do not
set the floor. The floor applies after the cap, so it may exceed H_MAX. The neck proxy is 2 A / P per cavity (A its
area, P its perimeter: the width of a long strip, half the side of a square), with holes below ANTIPAD_MAX_AREA left
out of both (antipads are not necks; thousands of them would otherwise set the cell size); the smallest over the
cavities.

Units: m, m^2, H.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import scipy.sparse as sp
import shapely
from shapely.geometry import MultiPolygon

from ...constants import C0
from ...dc.grid import LayerGrid, rasterize
from ...dc.network import MIN_COVERAGE, MIN_FACE
from ...notes import UNVALIDATED, Note
from .cavities import Cavity, _polygons
from .ports import Port, Stitch, ViaNode

SUB = 16  # scanlines per cell row: partial-row coverage quantised to 1/16 (planes have no thin features)
ANTIPAD_MAX_AREA = 4e-6  # m^2: a hole around an attached via below this is its antipad (filled back); above, a split
SNAP_CELLS = 1.5  # a via over no copper attaches to the nearest copper cell centre within this many cells
W_MIN = 1e-9  # bilinear weights below this are dropped (rounding: a via on a cell centre takes one cell, not 4)
H_FLOOR_RADII = 5.0  # h >= this x the largest via radius up to H_FLOOR_R_MAX (near-field self terms >= 0, §5.2)
H_FLOOR_R_MAX = 0.5e-3  # m: vias up to this radius set the floor; larger plated holes (mounting holes) do not
H_MAX = 1e-3  # m: the largest auto_h cell (before the floor)
CELLS_PER_WAVELENGTH = 20
CELLS_PER_NECK = 3

_X_LINKS = ((slice(None), slice(None, -1)), (slice(None), slice(1, None)))  # (j, i) - (j, i + 1)
_Y_LINKS = ((slice(None, -1), slice(None)), (slice(1, None), slice(None)))  # (j, i) - (j + 1, i)


@dataclass
class PlaneSystem:
    h: float
    cavities: list[Cavity]
    grids: list[LayerGrid]  # one per cavity, its polygon with the attached vias' antipads filled back
    node_index: list[np.ndarray]  # per cavity (ny, nx): unknown of each cell, -1 for none
    offsets: np.ndarray  # (n_cav + 1,) first unknown of each cavity
    cavity_of: np.ndarray  # (N,) Cavity.index (= position in cavities) of each unknown
    c_geom: np.ndarray  # (N,) coverage h^2 / d (multiply by eps0 eps_r (1 - j tan_d) of its cavity)
    k_geom: sp.csr_matrix  # (N, N) Laplacian of face_len / h links per cavity (divide by Z' of its cavity)
    couplings: sp.csr_matrix  # (N, N) sum over stitch runs of u u^T / L_run, u its columns of b summed (x 1 / (j w))
    node_of: dict[tuple[str, int], int]  # (via key, cavity index) -> unknown of its nearest cell (b: up to 4)
    vias: list[ViaNode]  # every attached via node: ports first (port order), then stitches
    port_of: np.ndarray  # (V,) index in `ports` of each column's port, -1 for a stitch node
    port_plate_l: np.ndarray  # (V,) Port.plate_l of each port node, H; 0 for a stitch node
    b: sp.csr_matrix  # (N, V) incidence: column j spreads vias[j].sign bilinearly over <= 4 unknowns
    notes: list[Note]  # vias attached at the nearest copper or left out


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


def _place(g: LayerGrid, idx: np.ndarray, xy: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Unknown of each point (-1: no copper cell within SNAP_CELLS h) and whether it was moved off its own cell."""
    i = np.floor((xy[:, 0] - g.x0) / g.h).astype(np.int64)
    j = np.floor((xy[:, 1] - g.y0) / g.h).astype(np.int64)
    inside = (i >= 0) & (i < g.nx) & (j >= 0) & (j < g.ny)
    out = np.full(len(xy), -1, dtype=np.int64)
    out[inside] = idx[j[inside], i[inside]]
    moved = out < 0
    reach = math.ceil(SNAP_CELLS) + 1
    xc, yc = g.centers()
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


def _bilinear(g: LayerGrid, idx: np.ndarray, xy: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(n, 4) unknowns and weights of each point spread bilinearly over the 4 cell centres around it, renormalised
    over those that are unknowns (module docstring); unknown -1 where the weight is 0 (a row of none: all)."""
    u = (xy[:, 0] - g.x0) / g.h - 0.5
    v = (xy[:, 1] - g.y0) / g.h - 0.5
    i0, j0 = np.floor(u).astype(np.int64), np.floor(v).astype(np.int64)
    tx, ty = (u - i0)[:, None], (v - j0)[:, None]
    di, dj = np.array([0, 1, 0, 1]), np.array([0, 0, 1, 1])
    ii, jj = i0[:, None] + di, j0[:, None] + dj
    w = np.where(di == 1, tx, 1 - tx) * np.where(dj == 1, ty, 1 - ty)
    inside = (ii >= 0) & (ii < g.nx) & (jj >= 0) & (jj < g.ny)
    unk = np.full(ii.shape, -1, dtype=np.int64)
    unk[inside] = idx[jj[inside], ii[inside]]
    w[(unk < 0) | (w < W_MIN)] = 0.0
    total = w.sum(axis=1, keepdims=True)
    np.divide(w, total, out=w, where=total > 0)
    unk[w == 0] = -1
    return unk, w


def build_system(cavities: list[Cavity], ports: list[Port], stitches: list[Stitch], h: float) -> PlaneSystem:
    """The coupled sparse system of `cavities` (find_cavities) at cell size h (m), with the via nodes of `ports` and
    `stitches` (find_ports) attached (module docstring). Cavity.index must be the cavity's position in `cavities`,
    as find_cavities makes it."""
    if [c.index for c in cavities] != list(range(len(cavities))):
        raise ValueError("build_system: Cavity.index must equal its position in cavities (find_cavities order)")
    cols: list[tuple[ViaNode, int, float]] = []  # (node, port index or -1, plate_l)
    for pi, p in enumerate(ports):
        if len(p.plate_l) != len(p.nodes):
            raise ValueError(f"port {p.name}: {len(p.plate_l)} plate_l for {len(p.nodes)} nodes")
        cols.extend((n, pi, float(lp)) for n, lp in zip(p.nodes, p.plate_l))
    for s in stitches:
        if len(s.plate_l) != len(s.nodes) - 1:
            raise ValueError(f"stitch {s.key}: {len(s.plate_l)} plate_l for {len(s.nodes)} nodes")
        if s.run and (len(s.run) != len(s.nodes) or list(s.run) != sorted(s.run)):
            raise ValueError(f"stitch {s.key}: run {s.run} is not one non-decreasing index per node "
                             f"({len(s.nodes)} nodes)")
        cols.extend((n, -1, 0.0) for n in s.nodes)
    at: list[dict[str, tuple[float, float]]] = [{} for _ in cavities]  # per cavity: via key -> centre
    for n, _, _ in cols:
        at[n.cavity].setdefault(n.key, n.xy)

    polys = [_fill_antipads(c.poly, np.array(list(xy.values()), dtype=float).reshape(-1, 2))
             for c, xy in zip(cavities, at)]
    bx0 = min(p.bounds[0] for p in polys)
    by0 = min(p.bounds[1] for p in polys)
    grids: list[LayerGrid] = []
    node_index: list[np.ndarray] = []
    offsets = [0]
    for c, p in zip(cavities, polys):
        minx, miny, maxx, maxy = p.bounds
        x0 = bx0 + math.floor((minx - bx0) / h) * h
        y0 = by0 + math.floor((miny - by0) / h) * h
        g = rasterize(p, (x0, y0, maxx, maxy), h, SUB, f"{c.upper}/{c.lower}")
        m = _unknown_cells(g)
        idx = np.full((g.ny, g.nx), -1, dtype=np.int64)
        idx[m] = np.arange(offsets[-1], offsets[-1] + int(m.sum()))
        grids.append(g)
        node_index.append(idx)
        offsets.append(offsets[-1] + int(m.sum()))
    n_unk = offsets[-1]

    c_geom = np.zeros(n_unk)
    ka, kb, kw = [], [], []
    for c, g, idx in zip(cavities, grids, node_index):
        m = idx >= 0
        c_geom[idx[m]] = g.coverage[m].astype(np.float64) * h * h / c.d
        a, b, w = _links(g, idx)
        ka += [a, b, a, b]
        kb += [b, a, a, b]
        kw += [-w, -w, w, w]
    k_geom = sp.csr_matrix((np.concatenate(kw), (np.concatenate(ka), np.concatenate(kb))), shape=(n_unk, n_unk))

    node_of: dict[tuple[str, int], int] = {}
    spread: dict[tuple[str, int], tuple[np.ndarray, np.ndarray]] = {}  # (key, cavity) -> b's unknowns and weights
    notes: list[Note] = []
    for k, (c, g, idx) in enumerate(zip(cavities, grids, node_index)):
        keys = list(at[k])
        if not keys:
            continue
        xy = np.array([at[k][key] for key in keys], dtype=float)
        unk, moved = _place(g, idx, xy)
        cells, weights = _bilinear(g, idx, xy)
        pair = f"{c.upper}/{c.lower}"
        for key, u, mv, cu, cw in zip(keys, unk, moved, cells, weights):
            if u >= 0:
                node_of[(key, c.index)] = int(u)
                on = cw > 0
                spread[(key, c.index)] = (cu[on], cw[on]) if on.any() else (np.array([u]), np.ones(1))
                if mv:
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
    for s in stitches:
        run = s.run or (0,) * len(s.nodes)
        for k in dict.fromkeys(run):
            at = [i for i, r in enumerate(run) if r == k]  # consecutive
            nodes = [s.nodes[i] for i in at if (s.nodes[i].key, s.nodes[i].cavity) in spread]
            if len(nodes) < 2:
                continue
            # u = sum of the run's columns of b: each node's spread times its sign (nodes in different cavities)
            u = np.concatenate([spread[(n.key, n.cavity)][0] for n in nodes])
            uw = np.concatenate([n.sign * spread[(n.key, n.cavity)][1] for n in nodes])
            ca.append(np.repeat(u, len(u)))
            cb.append(np.tile(u, len(u)))
            cw.append(np.outer(uw, uw).ravel() / sum(s.plate_l[i] for i in at[:-1]))
    couplings = (sp.csr_matrix((np.concatenate(cw), (np.concatenate(ca), np.concatenate(cb))), shape=(n_unk, n_unk))
                 if ca else sp.csr_matrix((n_unk, n_unk)))

    return PlaneSystem(h, list(cavities), grids, node_index, np.array(offsets, dtype=np.int64),
                       np.repeat(np.arange(len(cavities)), np.diff(offsets)), c_geom, k_geom, couplings, node_of,
                       [n for n, _, _ in kept], np.array([pi for _, pi, _ in kept], dtype=np.int64),
                       np.array([lp for _, _, lp in kept], dtype=np.float64), b, notes)


def _neck(poly: MultiPolygon) -> float:
    """2 A / P of poly, its holes below ANTIPAD_MAX_AREA left out of A and P (module docstring)."""
    area = perimeter = 0.0
    for part in poly.geoms:
        n = shapely.get_num_interior_rings(part)
        rings = shapely.get_interior_ring(part, np.arange(n))
        holes = shapely.polygons(rings)
        big = shapely.area(holes) >= ANTIPAD_MAX_AREA
        area += float(shapely.area(shapely.polygons(part.exterior))) - float(shapely.area(holes[big]).sum())
        perimeter += float(part.exterior.length) + float(shapely.length(rings[big]).sum())
    return 2 * area / perimeter


def auto_h(cavities: list[Cavity], ports: list[Port], stitches: list[Stitch], f_top: float) -> float:
    """Cell size (m) for `cavities` up to f_top (Hz): min(lambda / 20 in the highest-eps_r dielectric, narrowest
    neck / 3, H_MAX), floored at 5 x the largest radius up to H_FLOOR_R_MAX among the via nodes of `ports` and
    `stitches` (spec §5.2; module docstring)."""
    lam = C0 / (f_top * math.sqrt(max(c.eps_r for c in cavities)))
    h = min(lam / CELLS_PER_WAVELENGTH, min(_neck(c.poly) for c in cavities) / CELLS_PER_NECK, H_MAX)
    radii = [n.r for p in ports for n in p.nodes] + [n.r for s in stitches for n in s.nodes]
    return max(h, H_FLOOR_RADII * max((r for r in radii if r <= H_FLOOR_R_MAX), default=0.0))
