"""Via near-field correction (spec §5.3): the lattice Green's function difference D(m, n) = G(0,0) - G(m,n) of the
5-point Laplacian (unit link weight) and the per-cavity ΔL that replaces the lattice's near field of each via column
(its current spread bilinearly over the 4 cell centres around the via, as PlaneSystem.b) by the analytic field of
vias in a plate pair (self: its barrel radius; mutual: the centre spacing s), and the proximity term that turns the
mutual of every close pair of two vias into the exact two-cylinder one (spacing s_eff), at any distance from the
lattice correction's radius.

Cavities are built directly (rectangles). Units: m; MM converts.
"""

from __future__ import annotations

import math
import time
from dataclasses import replace
from functools import cache

import numpy as np
import pytest
from scipy.sparse.linalg import splu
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


def self_term(r, h=1 * MM, d=D):  # (µ0 d / 2π) ln(r_e / r): a via at a cell centre
    return MU0 * d / (2 * math.pi) * math.log(RE_PER_H * h / r)


def bilinear(xy, h=1 * MM) -> dict[tuple[int, int], float]:
    """{(i, j): w} of the 4 cell centres around xy (m) on a grid anchored at 0 (the squares of system()), bilinear
    weights; zero weights left out. Vias in these tests are away from the edges (no renormalisation)."""
    u, v = xy[0] / h - 0.5, xy[1] / h - 0.5
    i0, j0 = math.floor(u), math.floor(v)
    tx, ty = u - i0, v - j0
    return {(i0 + di, j0 + dj): wx * wy for di, wx in ((0, 1 - tx), (1, tx)) for dj, wy in ((0, 1 - ty), (1, ty))
            if wx * wy > 1e-9}


def lattice_part(p: ViaNode, q: ViaNode, h=1 * MM) -> float:  # Σ_a Σ_b w_pa w_qb D(Δ_ab) over their weighted cells
    wq = bilinear(q.xy, h)
    return sum(wa * wb * lattice_green(a[0] - b[0], a[1] - b[1]) for a, wa in bilinear(p.xy, h).items()
               for b, wb in wq.items())


def s_eff(s, rp, rq):  # exact two-cylinder spacing: (µ0 d / π) acosh(s / 2r) for an equal pair
    return (s + math.sqrt(s * s - 4 * rp * rq)) / 2


def close(p: ViaNode, q: ViaNode) -> bool:  # two vias (different keys) with s <= 20 √(r_p r_q), to 1e-9 relative
    return p.key != q.key and math.dist(p.xy, q.xy) <= 20 * math.sqrt(p.r * q.r) * (1 + 1e-9)


def proximity(p: ViaNode, q: ViaNode, d=D) -> float:
    """-σ_p σ_q (µ0 d / 2π) ln(s_eff / s) for a close pair (close()), else 0: at any distance from the radius."""
    if not close(p, q):
        return 0.0
    s = math.dist(p.xy, q.xy)
    return -p.sign * q.sign * MU0 * d / (2 * math.pi) * math.log(s_eff(s, p.r, q.r) / s)


def lattice_correction(p: ViaNode, q: ViaNode, h=1 * MM, d=D) -> float:
    """σ_p σ_q µ0 d [-(1/2π) ln(s / h) + Σ w w D - c0], s = r_p for one via (same key), else the centre spacing."""
    s = p.r if p.key == q.key else math.dist(p.xy, q.xy)
    return p.sign * q.sign * MU0 * d * (-math.log(s / h) / (2 * math.pi) + lattice_part(p, q, h) - C0_LATTICE)


def correction(p: ViaNode, q: ViaNode, h=1 * MM, d=D) -> float:
    """ΔL_pq of a pair within radius_cells: the lattice correction plus the proximity term (once), so a close pair
    of two vias gets σ_p σ_q µ0 d [-(1/2π) ln(s_eff / h) + Σ w w D - c0]."""
    return lattice_correction(p, q, h, d) + proximity(p, q, d)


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
    assert lattice_green(9, 0) == pytest.approx(asymptote(9), rel=1e-12, abs=0)
    assert lattice_green(3, -12) == pytest.approx(asymptote(math.hypot(3, 12)), rel=1e-12, abs=0)


# --- near-field correction ----------------------------------------------------------------------------------------


def test_equivalent_radius():  # self term (µ0 d / 2π) ln(r_e / r), r_e / h == exp(-γ) / (2 √2) (≈ 0.1985)
    """At a cell centre a column is one lattice node and its self term is (µ0 d / 2π) ln(r_e / r). Off the centre the
    column spreads over 4 nodes, whose lattice self is lower by µ0 d Σ w w D: the correction adds that back (at a
    cell corner, 4 x 1/4: Σ w w D = (8 D(1,0) + 4 D(1,1)) / 16 = (2 + 4/π) / 16)."""
    for h, centre in ((0.5 * MM, (7.25, 9.75)), (1 * MM, (7.5, 9.5))):
        s = system([node("V0", 0, *centre)], h=h)
        assert s.b.nnz == 1
        dl, notes = near_correction(s)
        assert notes == [] and dl.shape == (1, 1)
        assert dl[0, 0] == pytest.approx(self_term(R_VIA, h), rel=1e-9, abs=0)
        r_e = R_VIA * math.exp(2 * math.pi * dl[0, 0] / (MU0 * D))
        assert r_e / h == pytest.approx(math.exp(-GAMMA) / (2 * math.sqrt(2)), rel=1e-9, abs=0)
        assert r_e / h == pytest.approx(0.1985, abs=1e-4)

        off = node("V0", 0, 7.31, 9.77)
        s = system([off], h=h)
        assert s.b.nnz == 4
        assert near_correction(s)[0][0, 0] == pytest.approx(self_term(R_VIA, h) + MU0 * D * lattice_part(off, off, h),
                                                            rel=1e-9, abs=0)
    corner = system([node("V0", 0, 8.0, 10.0)])
    assert corner.b.nnz == 4
    assert near_correction(corner)[0][0, 0] == pytest.approx(self_term(R_VIA) + MU0 * D * (2 + 4 / math.pi) / 16,
                                                             rel=1e-9, abs=0)


def test_two_vias_in_one_cell():  # s = 0.6 mm in a 1 mm cell: s_eff, and each column's own 4 weighted cells
    v0, v1 = node("V0", 0, 10.2, 10.2), node("V1", 0, 10.8, 10.2)
    s = system([v0, v1])
    assert s.node_of[("V0", 0)] == s.node_of[("V1", 0)]  # one nearest cell, two different spreads
    assert s.b[:, [0]].nnz == s.b[:, [1]].nnz == 4 and (s.b[:, [0]] != s.b[:, [1]]).nnz > 0
    dl = near_correction(s)[0].toarray()
    assert s_eff(0.6 * MM, R_VIA, R_VIA) == pytest.approx(0.5598076 * MM, rel=1e-6)
    assert dl[0, 1] == dl[1, 0] == pytest.approx(correction(v0, v1), rel=1e-9, abs=0)
    assert dl[0, 0] == pytest.approx(correction(v0, v0), rel=1e-9, abs=0)
    assert dl[1, 1] == pytest.approx(dl[0, 0], rel=1e-12, abs=0)  # mirror images about the cell's centre line


def test_correction_value_and_via_sign():  # σ_p σ_q µ0 d [-(1/2π) ln(s_eff / h) + Σ w w D - c0]
    """V0 at a cell centre, V1 one cell right and 0.3 mm up (weights 0.7, 0.3 on two cells), V2 (r = 0.25 mm) near
    Δ = (1, 1) with the opposite physical sign: its column carries -w at its unknowns, so its corrections to the
    others flip sign. Unequal radii: s_eff = (s + √(s² - 4 r_p r_q)) / 2."""
    vias = [node("V0", 0, 10.5, 10.5), node("V1", 0, 11.5, 10.8), node("V2", 0, 11.4, 11.6, r=0.25 * MM, sign=-1)]
    dl = near_correction(system(vias))[0].toarray()
    s01 = math.hypot(1.0, 0.3) * MM
    by_hand = MU0 * D * (-math.log(s_eff(s01, R_VIA, R_VIA) / MM) / (2 * math.pi) + 0.7 * lattice_green(1, 0)
                         + 0.3 * lattice_green(1, 1) - C0_LATTICE)
    assert dl[0, 1] == pytest.approx(by_hand, rel=1e-9, abs=0)
    for p in range(3):
        for q in range(3):
            assert dl[p, q] == pytest.approx(correction(vias[p], vias[q]), rel=1e-9, abs=0)
    assert dl[0, 2] == pytest.approx(-correction(vias[0], replace(vias[2], sign=1)), rel=1e-9, abs=0)
    assert dl[2, 2] == pytest.approx(correction(replace(vias[2], sign=1), replace(vias[2], sign=1)), rel=1e-9, abs=0)


def test_same_conductor_columns_share_the_self_term():
    """V1 is a port's node in cavity 0 and a stitch's (cavity 0 with sign -1, cavity 1 with d = 0.2 mm): its two
    columns in cavity 0 are one conductor (p = q: the self term, times the sign product); across cavities 0."""
    shape = box(0, 0, 20 * MM, 20 * MM)
    cavs = [cavity(shape), cavity(shape, 1, "In2.Cu", "In3.Cu", d=0.2e-3)]
    st = Stitch("V1", (node("V1", 0, 10.3, 10.3, sign=-1, net="GND"), node("V1", 1, 10.3, 10.3, net="GND")), (5e-12,))
    v1 = node("V1", 0, 10.3, 10.3)
    s = build_system(cavs, [port("C1", v1)], [st], 1 * MM)
    assert [(v.key, v.cavity) for v in s.vias] == [("V1", 0), ("V1", 0), ("V1", 1)]
    dl = near_correction(s)[0].toarray()
    own = correction(v1, v1)
    assert dl[0, 0] == pytest.approx(own, rel=1e-9) and dl[1, 1] == pytest.approx(own, rel=1e-9, abs=0)
    assert dl[0, 1] == dl[1, 0] == pytest.approx(-own, rel=1e-9, abs=0)
    assert dl[2, 2] == pytest.approx(correction(v1, v1, d=0.2e-3), rel=1e-9, abs=0)  # scaled by its own cavity's d
    assert dl[0, 2] == dl[1, 2] == dl[2, 0] == dl[2, 1] == 0.0


def test_pair_in_different_cavities_zero():  # two vias 0.4 mm apart in one cell, one per cavity: no correction
    shape = box(0, 0, 20 * MM, 20 * MM)
    cavs = [cavity(shape), cavity(shape, 1, "In2.Cu", "In3.Cu", d=0.2e-3)]
    v0, v1 = node("V0", 0, 10.3, 10.3), node("V1", 1, 10.7, 10.3)
    s = build_system(cavs, [port("C1", v0), port("C2", v1)], [], 1 * MM)
    dl = near_correction(s)[0].toarray()
    assert dl[0, 1] == dl[1, 0] == 0.0
    assert dl[0, 0] == pytest.approx(correction(v0, v0), rel=1e-9, abs=0)
    assert dl[1, 1] == pytest.approx(correction(v1, v1, d=0.2e-3), rel=1e-9, abs=0)


def test_pairs_in_different_islands_zero():
    """Two islands of one cavity (20 x 10 mm), split along y: at x in [9.9, 10.2] mm (on the face between cell columns
    9 and 10 at h = 1 mm), or at [10.1, 10.4] mm (inside column 10). A via on each side, 0.9 or 0.8 mm apart: within
    the lattice correction's radius (3 h) and the proximity term's reach (20 r = 3 mm), but in different parts
    (islands), which the lattice does not connect: neither term, ΔL_pq == 0 exactly. Each self term is its own spread's:
    across the face split the left via keeps its own cell only (the cell right of it is the other island's) and the
    right one sits on a cell centre, so both get the cell-centre self term; inside the cell split the left via spreads
    0.3 onto its own island's cell in column 10, the plain bilinear weights of both vias."""
    for gap, (x0, x1), face in (((9.9, 10.2), (9.6, 10.5), True), ((10.1, 10.4), (9.8, 10.6), False)):
        cav = cavity(MultiPolygon([box(0, 0, gap[0] * MM, 10 * MM), box(gap[1] * MM, 0, 20 * MM, 10 * MM)]))
        v0, v1 = node("V0", 0, x0, 5.5), node("V1", 0, x1, 5.5, sign=-1)
        assert close(v0, v1) and math.dist(v0.xy, v1.xy) < 3 * MM
        s = build_system([cav], [port("C1", v0), port("C2", v1)], [], 1 * MM)
        assert s.part_of[s.node_of[("V0", 0)]] != s.part_of[s.node_of[("V1", 0)]]
        assert s.b[:, [0]].nnz == (1 if face else 2) and s.b[:, [1]].nnz == (1 if face else 2)
        dl, notes = near_correction(s)
        dl = dl.toarray()
        assert notes == [] and dl[0, 1] == dl[1, 0] == 0.0
        own = [self_term(R_VIA)] * 2 if face else [correction(v0, v0), correction(v1, v1)]
        assert np.diag(dl) == pytest.approx(own, rel=1e-9, abs=0)
    assert bilinear(v0.xy) == pytest.approx({(9, 5): 0.7, (10, 5): 0.3}, abs=1e-12)


def test_correction_zero_beyond_radius():
    """The lattice correction's radius is on the true centre distance (s_pq <= radius_cells h). From V0 at a cell
    centre: V1 at 3 cells and V2 at 2√2 are within 3 h, V3 (3.16 h) is not; with radius_cells = 4 it is. V4's
    nearest cell is 3 cells from V0's but V4 is 3.45 h away: no correction. V6's nearest cell is (3, 2) cells from
    V5's but V6 is 2.46 h away: corrected. Within the radius the mutual correction is small next to the lattice term
    it corrects (ΔL -> 0 with distance). V3 and V4 are also beyond the proximity term's reach from V0 (20 r = 3 mm),
    so they get nothing. The proximity term does not depend on the radius: with radius_cells = 0.5 the lattice
    correction leaves only the self terms, and every close pair keeps its proximity term (6 pairs; V1 at exactly
    3 mm = 20 r from V0 is in, to 1e-9)."""
    vias = [node("V0", 0, 5.5, 5.5), node("V1", 0, 8.5, 5.5), node("V2", 0, 7.5, 7.5), node("V3", 0, 8.5, 6.5),
            node("V4", 0, 2.05, 5.5), node("V5", 0, 12.9, 12.9), node("V6", 0, 15.1, 14.0)]
    s = system(vias)
    assert s.node_of[("V4", 0)] == s.node_index[0][5, 2]
    assert (s.node_of[("V5", 0)], s.node_of[("V6", 0)]) == (s.node_index[0][12, 12], s.node_index[0][14, 15])
    dl = near_correction(s)[0].toarray()
    assert dl[0, 3] == dl[3, 0] == 0.0 and dl[0, 4] == dl[4, 0] == 0.0
    assert dl[0, 1] != 0.0 and dl[0, 2] != 0.0
    assert dl[5, 6] == dl[6, 5] == pytest.approx(correction(vias[5], vias[6]), rel=1e-9, abs=0)
    assert abs(dl[0, 1]) < 0.01 * MU0 * D * lattice_green(3, 0)
    assert abs(dl[0, 2]) < 0.01 * MU0 * D * lattice_green(2, 2)
    wide = near_correction(s, radius_cells=4.0)[0].toarray()
    assert wide[0, 3] != 0.0 and abs(wide[0, 3]) < 0.01 * MU0 * D * lattice_green(3, 1)
    assert wide[0, 4] == pytest.approx(correction(vias[0], vias[4]), rel=1e-9, abs=0)
    narrow = near_correction(s, radius_cells=0.5)[0].toarray()
    for p, vp in enumerate(vias):
        for q, vq in enumerate(vias):
            assert narrow[p, q] == pytest.approx(correction(vp, vp) if p == q else proximity(vp, vq), rel=1e-9, abs=0)
    assert close(vias[0], vias[1]) and not close(vias[0], vias[3])
    assert np.count_nonzero(narrow) == len(vias) + 2 * 6  # V0-V1, V0-V2, V1-V2, V1-V3, V2-V3, V5-V6


def test_proximity_term_for_all_close_pairs():
    """The proximity term -σ_p σ_q (µ0 d / 2π) ln(s_eff / s) applies to every pair of two vias in one cavity with
    s <= 20 √(r_p r_q), whatever the lattice correction's radius, and the lattice correction uses the plain s. Four
    pairs on a 40 mm plane (h = 1 mm, radius 3 cells), each 10 mm or more from the others:
    - A, beyond the radius but close (s = 3.6 mm at 30°, r = 0.4 and 0.25 mm, opposite signs): the proximity term
      only;
    - B, within the radius but not close (s = 2.41 mm > 20 x 0.1 mm): the lattice correction with the plain s only;
    - C, within both (s = 1.34 mm, r = 0.15 mm, opposite signs): both, the proximity term once, so -(1/2π) ln(s_eff/h)
      in total;
    - D, beyond both (s = 3.5 mm > 3 h and > 20 x 0.15 mm): nothing.
    With radius_cells = 0.5 the self terms and the proximity terms remain; with 5, A is within the radius too and gets
    the full formula."""
    t = math.radians(30)
    vias = [node("A0", 0, 5.3, 5.6, r=0.4 * MM),
            node("A1", 0, 5.3 + 3.6 * math.cos(t), 5.6 + 3.6 * math.sin(t), r=0.25 * MM, sign=-1),
            node("B0", 0, 20.2, 5.7, r=0.1 * MM), node("B1", 0, 22.6, 5.9, r=0.1 * MM),
            node("C0", 0, 5.4, 20.3), node("C1", 0, 6.6, 20.9, sign=-1),
            node("D0", 0, 20.5, 20.5), node("D1", 0, 24.0, 20.5)]
    a0, a1, b0, b1, c0, c1, d0, d1 = vias
    assert close(a0, a1) and math.dist(a0.xy, a1.xy) > 3 * MM
    assert not close(b0, b1) and math.dist(b0.xy, b1.xy) < 3 * MM
    assert close(c0, c1) and not close(d0, d1) and math.dist(d0.xy, d1.xy) > 3 * MM
    s = system(vias, size_mm=40)
    dl, notes = near_correction(s)
    dl = dl.toarray()
    narrow = near_correction(s, radius_cells=0.5)[0].toarray()
    assert notes == []

    by_hand = MU0 * D / (2 * math.pi) * math.log(s_eff(3.6 * MM, 0.4 * MM, 0.25 * MM) / (3.6 * MM))  # σ σ = -1
    assert dl[0, 1] == dl[1, 0] == pytest.approx(by_hand, rel=1e-9, abs=0) and dl[0, 1] < 0
    assert narrow[0, 1] == dl[0, 1]
    assert dl[2, 3] == pytest.approx(lattice_correction(b0, b1), rel=1e-9, abs=0) and narrow[2, 3] == 0.0
    s_c = math.dist(c0.xy, c1.xy)
    full = -MU0 * D * (-math.log(s_eff(s_c, R_VIA, R_VIA) / MM) / (2 * math.pi) + lattice_part(c0, c1) - C0_LATTICE)
    assert dl[4, 5] == pytest.approx(lattice_correction(c0, c1) + proximity(c0, c1), rel=1e-9, abs=0)
    assert dl[4, 5] == pytest.approx(full, rel=1e-9, abs=0)
    assert narrow[4, 5] == pytest.approx(proximity(c0, c1), rel=1e-9, abs=0) and narrow[4, 5] != 0.0
    assert dl[6, 7] == narrow[6, 7] == 0.0
    pairs = {(0, 1), (1, 0), (2, 3), (3, 2), (4, 5), (5, 4)}
    assert {(int(p), int(q)) for p, q in zip(*np.nonzero(dl)) if p != q} == pairs
    assert np.array_equal(np.diag(narrow), np.diag(dl))
    wide = near_correction(s, radius_cells=5.0)[0].toarray()
    assert wide[0, 1] == pytest.approx(correction(a0, a1), rel=1e-9, abs=0)


def test_correction_symmetric():  # 60 vias at random positions and signs, several per cell: ΔL == ΔL^T exactly
    rng = np.random.default_rng(1)
    xy: list[np.ndarray] = []
    while len(xy) < 60:  # barrels may not overlap (s >= 2 r)
        p = rng.uniform(1, 11, size=2)
        if all(math.dist(p, q) > 2 * R_VIA / MM * 1.01 for q in xy):
            xy.append(p)
    vias = [node(f"V{k}", 0, x, y, sign=int(rng.choice([-1, 1]))) for k, (x, y) in enumerate(xy)]
    s = system(vias, size_mm=12)
    assert len({s.node_of[(v.key, 0)] for v in vias}) < 60  # some share a nearest cell
    dl, notes = near_correction(s)
    assert notes == [] and dl.shape == (60, 60)
    assert abs(dl - dl.T).max() == 0
    assert np.isfinite(dl.data).all()


def test_overlapping_barrels_raise():
    """Two vias (different keys) in one cavity closer than r_p + r_q are a board error: a clear ValueError naming
    both. Columns of one via (same key) are one conductor and never raise; vias just apart are fine."""
    for dx in (0.2, 0.3):  # overlapping; touching (within the guard's 1e-6)
        s = system([node("V0", 0, 10.5, 10.5), node("V7", 0, 10.5 + dx, 10.5)])
        with pytest.raises(ValueError, match=r"V0.*V7.*overlap"):
            near_correction(s)
    apart = system([node("V0", 0, 10.5, 10.5), node("V7", 0, 10.5 + 0.3 * (1 + 2e-6), 10.5)])
    assert np.isfinite(near_correction(apart)[0].data).all()


def test_large_plated_hole_clamped():
    """An M3 hole (r = 1.6 mm) at h = 1 mm is larger than r_e = 0.1985 mm: its self term is clamped at 0 with one
    note, though it is a port node and a stitch node in cavity 0 and a stitch node in cavity 1 (at a cell corner its
    4-cell spread adds 0.2 µ0 d, still < 0 before the clamp). A 0.6 mm hole at h = 4 mm (r_e = 0.79 mm) is not
    clamped; a 0.15 mm via is never."""
    shape = box(0, 0, 40 * MM, 40 * MM)
    cavs = [cavity(shape), cavity(shape, 1, "In2.Cu", "In3.Cu")]
    hole = "HJ1.1"
    st = Stitch(hole, (node(hole, 0, 10, 10, r=1.6 * MM), node(hole, 1, 10, 10, r=1.6 * MM)), (5e-12,))
    s = build_system(cavs, [port("J1", node(hole, 0, 10, 10, r=1.6 * MM)), port("C1", node("V0", 0, 12.5, 10.5))],
                     [st], 1 * MM)
    dl, notes = near_correction(s)
    dl = dl.toarray()
    holes = [k for k, v in enumerate(s.vias) if v.key == hole]
    assert all(dl[p, q] == 0.0 for p in holes for q in holes)
    via = next(k for k, v in enumerate(s.vias) if v.key == "V0")
    assert dl[via, via] == pytest.approx(self_term(R_VIA), rel=1e-9, abs=0)
    assert [str(n) for n in notes] == [("plated hole HJ1.1 (r = 1.6 mm) is larger than the grid's equivalent "
                                        "radius: near-field self term clamped at 0")]
    assert notes[0].severity == UNVALIDATED

    s4 = system([node(hole, 0, 18, 18, r=0.6 * MM)], size_mm=40, h=4 * MM)  # (18, 18) mm: a cell centre at h = 4 mm
    dl4, notes4 = near_correction(s4)
    assert notes4 == [] and dl4[0, 0] == pytest.approx(self_term(0.6 * MM, 4 * MM), rel=1e-9, abs=0) and dl4[0, 0] > 0


def test_pad_node_self_term_is_not_clamped():
    """Ruling R2.2: a pad node (find_ports' rule A, ViaNode.pad: a pad lying on a plate) stands for a port's
    pad, not a barrel: its self term is (µ0 d / 2π) ln(r_e / r) at its equivalent radius r, negative for a pad wider
    than the lattice node, never clamped, with no note, though r (0.894 mm, a 2 x 2 mm pad) is past H_FLOOR_R_MAX."""
    r = 0.2235 * 4 * MM
    dl, notes = near_correction(system([replace(node("PR1.2", 0, 10.5, 10.5, r=r), pad=True)]))  # a cell centre
    assert notes == [] and dl[0, 0] == pytest.approx(self_term(r), rel=1e-9, abs=0) and dl[0, 0] < 0


def test_via_in_a_pad_couples_at_the_pad_radius():
    """Ruling R2.3: a rail via inside a pad node's pad, a stitch with a node in the pad's cavity (a via in the rail pad
    of a 0R link on the plate), is not an overlap of barrels: their mutual is the thin-wire one at max(s, r_pad) (the
    field of the pad's ring is constant inside it), with no proximity term (that term is two barrels'; a pad's current
    is spread over its copper). So is a via just past the pad's radius, still closer than r_pad + r_via, at its
    centre spacing: the mutual is continuous at s = r_pad. Two vias that overlap still raise."""
    r_pad = 0.2235 * 4 * MM  # a 2 x 2 mm pad
    pad = replace(node("PR1.2", 0, 10.5, 10.5, r=r_pad), pad=True)
    inside = node("V3", 0, 10.8, 10.5)  # 0.3 mm from the pad's centre
    outside = node("V4", 0, 10.5, 11.5)  # 1.0 mm: past r_pad, inside r_pad + R_VIA = 1.044 mm
    shape = box(0, 0, 20 * MM, 20 * MM)
    cavs = [cavity(shape), cavity(shape, 1, "In2.Cu", "In3.Cu")]
    stitches = [Stitch(v.key, (v, replace(v, cavity=1, sign=-1)), (5e-12,)) for v in (inside, outside)]
    s = build_system(cavs, [port("R1", pad)], stitches, 1 * MM)
    dl, notes = near_correction(s)
    dl = dl.toarray()
    col = {(v.key, v.cavity): k for k, v in enumerate(s.vias)}
    p = col[("PR1.2", 0)]
    assert notes == [] and dl[p, p] == pytest.approx(self_term(r_pad), rel=1e-9, abs=0)
    for v, at in ((inside, r_pad), (outside, 1.0 * MM)):
        q = col[(v.key, 0)]
        want = v.sign * MU0 * D * (-math.log(at / MM) / (2 * math.pi) + lattice_part(pad, v) - C0_LATTICE)
        assert dl[p, q] == dl[q, p] == pytest.approx(want, rel=1e-9, abs=0), v.key
    s2 = build_system(cavs, [port("R1", pad), port("C1", node("V5", 0, 10.9, 10.5))], stitches, 1 * MM)
    with pytest.raises(ValueError, match=r"(V3.*V5|V5.*V3) overlap"):  # 0.1 mm apart, barrels 0.15 mm
        near_correction(s2)


def entry(key, cav, x_mm, y_mm, r, sign=1, net="VDD") -> ViaNode:
    """A path island's plate-edge entry (paths.py: a contact strip, r = contact length / 4; ViaNode.edge)."""
    return replace(node(key, cav, x_mm, y_mm, r=r, sign=sign, net=net), edge=True)


def contact_mutual(p: ViaNode, q: ViaNode, h=1 * MM, d=D) -> float:
    """σ_p σ_q µ0 d [-(1/2π) ln(s / h) + Σ w w D - c0] at s = max(s_pq, the larger contact radius of the pair: a pad
    node's or an entry's), with no proximity term (rulings R2.3, R4.4)."""
    s = max([math.dist(p.xy, q.xy), *(n.r for n in (p, q) if n.pad or n.edge)])
    return p.sign * q.sign * MU0 * d * (-math.log(s / h) / (2 * math.pi) + lattice_part(p, q, h) - C0_LATTICE)


def test_adjacent_entries_do_not_trip_the_overlap_guard():
    """Ruling R4.4: the plate-edge entries of a path island (ViaNode.edge) are contact strips, not barrels, and
    adjacent strips of one chain overlap by construction (Kria SOM_5V0: 0.275 mm apart, r 0.18 + 0.225 mm). Such a
    pair raises no overlap error and gets no proximity term: its mutual is the thin-wire one at s = max(s_pq, the
    larger entry radius), and each self term stays at its own r. Two pairs 10 mm apart, both closer than r_p + r_q:
    A at 0.275 mm (past the larger r: the plain spacing) and B at 0.15 mm (inside r = 0.25 mm: s = r)."""
    a = entry("EIVDD.0.0", 0, 5.3, 5.6, 0.18 * MM), entry("EIVDD.0.1", 0, 5.575, 5.6, 0.225 * MM)
    b = entry("EIGND.0.0", 0, 15.2, 5.4, 0.25 * MM, net="GND"), entry("EIGND.0.4", 0, 15.2, 5.55, 0.25 * MM, net="GND")
    assert all(math.dist(p.xy, q.xy) < p.r + q.r for p, q in (a, b))
    vias = [*a, *b]
    dl, notes = near_correction(system(vias))
    dl = dl.toarray()
    assert notes == []
    for p, q in ((0, 1), (2, 3)):
        assert dl[p, q] == dl[q, p] == pytest.approx(contact_mutual(vias[p], vias[q]), rel=1e-12, abs=0)
    for k, v in enumerate(vias):
        assert dl[k, k] == pytest.approx(lattice_correction(v, v), rel=1e-12, abs=0)
    assert np.count_nonzero(dl) == 4 + 4  # the two pairs (beyond each other's reach) and the self terms


def test_entry_self_term_keeps_its_strip_radius():
    """R4.4: an entry's self term is (µ0 d / 2π) ln(r_e / r) at its own r, contact length / 4, never clamped (as a pad
    node's, R2.2: a strip wider than the lattice node spreads its current over more than one cell): a 2.4 mm strip
    (r = 0.6 mm, past H_FLOOR_R_MAX) at a cell centre, negative, with no note."""
    r = 0.6 * MM
    dl, notes = near_correction(system([entry("EIVDD.0.0", 0, 10.5, 10.5, r)]))
    assert notes == [] and dl[0, 0] == pytest.approx(self_term(r), rel=1e-9, abs=0) and dl[0, 0] < 0


def test_entry_near_a_via_uses_the_entry_radius():
    """R4.4: an entry 0.02 mm from a real via (on Kria PS_3V3 a rail entry sits 0.022 mm from a GND entry) is no
    overlap of barrels: their mutual is the thin-wire one at s = the entry's r (0.225 mm), with no proximity term, as
    a via inside a pad (R2.3). Each self term is its own. The via has the other sign."""
    e = entry("EIVDD.0.0", 0, 10.4, 10.3, 0.225 * MM)
    v = node("V3", 0, 10.42, 10.3, sign=-1)
    dl, notes = near_correction(system([e, v]))
    dl = dl.toarray()
    want = -MU0 * D * (-math.log(0.225 * MM / MM) / (2 * math.pi) + lattice_part(e, v) - C0_LATTICE)  # h = 1 mm
    assert want == pytest.approx(contact_mutual(e, v), rel=1e-15, abs=0)
    assert notes == [] and dl[0, 1] == dl[1, 0] == pytest.approx(want, rel=1e-12, abs=0)
    assert dl[0, 0] == pytest.approx(lattice_correction(e, e), rel=1e-12, abs=0)
    assert dl[1, 1] == pytest.approx(correction(v, v), rel=1e-12, abs=0)


def test_two_real_vias_still_raise_on_overlap():
    """R4.4: the overlap guard stands for two vias (different keys, neither a pad node nor an entry), entries around
    them or not: V0 and V7, 0.2 mm apart with barrels of 0.15 mm, raise, naming both, though an entry lies on both."""
    s = system([node("V0", 0, 10.5, 10.5), entry("EIVDD.0.0", 0, 10.6, 10.5, 0.225 * MM), node("V7", 0, 10.7, 10.5)])
    with pytest.raises(ValueError, match=r"vias V0 and V7 overlap"):
        near_correction(s)


# ---- barrels whose spread is not centred on them (Task 9) --------------------------------------------------------

def _holed(hole) -> MultiPolygon:
    """The 20 x 20 mm square less `hole` (a shapely box, mm x MM)."""
    return MultiPolygon([box(0, 0, 20 * MM, 20 * MM).difference(hole)])


def test_vias_moved_into_one_cell_get_no_pair_correction():
    """Two GND stitches 0.6 mm apart (In1 to In3 through VDD In2) inside a 4.5 x 12 mm hole of both cavities (a
    split, larger than ANTIPAD_MAX_AREA: not filled back), 0.8 mm from its edge at x = 8.5 mm: in each cavity their
    own cell (x 9-10 mm) has no copper, so mesh.py attaches both at the one copper cell nearest them, (8, 10), and the
    lattice holds their currents at one point. Their near field is not that of two barrels 0.6 mm apart: no pair
    correction (corrected at their spacing, the pair was -0.18 µ0 d against self terms of +0.045 µ0 d, and the runs'
    inductance diag(run_l) + Λ_rr had a -28 pH eigenvalue: Kria SOM_5V0's -221.6 pH, reduced to two vias). Each
    keeps its self term (its barrel about its own spread, here a cell centre), and the runs' inductance is
    positive definite."""
    cavs = [cavity(_holed(box(8.5 * MM, 4 * MM, 13 * MM, 16 * MM))),
            cavity(_holed(box(8.5 * MM, 4 * MM, 13 * MM, 16 * MM)), 1, "In2.Cu", "In3.Cu")]
    stitches = [Stitch(k, (node(k, 0, 9.3, y, net="GND"), node(k, 1, 9.3, y, sign=-1, net="GND")), (5e-12,))
                for k, y in (("V0", 10.2), ("V1", 10.8))]
    s = build_system(cavs, [], stitches, 1 * MM)
    col = {(v.key, v.cavity): k for k, v in enumerate(s.vias)}
    for c in (0, 1):
        assert s.node_of[("V0", c)] == s.node_of[("V1", c)] == s.node_index[s.part_of[s.node_of[("V0", c)]]][10, 8]
        assert s.b[:, [col[("V0", c)]]].nnz == s.b[:, [col[("V1", c)]]].nnz == 1
    assert sum("attached at the nearest copper" in n for n in s.notes) == 4
    dl, notes = near_correction(s)
    dl = dl.toarray()
    assert notes == []
    for c in (0, 1):
        p, q = col[("V0", c)], col[("V1", c)]
        assert dl[p, q] == dl[q, p] == 0.0
        assert dl[p, p] == dl[q, q] == pytest.approx(self_term(R_VIA), rel=1e-9, abs=0)
    m = np.diag(s.run_l) + (s.run_cols.T @ dl @ s.run_cols)
    assert np.linalg.eigvalsh(m)[0] > 0


def test_cut_spread_gets_no_pair_correction():
    """V0 sits 0.2 mm left of a 0.2 mm slot (x 8.9-9.1 mm): the faces across x = 9 mm have no copper, so its
    bilinear spread keeps its own cell and the one below it (weights 0.8, 0.2, renormalised), and the lattice holds
    its current 0.2 cells left of the via. V1, 0.94 mm away on the same side, has its whole spread. The pair's
    correction (the thin-wire mutual at the vias' centres against the lattice's mutual of spreads centred on them) does
    not hold for V0: none, and no proximity term. V0's self term is its barrel about its own spread (cut), V1's
    unchanged, and V1's pairs with vias whose spreads are whole keep the full correction (V2)."""
    v0, v1, v2 = node("V0", 0, 8.7, 10.3), node("V1", 0, 8.2, 11.1), node("V2", 0, 7.6, 11.6, sign=-1)
    s = build_system([cavity(_holed(box(8.9 * MM, 6 * MM, 9.1 * MM, 14 * MM)))],
                     [port("C0", v0), port("C1", v1), port("C2", v2)], [], 1 * MM)
    w0 = np.sort(np.abs(s.b[:, 0].toarray().ravel()))[::-1]
    assert w0[:2] == pytest.approx([0.8, 0.2], abs=1e-12) and np.count_nonzero(w0) == 2
    assert s.b[:, [1]].nnz == s.b[:, [2]].nnz == 4
    assert close(v0, v1) and math.dist(v0.xy, v1.xy) < 3 * MM
    dl, notes = near_correction(s)
    dl = dl.toarray()
    assert notes == [] and dl[0, 1] == dl[1, 0] == 0.0 and dl[0, 2] == dl[2, 0] == 0.0
    cut = MU0 * D * (0.8 * 0.2 * 2 * lattice_green(0, 1))  # Σ w w D over its two cells
    assert dl[0, 0] == pytest.approx(self_term(R_VIA) + cut, rel=1e-9, abs=0)
    assert dl[1, 1] == pytest.approx(correction(v1, v1), rel=1e-9, abs=0)
    assert dl[1, 2] == dl[2, 1] == pytest.approx(correction(v1, v2), rel=1e-9, abs=0)


def test_pad_nodes_pair_with_a_cut_via_gets_no_term():
    """A contact's pair with a barrel whose spread is off its centre gets no term (module docstring: Spreads off their
    via), as two barrels' does: V3 lies inside the pad of PR1.2 (a pad node, r 0.894 mm) 0.2 mm left of a 0.2 mm slot,
    so its spread is cut (weights 0.8, 0.2), and dl[pad, V3] is 0. The pad's other pairs are as before: with V4, also
    inside the pad but with its whole spread, the thin-wire mutual at max(s, r_pad) (ruling R2.3), and its self term
    (µ0 d / 2π) ln(r_e / r_pad)."""
    r_pad = 0.2235 * 4 * MM
    pad = replace(node("PR1.2", 0, 8.5, 10.5, r=r_pad), pad=True)  # on a cell centre
    v3, v4 = node("V3", 0, 8.7, 10.3), node("V4", 0, 7.9, 11.0)
    assert math.dist(pad.xy, v3.xy) < r_pad and math.dist(pad.xy, v4.xy) < r_pad
    s = build_system([cavity(_holed(box(8.9 * MM, 6 * MM, 9.1 * MM, 14 * MM)))],
                     [port("R1", pad), port("C3", v3), port("C4", v4)], [], 1 * MM)
    col = {v.key: k for k, v in enumerate(s.vias)}
    w3 = np.sort(np.abs(s.b[:, col["V3"]].toarray().ravel()))[::-1]
    assert w3[:2] == pytest.approx([0.8, 0.2], abs=1e-12) and np.count_nonzero(w3) == 2
    assert s.b[:, [col["V4"]]].nnz == 4
    dl, notes = near_correction(s)
    dl = dl.toarray()
    p, q3, q4 = col["PR1.2"], col["V3"], col["V4"]
    assert notes == [] and dl[p, q3] == dl[q3, p] == 0.0 and dl[q3, q4] == 0.0
    assert dl[p, q4] == dl[q4, p] == pytest.approx(contact_mutual(pad, v4), rel=1e-9, abs=0)
    assert dl[p, p] == pytest.approx(self_term(r_pad), rel=1e-9, abs=0)


def test_no_vias():
    dl, notes = near_correction(build_system([cavity(box(0, 0, 5 * MM, 5 * MM))], [], [], 1 * MM))
    assert dl.shape == (0, 0) and notes == []


def test_ten_thousand_vias_sparse_and_fast():  # 10 000 vias at 0.8 x 1 mm pitch, h = 0.5 mm: bounded nnz, < 2 s
    """The lattice correction reaches 3 cells (1.5 mm: 9 vias of this grid, itself included), the proximity term
    20 r = 3 mm (33 vias): nnz <= 33 per via."""
    xs, ys = np.meshgrid((np.arange(125) + 0.5) * 0.8, (np.arange(80) + 0.5) * 1.0)
    vias = [node(f"V{k}", 0, x, y) for k, (x, y) in enumerate(zip(xs.ravel(), ys.ravel()))]
    cav = cavity(box(0, 0, 100 * MM, 80 * MM))
    s = build_system([cav], [port("P", *vias)], [], 0.5 * MM)
    t0 = time.perf_counter()
    dl, _ = near_correction(s)
    assert time.perf_counter() - t0 < 2.0
    assert dl.shape == (10_000, 10_000) and dl.nnz <= 33 * 10_000


# --- end to end: lattice + correction vs the exact two-cylinder form ----------------------------------------------

S_PAIR = 1 * MM  # loop via spacing: h = 2 s is then 2 mm; r = s / (s/r)
N_FREE = 6  # placements per case at random sub-cell positions and directions
N_SHARED = 6  # more with both vias in one cell, for h >= s


@cache
def _grounded_lu(h: float):
    """splu of the 60 x 60 mm square's k_geom at cell size h, unknown 0 (a corner, far from the vias) grounded. The
    vias do not change K (no antipads here), so every placement at this h shares it."""
    return splu(system([], size_mm=60, h=h).k_geom.tocsc()[1:, 1:])


def _placements(h: float, rng: np.random.Generator) -> list[tuple[np.ndarray, np.ndarray, tuple[int, int]]]:
    """(a, b, signs), a and b in mm: via 0 at a random point of the cell at the plate centre, via 1 at S_PAIR from it
    in a random direction, random physical signs; for h >= s, N_SHARED more with both vias in that one cell."""
    origin = math.floor(30 * MM / h) * h
    out = []
    for shared in [False] * N_FREE + [True] * (N_SHARED if h >= S_PAIR else 0):
        while True:
            a = origin + rng.uniform(0, h, 2)
            t = rng.uniform(0, 2 * math.pi)
            b = a + S_PAIR * np.array([math.cos(t), math.sin(t)])
            if not shared or (np.floor((b - origin) / h) == 0).all():
                break
        out.append((a / MM, b / MM, (int(rng.choice([-1, 1])), int(rng.choice([-1, 1])))))
    return out


def loop_errors(s_over_r: float, h_over_s: float) -> list[float]:
    """Relative error of the static loop inductance (lattice µ0 d bᵀ K⁺ b plus ΔL, at the via columns) against
    (µ0 d / π) acosh(s / 2r) for each placement of _placements (seeded per case). The loop current is +1 A up one
    via and down the other at node level: column currents (1, -σ0 σ1)."""
    h, r = h_over_s * S_PAIR, S_PAIR / s_over_r
    lu = _grounded_lu(h)
    exact = MU0 * D / math.pi * math.acosh(s_over_r / 2)
    errors = []
    for a, b, (s0, s1) in _placements(h, np.random.default_rng([round(10 * s_over_r), round(100 * h_over_s)])):
        s = system([node("V0", 0, *a, r=r, sign=s0), node("V1", 0, *b, r=r, sign=s1)], size_mm=60, h=h)
        i_col = np.array([1.0, -s0 * s1])
        inj = s.b @ i_col  # +w and -w over the two vias' cells
        assert abs(inj.sum()) < 1e-12 and abs(inj).sum() <= 2 + 1e-12
        v = np.zeros(len(inj))
        v[1:] = lu.solve(inj[1:])
        dl, _ = near_correction(s)
        loop = MU0 * D * (inj @ v) + i_col @ (dl @ i_col)
        errors.append(loop / exact - 1)
    return errors


@pytest.mark.parametrize("s_over_r, h_over_s", [(sr, hs) for sr in (2.5, 5, 10, 30) for hs in (0.25, 0.5, 1.0, 2.0)])
def test_two_via_loop_inductance(s_over_r, h_over_s):
    """60 x 60 mm pair, d = 0.1 mm, s = 1 mm, h in (s/4, s/2, s, 2s), vias at random sub-cell positions (both in one
    cell among them when h >= s), edges far away: the loop inductance is (µ0 d / π) acosh(s / 2r) within 3 %. The
    proximity term makes the pair mutual the exact two-cylinder one wherever s <= 20 r (s/r = 2.5, 5, 10), within
    the lattice correction's radius or not; at h = s/4 the pair is beyond the radius and the lattice's own mutual of
    the two bilinear spreads stands for the rest (true positions to O(h² / s²)). At s/r = 30 the thin-wire mutual
    stands (+0.03 %)."""
    errors = loop_errors(s_over_r, h_over_s)
    assert len(errors) == N_FREE + (N_SHARED if h_over_s >= 1 else 0)
    assert max(abs(e) for e in errors) < 0.03, errors
