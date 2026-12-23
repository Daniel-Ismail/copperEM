"""Validation case 2 (spec §8): the loop inductance of a via pair in a large plane pair against the exact two-cylinder
result L = (µ0 d / π) acosh(s / 2r) (image theory; not the thin-wire log form of the near-field correction).

A square plane pair, d = 0.1 mm, eps_r 4.3, tan_d 0.02 (hand-built cavity: no antipads, so the vias do not change
the mesh), two port vias of radius r = 0.15 mm at spacing s, s / r = 2.5 ... 60. direct.z_vias_direct at 1 MHz
(static regime: the first mode of the plane is above 1 GHz) with the simplified Z' (full_zs=False: ideal plates, as
the reference; the full Z' adds the plates' internal inductance, ~20 % of j w mu0 d at 1 MHz), and
L = Im(Z11 + Z22 - Z12 - Z21) / w: the plane-capacitance mode cancels (Z12 + Z21 is 2 Z12 by reciprocity, and with
both it cancels to rounding).

Grid (rulings R7.2, R7.3): h in {s/4, s/2, s, 2s} clipped to <= H_MAX = 1 mm (deduplicated), the plane's side
min(60 mm, 500 h) (<= 250 000 cells; s / side <= 0.008 where the side is cut, image error negligible). At each h,
N_FREE placements with the first via at a random point of a cell near the plane's centre and the second at s from it
in a random direction, and for h >= s N_SHARED more with both vias in one cell. The pairs of one h are ports of one
system (a via is an open port while another is driven, and the cavity has no antipads: each pair's 2 x 2 block is that
of the pair alone, checked once per case), kept PAIR_PITCH apart. Tolerance 3 % for every placement.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from shapely.geometry import MultiPolygon, box

from emsolver.constants import MU0
from emsolver.pdn.plane.cavities import Cavity
from emsolver.pdn.plane.direct import z_vias_direct
from emsolver.pdn.plane.mesh import H_MAX, build_system
from emsolver.pdn.plane.ports import Port, ViaNode

D, R_VIA, EPS_R, TAN_D, T_CU = 0.1e-3, 0.15e-3, 4.3, 0.02, 35e-6
SIDE_MAX, CELLS_PER_SIDE = 60e-3, 500
F = 1e6
N_FREE, N_SHARED = 6, 6
PAIR_PITCH = 2e-3  # between the cells of the pairs' first vias (>= 2 cells)
LOOP = np.array([1.0, -1.0])


def _h_set(s: float) -> list[float]:
    return sorted({min(x, H_MAX) for x in (s / 4, s / 2, s, 2 * s)})


def _cavity(side: float) -> Cavity:
    sq = MultiPolygon([box(0, 0, side, side)])
    return Cavity(0, "In1.Cu", "In2.Cu", "In2.Cu", "In1.Cu", D, EPS_R, TAN_D, T_CU, T_CU, sq, sq.area, ())


def _placements(s: float, h: float, side: float, rng: np.random.Generator) -> list[tuple[np.ndarray, np.ndarray]]:
    """(a, b) per pair, m: a at a random point of its cell (a 4 x 3 block of cells PAIR_PITCH apart around the
    centre), b at s from a in a random direction, redrawn until every via is 4 r from every other pair's (and, for the
    N_SHARED placements, b in a's cell)."""
    step = max(2, math.ceil(PAIR_PITCH / h))
    centre = math.floor(side / 2 / h)
    pairs: list[tuple[np.ndarray, np.ndarray]] = []
    for k, shared in enumerate([False] * N_FREE + [True] * (N_SHARED if h >= s else 0)):
        cell = np.array([centre + (k % 4 - 2) * step, centre + (k // 4 - 1) * step])
        while True:
            a = (cell + rng.uniform(0, 1, 2)) * h
            t = rng.uniform(0, 2 * math.pi)
            b = a + s * np.array([math.cos(t), math.sin(t)])
            if shared and not (np.floor(b / h) == cell).all():
                continue
            if all(math.dist(p, q) >= 4 * R_VIA for pair in pairs for p in pair for q in (a, b)):
                break
        pairs.append((a, b))
    return pairs


def _z(pairs: list[tuple[np.ndarray, np.ndarray]], side: float, h: float) -> np.ndarray:
    """z_vias_direct of one system with a single-via port per via (pair k: columns 2k, 2k + 1)."""
    ports = []
    for k, pair in enumerate(pairs):
        for j, xy in enumerate(pair):
            node = ViaNode(f"V{k}.{j}", "VDD", 0, (float(xy[0]), float(xy[1])), R_VIA, 1)
            ports.append(Port(f"P{k}.{j}", "decap", f"P{k}.{j}", node.xy, "F.Cu", (node,), (0.0,), ()))
    return z_vias_direct(build_system([_cavity(side)], ports, [], h), F, full_zs=False)


def _loop_l(z: np.ndarray, k: int) -> float:
    return float((LOOP @ z[2 * k:2 * k + 2, 2 * k:2 * k + 2] @ LOOP).imag / (2 * math.pi * F))


@pytest.mark.parametrize("s_over_r", [2.5, 5, 10, 30, 60])
def test_via_pair_inductance(s_over_r):
    """Every placement at every h of the set within 3 % of (µ0 d / π) acosh(s / 2r) (module docstring)."""
    s = s_over_r * R_VIA
    exact = MU0 * D / math.pi * math.acosh(s / (2 * R_VIA))
    for h in _h_set(s):
        side = min(SIDE_MAX, CELLS_PER_SIDE * h)
        pairs = _placements(s, h, side, np.random.default_rng([round(10 * s_over_r), round(1e7 * h)]))
        assert len(pairs) == N_FREE + (N_SHARED if h >= s else 0)
        z = _z(pairs, side, h)
        errors = [_loop_l(z, k) / exact - 1 for k in range(len(pairs))]
        assert max(abs(e) for e in errors) < 0.03, (h, errors)
        if h == max(_h_set(s)):  # the pairs do not see each other: one alone gives its block
            assert _loop_l(_z(pairs[:1], side, h), 0) == pytest.approx(_loop_l(z, 0), rel=1e-9)
    if s_over_r <= 5:  # h = s and 2s (<= 1 mm) are in the set: both vias in one cell among the placements
        assert max(_h_set(s)) >= s
