"""Rectangular power/ground plane-pair cavity: modal sum self-impedance at one port.

Z(w) = jw mu0 d / (a b) * sum_{(m,n) != (0,0)} chi_m^2 chi_n^2 N_mn^2 / (k_mn^2 - k^2)
with N_mn = cos(m pi x / a) cos(n pi y / b) sinc(m w_p / 2a) sinc(n w_p / 2b), chi_0 = 1,
chi_m>0 = sqrt 2, and a lossy wavenumber k^2 = w^2 mu0 eps (1 - j (tan_d + delta_s / d)):
dielectric loss plus conductor loss of the two plates. The (0,0) term is the static plane
capacitance, which the caller adds in parallel with the decaps (see run.py).

Convergence. Below the first resonance the sum is the port's spreading inductance, and its
terms only die out once the port sinc factors have: a narrow port needs many modes (a 1 mm
port on the demo plane needs ~370 x 140; a fixed 14 x 8 read 27 % low). The sum is split as
    1 / (k_mn^2 - k^2) = 1 / k_mn^2 + k^2 / (k_mn^2 (k_mn^2 - k^2)).
The first (static) part does not depend on frequency and is summed once over every mode up to
mode_counts() (4 modes per port width along each axis: truncation < 0.05 %, validation case).
The second part falls off as k^2 / k_mn^4, so it is summed only over modes with
k_mn^2 <= K^2 = k_ref^2 / DYNAMIC_TOL, where k_ref is the largest wavenumber asked for (at
least that of 1 GHz); the modes left out change Z by less than DYNAMIC_TOL relative.

transfer_map() is the same sum from the port to other points, each observation point averaged
over a square of side obs_w (a sinc factor per axis, like the port's). It sums every mode up to
mode_counts() directly at one frequency: that equals the split sum above to DYNAMIC_TOL, and the
modes are separable, so a whole grid of points is two small matrix products.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ..constants import EPS0, MU0, RHO_CU_20
from .plane.physics import y_shunt, z_series, z_surface

MODES_PER_PORT = 4  # m_max >= 4 a / w_port, n_max >= 4 b / w_port
M_MIN, N_MIN = 14, 8
DYNAMIC_TOL = 1e-3
F_REF_MIN = 1e9  # the dynamic mode set is the same for every sweep up to 1 GHz (curve and markers agree)


@dataclass(frozen=True)
class CavityPlane:
    a: float  # x extent, m
    b: float  # y extent, m
    d: float  # plane separation, m
    eps_r: float
    tan_d: float
    port: tuple[float, float]  # port position from the plane's (min x, min y) corner, m
    port_w: float  # port width, m
    area: float | None = None  # actual fill area if not a full rectangle, m^2
    t_cu: float = 35e-6  # plate thickness: caps the skin depth at low frequency
    origin: tuple[float, float] = (0.0, 0.0)  # board coordinates of the plane's (min x, min y) corner, m


def plane_capacitance(p: CavityPlane, eps_scale: float = 1.0) -> float:
    area = p.area if p.area is not None else p.a * p.b
    return EPS0 * p.eps_r * eps_scale * area / p.d


def mode_counts(p: CavityPlane) -> tuple[int, int]:
    """Highest mode index along x and y for a converged static sum (see module docstring)."""
    return (max(M_MIN, math.ceil(MODES_PER_PORT * p.a / p.port_w)),
            max(N_MIN, math.ceil(MODES_PER_PORT * p.b / p.port_w)))


def _axis(p: CavityPlane, count: int, length: float, pos: float) -> tuple[np.ndarray, np.ndarray]:
    """Per-axis mode factors chi^2 cos^2 sinc^2 and wavenumbers k = i pi / length, i = 0..count."""
    i = np.arange(count + 1)
    w = np.where(i > 0, 2.0, 1.0) * (np.cos(i * np.pi * pos / length) * np.sinc(i * p.port_w / (2 * length))) ** 2
    return w, i * np.pi / length


def _static_sum(wm, km, wn, kn, rows: int = 512) -> float:
    s = 0.0
    for i in range(0, len(wm), rows):
        kmn2 = km[i:i + rows, None] ** 2 + kn[None, :] ** 2
        t = wm[i:i + rows, None] * wn[None, :]
        if i == 0:
            kmn2[0, 0], t[0, 0] = 1.0, 0.0  # no (0, 0) term
        s += float((t / kmn2).sum())
    return s


def _k2(p: CavityPlane, f: np.ndarray, eps: float) -> np.ndarray:
    """Lossy wavenumber squared: dielectric loss plus conductor loss of the two plates."""
    delta_s = np.minimum(np.sqrt(RHO_CU_20 / (np.pi * np.maximum(f, 1.0) * MU0)), p.t_cu)
    return (2 * np.pi * f) ** 2 * MU0 * eps * (1 - 1j * (p.tan_d + delta_s / p.d))


def _full_zs(p: CavityPlane, f: np.ndarray, eps_scale: float) -> tuple[np.ndarray, np.ndarray]:
    """Series impedance Z' per square (both plates of thickness p.t_cu, RHO_CU_20) and k^2 = -Z' Y'."""
    zs = z_surface(f, RHO_CU_20, p.t_cu)
    zp = z_series(f, p.d, zs, zs)
    return zp, -zp * y_shunt(f, p.eps_r * eps_scale, p.tan_d, p.d)


def z_cavity(p: CavityPlane, f: np.ndarray, eps_scale: float = 1.0, *, full_zs: bool = False) -> np.ndarray:
    """Self-impedance at the port. full_zs=True replaces the lossy-wavenumber shortcut by the full per-square
    Z' = j w mu0 d + 2 Z_s (finite-thickness plates, RHO_CU_20), Y', k^2 = -Z' Y' and the prefactor
    Z' / (a b); the default is unchanged (it is the reference the legacy model is pinned to)."""
    f = np.asarray(f, dtype=np.float64)
    w = 2 * np.pi * f
    eps = EPS0 * p.eps_r * eps_scale
    if full_zs:
        zp, k2 = _full_zs(p, f, eps_scale)
    else:
        zp, k2 = 1j * w * MU0 * p.d, _k2(p, f, eps)
    m_max, n_max = mode_counts(p)
    wm, km = _axis(p, m_max, p.a, p.port[0])
    wn, kn = _axis(p, n_max, p.b, p.port[1])
    s0 = _static_sum(wm, km, wn, kn)
    # dynamic part: modes with k_mn <= K only
    f_ref = max(float(f.max()) if f.size else 0.0, F_REF_MIN)
    k_ref2 = (2 * np.pi * f_ref) ** 2 * MU0 * eps
    K2 = k_ref2 / DYNAMIC_TOL
    mi = np.flatnonzero(km**2 <= K2)
    ni = np.flatnonzero(kn**2 <= K2)
    kmn2 = km[mi, None] ** 2 + kn[None, ni] ** 2
    sel = (kmn2 <= K2) & (kmn2 > 0)
    wt = (wm[mi, None] * wn[None, ni])[sel]
    kk = kmn2[sel]
    s1 = ((wt / kk)[:, None] / (kk[:, None] - k2[None, :])).sum(axis=0)
    return zp / (p.a * p.b) * (s0 + k2 * s1)


def _cos_sinc(count: int, length: float, pos: np.ndarray, width: float) -> np.ndarray:
    """cos(i pi pos / length) sinc(i width / 2 length), i = 0..count: one row per position."""
    i = np.arange(count + 1)
    return np.cos(np.outer(pos, i) * (np.pi / length)) * np.sinc(i * width / (2 * length))


def transfer_map(p: CavityPlane, f: float, xs: np.ndarray, ys: np.ndarray, obs_w: float,
                 eps_scale: float = 1.0, *, full_zs: bool = False) -> np.ndarray:
    """Cavity transfer impedance (V at each point per 1 A into the port), shape (len(ys), len(xs)):
    xs and ys in m from the plane's min corner. The (0, 0) term is left out as in z_cavity; the
    port keeps its sinc factors, each observation point gets one of width obs_w, so at the port
    with obs_w = port_w this is z_cavity. Evaluated as Cy . C^T . Cx^T over every mode up to
    mode_counts(p) (full_zs as in z_cavity), with C[m, n] = chi_m^2 chi_n^2 N_m(port) N_n(port) / (k_mn^2 - k^2)."""
    eps = EPS0 * p.eps_r * eps_scale
    fa = np.array([f], dtype=np.float64)
    if full_zs:
        zp, k2a = _full_zs(p, fa, eps_scale)
        zp, k2 = complex(zp[0]), complex(k2a[0])
    else:
        zp, k2 = 1j * 2 * np.pi * f * MU0 * p.d, complex(_k2(p, fa, eps)[0])
    m_max, n_max = mode_counts(p)
    chi_m = np.where(np.arange(m_max + 1) > 0, 2.0, 1.0)
    chi_n = np.where(np.arange(n_max + 1) > 0, 2.0, 1.0)
    px = chi_m * _cos_sinc(m_max, p.a, np.array([p.port[0]]), p.port_w)[0]
    py = chi_n * _cos_sinc(n_max, p.b, np.array([p.port[1]]), p.port_w)[0]
    km = np.arange(m_max + 1) * np.pi / p.a
    kn = np.arange(n_max + 1) * np.pi / p.b
    den = km[:, None] ** 2 + kn[None, :] ** 2 - k2
    den[0, 0] = 1.0
    c = px[:, None] * py[None, :] / den
    c[0, 0] = 0.0  # no (0, 0) term: the plane capacitance is lumped by the caller
    cx = _cos_sinc(m_max, p.a, np.asarray(xs, dtype=np.float64), obs_w)
    cy = _cos_sinc(n_max, p.b, np.asarray(ys, dtype=np.float64), obs_w)
    return zp / (p.a * p.b) * ((cy @ c.T) @ cx.T)
