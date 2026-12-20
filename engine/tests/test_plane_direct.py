"""Direct complex solve of the plane system (spec §5.1-§5.3, ruling R7.1): via-level Z between port columns with the
stitch runs as unknowns of an augmented system (so the near-field correction reaches stitch columns), the cell-level
Z of arbitrary current distributions, the materials (full Z' and the legacy simplified one), and the constant modes
taken out exactly (plane capacitance at 100 kHz). Validation cases 1 and 2 live in validation/test_plane_rect.py and
test_plane_viapair.py. Units: m; MM converts.
"""

from __future__ import annotations

import dataclasses
import gc
import math

import numpy as np
import pytest
import scipy.sparse as sp
from cases import plane_pair_board, six_layer_gnd_vdd_gnd, six_layer_gnd_vdd_gnd_vdd_gnd
from scipy.sparse.linalg import splu
from shapely.geometry import MultiPolygon, box

from emsolver.constants import EPS0, MU0, RHO_CU_20
from emsolver.pdn.plane.cavities import Cavity, find_cavities
from emsolver.pdn.plane import direct
from emsolver.pdn.plane.direct import constant_modes, rhs_block, z_cells_direct, z_vias_direct
from emsolver.pdn.plane.mesh import build_system
from emsolver.pdn.plane.nearfield import near_correction
from emsolver.pdn.plane.physics import y_shunt, z_series, z_surface
from emsolver.pdn.plane.ports import Port, Stitch, ViaNode, find_ports
from emsolver.project import RailSpec

MM = 1e-3
T_CU = 35e-6


def _decap(ref, x, y):  # 0402-like on F.Cu: VDD pad left, GND pad right, 1 mm apart, a via in each pad
    return {"ref": ref, "kind": "decap", "at": (x * MM, y * MM), "pkg": "Capacitor_SMD:C_0402_1005Metric",
            "value": "100n", "pins": [(-0.5 * MM, 0.0, "VDD", True), (0.5 * MM, 0.0, "GND", True)]}


def _stitched(h=1 * MM, four=False):
    """GND In1 / VDD In2 / GND In3, 50 x 40 mm, d = 0.2 mm: three decaps on F.Cu (each a VDD port node in In1/In2,
    its GND via a stitch In1 -> In3) and three more GND stitches. four: GND In1 / VDD In2 / GND In3 / VDD In4 /
    GND B.Cu, where each decap's VDD via is a stitch In2 -> In4 and every GND via one of two runs (In1 -> In3,
    In3 -> B.Cu): the four cavities tied at one constant."""
    make = six_layer_gnd_vdd_gnd_vdd_gnd if four else six_layer_gnd_vdd_gnd
    board = make(stitch=[(10.3 * MM, 12.1 * MM), (30.7 * MM, 25.2 * MM), (21 * MM, 20.6 * MM)],
                 parts=[_decap("C1", 20, 20), _decap("C2", 35, 10), _decap("C3", 12.3, 31.7)])
    cavs, _ = find_cavities(board, "VDD", "GND", fringing=False)  # the copper as drawn: pinned numbers, exact areas
    ports, stitches, _ = find_ports(board, RailSpec("VDD", 1.0, "", []), cavs, ["C1", "C2", "C3"])
    assert [len(p.nodes) for p in ports] == [1, 1, 1] and len(stitches) == (9 if four else 6)
    return build_system(cavs, ports, stitches, h)


def _single(h=1 * MM):
    """GND In1 / VDD In2, 50 x 40 mm, d = 0.2 mm, the same three decaps: one cavity, no stitch."""
    board = plane_pair_board(a=0.05, b=0.04, d=0.2e-3,
                             parts=[_decap("C1", 20, 20), _decap("C2", 35, 10), _decap("C3", 12.3, 31.7)])
    cavs, _ = find_cavities(board, "VDD", "GND", fringing=False)  # the copper as drawn: pinned numbers, exact areas
    ports, stitches, _ = find_ports(board, RailSpec("VDD", 1.0, "", []), cavs, ["C1", "C2", "C3"])
    assert stitches == []
    return build_system(cavs, ports, stitches, h)


def _legacy_y(c: Cavity, f: float) -> complex:
    """Y' of the legacy simplified model (cavity.py's lossy wavenumber with Z' = j w mu0 d): S/m^2."""
    delta_s = min(math.sqrt(RHO_CU_20 / (math.pi * f * MU0)), min(c.t_upper, c.t_lower))
    return 1j * 2 * math.pi * f * EPS0 * c.eps_r * (1 - 1j * (c.tan_d + delta_s / c.d)) / c.d


def _plain_y(s, f: float, full_zs: bool) -> sp.csr_matrix:
    """Y0 + couplings / (j w) assembled from the physics module (module docstring of direct.py), the stamp form."""
    fa, w = np.array([f]), 2 * math.pi * f
    y = s.couplings / (1j * w)
    for c in s.cavities:
        if full_zs:
            zp = z_series(fa, c.d, z_surface(fa, RHO_CU_20, c.t_upper), z_surface(fa, RHO_CU_20, c.t_lower))[0]
            yp = y_shunt(fa, c.eps_r, c.tan_d, c.d)[0]
        else:
            zp, yp = 1j * w * MU0 * c.d, _legacy_y(c, f)
        on = (s.cavity_of == c.index).astype(float)
        y = y + sp.diags(on * yp * c.d * s.c_geom) + sp.diags(on / zp) @ s.k_geom
    return y.tocsr()


def test_port_columns_only_reciprocal():
    """(Vp, Vp) over the port columns (the first Vp of b), not the stitch columns; reciprocal (Z = Z^T) to rounding,
    with ΔL on port and stitch columns; dl=None is near_correction(sys)."""
    s = _stitched()
    vp = int((s.port_of >= 0).sum())
    assert vp == 3 and len(s.vias) == 3 + 2 * 6 and s.run_cols.shape == (15, 6)
    dl, _ = near_correction(s)
    assert abs(dl[:, vp:]).sum() > 0  # the stitch columns have a correction of their own
    for f in (1e5, 1e7, 1e9):
        z = z_vias_direct(s, f)
        assert z.shape == (3, 3)
        assert np.abs(z - z.T).max() <= 1e-12 * np.abs(z).max()
        assert np.array_equal(z, z_vias_direct(s, f, dl=dl))
    with pytest.raises(ValueError, match="> 0 Hz"):
        z_vias_direct(s, 0.0)
    no_ports = build_system(s.cavities, [], [], 1 * MM)
    assert z_vias_direct(no_ports, 1e6).shape == (0, 0)


@pytest.mark.parametrize("full_zs", [False, True])
def test_augmented_equals_couplings_stamp_without_near_field(full_zs):
    """With ΔL = 0 the augmented system (stitch runs as unknowns) is the plain cell solve with the couplings stamped,
    (Y0 + couplings / (j w)) V = B_p I, to rtol 1e-10: elementwise from 100 MHz, where the plain solve is accurate to
    that, and on zero-sum port combinations (no constant mode) from 10 MHz; lower, the plain solve's own constant-mode
    error exceeds 1e-10 (test_constant_modes_exact_at_low_frequency). z_cells_direct of the port columns is the same
    solve."""
    s = _stitched()
    vp = int((s.port_of >= 0).sum())
    b_p = s.b.tocsc()[:, :vp]
    zero = sp.csr_matrix((len(s.vias), len(s.vias)))
    diff = np.array([[1.0, -1.0, 0.0], [0.0, 1.0, -1.0]]).T
    for f in (1e7, 1e8, 3e8, 1e9):
        plain = b_p.T @ splu(_plain_y(s, f, full_zs).tocsc()).solve(b_p.toarray().astype(complex))
        aug = z_vias_direct(s, f, full_zs=full_zs, dl=zero)
        assert np.array_equal(aug, z_cells_direct(s, f, b_p, full_zs=full_zs))
        if f >= 1e8:
            np.testing.assert_allclose(aug, plain, rtol=1e-10, atol=0)
        np.testing.assert_allclose(diff.T @ aug @ diff, diff.T @ plain @ diff, rtol=1e-10, atol=0)


def test_plane_capacitance_and_materials():
    """A current spread over every unknown in proportion to its shunt admittance (coverage) excites the constant mode
    only: Z = 1 / (Y' A), A the copper area, exactly, with Y' = j w eps0 eps_r eps_scale (1 - j tan_d) / d (full Z')
    or the legacy model's, tan_d + delta_s / d with delta_s = min(skin depth, plate) (simplified)."""
    s = _single()
    c = s.cavities[0]
    inj = sp.csc_matrix(s.c_geom[:, None] / s.c_geom.sum())
    area = s.c_geom.sum() * c.d
    assert area == pytest.approx(0.05 * 0.04, rel=1e-12)
    for f in (1e5, 3e7, 1e9):
        y_full = y_shunt(np.array([f]), c.eps_r * 0.95, c.tan_d, c.d)[0]
        assert z_cells_direct(s, f, inj, 0.95)[0, 0] == pytest.approx(1 / (y_full * area), rel=1e-12)
        legacy = _legacy_y(c, f)
        assert z_cells_direct(s, f, inj, full_zs=False)[0, 0] == pytest.approx(1 / (legacy * area), rel=1e-12)


@pytest.mark.parametrize("board", ["single", "stitched", "four"])
def test_constant_modes_exact_at_low_frequency(board):
    """Below the first resonance Z = Z_00 + j w L (simplified Z': the rest is static inductance up to (f / f_10)^2),
    Z_00 = 1 / (Y' A) of the cavities the port's current charges (one cavity; two stitched cavities, or four, tied at
    one constant). So (Z - Z_00) / (j w) at 100 kHz equals it at 1 MHz entry by entry: the constant mode, ~10^6 x
    j w L at 100 kHz, is exact to better than 1e-9 of itself (a plain LU solve leaves 1e-5 or more)."""
    s = {"single": _single, "stitched": _stitched, "four": lambda: _stitched(four=True)}[board]()
    area = sum(s.c_geom[s.cavity_of == c.index].sum() * c.d for c in s.cavities)

    def l_rest(f):
        z00 = 1 / (_legacy_y(s.cavities[0], f) * area)  # every cavity has the same d, eps_r, tan_d, plates
        return (z_vias_direct(s, f, full_zs=False) - z00) / (1j * 2 * math.pi * f)

    lo, hi = l_rest(1e5), l_rest(1e6)
    assert abs(lo.imag).max() < 1e-6 * abs(lo.real).max()  # inductive
    assert 50e-12 < lo.real.diagonal().min() and lo.real.diagonal().max() < 1e-9  # spreading L of each port
    np.testing.assert_allclose(lo, hi, rtol=1e-4, atol=0)


LOOP_D, LOOP_R, LOOP_S = 0.1 * MM, 0.15 * MM, (1.0 * MM, 1.2 * MM)  # the stitch loop: d, via radius, s_PS, s_QS
LOOP_L_SEG = MU0 * T_CU / (2 * math.pi) * math.log(0.4 * MM / LOOP_R)  # the stitch through VDD In2, 0.4 mm antipad


def _stitch_loop_z(h: float, f: float, full_zs: bool, port_only: bool = False) -> complex:
    """Z_AA + Z_BB - Z_AB - Z_BA of the stitch loop (test_stitch_near_field_reaches_the_loop) at f; port_only: ΔL
    kept on the port columns only."""
    sq = MultiPolygon([box(0, 0, 30 * MM, 30 * MM)])
    cavs = [Cavity(0, "In1.Cu", "In2.Cu", "In2.Cu", "In1.Cu", LOOP_D, 4.3, 0.02, T_CU, T_CU, sq, sq.area, ()),
            Cavity(1, "In2.Cu", "In3.Cu", "In2.Cu", "In3.Cu", LOOP_D, 4.3, 0.02, T_CU, T_CU, sq, sq.area, ())]
    xs, (s_ps, s_qs), r = (15.37 * MM, 14.81 * MM), LOOP_S, LOOP_R
    p_xy = (xs[0] + s_ps * math.cos(0.3), xs[1] + s_ps * math.sin(0.3))
    q_xy = (xs[0] + s_qs * math.cos(2.1), xs[1] + s_qs * math.sin(2.1))
    ports = [Port("A", "decap", "A", p_xy, "F.Cu", (ViaNode("VA", "VDD", 0, p_xy, r, 1),), (0.0,), ()),
             Port("B", "decap", "B", q_xy, "B.Cu", (ViaNode("VB", "VDD", 1, q_xy, r, 1),), (0.0,), ())]
    stitch = Stitch("VS", (ViaNode("VS", "GND", 0, xs, r, 1), ViaNode("VS", "GND", 1, xs, r, -1)), (LOOP_L_SEG,))
    s = build_system(cavs, ports, [stitch], h)
    dl, _ = near_correction(s)
    if port_only:
        on = (s.port_of >= 0).astype(float)
        dl = dl.multiply(np.outer(on, on)).tocsr()
    loop = np.array([1.0, -1.0])
    return complex(loop @ z_vias_direct(s, f, full_zs=full_zs, dl=dl) @ loop)


def test_stitch_near_field_reaches_the_loop():
    """GND In1 / VDD In2 / GND In3 (hand-built, 30 x 30 mm, d = 0.1 mm, r = 0.15 mm): port A's VDD via enters the
    upper cavity, port B's the lower one, a GND stitch between them (In1 -> In3) closes the loop. The loop inductance
    Im(Z_AA + Z_BB - Z_AB - Z_BA) / w at 1 MHz runs P -> S in the upper cavity, down the stitch's plate segment and
    S -> Q in the lower one. At h = 1 mm (both pairs within about a cell) it is within 2 % of the same system at
    h / 4 with the full correction, and much nearer it than with ΔL kept on the port columns only (the stitch's own
    near field left to the lattice); h / 4 matches the closed form (µ0 d / π)(acosh(s_PS / 2r) + acosh(s_QS / 2r)) +
    L_segment within 2 %."""
    f = 1e6

    def inductance(h, port_only=False):
        return _stitch_loop_z(h, f, False, port_only).imag / (2 * math.pi * f)

    fine, coarse, port_only = inductance(0.25 * MM), inductance(1 * MM), inductance(1 * MM, port_only=True)
    exact = MU0 * LOOP_D / math.pi * (math.acosh(LOOP_S[0] / (2 * LOOP_R)) + math.acosh(LOOP_S[1] / (2 * LOOP_R)))
    assert fine == pytest.approx(exact + LOOP_L_SEG, rel=0.02)
    assert coarse == pytest.approx(fine, rel=0.02)
    assert abs(coarse - fine) < abs(port_only - fine)
    assert abs(port_only / fine - 1) > 0.1  # the stitch's correction is a real part of the loop


def test_stitch_near_field_carries_full_series_impedance():
    """R7.5 on stitch columns (M7.6): with full_zs=True the stitch loop at 1 MHz is
    Z' (acosh(s_PS / 2r) + acosh(s_QS / 2r)) / π + j w L_segment within 2 % at h = 1 mm and at h / 4 (Z' with the
    plates' surface impedance, here as large as j w mu0 d), and everything but the segment scales by Z' / (j w mu0 d)
    from the full_zs=False loop to 1e-5 (only the shunt branch differs otherwise, by (f / f_10)^2 ~ 2e-7). Without the
    stitch columns' ΔL the loop moves by > 10 %."""
    f = 1e6
    fa, w = np.array([f]), 2 * math.pi * f
    zp = z_series(fa, LOOP_D, z_surface(fa, RHO_CU_20, T_CU), z_surface(fa, RHO_CU_20, T_CU))[0]
    assert abs(zp.real) > 0.5 * w * MU0 * LOOP_D  # the plates matter at 1 MHz
    exact = zp / math.pi * sum(math.acosh(s / (2 * LOOP_R)) for s in LOOP_S) + 1j * w * LOOP_L_SEG
    for h in (1 * MM, 0.25 * MM):
        full, simple = _stitch_loop_z(h, f, True), _stitch_loop_z(h, f, False)
        assert abs(full / exact - 1) < 0.02, (h, full, exact)
        seg = 1j * w * LOOP_L_SEG
        assert abs(full / (zp / (1j * w * MU0 * LOOP_D) * (simple - seg) + seg) - 1) < 1e-5
    assert abs(_stitch_loop_z(1 * MM, f, True, port_only=True) / _stitch_loop_z(1 * MM, f, True) - 1) > 0.1


def _islands():
    """GND In1 / VDD In2 / GND In3, 50 x 40 mm, d = 0.2 mm (hand-built): In1 split into a left (x < 15 mm) and a right
    (x > 35 mm) island, In3 a left one (x < 15 mm) and a small far-right one with no via. Two GND stitches tie In1-left
    to In3-left; ports A (VDD via into the upper cavity) and B (into the lower) over the left, C over In1-right. Four
    parts in three constant-mode sets: {upper-left, lower-left} (joined by the runs), {upper-right} (isolated, one
    port), {lower far-right} (isolated, no via)."""
    d, r = 0.2 * MM, 0.15 * MM
    left = box(0, 0, 15 * MM, 40 * MM)
    upper = MultiPolygon([left, box(35 * MM, 0, 50 * MM, 40 * MM)])
    lower = MultiPolygon([left, box(42 * MM, 30 * MM, 50 * MM, 40 * MM)])
    cavs = [Cavity(0, "In1.Cu", "In2.Cu", "In2.Cu", "In1.Cu", d, 4.3, 0.02, T_CU, T_CU, upper, upper.area, ()),
            Cavity(1, "In2.Cu", "In3.Cu", "In2.Cu", "In3.Cu", d, 4.3, 0.02, T_CU, T_CU, lower, lower.area, ())]

    def port(name, cav, x, y):
        node = ViaNode(name, "VDD", cav, (x * MM, y * MM), r, 1)
        return Port(name, "decap", name, node.xy, "B.Cu" if cav else "F.Cu", (node,), (0.0,), ())

    l_seg = MU0 * T_CU / (2 * math.pi) * math.log(0.4 * MM / r)
    stitches = [Stitch(k, (ViaNode(k, "GND", 0, (x * MM, y * MM), r, 1), ViaNode(k, "GND", 1, (x * MM, y * MM), r, -1)),
                       (l_seg,)) for k, x, y in (("S0", 10.3, 20.1), ("S1", 3.7, 35.2))]
    ports = [port("A", 0, 5.2, 10.3), port("B", 1, 8.1, 30.6), port("C", 0, 42.3, 12.2)]
    return build_system(cavs, ports, stitches, 1 * MM), left.area


def test_constant_modes_of_stitch_tied_and_isolated_islands():
    """Multi-component deflation (M7.6): each set's constant mode is exact at 100 kHz, Z_00 = 1 / (Y' A_set) between
    ports of one set (A and B: both left islands, 2 x 15 x 40 mm, the runs tie them) and 0 between sets (C: the right
    island alone, 15 x 40 mm), so (Z - Z_00) / (j w) at 100 kHz equals it at 1 MHz; the island with no via is a set of
    its own that nothing excites. Z between the sets is exactly 0."""
    s, a_left = _islands()
    e, null, group = constant_modes(s)
    assert e.shape[1] == 4 and null.shape[1] == 3 and sorted(np.bincount(group).tolist()) == [1, 1, 2]
    set_area = np.array([2 * a_left, 2 * a_left, a_left])
    same = np.array([[1.0, 1.0, 0.0], [1.0, 1.0, 0.0], [0.0, 0.0, 1.0]])

    def l_rest(f):
        z = z_vias_direct(s, f, full_zs=False)
        assert np.all(z[:2, 2] == 0) and np.all(z[2, :2] == 0)
        z00 = same / (_legacy_y(s.cavities[0], f) * set_area[:, None])
        return (z - z00) / (1j * 2 * math.pi * f)

    lo, hi = l_rest(1e5), l_rest(1e6)
    assert 50e-12 < lo.real.diagonal().min() and lo.real.diagonal().max() < 1e-9
    np.testing.assert_allclose(lo, hi, rtol=1e-4, atol=0)


@pytest.mark.parametrize("full_zs", [True, False])
def test_constant_part_is_the_solves_own(full_zs):
    """direct.constant_part (the guard's Z_board metric, spec §5.4; Task 12 fix round 2): G Y^-1 G^T is the constant
    modes' part of z_vias_direct with the solve's own Y', its loss included, at the εr scale: 1 / (Y' A_set) between
    ports of one set (A and B: the runs tie both left islands) and 0 across sets (C), Y' = j w eps0 eps_r eps_scale
    (1 - j loss) / d with loss tan_d (full Z') or tan_d + delta_s / d (the loss term the simplified solve adds). The
    rest of z_vias_direct is the spreading: with the simplified Z' (no plate resistance), (Z - G Y^-1 G^T) / (j w) at
    100 kHz equals it at 1 MHz."""
    s, a_left = _islands()
    c = s.cavities[0]
    set_area = np.array([2 * a_left, 2 * a_left, a_left])
    same = np.array([[1.0, 1.0, 0.0], [1.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
    rest = {}
    for f in (1e5, 1e6):
        w = 2 * math.pi * f
        loss = c.tan_d + (0.0 if full_zs else min(math.sqrt(RHO_CU_20 / (math.pi * f * MU0)), T_CU) / c.d)
        yp = 1j * w * EPS0 * c.eps_r * 1.05 * (1 - 1j * loss) / c.d
        g, y = direct.constant_part(s, f, 1.05, full_zs=full_zs)
        k = g @ np.linalg.solve(y, g.T)
        np.testing.assert_allclose(k, same / (yp * set_area[:, None]), rtol=1e-12, atol=1e-12 * abs(k).max())
        z = z_vias_direct(s, f, 1.05, full_zs=full_zs)
        assert abs(z - k).max() < 1e-4 * abs(k).max()  # the constant modes are most of Z this low
        rest[f] = (z - k) / (1j * w)
    if not full_zs:
        assert 50e-12 < rest[1e5].real.diagonal().min() and rest[1e5].real.diagonal().max() < 1e-9
        np.testing.assert_allclose(rest[1e5], rest[1e6], rtol=1e-4, atol=0)


def test_constant_modes_cached_per_system():
    """M7.4: the constant modes are computed once per PlaneSystem and forgotten with it."""
    s = _single()
    first = constant_modes(s)
    assert constant_modes(s) is first
    key = id(s)
    assert key in direct._MODES
    del s, first
    gc.collect()
    assert key not in direct._MODES


def test_constant_modes_require_integral_couplings():
    """M7.5: G = U^T E is integral by construction (each node's weights sum to its sign); a b whose columns do not is
    refused rather than rounded."""
    s = _stitched()
    with pytest.raises(AssertionError, match="not integral"):
        constant_modes(dataclasses.replace(s, b=(s.b * 0.5).tocsr()))


def test_rhs_blocks_by_byte_budget(monkeypatch):
    """M7.3: the dense right-hand sides come in blocks of RHS_BYTES (at least one column); one column at a time gives
    the same Z."""
    assert rhs_block(1000, 16) == direct.RHS_BYTES // 16000
    assert rhs_block(10**9, 16) == 1
    s = _stitched()
    vp = int((s.port_of >= 0).sum())
    inj = s.b.tocsc()[:, :vp]
    f = 3e8
    vias, cells = z_vias_direct(s, f), z_cells_direct(s, f, inj)
    monkeypatch.setattr(direct, "RHS_BYTES", 1)
    assert rhs_block(len(s.c_geom), 16) == 1
    np.testing.assert_allclose(z_vias_direct(s, f), vias, rtol=0, atol=1e-12 * abs(vias).max())
    np.testing.assert_allclose(z_cells_direct(s, f, inj), cells, rtol=0, atol=1e-12 * abs(cells).max())


# --- ruling R7.5: the near-field correction carries the cavity's full series impedance -------------------------------

D_PAIR, R_PAIR, EPS_PAIR, TAN_PAIR = 0.1e-3, 0.15e-3, 4.3, 0.02


def _pair_loop(s_over_r: float, h: float, f: float, full_zs: bool) -> complex:
    """Z11 + Z22 - 2 Z12 of one via pair (r = 0.15 mm, spacing s) in a square 0.1 mm plane pair of 35 um copper plates,
    side min(60 mm, 500 h); the first via at a seeded point of a cell at the centre, the second s away."""
    s, side = s_over_r * R_PAIR, min(60 * MM, 500 * h)
    sq = MultiPolygon([box(0, 0, side, side)])
    cav = Cavity(0, "In1.Cu", "In2.Cu", "In2.Cu", "In1.Cu", D_PAIR, EPS_PAIR, TAN_PAIR, T_CU, T_CU, sq, sq.area, ())
    rng = np.random.default_rng([round(10 * s_over_r), round(1e7 * h)])
    a = (math.floor(side / 2 / h) + rng.uniform(0, 1, 2)) * h
    t = rng.uniform(0, 2 * math.pi)
    xy = [a, a + s * np.array([math.cos(t), math.sin(t)])]
    ports = []
    for j, p in enumerate(xy):
        node = ViaNode(f"V{j}", "VDD", 0, (float(p[0]), float(p[1])), R_PAIR, 1)
        ports.append(Port(f"P{j}", "decap", f"P{j}", node.xy, "F.Cu", (node,), (0.0,), ()))
    z = z_vias_direct(build_system([cav], ports, [], h), f, full_zs=full_zs)
    return complex(np.array([1.0, -1.0]) @ z @ np.array([1.0, -1.0]))


@pytest.mark.parametrize("f", [1e6, 1e8])
@pytest.mark.parametrize("s_over_r", [5, 10])
def test_via_pair_loop_carries_full_series_impedance(s_over_r, f):
    """full_zs=True: the loop Z of a via pair is Z'(f) acosh(s / 2r) / pi (the plates' surface impedance included, not
    only j w mu0 d) within 3 % for every h of the case-2 set (<= 1 mm), and varies by < 3 % over h."""
    fa = np.array([f])
    z_prime = z_series(fa, D_PAIR, z_surface(fa, RHO_CU_20, T_CU), z_surface(fa, RHO_CU_20, T_CU))[0]
    exact = z_prime * math.acosh(s_over_r / 2) / math.pi
    s = s_over_r * R_PAIR
    hs = sorted({min(x, 1 * MM) for x in (s / 4, s / 2, s, 2 * s)})
    ratio = [_pair_loop(s_over_r, h, f, True) / exact for h in hs]
    assert all(abs(r - 1) < 0.03 for r in ratio), (hs, ratio)
    mags = np.abs(ratio)
    assert (mags.max() - mags.min()) / mags.mean() < 0.03, (hs, ratio)


def test_via_pair_near_field_unchanged_without_full_zs():
    """full_zs=False keeps jw dL: Z entries of the stitched board (port and stitch dL) pinned from 780bb52."""
    s = _stitched(1 * MM)
    pinned = {1e6: [39.26447081115045 - 201.35526394201915j, 39.2644708111429 - 201.35628770566305j,
                    39.26447081113544 - 201.35637094751343j, 39.264470811166234 - 201.35507294050998j],
              1e8: [0.11047446925160784 - 1.984579984770622j, 0.11047240234993927 - 2.086995210397411j,
                    0.11047036055504952 - 2.09535775798183j, 0.11047879392160867 - 1.9653985735304838j]}
    for f, want in pinned.items():
        z = z_vias_direct(s, f, full_zs=False)
        assert [z[0, 0], z[0, 1], z[1, 2], z[2, 2]] == pytest.approx(want, rel=1e-10, abs=0)


@pytest.mark.parametrize("make", [_single, _stitched])
def test_factor_symmetric_mode_checked_against_partial_pivoting(monkeypatch, make):
    """R12.1: the augmented system's factorisation in SuperLU's symmetric mode gives the partial-pivoting result to
    rounding; a factorisation that misses the backward-error check is redone with partial pivoting."""
    s = make()
    dl, _ = near_correction(s)
    calls = []
    real = direct.splu

    def spy(a, **k):
        if a.shape[0] == len(s.c_geom) + s.run_cols.shape[1]:  # the augmented system (not the constant modes')
            calls.append(k.get("options", {}).get("SymmetricMode", False))
        return real(a, **k)

    monkeypatch.setattr(direct, "splu", spy)
    for f in (1e5, 1e7, 1e9):
        calls.clear()
        fast = z_vias_direct(s, f, dl=dl)
        assert calls == [True]  # the symmetric mode passed its check
        monkeypatch.setattr(direct, "LU_RTOL", -1.0)  # every check misses
        calls.clear()
        slow = z_vias_direct(s, f, dl=dl)
        assert calls == [True, False]  # redone with partial pivoting
        monkeypatch.setattr(direct, "LU_RTOL", 1e-12)
        assert np.allclose(fast, slow, rtol=1e-12, atol=0)
