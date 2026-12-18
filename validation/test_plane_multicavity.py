"""Validation cases 4 and 4b (spec §8): two cavities sharing a plate, coupled by stitching vias, against analytic
cavity Z matrices joined by the stitches' plate-segment inductances; and the low-frequency resistance of a plane pair
against the DC solver.

Case 4. GND In1 / VDD In2 / GND In3 (cases.six_layer_gnd_vdd_gnd), 80 x 50 mm, both gaps d = 0.2 mm, eps_r 4.3,
tan_d 0.02, 35 um plates: two equal rectangular cavities sharing the VDD plate. Four GND stitches (0.2 mm drill,
barrel radius r = 0.125 mm) 3 mm in from the corners join In1 and In3 through the VDD plate. P1 is a one-pin part on
F.Cu at (24, 20) mm whose VDD via enters the top cavity (In1/In2); P2 one on B.Cu at (52, 35) mm whose VDD via enters
the bottom cavity (In2/In3), so Z21 crosses from one cavity to the other through the stitches alone. 2D side:
find_cavities, find_ports (P1, P2 one node each; four stitches, signs +1 top / -1 bottom), direct.z_vias_direct at
h = mesh.auto_h (1 mm) and h / 2, the full Z'.

Reference: each cavity a RectModel (validation/segmentation.py: the modal sum with its (0, 0) term) with square ports
of side r / 0.447049 (ruling R10.1) at its port via and the four stitches: Z_t (P1, S1..S4) and Z_b (P2, S1..S4). A
stitch current I_k flows down the via from In1 to In3: it enters the top cavity as +I_k (from its reference plate
towards its rail plate) and the bottom one as -I_k, and the barrel through the VDD plate between them carries it:
V_b,k - V_t,k = V(In1) - V(In3) = j w L I_k, L = mu0 t / (2 pi) ln(r_antipad / r) with t = 35 um the VDD plate and
r_antipad = r + 0.2 mm (the VDD fill reaches the barrel: no antipad is drawn, the ports.py fallback) = 6.689 pH, the
formula Stitch.plate_l uses (computed here; the 2D side's stitches are checked to carry the same value). Eliminating
the stitch currents, with W = (Z_t,SS + Z_b,SS + j w L)^-1:

    Z11 = Z_t,PP - Z_t,PS W Z_t,SP,   Z22 = Z_b,PP - Z_b,PS W Z_b,SP,   Z21 = Z_b,PS W Z_t,SP = Z12.

Both sides carry the plane capacitance of the two cavities in parallel exactly, 1 / (Y' 2 a b) (with no stitch
current both cavities at one voltage is an eigenmode of the stitched pair); it is taken out of both, as cases 1 and 3.
Tolerance (spec §8 case 4, rulings R10.2, R7.7): |Z11|, |Z21|, |Z22| of the h / 2 solve within 3 % of the reference at
41 frequencies 10 MHz - 1 GHz off resonance (5 % in f from every peak and dip of that entry's reference |Z|, 801-point
grid), every peak of the reference |Z11| and |Z21| matched within 3 % (refined), and h -> h / 2 under 3 %. The peaks
also carry a labelled regression pin of 0.1 %: the plate segments are only 6.7 pH against a ~0.17 nH stitch loop, so
they move |Z| by at most 0.9 % (Z21) but the stitch-loop resonance by 0.46 %, and that pin is what shows them in the 2D
solve.

Case 4b (ruling R10.3). The L of case 3 (cases.shape_board "L": VDD In2 over GND In1, d = 0.1 mm, 35 um plates), P1
and P2 one VDD via each. 2D: Re(Z11 + Z22 - 2 Z12) at 100 kHz (full Z': both plates' sheet resistance; the skin depth,
0.21 mm, is 6 x the plate) at auto_h and auto_h / 2: the resistance of the loop into P1 and out of P2, the current
going out on the VDD plate and back on the GND plate (the plane capacitance cancels in the combination). DC:
dc.run_dc on each plate alone, the same board with the pins on that net: VDD (P1 the 1 V source, P2 drawing 1 A) and
GND likewise, the vias' drill set to 2 r (the DC model reads a via's drill as its barrel's outer diameter: r_w = drill
/ 2 in the plane, ports.py reads drill / 2 + plating; with 2 r both see the same barrel). Each DC drop includes the two
barrels from the F.Cu pads to the plate in series (the source pad is held at its voltage, the sink pad is one node),
subtracted with the DC model's own barrel conductance (dc.vias.via_segment_conductance over the stackup's
z_center(F.Cu, plate)): 0.263 mOhm each to In2, 0.131 mOhm to In1. R_DC = R_VDD + R_GND, within 15 % of the 2D's
(spec §5.1; with h -> h / 2 under 3 % and run_dc converged).

Measured (h / 2): case 4 within 0.06 % off resonance (|Z21|; |Z11|, |Z22| 0.035 %), peaks within 0.006 %; case 4b
-0.04 % (4.3105 mOhm against 2 x 2.1561 mOhm).
"""

from __future__ import annotations

import math
from dataclasses import replace
from functools import cache

import numpy as np
import pytest
from cases import shape_board, six_layer_gnd_vdd_gnd
from scipy.optimize import minimize_scalar
from segmentation import Material, RectModel, via_square

from emsolver.constants import MU0, PLATING_DEFAULT_M, RHO_CU_20
from emsolver.dc import Rail, Terminal, run_dc
from emsolver.dc.vias import via_segment_conductance
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.direct import z_vias_direct
from emsolver.pdn.plane.mesh import auto_h, build_system
from emsolver.pdn.plane.nearfield import near_correction
from emsolver.pdn.plane.ports import find_ports
from emsolver.project import RailSpec

MM = 1e-3
A, B, D, EPS_R, TAN_D, T_CU = 80 * MM, 50 * MM, 0.2 * MM, 4.3, 0.02, 35e-6
R_VIA = 0.1e-3 + PLATING_DEFAULT_M  # the boards' vias: 0.2 mm drill
STITCH = [(3 * MM, 3 * MM), (A - 3 * MM, 3 * MM), (3 * MM, B - 3 * MM), (A - 3 * MM, B - 3 * MM)]
P1, P2 = (24 * MM, 20 * MM), (52 * MM, 35 * MM)
PLATE_L = MU0 * T_CU / (2 * math.pi) * math.log((R_VIA + 0.2e-3) / R_VIA)  # the VDD plate's barrel segment, H
MATERIAL = Material(D, EPS_R, TAN_D, T_CU, full_zs=True)
F = np.logspace(7, 9, 41)
FINE = np.logspace(7, 9, 801)
NEAR = 0.05
ENTRIES = ((0, 0), (1, 0), (1, 1))
PEAK_ENTRIES = ((0, 0), (1, 0))
TOL, H_CHANGE = 0.03, 0.03
# regression pin, not the spec tolerance: measured 0.006 %; the plate segments alone move the stitch-loop
# resonance by 0.46 %, so this is what shows they are in the 2D's stitch runs
PEAK_PIN = 1e-3


def _extrema(mag: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    inner = mag[1:-1]
    return (np.flatnonzero((inner > mag[:-2]) & (inner > mag[2:])) + 1,
            np.flatnonzero((inner < mag[:-2]) & (inner < mag[2:])) + 1)


def _part(ref: str, xy: tuple[float, float], layer: str) -> dict:
    return {"ref": ref, "kind": "decap", "at": xy, "pins": [(0.0, 0.0, "VDD", True)], "pkg": "", "layer": layer}


class _Reference:
    """Case 4's reference (module docstring): the two cavities' RectModels joined through the stitches."""

    def __init__(self):
        w = via_square(R_VIA)
        boxes = [[[x - w / 2, x + w / 2, y - w / 2, y + w / 2] for x, y in (p, *STITCH)] for p in (P1, P2)]
        self.top, self.bottom = (RectModel(A, B, bx, MATERIAL) for bx in boxes)

    def z(self, f) -> np.ndarray:
        """(F, 2, 2) between P1 and P2 at f (Hz)."""
        f = np.atleast_1d(np.asarray(f, dtype=np.float64))
        zt, zb = self.top.z(f), self.bottom.z(f)
        jwl = (2j * np.pi * f * PLATE_L)[:, None, None] * np.eye(len(STITCH))
        inv = np.linalg.inv(zt[:, 1:, 1:] + zb[:, 1:, 1:] + jwl)  # W
        out = np.empty((len(f), 2, 2), dtype=np.complex128)
        out[:, 0, 0] = zt[:, 0, 0] - (zt[:, :1, 1:] @ inv @ zt[:, 1:, :1])[:, 0, 0]
        out[:, 1, 1] = zb[:, 0, 0] - (zb[:, :1, 1:] @ inv @ zb[:, 1:, :1])[:, 0, 0]
        out[:, 1, 0] = (zb[:, :1, 1:] @ inv @ zt[:, 1:, :1])[:, 0, 0]
        out[:, 0, 1] = (zt[:, :1, 1:] @ inv @ zb[:, 1:, :1])[:, 0, 0]
        return out


@cache
def _stitched_plane():
    """{h: (PlaneSystem, ΔL)} of case 4's board at auto_h and auto_h / 2."""
    board = six_layer_gnd_vdd_gnd(a=A, b=B, d=D, eps_r=EPS_R, stitch=STITCH,
                                  parts=[_part("P1", P1, "F.Cu"), _part("P2", P2, "B.Cu")])
    cavs, _ = find_cavities(board, "VDD", "GND")
    ports, stitches, notes = find_ports(board, RailSpec("VDD", 1.0, "", []), cavs, ["P1", "P2"])
    assert [(c.upper, c.lower) for c in cavs] == [("In1.Cu", "In2.Cu"), ("In2.Cu", "In3.Cu")] and not notes
    assert [[(n.cavity, n.sign) for n in p.nodes] for p in ports] == [[(0, 1)], [(1, 1)]]
    assert sorted(s.nodes[0].xy for s in stitches) == sorted(STITCH)
    for st in stitches:  # the 2D side's stitch is the reference's: +1 top, -1 bottom, the same plate segment
        assert [(n.cavity, n.sign) for n in st.nodes] == [(0, 1), (1, -1)] and st.nodes[0].r == pytest.approx(R_VIA)
        assert st.plate_l == pytest.approx((PLATE_L,), rel=1e-12)
    h = auto_h(cavs, ports, stitches, float(F[-1]))
    out = {}
    for hh in (h, h / 2):
        s = build_system(cavs, ports, stitches, hh)
        assert len(s.run_l) == len(STITCH)
        out[hh] = s, near_correction(s)[0]
    return out


def _mode00(f: np.ndarray) -> np.ndarray:
    """The plane-capacitance term of the two cavities in parallel, 1 / (Y' 2 a b) (module docstring)."""
    return MATERIAL.mode00(f, 2 * A * B)


def _peak(fun, lo: float, hi: float, xatol: float) -> float:
    """The frequency of the largest fun(f) in [lo, hi] (bounded scalar search)."""
    return minimize_scalar(lambda f: -fun(f), method="bounded", bounds=(lo, hi), options={"xatol": xatol}).x


def _entry_mag(z_of, e: tuple[int, int]):
    """f -> |Z_e(f) - the two cavities' plane-capacitance term|, z_of(f) the (2, 2) matrix at one frequency."""
    return lambda f: abs(z_of(f)[e] - _mode00(np.array([f]))[0])


def test_two_cavities_stitched_vs_analytic():
    """Z11, Z21, Z22 of the 2D solve (h / 2) within 3 % of the stitched analytic cavities off resonance, every
    reference peak of |Z11| and |Z21| within 3 %, h -> h / 2 under 3 % (module docstring)."""
    ref_model = _Reference()
    fine = np.abs(ref_model.z(FINE) - _mode00(FINE)[:, None, None])
    m00 = _mode00(F)[:, None, None]
    ref = ref_model.z(F) - m00
    systems = _stitched_plane()
    h, h2 = sorted(systems, reverse=True)
    z = {hh: np.array([z_vias_direct(s, fk, dl=dl) for fk in F]) - m00 for hh, (s, dl) in systems.items()}
    np.testing.assert_allclose(ref[:, 0, 1], ref[:, 1, 0], rtol=1e-9)

    for e in ENTRIES:
        peaks, dips = _extrema(fine[:, e[0], e[1]])
        off = np.all([np.abs(F / FINE[i] - 1) > NEAR for i in (*peaks, *dips)], axis=0)
        assert off.sum() >= 30
        err = np.abs(z[h2][:, e[0], e[1]]) / np.abs(ref[:, e[0], e[1]]) - 1
        assert np.abs(err[off]).max() < TOL, (e, err[off])
        change = np.abs(z[h][:, e[0], e[1]]) / np.abs(z[h2][:, e[0], e[1]]) - 1
        assert np.abs(change[off]).max() < H_CHANGE, (e, change[off])

    s, dl = systems[h2]
    n_peaks = 0
    for e in PEAK_ENTRIES:
        peaks, _ = _extrema(fine[:, e[0], e[1]])
        for i in peaks:
            n_peaks += 1
            f_ref = _peak(_entry_mag(lambda f: ref_model.z(f)[0], e), FINE[i - 1], FINE[i + 1], 1e-7 * FINE[i])
            win = ((1 - NEAR) * f_ref, (1 + NEAR) * f_ref)
            f_2d = _peak(_entry_mag(lambda f: z_vias_direct(s, f, dl=dl), e), *win, 1e-5 * f_ref)
            assert win[0] * 1.001 < f_2d < win[1] / 1.001
            assert f_2d == pytest.approx(f_ref, rel=TOL), (e, f_2d, f_ref)
            assert f_2d == pytest.approx(f_ref, rel=PEAK_PIN), (e, f_2d, f_ref)
    assert n_peaks >= 4  # the stitch-loop resonance and the (1, 0) mode, each in Z11 and Z21


# ---- case 4b ------------------------------------------------------------------------------------------------------

F_LOW = 1e5
TOL_4B = 0.15  # spec §5.1, §8 case 4b
PIN_4B = 0.01  # regression pin, not the spec tolerance: measured -0.04 %


def _dc_plate_resistance(net: str) -> tuple[float, bool]:
    """(plate resistance between P1's and P2's via barrels on `net`'s plate of the L, converged): run_dc's drop at
    1 A less the two barrels from the F.Cu pads to the plate (module docstring)."""
    board = shape_board("L", d=0.1e-3, net=net)
    board = replace(board, vias=[replace(v, drill=2 * R_VIA) for v in board.vias])
    plate = "In2.Cu" if net == "VDD" else "In1.Cu"
    res = run_dc(board, Rail(net, Terminal("P1", voltage=1.0), [Terminal("P2", current=1.0)]))
    barrel = 1.0 / via_segment_conductance(2 * R_VIA, PLATING_DEFAULT_M, board.stackup.z_center("F.Cu", plate),
                                           RHO_CU_20)
    return res.solution.max_drop - 2 * barrel, res.converged


def test_low_frequency_resistance_vs_dc_solver():
    """Re(Z11 + Z22 - 2 Z12) at 100 kHz of the L's two port vias (h / 2) within 15 % of run_dc's VDD + GND plate
    resistance between the same barrels; h -> h / 2 under 3 % (module docstring)."""
    board = shape_board("L", d=0.1e-3)
    cavs, _ = find_cavities(board, "VDD", "GND")
    ports, stitches, _ = find_ports(board, RailSpec("VDD", 1.0, "", []), cavs, ["P1", "P2"])
    assert [len(p.nodes) for p in ports] == [1, 1] and all(p.nodes[0].r == pytest.approx(R_VIA) for p in ports)
    h = auto_h(cavs, ports, stitches, 1e9)
    loop = np.array([1.0, -1.0])
    r_2d = {hh: float((loop @ z_vias_direct(build_system(cavs, ports, stitches, hh), F_LOW) @ loop).real)
            for hh in (h, h / 2)}
    assert abs(r_2d[h] / r_2d[h / 2] - 1) < H_CHANGE

    plates = [_dc_plate_resistance(net) for net in ("VDD", "GND")]
    assert all(conv for _, conv in plates)
    r_dc = sum(r for r, _ in plates)
    assert r_2d[h / 2] == pytest.approx(r_dc, rel=TOL_4B)
    assert r_2d[h / 2] == pytest.approx(r_dc, rel=PIN_4B)
