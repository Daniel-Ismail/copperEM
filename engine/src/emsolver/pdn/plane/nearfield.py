"""Via near-field correction of the plane-pair lattice (spec §5.3).

Lattice. k_geom (mesh.py) is the 5-point Laplacian with unit link weight on full cells, and the static plane pair is
V = µ0 d K⁺ I. On the infinite lattice K⁺ is the Green's function G(m, n); its differences are

    D(m, n) = G(0,0) - G(m,n) = (1/(2π)²) ∫∫_{[-π,π]²} (1 - cos(m x + n y)) / (4 - 2 cos x - 2 cos y) dx dy,

D(1,0) = 1/4, D(1,1) = 1/π, and D -> (1/2π)(ln r + γ + 1.5 ln 2) for r = √(m² + n²) large. lattice_green computes D
exactly (the y integral in closed form, the x integral by quadrature) for |m|, |n| <= EXACT_MAX, cached, and the
asymptote beyond.

Correction. A lattice node looks like a via of radius r_e = h e^(-γ) / (2 √2) ≈ 0.1985 h (Peaceman's well model);
vias in one cell share a node. For via columns p, q of sys.vias in the same cavity c (plate separation d_c) whose
nodes' cells are Δ = (Δi, Δj) apart with |Δ| <= radius_cells, including Δ = 0 and p = q,

    ΔL_pq = σ_p σ_q µ0 d_c [ -(1/2π) ln(s_pq / h) + D(Δ) - c0 ],   c0 = (1/2π)(γ + 1.5 ln 2),

which replaces the lattice's near field of the pair by the analytic field of line currents in a plate pair: the true
centre spacing s_pq for p != q, the barrel radius s_pp = r_p for the self term, which is then (µ0 d / 2π) ln(r_e / r).
Two columns of one via (same key: a port's node that is also a stitch's) are one conductor, p = q. s_pq is at least
the larger barrel radius (coincident or overlapping barrels are one conductor too). σ_p is ViaNode.sign: the
correction is of the node currents (b i), so a column's term carries its sign as b does. ΔL -> 0 for large |Δ|,
where D meets its asymptote; pairs in different cavities get none. Beyond radius_cells the lattice's own mutual
stands, between cell centres: there a via's offset in its cell (up to h/√2) is not corrected.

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


def near_correction(sys: PlaneSystem, radius_cells: float = 3.0) -> tuple[sp.csr_matrix, list[Note]]:
    """(V, V) ΔL in H over the via columns of sys (module docstring), symmetric, and a note per plated hole whose
    self term was clamped at 0."""
    nv = len(sys.vias)
    rows: list[np.ndarray] = []
    cols: list[np.ndarray] = []
    vals: list[np.ndarray] = []
    clamped: dict[str, float] = {}
    h = sys.h
    for k in sorted({v.cavity for v in sys.vias}):
        mine = np.array([c for c, v in enumerate(sys.vias) if v.cavity == k], dtype=np.int64)
        vias = [sys.vias[c] for c in mine]
        cell = _cells(sys, np.array([sys.node_of[(v.key, k)] for v in vias], dtype=np.int64), k)
        pairs = cKDTree(cell).query_pairs(radius_cells + 1e-9, output_type="ndarray").reshape(-1, 2)
        p = np.r_[np.arange(len(mine)), pairs[:, 0]]
        q = np.r_[np.arange(len(mine)), pairs[:, 1]]

        keys = {key: t for t, key in enumerate(dict.fromkeys(v.key for v in vias))}
        key_id = np.array([keys[v.key] for v in vias])
        xy = np.array([v.xy for v in vias], dtype=np.float64)
        r = np.array([v.r for v in vias], dtype=np.float64)
        sign = np.array([v.sign for v in vias], dtype=np.float64)

        same = key_id[p] == key_id[q]
        s = np.where(same, r[p], np.maximum(np.hypot(*(xy[p] - xy[q]).T), np.maximum(r[p], r[q])))
        off = np.abs(cell[p] - cell[q])
        uniq, inv = np.unique(np.sort(off, axis=1), axis=0, return_inverse=True)
        green = np.array([lattice_green(a, b) for a, b in uniq])[inv.ravel()]
        dl = MU0 * sys.cavities[k].d * (-np.log(s / h) / _TWO_PI + green - C0_LATTICE)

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
