"""Via pairs whose spreads the mesh cut or moved (nearfield.py, "Spreads off their via"): informational rows, each
held to the common 15 % band.

A via beside a face with no copper (a hole, a slot, the plate's edge) has its bilinear spread cut on a coarse mesh,
and the lattice holds its current at the spread's centroid, off the via's centre. Such a barrel keeps its self term and
gets no pair term with another key (near_correction): the pair's mutual is the lattice's, between the spreads as
placed. This module measures what that costs on the sign-off meshes (h = 1 and 0.5 mm).

The board: a 20 x 20 mm plane pair (d 0.1 mm, eps_r 4.3, tan_d 0.02, ideal plates: full_zs=False), two port vias of
radius 0.01 mm, the loop L = Im(Z11 + Z22 - Z12 - Z21) / w at 1 MHz (direct.z_vias_direct with near_correction),
in five shapes:
- corner: the pair round the corner of a 1 x 1 mm square hole, 0.99 mm apart;
- side: the pair along one side of that hole, 0.6 mm apart;
- slot: the pair across a 0.6 x 4 mm slot, 1.1 mm apart;
- slot along: the pair along that slot's side, 0.9 mm apart;
- edge: the pair along the plate's edge, 0.3 mm in from it, 0.9 mm apart.
The reference is the same pair on a mesh fine enough that neither spread is cut (h = H_REF = 0.05 mm, where the
spreads hold their four cells and the near-field correction is that of two placed barrels; h = 0.0625 mm reads within
0.2 % of it). It is the 2D model refined, not an outside solver: these rows measure the coarse mesh's error on a cut
or moved spread against the model's own converged answer.

Each row (shape, h) is printed and must stay within TOL = 15 % of the reference (the common band of the path cases),
so a regression of the rule fails. At h = 1 mm every shape has a spread off its centre (the rule applies: no pair
term, dl[0, 1] == 0); at 0.5 mm the corner and the side do, and the slot, the slot along and the edge have their
spreads whole again (the plain pair term), so those rows show the step between the two. Measured: see
validation/README.md, "Via pairs with cut spreads".
"""

from __future__ import annotations

import functools
import math

import numpy as np
import pytest
from emsolver.pdn.plane.cavities import Cavity
from emsolver.pdn.plane.direct import z_vias_direct
from emsolver.pdn.plane.mesh import build_system
from emsolver.pdn.plane.nearfield import _displaced, _spread, near_correction
from emsolver.pdn.plane.ports import Port, ViaNode
from shapely.geometry import MultiPolygon, box

MM = 1e-3
D, EPS_R, TAN_D, T_CU, F = 0.1e-3, 4.3, 0.02, 35e-6, 1e6
R_VIA, SIDE = 0.01e-3, 20e-3
H_COARSE, H_REF = (1e-3, 0.5e-3), 0.05e-3
TOL = 0.15  # the common band (validation/test_plane_paths.py TOL_CASE)
LOOP = np.array([1.0, -1.0])
SHAPES = {  # hole (x0, y0, x1, y1) or None, via A, via B (m)
    "corner": ((10e-3, 10e-3, 11e-3, 11e-3), (9.8e-3, 10.5e-3), (10.5e-3, 9.8e-3)),
    "side": ((10e-3, 10e-3, 11e-3, 11e-3), (9.8e-3, 10.2e-3), (9.8e-3, 10.8e-3)),
    "slot": ((10e-3, 8e-3, 10.6e-3, 12e-3), (9.75e-3, 10.3e-3), (10.85e-3, 10.3e-3)),
    "slot along": ((10e-3, 8e-3, 10.6e-3, 12e-3), (9.75e-3, 10.3e-3), (9.75e-3, 11.2e-3)),
    "edge": (None, (0.3e-3, 10.3e-3), (0.3e-3, 11.2e-3)),
}


def _system(shape: str, h: float):
    hole, a, b = SHAPES[shape]
    plate = box(0, 0, SIDE, SIDE)
    if hole:
        plate = plate.difference(box(*hole))
    cav = Cavity(0, "In1.Cu", "In2.Cu", "In2.Cu", "In1.Cu", D, EPS_R, TAN_D, T_CU, T_CU, MultiPolygon([plate]),
                 plate.area, ())
    ports = [Port(f"P{k}", "decap", f"P{k}", xy, "F.Cu", (ViaNode(f"V{k}", "VDD", 0, xy, R_VIA, 1),), (0.0,), ())
             for k, xy in enumerate((a, b))]
    return build_system([cav], ports, [], h)


@functools.cache
def _loop_l(shape: str, h: float) -> tuple[float, bool, float]:
    """(loop L in H, whether a spread is off its via's centre, the pair's near-field term dl[0, 1]) at mesh h."""
    s = _system(shape, h)
    dl, _ = near_correction(s)
    z = z_vias_direct(s, F, full_zs=False, dl=dl)
    cells, w = _spread(s, s.b.tocsc(), 0)
    off = bool(_displaced(s, 0, cells, w, np.array([v.xy for v in s.vias])).any())
    return float((LOOP @ z @ LOOP).imag / (2 * math.pi * F)), off, float(dl.toarray()[0, 1])


def test_cut_spread_rows_within_the_band():
    """Every (shape, h) row within TOL of its reference; a row with a spread off its centre has no pair term, every
    shape has one at h = 1 mm (the rule is exercised in each), and no reference row has one. The table is printed."""
    print(f"\n{'shape':12s} {'h mm':>6s} {'cut':>4s} {'2D pH':>9s} {'reference pH':>13s} {'error':>8s}")
    rows = []
    for shape in SHAPES:
        ref, off_ref, _ = _loop_l(shape, H_REF)
        assert not off_ref, shape
        for h in H_COARSE:
            l2d, off, pair = _loop_l(shape, h)
            err = l2d / ref - 1
            rows.append((abs(err), shape, h))
            print(f"{shape:12s} {h / MM:6.2g} {'yes' if off else 'no':>4s} {l2d * 1e12:9.2f} {ref * 1e12:13.2f} "
                  f"{100 * err:+7.2f} %")
            assert pair == 0.0 or not off, (shape, h)
            assert off or h != H_COARSE[0], shape
    worst = max(rows)
    print(f"worst {worst[1]} at h {worst[2] / MM:g} mm: {100 * worst[0]:.2f} %")
    assert all(err <= TOL for err, *_ in rows), [r for r in rows if r[0] > TOL]


@pytest.mark.parametrize("shape", list(SHAPES))
def test_reference_mesh_is_converged(shape):
    """The reference mesh is converged: h = 0.0625 mm reads within 0.5 % of h = H_REF."""
    ref = _loop_l(shape, H_REF)[0]
    assert abs(_loop_l(shape, 0.0625e-3)[0] / ref - 1) < 0.005
