"""Validation case 1 (spec §8): the 2D plane solver on a rectangle against the analytic modal sum of pdn/cavity.py,
with the same Z' on both sides (the simplified one, full_zs=False, and the full one, full_zs=True).

Fringing (Task 20d item 2). find_cavities grows each cavity by Hammerstad's edge extension (Cavity.edge_m) unless
fringing=False. test_rect_matches_modal_sum checks the discretisation of the cavity as drawn (magnetic walls at the
copper's edge), so it turns the switch off: the modal sum is of the a x b rectangle. test_rect_fringing_matches_the_
grown_rectangle checks the switch's default on case 6's plane (20 x 20 mm, d 0.2 mm, eps_r 4.3, where the full-wave's
plane capacitance is 1.8 % above the plates', validation/test_fullwave_rect.py) against the modal sum, its (0, 0) term
included, of the rectangle grown by the published extension on every side, the ports kept where they are.

The plane pair is 93 x 34 mm, d = 75 um, eps_r 4.2, tan_d 0.02, 35 um plates (plane_pair_board, find_cavities). The
port is a w x w square of uniform current centred at (0.2 a, 0.3 b), w = 1, 4 and 10 mm: the current distribution
cavity.py's sinc factors describe (ruling P4), injected as each cell's overlap with the square / w^2 into
direct.z_cells_direct. The transfer Z is the mean voltage over a second w x w square at (0.7 a, 0.7 b): away from the
port, from the plate's centre lines (nodal lines of the odd modes) and from its edges (cavity.transfer_map with
obs_w = w). cavity.py leaves out the (0, 0) term (the plane capacitance), which the 2D solve includes: it is taken out
of the 2D result as cavity.py's own (0, 0) term, -Z' / (a b k^2) = 1 / (Y' a b), so the comparison is of the
spreading and modal part that cavity.py computes, at every frequency (at 10 MHz the plane capacitance is ~2000 x the
spreading; with it left in, the low end would check the capacitance alone).

Grid (ruling R7.4): h = min(1 mm, w / 2) and h / 2; the tolerances on the h / 2 result: |Z| within 1 % at 41
frequencies 10 MHz - 1 GHz off resonance, every peak of |Z| within 0.5 % (refined on both sides); and h -> h / 2
changes |Z| by < 3 % off resonance (Task 11's convergence threshold). Off resonance: more than 5 % (in f) from every
peak and every dip of the reference |Z| (anti-resonances and zeros: next to a zero the relative error of |Z| is
unbounded). The band holds one mode (1, 0) at ~0.78 GHz; the 1 mm port's self Z (full Z') has a zero at ~0.99 GHz.
"""

from __future__ import annotations

from functools import cache

import numpy as np
import pytest
import scipy.sparse as sp
from cases import plane_pair_board
from scipy.optimize import minimize_scalar

from emsolver.constants import EPS0, MU0
from emsolver.pdn.cavity import CavityPlane, _full_zs, _k2, transfer_map, z_cavity
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.direct import z_cells_direct
from emsolver.pdn.plane.mesh import PlaneSystem, build_system

A, B, D, EPS_R, TAN_D, T_CU = 93e-3, 34e-3, 75e-6, 4.2, 0.02, 35e-6
PORT = (0.2 * A, 0.3 * B)
OBS = (0.7 * A, 0.7 * B)
F = np.logspace(7, 9, 41)
FINE = np.logspace(7, 9, 1001)  # the reference's peaks and dips are found on this grid, then refined
NEAR = 0.05  # within this relative distance in f of a peak or dip of the reference: on resonance
H_MAX = 1e-3


@cache
def _cavities():
    """The 93 x 34 mm cavity as drawn: the fringing switch off (module docstring)."""
    cavs, _ = find_cavities(plane_pair_board(a=A, b=B, d=D, eps_r=EPS_R, tan_d=TAN_D, t_cu=T_CU), "VDD", "GND",
                            fringing=False)
    assert len(cavs) == 1 and cavs[0].d == pytest.approx(D) and cavs[0].eps_r == pytest.approx(EPS_R)
    assert cavs[0].edge_m == 0.0
    return cavs


def _square(sys: PlaneSystem, xy: tuple[float, float], w: float) -> np.ndarray:
    """(N,) uniform current over the w x w square centred at xy: each cell's overlap area with it / w^2."""
    g, idx = sys.grids[0], sys.node_index[0]
    xe, ye = g.x0 + np.arange(g.nx + 1) * g.h, g.y0 + np.arange(g.ny + 1) * g.h
    ox = np.clip(np.minimum(xe[1:], xy[0] + w / 2) - np.maximum(xe[:-1], xy[0] - w / 2), 0, None)
    oy = np.clip(np.minimum(ye[1:], xy[1] + w / 2) - np.maximum(ye[:-1], xy[1] - w / 2), 0, None)
    share = np.outer(oy, ox) / w**2
    on = share > 0
    assert (idx[on] >= 0).all() and share.sum() == pytest.approx(1.0, rel=1e-12)
    inj = np.zeros(len(sys.c_geom))
    inj[idx[on]] = share[on]
    return inj


def _reference(p: CavityPlane, f: np.ndarray, full_zs: bool) -> np.ndarray:
    """(2, len(f)): cavity.py's self Z at the port and transfer Z to the square at OBS (no (0, 0) term)."""
    xs, ys = np.array([OBS[0]]), np.array([OBS[1]])
    transfer = [transfer_map(p, fk, xs, ys, p.port_w, full_zs=full_zs)[0, 0] for fk in f]
    return np.stack([z_cavity(p, f, full_zs=full_zs), np.array(transfer)])


def _mode00(p: CavityPlane, f: float, full_zs: bool) -> complex:
    """The (0, 0) term cavity.py's modal sum leaves out, -Z' / (a b k^2), with its own Z' and k^2."""
    fa = np.array([f])
    if full_zs:
        zp, k2 = _full_zs(p, fa, 1.0)
    else:
        zp, k2 = 1j * 2 * np.pi * fa * MU0 * p.d, _k2(p, fa, EPS0 * p.eps_r)
    return complex(-zp[0] / (p.a * p.b * k2[0]))


def _plane(sys: PlaneSystem, inj: sp.csc_matrix, p: CavityPlane, f: float, full_zs: bool) -> np.ndarray:
    """(2,) the 2D self and transfer Z at f, the (0, 0) term taken out."""
    z = z_cells_direct(sys, f, inj, full_zs=full_zs)
    return np.array([z[0, 0], z[1, 0]]) - _mode00(p, f, full_zs)


def _extrema(mag: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Indices into FINE of the interior local maxima and minima of mag."""
    inner = mag[1:-1]
    return (np.flatnonzero((inner > mag[:-2]) & (inner > mag[2:])) + 1,
            np.flatnonzero((inner < mag[:-2]) & (inner < mag[2:])) + 1)


@pytest.mark.parametrize("full_zs", [False, True])
@pytest.mark.parametrize("port_w", [1e-3, 4e-3, 10e-3])
def test_rect_matches_modal_sum(full_zs, port_w):
    """Self and transfer Z of the 2D solve (h / 2) within 1 % of cavity.py off resonance, every peak within 0.5 %,
    h -> h / 2 under 3 % (module docstring)."""
    h = min(H_MAX, port_w / 2)
    p = CavityPlane(A, B, D, EPS_R, TAN_D, PORT, port_w, t_cu=T_CU)
    ref, fine = _reference(p, F, full_zs), _reference(p, FINE, full_zs)
    plane, systems = {}, {}
    for hh in (h, h / 2):
        s = build_system(_cavities(), [], [], hh)
        inj = sp.csc_matrix(np.c_[_square(s, PORT, port_w), _square(s, OBS, port_w)])
        systems[hh] = s, inj
        plane[hh] = np.array([_plane(s, inj, p, f, full_zs) for f in F]).T

    for k in (0, 1):  # self, transfer
        peaks, dips = _extrema(np.abs(fine[k]))
        assert len(peaks) >= 1  # the (1, 0) mode
        off = np.all([np.abs(F / FINE[i] - 1) > NEAR for i in (*peaks, *dips)], axis=0)
        assert off.sum() >= 30
        err = np.abs(plane[h / 2][k]) / np.abs(ref[k]) - 1
        assert np.abs(err[off]).max() < 0.01, (k, err)
        change = np.abs(plane[h][k]) / np.abs(plane[h / 2][k]) - 1
        assert np.abs(change[off]).max() < 0.03, (k, change)

        s, inj = systems[h / 2]
        for i in peaks:
            f_ref = minimize_scalar(lambda f: -abs(_reference(p, np.array([f]), full_zs)[k, 0]), method="bounded",
                                    bounds=(FINE[i - 1], FINE[i + 1]), options={"xatol": 1e-7 * FINE[i]}).x
            lo, hi = (1 - NEAR) * f_ref, (1 + NEAR) * f_ref
            f_2d = minimize_scalar(lambda f: -abs(_plane(s, inj, p, f, full_zs)[k]), method="bounded",
                                   bounds=(lo, hi), options={"xatol": 1e-5 * f_ref}).x
            assert lo * 1.001 < f_2d < hi / 1.001  # a maximum inside the window, not its edge
            assert f_2d == pytest.approx(f_ref, rel=5e-3)


# Case 6's plane pair (validation/test_fullwave_rect.py): 20 x 20 mm, d 0.2 mm, FR-4, its ports' places
A6, D6, EPS6 = 20e-3, 0.2e-3, 4.3
P6, Q6 = (5e-3, 6e-3), (14e-3, 13e-3)
F6 = np.logspace(7, np.log10(4.5e9), 41)
FINE6 = np.logspace(7, np.log10(4.5e9), 1001)


def _hammerstad(w: float, h: float, eps_r: float) -> float:
    """Hammerstad's edge extension (E. O. Hammerstad, Proc. 5th European Microwave Conf., 1975, pp. 268-272, as in
    C. A. Balanis, Antenna Theory, 3rd ed., eqs. 14-1 and 14-2), restated here from the source."""
    e_reff = (eps_r + 1) / 2 + (eps_r - 1) / 2 * (1 + 12 * h / w) ** -0.5
    return 0.412 * h * (e_reff + 0.3) * (w / h + 0.264) / ((e_reff - 0.258) * (w / h + 0.8))


def test_rect_fringing_matches_the_grown_rectangle():
    """The fringing switch's default (find_cavities, Cavity.edge_m): the 2D self Z at P6 and transfer Z to Q6 (2 mm
    squares, the (0, 0) term included: the plane capacitance is what fringing adds to) within 1 % of the modal sum on
    the rectangle grown by Hammerstad's extension dl on every side ((a + 2 dl)^2, the ports at the same place on the
    plate), off resonance, 10 MHz - 4.5 GHz; the (1, 0) peak within 0.5 %. Measured: 0.47 % (self), 0.38 %
    (transfer), the peak -0.32 %. Without the growth (FRINGING off) the plane capacitance reads 1.9 % low: 19.7 % and
    16.7 % off resonance, the peak +0.61 %, and the test fails."""
    board = plane_pair_board(a=A6, b=A6, d=D6, eps_r=EPS6, tan_d=TAN_D, t_cu=T_CU)
    cavs, _ = find_cavities(board, "VDD", "GND")
    dl = _hammerstad(A6, D6, EPS6)
    assert len(cavs) == 1 and cavs[0].edge_m == pytest.approx(dl, rel=1e-9) and 0.09e-3 < dl < 0.1e-3
    side, w = A6 + 2 * dl, 2e-3
    p = CavityPlane(side, side, D6, EPS6, TAN_D, (P6[0] + dl, P6[1] + dl), w, t_cu=T_CU)

    def ref(f):
        transfer = [transfer_map(p, fk, np.array([Q6[0] + dl]), np.array([Q6[1] + dl]), w)[0, 0] for fk in f]
        m00 = np.array([_mode00(p, fk, False) for fk in f])
        return np.stack([z_cavity(p, f) + m00, np.array(transfer) + m00])

    s = build_system(cavs, [], [], 0.5e-3)
    inj = sp.csc_matrix(np.c_[_square(s, P6, w), _square(s, Q6, w)])

    def plane(f):
        z = z_cells_direct(s, f, inj, full_zs=False)
        return np.array([z[0, 0], z[1, 0]])

    r, fine = ref(F6), ref(FINE6)
    z2d = np.array([plane(f) for f in F6]).T
    for k in (0, 1):
        peaks, dips = _extrema(np.abs(fine[k]))
        off = np.all([np.abs(F6 / FINE6[i] - 1) > NEAR for i in (*peaks, *dips)], axis=0)
        assert off.sum() >= 25
        err = np.abs(z2d[k]) / np.abs(r[k]) - 1
        assert np.abs(err[off]).max() < 0.01, (k, err)
    i = _extrema(np.abs(fine[0]))[0][0]  # the first resonance of the self Z
    f_ref = FINE6[i]
    f_2d = minimize_scalar(lambda f: -abs(plane(f)[0]), method="bounded", bounds=(0.95 * f_ref, 1.05 * f_ref),
                           options={"xatol": 1e-5 * f_ref}).x
    assert f_2d == pytest.approx(f_ref, rel=5e-3)
