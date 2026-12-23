"""Via near-field correction of the plane-pair lattice (spec §5.3).

Lattice. k_geom (mesh.py) is the 5-point Laplacian with unit link weight on full cells, and the static plane pair is
V = µ0 d K⁺ I. On the infinite lattice K⁺ is the Green's function G(m, n); its differences are

    D(m, n) = G(0,0) - G(m,n) = (1/(2π)²) ∫∫_{[-π,π]²} (1 - cos(m x + n y)) / (4 - 2 cos x - 2 cos y) dx dy,

D(1,0) = 1/4, D(1,1) = 1/π, and D -> (1/2π)(ln r + γ + 1.5 ln 2) for r = √(m² + n²) large. lattice_green computes D
exactly (the y integral in closed form, the x integral by quadrature) for |m|, |n| <= EXACT_MAX, cached, and the
asymptote beyond.

Correction. A lattice node looks like a via of radius r_e = h e^(-γ) / (2 √2) ≈ 0.1985 h (Peaceman's well model).
Column p of sys.b spreads its via's current over up to 4 cell centres a around the via's true centre with bilinear
weights w_pa (summing to 1; mesh.py; a spread off its centre: below), times σ_p = ViaNode.sign, so the lattice part of
columns p, q is
µ0 d σ_p σ_q Σ_a Σ_b w_pa w_qb (G(0,0) - D(Δ_ab)), Δ_ab the cell offset between cell a of p and cell b of q (on the
cavity's lattice: a part's grid is its window of it, from cell part_ij0). ΔL over the via columns p, q of sys.vias in
one part (island) of a cavity c (plate separation d_c) is the sum of two terms, each at most once per pair. Pairs in
different cavities, or in different parts of one cavity (the lattice does not connect them: each column's cells lie in
its via's part), get neither:

- Lattice correction, for p, q whose true centres are s_pq <= radius_cells h apart (to 1e-9 relative), p = q
  included:

      σ_p σ_q µ0 d_c [ -(1/2π) ln(s / h) + Σ_a Σ_b w_pa w_qb D(Δ_ab) - c0 ],   c0 = (1/2π)(γ + 1.5 ln 2),

  which replaces the lattice's near field of the pair by the analytic field of thin wires in a plate pair: s = s_pq
  for two vias; s = r_p for p = q and for two columns of one via (same key: a port's node that is also a stitch's,
  one conductor), the self term: (µ0 d / 2π) ln(r_e / r) for a via on a cell centre (one node) and µ0 d Σ w w D more
  off it (the spread's own lattice self is that much lower). It -> 0 for large s_pq, where D meets its asymptote.
  Beyond radius_cells the lattice's own mutual of the two spreads stands: the spreads are centred on the true
  positions, so it matches the thin-wire mutual to O(h² / s²) (their second moments), with no cell-centre
  quantisation.
- Proximity term, for two vias (different keys) with s_pq <= PROXIMITY_RADII √(r_p r_q) (to 1e-9 relative), whatever
  radius_cells:

      -σ_p σ_q (µ0 d_c / 2π) ln(s_eff / s_pq),   s_eff = (s_pq + √(s_pq² - 4 r_p r_q)) / 2,

  which turns the thin-wire mutual into the exact two-cylinder one: an isolated pair of equal radii then has the loop
  inductance (µ0 d / π) acosh(s / 2r) (thin-wire: (µ0 d / π) ln(s / r), +32 % at s / r = 2.5). It is a purely
  analytic difference, with no lattice part, so it does not depend on h. ln(s_pq / s_eff) ≈ r_p r_q / s_pq² is
  0.0025 at the reach and less beyond, where it is left out.

Within the radius and the proximity reach the two add up to -(1/2π) ln(s_eff / h) in the bracket. σ_p σ_q: the
correction is of the node currents (b i), so a column's term carries its sign as b does. Two barrels that overlap,
s_pq < (r_p + r_q)(1 + 1e-6), are a board error: ValueError naming both vias, whichever parts of the cavity they lie
in (contact nodes, below, are no barrels). Both neighbour searches run on one cKDTree per cavity: pairs within
radius_cells h, and each via's ball of PROXIMITY_RADII r_p (it holds every pair with s <= 20 √(r_p r_q) <=
20 max(r_p, r_q), and every overlap), merged so each pair is evaluated once; pairs across parts are then left out of
both terms.

Plated holes larger than H_FLOOR_R_MAX (mounting holes: they do not set the h floor) may be larger than r_e: their
self term (and that of other columns of the same hole) is clamped at >= 0, with an UNVALIDATED note.

Contact nodes take their current into the plate over a patch of copper, not through a barrel:
- pad nodes (ViaNode.pad, ports.is_pad_node: a port's pad lying on a plate, ports.py rule A), r the pad's equivalent
  radius for a uniform current (rulings R2.2, R2.3);
- a path island's plate-edge entries (ViaNode.edge, paths.py: a strip of the plate's edge that the island's copper
  meets), r the strip's equivalent radius, its contact length / 4 (ruling R4.4). The strips of one contact chain
  overlap as discs by construction, and a rail island's strip can lie on a reference island's (Kria PS_3V3: 0.022 mm
  apart). A via entry (its via's key and barrel radius) is a via.
Their columns:
- Self term (µ0 d / 2π) ln(r_e / r) at that r, never clamped (R2.2): a contact wider than the lattice node spreads
  its current over more than one cell, and the negative correction is that physics (validation case 1 with 2 x 2 mm
  pad ports: clamped, +27 % on the self |Z|; unclamped, within 0.12 %).
- A pair with a contact node never overlaps and gets no proximity term (that term is two equipotential barrels'). Its
  lattice correction takes s = max(s_pq, r_c), r_c the larger contact radius of the pair, at any distance under r_c
  as well as within radius_cells (R2.3, R4.4): a via inside a pad (a rail via in it that is a stitch of the pad's
  cavity) sees the pad's ring field, which inside the ring is its value on it, and a node on a strip the strip's. The
  mutual is so continuous in s, the thin-wire one at the centre spacing from s = r_c out.

Spreads off their via (Task 9). Both pair terms take the lattice to hold each column's current where its via is:
the bilinear weights' centroid Σ_a w_pa (a + 1/2) is then the via's true centre on the lattice, and the correction
only swaps the near field of two spreads at the true spacing for the analytic one. Two kinds of spread are off it:
- a via whose own cell has no copper, attached at the nearest copper cell centre (mesh.py: weight 1, up to
  SNAP_CELLS h away; an UNVALIDATED note);
- a spread cut by faces with no copper, renormalised over the cells still linked to the via's own (its centroid moves
  into the copper, up to half a cell's diagonal: 0.65 h on the Kria K26).
The lattice holds such a column's current at its spread, and a pair term at the true spacing would move it back for
that one pair only, against a self term and every other mutual that leave it where it is. On the Kria K26 two GND
stitches 0.72 mm apart were both attached to one cell beside a rail-plane hole: the pair term read them 0.72 mm apart
(-0.24 µ0 d) while their selves at that cell were -0.001 µ0 d, and the stitch runs' inductance (diag(run_l) plus ΔL
over the runs, the modal model's M: modal.py) had a negative eigenvalue (SOM_5V0 -222 pH, PS_3V3 -73 pH): a spurious
mode, swept with direct solves and with no convergence mesh. A barrel whose centroid is more than DISPLACED_CELLS
cells off its centre therefore keeps its self term (r at its own spread, as any via's) and gets neither pair term,
with any column of another key: its mutuals are the lattice's, between the spreads as placed, the model the mesh
built (thin wires at their spreads). The overlap guard still reads the true centres. A contact node's own spread is
not tested (its pair term already takes s >= r_c, its patch), but its pair with such a barrel gets no term either.

Units: m, H.
"""

from __future__ import annotations

import math
from functools import cache

import numpy as np
import scipy.sparse as sp
from scipy.integrate import quad
from scipy.spatial import cKDTree

from ...constants import MU0
from ...notes import UNVALIDATED, Note
from .mesh import H_FLOOR_R_MAX, PlaneSystem
from .ports import is_pad_node

EXACT_MAX = 8  # D(m, n) by quadrature for |m|, |n| <= this; asymptote beyond
PROXIMITY_RADII = 20.0  # the proximity term reaches pairs with s <= this x √(r_p r_q)
DISPLACED_CELLS = 1e-6  # a barrel whose spread's centroid is further than this (cells) off its centre: no pair terms
C0_LATTICE = (np.euler_gamma + 1.5 * math.log(2)) / (2 * math.pi)  # D(m, n) - ln(r) / 2π for r -> infinity
_TWO_PI = 2 * math.pi


@cache
def _exact(m: int, n: int) -> float:
    """D(m, n) for 0 <= m <= n. With cosh β = 2 - cos x the y integral is e^(-n β) / (2 sinh β), so
    D = (1/π) ∫_0^π (1 - cos(m x) e^(-n β)) / (2 sinh β) dx, where sinh(β/2) = sin(x/2): smooth on [0, π]."""
    if m == n == 0:
        return 0.0

    def f(x: float) -> float:
        s = math.sin(x / 2)
        beta = 2 * math.asinh(s)
        e = math.exp(-n * beta)
        return (-math.expm1(-n * beta) + 2 * e * math.sin(m * x / 2) ** 2) / (4 * s * math.sqrt(1 + s * s))

    val, _ = quad(f, 0.0, math.pi, epsabs=1e-15, epsrel=1e-13, limit=200)
    return val / math.pi


def lattice_green(i: int, j: int) -> float:
    """D(i, j) = G(0,0) - G(i,j) of the infinite square lattice's 5-point Laplacian with unit spacing and link
    weight (module docstring): exact for |i|, |j| <= EXACT_MAX, (1/2π)(ln r + γ + 1.5 ln 2) beyond."""
    m, n = sorted((abs(int(i)), abs(int(j))))
    if n <= EXACT_MAX:
        return _exact(m, n)
    return math.log(math.hypot(m, n)) / _TWO_PI + C0_LATTICE


def _cells(sys: PlaneSystem, unk: np.ndarray, k: int) -> np.ndarray:
    """(len(unk), 2) cell (i, j) on cavity k's lattice (its parts' windows of it, offset by part_ij0) of each of its
    unknowns `unk`."""
    cell = np.empty((sys.offsets[k + 1] - sys.offsets[k], 2), dtype=np.int64)
    for p in np.flatnonzero(sys.part_cavity == k):
        idx = sys.node_index[p]
        jj, ii = np.nonzero(idx >= 0)
        cell[idx[jj, ii] - sys.offsets[k]] = np.c_[ii, jj] + sys.part_ij0[p]
    return cell[unk - sys.offsets[k]]


def _spread(sys: PlaneSystem, b: sp.csc_matrix, k: int) -> tuple[np.ndarray, np.ndarray]:
    """(n, 4, 2) cells (i, j) on cavity k's lattice and (n, 4) weights (|entries|: each column's entries carry its
    sign) of the n columns of b, all of cavity k; slots past a column's own entries repeat its first cell with weight
    0."""
    cnt = np.diff(b.indptr)
    if cnt.min(initial=1) < 1 or cnt.max(initial=0) > 4:
        raise ValueError("near_correction: every column of PlaneSystem.b must have 1 to 4 entries (mesh.py)")
    col = np.repeat(np.arange(b.shape[1]), cnt)
    slot = np.arange(b.nnz) - np.repeat(b.indptr[:-1], cnt)
    cell = _cells(sys, b.indices.astype(np.int64), k)
    cells = np.repeat(cell[b.indptr[:-1]][:, None, :], 4, axis=1)
    cells[col, slot] = cell
    w = np.zeros((b.shape[1], 4))
    w[col, slot] = np.abs(b.data)  # b's entries carry the column's sign
    return cells, w


def _displaced(sys: PlaneSystem, k: int, cells: np.ndarray, w: np.ndarray, xy: np.ndarray) -> np.ndarray:
    """(n,) whether each of n columns of cavity k (cells and weights as _spread, true centres xy) has its spread's
    centroid Σ w (cell + 1/2) more than DISPLACED_CELLS cells off its centre on the cavity's lattice (module
    docstring): a via attached at the nearest copper, or a spread cut by faces with no copper."""
    part = int(np.flatnonzero(sys.part_cavity == k)[0])
    g = sys.grids[part]
    origin = np.array([g.x0, g.y0]) - sys.part_ij0[part] * sys.h  # the lattice's lower-left corner
    centroid = (w[:, :, None] * (cells + 0.5)).sum(axis=1)
    return np.hypot(*(centroid - (xy - origin) / sys.h).T) > DISPLACED_CELLS


def _pairs(tree: cKDTree, reach: float, ball: np.ndarray) -> np.ndarray:
    """(n, 2) pairs p < q of the tree's points that are within `reach` of each other, or within ball[p] of p or
    ball[q] of q, each once."""
    n = tree.n
    near = tree.query_pairs(reach, output_type="ndarray").reshape(-1, 2)
    hits = tree.query_ball_point(tree.data, ball)
    cnt = np.fromiter(map(len, hits), dtype=np.int64, count=n)
    a = np.repeat(np.arange(n, dtype=np.int64), cnt)
    z = np.fromiter((x for hit in hits for x in hit), dtype=np.int64, count=int(cnt.sum()))
    code = np.unique(np.r_[near[:, 0] * n + near[:, 1], np.minimum(a, z) * n + np.maximum(a, z)])
    pairs = np.c_[code // n, code % n]
    return pairs[pairs[:, 0] != pairs[:, 1]]


def proximity_pairs(sys: PlaneSystem, factor: float) -> list[tuple[str, str]]:
    """The pairs, by key, that near_correction gives the proximity term and whose centres are under factor √(r_p r_q)
    apart: two vias of different keys in one part (island) of a cavity, neither a contact node (a pad node, a
    plate-edge entry) nor a barrel whose spread is off its centre. Each once, per cavity in the order of sys.vias."""
    out: dict[tuple[str, str], None] = {}
    b_all = sys.b.tocsc()
    for k in sorted({v.cavity for v in sys.vias}):
        mine = np.array([c for c, v in enumerate(sys.vias) if v.cavity == k], dtype=np.int64)
        vias = [sys.vias[c] for c in mine]
        b_k = b_all[:, mine]
        cells, w = _spread(sys, b_k, k)
        xy = np.array([v.xy for v in vias], dtype=np.float64)
        contact = np.array([is_pad_node(v) or v.edge for v in vias], dtype=bool)
        barrel = np.flatnonzero(~contact & ~_displaced(sys, k, cells, w, xy))
        if len(barrel) < 2:
            continue
        part = sys.part_of[b_k.indices[b_k.indptr[:-1]]]
        r = np.array([vias[t].r for t in barrel])
        for a, z in sorted(cKDTree(xy[barrel]).query_pairs(factor * float(r.max()))):
            p, q = vias[barrel[a]], vias[barrel[z]]
            if (p.key != q.key and part[barrel[a]] == part[barrel[z]]
                    and math.dist(p.xy, q.xy) < factor * math.sqrt(p.r * q.r)):
                out.setdefault((p.key, q.key), None)
    return list(out)


def near_correction(sys: PlaneSystem, radius_cells: float = 3.0) -> tuple[sp.csr_matrix, list[Note]]:
    """(V, V) ΔL in H over the via columns of sys (module docstring): the lattice correction of the pairs within
    radius_cells and the proximity term of every pair of two vias within PROXIMITY_RADII √(r_p r_q), both for pairs in
    one part (island) only, symmetric, and a note per plated hole whose self term was clamped at 0; a contact node's
    (a pad node's, a plate-edge entry's) pairs as the module docstring says; a barrel whose spread is off its centre
    (attached at the nearest copper, or cut) its self term only, no pair term with another key. ValueError for two
    vias of one cavity whose barrels overlap."""
    nv = len(sys.vias)
    rows: list[np.ndarray] = []
    cols: list[np.ndarray] = []
    vals: list[np.ndarray] = []
    clamped: dict[str, float] = {}
    h = sys.h
    reach = radius_cells * h * (1 + 1e-9)
    b_all = sys.b.tocsc()
    for k in sorted({v.cavity for v in sys.vias}):
        cav = sys.cavities[k]
        mine = np.array([c for c, v in enumerate(sys.vias) if v.cavity == k], dtype=np.int64)
        vias = [sys.vias[c] for c in mine]
        b_k = b_all[:, mine]
        cells, w = _spread(sys, b_k, k)
        part = sys.part_of[b_k.indices[b_k.indptr[:-1]]]  # a column's entries lie in one part (mesh.py)

        keys = {key: t for t, key in enumerate(dict.fromkeys(v.key for v in vias))}
        key_id = np.array([keys[v.key] for v in vias])
        xy = np.array([v.xy for v in vias], dtype=np.float64)
        r = np.array([v.r for v in vias], dtype=np.float64)
        sign = np.array([v.sign for v in vias], dtype=np.float64)
        contact = np.array([is_pad_node(v) or v.edge for v in vias], dtype=bool)  # a pad node, a plate-edge entry
        loose = ~contact & _displaced(sys, k, cells, w, xy)  # a barrel whose spread is off its centre: self term only

        # one tree, two searches: pairs within the radius (lattice correction) and each via's ball of 20 r (proximity
        # term; it holds every overlap too), merged: each pair once, then the self pairs. The overlap guard sees every
        # pair of the cavity; the two terms only pairs in one part (island)
        pairs = _pairs(cKDTree(xy), reach, PROXIMITY_RADII * r * (1 + 1e-9))
        p = np.r_[np.arange(len(mine)), pairs[:, 0]]
        q = np.r_[np.arange(len(mine)), pairs[:, 1]]
        same = key_id[p] == key_id[q]
        dist = np.hypot(*(xy[p] - xy[q]).T)
        # the larger contact radius of the pair (a pad node's, R2.3; a plate-edge entry's, R4.4); 0: two vias
        r_con = np.maximum(np.where(contact[p], r[p], 0.0), np.where(contact[q], r[q], 0.0))
        overlap = np.flatnonzero(~same & (r_con == 0) & (dist < (r[p] + r[q]) * (1 + 1e-6)))
        if len(overlap):
            a, z = p[overlap[0]], q[overlap[0]]
            raise ValueError(f"vias {vias[a].key} and {vias[z].key} overlap in the {cav.upper}/{cav.lower} cavity: "
                             f"centres {dist[overlap[0]] * 1e3:.4g} mm apart, barrel radii {r[a] * 1e3:.4g} + "
                             f"{r[z] * 1e3:.4g} mm (overlapping barrels are a board error)")
        island = part[p] == part[q]
        placed = ~(loose[p] | loose[q])  # both spreads on their vias: the pair terms apply
        lat = island & (same | (placed & ((dist <= reach) | (dist < r_con))))
        prox = (island & placed & ~same & (r_con == 0)
                & (dist <= PROXIMITY_RADII * np.sqrt(r[p] * r[q]) * (1 + 1e-9)))
        keep = lat | prox
        p, q, same, dist, r_con = p[keep], q[keep], same[keep], dist[keep], r_con[keep]
        lat, prox = lat[keep], prox[keep]
        dl = np.zeros(len(p))

        # lattice correction (thin wire: the plain spacing, at least the contact radius; one conductor: its radius)
        at = np.flatnonzero(lat)
        pl, ql = p[at], q[at]
        s = np.where(same[at], r[pl], np.maximum(dist[at], r_con[at]))
        off = np.abs(cells[pl][:, :, None, :] - cells[ql][:, None, :, :])  # (pairs, 4, 4, 2) cell offsets
        m = int(off.max(initial=0))
        table = np.array([[lattice_green(a, z) for z in range(m + 1)] for a in range(m + 1)])
        lattice = (w[pl][:, :, None] * w[ql][:, None, :] * table[off[..., 0], off[..., 1]]).sum(axis=(1, 2))
        dl[at] = MU0 * cav.d * (-np.log(s / h) / _TWO_PI + lattice - C0_LATTICE)

        clamp = same & ~contact[p] & (r[p] > H_FLOOR_R_MAX) & (dl < 0)  # a pad's or entry's never is (R2.2, R4.4)
        for t in np.flatnonzero(clamp):
            clamped.setdefault(vias[p[t]].key, float(r[p[t]]))
        dl[clamp] = 0.0

        # proximity term (thin wire -> two cylinders), once per close pair, inside the radius or not
        at = np.flatnonzero(prox)
        s, rr = dist[at], r[p[at]] * r[q[at]]
        s_eff = (s + np.sqrt(np.maximum(s * s - 4 * rr, 0.0))) / 2
        dl[at] -= MU0 * cav.d / _TWO_PI * np.log(s_eff / s)
        dl *= sign[p] * sign[q]

        upper = p != q
        rows += [mine[p], mine[q[upper]]]
        cols += [mine[q], mine[p[upper]]]
        vals += [dl, dl[upper]]

    out = (sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(nv, nv))
           if vals else sp.csr_matrix((nv, nv)))
    out.eliminate_zeros()
    notes = [Note(f"plated hole {key} (r = {r * 1e3:.3g} mm) is larger than the grid's equivalent radius: near-field "
                  "self term clamped at 0", UNVALIDATED) for key, r in clamped.items()]
    return out, notes
