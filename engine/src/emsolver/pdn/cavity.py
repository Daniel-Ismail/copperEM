"""Rectangular power/ground plane-pair cavity: modal sum self-impedance at one port.

Z(w) = jw mu0 d / (a b) * sum_{(m,n) != (0,0)} chi_m^2 chi_n^2 N_mn^2 / (k_mn^2 - k^2)
with N_mn = cos(m pi x / a) cos(n pi y / b) sinc(m w_p / 2a) sinc(n w_p / 2b), chi_0 = 1,
chi_m>0 = sqrt 2, and a lossy wavenumber k^2 = w^2 mu0 eps (1 - j (tan_d + delta_s / d)):
dielectric loss plus conductor loss of the two plates. The (0,0) term is the static plane
capacitance, which the caller adds in parallel with the decaps (see run.py).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..constants import EPS0, MU0, RHO_CU_20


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


def plane_capacitance(p: CavityPlane, eps_scale: float = 1.0) -> float:
    area = p.area if p.area is not None else p.a * p.b
    return EPS0 * p.eps_r * eps_scale * area / p.d


def z_cavity(p: CavityPlane, f: np.ndarray, m_max: int = 14, n_max: int = 8, eps_scale: float = 1.0) -> np.ndarray:
    f = np.asarray(f, dtype=np.float64)
    w = 2 * np.pi * f
    eps = EPS0 * p.eps_r * eps_scale
    delta_s = np.minimum(np.sqrt(RHO_CU_20 / (np.pi * np.maximum(f, 1.0) * MU0)), p.t_cu)
    k2 = w**2 * MU0 * eps * (1 - 1j * (p.tan_d + delta_s / p.d))
    m, n = np.meshgrid(np.arange(m_max + 1), np.arange(n_max + 1), indexing="ij")
    m, n = m.ravel(), n.ravel()
    keep = (m + n) > 0
    m, n = m[keep], n[keep]
    chi = np.where(m > 0, 2.0, 1.0) * np.where(n > 0, 2.0, 1.0)
    x, y = p.port
    N = (np.cos(m * np.pi * x / p.a) * np.cos(n * np.pi * y / p.b)
         * np.sinc(m * p.port_w / (2 * p.a)) * np.sinc(n * p.port_w / (2 * p.b)))
    kmn2 = (m * np.pi / p.a) ** 2 + (n * np.pi / p.b) ** 2
    s = ((chi * N * N)[:, None] / (kmn2[:, None] - k2[None, :])).sum(axis=0)
    return 1j * w * MU0 * p.d / (p.a * p.b) * s
