"""References of the plane-model validation cases that more than one module uses: the validation tests and
validation/make_plane_cases.py (which writes the run-time gate's reference file, engine/src/emsolver/pdn/
plane_cases.json). Validation only: nothing here comes from the 2D plane solver.

- stitched_cavities (case 4): two analytic rectangle cavities (segmentation.RectModel) sharing a plate, joined through
  stitching vias whose barrel through the shared plate is a plate-segment inductance.
- dc_plate_resistance (case 4b): the DC solver's plate resistance between two via barrels of the case 3 L.
- legacy_reference (case 8): the legacy PDN model with its lumped plane capacitance as lossy as its modal sum's (0, 0)
  term.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
from cases import shape_board
from segmentation import Material, RectModel, via_square

from emsolver.constants import EPS0, MU0, PLATING_DEFAULT_M, RHO_CU_20
from emsolver.dc import Rail, Terminal, run_dc
from emsolver.dc.vias import via_segment_conductance
from emsolver.pdn.cavity import CavityPlane, _k2, plane_capacitance, z_cavity
from emsolver.pdn.elements import Decap, Vrm
from emsolver.pdn.run import _y_lumped


class StitchedCavities:
    """Validation case 4's reference: an a x b cavity above and one below a shared plate (each a RectModel of
    `material`), a port via p1 into the top one, p2 into the bottom one, and stitches at `stitch` (x, y) joining the
    outer plates through the shared one, each via a square port of side via_square(r) (ruling R10.1). A stitch current
    I_k flows down the via: +I_k into the top cavity, -I_k into the bottom one, and V_b,k - V_t,k = j w plate_l I_k.
    With W = (Z_t,SS + Z_b,SS + j w plate_l)^-1 the stitch currents are eliminated:
    Z11 = Z_t,PP - Z_t,PS W Z_t,SP, Z22 = Z_b,PP - Z_b,PS W Z_b,SP, Z21 = Z_b,PS W Z_t,SP = Z12."""

    def __init__(self, a: float, b: float, material: Material, p1, p2, stitch, r: float, plate_l: float):
        w = via_square(r)
        boxes = [[[x - w / 2, x + w / 2, y - w / 2, y + w / 2] for x, y in (p, *stitch)] for p in (p1, p2)]
        self.top, self.bottom = (RectModel(a, b, bx, material) for bx in boxes)
        self.n_stitch, self.plate_l = len(stitch), plate_l

    def z(self, f) -> np.ndarray:
        """(F, 2, 2) between p1 and p2 at f (Hz)."""
        f = np.atleast_1d(np.asarray(f, dtype=np.float64))
        zt, zb = self.top.z(f), self.bottom.z(f)
        jwl = (2j * np.pi * f * self.plate_l)[:, None, None] * np.eye(self.n_stitch)
        inv = np.linalg.inv(zt[:, 1:, 1:] + zb[:, 1:, 1:] + jwl)  # W
        out = np.empty((len(f), 2, 2), dtype=np.complex128)
        out[:, 0, 0] = zt[:, 0, 0] - (zt[:, :1, 1:] @ inv @ zt[:, 1:, :1])[:, 0, 0]
        out[:, 1, 1] = zb[:, 0, 0] - (zb[:, :1, 1:] @ inv @ zb[:, 1:, :1])[:, 0, 0]
        out[:, 1, 0] = (zb[:, :1, 1:] @ inv @ zt[:, 1:, :1])[:, 0, 0]
        out[:, 0, 1] = (zt[:, :1, 1:] @ inv @ zb[:, 1:, :1])[:, 0, 0]
        return out


def dc_plate_resistance(net: str, r_via: float, d: float = 0.1e-3) -> tuple[float, bool]:
    """(plate resistance between P1's and P2's via barrels on `net`'s plate of the case 3 L (shape_board, VDD In2
    over GND In1, d apart), converged): run_dc's drop at 1 A (P1 the 1 V source, P2 drawing 1 A, the pins on `net`)
    less the two barrels from the F.Cu pads to the plate, with the vias' drill set to 2 r_via (the DC model reads the
    drill as the barrel's outer diameter) and subtracted with the DC model's own barrel conductance."""
    board = shape_board("L", d=d, net=net)
    board = replace(board, vias=[replace(v, drill=2 * r_via) for v in board.vias])
    plate = "In2.Cu" if net == "VDD" else "In1.Cu"
    res = run_dc(board, Rail(net, Terminal("P1", voltage=1.0), [Terminal("P2", current=1.0)]))
    barrel = 1.0 / via_segment_conductance(2 * r_via, PLATING_DEFAULT_M, board.stackup.z_center("F.Cu", plate),
                                           RHO_CU_20)
    return res.solution.max_drop - 2 * barrel, res.converged


def legacy_reference(plane: CavityPlane, f: np.ndarray, decaps: list[Decap], vrm: Vrm, esl_s: float = 1.0,
                     der_s: float = 1.0) -> np.ndarray:
    """Validation case 8's reference: the legacy model (pdn/run.py _z_total) with its lumped plane capacitance taking
    the loss its own modal sum gives the (0, 0) term, Y_00 = j w C (1 - j (tan_d + delta_s / d)) = j w C k^2 /
    (w^2 mu0 eps) with cavity._k2's k^2: 1 / (run._y_lumped(no plane) + Y_00) + cavity.z_cavity(port)."""
    f = np.asarray(f, dtype=np.float64)
    w = 2 * np.pi * f
    eps = EPS0 * plane.eps_r
    y00 = 1j * w * plane_capacitance(plane) * _k2(plane, f, eps) / (w**2 * MU0 * eps)
    return 1 / (_y_lumped(f, decaps, vrm, None, esl_s, der_s) + y00) + z_cavity(plane, f)
