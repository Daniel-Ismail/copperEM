"""Modal fast sweep of the plane system (spec §5.4; rulings R8.1-R8.5): the via-level Z between the port columns at
any frequency from one real factorisation, checked against direct.py's complex solve by guard().

Lossless system. With Ψ = V / (j w) per unknown and J = -I_r the stitch runs' currents (direct.py's system, multiplied
through by j w), per unit port current I_p:

    [ Γ0 - w^2 C   U  ] [ Ψ ]   [ B_p    ]
    [ U^T         -M  ] [ J ] = [ -Λ_rp  ],    Z = j w (B_p^T Ψ + Λ_pp - Λ_pr J),

Γ0 = sum_c k_geom_c / (mu0 d_c) (1/H), C = eps0 eps_r,c c_geom (F, diagonal, only semi-definite: cut cells with copper
on a face and none counted inside have c_geom = 0, M5.3), U = b run_cols, M = diag(run_l) + Λ_rr (H), Λ the near-field
ΔL (nearfield.near_correction) mapped to port columns and runs as in direct.py. Eliminating J gives
Z = j w (B~^T (Γ - w^2 C)^-1 B~ + Λ~_pp), Γ = Γ0 + U M^-1 U^T, B~ = B_p - U M^-1 Λ_rp, Λ~_pp = Λ_pp - Λ_pr M^-1 Λ_rp;
M^-1 is never formed: every solve goes through the augmented matrix (R8.2).

Spectrum. The pencil (Γ, C) has the constant modes Φ0 (λ = 0: E N of direct.py's constant_modes, a constant per
k_geom component joined by stitch runs, R7.6), the modes φ_m (Γ φ = λ_m C φ, λ_m = w_m^2, C-normalised) and
infinite eigenvalues on the null space of C, which carry no frequency dependence. So

    (Γ - w^2 C)^-1 = -Φ0 Φ0^T / w^2 + S0 + sum_m φ_m φ_m^T w^2 / (λ_m (λ_m - w^2)),

S0 the static part (Γ S0 = 1 - C Φ0 Φ0^T, Φ0^T C S0 = 0: Γ's pseudo-inverse on the non-constant charges, plus the
infinite modes). Expanding w^2 / (λ (λ - w^2)) = w^2 / λ^2 + w^4 / (λ^2 (λ - w^2)), the second static moment
sum_all g g^T / λ^2 = Ψ0^T C Ψ0 (Ψ0 = S0 B~, the static solution) is exact without modes, so only modes up to
λ_cut = w_ref^2 / sqrt(tol) are needed: those beyond change Z by w^4 / λ^3 per unit static w / λ, at most tol
relative to their static part (cavity.py's split stops at the first moment and needs λ_cut = w_ref^2 / tol, ~30 x the
modes: thousands on a 100 x 80 mm board at 1 GHz), w_ref = 2 pi f_top sqrt(EPS_SCALE_MAX).

How they are found (R8.2, R8.4). One real splu of the augmented matrix shifted to Γ - σC (σ = -SHIFT_FRAC w_top^2 < 0:
regular, Γ - σC is positive definite on the charges). The modes are the top of the symmetric operator
S = P C^1/2 (Γ - σC)^-1 C^1/2 P (P removes the constant modes C^1/2 Φ0, known exactly), by eigsh (ARPACK, standard
mode, seeded start vectors): eigenvalue θ = 1 / (λ - σ), eigenvector y, and φ = (λ - σ) (Γ - σC)^-1 C^1/2 y.
C^1/2 (never C^-1/2, no Cholesky of C) keeps zero-C unknowns harmless: S is zero on them, and φ, one solve away from
y, has no part in the infinite modes. The number of modes below λ_cut is counted exactly first (the inertia of the
augmented matrix shifted to λ_cut, one more LDL^T) and sets eigsh's k; Lanczos can miss a copy of a multiple
eigenvalue (a rectangle's lattice has them), so further rounds deflate the modes found and look for the rest until
the count is met (a Weyl estimate, raised until the cut is passed, where the count is not available). λ_m is then the
Rayleigh quotient of φ_m, and a system with few unknowns takes the whole spectrum densely. The static solution
comes from the same factorisation: Ψ_σ = (Γ - σC)^-1 B~ (B~ with its constant-mode charge taken out in the C metric),
corrected to σ = 0 exactly along the modes found (1/λ = 1/(λ - σ) - σ / (λ (λ - σ))), then one fixed-point step
Ψ = Ψ_σ - σ (Γ - σC)^-1 C Ψ for the rest (error |σ| / λ_cut ~ 1e-6 before it, its square after).

Losses (spec §5.4: first-order perturbation per mode; the plates' resistance in the static part). Per cavity c at f:
ρ_c = Z'_c / (j w mu0 d_c) (Z'_c = physics.z_series with the plates' Z_s, as direct.py's full_zs) scales the sheet and
the near-field ΔL of c (R7.5), β_c = 1 - j tan_d,c the shunt, eps_scale (the εr corner) the whole C. The via segments
of the runs (run_l) stay j w L. Energy split of the static solution: static_cav[c] = Ψ0^T Γ0_c Ψ0 + i^T ΔL_c i (i the
column currents: 1 on the port's own columns, the runs' currents on the stitch columns), static_seg = J0^T diag(run_l)
J0, which sum to static_l; moment_cav[c] = Ψ0^T C_c Ψ0. Per mode, mag_w[m, c] (Γ0_c and ΔL_c energy over λ_m, the rest
in the via segments) and loss_w[m, c] = φ^T C_c φ, which give ρ_m = sum_c mag_w ρ_c + (1 - sum_c mag_w) and
β_m = sum_c loss_w β_c. Then, w~_m^2 = eps_scale w^2 ρ_m β_m,

    Z(f) = G0 (sum_c eps_scale β_c const_c)^-1 G0^T / (j w)                       constant modes (exact)
         + j w (sum_c ρ_c static_cav[c] + static_seg)                              static, plate resistance in it
         + j w eps_scale w^2 sum_c ρ_c^2 β_c moment_cav[c]                         second moment, every mode
         + j w sum_m ρ_m w~_m^4 / (λ_m^2 (λ_m - w~_m^2)) phi_m phi_m^T            the modes' resonant rest

(G0 = B_p^T Φ0, const_c = Φ0^T C_c Φ0; phi_m = B~^T φ_m, the mode at the port columns). It is exact for one cavity
(one ρ, one β: the lossy pencil is the lossless one at the complex w^2 ρ β), and eps_scale enters exactly (C scales).
With cavities of different d, plates or εr, the static current split between cavities changes with ρ_c / ρ_c' at low
frequency and the modes' losses couple: both are first order (variational) here; the guard measures them.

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
from scipy.linalg import eigh, null_space
from scipy.sparse.linalg import LinearOperator, eigsh, splu

from ...constants import EPS0, MU0, RHO_CU_20
from ...notes import CAUTION, Note
from .direct import PERMC, constant_modes, rhs_block, z_vias_direct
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


@dataclass
class ModalModel:
    static_l: np.ndarray  # (Vp, Vp) real, H: the lossless static part (constant modes removed), ΔL included
    static_cav: np.ndarray  # (n_cav, Vp, Vp) real, H: its sheet + near-field energy in each cavity (scaled by ρ_c)
    static_seg: np.ndarray  # (Vp, Vp) real, H: its energy in the runs' via segments (run_l): static_l is the sum
    moment_cav: np.ndarray  # (n_cav, Vp, Vp) real, H^2 F: the second static moment Ψ0^T C_c Ψ0 per cavity
    c_total: np.ndarray  # (n_set,) F: plane capacitance of each constant-mode set (k_geom components joined by runs)
    set_of_port: np.ndarray  # (Vp,) constant-mode set of each port column
    const_g: np.ndarray  # (Vp, n_mode) the constant modes Φ0 (C-normalised) at the port columns
    const_c: np.ndarray  # (n_cav, n_mode, n_mode) Φ0^T C_c Φ0: their capacitance in each cavity (sum: identity)
    k2: np.ndarray  # (M,) eigenvalues λ_m = w_m^2, (rad/s)^2, of the lossless pencil (Γ, C) at eps_scale 1, ascending
    phi: np.ndarray  # (Vp, M) the modes at the port columns, B~^T φ_m (C-normalised φ_m)
    loss_w: np.ndarray  # (M, n_cav) electric energy fraction of each mode per cavity (its β_c weight)
    mag_w: np.ndarray  # (M, n_cav) magnetic energy fraction per cavity (its ρ_c weight); the rest in via segments
    d: np.ndarray  # (n_cav,) plate separation, m
    t_upper: np.ndarray  # (n_cav,) plate thicknesses, m
    t_lower: np.ndarray
    tan_d: np.ndarray  # (n_cav,)
    dl: sp.csr_matrix  # (V, V) ΔL, H, the model was built with (near_correction): the guard's direct solves reuse it
    notes: list[Note] = field(default_factory=list)  # near_correction's notes, passivity failures
    ok: bool = True  # False: not passive (notes say where): sweep with direct solves

    def z_vias(self, f: np.ndarray, eps_scale: float = 1.0) -> np.ndarray:
        """(F, Vp, Vp) complex via-level Z between the port columns at the frequencies f (Hz, > 0), C scaled by
        eps_scale (module docstring)."""
        f = np.atleast_1d(np.asarray(f, dtype=np.float64))
        if (f <= 0).any():
            raise ValueError("modal sweep: frequencies must be > 0 Hz")
        w = 2 * np.pi * f
        jw = 1j * w
        zp = np.stack([z_series(f, d, z_surface(f, RHO_CU_20, tu), z_surface(f, RHO_CU_20, tl))
                       for d, tu, tl in zip(self.d, self.t_upper, self.t_lower)], axis=1)  # (F, n_cav)
        rho = zp / (jw[:, None] * MU0 * self.d[None, :])
        beta = 1 - 1j * self.tan_d
        vp = self.static_l.shape[0]
        out = np.zeros((len(f), vp, vp), dtype=np.complex128)
        if self.const_g.shape[1]:
            cap = np.einsum("c,cij->ij", eps_scale * beta, self.const_c)
            z0 = self.const_g @ np.linalg.solve(cap, self.const_g.T)
            out += z0[None] / jw[:, None, None]
        out += jw[:, None, None] * (np.einsum("fc,cij->fij", rho, self.static_cav) + self.static_seg[None])
        out += (jw * eps_scale * w**2)[:, None, None] * np.einsum("fc,cij->fij", rho**2 * beta, self.moment_cav)
        if len(self.k2):
            rho_m = rho @ self.mag_w.T + (1 - self.mag_w.sum(axis=1))[None, :]  # (F, M)
            beta_m = self.loss_w @ beta
            wt2 = eps_scale * w[:, None] ** 2 * rho_m * beta_m[None, :]
            coef = jw[:, None] * rho_m * wt2**2 / (self.k2**2 * (self.k2 - wt2))
            out += np.einsum("pm,fm,qm->fpq", self.phi, coef, self.phi)
        return out


def _lossless(sys: PlaneSystem, dl: sp.csr_matrix, vp: int):
    """(Γ0, C, U, M, rc, Λ_rp (R, Vp) dense, Λ_pp (Vp, Vp) dense) of sys (module docstring)."""
    d = np.array([c.d for c in sys.cavities])
    er = np.array([c.eps_r for c in sys.cavities])
    gamma0 = (sp.diags(1.0 / (MU0 * d[sys.cavity_of])) @ sys.k_geom).tocsr()
    cap = EPS0 * er[sys.cavity_of] * sys.c_geom
    rc = sys.run_cols.tocsc()
    u = (sys.b @ rc).tocsc()
    m = (sp.diags(sys.run_l) + rc.T @ dl @ rc).tocsc()
    lam_rp = (rc.T @ dl[:, :vp]).toarray()
    return gamma0, cap, u, m, rc, lam_rp, dl[:vp, :vp].toarray()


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


def build_modal(sys: PlaneSystem, f_top: float, tol: float = 1e-3) -> ModalModel:
    """The modal model of sys for sweeps up to f_top (Hz): constant modes, static part, and the modes of the lossless
    pencil up to λ_cut = (2 pi f_top)^2 EPS_SCALE_MAX / sqrt(tol), so that the modes left out change Z by less than
    tol relative (module docstring). Passivity failures (R8.3) are CAUTION notes with ok = False."""
    if not f_top > 0:
        raise ValueError(f"build_modal: f_top must be > 0 Hz, got {f_top!r}")
    if not 0 < tol < 1:
        raise ValueError(f"build_modal: tol must be in (0, 1), got {tol!r}")
    n_unk, nv = sys.b.shape
    vp = int((sys.port_of >= 0).sum())
    if (sys.port_of[:vp] < 0).any():
        raise ValueError("build_modal: the ports' columns must come first in PlaneSystem (mesh.build_system)")
    n_cav = len(sys.cavities)
    dl, notes = near_correction(sys)
    dl = sp.csr_matrix(dl)
    gamma0, cap, u, m, rc, lam_rp, lam_pp = _lossless(sys, dl, vp)
    n_run = m.shape[0]
    ok = True
    if not _positive_definite(m):
        notes.append(Note("plane model: the stitch runs' inductance (via segments with their near-field coupling) is "
                          "not positive definite: swept with direct solves", CAUTION))
        ok = False

    # constant modes: E N of the k_geom components joined by runs, C-normalised (none where a group has no C)
    e, null, group = constant_modes(sys)
    c_set = e.T @ cap
    null = null[:, np.flatnonzero(abs(null.T) @ (c_set != 0))].toarray()
    gram = null.T @ (c_set[:, None] * null)
    gw, gv = np.linalg.eigh(gram) if len(gram) else (np.zeros(0), np.zeros((0, 0)))
    phi0 = e @ (null @ (gv / np.sqrt(gw)))  # (N, n_mode), Φ0^T C Φ0 = 1
    b_p = sys.b.tocsc()[:, :vp]
    const_g = np.asarray(b_p.T @ phi0).reshape(vp, phi0.shape[1])
    cav_of = sys.cavity_of
    on = [cav_of == c for c in range(n_cav)]
    const_c = np.array([phi0[o].T @ (cap[o, None] * phi0[o]) for o in on]).reshape(n_cav, *(gram.shape))
    n_grp = int(group.max()) + 1 if len(group) else 0
    c_total = np.bincount(group, weights=c_set, minlength=n_grp)
    port_set = np.asarray(e.indices[e.indptr[b_p.indices[b_p.indptr[:-1]]]]) if vp else np.zeros(0, dtype=np.int64)
    set_of_port = group[port_set] if vp else np.zeros(0, dtype=np.int64)

    # the shifted factorisation, applied to dense real blocks (V rows, R rows)
    w_top2 = (2 * math.pi * f_top) ** 2
    sigma = -SHIFT_FRAC * w_top2
    aug = sp.bmat([[gamma0 - sigma * sp.diags(cap), u], [u.T, -m]], format="csc") if n_run else \
        (gamma0 - sigma * sp.diags(cap)).tocsc()
    lu = splu(aug, permc_spec=PERMC)
    rows = n_unk + n_run

    def solve(rv: np.ndarray, rr: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
        """(Γ - σC)^-1 applied to the V-rows rv (n_unk, k) with run rows rr (n_run, k; None: 0): (Ψ, J)."""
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

    def deflate(x: np.ndarray) -> np.ndarray:  # x less its constant-mode part, in the C metric
        return x - phi0 @ (phi0.T @ (cap[:, None] * x))

    # modes
    lam_cut = w_top2 * EPS_SCALE_MAX / math.sqrt(tol)
    expected = _count_below(gamma0, cap, u, m, phi0.shape[1], lam_cut) if ok else None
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
    # per-mode energy: sheet + near field per cavity, via segments; λ = their sum (the Rayleigh quotient)
    vcav = np.array([v.cavity for v in sys.vias], dtype=np.int64)
    gphi = gamma0 @ phi
    i_m = rc @ j_m  # the modes' column currents (sign irrelevant: quadratic)
    di_m = dl @ i_m
    mag = np.array([(phi[o] * gphi[o]).sum(axis=0) + (i_m[vcav == c] * di_m[vcav == c]).sum(axis=0)
                    for c, o in enumerate(on)]).T.reshape(len(lam), n_cav)
    lam = mag.sum(axis=1) + (sys.run_l[:, None] * j_m**2).sum(axis=0)
    order = np.argsort(lam, kind="stable")  # the quotient may swap two nearly equal eigenvalues
    lam, phi, j_m, mag = lam[order], phi[:, order], j_m[:, order], mag[order]
    mag_w = mag / lam[:, None]
    loss_w = np.array([(cap[o, None] * phi[o] ** 2).sum(axis=0) for o in on]).T.reshape(len(lam), n_cav)
    if len(lam) and lam.min() < 0:
        notes.append(Note(f"plane model: a mode of the lossless plane system has negative w^2 ({lam.min():.3g} "
                          "(rad/s)^2): not passive, swept with direct solves", CAUTION))
        ok = False
    g = b_p.T @ phi - lam_rp.T @ j_m  # (Vp, M): B~^T φ

    # static solution: shifted solve, corrected to σ = 0 along the modes, one fixed-point step, constant part out
    b_perp = b_p.toarray() - cap[:, None] * (phi0 @ const_g.T)
    psi_s, j_s = solve(b_perp, -lam_rp)
    corr = (g / (lam * (lam - sigma))).T  # (M, Vp)
    psi = psi_s - sigma * (phi @ corr)
    dpsi, dj = solve(cap[:, None] * psi)
    psi = deflate(psi_s - sigma * dpsi)
    j_s = j_s - sigma * dj
    static_l = b_p.T @ psi + lam_pp - lam_rp.T @ j_s
    static_l = 0.5 * (static_l + static_l.T)

    # energy split per cavity: sheet (Γ0_c), near field (ΔL_c over the column currents), via segments, C_c moment
    cols = np.zeros((nv, vp))
    cols[:vp] = np.eye(vp)
    cols -= rc @ j_s  # each column's current per unit port current (a stitch column carries its run's -J)
    gpsi, dcols, cpsi = gamma0 @ psi, dl @ cols, cap[:, None] * psi
    static_cav = np.array([psi[o].T @ gpsi[o] + cols[vcav == c].T @ dcols[vcav == c] for c, o in enumerate(on)])
    static_cav = 0.5 * (static_cav + static_cav.transpose(0, 2, 1))
    static_seg = j_s.T @ (sys.run_l[:, None] * j_s)
    static_seg = 0.5 * (static_seg + static_seg.T)
    moment_cav = np.array([psi[o].T @ cpsi[o] for o in on])
    moment_cav = 0.5 * (moment_cav + moment_cav.transpose(0, 2, 1))

    # passivity of the static part on the port currents that charge no constant mode (M6.1)
    if vp:
        basis = null_space(const_g.T) if const_g.shape[1] else np.eye(vp)
        if basis.shape[1]:
            ev, evec = np.linalg.eigh(basis.T @ static_l @ basis)
            if ev[0] < -PSD_RTOL * max(abs(ev).max(), 1e-300):
                notes.append(Note(f"plane model: the static via-loop inductance is not passive (an eigenvalue of "
                                  f"{ev[0] * 1e12:.3g} pH) around vias {_cluster(sys, basis @ evec[:, 0])} (near-field "
                                  "terms of a dense via field): swept with direct solves", CAUTION))
                ok = False

    return ModalModel(
        static_l=static_l, static_cav=static_cav.reshape(n_cav, vp, vp), static_seg=static_seg,
        moment_cav=moment_cav.reshape(n_cav, vp, vp), c_total=c_total, set_of_port=set_of_port, const_g=const_g,
        const_c=const_c, k2=lam, phi=g, loss_w=loss_w, mag_w=mag_w, d=np.array([c.d for c in sys.cavities]),
        t_upper=np.array([c.t_upper for c in sys.cavities]), t_lower=np.array([c.t_lower for c in sys.cavities]),
        tan_d=np.array([c.tan_d for c in sys.cavities]), dl=dl, notes=notes, ok=ok)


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
        theta, y = eigh(0.5 * (s + s.T), subset_by_index=[n - n_op, n - 1])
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
