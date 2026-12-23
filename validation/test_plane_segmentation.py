"""Validation case 3 (spec §8): the 2D plane solver on L-, T- and notched plane pairs against segmentation (Chadha &
Gupta 1981) of analytic rectangle Z matrices (validation/segmentation.py; nothing in it comes from the 2D solver).

Shapes (cases.PLANE_SHAPES, mm): an 80 x 60 L with 25 mm arms (ports at (68, 12) and (12, 50), one in each arm); a T,
an 80 x 20 bar on a 20 x 35 stem (ports at (38, 8) in the stem, off its centre line, and (72, 47) in the bar's right
arm); a 70 x 40 rectangle with a 10 x 25 notch from the top edge leaving a 15 mm neck (ports at (12, 28) and (58, 30),
either side of the notch). d = 0.1 mm, eps_r 4.3, tan_d 0.02, 35 um plates, the full Z' (full_zs=True) on both sides.

2D side: cases.shape_board, find_cavities, find_ports: P1 and P2 are one-pin parts, each a VDD via (0.2 mm drill, barrel
radius r = 0.125 mm) entering the VDD/GND cavity, so their port columns are real vias with the near-field correction;
direct.z_vias_direct at h = mesh.auto_h (1 mm here) and h / 2. Reference: each via as the square port of side
r / 0.447049 (ruling R10.1) in the rectangle that holds it; the rectangles' Z matrices (the modal sum, the (0, 0) term
included, edge ports along the joints) joined by segmentation; n_edge edge ports per joint doubled from 8 until the
reference moves < 0.2 % at every compared frequency (segment_z_converged).

Both sides carry the plane capacitance exactly, 1 / (Y' A) with A the shape's area (the 2D mesh's area is exact: the
shapes' edges lie on the lattice); it is taken out of both (Material.mode00) so the comparison is of the spreading and
modal part (at 10 MHz the capacitance is ~1000 x the spreading), as case 1.

Tolerances (spec §8 case 3, rulings R10.2, R7.7): |Z11|, |Z21| (and |Z22|) of the h / 2 solve within 2 % of the
reference at 41 frequencies 10 MHz - 1 GHz off resonance (more than 5 % in f from every peak and dip of that entry's
reference |Z|, found on a 801-point grid); every peak of the reference |Z11| and |Z21| matched by a 2D peak within 1 %
(both refined); h -> h / 2 changes |Z| by < 3 % off resonance (Task 11's threshold). The reference's own peaks move
< 0.2 % between its last two n_edge levels.

Measured (h / 2, off resonance, worst of Z11, Z21, Z22): L 0.51 %, T 1.36 %, notched 1.21 % (largest near 1 GHz: the
lattice's dispersion error; 1.2 - 3.5 % at h); peaks within 0.10 % (0.26 % at h); reference converged at n_edge 128,
128, 64 (last change 0.08 %, 0.09 %, 0.18 %).

The rectangle model itself is checked first: square ports against cavity.z_cavity / transfer_map and a brute-force
static sum, the two summation orders against each other, and a rectangle cut into two and three pieces (edge ports
across x and y edges, a piece with both) against the whole one.
"""

from __future__ import annotations

from functools import cache

import numpy as np
import pytest
from cases import plane_shape, shape_board
from scipy.optimize import minimize_scalar
from segmentation import (Joint, Material, Rect, RectModel, SegmentedPlane, segment_z, segment_z_converged,
                          static_part, via_square)

from emsolver.constants import PLATING_DEFAULT_M
from emsolver.pdn.cavity import CavityPlane, _axis, _static_sum, mode_counts, transfer_map, z_cavity
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.direct import z_vias_direct
from emsolver.pdn.plane.mesh import auto_h, build_system
from emsolver.pdn.plane.nearfield import near_correction
from emsolver.pdn.plane.ports import find_ports
from emsolver.project import RailSpec

MM = 1e-3
D, EPS_R, TAN_D, T_CU = 0.1e-3, 4.3, 0.02, 35e-6
MATERIAL = Material(D, EPS_R, TAN_D, T_CU, full_zs=True)
R_VIA = 0.1e-3 + PLATING_DEFAULT_M  # shape_board's vias: 0.2 mm drill
F = np.logspace(7, 9, 41)
FINE = np.logspace(7, 9, 801)  # the reference's peaks and dips are found on this grid
NEAR = 0.05  # within this relative distance in f of a reference peak or dip: on resonance
ENTRIES = ((0, 0), (1, 0), (1, 1))  # Z11, Z21, Z22
PEAK_ENTRIES = ((0, 0), (1, 0))
TOL, PEAK_TOL, H_CHANGE = 0.02, 0.01, 0.03


def _extrema(mag: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Indices of the interior local maxima and minima of mag."""
    inner = mag[1:-1]
    return (np.flatnonzero((inner > mag[:-2]) & (inner > mag[2:])) + 1,
            np.flatnonzero((inner < mag[:-2]) & (inner < mag[2:])) + 1)


def _off(f: np.ndarray, fine: np.ndarray, mag: np.ndarray) -> np.ndarray:
    """Points of f more than NEAR (relative) from every peak and dip of mag (on fine)."""
    peaks, dips = _extrema(mag)
    return np.all([np.abs(f / fine[i] - 1) > NEAR for i in (*peaks, *dips)], axis=0) if len(peaks) + len(dips) \
        else np.ones(len(f), dtype=bool)


# ---- the rectangle model and segmentation against independent sums --------------------------------------------

def _square(xy: tuple[float, float], w: float) -> list[float]:
    return [xy[0] - w / 2, xy[0] + w / 2, xy[1] - w / 2, xy[1] + w / 2]


@pytest.mark.parametrize("full_zs", [False, True])
@pytest.mark.parametrize("port_w", [0.28e-3, 1e-3, 4e-3])
def test_rect_model_matches_cavity_modal_sum(full_zs, port_w):
    """Square ports on case 1's plane: the static part within 1e-5 of cavity._static_sum at 16 x cavity.py's mode
    counts, and equal summed along x or along y; self Z (the (0, 0) term taken out) within cavity.py's own truncation
    (0.05 % static + DYNAMIC_TOL 1e-3) of z_cavity; transfer Z within 1e-6 of transfer_map (every mode summed)."""
    a, b = 93e-3, 34e-3
    port, obs = (0.2 * a, 0.3 * b), (0.7 * a, 0.7 * b)
    mat = Material(75e-6, 4.2, 0.02, T_CU, full_zs)
    boxes = np.array([_square(port, port_w), _square(obs, port_w)])
    p = CavityPlane(a, b, mat.d, mat.eps_r, mat.tan_d, port, port_w, t_cu=T_CU)

    m, n = mode_counts(p)
    wm, km = _axis(p, 16 * m, a, port[0])
    wn, kn = _axis(p, 16 * n, b, port[1])
    s0 = static_part(a, b, boxes)
    assert s0[0, 0] == pytest.approx(_static_sum(wm, km, wn, kn), rel=1e-5)
    s_y = static_part(a, b, boxes, swap=np.ones((2, 2), dtype=bool))
    np.testing.assert_allclose(s_y, s0, rtol=1e-9)

    f = np.logspace(7, np.log10(5e8), 9)  # below the 1 mm port's self-Z zero near 1 GHz
    z = RectModel(a, b, boxes, mat).z(f) - mat.mode00(f, a * b)[:, None, None]  # cavity.py leaves out (0, 0)
    np.testing.assert_allclose(z[:, 0, 0], z_cavity(p, f, full_zs=full_zs), rtol=1.5e-3)
    transfer = [transfer_map(p, fk, np.array([obs[0]]), np.array([obs[1]]), port_w, full_zs=full_zs)[0, 0]
                for fk in f]
    np.testing.assert_allclose(z[:, 1, 0], transfer, rtol=1e-6)
    np.testing.assert_allclose(z[:, 0, 1], z[:, 1, 0], rtol=1e-12)


@pytest.mark.parametrize("cut", ["x", "y", "three"])
def test_segmented_rectangle_matches_whole(cut):
    """A 60 x 40 mm rectangle cut in pieces (a joint across x, one across y, three pieces with joints both ways and a
    piece holding edge ports on an x edge and a y edge) and joined by segment_z (n_edge 32) gives the whole
    rectangle's Z within 1e-4 at 10 MHz - 1 GHz (through its first resonances)."""
    a, b = 60 * MM, 40 * MM
    w = via_square(R_VIA)
    ports = [(10 * MM, 15 * MM, w), (45 * MM, 30 * MM, w)]
    pieces = {"x": ([Rect(0, 0, 25 * MM, b), Rect(25 * MM, 0, a, b)], [Joint(0, 1)]),
              "y": ([Rect(0, 0, a, 22 * MM), Rect(0, 22 * MM, a, b)], [Joint(0, 1)]),
              "three": ([Rect(0, 0, 25 * MM, b), Rect(25 * MM, 0, a, 20 * MM), Rect(25 * MM, 20 * MM, a, b)],
                        [Joint(0, 1), Joint(0, 2), Joint(1, 2)])}
    rects, joints = pieces[cut]
    f = np.logspace(7, 9, 21)
    whole = RectModel(a, b, [_square((x, y), w) for x, y, w in ports], MATERIAL).z(f)
    np.testing.assert_allclose(segment_z(rects, joints, ports, f, 32, material=MATERIAL), whole, rtol=1e-4)


# ---- case 3 --------------------------------------------------------------------------------------------------------

@cache
def _reference(name: str):
    """(model at the converged n_edge, history, off-resonance mask per entry on F, |Z - mode00| on FINE per entry,
    area) of the shape's segmentation reference."""
    rects, joints, xy = plane_shape(name)
    rects = [Rect(*r) for r in rects]
    joints = [Joint(*j) for j in joints]
    area = sum((r.x1 - r.x0) * (r.y1 - r.y0) for r in rects)
    ports = [(x, y, via_square(R_VIA)) for x, y in xy]
    m00_fine = MATERIAL.mode00(FINE, area)[:, None, None]
    coarse = np.abs(SegmentedPlane(rects, joints, ports, 32, MATERIAL).z(FINE) - m00_fine)
    off = {e: _off(F, FINE, coarse[:, e[0], e[1]]) for e in ENTRIES}
    compared = np.any(list(off.values()), axis=0)  # every frequency some entry is compared at
    model, history = segment_z_converged(rects, joints, ports, F[compared], material=MATERIAL)
    fine = np.abs(model.z(FINE) - m00_fine)
    for e in ENTRIES:  # the extrema of the converged reference exclude the same points
        assert (_off(F, FINE, fine[:, e[0], e[1]]) == off[e]).all()
    coarser = SegmentedPlane(rects, joints, ports, history[-2][0], MATERIAL)
    return model, coarser, history, off, fine, area


@cache
def _plane(name: str):
    """{h: (PlaneSystem, ΔL)} at auto_h and auto_h / 2 for the shape's board."""
    board = shape_board(name, d=D, eps_r=EPS_R, tan_d=TAN_D, t_cu=T_CU)
    cavs, _ = find_cavities(board, "VDD", "GND", fringing=False)  # segmentation of the drawn rectangles
    ports, stitches, notes = find_ports(board, RailSpec("VDD", 1.0, "", []), cavs, ["P1", "P2"])
    assert len(cavs) == 1 and not stitches and not notes
    assert [len(p.nodes) for p in ports] == [1, 1] and all(p.nodes[0].r == pytest.approx(R_VIA) for p in ports)
    h = auto_h(cavs, ports, stitches, float(F[-1]))
    out = {}
    for hh in (h, h / 2):
        s = build_system(cavs, ports, stitches, hh)
        out[hh] = s, near_correction(s)[0]
    return out


def _peak(fun, lo: float, hi: float, xatol: float) -> float:
    """The frequency of the largest fun(f) in [lo, hi] (bounded scalar search)."""
    return minimize_scalar(lambda f: -fun(f), method="bounded", bounds=(lo, hi), options={"xatol": xatol}).x


def _entry_mag(z_of, e: tuple[int, int], area: float):
    """f -> |Z_e(f) - mode00(f)|, z_of(f) the (P, P) matrix at one frequency."""
    return lambda f: abs(z_of(f)[e] - MATERIAL.mode00(np.array([f]), area)[0])


@pytest.mark.parametrize("shape", ["L", "T", "notched"])
def test_shape_vs_segmentation(shape):
    """Z11, Z21 (and Z22) of the 2D solve (h / 2) within 2 % of segmentation off resonance, every reference peak of
    |Z11| and |Z21| within 1 %, h -> h / 2 under 3 % (module docstring)."""
    model, coarser, history, off, fine, area = _reference(shape)
    assert history[-1][1] < 2e-3
    systems = _plane(shape)
    h, h2 = sorted(systems, reverse=True)
    m00 = MATERIAL.mode00(F, area)[:, None, None]
    z = {hh: np.array([z_vias_direct(s, fk, dl=dl) for fk in F]) - m00 for hh, (s, dl) in systems.items()}
    ref = model.z(F) - m00

    for e in ENTRIES:
        mask = off[e]
        assert mask.sum() >= 30
        err = np.abs(z[h2][:, e[0], e[1]]) / np.abs(ref[:, e[0], e[1]]) - 1
        assert np.abs(err[mask]).max() < TOL, (e, err[mask])
        change = np.abs(z[h][:, e[0], e[1]]) / np.abs(z[h2][:, e[0], e[1]]) - 1
        assert np.abs(change[mask]).max() < H_CHANGE, (e, change[mask])

    s, dl = systems[h2]
    n_peaks = 0
    for e in PEAK_ENTRIES:
        peaks, _ = _extrema(fine[:, e[0], e[1]])
        for i in peaks:
            n_peaks += 1
            lo, hi, xatol = FINE[i - 1], FINE[i + 1], 1e-7 * FINE[i]
            f_ref = _peak(_entry_mag(lambda f: model.z(f)[0], e, area), lo, hi, xatol)
            f_coarser = _peak(_entry_mag(lambda f: coarser.z(f)[0], e, area), lo, hi, xatol)
            assert f_coarser == pytest.approx(f_ref, rel=2e-3)  # the reference's peak is converged in n_edge
            win = ((1 - NEAR) * f_ref, (1 + NEAR) * f_ref)
            f_2d = _peak(_entry_mag(lambda f: z_vias_direct(s, f, dl=dl), e, area), *win, 1e-5 * f_ref)
            assert win[0] * 1.001 < f_2d < win[1] / 1.001  # a maximum inside the window, not its edge
            assert f_2d == pytest.approx(f_ref, rel=PEAK_TOL), (e, f_2d, f_ref)
    assert n_peaks >= 2  # every shape has a resonance in band, seen in both Z11 and Z21
