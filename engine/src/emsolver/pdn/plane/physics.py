"""Plate-pair physics per square of a plane cavity (SI units).

Z_s(f) = (rho / delta) (1 + j) coth((1 + j) t / delta), delta = sqrt(rho / (pi f mu0)): the surface impedance of a
plate of thickness t, whose DC limit is rho / t and whose skin-effect limit is (rho / delta)(1 + j).
Z'(f) = j w mu0 d + Z_s,upper + Z_s,lower is the series impedance of the pair per square (ohm), and
Y'(f) = j w eps0 eps_r (1 - j tan_d) / d the shunt admittance per square (S per square metre of plane).
The cavity wavenumber is k^2 = -Z' Y'.
"""

from __future__ import annotations

import numpy as np

from ...constants import EPS0, MU0

_THIN = 1e-2  # t / delta below this: the 2-term series of coth replaces the closed form (exact to ~1e-10)


def z_surface(f: np.ndarray, rho: float, t: float) -> np.ndarray:
    """Surface impedance (ohm per square) of a plate of resistivity rho (ohm m) and thickness t (m).
    Exactly rho / t at f = 0, with no division warnings."""
    f = np.asarray(f, dtype=np.float64)
    out = np.full(f.shape, rho / t, dtype=np.complex128)
    pos = f > 0
    if not pos.any():
        return out
    fp = f[pos]
    delta = np.sqrt(rho / (np.pi * fp * MU0))
    x = t / delta
    zc = (1 + 1j) * x
    thin = x < _THIN
    # coth(z) = 1/z + z/3 - z^3/45 ...; Z_s = rho/t * z coth(z) = rho/t (1 + z^2/3 - z^4/45)
    z2 = zc**2
    series = (rho / t) * (1 + z2 / 3 - z2**2 / 45)
    with np.errstate(over="ignore", invalid="ignore"):
        closed = (rho / delta) * (1 + 1j) / np.tanh(np.where(thin, 1.0, zc))
    out[pos] = np.where(thin, series, closed)
    return out


def z_series(f: np.ndarray, d: float, zs_upper: np.ndarray, zs_lower: np.ndarray) -> np.ndarray:
    """Series impedance per square, j w mu0 d + Z_s,u + Z_s,l (ohm)."""
    f = np.asarray(f, dtype=np.float64)
    return 1j * 2 * np.pi * f * MU0 * d + zs_upper + zs_lower


def y_shunt(f: np.ndarray, eps_r: float, tan_d: float, d: float) -> np.ndarray:
    """Shunt admittance per square metre, j w eps0 eps_r (1 - j tan_d) / d (S/m^2)."""
    f = np.asarray(f, dtype=np.float64)
    return 1j * 2 * np.pi * f * EPS0 * eps_r * (1 - 1j * tan_d) / d
