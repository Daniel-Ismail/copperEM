"""Via near-field correction (spec §5.3): the lattice Green's function difference D(m, n) = G(0,0) - G(m,n) of the
5-point Laplacian (unit link weight) and the per-cavity ΔL that replaces the lattice's near field of each via node by
the analytic field of vias in a plate pair (self: its barrel radius; mutual: the true centre spacing).

Cavities are built directly (rectangles). Units: m; MM converts.
"""

from __future__ import annotations

import math
import time

import numpy as np
import pytest
from scipy.sparse.linalg import spsolve
from shapely.geometry import MultiPolygon, box

from emsolver.constants import MU0
from emsolver.notes import UNVALIDATED
from emsolver.pdn.plane.cavities import Cavity
from emsolver.pdn.plane.mesh import build_system
from emsolver.pdn.plane.nearfield import lattice_green, near_correction
from emsolver.pdn.plane.ports import Port, Stitch, ViaNode

MM = 1e-3
D = 0.1e-3
T_CU = 35e-6
R_VIA = 0.15 * MM
GAMMA = float(np.euler_gamma)
RE_PER_H = math.exp(-GAMMA) / (2 * math.sqrt(2))  # equivalent radius of a lattice node / h, ≈ 0.1985
C0_LATTICE = (GAMMA + 1.5 * math.log(2)) / (2 * math.pi)


def asymptote(r: float) -> float:
    return math.log(r) / (2 * math.pi) + C0_LATTICE


def cavity(shape, index=0, upper="In1.Cu", lower="In2.Cu", d=D) -> Cavity:  # rail lower, reference upper
    mp = shape if isinstance(shape, MultiPolygon) else MultiPolygon([shape])
    return Cavity(index, upper, lower, lower, upper, d, 4.3, 0.02, T_CU, T_CU, mp, float(mp.area), ())


def node(key, cav, x_mm, y_mm, r=R_VIA, sign=1, net="VDD") -> ViaNode:
    return ViaNode(key, net, cav, (x_mm * MM, y_mm * MM), r, sign)


def port(name, *nodes) -> Port:
    return Port(name, "decap", name, nodes[0].xy, "F.Cu", tuple(nodes), (1e-12,) * len(nodes), ())


def system(vias, size_mm=20.0, h=1 * MM, d=D):
    """One square cavity of side size_mm, one single-node port per via (columns in `vias` order)."""
    cav = cavity(box(0, 0, size_mm * MM, size_mm * MM), d=d)
    return build_system([cav], [port(f"P{k}", v) for k, v in enumerate(vias)], [], h)


def self_term(r, h=1 * MM, d=D):  # (µ0 d / 2π) ln(r_e / r)
    return MU0 * d / (2 * math.pi) * math.log(RE_PER_H * h / r)


# --- lattice Green's function -----------------------------------------------------------------------------------


def test_lattice_green_exact_values():  # D(1,0) = 1/4, D(1,1) = 1/π; further closed forms (R = 2 D)
    assert lattice_green(0, 0) == 0.0
    assert lattice_green(1, 0) == pytest.approx(1 / 4, abs=1e-9)
    assert lattice_green(1, 1) == pytest.approx(1 / math.pi, abs=1e-9)
    # two-point resistance of the infinite unit-resistor square lattice, R(m, n) = 2 D(m, n)
    assert lattice_green(2, 0) == pytest.approx(1 - 2 / math.pi, abs=1e-9)
    assert lattice_green(2, 1) == pytest.approx(2 / math.pi - 1 / 4, abs=1e-9)
    assert lattice_green(2, 2) == pytest.approx(4 / (3 * math.pi), abs=1e-9)
    # symmetric in sign and order of the offsets
    assert lattice_green(-2, 1) == lattice_green(1, 2) == lattice_green(2, -1) == lattice_green(-1, -2)


def test_lattice_green_asymptote():  # |D(8, 0) - (ln r + γ + 1.5 ln 2) / 2π| < 1e-3; beyond the table: asymptote
    assert abs(lattice_green(8, 0) - asymptote(8)) < 1e-3
    assert abs(lattice_green(8, 0) - asymptote(8)) < abs(lattice_green(4, 0) - asymptote(4))  # converges
    assert abs(lattice_green(8, 8) - asymptote(math.hypot(8, 8))) < 1e-3  # still the exact table
    assert lattice_green(9, 0) == pytest.approx(asymptote(9), rel=1e-12)
    assert lattice_green(3, -12) == pytest.approx(asymptote(math.hypot(3, 12)), rel=1e-12)


# --- near-field correction ----------------------------------------------------------------------------------------


def test_equivalent_radius():  # self term (µ0 d / 2π) ln(r_e / r), r_e / h == exp(-γ) / (2 √2) (≈ 0.1985)
    for h in (0.5 * MM, 1 * MM):
        s = system([node("V0", 0, 7.31, 9.77)], h=h)
        dl, notes = near_correction(s)
        assert notes == [] and dl.shape == (1, 1)
        assert dl[0, 0] == pytest.approx(self_term(R_VIA, h), rel=1e-9)
        r_e = R_VIA * math.exp(2 * math.pi * dl[0, 0] / (MU0 * D))
        assert r_e / h == pytest.approx(math.exp(-GAMMA) / (2 * math.sqrt(2)), rel=1e-9)
        assert r_e / h == pytest.approx(0.1985, abs=1e-4)


def test_two_vias_in_one_cell():  # ΔL_pq = (µ0 d / 2π) ln(r_e / s) with s the true spacing (0.6 mm in a 1 mm cell)
    s = system([node("V0", 0, 10.2, 10.2), node("V1", 0, 10.8, 10.2)])
    assert s.node_of[("V0", 0)] == s.node_of[("V1", 0)]
    dl = near_correction(s)[0].toarray()
    assert dl[0, 1] == dl[1, 0] == pytest.approx(MU0 * D / (2 * math.pi) * math.log(RE_PER_H * MM / (0.6 * MM)),
                                                 rel=1e-9)
    assert dl[0, 0] == dl[1, 1] == pytest.approx(self_term(R_VIA), rel=1e-9)


def test_correction_value_and_via_sign():  # mutual: µ0 d [-(1/2π) ln(s/h) + D(Δ) - c0], times sign_p sign_q
    """V1 is one cell right of V0 and 0.3 mm up (s = √(1.0² + 0.3²) mm, Δ = (1, 0)), V2 is at Δ = (1, 1) with the
    opposite physical sign: its column carries -1 at its unknown, so its corrections to the others flip sign."""
    vias = [node("V0", 0, 10.5, 10.5), node("V1", 0, 11.5, 10.8), node("V2", 0, 11.4, 11.2, sign=-1)]
    dl = near_correction(system(vias))[0].toarray()

    def mutual(sx, sy, di, dj):
        return MU0 * D * (-math.log(math.hypot(sx, sy)) / (2 * math.pi) + lattice_green(di, dj) - C0_LATTICE)

    assert dl[0, 1] == pytest.approx(mutual(1.0, 0.3, 1, 0), rel=1e-9)
    assert dl[0, 2] == pytest.approx(-mutual(0.9, 0.7, 1, 1), rel=1e-9)
    assert dl[1, 2] == pytest.approx(-mutual(0.1, 0.4, 0, 1), rel=1e-9)
    assert dl[2, 2] == pytest.approx(self_term(R_VIA), rel=1e-9)  # sign² = 1


def test_same_conductor_columns_share_the_self_term():
    """V1 is a port's node in cavity 0 and a stitch's (cavity 0 with sign -1, cavity 1 with d = 0.2 mm): its two
    columns in cavity 0 are one conductor (p = q: the self term, times the sign product); across cavities 0."""
    shape = box(0, 0, 20 * MM, 20 * MM)
    cavs = [cavity(shape), cavity(shape, 1, "In2.Cu", "In3.Cu", d=0.2e-3)]
    st = Stitch("V1", (node("V1", 0, 10.3, 10.3, sign=-1, net="GND"), node("V1", 1, 10.3, 10.3, net="GND")), (5e-12,))
    s = build_system(cavs, [port("C1", node("V1", 0, 10.3, 10.3))], [st], 1 * MM)
    assert [(v.key, v.cavity) for v in s.vias] == [("V1", 0), ("V1", 0), ("V1", 1)]
    dl = near_correction(s)[0].toarray()
    own = self_term(R_VIA)
    assert dl[0, 0] == pytest.approx(own, rel=1e-9) and dl[1, 1] == pytest.approx(own, rel=1e-9)
    assert dl[0, 1] == dl[1, 0] == pytest.approx(-own, rel=1e-9)
    assert dl[2, 2] == pytest.approx(self_term(R_VIA, d=0.2e-3), rel=1e-9)  # scaled by its own cavity's d
    assert dl[0, 2] == dl[1, 2] == dl[2, 0] == dl[2, 1] == 0.0


def test_pair_in_different_cavities_zero():  # two vias 0.4 mm apart in one cell, one per cavity: no correction
    shape = box(0, 0, 20 * MM, 20 * MM)
    cavs = [cavity(shape), cavity(shape, 1, "In2.Cu", "In3.Cu", d=0.2e-3)]
    s = build_system(cavs, [port("C1", node("V0", 0, 10.3, 10.3)), port("C2", node("V1", 1, 10.7, 10.3))], [], 1 * MM)
    dl = near_correction(s)[0].toarray()
    assert dl[0, 1] == dl[1, 0] == 0.0
    assert dl[0, 0] == pytest.approx(self_term(R_VIA), rel=1e-9)
    assert dl[1, 1] == pytest.approx(self_term(R_VIA, d=0.2e-3), rel=1e-9)


def test_correction_zero_beyond_radius():
    """Offsets from V0's cell: (3, 0) and (2, 2) are within 3 cells, (3, 1) (|Δ| = 3.16) is not; with radius_cells
    = 4 it is. Within the radius the mutual correction is small next to the lattice term it corrects (ΔL -> 0 with
    distance)."""
    vias = [node("V0", 0, 5.5, 5.5), node("V1", 0, 8.5, 5.5), node("V2", 0, 7.5, 7.5), node("V3", 0, 8.5, 6.5)]
    s = system(vias)
    dl = near_correction(s)[0].toarray()
    assert dl[0, 3] == dl[3, 0] == 0.0
    assert dl[0, 1] != 0.0 and dl[0, 2] != 0.0
    assert abs(dl[0, 1]) < 0.01 * MU0 * D * lattice_green(3, 0)
    assert abs(dl[0, 2]) < 0.01 * MU0 * D * lattice_green(2, 2)
    wide = near_correction(s, radius_cells=4.0)[0].toarray()
    assert wide[0, 3] != 0.0 and abs(wide[0, 3]) < 0.01 * MU0 * D * lattice_green(3, 1)
    assert near_correction(s, radius_cells=0.5)[0].nnz == 4  # self terms only


def test_correction_symmetric():  # 60 vias at random positions and signs, several per cell: ΔL == ΔL^T exactly
    rng = np.random.default_rng(1)
    xy = rng.uniform(1, 11, size=(60, 2))
    vias = [node(f"V{k}", 0, x, y, sign=int(rng.choice([-1, 1]))) for k, (x, y) in enumerate(xy)]
    dl, notes = near_correction(system(vias, size_mm=12))
    assert notes == [] and dl.shape == (60, 60)
    assert abs(dl - dl.T).max() == 0
    assert np.isfinite(dl.data).all()


def test_large_plated_hole_clamped():
    """An M3 hole (r = 1.6 mm) at h = 1 mm is larger than r_e = 0.1985 mm: its self term is clamped at 0 with one
    note, though it is a port node and a stitch node in cavity 0 and a stitch node in cavity 1. A 0.6 mm hole at
    h = 4 mm (r_e = 0.79 mm) is not clamped; a 0.15 mm via is never."""
    shape = box(0, 0, 40 * MM, 40 * MM)
    cavs = [cavity(shape), cavity(shape, 1, "In2.Cu", "In3.Cu")]
    hole = "HJ1.1"
    st = Stitch(hole, (node(hole, 0, 10, 10, r=1.6 * MM), node(hole, 1, 10, 10, r=1.6 * MM)), (5e-12,))
    s = build_system(cavs, [port("J1", node(hole, 0, 10, 10, r=1.6 * MM)), port("C1", node("V0", 0, 12.5, 10))], [st],
                     1 * MM)
    dl, notes = near_correction(s)
    dl = dl.toarray()
    holes = [k for k, v in enumerate(s.vias) if v.key == hole]
    assert all(dl[p, q] == 0.0 for p in holes for q in holes)
    via = next(k for k, v in enumerate(s.vias) if v.key == "V0")
    assert dl[via, via] == pytest.approx(self_term(R_VIA), rel=1e-9)
    assert [str(n) for n in notes] == [("plated hole HJ1.1 (r = 1.6 mm) is larger than the grid's equivalent "
                                        "radius: near-field self term clamped at 0")]
    assert notes[0].severity == UNVALIDATED

    s4 = system([node(hole, 0, 20, 20, r=0.6 * MM)], size_mm=40, h=4 * MM)
    dl4, notes4 = near_correction(s4)
    assert notes4 == [] and dl4[0, 0] == pytest.approx(self_term(0.6 * MM, 4 * MM), rel=1e-9) and dl4[0, 0] > 0


def test_no_vias():
    dl, notes = near_correction(build_system([cavity(box(0, 0, 5 * MM, 5 * MM))], [], [], 1 * MM))
    assert dl.shape == (0, 0) and notes == []


def test_ten_thousand_vias_sparse_and_fast():  # 10 000 vias at 0.8 x 1 mm pitch, h = 0.5 mm: bounded nnz, < 2 s
    xs, ys = np.meshgrid((np.arange(125) + 0.5) * 0.8, (np.arange(80) + 0.5) * 1.0)
    vias = [node(f"V{k}", 0, x, y) for k, (x, y) in enumerate(zip(xs.ravel(), ys.ravel()))]
    cav = cavity(box(0, 0, 100 * MM, 80 * MM))
    s = build_system([cav], [port("P", *vias)], [], 0.5 * MM)
    t0 = time.perf_counter()
    dl, _ = near_correction(s)
    assert time.perf_counter() - t0 < 2.0
    # a disc of radius 3 cells holds 29 lattice offsets; vias are sparser than cells here
    assert dl.shape == (10_000, 10_000) and dl.nnz <= 29 * 10_000


# --- end to end: lattice + correction vs the exact two-cylinder form ----------------------------------------------


@pytest.mark.parametrize("h_mm", [1.0, 2.0])
@pytest.mark.parametrize("a_mm, b_mm, signs", [
    ((30.5, 30.5), (32.5, 30.5), (1, 1)),  # cell centres: Δ = (2, 0) at h = 1 mm, (1, 0) at 2 mm
    # off the lattice at 30°: Δ = (1, 1) at h = 1 mm, one cell at 2 mm
    ((30.15, 30.35), (30.15 + 2 * math.cos(math.pi / 6), 30.35 + 2 * math.sin(math.pi / 6)), (1, -1)),
])
def test_two_via_loop_inductance(h_mm, a_mm, b_mm, signs):
    """60 x 60 mm pair, d = 0.1 mm, r = 0.15 mm, s = 2 mm (within radius_cells h, so the pair is corrected), edges
    far away: the static loop inductance from the lattice (µ0 d K⁺ at the via columns, V = K⁺ I with one unknown
    grounded) plus the near-field correction is (µ0 d / π) acosh(s / 2r) within 3 %. The loop current is +1 A up one
    via and down the other at node level, so with the second via's sign -1 its column current is +1 too."""
    h = h_mm * MM
    s = system([node("V0", 0, *a_mm, sign=signs[0]), node("V1", 0, *b_mm, sign=signs[1])], size_mm=60, h=h)
    i_col = np.array([1.0, -1.0 * signs[0] * signs[1]])
    inj = s.b @ i_col  # +1 and -1 at the two unknowns (0 where both vias share a cell)
    assert inj.sum() == 0 and abs(inj).sum() in (0.0, 2.0)
    k = s.k_geom.tocsc()
    v = np.zeros(k.shape[0])
    v[1:] = spsolve(k[1:, 1:], inj[1:])  # unknown 0 (a corner, far from the vias) grounded
    lattice = MU0 * D * (i_col @ (s.b.T @ v))
    dl, _ = near_correction(s)
    loop = lattice + i_col @ (dl @ i_col)
    sep = math.dist(a_mm, b_mm) * MM
    assert sep == pytest.approx(2 * MM, rel=1e-12)
    assert loop == pytest.approx(MU0 * D / math.pi * math.acosh(sep / (2 * R_VIA)), rel=0.03)
