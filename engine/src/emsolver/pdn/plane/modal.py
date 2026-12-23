"""Modal fast sweep of the plane system (spec §5.4; rulings R8.1-R8.7): the via-level Z between the port columns at
any frequency from a small Galerkin reduced-order model built from real factorisations, checked against direct.py's
complex solve by guard().

System. With Ψ = V / (j w) per unknown and J = -I_r the stitch runs' currents (direct.py's system with full Z',
multiplied through by j w), per unit port current I_p, at f and eps_scale (the εr corner):

    [ sum_c Γ0_c / ρ_c - w^2 eps_scale sum_c β_c C_c   U                       ] [ Ψ ]   [ B_p                ]
    [ U^T                                              -(D + sum_c ρ_c Λrr_c)  ] [ J ] = [ -sum_c ρ_c Λrp_c   ],

    Z = j w (B_p^T Ψ - Λpr J + sum_c ρ_c Λpp_c) = j w (b^T x + sum_c ρ_c Λpp_c),   b the right-hand side, x = [Ψ; J].

Per cavity c: Γ0_c = k_geom_c / (mu0 d_c) (1/H); C_c = eps0 eps_r,c c_geom_c (F, diagonal, only semi-definite: cut
cells with copper on a face and none counted inside have c_geom = 0, M5.3); ρ_c = Z'_c / (j w mu0 d_c), Z'_c =
physics.z_series with the plates' Z_s (1 for ideal plates); β_c = 1 - j tan_d,c. U = b run_cols, D = diag(run_l) (the
runs' via segments, H), Λ_c the near-field ΔL (nearfield.near_correction) of the via columns in cavity c, mapped to
the runs (rr), runs x port columns (rp, its transpose pr) and port columns (pp) as in direct.py, which scales it by
ρ_c (ruling R7.5). The matrix is complex symmetric, and each frequency dependence is a scalar per cavity on a fixed
real matrix: 1 / ρ_c, w^2 eps_scale β_c, ρ_c.

Lossless pencil (ρ = β = eps_scale = 1). Eliminating J gives Γ = Γ0 + U M^-1 U^T, M = D + sum_c Λrr_c (R8.2). M^-1 is
never formed: every solve goes through the augmented matrix [Γ0 - σC, U; U^T, -M], one real splu at
σ = -SHIFT_FRAC w_top^2 < 0 (regular: Γ - σC is positive definite on the charges). The pencil (Γ, C) has the
constant modes Φ0 (λ = 0: E N of direct.py's constant_modes, a constant per k_geom component joined by stitch runs,
R7.6, C-normalised), the modes φ_m (Γ φ = λ_m C φ, λ_m = w_m^2, C-normalised) and infinite eigenvalues on the null
space of C. The modes are the top of the symmetric operator S = P C^1/2 (Γ - σC)^-1 C^1/2 P (P removes the constant
modes C^1/2 Φ0, known exactly), found by eigsh (ARPACK, standard mode, seeded start vectors): eigenvalue
θ = 1 / (λ - σ), eigenvector y, and φ = (λ - σ) (Γ - σC)^-1 C^1/2 y. C^1/2 (never C^-1/2, no Cholesky of C, R8.4)
keeps zero-C unknowns harmless: S is zero on them, and φ, one solve away from y, has no part in the infinite modes.
They are kept up to λ_cut = w_ref^2 / sqrt(tol), w_ref = 2 pi f_top sqrt(EPS_SCALE_MAX) (R8.7). The number of modes
below λ_cut is counted exactly first (the inertia of the augmented matrix shifted to λ_cut, one more LDL^T) and sets
eigsh's k; Lanczos can miss a copy of a multiple eigenvalue (a rectangle's lattice has them), so further rounds
deflate the modes found and look for the rest until the count is met (a Weyl estimate, raised until the cut is
passed, where the count is not available). λ_m is then the Rayleigh quotient of φ_m, and a system with few unknowns
takes the whole spectrum densely (LAPACK's subset solver, dsyevr; where it fails with an internal error, as scipy 1.17.1
does on some Windows builds, the full divide-and-conquer solver, dsyevd, whose largest eigenpairs are the same modes).

Static responses, one per port column, the port's charge less its constant-mode part in the C metric (B~). A column
whose charge is all on its constant mode (B~ at rounding, under PERP_RTOL of the column: a via on a piece of plate of
one unknown, as an island entry on a 0.07 mm^2 sliver of Kria's GND plate at h = 1.5 mm) has no static response: its
B~ is zero. The rounding left in it would come back from the shifted solves magnified by 1 / σ on that one unknown,
the constant mode itself, and SVQB (below) would make a basis direction of it; the constant mode then entered the
reduced model twice and its Schur complement was singular (Z_vias up to 1e34 times too high at some frequencies;
Task 9). The two responses:
- lossless, Ψ0 = Γ^+ B~ (with its run currents J0): the shifted solve, corrected to σ = 0 exactly along the modes
  found (1/λ = 1/(λ - σ) - σ / (λ (λ - σ))), then one fixed-point step Ψ = Ψ_σ - σ (Γ - σC)^-1 C Ψ for the rest
  (error |σ| / λ_cut ~ 1e-6 before it, its square after); static_l = B_p^T Ψ0 + Λpp - Λpr J0 is the lossless static
  inductance between the port columns;
- resistive (the plates' resistance alone), Ψ_R: the system's limit at DC, where ρ_c -> r_c / (j w) with
  r_c = R_c / (mu0 d_c) and R_c the pair's DC sheet resistance (rho_cu / t_upper + rho_cu / t_lower): sheets
  Γ0_c / r_c, near field r_c Λ_c, the runs' via segments (j w D) shorted, and the right-hand side [B~; -sum r_c Λrp_c];
  one more real splu, shifted to σ_R = -SHIFT_FRAC λ_1 / max r_c (λ_1 the lowest mode: λ_1 / max r_c bounds the
  resistive pencil's lowest mode from below where the runs' near field is positive), and DC_STEPS fixed-point steps
  towards σ_R = 0.

Reduced model (ruling R8.6). The field parts of [modes, Ψ0, Ψ_R] are orthonormalised against the energy
E = Γ0 + w_top^2 C (SVQB: directions whose Gram eigenvalue is below RANK_RTOL of the largest are dependent and
dropped; with one cavity Ψ_R is Ψ0 times r and drops out) into Q (N, k), C-orthogonal to Φ0 as everything it is made
of; the runs' parts into P (R, k_J): with no more runs than k every run, Jacobi-scaled by M; otherwise the span of
M^-1 U^T Q, M^-1 Λrp and J_R (sparse solves with M; the run currents of every vector of Q, so the runs' Schur
complement is exact on Q), M-orthonormalised. With x = [Φ0 a0 + Q a; P a_J], build_modal stores the projections
Q^T Γ0_c Q, Q^T C_c Q, Φ0^T C_c Q, Φ0^T C_c Φ0, Q^T U P, P^T D P, P^T Λrr_c P, P^T Λrp_c, Q^T B_p, B_p^T Φ0 and Λpp_c;
z_vias assembles the dense complex system of size k + k_J with the exact ρ_c(w), β_c and eps_scale per frequency and
solves it. The constant modes enter by their Schur complement: Γ0_c Φ0 = 0 and U^T Φ0 = 0, so they couple to Q only
through the C_c of cavities whose tan_d differ (none where all agree), and stay exact (R7.6, R8.5) at any frequency.

Why it holds. Galerkin on a symmetric system is stationary: Z errs by the square of the basis's error. The basis
holds the static solution at both ends of the static regime (inductive plates above a few MHz, resistive at DC), so
the current split between cavities of different plates, d or εr, which moves from one to the other between 0.1 and
10 MHz, is carried by the two; near a resonance the modes of stitch-coupled cavities of different materials are
hybrids whose losses (the 1 / ρ_c and β_c weighted Γ0_c and C_c between them) are not diagonal in the lossless modes,
and the reduced system carries the whole loss matrix. The lossless reduced pencil has the modes' λ_m exactly and its
other Ritz values above λ_cut (the rest of the span is C-orthogonal to the modes below the cut), so no spurious
resonance enters the band, and the modes beyond the cut enter through Ψ0 as a block Padé approximant (each port
column's static and second moments exact, the fourth bounded). With one cavity and no runs the lossy system is
(1 / ρ) times the lossless one at the complex w^2 eps_scale ρ β, which the reduced model meets as it meets the
lossless one; it is exact at DC, lossless or resistive, whatever the cavities.

Passivity (R8.3, M6.1). M must be positive definite (checked by an LDL^T: a sparse LU without row pivoting) and
static_l positive semi-definite on the port currents that charge no constant mode, and no mode may have λ < 0 (the
proximity term of a dense via field can break them, M6.1); a failure is a CAUTION note and ok = False, so the run
sweeps with direct solves instead.

guard(): the largest relative difference, over the check frequencies and the εr scales, of attach(Z) between this
model and z_vias_direct (the arbiter), attach the caller's map of the via-level Z to what it signs off (Z_in with the
elements attached; spec §5.4: 0.5 %).

Units: SI (m, H, F, ohm, Hz; k2 in (rad/s)^2).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import scipy.sparse as sp
from scipy.linalg import LinAlgError, eigh, null_space
from scipy.sparse.linalg import LinearOperator, eigsh, splu

from ...constants import EPS0, MU0, RHO_CU_20
from ...notes import CAUTION, Note
from .direct import PERMC, RHS_BYTES, constant_modes, factor, rhs_block, z_vias_direct
from .mesh import PlaneSystem
from .nearfield import near_correction
from .physics import z_series, z_surface

SHIFT_FRAC = 1e-4  # σ = -SHIFT_FRAC (2 pi f_top)^2: the factorisation's shift (regular; static correction ~ 1e-6)
EPS_SCALE_MAX = 1.05  # the largest εr corner (spec: 0.95, 1.05): modes are kept up to the cut at this eps_scale
EIG_TOL = 1e-10  # eigsh's relative accuracy of θ
WEYL_MARGIN = 1.3  # eigsh's first k: this x the Weyl estimate of the modes up to λ_cut, + WEYL_EXTRA
WEYL_EXTRA = 10
LOCK_ROUNDS = 4  # eigsh rounds, each deflating the modes found before it
DENSE_MAX = 1200  # a deflated operator of at most this rank is solved densely (every mode)
PSD_RTOL = 1e-9  # an eigenvalue below -PSD_RTOL x the largest is negative (rounding is ~1e-12)
CLUSTER_SHARE = 0.25  # a non-passive direction names the via columns where it is at least this share of its peak
DC_STEPS = 2  # fixed-point steps of the resistive static solve (each multiplies its shift error by <= SHIFT_FRAC)
RANK_RTOL = 1e-13  # a basis direction with a Gram eigenvalue below this x the largest is dependent (~3e-7 in norm)
PERP_RTOL = 1e-12  # a port column's B~ below this x the column (max norm) is rounding: all its charge is constant mode


@dataclass
class ModalModel:
    static_l: np.ndarray  # (Vp, Vp) real, H: the lossless static part (constant modes removed), ΔL included
    c_total: np.ndarray  # (n_set,) F: plane capacitance of each constant-mode set (k_geom components joined by runs)
    set_of_port: np.ndarray  # (Vp,) constant-mode set of each port column
    k2: np.ndarray  # (M,) eigenvalues λ_m = w_m^2, (rad/s)^2, of the lossless pencil (Γ, C) at eps_scale 1, ascending
    phi: np.ndarray  # (Vp, M) the modes at the port columns, B_p^T φ_m - Λpr j_m (C-normalised φ_m)
    loss_w: np.ndarray  # (M, n_cav) electric energy fraction of each mode per cavity, φ_m^T C_c φ_m
    const_g: np.ndarray  # (Vp, n0) the constant modes Φ0 (C-normalised) at the port columns, B_p^T Φ0
    const_c: np.ndarray  # (n_cav, n0, n0) Φ0^T C_c Φ0: their capacitance in each cavity (sum: identity)
    red_k: np.ndarray  # (n_cav, k, k) Q^T Γ0_c Q: the reduced sheets (module docstring), divided by ρ_c
    red_c: np.ndarray  # (n_cav, k, k) Q^T C_c Q: the reduced capacitance, times w^2 eps_scale β_c
    red_c0: np.ndarray  # (n_cav, n0, k) Φ0^T C_c Q: the constant modes' coupling (sum over c: 0)
    red_b: np.ndarray  # (k, Vp) Q^T B_p
    red_u: np.ndarray  # (k, k_J) Q^T U P: sheets to runs
    red_m: np.ndarray  # (k_J, k_J) P^T D P: the runs' via segments
    red_mc: np.ndarray  # (n_cav, k_J, k_J) P^T Λrr_c P: the runs' near field, times ρ_c
    red_bj: np.ndarray  # (n_cav, k_J, Vp) P^T Λrp_c, times ρ_c
    lam_pp: np.ndarray  # (n_cav, Vp, Vp) Λpp_c, H: the port columns' near field, times ρ_c
    d: np.ndarray  # (n_cav,) plate separation, m
    t_upper: np.ndarray  # (n_cav,) plate thicknesses, m
    t_lower: np.ndarray
    tan_d: np.ndarray  # (n_cav,)
    dl: sp.csr_matrix  # (V, V) ΔL, H, the model was built with (near_correction): the guard's direct solves reuse it
    notes: list[Note] = field(default_factory=list)  # near_correction's notes, passivity failures
    ok: bool = True  # False: not passive (notes say where): sweep with direct solves

    def z_vias(self, f: np.ndarray, eps_scale: float = 1.0) -> np.ndarray:
        """(F, Vp, Vp) complex via-level Z between the port columns at the frequencies f (Hz, > 0), C scaled by
        eps_scale: the reduced system solved per frequency (module docstring)."""
        f = np.atleast_1d(np.asarray(f, dtype=np.float64))
        if (f <= 0).any():
            raise ValueError("modal sweep: frequencies must be > 0 Hz")
        w = 2 * np.pi * f
        zp = np.stack([z_series(f, d, z_surface(f, RHO_CU_20, tu), z_surface(f, RHO_CU_20, tl))
                       for d, tu, tl in zip(self.d, self.t_upper, self.t_lower)], axis=1)  # (F, n_cav)
        rho = zp / (1j * w[:, None] * MU0 * self.d[None, :])
        beta = eps_scale * (1 - 1j * self.tan_d)
        cap = np.einsum("c,cij->ij", beta, self.red_c)
        cap0 = np.einsum("c,cij->ij", beta, self.red_c0)  # (n0, k)
        cap00 = np.einsum("c,cij->ij", beta, self.const_c)
        k, vp, n0 = self.red_k.shape[1], self.static_l.shape[0], self.const_g.shape[1]
        n = k + self.red_m.shape[0]
        out = np.zeros((len(f), vp, vp), dtype=np.complex128)
        if not vp:
            return out
        step = max(1, RHS_BYTES // (16 * max(1, n * (n + vp + n0))))
        for a in range(0, len(f), step):
            fs = slice(a, min(a + step, len(f)))
            w2, r = w[fs, None, None] ** 2, rho[fs]
            mat = np.empty((len(r), n, n), dtype=np.complex128)
            mat[:, :k, :k] = np.einsum("fc,cij->fij", 1 / r, self.red_k) - w2 * cap
            mat[:, :k, k:] = self.red_u
            mat[:, k:, :k] = self.red_u.T
            mat[:, k:, k:] = -(self.red_m + np.einsum("fc,cij->fij", r, self.red_mc))
            rhs = np.zeros((len(r), n, vp + n0), dtype=np.complex128)
            rhs[:, :k, :vp] = self.red_b
            rhs[:, k:, :vp] = -np.einsum("fc,cij->fij", r, self.red_bj)
            rhs[:, :k, vp:] = -w2 * cap0.T  # the constant modes' column of the system
            x = np.linalg.solve(mat, rhs)
            rt = rhs.transpose(0, 2, 1)  # matmul, not einsum: batched BLAS (einsum's loop took half the time)
            z = rt[:, :vp] @ x[:, :, :vp]
            if n0:  # Schur complement of the constant modes: b0 = B_p^T Φ0, their block -w^2 Φ0^T C Φ0
                s = -w2 * cap00 - rt[:, vp:] @ x[:, :, vp:]
                v = self.const_g.T[None] - rt[:, vp:] @ x[:, :, :vp]
                z += v.transpose(0, 2, 1) @ np.linalg.solve(s, v)
            z += np.einsum("fc,cij->fij", r, self.lam_pp)
            out[fs] = 1j * w[fs, None, None] * 0.5 * (z + z.transpose(0, 2, 1))
        return out


def _lossless(sys: PlaneSystem, dl: sp.csr_matrix):
    """(Γ0, C, U, M, rc) of sys (module docstring)."""
    d = np.array([c.d for c in sys.cavities])
    er = np.array([c.eps_r for c in sys.cavities])
    gamma0 = (sp.diags(1.0 / (MU0 * d[sys.cavity_of])) @ sys.k_geom).tocsr()
    cap = EPS0 * er[sys.cavity_of] * sys.c_geom
    rc = sys.run_cols.tocsc()
    u = (sys.b @ rc).tocsc()
    m = (sp.diags(sys.run_l) + rc.T @ dl @ rc).tocsc()
    return gamma0, cap, u, m, rc


def _positive_definite(m: sp.spmatrix) -> bool:
    """Whether the symmetric sparse m is positive definite: an LDL^T (LU with the same symmetric ordering for rows and
    columns, no pivoting) has every pivot > 0 (Sylvester's law of inertia)."""
    if m.shape[0] == 0:
        return True
    try:
        lu = splu(sp.csc_matrix(m), permc_spec=PERMC, diag_pivot_thresh=0.0, options={"SymmetricMode": True})
    except RuntimeError:  # an exactly zero pivot: singular
        return False
    return bool((lu.perm_r == lu.perm_c).all() and (lu.U.diagonal() > 0).all())


def _cluster(sys: PlaneSystem, x: np.ndarray) -> str:
    """The via keys of the port columns where |x| is at least CLUSTER_SHARE of its peak (in column order)."""
    a = np.abs(x)
    keys = dict.fromkeys(sys.vias[j].key for j in np.flatnonzero(a >= CLUSTER_SHARE * a.max()))
    return ", ".join(keys)


def _block_solver(lu, n_unk: int, n_run: int):
    """lu (a splu of an augmented (n_unk + n_run) matrix) as a function of dense real V-rows rv (n_unk, k) and run
    rows rr (n_run, k; None: 0) returning (V part, run part), in blocks of rhs_block columns."""
    rows = n_unk + n_run

    def solve(rv: np.ndarray, rr: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
        k = rv.shape[1]
        out = np.empty((rows, k), order="F")
        step = rhs_block(rows, 8)
        for a in range(0, k, step):
            blk = slice(a, min(a + step, k))
            rhs = np.zeros((rows, blk.stop - a), order="F")
            rhs[:n_unk] = rv[:, blk]
            if rr is not None:
                rhs[n_unk:] = rr[:, blk]
            out[:, blk] = lu.solve(rhs)
        return out[:n_unk], out[n_unk:]

    return solve


def _orthonormal(x: np.ndarray, metric: Callable[[np.ndarray], np.ndarray]) -> np.ndarray:
    """A basis of the span of the columns of x (N, n), orthonormal in the symmetric positive (semi-)definite metric
    (applied to column blocks): SVQB, the Gram matrix's eigenvectors over the square roots of its eigenvalues, after
    scaling to unit diagonal; directions with an eigenvalue below RANK_RTOL x the largest are dependent and dropped.
    Overwrites x: the basis is its first k <= n columns (a view; Fortran-ordered x keeps it contiguous)."""
    n = x.shape[1]
    if not n:
        return x
    gram = np.empty((n, n))
    step = rhs_block(x.shape[0], 8)
    for a in range(0, n, step):
        blk = slice(a, min(a + step, n))
        gram[:, blk] = x.T @ metric(x[:, blk])
    diag = np.diag(gram).copy()
    live = diag > 0
    scale = np.where(live, 1 / np.sqrt(np.where(live, diag, 1.0)), 0.0)
    ev, vec = np.linalg.eigh(scale[:, None] * (0.5 * (gram + gram.T)) * scale[None, :])
    keep = ev > RANK_RTOL * max(ev[-1], 0.0)
    t = scale[:, None] * vec[:, keep] / np.sqrt(ev[keep])
    k = t.shape[1]
    rows = max(1, RHS_BYTES // (8 * n))
    for a in range(0, x.shape[0], rows):  # x @ t in row blocks, into x's own first k columns
        x[a:a + rows, :k] = x[a:a + rows] @ t
    return x[:, :k]


def build_modal(sys: PlaneSystem, f_top: float, tol: float = 1e-3, *, dl: sp.spmatrix | None = None) -> ModalModel:
    """The modal model of sys for sweeps up to f_top (Hz): constant modes, the modes of the lossless pencil up to
    λ_cut = (2 pi f_top)^2 EPS_SCALE_MAX / sqrt(tol), the lossless and resistive static responses, and the Galerkin
    projection of the lossy system onto them (module docstring). Passivity failures (R8.3) are CAUTION notes with
    ok = False; so is a resistive static solve whose factorisation fails (exactly singular): the basis then goes
    without Ψ_R. dl: ΔL (V, V) in H over sys's columns with its notes already taken (near_correction once per
    system); None computes near_correction(sys) and keeps its notes."""
    if not f_top > 0:
        raise ValueError(f"build_modal: f_top must be > 0 Hz, got {f_top!r}")
    if not 0 < tol < 1:
        raise ValueError(f"build_modal: tol must be in (0, 1), got {tol!r}")
    n_unk = sys.b.shape[0]
    vp = int((sys.port_of >= 0).sum())
    if (sys.port_of[:vp] < 0).any():
        raise ValueError("build_modal: the ports' columns must come first in PlaneSystem (mesh.build_system)")
    n_cav = len(sys.cavities)
    off = sys.offsets
    if dl is None:
        dl, notes = near_correction(sys)
    else:
        notes = []
    dl = sp.csr_matrix(dl)
    if dl.shape != (len(sys.vias),) * 2:
        raise ValueError(f"build_modal: ΔL is {dl.shape}, the system has {len(sys.vias)} via columns")
    gamma0, cap, u, m, rc = _lossless(sys, dl)
    n_run = m.shape[0]
    # the near field per cavity (a nonzero pair lies in one cavity): runs (rr), runs x port columns (rp), ports (pp)
    vcav = np.array([v.cavity for v in sys.vias], dtype=np.int64)
    dl_c = [(sp.diags((vcav == c).astype(np.float64)) @ dl).tocsr() for c in range(n_cav)]
    lrr_c = [(rc.T @ dlc @ rc).tocsc() for dlc in dl_c]
    lrp_c = [(rc.T @ dlc[:, :vp]).toarray() for dlc in dl_c]
    lam_pp = np.array([dlc[:vp, :vp].toarray() for dlc in dl_c]).reshape(n_cav, vp, vp)
    lam_rp = sum(lrp_c, np.zeros((n_run, vp)))
    ok = True
    m_pd = _positive_definite(m)
    if not m_pd:
        notes.append(Note("plane model: the stitch runs' inductance (via segments with their near-field coupling) is "
                          "not positive definite: swept with direct solves", CAUTION))
        ok = False

    # constant modes: E N of the k_geom components joined by runs, C-normalised (none where a group has no C)
    e, null, group = constant_modes(sys)
    c_set = e.T @ cap
    null = null[:, np.flatnonzero(abs(null.T) @ (c_set != 0))].toarray()
    gram = null.T @ (c_set[:, None] * null)
    gw, gv = np.linalg.eigh(gram) if len(gram) else (np.zeros(0), np.zeros((0, 0)))
    phi0 = e @ (null @ (gv / np.sqrt(gw)))  # (N, n0), Φ0^T C Φ0 = 1
    n0 = phi0.shape[1]
    b_p = sys.b.tocsc()[:, :vp]
    const_g = np.asarray(b_p.T @ phi0).reshape(vp, n0)
    on = [slice(off[c], off[c + 1]) for c in range(n_cav)]
    const_c = np.array([phi0[o].T @ (cap[o, None] * phi0[o]) for o in on]).reshape(n_cav, n0, n0)
    n_grp = int(group.max()) + 1 if len(group) else 0
    c_total = np.bincount(group, weights=c_set, minlength=n_grp)
    port_set = np.asarray(e.indices[e.indptr[b_p.indices[b_p.indptr[:-1]]]]) if vp else np.zeros(0, dtype=np.int64)
    set_of_port = group[port_set] if vp else np.zeros(0, dtype=np.int64)

    def deflate(x: np.ndarray) -> np.ndarray:  # x less its constant-mode part, in the C metric
        return x - phi0 @ (phi0.T @ (cap[:, None] * x))

    # the shifted lossless factorisation
    w_top2 = (2 * math.pi * f_top) ** 2
    sigma = -SHIFT_FRAC * w_top2
    aug = sp.bmat([[gamma0 - sigma * sp.diags(cap), u], [u.T, -m]], format="csc") if n_run else \
        (gamma0 - sigma * sp.diags(cap)).tocsc()
    solve = _block_solver(factor(aug), n_unk, n_run)
    del aug

    # modes
    lam_cut = w_top2 * EPS_SCALE_MAX / math.sqrt(tol)
    expected = _count_below(gamma0, cap, u, m, n0, lam_cut) if ok else None
    lam, phi, j_m, short = _modes(sys, solve, cap, phi0, sigma, lam_cut, expected)
    f_cut, f_got = (math.sqrt(x) / (2 * math.pi) / 1e9 for x in (lam_cut, lam[-1] if len(lam) else 0.0))
    if short == "coarse":
        notes.append(Note(f"plane model: the mesh (h = {sys.h * 1e3:.3g} mm) resolves modes only up to "
                          f"{f_got:.3g} GHz, short of the {f_cut:.3g} GHz the modal sweep needs at f_top = "
                          f"{f_top / 1e9:.3g} GHz", CAUTION))
    elif short == "missed":
        found = (f"found {len(lam)} of the {expected} modes below {f_cut:.3g} GHz" if expected is not None else
                 f"reached only {f_got:.3g} GHz of the {f_cut:.3g} GHz needed")
        notes.append(Note(f"plane model: the eigen-solve {found}: the modal sweep may miss a resonance", CAUTION))
    # λ: the Rayleigh quotient (sheets, then the runs' via segments and near field); the modes sorted by it
    lam = np.einsum("ij,ij->j", phi, gamma0 @ phi) + np.einsum("ij,ij->j", j_m, m @ j_m)
    order = np.argsort(lam, kind="stable")  # the quotient may swap two nearly equal eigenvalues
    lam, j_m = lam[order], j_m[:, order]
    # the Galerkin fields (module docstring), Fortran-ordered: the modes, the lossless and the resistive responses
    x = np.empty((n_unk, len(lam) + 2 * vp), order="F")
    for i, o in enumerate(order):  # column by column: no second (N, M) temporary
        x[:, i] = phi[:, o]
    phi = x[:, :len(lam)]
    loss_w = np.array([(cap[o, None] * phi[o] ** 2).sum(axis=0) for o in on]).T.reshape(len(lam), n_cav)
    if len(lam) and lam.min() < 0:
        notes.append(Note(f"plane model: a mode of the lossless plane system has negative w^2 ({lam.min():.3g} "
                          "(rad/s)^2): not passive, swept with direct solves", CAUTION))
        ok = False
    g = b_p.T @ phi - lam_rp.T @ j_m  # (Vp, M): the modes at the port columns

    # lossless static response: shifted solve, corrected to σ = 0 along the modes, one fixed-point step
    b_perp = b_p.toarray() - cap[:, None] * (phi0 @ const_g.T)
    if vp:  # a column whose charge is all constant mode: B~ is rounding, and no static response (module docstring)
        b_perp[:, np.abs(b_perp).max(axis=0) <= PERP_RTOL * abs(b_p).max(axis=0).toarray().ravel()] = 0.0
    psi_s, j_s = solve(b_perp, -lam_rp)
    psi = psi_s - sigma * (phi @ (g / (lam * (lam - sigma))).T)
    dpsi, dj = solve(cap[:, None] * psi)
    psi = x[:, len(lam):len(lam) + vp]
    psi[:] = deflate(psi_s - sigma * dpsi)
    j_s -= sigma * dj
    del psi_s, dpsi, dj, solve
    static_l = b_p.T @ psi + sum(lam_pp, np.zeros((vp, vp))) - lam_rp.T @ j_s
    static_l = 0.5 * (static_l + static_l.T)

    # passivity of the static part on the port currents that charge no constant mode (M6.1)
    if vp:
        basis = null_space(const_g.T) if n0 else np.eye(vp)
        if basis.shape[1]:
            ev, evec = np.linalg.eigh(basis.T @ static_l @ basis)
            if ev[0] < -PSD_RTOL * max(abs(ev).max(), 1e-300):
                notes.append(Note(f"plane model: the static via-loop inductance is not passive (an eigenvalue of "
                                  f"{ev[0] * 1e12:.3g} pH) around vias {_cluster(sys, basis @ evec[:, 0])} (near-field "
                                  "terms of a dense via field): swept with direct solves", CAUTION))
                ok = False

    # resistive static response, then the Galerkin basis and the reduced matrices
    d = np.array([c.d for c in sys.cavities])
    t_up = np.array([c.t_upper for c in sys.cavities])
    t_lo = np.array([c.t_lower for c in sys.cavities])
    r = (RHO_CU_20 / t_up + RHO_CU_20 / t_lo) / (MU0 * d)  # (n_cav,) 1/s: ρ_c -> r_c / (j w) at DC
    sigma_r = -SHIFT_FRAC * (lam[0] if len(lam) and lam[0] > 0 else lam_cut) / r.max()
    try:
        psi_r, j_r = _resistive_static(sys, gamma0, cap, u, lrr_c, lrp_c, r, sigma_r, b_perp)
        x[:, len(lam) + vp:] = deflate(psi_r)
        del psi_r
    except RuntimeError as e:  # SuperLU: the resistive operator is exactly singular (M8.4)
        notes.append(Note(f"plane model: the resistive static solve failed ({e}): the modal basis goes without the "
                          "plates' resistive responses; swept with direct solves", CAUTION))
        ok = False
        x, j_r = x[:, :len(lam) + vp], np.zeros((n_run, 0))
    del b_perp, phi, psi
    red = _reduce(sys, x, j_r, gamma0, cap, u, m, m_pd, lrr_c, lrp_c, lam_rp, phi0, w_top2)

    return ModalModel(
        static_l=static_l, c_total=c_total, set_of_port=set_of_port, k2=lam, phi=g, loss_w=loss_w, const_g=const_g,
        const_c=const_c, **red, lam_pp=lam_pp, d=d, t_upper=t_up, t_lower=t_lo,
        tan_d=np.array([c.tan_d for c in sys.cavities]), dl=dl, notes=notes, ok=ok)


def _resistive_static(sys: PlaneSystem, gamma0: sp.spmatrix, cap: np.ndarray, u: sp.spmatrix, lrr_c: list,
                      lrp_c: list, r: np.ndarray, sigma_r: float, b_perp: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(Ψ_R (N, Vp), J_R (R, Vp)): the static responses to the port columns' charges b_perp with the plates' DC
    resistance alone (module docstring): sheets Γ0_c / r_c, near field r_c Λ_c, the via segments shorted; one splu
    shifted to sigma_r, then DC_STEPS fixed-point steps Ψ = Ψ_σ - σ_R (Γ_R - σ_R C)^-1 C Ψ towards σ_R = 0."""
    n_unk, n_run, vp = len(cap), u.shape[1], b_perp.shape[1]
    gamma_r = (sp.diags(1 / r[sys.cavity_of]) @ gamma0 - sigma_r * sp.diags(cap)).tocsc()
    m_r = sum((r_c * lrr for r_c, lrr in zip(r, lrr_c)), sp.csc_matrix((n_run, n_run)))
    lrp_r = sum((r_c * lrp for r_c, lrp in zip(r, lrp_c)), np.zeros((n_run, vp)))
    aug = sp.bmat([[gamma_r, u], [u.T, -m_r]], format="csc") if n_run else gamma_r
    solve = _block_solver(factor(aug), n_unk, n_run)
    del aug, gamma_r
    psi0, j0 = solve(b_perp, -lrp_r)
    psi, j = psi0, j0
    for _ in range(DC_STEPS):
        dpsi, dj = solve(cap[:, None] * psi)
        psi, j = psi0 - sigma_r * dpsi, j0 - sigma_r * dj
    return psi, j


def _reduce(sys: PlaneSystem, x: np.ndarray, j_r: np.ndarray, gamma0: sp.spmatrix, cap: np.ndarray, u: sp.spmatrix,
            m: sp.spmatrix, m_pd: bool, lrr_c: list, lrp_c: list, lam_rp: np.ndarray, phi0: np.ndarray,
            w_top2: float) -> dict[str, np.ndarray]:
    """The Galerkin basis and the reduced matrices of ModalModel (red_*; module docstring): Q, the fields x (N, n)
    (modes, lossless and resistive static responses, each C-orthogonal to Φ0) orthonormalised against
    E = Γ0 + w_top2 C, in place; P, every run Jacobi-scaled by M where there are no more runs than Q has vectors, else
    the run currents M^-1 U^T Q, M^-1 Λrp and j_r, M-orthonormalised (m_pd False: M is not positive definite, noted:
    Euclidean instead, and the currents' sources where M is singular)."""
    n_cav, vp, n0 = len(sys.cavities), lam_rp.shape[1], phi0.shape[1]

    def energy(y: np.ndarray) -> np.ndarray:
        e = gamma0 @ y
        e += (w_top2 * cap)[:, None] * y
        return e

    q = _orthonormal(x, energy)
    k, n_run = q.shape[1], u.shape[1]
    if not n_run:
        p = np.zeros((0, 0))
    elif n_run <= k:
        p = np.diag(1 / np.sqrt(np.maximum(abs(m.diagonal()), 1e-300)))
    else:
        cand = np.hstack([np.asarray(u.T @ q), lam_rp])
        try:
            cand = splu(m, permc_spec=PERMC).solve(cand)
        except RuntimeError:  # M exactly singular (not positive definite: noted)
            pass
        p = _orthonormal(np.hstack([cand, j_r]), (lambda y: m @ y) if m_pd else (lambda y: y))
        del cand
    kj = p.shape[1]
    on = [slice(a, b) for a, b in zip(sys.offsets[:-1], sys.offsets[1:])]
    sym = (0, 2, 1)
    red_k = np.array([q[o].T @ (gamma0[o, o] @ q[o]) for o in on]).reshape(n_cav, k, k)
    red_c = np.array([q[o].T @ (cap[o, None] * q[o]) for o in on]).reshape(n_cav, k, k)
    red_mc = np.array([p.T @ (lrr @ p) for lrr in lrr_c]).reshape(n_cav, kj, kj)
    return dict(
        red_k=0.5 * (red_k + red_k.transpose(sym)), red_c=0.5 * (red_c + red_c.transpose(sym)),
        red_c0=np.array([phi0[o].T @ (cap[o, None] * q[o]) for o in on]).reshape(n_cav, n0, k),
        red_b=np.asarray(sys.b.tocsc()[:, :vp].T @ q).T.reshape(k, vp),
        red_u=np.asarray((u @ p).T @ q).T.reshape(k, kj), red_m=p.T @ (sys.run_l[:, None] * p),
        red_mc=0.5 * (red_mc + red_mc.transpose(sym)),
        red_bj=np.array([p.T @ lrp for lrp in lrp_c]).reshape(n_cav, kj, vp))


def _count_below(gamma0: sp.spmatrix, cap: np.ndarray, u: sp.spmatrix, m: sp.spmatrix, n_mode: int,
                 lam: float) -> int | None:
    """The number of modes with 0 < λ_m < lam, M positive definite: an LDL^T of [Γ0 - lam C, U; U^T, -M] (a sparse LU
    with one symmetric ordering and no pivoting) has R + n_mode + that many negative pivots (Haynsworth: -M gives R,
    its Schur complement Γ - lam C one per eigenvalue of the pencil below lam, the constant modes included, and none
    on the null space of C, where Γ is positive definite; Sylvester); None where the LDL^T needed pivoting."""
    n_run = m.shape[0]
    shifted = gamma0 - lam * sp.diags(cap)
    a = sp.bmat([[shifted, u], [u.T, -m]], format="csc") if n_run else shifted.tocsc()
    try:
        lu = splu(a, permc_spec=PERMC, diag_pivot_thresh=0.0, options={"SymmetricMode": True})
    except RuntimeError:
        return None
    if not (lu.perm_r == lu.perm_c).all():
        return None
    return int((lu.U.diagonal() < 0).sum()) - n_run - n_mode


def _modes(sys: PlaneSystem, solve, cap: np.ndarray, phi0: np.ndarray, sigma: float, lam_cut: float,
           expected: int | None) -> tuple[np.ndarray, np.ndarray, np.ndarray, str | None]:
    """(λ (M,) ascending, φ (N, M) C-normalised, J (R, M) the runs' -I_r, short) of the modes with λ <= lam_cut
    (module docstring: the top of S = P C^1/2 (Γ - σC)^-1 C^1/2 P). expected (_count_below, None: unknown) sets
    eigsh's k; each further round deflates the modes found so far and looks for the rest (Lanczos can miss a copy of a
    multiple eigenvalue: a rectangle's lattice has them), up to LOCK_ROUNDS. short is None, "coarse" where half the
    operator's rank lies below lam_cut (h far too coarse for f_top) or "missed" where fewer than expected were found
    (expected None: the rounds did not pass lam_cut)."""
    n = len(cap)
    sq = np.sqrt(cap)
    y0 = sq[:, None] * phi0  # orthonormal

    def apply(y: np.ndarray, lock: np.ndarray) -> np.ndarray:  # S with the columns of lock deflated too
        y = y.reshape(n, -1)
        y = y - y0 @ (y0.T @ y) - lock @ (lock.T @ y)
        x, _ = solve(sq[:, None] * y)
        x *= sq[:, None]
        return x - y0 @ (y0.T @ x) - lock @ (lock.T @ x)

    n_op = int((cap > 0).sum()) - y0.shape[1]  # S's rank at most
    short = None
    if n_op <= 0:
        theta, y = np.zeros(0), np.zeros((n, 0))
    elif n_op <= DENSE_MAX:  # every mode
        s = apply(np.eye(n), np.zeros((n, 0)))
        sym = 0.5 * (s + s.T)
        try:
            theta, y = eigh(sym, subset_by_index=[n - n_op, n - 1])
        except LinAlgError:  # LAPACK's dsyevr can report an internal error (scipy 1.17.1, Windows): the full D&C solve
            theta, y = eigh(sym, driver="evd")
            theta, y = theta[n - n_op:], y[:, n - n_op:]  # the largest n_op, ascending as the subset call gives them
    else:
        if expected is None:  # Weyl: modes up to k^2 = λ mu0 eps of a plane of area A ~ A k^2 / (4 pi), per cavity
            d = np.array([c.d for c in sys.cavities])
            er = np.array([c.eps_r for c in sys.cavities])
            area = np.bincount(sys.cavity_of, weights=sys.c_geom, minlength=len(d)) * d
            k = int(WEYL_MARGIN * (area * lam_cut * MU0 * EPS0 * er).sum() / (4 * math.pi)) + WEYL_EXTRA
        else:
            k = expected + WEYL_EXTRA
        theta, y = np.zeros(0), np.zeros((n, 0))  # the modes found within the cut
        for rnd in range(LOCK_ROUNDS):
            k = min(k, n_op // 2 - y.shape[1])
            if k < 1:
                short = "coarse"
                break
            op = LinearOperator((n, n), matvec=lambda x, lock=y: apply(x, lock), dtype=np.float64)
            # a new start vector each round: the last one's part in a multiple eigenvalue's space was found already;
            # seeded, so the same system gives the same modes bit for bit
            v0 = np.random.default_rng(rnd).standard_normal(n)
            t_new, y_new = eigsh(op, k=k, which="LA", tol=EIG_TOL, v0=v0)
            within = (t_new > 0) & (sigma + 1 / np.where(t_new > 0, t_new, 1.0) <= lam_cut)
            theta, y = np.r_[theta, t_new[within]], np.c_[y, y_new[:, within]]
            beyond = not within.all()  # this round reached past the cut
            if expected is None and beyond or expected is not None and len(theta) >= expected:
                break
            k = expected - len(theta) + WEYL_EXTRA if expected is not None else int(1.5 * k) + WEYL_EXTRA
        else:
            short = "missed"
    keep = theta > 0
    lam = sigma + 1 / theta[keep]
    y = y[:, keep]
    order = np.argsort(lam)
    lam, y = lam[order], y[:, order]
    within = lam <= lam_cut
    lam, y = lam[within], y[:, within]
    phi, j_m = solve(sq[:, None] * y)
    norm = 1 / np.sqrt((cap[:, None] * phi**2).sum(axis=0))  # C-normalised (it is (λ - σ) to eigsh's accuracy)
    return lam, phi * norm, j_m * norm, short


def guard(model: ModalModel, sys: PlaneSystem, f_check: np.ndarray, attach: Callable[[np.ndarray, float], np.ndarray],
          eps_scales=(0.95, 1.0, 1.05)) -> float:
    """The worst relative error |attach(Z_modal) - attach(Z_direct)| / |attach(Z_direct)| (elementwise, if attach
    returns an array) over the frequencies f_check (Hz) and eps_scales, Z_direct = z_vias_direct (full Z', the
    model's ΔL): the check the run signs off the modal sweep with (spec §5.4: 0.5 %)."""
    f_check = np.atleast_1d(np.asarray(f_check, dtype=np.float64))
    vp = model.static_l.shape[0]
    if int((sys.port_of >= 0).sum()) != vp or model.dl.shape != (len(sys.vias),) * 2:
        raise ValueError("guard: the model was not built from this PlaneSystem")
    worst = 0.0
    for es in eps_scales:
        for f, zm in zip(f_check, model.z_vias(f_check, es)):
            zd = z_vias_direct(sys, float(f), es, dl=model.dl)
            a, b = np.asarray(attach(zm, float(f))), np.asarray(attach(zd, float(f)))
            diff, den = np.abs(a - b), np.abs(b)
            err = np.where(den > 0, diff / np.where(den > 0, den, 1.0), np.where(diff > 0, np.inf, 0.0))
            worst = max(worst, float(err.max(initial=0.0)))
    return worst
