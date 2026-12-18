"""Validation case 8 (spec §8): legacy equivalence of the attach math. With every element spread uniformly over the
plane, each couples only through the constant mode, which is what the legacy model (pdn/run.py) assumes; the plane
model's pad-port matrix with the elements attached (network.z_elements, network.z_in) then reproduces the legacy Z(f).

Geometry, matched to the legacy model. The plane pair of case 1: 93 x 34 mm, d = 75 um, eps_r 4.2, tan_d 0.02, 35 um
plates (plane_pair_board, find_cavities: one rectangular cavity, which is also pdn.run.find_plane's rectangle). The load
U1 is a 4 x 4 pin part (VDD/GND checkerboard, 1 mm pitch) at (0.3 a, 0.4 b); the legacy model's port is a square of
side port_w = 3 mm (the spread of U1's VDD pads, find_plane_and_layers) at the centroid of those pads, and cavity.py's
sinc factors are uniform current over that square, so the plane model's load port is that current distribution
(ruling P4, as case 1): each cell's overlap with the square / port_w^2, into direct.z_cells_direct. Every decap part
and the VRM is spread uniformly: weights c_geom / sum(c_geom) (coverage h^2 / d, one cavity). The identical spread
columns are one excitation of z_cells_direct; Z_board repeats its rows. Simplified Z' (full_zs=False: ideal plates in
the series term, the plates' loss in the wavenumber), as cavity.z_cavity's default that the legacy model uses.

Elements, far closure, no branches. The decap groups carry a total ESL (body + far-closure mounting, the legacy
model's per-part value), typed and confirmed, so z_elements uses it whole; their sum over each group's parts is
elements.z_decap. The VRM is z_vrm. Corners: nominal and (ESL x 1.2, derate x 0.8) on the same Z_board.

Reference, and the one departure from legacy's literal Z(f). run._z_total is 1 / (Y_vrm + sum Y_decap + j w C) +
z_cavity(port): its lumped plane capacitance j w C is lossless, while the same model's modes carry the loss
tan_d + delta_s / d (cavity._k2), and the plane model's constant mode carries that same loss (its shunt admittance Y'
per cell, full_zs=False). At the plane-capacitance / decap-ESL anti-resonance (0.59 GHz here) the lossless capacitance
gives a peak of 29 ohm where the lossy one gives 2.8 ohm, and a deeper dip after it: the plane model differs from the
literal _z_total by -90 % to +126 % from 0.47 GHz up (+137 % at the ESL x 1.2, derate x 0.8 corner), and by at most
0.35 % below 0.4 GHz (measured). That is a modelling difference of the legacy model, not of the attach. The reference
here is the legacy model with its lumped plane capacitance taking the loss its own modal sum gives the (0, 0) term:
Y_00 = j w C (1 - j (tan_d + delta_s / d)) = j w C k^2 / (w^2 mu0 eps) with cavity._k2's k^2, i.e.
1 / (run._y_lumped(no plane) + Y_00) + cavity.z_cavity(port).

Tolerance: |Z_in| within 1 % at 161 log-spaced frequencies 1e5..1e9 Hz plus every local maximum and minimum of the
reference |Z| (9, refined), at h = 0.5 mm (case 1's grid rule, min(1 mm, port_w / 2) / 2; 12 648 unknowns).
Measured: 0.054 % (nominal), 0.060 % (corner), both at 1 GHz.

With the decaps at the load port instead (test_decaps_at_load_differ_from_legacy), the plane model is meant to differ:
the spreading from the load to the decaps, which the legacy model puts in series with them, is no longer there.
"""

from __future__ import annotations

from functools import cache

import numpy as np
import pytest
import scipy.sparse as sp
from cases import plane_pair_board
from scipy.optimize import minimize_scalar

from emsolver.constants import EPS0, MU0
from emsolver.pdn.cavity import _k2, plane_capacitance, z_cavity
from emsolver.pdn.elements import Decap, Vrm
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.direct import z_cells_direct
from emsolver.pdn.plane.mesh import build_system
from emsolver.pdn.plane.network import z_elements, z_in
from emsolver.pdn.plane.ports import Port
from emsolver.pdn.run import _y_lumped, _z_total, find_plane_and_layers

MM = 1e-3
A, B, D, EPS_R, TAN_D, T_CU = 93e-3, 34e-3, 75e-6, 4.2, 0.02, 35e-6
H = 0.5e-3
F = np.logspace(5, 9, 161)
FINE = np.logspace(5, 9, 4001)  # the reference's peaks and dips are found on this grid, then refined
TOL = 0.01


def _refs(first: int, n: int) -> tuple[str, ...]:
    return tuple(f"C{k}" for k in range(first, first + n))


# far-closure total ESL per part (body + mounting to the far plane), typed and confirmed: z_elements uses it whole
DECAPS = [Decap("C1 group 100n 0402", 10, 100e-9, 0.020, 0.70e-9, 0.9, "datasheet", True, _refs(1, 10)),
          Decap("C11 group 1u 0603", 4, 1e-6, 0.010, 0.90e-9, 0.8, "datasheet", True, _refs(11, 4)),
          Decap("C15 group 10u 0805", 2, 10e-6, 0.005, 1.10e-9, 0.6, "datasheet", True, _refs(15, 2))]
VRM = Vrm(1e-3, 1e-9, "default")
CORNERS = [(1.0, 1.0), (1.2, 0.8)]


def _load_part():
    pins = [((i - 1.5) * MM, (j - 1.5) * MM, "VDD" if (i + j) % 2 == 0 else "GND", True)
            for i in range(4) for j in range(4)]
    return {"ref": "U1", "kind": "load", "at": (0.3 * A, 0.4 * B), "pkg": "BGA-16", "pins": pins}


@cache
def _setup():
    """(legacy CavityPlane, PlaneSystem at H, injections (N, 2): [load square, uniform spread])."""
    board = plane_pair_board(a=A, b=B, d=D, eps_r=EPS_R, tan_d=TAN_D, t_cu=T_CU, parts=[_load_part()])
    plane, warnings, _ = find_plane_and_layers(board, "VDD", "GND", "U1")
    assert warnings == [] and plane.port_w == pytest.approx(3 * MM) and plane.a == pytest.approx(A)
    cavs, _ = find_cavities(board, "VDD", "GND")
    assert len(cavs) == 1 and cavs[0].area == pytest.approx(plane.area, rel=1e-9)
    s = build_system(cavs, [], [], H)
    g, idx = s.grids[0], s.node_index[0]
    (cx, cy), w = (plane.origin[0] + plane.port[0], plane.origin[1] + plane.port[1]), plane.port_w
    xe, ye = g.x0 + np.arange(g.nx + 1) * g.h, g.y0 + np.arange(g.ny + 1) * g.h
    ox = np.clip(np.minimum(xe[1:], cx + w / 2) - np.maximum(xe[:-1], cx - w / 2), 0, None)
    oy = np.clip(np.minimum(ye[1:], cy + w / 2) - np.maximum(ye[:-1], cy - w / 2), 0, None)
    share = np.outer(oy, ox) / w**2
    on = share > 0
    assert (idx[on] >= 0).all() and share.sum() == pytest.approx(1.0, rel=1e-12)
    load = np.zeros(len(s.c_geom))
    load[idx[on]] = share[on]
    return plane, s, sp.csc_matrix(np.c_[load, s.c_geom / s.c_geom.sum()])


def _ports(decap_col: int) -> tuple[list[Port], list[int], int]:
    """The ports (each decap part, the load U1, the VRM U5), the injection column of each (0 the load square, 1 the
    uniform spread; decaps on decap_col, the VRM spread) and the load's index."""
    refs = [r for d in DECAPS for r in d.refs]
    ports = [Port(r, "decap", r, (0.0, 0.0), "F.Cu", (), (), ()) for r in refs]
    ports += [Port("U1", "load", "U1", (0.0, 0.0), "F.Cu", (), (), ()),
              Port("U5", "vrm", "U5", (0.0, 0.0), "F.Cu", (), (), ())]
    return ports, [decap_col] * len(refs) + [0, 1], len(refs)


def _z_board(f: np.ndarray, cols: list[int]) -> np.ndarray:
    """(F, P, P): z_cells_direct of the two injections, its rows and columns repeated per port."""
    _, s, inj = _setup()
    out = np.empty((len(f), len(cols), len(cols)), dtype=np.complex128)
    for k, fk in enumerate(f):
        out[k] = z_cells_direct(s, float(fk), inj, full_zs=False)[np.ix_(cols, cols)]
    return out


def _reference(f: np.ndarray, esl_s: float = 1.0, der_s: float = 1.0) -> np.ndarray:
    """The legacy model with its lumped plane capacitance as lossy as its modal sum's (0, 0) term (docstring)."""
    plane, _, _ = _setup()
    w = 2 * np.pi * f
    eps = EPS0 * plane.eps_r
    y00 = 1j * w * plane_capacitance(plane) * _k2(plane, f, eps) / (w**2 * MU0 * eps)
    return 1 / (_y_lumped(f, DECAPS, VRM, None, esl_s, der_s) + y00) + z_cavity(plane, f)


def _extrema() -> np.ndarray:
    """The frequencies of every interior local maximum and minimum of the nominal reference |Z|, refined."""
    mag = np.abs(_reference(FINE))
    inner = mag[1:-1]
    at = np.flatnonzero(((inner > mag[:-2]) & (inner > mag[2:])) | ((inner < mag[:-2]) & (inner < mag[2:]))) + 1
    out = []
    for i in at:
        sign = -1.0 if mag[i] > mag[i - 1] else 1.0
        res = minimize_scalar(lambda x: sign * abs(_reference(np.array([x]))[0]), method="bounded",
                              bounds=(FINE[i - 1], FINE[i + 1]), options={"xatol": 1e-7 * FINE[i]})
        out.append(res.x)
    return np.array(out)


@cache
def _uniform_sweep() -> tuple[np.ndarray, np.ndarray]:
    ext = _extrema()
    assert len(ext) >= 4  # decap series resonances, anti-resonances, the plane's (1, 0) mode
    f = np.sort(np.r_[F, ext])
    ports, cols, _ = _ports(decap_col=1)
    return f, _z_board(f, cols)


@pytest.mark.parametrize("esl_s, der_s", CORNERS)
def test_legacy_equivalence_uniform_spread(esl_s, der_s):
    """Every element spread over all cells: |Z_in| at U1 within 1 % of the legacy model (docstring) over 1e5..1e9 Hz,
    every peak and dip included."""
    f, zb = _uniform_sweep()
    ports, _, load = _ports(decap_col=1)
    z = z_in(zb, z_elements(f, ports, DECAPS, VRM, esl_s, der_s), load)
    err = np.abs(z) / np.abs(_reference(f, esl_s, der_s)) - 1
    assert np.abs(err).max() < TOL, (f[np.argmax(np.abs(err))], err)


def test_decaps_at_load_differ_from_legacy():
    """The decaps on the load's own port (the VRM still spread): the legacy model's series spreading is gone. In the
    capacitive regime (100 kHz) the two agree within 1 %; from 20 to 200 MHz (decaps inductive, the VRM's 1 nH out
    of play) legacy - plane model = the spreading z_cavity at the port within 2 % (the closed form's own error is
    (f / f_ar)^4 <= 1.3 % at 200 MHz, f_ar ~ 0.59 GHz the plane capacitance / ESL anti-resonance, plus the grid's
    0.2 %; measured 0.07 % at 100 kHz, 0.02 / 0.13 / 0.26 / 1.36 % at 20 / 50 / 100 / 200 MHz), and the plane model
    is the lower (0.27 to 0.49 x the legacy |Z|)."""
    plane, _, _ = _setup()
    f = np.array([1e5, 2e7, 5e7, 1e8, 2e8])
    ports, cols, load = _ports(decap_col=0)
    z = z_in(_z_board(f, cols), z_elements(f, ports, DECAPS, VRM), load)
    legacy = _z_total(f, DECAPS, VRM, plane)
    assert abs(z[0]) == pytest.approx(abs(legacy[0]), rel=TOL)
    spread = z_cavity(plane, f[1:])
    assert np.abs((legacy[1:] - z[1:]) / spread - 1).max() < 0.02
    assert (np.abs(z[1:]) < np.abs(legacy[1:])).all()
