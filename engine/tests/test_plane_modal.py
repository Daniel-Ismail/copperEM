"""Modal fast sweep of the plane system (spec §5.4, rulings R8.1-R8.7): the modal model against the direct solve (the
arbiter) through guard(), at 12 check frequencies from 1 MHz to f_top that include three resonances found from the
direct solve, with the via-level Z as it is (Z_00) and with RL terminations at the other ports; stitched cavities of
different materials and more stitch runs than the field basis (the Galerkin model, R8.6); εr scaling; the constant
modes as the plane capacitance; zero-capacitance cut cells; passivity. Units: m; MM converts."""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest
from cases import plane_pair_board, six_layer_gnd_vdd_gnd, split_gnd_board
from scipy.optimize import minimize_scalar
from shapely.geometry import MultiPolygon, box

from emsolver.constants import EPS0
from emsolver.model import Dielectric, Stackup
from emsolver.notes import CAUTION
from emsolver.pdn.plane import modal
from emsolver.pdn.plane.cavities import Cavity, find_cavities
from emsolver.pdn.plane.direct import z_vias_direct
from emsolver.pdn.plane.mesh import build_system
from emsolver.pdn.plane.modal import build_modal, guard
from emsolver.pdn.plane.nearfield import near_correction
from emsolver.pdn.plane.ports import Port, Stitch, ViaNode, find_ports
from emsolver.project import RailSpec

MM = 1e-3
F_TOP = 2e9  # every case has at least three resonances below it at h = 1 mm (auto_h: H_MAX)
GUARD_TOL = 5e-3  # spec §5.4: 0.5 %
R_TERM, L_TERM = 10e-3, 0.5e-9  # an MLCC's ESR and ESL, no capacitance: the plane's static part dominates Z_in


def _decap(ref, x, y):  # 0402-like on F.Cu: VDD pad left, GND pad right, 1 mm apart, a via in each pad
    return {"ref": ref, "kind": "decap", "at": (x * MM, y * MM), "pkg": "Capacitor_SMD:C_0402_1005Metric",
            "value": "100n", "pins": [(-0.5 * MM, 0.0, "VDD", True), (0.5 * MM, 0.0, "GND", True)]}


def _load(ref, x, y):  # 3 x 3 pins at 1 mm pitch, VDD/GND checkerboard (5 VDD vias), a via in each pad
    pins = [((i - 1) * MM, (j - 1) * MM, "VDD" if (i + j) % 2 == 0 else "GND", True)
            for i in range(3) for j in range(3)]
    return {"ref": ref, "kind": "load", "at": (x * MM, y * MM), "pkg": "BGA", "pins": pins}


def _system(board, refs, h=1 * MM):
    cavs, _ = find_cavities(board, "VDD", "GND", fringing=False)  # the copper as drawn: exact C, the cut-cell sliver
    ports, stitches, _ = find_ports(board, RailSpec("VDD", 1.0, "", []), cavs, refs)
    return build_system(cavs, ports, stitches, h)


def _rect():
    """80 x 50 mm, d = 0.2 mm, eps_r 4.3, tan_d 0.02: a 3 x 3 pin part (5 VDD port columns) and three decaps."""
    parts = [_load("U1", 30, 22), _decap("C1", 52, 30), _decap("C2", 9, 8), _decap("C3", 70, 41)]
    return _system(plane_pair_board(a=80 * MM, b=50 * MM, d=0.2e-3, parts=parts), ["U1", "C1", "C2", "C3"])


def _l_shape():
    """80 x 60 mm less the 35 x 30 mm corner, d = 0.15 mm, the same kind of ports."""
    outline = [(0, 0), (80 * MM, 0), (80 * MM, 30 * MM), (45 * MM, 30 * MM), (45 * MM, 60 * MM), (0, 60 * MM)]
    parts = [_load("U1", 14, 44), _decap("C1", 70, 12), _decap("C2", 20, 10), _decap("C3", 8, 55)]
    board = plane_pair_board(a=80 * MM, b=60 * MM, d=0.15e-3, outline=outline, parts=parts)
    return _system(board, ["U1", "C1", "C2", "C3"])


def _two_cavities():
    """GND In1 / VDD In2 / GND In3, 80 x 50 mm, d = 0.2 mm: four decaps (a VDD port node in In1/In2 each, the GND via
    a stitch In1 -> In3) and four more GND stitches."""
    parts = [_decap("C1", 30, 22), _decap("C2", 55, 10), _decap("C3", 12.3, 41.7), _decap("C4", 70, 38)]
    stitch = [(10.3 * MM, 12.1 * MM), (40.7 * MM, 25.2 * MM), (31 * MM, 36.6 * MM), (66 * MM, 5 * MM)]
    board = six_layer_gnd_vdd_gnd(a=80 * MM, b=50 * MM, d=0.2e-3, stitch=stitch, parts=parts)
    return _system(board, ["C1", "C2", "C3", "C4"])


def _self(z, f):
    return z[0, 0]


def _terminated(s):
    """attach: Z_in at port column 0 with R_TERM + j w L_TERM at every column of the other ports (Z_in = Z_11 -
    Z_1e (Z_ee + Z_term)^-1 Z_e1); the input port's other columns are left open."""
    e = np.flatnonzero(s.port_of[s.port_of >= 0] != s.port_of[0])

    def attach(z, f):
        z_term = (R_TERM + 1j * 2 * math.pi * f * L_TERM) * np.eye(len(e))
        return z[0, 0] - z[0, e] @ np.linalg.solve(z[np.ix_(e, e)] + z_term, z[e, 0])

    return attach


def _resonances(s, dl, f_top, eps_scale=1.0, count=3):
    """The `count` lowest peaks of |Z_00| of the direct solve below f_top: a 96-point scan of [0.05, 1] f_top, each
    peak refined by bounded Brent between its scan neighbours to 1e-4 relative."""
    def mag(f):
        return abs(z_vias_direct(s, f, eps_scale, dl=dl)[0, 0])

    fs = np.linspace(0.05, 1.0, 96) * f_top
    z = np.array([mag(f) for f in fs])
    peaks = [i for i in range(1, len(fs) - 1) if z[i] > z[i - 1] and z[i] > z[i + 1]][:count]
    assert len(peaks) == count, f"only {len(peaks)} resonances below {f_top:.3g} Hz"
    out = []
    for i in peaks:
        res = minimize_scalar(lambda f: -mag(f), bounds=(fs[i - 1], fs[i + 1]), method="bounded",
                              options={"xatol": 1e-4 * fs[i]})
        out.append(res.x)
    return np.array(out)


def _check_frequencies(s, dl, f_top, eps_scale=1.0):
    """12 check frequencies: 9 log-spaced from 1 MHz to f_top and the three lowest resonances (direct solve)."""
    res = _resonances(s, dl, f_top, eps_scale)
    return np.sort(np.r_[np.logspace(6, math.log10(f_top), 9), res]), res


@pytest.fixture(scope="module")
def rect():
    s = _rect()
    model = build_modal(s, F_TOP)
    f_check, res = _check_frequencies(s, model.dl, F_TOP)
    return s, model, f_check, res


def _assert_guard(s, model, f_check, eps_scales=(0.95, 1.0, 1.05)):
    assert model.ok and not model.notes
    assert len(f_check) == 12 and f_check.min() == pytest.approx(1e6) and f_check.max() <= F_TOP * (1 + 1e-12)
    err_self = guard(model, s, f_check, _self, eps_scales)
    err_term = guard(model, s, f_check, _terminated(s), eps_scales)
    assert err_self < GUARD_TOL and err_term < GUARD_TOL, (err_self, err_term)


def test_modal_matches_direct_rect(rect):
    """Rectangle: guard() < 0.5 % at 12 check frequencies including 3 resonances, eps_scale 0.95, 1, 1.05, both
    attachments; and at 100 kHz and 300 kHz, where the plates' resistance is most of the static part."""
    s, model, f_check, res = rect
    assert (res > 0.85e9).all() and len(model.k2) > 10
    # one cavity: the resistive static responses are the lossless ones times r_c, so the basis drops them
    assert model.red_k.shape[1] == len(model.k2) + len(model.static_l) and model.red_m.shape == (0, 0)
    _assert_guard(s, model, f_check)
    assert guard(model, s, np.array([1e5, 3e5]), _terminated(s)) < GUARD_TOL


def test_modal_matches_direct_l_shape():
    s = _l_shape()
    model = build_modal(s, F_TOP)
    f_check, _ = _check_frequencies(s, model.dl, F_TOP)
    _assert_guard(s, model, f_check)


def test_modal_matches_direct_two_cavities():
    """Two cavities sharing the VDD plate, tied by 8 stitch runs (the decaps' GND vias and four more): one constant
    mode over both; the runs' near-field terms and via segments in the modes and the static part; at 100 kHz and
    300 kHz too."""
    s = _two_cavities()
    assert len(s.cavities) == 2 and len(s.run_l) == 8
    model = build_modal(s, F_TOP)
    assert len(model.c_total) == 1 and (model.set_of_port == 0).all()
    f_check, _ = _check_frequencies(s, model.dl, F_TOP)
    _assert_guard(s, model, f_check)
    assert guard(model, s, np.array([1e5, 3e5]), _terminated(s)) < GUARD_TOL
    vp = len(model.static_l)
    np.testing.assert_allclose(model.loss_w.sum(axis=1), 1.0, rtol=0, atol=1e-8)
    assert (np.diff(model.k2) >= 0).all() and model.k2[0] > 0
    z = model.z_vias(np.array([1e6, 1e9]))
    assert z.shape == (2, vp, vp) and np.abs(z - z.transpose(0, 2, 1)).max() <= 1e-12 * np.abs(z).max()


# two stitched cavities of different materials (ruling R8.6): decaps (ref, x mm, y mm) and GND stitches (x mm, y mm)
MIXED = {
    "two_cavities": ([("C1", 30, 22), ("C2", 55, 10), ("C3", 12.3, 41.7), ("C4", 70, 38)],
                     [(10.3, 12.1), (40.7, 25.2), (31, 36.6), (66, 5)]),
    "scattered": ([("C1", 12, 6.5), ("C2", 54.1, 23.3), ("C3", 67.8, 38.4), ("C4", 32, 43.9)],
                  [(46.4, 35.6), (33.5, 12.8), (17, 12.2), (47.3, 9.5)]),
}


def _mixed(decaps, stitch, a=80, b=50):
    """_two_cavities' stack, a x b mm, with the cavities of different materials: In1/In2 0.1 mm of eps_r 4.3,
    tan_d 0.02 over In2/In3 0.3 mm of eps_r 3.8, tan_d 0.008 (a thin prepreg over a thick core)."""
    board = six_layer_gnd_vdd_gnd(a=a * MM, b=b * MM, d=0.1e-3, stitch=[(x * MM, y * MM) for x, y in stitch],
                                  parts=[_decap(*p) for p in decaps])
    diels = list(board.stackup.dielectrics)
    diels[2] = Dielectric(0.3e-3, 3.8, 0.008)
    s = _system(dataclasses.replace(board, stackup=Stackup(board.stackup.copper, diels)), [p[0] for p in decaps])
    assert [(c.d, c.eps_r, c.tan_d) for c in s.cavities] == [pytest.approx((0.1e-3, 4.3, 0.02)),
                                                              pytest.approx((0.3e-3, 3.8, 0.008))]
    assert len(s.run_l) == len(decaps) + len(stitch)
    return s


@pytest.mark.parametrize("layout", sorted(MIXED))
def test_modal_matches_direct_mixed_cavities(layout):
    """Stitched cavities of different d, eps_r and tan_d (R8.6): the plates' resistance moves the current split
    between the cavities at low frequency, and the cavities' hybrid modes have losses that are not diagonal in the
    lossless modes; the Galerkin model carries both. A first-order loss model missed here: "two_cavities" (the
    layout of _two_cavities) by 1.2e-2 over the check frequencies and 1.5e-2 at 100 kHz, "scattered" by 6.4e-2 and
    2.8e-2. guard() < 0.5 % as for the other cases, and at 100 kHz and 300 kHz."""
    s = _mixed(*MIXED[layout])
    model = build_modal(s, F_TOP)
    vp = len(model.static_l)
    assert model.red_k.shape[1] == len(model.k2) + 2 * vp and model.red_m.shape == (8, 8)  # every run
    f_check, _ = _check_frequencies(s, model.dl, F_TOP)
    _assert_guard(s, model, f_check)
    assert guard(model, s, np.array([1e5, 3e5]), _terminated(s)) < GUARD_TOL


def test_more_runs_than_field_basis():
    """A fence of 14 x 11 GND stitches between the mixed cavities of a 64 x 48 mm board: more runs (158) than the
    field basis has vectors, so the runs' basis is the span of the run currents of the field basis, the ports' near
    field and the resistive responses, M-orthonormalised (module docstring), not every run. guard() < 0.5 % as for
    the other cases, and at 100 kHz and 300 kHz."""
    stitch = [(2 + 60 * (i + 0.5) / 14, 2 + 44 * (j + 0.5) / 11) for i in range(14) for j in range(11)]
    s = _mixed([("C1", 24.3, 19.1), ("C2", 51.2, 8.7), ("C3", 8.1, 40.4), ("C4", 43.6, 36.2)], stitch, a=64, b=48)
    model = build_modal(s, F_TOP)
    k, vp = model.red_k.shape[1], len(model.static_l)
    assert k == len(model.k2) + 2 * vp < len(s.run_l) and model.red_m.shape == (k + 2 * vp,) * 2
    f_check, _ = _check_frequencies(s, model.dl, F_TOP)
    _assert_guard(s, model, f_check)
    assert guard(model, s, np.array([1e5, 3e5]), _terminated(s)) < GUARD_TOL


def test_eps_scale_matches_direct(rect):
    """eps_scale 0.95 and 1.05 (the εr corners) at the resonances of the scaled direct solve (refined near
    f_res / sqrt(eps_scale)) and the log-spaced points: guard() < 0.5 % with both attachments."""
    s, model, _, res = rect
    for es in (0.95, 1.05):
        f_check, res_es = _check_frequencies(s, model.dl, F_TOP, es)
        np.testing.assert_allclose(res_es, res / math.sqrt(es), rtol=0.01)
        assert guard(model, s, f_check, _self, (es,)) < GUARD_TOL
        assert guard(model, s, f_check, _terminated(s), (es,)) < GUARD_TOL


def test_constant_mode_is_plane_capacitance():
    """c_total is the plane capacitance eps0 eps_r A / d of each constant-mode set (k_geom components joined by
    stitch runs) to 1e-12: one plane; two stitched cavities (one set: both capacitances); a GND split into two islands
    (two sets, each port in its own). At 100 Hz the constant modes are all of Z: Z_pq = 1 / (j w C_set (1 - j tan_d))
    for p, q in one set, 0 across sets."""
    plane = _system(plane_pair_board(a=50 * MM, b=40 * MM, d=0.2e-3, parts=[_decap("C1", 20, 20)]), ["C1"])
    stitched = _system(six_layer_gnd_vdd_gnd(a=50 * MM, b=40 * MM, d=0.2e-3, stitch=[(10.3 * MM, 12.1 * MM)],
                                             parts=[_decap("C1", 20, 20)]), ["C1"])
    split = _system(split_gnd_board(parts=[_decap("C1", 7, 20), _decap("C2", 43, 20), _decap("C3", 8, 30)]),
                    ["C1", "C2", "C3"])
    c_plate = EPS0 * 4.3 * 50 * MM * 40 * MM / 0.2e-3
    for s, c_sets in ((plane, [c_plate]), (stitched, [2 * c_plate]), (split, [0.3 * c_plate, 0.3 * c_plate])):
        model = build_modal(s, 1e9)
        np.testing.assert_allclose(model.c_total, c_sets, rtol=1e-12, atol=0)
        sets = model.set_of_port
        if s is split:  # C1 and C3 over the left island, C2 over the right one
            assert sets[0] == sets[2] != sets[1]
        else:
            assert (sets == 0).all()
        f = 100.0
        z = model.z_vias(np.array([f]))[0]
        same = np.equal.outer(model.set_of_port, model.set_of_port)
        want = np.where(same, 1 / (1j * 2 * math.pi * f * model.c_total[model.set_of_port][:, None] * (1 - 0.02j)), 0)
        np.testing.assert_allclose(z, want, rtol=0, atol=1e-9 * abs(want).max())


def test_zero_capacitance_cut_cells():
    """R8.4: a plane 50.01 mm tall on a 1 mm lattice anchored at its bottom edge has a top row of cells with copper
    on their side faces (a 10 um sliver) but none under the coverage scanlines: unknowns with c_geom = 0 exactly. The
    modes (no C^-1/2, no Cholesky of C) and the static part stay exact: guard() < 0.5 % at its resonances."""
    parts = [_load("U1", 30, 22), _decap("C1", 52, 49.5), _decap("C2", 9, 8), _decap("C3", 70, 41)]
    s = _system(plane_pair_board(a=80 * MM, b=50.01 * MM, d=0.2e-3, parts=parts), ["U1", "C1", "C2", "C3"])
    assert (s.c_geom == 0).sum() >= 50
    model = build_modal(s, F_TOP)
    assert np.isfinite(model.k2).all() and np.isfinite(model.phi).all() and model.k2[0] > 0
    f_check, _ = _check_frequencies(s, model.dl, F_TOP)
    _assert_guard(s, model, f_check, (1.0,))


def test_port_column_on_a_one_cell_piece_of_plate():
    """Task 9 (Kria PS_3V3's 1.5 mm mesh: C46's GND entry on a 0.07 mm^2 sliver of GND plate). A piece of plate
    0.3 mm square inside one cell of the 1 mm lattice is a part of one unknown, its own constant-mode set; C0's GND via
    on it puts all of that column's charge on its constant mode (B_p^T Φ0), and the static responses to the rest are
    rounding (b_perp is b less itself), which the solves' shifts magnify into the constant mode itself. The basis Q
    stays C-orthogonal to Φ0 (sum over c of Φ0^T C_c Q under 1e-6 of 1 / w_top, the constant mode's own once it was a
    direction of Q) and the model is z_vias_direct's at every frequency (it once read 1e34 times too high at some)."""
    sq = 0.3 * MM
    cav = _square(0, "In1.Cu", "In2.Cu", "In2.Cu", "In1.Cu")
    poly = MultiPolygon([box(0, 0, 10 * MM, 10 * MM), box(12.1 * MM, 7.5 * MM, 12.1 * MM + sq, 7.5 * MM + sq)])
    cav = dataclasses.replace(cav, poly=poly, area=poly.area)
    vias = [ViaNode("A", "VDD", 0, (3.3 * MM, 4.1 * MM), 0.15 * MM, 1),
            ViaNode("B", "GND", 0, (12.25 * MM, 7.65 * MM), 0.15 * MM, -1),
            ViaNode("C", "VDD", 0, (6.2 * MM, 6.7 * MM), 0.15 * MM, 1),
            ViaNode("D", "GND", 0, (7.1 * MM, 6.7 * MM), 0.15 * MM, -1)]
    ports = [Port(name, "decap", name, a.xy, "F.Cu", (a, b), (0.0, 0.0), ())
             for name, a, b in (("C0", vias[0], vias[1]), ("C1", vias[2], vias[3]))]
    s = build_system([cav], ports, [], 1 * MM)
    one, col = np.flatnonzero(np.diff(s.part_offsets) == 1), s.b.tocsc()[:, 1]
    assert len(one) == 1 and col.nnz == 1 and s.part_of[col.indices[0]] == one[0]  # B's own cell: the piece
    model = build_modal(s, F_TOP)
    assert model.ok and model.const_g.shape[1] == 2
    assert np.abs(model.red_c0.sum(axis=0)).max() < 1e-6 / (2 * math.pi * F_TOP)  # a C-cosine to Φ0 under 1e-6
    f = np.geomspace(1e5, 1e9, 41)
    want = np.array([z_vias_direct(s, float(x), 1.0, dl=model.dl) for x in f])
    got = model.z_vias(f)
    for i in range(len(f)):
        assert np.abs(got[i] - want[i]).max() <= 1e-6 * np.abs(want[i]).max(), f[i]


def test_dense_spectrum_equals_eigsh(monkeypatch):
    """A small system takes its whole spectrum densely; forced through eigsh it gives the same modes (the ones up to
    the cut) and the same Z."""
    s = _system(plane_pair_board(a=20 * MM, b=15 * MM, d=0.2e-3, parts=[_decap("C1", 5, 5), _decap("C2", 14, 11)]),
                ["C1", "C2"])
    dense = build_modal(s, 5e9)
    monkeypatch.setattr(modal, "DENSE_MAX", 0)
    arpack = build_modal(s, 5e9)
    assert len(dense.k2) == len(arpack.k2) > 5
    np.testing.assert_allclose(arpack.k2, dense.k2, rtol=1e-9)
    f = np.array([1e6, 3e9, 5e9])
    np.testing.assert_allclose(arpack.z_vias(f), dense.z_vias(f), rtol=1e-7, atol=0)


def test_mesh_too_coarse_for_f_top_noted(monkeypatch):
    """Where half the mesh's spectrum lies below the cut (h far too coarse for f_top), eigsh stops there with a
    CAUTION note naming the frequencies; the guard judges the result."""
    s = _system(plane_pair_board(a=20 * MM, b=15 * MM, d=0.2e-3, parts=[_decap("C1", 5, 5)]), ["C1"])
    monkeypatch.setattr(modal, "DENSE_MAX", 0)
    model = build_modal(s, 60e9)
    assert any("resolves modes only up to" in n and n.severity == CAUTION for n in model.notes)
    assert model.ok


def test_missed_modes_noted(monkeypatch):
    """Where the eigen-solve finds fewer modes below the cut than the inertia count (here the count is raised by 5
    by hand), the rounds stop after LOCK_ROUNDS with a CAUTION note naming both numbers."""
    s = _system(plane_pair_board(a=20 * MM, b=15 * MM, d=0.2e-3, parts=[_decap("C1", 5, 5)]), ["C1"])
    monkeypatch.setattr(modal, "DENSE_MAX", 0)
    count = modal._count_below
    monkeypatch.setattr(modal, "_count_below", lambda *a: count(*a) + 5)
    model = build_modal(s, 5e9)
    n = len(model.k2)
    assert n > 5 and any(f"found {n} of the {n + 5} modes" in x and x.severity == CAUTION for x in model.notes)


def test_deterministic():
    """The same system gives the same model, bit for bit (eigsh's start vector is fixed)."""
    a, b = build_modal(_two_cavities(), F_TOP), build_modal(_two_cavities(), F_TOP)
    for name in ("static_l", "k2", "phi", "loss_w", "const_g", "red_k", "red_c", "red_c0", "red_b", "red_u", "red_m",
                 "red_mc", "red_bj", "lam_pp"):
        assert np.array_equal(getattr(a, name), getattr(b, name)), name


# --- passivity (R8.3, M6.1) -------------------------------------------------------------------------------------------

T_CU = 35e-6


def _square(index, upper, lower, rail, ref):
    sq = MultiPolygon([box(0, 0, 20 * MM, 20 * MM)])
    return Cavity(index, upper, lower, rail, ref, 0.1 * MM, 4.3, 0.02, T_CU, T_CU, sq, sq.area, ())


def _grid(pitch, n=4):  # n x n points at `pitch` near the plane's centre (off the lattice)
    return [(10.13 * MM + i * pitch, 9.87 * MM + j * pitch) for i in range(n) for j in range(n)]


def _dense_system(pitch_mm):  # a 4 x 4 field of port vias (r = 0.2 mm) at pitch_mm on one square cavity
    r = 0.2 * MM
    ports = []
    for k, xy in enumerate(_grid(pitch_mm * MM)):
        node = ViaNode(f"V{k}", "VDD", 0, xy, r, 1)
        ports.append(Port(f"P{k}", "decap", f"P{k}", xy, "F.Cu", (node,), (0.0,), ()))
    return build_system([_square(0, "In1.Cu", "In2.Cu", "In2.Cu", "In1.Cu")], ports, [], 1 * MM)


@pytest.mark.parametrize("pitch_mm", [0.5, 1.5])
def test_dense_port_field_not_passive_noted(pitch_mm):
    """A 4 x 4 field of port vias, r = 0.2 mm: at 0.5 mm pitch (s/r 2.5) the proximity terms make the static via-loop
    inductance indefinite on the port currents that charge no constant mode (M6.1): a CAUTION note naming the vias,
    ok False; at 1.5 mm it is passive."""
    model = build_modal(_dense_system(pitch_mm), 1e9)
    if pitch_mm < 1:
        assert not model.ok
        note = [n for n in model.notes if "static via-loop inductance is not passive" in n]
        assert len(note) == 1 and note[0].severity == CAUTION and "V5" in note[0]
    else:
        assert model.ok and not model.notes


@pytest.mark.parametrize("pitch_mm", [0.5, 1.5])
def test_dense_modes_fall_back_to_divide_and_conquer(pitch_mm, monkeypatch):
    """The dense path's eigh(..., subset_by_index) (LAPACK dsyevr) can fail with "Internal Error." on some builds
    (scipy 1.17.1 on Windows): the modes are then taken from the full divide-and-conquer eigh (driver "evd"), the
    largest n_op eigenpairs, in the same ascending order: the same ok, notes and z_vias."""
    s = _dense_system(pitch_mm)
    f = np.logspace(6, 9, 7)
    want = build_modal(s, 1e9)
    real, subset_calls = modal.eigh, []

    def failing(a, *args, **kw):
        if "subset_by_index" in kw:
            subset_calls.append(kw["subset_by_index"])
            raise np.linalg.LinAlgError("Internal Error.")
        return real(a, *args, **kw)

    monkeypatch.setattr(modal, "eigh", failing)
    got = build_modal(s, 1e9)
    assert subset_calls and got.ok == want.ok and [str(n) for n in got.notes] == [str(n) for n in want.notes]
    assert np.allclose(got.z_vias(f), want.z_vias(f), rtol=1e-9, atol=0)


def test_stitch_runs_not_positive_definite_noted():
    """GND In1 / VDD In2 / GND In3 with a 4 x 4 field of GND stitches at 0.5 mm pitch, r = 0.2 mm, and a near-zero
    via segment: the runs' inductance diag(run_l) + Λ_rr is indefinite: a CAUTION note, ok False."""
    r = 0.2 * MM
    cavs = [_square(0, "In1.Cu", "In2.Cu", "In2.Cu", "In1.Cu"), _square(1, "In2.Cu", "In3.Cu", "In2.Cu", "In3.Cu")]
    stitches = [Stitch(f"S{k}", (ViaNode(f"S{k}", "GND", 0, xy, r, 1), ViaNode(f"S{k}", "GND", 1, xy, r, -1)),
                       (1e-13,)) for k, xy in enumerate(_grid(0.5 * MM))]
    a = ViaNode("PA", "VDD", 0, (4 * MM, 4 * MM), 0.15 * MM, 1)
    model = build_modal(build_system(cavs, [Port("A", "decap", "A", a.xy, "F.Cu", (a,), (0.0,), ())], stitches,
                                     1 * MM), 1e9)
    assert not model.ok
    assert any("stitch runs' inductance" in n and n.severity == CAUTION for n in model.notes)


def test_given_near_field_is_the_same_model(rect):  # C12.2: near_correction once per system, passed in
    s, model, _, _ = rect
    dl, notes = near_correction(s)
    given = build_modal(s, F_TOP, dl=dl)
    f = np.logspace(5, math.log10(F_TOP), 9)
    assert np.allclose(given.z_vias(f), model.z_vias(f), rtol=1e-12, atol=0)
    assert given.notes == [] and model.notes == list(notes)  # the caller keeps near_correction's notes
    with pytest.raises(ValueError, match="ΔL is"):
        build_modal(s, F_TOP, dl=dl[:-1, :-1])


def test_resistive_static_failure_noted(rect, monkeypatch):  # M8.4: SuperLU's singular factor -> CAUTION, ok False
    s = rect[0]

    def singular(*a, **k):
        raise RuntimeError("Factor is exactly singular")

    monkeypatch.setattr(modal, "_resistive_static", singular)
    model = build_modal(s, F_TOP)
    assert not model.ok
    note = next(n for n in model.notes if "resistive static solve failed" in n)
    assert note.severity == CAUTION and "Factor is exactly singular" in note
    z = model.z_vias(np.logspace(5, 9, 5))
    assert np.isfinite(z).all()
