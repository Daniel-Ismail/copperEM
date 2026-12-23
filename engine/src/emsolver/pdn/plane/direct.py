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
  stitch columns) corrects each column's voltage by j w ΔL i, i the column currents (full_zs: by Z'_c ΔL i / (mu0 d_c)
  instead, ruling R7.5: ΔL is mu0 d_c times a geometry factor of the same sheet operator, so it carries the cavity's
  full series impedance; c the column's cavity): a port column carries its port's
  current I_p, a stitch column its run's I_r (run_cols: column -> run; a node of no run carries none). With B_p b's
  port columns (the first Vp: ports come first), Λ_rr = run_cols^T ΔL run_cols, Λ_rp = run_cols^T ΔL[:, :Vp]
  (= Λ_pr^T) and Λ_pp = ΔL[:Vp, :Vp]: J = B_p I_p, E_r = -j w Λ_rp I_p and the port voltages are
  v_p = B_p^T V + j w (Λ_pp I_p + Λ_pr I_r) (each Λ scaled as above with full_zs). ΔL is in henries (it carries
  µ0 d_c). The result is the (Vp, Vp) impedance between the port columns (port_plate_l is not in it: it belongs to the
  branch).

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
x = Q α + x_p. Exact algebra at any frequency: it leaves the constant modes as exact as Y' itself. E, N and the
groups depend on the topology only (k_geom, b, run_cols): constant_modes caches them per PlaneSystem (modal.py uses
them too), so a PlaneSystem must not be changed after build_system. constant_part gives the port columns' share of
Q α on its own (the modal sweep's guard takes it out, spec §5.4). One factorisation per frequency (factor:
SuperLU's symmetric mode, checked), the excitations solved in blocks of rhs_block columns: RHS_BYTES per dense block,
updated in place, so the live dense memory stays a few blocks however many unknowns and ports there are.

Units: SI (m, H, F, ohm, Hz).
"""

from __future__ import annotations

import math
import weakref
from collections.abc import Callable

import numpy as np
import scipy.sparse as sp
from scipy.sparse.csgraph import connected_components
from scipy.linalg import null_space
from scipy.sparse.linalg import SuperLU, splu

from ...constants import MU0, RHO_CU_20
from .mesh import PlaneSystem
from .nearfield import near_correction
from .physics import y_shunt, z_series, z_surface

RHS_BYTES = 32 * 2**20  # bytes of one dense right-hand-side block (a solve keeps about three such blocks live)
PERMC = "MMD_AT_PLUS_A"  # fill-reducing ordering of A + A^T: the systems are structurally symmetric
DIAG_PIVOT = 1e-3  # factor: SymmetricMode keeps a diagonal pivot down to this fraction of its column's largest entry
LU_RTOL = 1e-12  # factor: largest normwise backward error on its test right-hand side (measured ~1e-15)
_MODES: dict[int, tuple[sp.csr_matrix, sp.csr_matrix, np.ndarray]] = {}  # id(PlaneSystem) -> constant_modes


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


def factor(a: sp.spmatrix) -> SuperLU:
    """splu of a structurally symmetric sparse matrix (the plane model's augmented systems, real or complex) in
    SuperLU's SymmetricMode: one PERMC ordering of A + A^T for rows and columns, diagonal pivots kept down to
    DIAG_PIVOT. Measured fastest on these systems (ruling R12.1; the 8-layer perf board's 30k-unknown mesh: factor
    0.19 s and 121 right-hand sides 0.48 s, against 1.33 s and 0.99 s with partial pivoting, COLAMD 0.39 s and 0.58 s;
    2.1 M nonzeros in L + U against 5.1 M), with the same results to rounding (5e-16). Diagonal pivoting has no growth
    bound, so the factorisation is checked: a normwise backward error over LU_RTOL on a fixed test right-hand side, or
    a zero pivot, redoes it with SuperLU's partial pivoting."""
    a = sp.csc_matrix(a)
    try:
        lu = splu(a, permc_spec=PERMC, diag_pivot_thresh=DIAG_PIVOT, options={"SymmetricMode": True})
    except RuntimeError:  # an exactly zero pivot
        return splu(a, permc_spec=PERMC)
    rng = np.random.default_rng(0)
    b = rng.standard_normal(a.shape[0]).astype(lu.L.dtype)
    x = lu.solve(b)
    eta = np.abs(a @ x - b).max() / (abs(a).sum(axis=1).max() * np.abs(x).max() + np.abs(b).max())
    return lu if eta <= LU_RTOL else splu(a, permc_spec=PERMC)


def rhs_block(n_rows: int, itemsize: int) -> int:
    """Columns per dense right-hand-side block of n_rows rows of itemsize bytes: RHS_BYTES of them, at least one."""
    return max(1, RHS_BYTES // max(1, n_rows * itemsize))


def constant_modes(sys: PlaneSystem) -> tuple[sp.csr_matrix, sp.csr_matrix, np.ndarray]:
    """(E, N, group) of sys (_constant_modes of its k_geom and U = b run_cols), computed once per PlaneSystem: they
    depend on the topology only, and every solve of the system needs them."""
    key = id(sys)
    hit = _MODES.get(key)
    if hit is None:
        hit = _constant_modes(sys.k_geom, (sys.b @ sys.run_cols).tocsc())
        _MODES[key] = hit
        weakref.finalize(sys, _MODES.pop, key, None)  # forgotten with the system (before its id can be reused)
    return hit


def _constant_modes(k_geom: sp.spmatrix, u: sp.spmatrix) -> tuple[sp.csr_matrix, sp.csr_matrix, np.ndarray]:
    """(E, N, group): the indicator columns (N_unk, n_set) of the connected sets of k_geom, a basis (n_set, n_mode) of
    the null space of G = u^T E (module docstring): an identity column per set no run touches, the SVD null space of
    the rows of each group of sets that runs join; and the group of each set (n_set,): sets that runs join (directly or
    through other sets) share one, a set no run touches has its own."""
    n_set, label = connected_components(k_geom, directed=False)
    e = sp.csr_matrix((np.ones(len(label)), (np.arange(len(label)), label)), shape=(len(label), n_set))
    g = (u.T @ e).tocsc()
    # each node puts its sign (its weights sum to 1) on its own set: G is integral up to rounding
    if not np.allclose(g.data, np.rint(g.data), rtol=0.0, atol=1e-9):
        raise AssertionError("constant modes: G = U^T E is not integral (a column of b does not sum to its sign)")
    g.data = np.rint(g.data)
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
    return e, null, group


def _shunt_modes(sys: PlaneSystem, y_c: np.ndarray) -> sp.csr_matrix:
    """E N over the unknowns (N_unk, n): the constant modes of sys (constant_modes) less those where no set has a shunt
    admittance in y_c (the per-unknown Y_C)."""
    e, null, _ = constant_modes(sys)
    y_set = e.T @ y_c  # D = E^T Y_C E: the shunt admittance of each set
    null = null[:, np.flatnonzero(abs(null.T) @ (y_set != 0))]  # no mode where no set has a shunt admittance
    return (e @ null).tocsr()


def constant_part(sys: PlaneSystem, f: float, eps_scale: float = 1.0, *,
                  full_zs: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """(G, Y) with G Y^-1 G^T (Vp, Vp) the constant (plane-capacitance) modes' part of z_vias_direct(sys, f,
    eps_scale, full_zs=full_zs), exactly: its solve is x = Q α + x_p with α = (N^T D N)^-1 N^T E^T J (module docstring:
    Constant modes), so the port columns get B_p^T E N α. G = B_p^T E N (Vp, n) are the modes at the port columns
    (topology only); Y = N^T D N (n, n) is their shunt admittance from the solve's own Y' (_materials: physics.y_shunt
    with its loss terms, at the εr scale): 1 / (j w eps_scale sum_c C_c (1 - j tan_d,c)) per set for one mode. The rest
    of z_vias_direct (x_p, the near field) is the spreading, which the modal sweep's guard compares (spec §5.4)."""
    _, yd = _materials(sys, f, eps_scale, full_zs)
    y_c = yd[sys.cavity_of] * sys.c_geom
    en = _shunt_modes(sys, y_c)
    vp = int((sys.port_of >= 0).sum())
    g = (sys.b.tocsc()[:, :vp].T @ en).toarray()
    return g, (en.T @ sp.diags(y_c) @ en).toarray()


def _factor(sys: PlaneSystem, f: float, eps_scale: float, full_zs: bool,
            lam_rr: sp.spmatrix | None = None) -> Callable[[np.ndarray], np.ndarray]:
    """The augmented system of sys at f (module docstring; Λ_rr = lam_rr, None: 0) factorised once, as a function of
    a dense complex (N + R, k) right-hand side [J; E_r] (overwritten) returning [V; I_r], constant modes taken out
    exactly."""
    w = 2 * math.pi * f
    zp, yd = _materials(sys, f, eps_scale, full_zs)
    n_unk = len(sys.c_geom)
    y_c = yd[sys.cavity_of] * sys.c_geom
    y0 = sp.diags(y_c) + sp.diags(1.0 / zp[sys.cavity_of]) @ sys.k_geom
    u = (sys.b @ sys.run_cols).tocsc()
    m = sp.diags(sys.run_l) if lam_rr is None else sp.diags(sys.run_l) + lam_rr
    lu = factor(sp.bmat([[y0, -u], [u.T, 1j * w * m]], format="csc"))

    en = _shunt_modes(sys, y_c)  # Q's first block E N: the constant modes over the unknowns
    if not en.shape[1]:
        return lu.solve
    yen = (sp.diags(y_c) @ en).tocsr()  # Y_C E N
    lu_q = splu((en.T @ yen).tocsc())  # N^T D N

    def solve(rhs: np.ndarray) -> np.ndarray:
        v = rhs[:n_unk]
        alpha = lu_q.solve(np.asarray(en.T @ v))  # the constant modes' amplitudes: (N^T D N)^-1 N^T E^T J
        v -= yen @ alpha
        x = lu.solve(rhs)
        xv = x[:n_unk]
        xv += en @ (alpha - lu_q.solve(np.asarray(yen.T @ xv)))
        return x

    return solve


def _dense_rhs(rows: int, cols: int, *parts: tuple[int, sp.spmatrix]) -> np.ndarray:
    """A complex Fortran-ordered (rows, cols) array of zeros with each sparse block of parts (row offset, block)
    written at its row offset."""
    out = np.zeros((rows, cols), dtype=np.complex128, order="F")
    for at, blk in parts:
        c = sp.coo_matrix(blk)
        c.sum_duplicates()
        out[at + c.row, c.col] = c.data
    return out


def z_cells_direct(sys: PlaneSystem, f: float, inj: sp.spmatrix | np.ndarray, eps_scale: float = 1.0, *,
                   full_zs: bool = True) -> np.ndarray:
    """(k, k) complex impedance between the k cell current distributions in the columns of inj (N, k) at f (Hz):
    inj^T V, the constant mode included, the stitch runs coupled, no near-field correction (module docstring)."""
    inj = sp.csc_matrix(inj)
    n_unk = len(sys.c_geom)
    if inj.shape[0] != n_unk:
        raise ValueError(f"z_cells_direct: inj has {inj.shape[0]} rows for {n_unk} unknowns")
    solve = _factor(sys, f, eps_scale, full_zs)
    rows, k = n_unk + len(sys.run_l), inj.shape[1]
    step = rhs_block(rows, 16)
    out = np.empty((k, k), dtype=np.complex128)
    for a in range(0, k, step):
        blk = slice(a, min(a + step, k))
        out[:, blk] = inj.T @ solve(_dense_rhs(rows, blk.stop - a, (0, inj[:, blk])))[:n_unk]
    return out


def _port_solver(sys: PlaneSystem, f: float, eps_scale: float, full_zs: bool, dl: sp.spmatrix | None, who: str
                 ) -> tuple[int, Callable[[sp.spmatrix], tuple[np.ndarray, np.ndarray]] | None]:
    """(Vp, solve) of sys at f with the near-field correction (module docstring: z_vias_direct): the augmented system
    factorised once; solve(i_p) maps port-column currents I_p (Vp, k), sparse, to (V (N, k), the cells' cavity
    voltages; v_p (Vp, k), the port columns' voltages, near field included). solve is None when sys has no port column.
    dl is ΔL (V, V) in H over all of sys's columns; None computes near_correction(sys). who names the caller in
    errors."""
    w = 2 * math.pi * f
    n_unk, nv = sys.b.shape
    vp = int((sys.port_of >= 0).sum())
    if (sys.port_of[:vp] < 0).any():
        raise ValueError(f"{who}: the ports' columns must come first in PlaneSystem (mesh.build_system)")
    if dl is None:
        dl, _ = near_correction(sys)
    dl = sp.csr_matrix(dl)
    if dl.shape != (nv, nv):
        raise ValueError(f"{who}: ΔL is {dl.shape}, the system has {nv} via columns")
    if full_zs:  # ruling R7.5: ΔL is mu0 d x a geometry factor of the sheet operator: it carries Z'_c / (j w mu0 d_c)
        zp, _ = _materials(sys, f, eps_scale, full_zs)
        cav = np.array([v.cavity for v in sys.vias], dtype=np.int64)
        d = np.array([c.d for c in sys.cavities])
        dl = (sp.diags(zp[cav] / (1j * w * MU0 * d[cav])) @ dl).tocsr()  # a nonzero pair lies in one cavity
    if vp == 0:
        return 0, None
    rc = sys.run_cols.tocsc()
    lam_pp = dl[:vp, :vp]
    lam_pr = (dl[:vp, :] @ rc).tocsr()
    lam_rp = lam_pr.T.tocsc()
    factored = _factor(sys, f, eps_scale, full_zs, (rc.T @ dl @ rc).tocsr())
    b_p = sys.b.tocsc()[:, :vp]
    rows = n_unk + rc.shape[1]

    def solve(i_p: sp.spmatrix) -> tuple[np.ndarray, np.ndarray]:
        x = factored(_dense_rhs(rows, i_p.shape[1], (0, b_p @ i_p), (n_unk, -1j * w * (lam_rp @ i_p))))
        return x[:n_unk], b_p.T @ x[:n_unk] + 1j * w * ((lam_pp @ i_p).toarray() + lam_pr @ x[n_unk:])

    return vp, solve


def z_vias_direct(sys: PlaneSystem, f: float, eps_scale: float = 1.0, *, full_zs: bool = True,
                  dl: sp.spmatrix | None = None) -> np.ndarray:
    """(Vp, Vp) complex via-level impedance between the port columns of sys (the first Vp columns of b, port_of >= 0)
    at f (Hz): the constant (plane-capacitance) mode included, the near-field correction added on every port and
    stitch column (full_zs: scaled to the cavity's full Z', R7.5), the stitch runs as unknowns (module docstring).
    dl is ΔL (V, V) in H over all of sys's columns; None computes
    near_correction(sys) (pass one to reuse it across frequencies)."""
    vp, solve = _port_solver(sys, f, eps_scale, full_zs, dl, "z_vias_direct")
    out = np.empty((vp, vp), dtype=np.complex128)
    if solve is None:
        return out
    eye = sp.identity(vp, dtype=np.float64, format="csc")
    step = rhs_block(len(sys.c_geom) + sys.run_cols.shape[1], 16)
    for a in range(0, vp, step):
        blk = slice(a, min(a + step, vp))
        out[:, blk] = solve(eye[:, blk])[1]
    return out


def v_cells_direct(sys: PlaneSystem, f: float, i_p: np.ndarray, eps_scale: float = 1.0, *, full_zs: bool = True,
                   dl: sp.spmatrix | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(V (N,), v_p (Vp,)) at f (Hz) for the port-column currents i_p (Vp,) of sys: every cell's cavity voltage
    V(rail plate) - V(reference plate) and the port columns' voltages (z_vias_direct(...) @ i_p), from one solve of
    z_vias_direct's system (its factorisation path, the stitch runs' currents as unknowns, the constant modes exact).
    The cells' voltages carry no near-field correction (it belongs to the via columns; the lattice sees each via
    spread over its cells, mesh.py). dl as z_vias_direct."""
    i_p = np.asarray(i_p, dtype=np.complex128)
    vp, solve = _port_solver(sys, f, eps_scale, full_zs, dl, "v_cells_direct")
    if i_p.shape != (vp,):
        raise ValueError(f"v_cells_direct: {i_p.shape} currents for {vp} port columns")
    if solve is None:
        return np.zeros(len(sys.c_geom), dtype=np.complex128), np.zeros(0, dtype=np.complex128)
    v, v_p = solve(sp.csc_matrix(i_p.reshape(-1, 1)))
    return v[:, 0], v_p[:, 0]
