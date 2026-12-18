"""Direct complex solve of the plane system at one frequency (spec §5.1-§5.3): the reference that the modal sweep, the
port networks and the validation cases are checked against.

Materials, per cavity c at f > 0 (w = 2 pi f):
- full_zs=True (spec §5.1): Z'_c = j w mu0 d_c + Z_s(t_upper) + Z_s(t_lower) (physics.z_series, plates of RHO_CU_20)
  and Y'_c = j w eps0 eps_r,c eps_scale (1 - j tan_d,c) / d_c.
- full_zs=False: the legacy model's (cavity.py's default): ideal plates in the series term, Z'_c = j w mu0 d_c, the
  plates' loss folded into the wavenumber instead, Y'_c = j w eps0 eps_r,c eps_scale (1 - j (tan_d,c + delta_s / d_c))
  / d_c with delta_s = min(the skin depth of RHO_CU_20, the thinner plate), as cavity._k2 with CavityPlane.t_cu the
  thinner plate (pdn.run.find_plane sets it so). The same Z' and k^2 = -Z' Y' as cavity.z_cavity / transfer_map, so
  validation case 1 compares the discretisation alone.

System (mesh.py; ruling R7.1). Y0 = diag(Y'_c d_c c_geom) + diag(1 / Z'_c) k_geom, each unknown with its cavity's
(cavity_of; c_geom carries 1 / d_c, k_geom links one part only). A stitch run carries its own current I_r, so the runs
stay unknowns of an augmented sparse system in (V, I_r), V the cavity voltage per unknown:

    [ Y0     -U             ] [ V   ]   [ J   ]
    [ U^T    j w (D + Λ_rr) ] [ I_r ] = [ E_r ],

U = b run_cols (the runs' summed columns of b), D = diag(run_l). The first block row is KCL (cell currents J; each run's
current enters its nodes as b_j I_r, as the couplings' u do), the second each run's KVL u_r^T V + j w (L_r I_r + its
nodes' ΔL terms) = E_r. Eliminating I_r with Λ = 0 gives the couplings stamp Y0 + U diag(1 / run_l) U^T / (j w) back
exactly.

- z_cells_direct: J = the current distributions in the columns of inj (each its own excitation), Λ = 0, E_r = 0; the
  result is inj^T V: any distribution, with no near-field correction (cell sources are not vias).
- z_vias_direct: the near-field correction ΔL (nearfield.near_correction: H, in b's signed column space, port and
  stitch columns) corrects each column's voltage by j w ΔL i (full_zs: ΔL scaled by Z'_c / (j w mu0 d_c), ruling R7.5),
  i the column currents: a port column carries its port's
  current I_p, a stitch column its run's I_r (run_cols: column -> run; a node of no run carries none). With B_p b's
  port columns (the first Vp: ports come first), Λ_rr = run_cols^T ΔL run_cols, Λ_rp = run_cols^T ΔL[:, :Vp]
  (= Λ_pr^T) and Λ_pp = ΔL[:Vp, :Vp]: J = B_p I_p, E_r = -j w Λ_rp I_p and the port voltages are
  v_p = B_p^T V + j w (Λ_pp I_p + Λ_pr I_r). ΔL is in henries (it carries µ0 d_c): j w ΔL is added as it is. The result
  is the (Vp, Vp) impedance between the port columns (port_plate_l is not in it: it belongs to the branch).

Constant modes. On each connected set of unknowns of k_geom (a part, mostly) Y0 is a Laplacian plus the small shunt
diagonal: at 100 kHz a cell's shunt admittance is ~10^-11 of its links, and a plain LU solve leaves an error of 10^-5
to 10^-3 of the plane-capacitance (constant) mode in the result (measured, h 1 to 0.09 mm), the same in every row of a
column: ohms against the mOhm of spreading, and Z - 1 / (Y' A) meaningless. The solve takes those modes out exactly.
With E the indicator columns of the connected sets and G = U^T E (each run's signs per set: integers), the near-null
space of the system is Q = [E N; 0], N a basis of the null space of G: per set its constant, and sets that runs tie
(two cavities stitched) at one constant with the runs' signs (constants per group of sets joined by runs, from the
SVD of that group's rows of G). A Q = [Y_C E N; 0] exactly (Y_C = diag(Y'_c d_c c_geom); k_geom E = 0, G N = 0), so
with α = (N^T D N)^-1 N^T E^T J (D = E^T Y_C E, the shunt admittance per set) the right-hand side less A Q α has no
constant part and its solution x_p is small (spreading, not plane capacitance); x_p is projected onto
Q^T A x_p = N^T E^T Y_C x_p = 0 (it holds exactly; removing the LU error along the near-null modes), and
x = Q α + x_p. Exact algebra at any frequency: it leaves the constant modes as exact as Y' itself. One splu per
frequency, the excitations solved in blocks of RHS_BLOCK columns.

Units: SI (m, H, F, ohm, Hz).
"""

from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np
import scipy.sparse as sp
from scipy.sparse.csgraph import connected_components
from scipy.linalg import null_space
from scipy.sparse.linalg import splu

from ...constants import MU0, RHO_CU_20
from .mesh import PlaneSystem
from .nearfield import near_correction
from .physics import y_shunt, z_series, z_surface

RHS_BLOCK = 64  # excitations per triangular solve: bounds the dense (N + R) x block right-hand side
PERMC = "MMD_AT_PLUS_A"  # fill-reducing ordering of A + A^T: the systems are structurally symmetric


def _materials(sys: PlaneSystem, f: float, eps_scale: float, full_zs: bool) -> tuple[np.ndarray, np.ndarray]:
    """(Z'_c, Y'_c d_c) per cavity of sys at f (Hz, > 0): the series impedance per square (ohm) and the shunt
    admittance per unit c_geom (module docstring)."""
    if not f > 0:
        raise ValueError(f"plane direct solve: frequency must be > 0 Hz, got {f!r}")
    fa = np.array([float(f)])
    zp = np.empty(len(sys.cavities), dtype=np.complex128)
    yd = np.empty(len(sys.cavities), dtype=np.complex128)
    for k, c in enumerate(sys.cavities):
        if full_zs:
            zp[k] = z_series(fa, c.d, z_surface(fa, RHO_CU_20, c.t_upper), z_surface(fa, RHO_CU_20, c.t_lower))[0]
            loss = c.tan_d
        else:  # cavity._k2: the skin depth capped at the plate thickness, as a loss tangent delta_s / d
            zp[k] = 1j * 2 * math.pi * f * MU0 * c.d
            delta_s = min(math.sqrt(RHO_CU_20 / (math.pi * max(f, 1.0) * MU0)), min(c.t_upper, c.t_lower))
            loss = c.tan_d + delta_s / c.d
        yd[k] = y_shunt(fa, c.eps_r * eps_scale, loss, 1.0)[0]  # Y' d: c_geom carries the 1 / d
    return zp, yd


def _constant_modes(k_geom: sp.spmatrix, u: sp.spmatrix) -> tuple[sp.csr_matrix, sp.csr_matrix]:
    """(E, N): the indicator columns (N_unk, n_set) of the connected sets of k_geom, and a basis (n_set, n_mode) of
    the null space of G = u^T E (module docstring): an identity column per set no run touches, the SVD null space of
    the rows of each group of sets that runs join."""
    n_set, label = connected_components(k_geom, directed=False)
    e = sp.csr_matrix((np.ones(len(label)), (np.arange(len(label)), label)), shape=(len(label), n_set))
    g = (u.T @ e).tocsc()
    g.data = np.rint(g.data)  # each node puts its sign (its weights sum to 1) on its own set
    g.eliminate_zeros()
    touched = np.diff(g.indptr) > 0
    _, group = connected_components(g.T @ g, directed=False)
    rows, cols, vals = [np.flatnonzero(~touched)], [np.arange((~touched).sum())], [np.ones((~touched).sum())]
    n_mode = len(cols[0])
    for grp in np.unique(group[touched]):
        sets = np.flatnonzero(group == grp)
        block = g[:, sets]
        block = np.unique(block[np.diff(block.tocsr().indptr) > 0].toarray(), axis=0)
        basis = null_space(block)
        r, c = np.nonzero(basis)
        rows.append(sets[r])
        cols.append(n_mode + c)
        vals.append(basis[r, c])
        n_mode += basis.shape[1]
    null = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(n_set, n_mode))
    return e, null


def _factor(sys: PlaneSystem, f: float, eps_scale: float, full_zs: bool,
            lam_rr: sp.spmatrix | None = None) -> Callable[[np.ndarray], np.ndarray]:
    """The augmented system of sys at f (module docstring; Λ_rr = lam_rr, None: 0) factorised once, as a function of
    a dense (N + R, k) right-hand side [J; E_r] returning [V; I_r], constant modes taken out exactly."""
    w = 2 * math.pi * f
    zp, yd = _materials(sys, f, eps_scale, full_zs)
    n_unk = len(sys.c_geom)
    y_c = yd[sys.cavity_of] * sys.c_geom
    y0 = sp.diags(y_c) + sp.diags(1.0 / zp[sys.cavity_of]) @ sys.k_geom
    u = (sys.b @ sys.run_cols).tocsc()
    m = sp.diags(sys.run_l) if lam_rr is None else sp.diags(sys.run_l) + lam_rr
    lu = splu(sp.bmat([[y0, -u], [u.T, 1j * w * m]], format="csc"), permc_spec=PERMC)

    e, null = _constant_modes(sys.k_geom, u)
    y_set = e.T @ y_c  # D = E^T Y_C E: the shunt admittance of each set
    null = null[:, np.flatnonzero(abs(null.T) @ (y_set != 0))]  # no mode where no set has a shunt admittance
    lu_q = splu((null.T @ sp.diags(y_set) @ null).tocsc()) if null.shape[1] else None

    def constant(v: np.ndarray) -> np.ndarray:  # its constant part per set: N (N^T D N)^-1 N^T E^T v
        return null @ lu_q.solve(np.asarray(null.T @ (e.T @ v)))

    def solve(rhs: np.ndarray) -> np.ndarray:
        rhs = np.asarray(rhs, dtype=np.complex128)
        if lu_q is None:
            return lu.solve(rhs)
        alpha = constant(rhs[:n_unk])
        x = lu.solve(np.vstack([rhs[:n_unk] - y_c[:, None] * (e @ alpha), rhs[n_unk:]]))
        x[:n_unk] += e @ (alpha - constant(y_c[:, None] * x[:n_unk]))
        return x

    return solve


def z_cells_direct(sys: PlaneSystem, f: float, inj: sp.spmatrix | np.ndarray, eps_scale: float = 1.0, *,
                   full_zs: bool = True) -> np.ndarray:
    """(k, k) complex impedance between the k cell current distributions in the columns of inj (N, k) at f (Hz):
    inj^T V, the constant mode included, the stitch runs coupled, no near-field correction (module docstring)."""
    inj = sp.csc_matrix(inj)
    n_unk = len(sys.c_geom)
    if inj.shape[0] != n_unk:
        raise ValueError(f"z_cells_direct: inj has {inj.shape[0]} rows for {n_unk} unknowns")
    solve = _factor(sys, f, eps_scale, full_zs)
    n_run, k = len(sys.run_l), inj.shape[1]
    out = np.empty((k, k), dtype=np.complex128)
    for a in range(0, k, RHS_BLOCK):
        blk = slice(a, min(a + RHS_BLOCK, k))
        rhs = np.vstack([inj[:, blk].toarray(), np.zeros((n_run, blk.stop - a))])
        out[:, blk] = inj.T @ solve(rhs)[:n_unk]
    return out


def z_vias_direct(sys: PlaneSystem, f: float, eps_scale: float = 1.0, *, full_zs: bool = True,
                  dl: sp.spmatrix | None = None) -> np.ndarray:
    """(Vp, Vp) complex via-level impedance between the port columns of sys (the first Vp columns of b, port_of >= 0)
    at f (Hz): the constant (plane-capacitance) mode included, the near-field correction added on every port and
    stitch column (full_zs: scaled to the cavity's full Z', R7.5), the stitch runs as unknowns (module docstring).
    dl is ΔL (V, V) in H over all of sys's columns; None computes
    near_correction(sys) (pass one to reuse it across frequencies)."""
    w = 2 * math.pi * f
    n_unk, nv = sys.b.shape
    vp = int((sys.port_of >= 0).sum())
    if (sys.port_of[:vp] < 0).any():
        raise ValueError("z_vias_direct: the ports' columns must come first in PlaneSystem (mesh.build_system)")
    if dl is None:
        dl, _ = near_correction(sys)
    dl = sp.csr_matrix(dl)
    if dl.shape != (nv, nv):
        raise ValueError(f"z_vias_direct: ΔL is {dl.shape}, the system has {nv} via columns")
    if full_zs:  # ruling R7.5: ΔL is mu0 d x a geometry factor of the sheet operator: it carries Z'_c / (j w mu0 d_c)
        zp, _ = _materials(sys, f, eps_scale, full_zs)
        cav = np.array([v.cavity for v in sys.vias], dtype=np.int64)
        d = np.array([c.d for c in sys.cavities])
        dl = (sp.diags(zp[cav] / (1j * w * MU0 * d[cav])) @ dl).tocsr()  # a nonzero pair lies in one cavity
    if vp == 0:
        return np.zeros((0, 0), dtype=np.complex128)
    rc = sys.run_cols.tocsc()
    lam_pp = dl[:vp, :vp].toarray()
    lam_pr = (dl[:vp, :] @ rc).tocsr()
    lam_rp = lam_pr.T.tocsc()
    solve = _factor(sys, f, eps_scale, full_zs, (rc.T @ dl @ rc).tocsr())
    b_p = sys.b.tocsc()[:, :vp]
    out = np.empty((vp, vp), dtype=np.complex128)
    for a in range(0, vp, RHS_BLOCK):
        blk = slice(a, min(a + RHS_BLOCK, vp))
        x = solve(np.vstack([b_p[:, blk].toarray(), -1j * w * lam_rp[:, blk].toarray()]))
        out[:, blk] = b_p.T @ x[:n_unk] + 1j * w * (lam_pp[:, blk] + lam_pr @ x[n_unk:])
    return out
