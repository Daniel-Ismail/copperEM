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
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ..constants import EPS0, MU0, RHO_CU_20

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


def z_cavity(p: CavityPlane, f: np.ndarray, eps_scale: float = 1.0) -> np.ndarray:
    f = np.asarray(f, dtype=np.float64)
    w = 2 * np.pi * f
    eps = EPS0 * p.eps_r * eps_scale
    delta_s = np.minimum(np.sqrt(RHO_CU_20 / (np.pi * np.maximum(f, 1.0) * MU0)), p.t_cu)
    k2 = w**2 * MU0 * eps * (1 - 1j * (p.tan_d + delta_s / p.d))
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
    return 1j * w * MU0 * p.d / (p.a * p.b) * (s0 + k2 * s1)
