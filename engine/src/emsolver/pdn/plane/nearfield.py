"""Via near-field correction of the plane-pair lattice (spec §5.3).

Lattice. k_geom (mesh.py) is the 5-point Laplacian with unit link weight on full cells, and the static plane pair is
V = µ0 d K⁺ I. On the infinite lattice K⁺ is the Green's function G(m, n); its differences are

    D(m, n) = G(0,0) - G(m,n) = (1/(2π)²) ∫∫_{[-π,π]²} (1 - cos(m x + n y)) / (4 - 2 cos x - 2 cos y) dx dy,

D(1,0) = 1/4, D(1,1) = 1/π, and D -> (1/2π)(ln r + γ + 1.5 ln 2) for r = √(m² + n²) large. lattice_green computes D
exactly (the y integral in closed form, the x integral by quadrature) for |m|, |n| <= EXACT_MAX, cached, and the
asymptote beyond.

Correction. A lattice node looks like a via of radius r_e = h e^(-γ) / (2 √2) ≈ 0.1985 h (Peaceman's well model).
Column p of sys.b spreads its via's current over up to 4 cell centres a around the via's true centre with bilinear
weights w_pa (summing to 1; mesh.py), times σ_p = ViaNode.sign, so the lattice part of columns p, q is
µ0 d σ_p σ_q Σ_a Σ_b w_pa w_qb (G(0,0) - D(Δ_ab)), Δ_ab the cell offset between cell a of p and cell b of q. For via
columns p, q of sys.vias in the same cavity c (plate separation d_c) whose true centres are s_pq <= radius_cells h
apart (to 1e-9 relative), including p = q,

    ΔL_pq = σ_p σ_q µ0 d_c [ -(1/2π) ln(s_eff / h) + Σ_a Σ_b w_pa w_qb D(Δ_ab) - c0 ],   c0 = (1/2π)(γ + 1.5 ln 2),

which replaces the lattice's near field of the pair by the analytic field of two cylinders in a plate pair. For
p != q, s_eff = (s_pq + √(s_pq² - 4 r_p r_q)) / 2, the exact two-cylinder mutual: an isolated pair of equal radii then
has the loop inductance (µ0 d / π) acosh(s / 2r) (with the thin-wire s_pq it would be (µ0 d / π) ln(s / r), +32 % at
s / r = 2.5). Barrels that overlap, s_pq < (r_p + r_q)(1 + 1e-6), are a board error: ValueError naming both vias.
For p = q, and for two columns of one via (same key: a port's node that is also a stitch's, one conductor), s_eff =
r_p: the self term, (µ0 d / 2π) ln(r_e / r) for a via on a cell centre (one node) and µ0 d Σ w w D more off it (the
spread's own lattice self is that much lower). σ_p σ_q: the correction is of the node currents (b i), so a column's
term carries its sign as b does. ΔL -> 0 for large s_pq, where D meets its asymptote; pairs in different cavities get
none. Beyond radius_cells the lattice's own mutual of the two spreads stands: the spreads are centred on the true
positions, so it matches the analytic mutual to O(h² / s²) (their second moments), with no cell-centre quantisation.

Plated holes larger than H_FLOOR_R_MAX (mounting holes: they do not set the h floor) may be larger than r_e: their
self term (and that of other columns of the same hole) is clamped at >= 0, with an UNVALIDATED note.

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

EXACT_MAX = 8  # D(m, n) by quadrature for |m|, |n| <= this; asymptote beyond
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
    """(len(unk), 2) cell (i, j) in cavity k's grid of each of its unknowns `unk`."""
    idx = sys.node_index[k]
    jj, ii = np.nonzero(idx >= 0)
    at = np.empty(len(jj), dtype=np.int64)
    at[idx[jj, ii] - sys.offsets[k]] = np.arange(len(jj))
    pos = at[unk - sys.offsets[k]]
    return np.c_[ii[pos], jj[pos]]


def _spread(sys: PlaneSystem, b: sp.csc_matrix, k: int) -> tuple[np.ndarray, np.ndarray]:
    """(n, 4, 2) cells (i, j) in cavity k's grid and (n, 4) weights (|entries|: each column's entries carry its sign)
    of the n columns of b, all of cavity k; slots past a column's own entries repeat its first cell with weight 0."""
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


def near_correction(sys: PlaneSystem, radius_cells: float = 3.0) -> tuple[sp.csr_matrix, list[Note]]:
    """(V, V) ΔL in H over the via columns of sys (module docstring), symmetric, and a note per plated hole whose
    self term was clamped at 0. ValueError for two vias of one cavity whose barrels overlap."""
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
        cells, w = _spread(sys, b_all[:, mine], k)

        keys = {key: t for t, key in enumerate(dict.fromkeys(v.key for v in vias))}
        key_id = np.array([keys[v.key] for v in vias])
        xy = np.array([v.xy for v in vias], dtype=np.float64)
        r = np.array([v.r for v in vias], dtype=np.float64)
        sign = np.array([v.sign for v in vias], dtype=np.float64)

        # pairs within the radius, and any closer than two barrel radii (overlap check)
        pairs = cKDTree(xy).query_pairs(max(reach, 2 * r.max() * (1 + 1e-6)), output_type="ndarray").reshape(-1, 2)
        p = np.r_[np.arange(len(mine)), pairs[:, 0]]
        q = np.r_[np.arange(len(mine)), pairs[:, 1]]
        same = key_id[p] == key_id[q]
        dist = np.hypot(*(xy[p] - xy[q]).T)
        overlap = np.flatnonzero(~same & (dist < (r[p] + r[q]) * (1 + 1e-6)))
        if len(overlap):
            a, z = p[overlap[0]], q[overlap[0]]
            raise ValueError(f"vias {vias[a].key} and {vias[z].key} overlap in the {cav.upper}/{cav.lower} cavity: "
                             f"centres {dist[overlap[0]] * 1e3:.4g} mm apart, barrel radii {r[a] * 1e3:.4g} + "
                             f"{r[z] * 1e3:.4g} mm (overlapping barrels are a board error)")
        keep = same | (dist <= reach)
        p, q, same, dist = p[keep], q[keep], same[keep], dist[keep]

        s = np.where(same, r[p], (dist + np.sqrt(np.maximum(dist * dist - 4 * r[p] * r[q], 0.0))) / 2)
        off = np.abs(cells[p][:, :, None, :] - cells[q][:, None, :, :])  # (pairs, 4, 4, 2) cell offsets
        m = int(off.max(initial=0))
        table = np.array([[lattice_green(a, z) for z in range(m + 1)] for a in range(m + 1)])
        lattice = (w[p][:, :, None] * w[q][:, None, :] * table[off[..., 0], off[..., 1]]).sum(axis=(1, 2))
        dl = MU0 * cav.d * (-np.log(s / h) / _TWO_PI + lattice - C0_LATTICE)

        clamp = same & (r[p] > H_FLOOR_R_MAX) & (dl < 0)
        for t in np.flatnonzero(clamp):
            clamped.setdefault(vias[p[t]].key, float(r[p[t]]))
        dl[clamp] = 0.0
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
