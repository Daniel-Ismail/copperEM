"""The iterative solve of the local field solve's loop system (design 2026-12-23-plate-field-solve §6): restarted
GMRES and its preconditioners, on peec.py's system (_System: the branch impedances Z = R + j omega L, the loop basis
M; (M^T Z M) J = M^T v).

GMRES (_solve, _cycle): right preconditioned, restarted, classical Gram-Schmidt with a second pass where the first
cancels (DGKS), the true residual taken at each restart. The caller gives the relative residual to reach, the
iteration cap and the cycle's memory (peec.py's RESID_TOL, MAX_ITER, KRYLOV_MB, KRYLOV_MIN); past the cap,
NotConverged.

Preconditioners. "near", the reference: the near-field blocks Z~ of Z (_Precond: the zero-offset coupling of each
column of links through the layers, and each barrel segment's strips; the saddle-point solve P1 = M (M^T Z~ M)^-1 M^T
by a sparse factor of its Schur complement). "two_level" (_TwoLevel): P1 plus a coarse-space correction for the
kernel's long range (its 1 / |k| spectrum), which the near-field blocks leave to the iteration,

    P = P1 + Q (A_c^-1 - COARSE_ALPHA A~_c^-1) Q^T,  Q = W[cotree],  A_c = W^T Z W,  A~_c = W^T Z~ W,

W the coarse space's divergence-free branch currents (_coarse_space), each on one grid layer and split over its
filaments as at DC (1/4, 1/2, 1/4): bilinear stream-function hats of pitch COARSE_K cells (_hats: the curl of a hat
on the present plaquettes, a self-loop link dropped), one function a hole of the copper (_voids: the stream function
1 on the void, falling to 0 over the hats' pitch), and three a pad's self-loops (1, x, y over each pad's links of one
direction), the correction taken on an orthonormal basis of their span (_basis: hats restricted to little copper
can depend on one another). A_c is the Galerkin operator of the same kernels, assembled by the FFT operator
(_galerkin); A~_c the same of the near-field blocks, whose share P1 already holds (COARSE_ALPHA, 0.9 of it, taken
out: the two would count it twice). Both preconditioners solve one system: the two give one L to the residual
(test_preconditioners_agree).

Units: m, ohm and H.
"""

from __future__ import annotations

import itertools
import math
from typing import TYPE_CHECKING

import numpy as np
import scipy.sparse as sp
from scipy import ndimage
from scipy.linalg import lu_factor, lu_solve, solve_triangular
from scipy.sparse import csgraph
from scipy.sparse.linalg import splu

from emsolver.pdn.plane.local.kernels import (
    _irfft2_pruned,
    _rfft2_pruned,
    filament_split,
)

if TYPE_CHECKING:
    from emsolver.pdn.plane.local.peec import _System

COARSE_K = 12  # cells: the coarse stream functions' pitch; measured (Task 4 report, round 2), coarse setup and solve:
#   the p4 window 7.6, 7.1, 7.9 s (59, 65, 73 iterations, 735, 365, 247 functions) at 8, 12, 16; J_SOM240_1's 11.7,
#   10.7, 11.3 s (83, 83, 89 iterations; 1053, 546, 361 functions)
COARSE_ALPHA = 0.9  # the share of the near-field blocks' coarse part the correction takes out; measured (round 2, at
#   COARSE_K): the p4 window's iterations 67, 65, 93 at 0.8, 0.9, 1.0; J_SOM240_1's 86, 83, 146
COARSE_MAX = 2000  # coarse functions at most (a dense complex LU of 2000 takes 0.33 s, of 1000 0.05): the pitch doubles
#   past it
_REORTH = 1 / math.sqrt(2)  # GMRES's second Gram-Schmidt pass, where the first leaves less than this of the vector
_GRAM_TOL = 1e-10  # the coarse functions' Gram eigenvalues kept, of the largest (_basis): those below it are their
#   dependence (rounding: 1e-16 on path_pad_over_own_pour at 0.05 mm, against 5e-4 for its smallest kept)


class NotConverged(RuntimeError):
    """The iterative solve did not reach its residual (peec.RESID_TOL) within its cap (peec.MAX_ITER)."""


# ---- the near-field blocks and their preconditioner

def _near(sysm: _System, blocks: bool = False) -> tuple[sp.csr_matrix, sp.csr_matrix | None]:
    """(Z~^-1, Z~ where blocks, else None) over every branch but the port's: Z~ keeps of Z, for the grid, each column
    of links (the links of every grid layer at one cell and direction: their filaments' R + j omega L at zero offset,
    the layers' coupling through one another and the filaments' own), and for the strips each barrel segment's
    NSTRIP strips; block diagonal."""
    grid, net, om = sysm.grid, sysm.net, sysm.omega
    L, nx, ny = grid.lab.shape
    l0 = sysm.field.l0[sysm.field.kmap]  # (F, F) zero-offset partial inductances
    rows, cols, inv, vals = [], [], [], []
    off = 0
    for mask, idx in ((net.lx, net.ix), (net.ly, net.iy)):
        link = np.full(L * nx * ny, -1, dtype=np.int64)
        link[idx] = np.arange(idx.size)
        link = link.reshape(L, nx * ny)
        code = (mask.reshape(L, nx * ny) * (1 << np.arange(L))[:, None]).sum(axis=0)
        for c in np.unique(code[code > 0]):
            at = np.flatnonzero(code == c)
            lay = [k for k in range(L) if c >> k & 1]
            pl = np.array([3 * k + f for k in lay for f in range(3)])
            blk = np.diag(sysm.r_plane[pl]) + 1j * om * l0[np.ix_(pl, pl)]
            br = np.stack([off + 3 * link[k, at] + f for k in lay for f in range(3)], axis=1)  # (cols, slots)
            rows.append(np.repeat(br, br.shape[1], axis=1).ravel())
            cols.append(np.tile(br, (1, br.shape[1])).ravel())
            inv.append(np.broadcast_to(np.linalg.inv(blk).ravel(), (at.size, blk.size)).ravel())
            if blocks:
                vals.append(np.broadcast_to(blk.ravel(), (at.size, blk.size)).ravel())
        off += 3 * idx.size
    s = net.strips
    for seg in np.unique(s.seg):
        k = np.flatnonzero(s.seg == seg)
        blk = np.diag(sysm.r_strip[k]) + 1j * om * sysm.l_strip[np.ix_(k, k)]
        br = off + k
        rows.append(np.repeat(br, k.size))
        cols.append(np.tile(br, k.size))
        inv.append(np.linalg.inv(blk).ravel())
        if blocks:
            vals.append(blk.ravel())
    nz = net.n_branches - 1
    rows, cols = np.concatenate(rows), np.concatenate(cols)
    zinv = sp.csr_matrix((np.concatenate(inv), (rows, cols)), shape=(nz, nz))
    z = sp.csr_matrix((np.concatenate(vals), (rows, cols)), shape=(nz, nz)) if blocks else None
    return zinv, z


class _Precond:
    """The near-field block preconditioner P = (M^T Z~ M)^-1 (Z~: _near). It is applied in branch space as the
    saddle-point solve [Z~ A^T; A 0] [x; phi] = [E r; 0] (E r: r on the cotree branches; then x = M y and M^T Z~ M y =
    r, y = x on the cotree): Z~ is block diagonal, so the nodes' Schur complement S = A Z~^-1 A^T is sparse; the port's
    branch (impedance 0) a constraint row; one node of each connected part grounded; factored once (splu, K being
    complex symmetric: minimum degree on K^T + K, symmetric mode, a pivot off the diagonal only where the diagonal is
    below a tenth of its column. Measured: on the p4 window half COLAMD's fill, 3.1 M entries against 6.2 M, a solve
    13 ms against 22; on J_SOM240_1's 2.7 M against 5.8 M, 13 ms against 21, factored in 0.22 s against 0.42 (2.2 s
    without symmetric mode); the residual of a solve 8e-11 in each)."""

    def __init__(self, sysm: _System, blocks: bool = False):
        net, loops = sysm.net, sysm.loops
        nz = net.n_branches - 1
        self.zinv, self.z = _near(sysm, blocks)  # Z~ itself kept where blocks (the two-level's At_c)
        pos = loops.pos
        tail, head = pos[net.tail[:-1]], pos[net.head[:-1]]
        a = sp.csr_matrix((np.concatenate([np.ones(nz), -np.ones(nz)]),
                           (np.concatenate([tail, head]), np.concatenate([np.arange(nz)] * 2))), shape=(loops.nn, nz))
        self.a, self.at = a, a.T.tocsr()
        schur = (a @ self.zinv @ self.at).tocsc()
        keep = np.ones(loops.nn, dtype=bool)
        keep[loops.roots] = False
        self.keep = np.flatnonzero(keep)
        ap = np.zeros(loops.nn)
        ap[pos[net.tail[-1]]] += 1.0
        ap[pos[net.head[-1]]] -= 1.0
        apk = sp.csc_matrix(ap[self.keep][:, None])
        k = sp.bmat([[schur[self.keep][:, self.keep], -apk], [-apk.T, None]], format="csc")
        del schur
        self._lu = splu(k, permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.1, options={"SymmetricMode": True})
        self.loops = loops

    def apply(self, r: np.ndarray) -> np.ndarray:
        """The branch currents x = M P r of loop-space r (P r = x on the cotree)."""
        loops = self.loops
        s = np.zeros(loops.nb, dtype=complex)
        s[loops.cot] = r
        return self.apply_branches(s)

    def apply_branches(self, s: np.ndarray) -> np.ndarray:
        """apply(r) from s = E r, r on the cotree branches (0 on the tree)."""
        loops = self.loops
        u = self.zinv @ s[:-1]
        rhs = np.concatenate([(self.a @ u)[self.keep], [-s[-1]]])
        sol = self._lu.solve(rhs)
        phi = np.zeros(loops.nn, dtype=complex)
        phi[self.keep] = sol[:-1]
        x = np.empty(loops.nb, dtype=complex)
        x[:-1] = u - self.zinv @ (self.at @ phi)
        x[-1] = sol[-1]
        return x


# ---- the coarse space and the two-level preconditioner

_W_F = filament_split(1.0)[1]  # a link's current over its three filaments as its DC split (t/4, t/2, t/4 of t)


def _hats(n: int, k: int) -> sp.csr_matrix:
    """(n, m): the piecewise-linear hats of pitch k on points 0 .. n - 1 (hat a 1 at a k, 0 from (a +- 1) k), those
    with no support left out."""
    i = np.arange(n)
    q, f = np.divmod(i, k)
    w = f / k
    h = sp.csc_matrix((np.concatenate([1 - w, w]), (np.concatenate([i, i]), np.concatenate([q, q + 1]))),
                      shape=(n, (n - 1) // k + 2))
    h.eliminate_zeros()
    return h[:, np.flatnonzero(h.getnnz(axis=0))].tocsr()


def _curl(nx: int, ny: int) -> tuple[sp.csr_matrix, sp.csr_matrix]:
    """The link currents of a stream function psi on the plaquettes of an (nx, ny) cell grid (plaquette (i, j) the
    square of cells (i, j), (i + 1, j), (i, j + 1), (i + 1, j + 1)), (cells, plaquettes) each: the x-link from cell
    (i, j) carries psi(i, j) - psi(i, j - 1), the y-link from it psi(i - 1, j) - psi(i, j) (psi 0 off the
    plaquettes); each plaquette's own psi a loop round it, counter-clockwise, so any psi is divergence-free."""
    px, py = nx - 1, ny - 1
    pi, pj = np.divmod(np.arange(px * py), py)
    col = np.arange(px * py)
    ones = np.concatenate([np.ones(px * py), -np.ones(px * py)])
    dx = sp.csr_matrix((ones, (np.concatenate([pi * ny + pj, pi * ny + pj + 1]), np.concatenate([col, col]))),
                       shape=(nx * ny, px * py))
    dy = sp.csr_matrix((ones, (np.concatenate([(pi + 1) * ny + pj, pi * ny + pj]), np.concatenate([col, col]))),
                       shape=(nx * ny, px * py))
    return dx, dy


def _voids(lx: np.ndarray, ly: np.ndarray) -> tuple[np.ndarray, int]:
    """The plaquettes of one grid layer (lx, ly: its links, (nx, ny) each) by void: the plaquettes a missing link
    borders joined across it, those on the grid's edge to an outer one: (each plaquette's void, -1 for one whose
    four links are all there (present) and for those joined to the outer one; the voids' count)."""
    nx, ny = lx.shape
    px, py = nx - 1, ny - 1
    outer = px * py
    i, j = np.nonzero(~lx[:px, :])
    a = [np.where(j >= 1, i * py + j - 1, outer), np.where(j < py, i * py + j, outer)]
    i, j = np.nonzero(~ly[:, :py])
    b = [np.where(i >= 1, (i - 1) * py + j, outer), np.where(i < px, i * py + j, outer)]
    u, v = np.concatenate([a[0], b[0]]), np.concatenate([a[1], b[1]])
    absent = np.zeros(px * py + 1, dtype=bool)
    absent[u] = absent[v] = True
    m = sp.coo_matrix((np.ones(u.size), (u, v)), shape=(px * py + 1, px * py + 1))
    _, comp = csgraph.connected_components(m, directed=False)
    lab = np.where(absent & (comp != comp[outer]), comp, -1)[:outer]
    keys = np.unique(lab[lab >= 0])
    void = np.full(outer, -1, dtype=np.int64)
    void[lab >= 0] = np.searchsorted(keys, lab[lab >= 0])
    return void, int(keys.size)


def _coarse(sysm: _System, k: int) -> tuple[sp.csc_matrix, sp.csc_matrix, np.ndarray]:
    """The coarse space: link currents (CX (x-links, n), CY (y-links, n)) of n divergence-free functions, each on one
    grid layer (lay, (n,)), each link's current over its filaments as _W_F. Three kinds:
    - stream-function hats: on each layer, the bilinear hats of pitch k (cells) as stream functions (_curl) on the
      plaquettes whose four links are there, 0 elsewhere (so no current on a link that is not there);
    - holes: for each void of a layer (_voids) not joined to the grid's edge, the stream function 1 on it, falling
      as 1 - d / k with the distance d (plaquettes) from it over the present plaquettes, 0 on the other voids: the
      current round the hole that no hat holds;
    - pads: the links inside one node (a pad's cells, merged: each such link a loop of its own), on each layer and
      direction, currents 1, x - x_mean, y - y_mean over them, orthonormalised.
    The hats and holes carry nothing on links inside a node (those are the pads' functions). Functions with no
    current are left out."""
    grid, net = sysm.grid, sysm.net
    L, nx, ny = grid.lab.shape
    nxy = nx * ny
    nlx, nly = net.ix.size, net.iy.size
    mid = (3 * np.arange(nlx) + 1, 3 * (nlx + np.arange(nly)) + 1)
    own = [net.tail[m] == net.head[m] for m in mid]  # links inside one node
    lay_l = (net.ix // nxy, net.iy // nxy)
    cell_l = (net.ix % nxy, net.iy % nxy)
    cx, cy, lay = [], [], []
    if nx > 1 and ny > 1:
        dx, dy = _curl(nx, ny)
        px, py = nx - 1, ny - 1
        hat = sp.kron(_hats(px, k), _hats(py, k), format="csr")  # (plaquettes, hats)
        ii, jj = np.divmod(np.arange(px * py), py)
        for l in range(L):
            lx, ly = net.lx[l], net.ly[l]
            here = (lx[:-1, :-1] & lx[:-1, 1:] & ly[:-1, :-1] & ly[1:, :-1]).ravel()
            psi = [sp.diags(here.astype(float)) @ hat]
            void, n_void = _voids(lx, ly)
            if n_void:
                d_of = ndimage.distance_transform_edt
                cols = []
                for v in range(n_void):
                    at = np.flatnonzero(void == v)
                    i0, i1 = max(0, ii[at].min() - k - 1), min(px, ii[at].max() + k + 2)
                    j0, j1 = max(0, jj[at].min() - k - 1), min(py, jj[at].max() + k + 2)
                    on = np.zeros((i1 - i0, j1 - j0), dtype=bool)
                    on[ii[at] - i0, jj[at] - j0] = True
                    f = np.clip(1.0 - d_of(~on) / k, 0.0, 1.0)
                    box_here = here.reshape(px, py)[i0:i1, j0:j1]
                    f[~box_here & ~on] = 0.0
                    bi, bj = np.nonzero(f)
                    cols.append(sp.csc_matrix((f[bi, bj], ((bi + i0) * py + bj + j0, np.zeros(bi.size, dtype=int))),
                                              shape=(px * py, 1)))
                psi.append(sp.hstack(cols, format="csr"))
            psi = sp.hstack(psi, format="csr")
            for d, (dm, store) in enumerate(((dx, cx), (dy, cy))):
                sel = np.flatnonzero(lay_l[d] == l)
                c = sp.csr_matrix((lay_l[d].size, psi.shape[1]))
                if sel.size:
                    rows = (sp.diags((~own[d][sel]).astype(float)) @ (dm[cell_l[d][sel]] @ psi)).tocoo()
                    c = sp.csr_matrix((rows.data, (sel[rows.row], rows.col)), shape=c.shape)
                store.append(c)
            lay.append(np.full(psi.shape[1], l))
    # pads: per node, layer and direction, 1, x - x_mean, y - y_mean over the links inside it
    for d in range(2):
        sel = np.flatnonzero(own[d])
        if not sel.size:
            continue
        node = net.tail[mid[d][sel]]
        key = node * L + lay_l[d][sel]
        order = np.argsort(key, kind="stable")
        sel, key = sel[order], key[order]
        cuts = np.flatnonzero(np.diff(key)) + 1
        rows, cols, vals, lays = [], [], [], []
        n0 = 0
        for grp in np.split(sel, cuts):
            ci, cj = np.divmod(cell_l[d][grp], ny)
            b = np.column_stack([np.ones(grp.size), ci - ci.mean(), cj - cj.mean()])
            u, sv, _ = np.linalg.svd(b, full_matrices=False)
            q = u[:, sv > 1e-6 * sv[0]]
            rows.append(np.repeat(grp, q.shape[1]))
            cols.append(n0 + np.tile(np.arange(q.shape[1]), grp.size))
            vals.append(q.ravel())
            lays.append(np.full(q.shape[1], lay_l[d][grp[0]]))
            n0 += q.shape[1]
        c = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                          shape=(lay_l[d].size, n0))
        z = sp.csr_matrix((lay_l[1 - d].size, n0))
        (cx if d == 0 else cy).append(c)
        (cy if d == 0 else cx).append(z)
        lay.append(np.concatenate(lays))
    if not lay:
        return sp.csc_matrix((nlx, 0)), sp.csc_matrix((nly, 0)), np.zeros(0, dtype=np.int64)
    cx, cy, lay = sp.hstack(cx, format="csc"), sp.hstack(cy, format="csc"), np.concatenate(lay)
    cx.eliminate_zeros()
    cy.eliminate_zeros()
    keep = np.flatnonzero(cx.getnnz(axis=0) + cy.getnnz(axis=0))
    return cx[:, keep], cy[:, keep], lay[keep]


def _coarse_space(sysm: _System) -> tuple[sp.csc_matrix, sp.csc_matrix, np.ndarray, int]:
    """_coarse at COARSE_K, the pitch doubled while it gives more than COARSE_MAX functions: (CX, CY, lay, k)."""
    k = COARSE_K
    while True:
        cx, cy, lay = _coarse(sysm, k)
        if lay.size <= COARSE_MAX or k >= max(sysm.grid.nx, sysm.grid.ny):
            return cx, cy, lay, k
        k *= 2


def _galerkin(sysm: _System, cx: sp.csc_matrix, cy: sp.csc_matrix, lay: np.ndarray) -> np.ndarray:
    """W^T Z W (n, n) of the coarse functions (W: _coarse's link currents over the filaments as _W_F): their
    resistance W^T R W (sparse, exact) and j omega their partial inductance W^T L W = sum over the directions and the
    layers l, m of C_l^T K_lm C_m, K_lm the link-level kernel (the sum over the filaments a, b of _W_F[a] _W_F[b]
    times the kernel of planes 3 l + a, 3 m + b; its spectrum from _GridField's), applied by FFT to the functions a
    batch at a time: one transform each, one back per target layer m >= l (the blocks m < l by symmetry). The
    transforms are taken in single precision (about 2e-7 of the largest entry): the coarse operator is the
    preconditioner's, never the solve's, and single precision halves its cost."""
    grid, field = sysm.grid, sysm.field
    L, nx, ny = grid.lab.shape
    nxy = nx * ny
    n = lay.size
    fs = field._fs
    nb1 = fs[1] // 2 + 1
    wf = _W_F
    r = sysm.r_plane.reshape(L, 3) @ (wf ** 2)  # a link's resistance with its current split as _W_F
    out = np.zeros((n, n), dtype=complex)
    batch = int(max(1, min(n, 32e6 // (16 * fs[0] * nb1))))  # about 32 MB of spectra a batch
    w = field.workers()
    for d, (c, idx) in enumerate(((cx, sysm.net.ix), (cy, sysm.net.iy))):
        c = c.tocsc()
        ll, cell = idx // nxy, idx % nxy
        ci, cj = np.divmod(cell, ny)
        out += (c.T @ sp.diags(r[ll]) @ c).toarray()
        h = field._h[d]  # (bins, kinds)
        spec = np.zeros((L, L, field._nb))
        for a, b in itertools.product(range(L), repeat=2):
            for i, j in itertools.product(range(3), repeat=2):
                spec[a, b] += wf[i] * wf[j] * h[:, field.kmap[3 * a + i, 3 * b + j]]
        spec = spec.astype(np.float32).reshape(L, L, fs[0], nb1)
        coo = c.tocoo()
        test = []  # (n, cells) per layer m: each function's link currents on m, at the links' cells
        for m in range(L):
            on = ll[coo.row] == m
            test.append(sp.csr_matrix((coo.data[on], (coo.col[on], cell[coo.row[on]])), shape=(n, nxy)))
        lf = np.zeros((n, n))
        for src in range(L):
            cols = np.flatnonzero(lay == src)
            for b0 in range(0, cols.size, batch):
                cs = cols[b0:b0 + batch]
                blk = c[:, cs].tocoo()
                if blk.nnz == 0:
                    continue
                planes = np.zeros((cs.size, nx, fs[1]), dtype=np.float32)
                planes[blk.col, ci[blk.row], cj[blk.row]] = blk.data
                f_in = _rfft2_pruned(planes, fs, w)
                del planes
                for m in range(src, L):
                    if test[m].nnz:
                        v = _irfft2_pruned(f_in * spec[m, src], fs, (nx, ny), w)
                        lf[:, cs] += test[m] @ v.reshape(cs.size, nxy).T
        low = lay[:, None] < lay[None, :]
        lf[low] = lf.T[low]
        out += 1j * sysm.omega * lf
    return out


def _basis(cx: sp.csc_matrix, cy: sp.csc_matrix) -> np.ndarray:
    """T (n, r): an orthonormal basis W T of the coarse space span W (W: the functions' link currents cx, cy over the
    filaments as _W_F), from the eigenvectors of the Gram matrix W^T W whose eigenvalues pass _GRAM_TOL of the
    largest, each scaled by its eigenvalue^-1/2. The hats restricted to the copper can coincide or depend on one
    another where little copper lies under several of them (path_pad_over_own_pour at 0.05 mm: two hats on the one
    plaquette of a via disc's sliver past its pad carry the same three link currents), and the Galerkin operator of
    dependent functions is singular; that of a basis of the same span is the same correction, Q T (T^T A_c T)^-1
    T^T Q^T = Q A_c^-1 Q^T where the functions are independent."""
    gram = (cx.T @ cx + cy.T @ cy).toarray() * float(_W_F @ _W_F)
    ev, v = np.linalg.eigh(gram)
    keep = ev > _GRAM_TOL * ev[-1]
    return v[:, keep] / np.sqrt(ev[keep])


class _TwoLevel:
    """The two-level preconditioner: the near-field blocks' P1 (_Precond) and a Galerkin coarse correction,
    P = P1 + Q (A_c^-1 - COARSE_ALPHA At_c^-1) Q^T, Q = W[cot] the coarse functions' loop currents (W = M Q: they are
    divergence-free), A_c = Q^T A Q = W^T Z W (_galerkin: the full kernels) and At_c = W^T Z~ W the same of the
    near-field blocks (_near), whose loop-space inverse P1 is. P1 alone over-weights the smooth, long-range modes (it
    leaves out the kernel's far part: the Ritz values of P1 A reach about 100 on the p4 window, on layer-balanced
    sheet currents), and adding A_c^-1 cannot take that back; the difference replaces P1's coarse part (the share
    COARSE_ALPHA of At_c^-1) by the exact one, one matvec an iteration. The coarse functions: _coarse_space, the
    correction taken on an orthonormal basis of their span (_basis; coarse: its size)."""

    def __init__(self, sysm: _System, near: _Precond):
        self.near = near
        self.loops = sysm.loops
        cx, cy, lay, self.k = _coarse_space(sysm)
        self._n = lay.size
        self.coarse = 0
        self._cx, self._cy = cx.tocsr(), cy.tocsr()
        self._cxt, self._cyt = cx.T.tocsr(), cy.T.tocsr()
        self._nlx, self._nly = cx.shape[0], cy.shape[0]
        z = near.z if near.z is not None else _near(sysm, True)[1]
        near.z = None
        if not self._n:
            return
        self._t = _basis(cx, cy)
        self.coarse = self._t.shape[1]
        ac = _galerkin(sysm, cx, cy, lay)
        wz = self.w[:-1]
        at = (wz.T @ (z @ wz)).toarray()
        del z, wz
        t = self._t
        ac, at = t.T @ ac @ t, t.T @ at @ t
        self._lu, self._lut = lu_factor(ac, check_finite=False), lu_factor(at, check_finite=False)

    @property
    def w(self) -> sp.csr_matrix:
        """W (branches, coarse functions): the coarse functions' branch currents."""
        wf = sp.csr_matrix(_W_F[:, None])
        rest = self.loops.nb - 3 * (self._nlx + self._nly)
        return sp.vstack([sp.kron(self._cx, wf), sp.kron(self._cy, wf), sp.csr_matrix((rest, self._n))],
                         format="csr")

    def apply(self, r: np.ndarray) -> np.ndarray:
        """The branch currents x = M P r of loop-space r: P1's, and the correction's W y (y the coarse solve of
        W^T s, s = E r: r on the cotree branches)."""
        s = np.zeros(self.loops.nb, dtype=complex)
        s[self.loops.cot] = r
        x = self.near.apply_branches(s)
        if self.coarse:
            a, b = 3 * self._nlx, 3 * (self._nlx + self._nly)
            rc = self._t.T @ (self._cxt @ (s[:a].reshape(-1, 3) @ _W_F) + self._cyt @ (s[a:b].reshape(-1, 3) @ _W_F))
            y = lu_solve(self._lu, rc, check_finite=False) - COARSE_ALPHA * lu_solve(self._lut, rc, check_finite=False)
            y = self._t @ y
            x[:a] += ((self._cx @ y)[:, None] * _W_F).ravel()
            x[a:b] += ((self._cy @ y)[:, None] * _W_F).ravel()
        return x


# ---- GMRES

def _cycle(sysm: _System, pre: _Precond | _TwoLevel, r: np.ndarray, m: int, done: int, tol: float,
           max_iter: int):
    """One cycle of right-preconditioned GMRES (Saad and Schultz, SIAM J. Sci. Stat. Comput. 7(3), 1986) from the
    residual r, at most m Arnoldi steps (classical Gram-Schmidt, a second pass where the first leaves less than
    _REORTH of the vector: J. W. Daniel, W. B. Gragg, L. Kaufman and G. W. Stewart, Math. Comp. 30(136), 1976),
    stopping at the absolute residual tol, done + the steps at most max_iter: (the branch currents of the correction,
    P V y, the steps taken, the estimated residual)."""
    n = r.size
    beta0 = float(np.linalg.norm(r))
    v = np.empty((m + 1, n), dtype=complex)
    v[0] = r / beta0
    hh = np.zeros((m + 1, m), dtype=complex)
    cs, sn = np.zeros(m, dtype=complex), np.zeros(m, dtype=complex)
    gg = np.zeros(m + 1, dtype=complex)
    gg[0] = beta0
    res, j = beta0, 0
    for j in range(m):
        if done + j >= max_iter:
            j -= 1
            break
        w = sysm.matvec(pre.apply(v[j]))
        w0 = float(np.linalg.norm(w))
        h = (v[:j + 1] @ w.conj()).conj()  # V^H w, without a conjugated copy of V
        w -= v[:j + 1].T @ h
        beta = float(np.linalg.norm(w))
        if beta < _REORTH * w0:  # the DGKS test: a second pass where the first cancelled much of w
            h2 = (v[:j + 1] @ w.conj()).conj()
            w -= v[:j + 1].T @ h2
            h += h2
            beta = float(np.linalg.norm(w))
        col = np.concatenate([h, [beta]])
        for i in range(j):  # the earlier rotations
            a, b = col[i], col[i + 1]
            col[i], col[i + 1] = np.conj(cs[i]) * a + np.conj(sn[i]) * b, -sn[i] * a + cs[i] * b
        a, b = col[j], col[j + 1]
        rr = math.hypot(abs(a), abs(b))
        cs[j], sn[j] = (a / rr, b / rr) if rr > 0 else (1.0, 0.0)
        col[j], col[j + 1] = rr, 0.0
        gg[j], gg[j + 1] = np.conj(cs[j]) * gg[j], -sn[j] * gg[j]
        hh[:j + 2, j] = col
        res = abs(gg[j + 1])
        if res <= tol or beta == 0.0:
            break
        v[j + 1] = w / beta
    k = j + 1
    if k == 0:
        return np.zeros(sysm.loops.nb, dtype=complex), 0, beta0
    y = solve_triangular(hh[:k, :k], gg[:k])
    return pre.apply(y @ v[:k]), k, float(res)


def _solve(sysm: _System, pre: _Precond | _TwoLevel, tol: float, max_iter: int, krylov_mb: float,
           krylov_min: int) -> tuple[complex, int, float]:
    """M^T Z M J = e_port (the port's loop driven by 1 V) by restarted right-preconditioned GMRES from J = 0, to the
    relative residual tol (b has norm 1): (the port's current, iterations, the true final residual). A cycle keeps at
    most krylov_mb MB of Arnoldi vectors (at least krylov_min of them); each restart takes the true residual.
    NotConverged past max_iter iterations."""
    n = sysm.loops.n
    m = int(min(max_iter, max(krylov_min, krylov_mb * 1e6 // (16 * n))))
    b = np.zeros(n, dtype=complex)
    b[-1] = 1.0  # b = M^T v: the port's loop (the last cotree branch) holds the 1 V source
    x = np.zeros(sysm.loops.nb, dtype=complex)  # branch currents M J
    r, its, res = b, 0, 1.0
    while its < max_iter:
        dx, k, _ = _cycle(sysm, pre, r, m, its, tol, max_iter)
        x += dx
        its += k
        r = b - sysm.matvec(x)
        res = float(np.linalg.norm(r))
        if res <= tol or k == 0:
            break
    if res > tol:
        raise NotConverged(f"field solve: relative residual {res:.3g} after {its} iterations, not {tol:g}")
    return complex(x[-1]), its, res
