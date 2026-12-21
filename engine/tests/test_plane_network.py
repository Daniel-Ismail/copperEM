"""Pad-port network of the plane model (spec §4.3, §4.4, §5.5; rulings R9.1-R9.3): Z_board lifted from the via-level Z
through each port's branch network, the elements attached as circuits, terminations, decap effectiveness.

The board: plane_pair_board 80 x 50 mm, d = 0.2 mm (F.Cu | GND In1 | cavity | VDD In2 | B.Cu): a 3 x 3 pin load U1
(5 VDD vias: 5 branches), four 0402 decaps (one VDD via each), C1 next to U1 and C2..C4 further out, and a 2 + 2 pin
VRM U5 (2 branches). The via-level Z is direct.z_vias_direct (the arbiter) at F_CHECK. Units: m; MM converts."""

from __future__ import annotations

import dataclasses
import math
from functools import cache

import numpy as np
import pytest
from cases import plane_pair_board

from emsolver.notes import CAUTION, UNVALIDATED
from emsolver.pdn.decap_detect import ESL_BY_PKG, MOUNTING_L
from emsolver.pdn.elements import Decap, Vrm, z_decap, z_vrm
from emsolver.pdn.plane.branch import Branches, port_branches
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.direct import z_vias_direct
from emsolver.pdn.plane.mesh import build_system
from emsolver.pdn.plane.nearfield import near_correction
from emsolver.pdn.plane.network import (
    effectiveness,
    element_notes,
    port_columns,
    z_board,
    z_elements,
    z_in,
    z_terminated,
)
from emsolver.pdn.plane.ports import Port, find_ports
from emsolver.project import RailSpec

MM = 1e-3
F_CHECK = np.array([1e5, 1e6, 3e6, 1e7, 1e8, 1e9])
DECAPS = ["C1", "C2", "C3", "C4"]
LOAD = 4  # U1's index in the ports (decaps first, then the load, then the VRM: ports._roles)


def _decap(ref, x, y):  # 0402-like on F.Cu: VDD pad left, GND pad right, 1 mm apart, a via in each pad
    return {"ref": ref, "kind": "decap", "at": (x * MM, y * MM), "pkg": "Capacitor_SMD:C_0402_1005Metric",
            "value": "100n", "pins": [(-0.5 * MM, 0.0, "VDD", True), (0.5 * MM, 0.0, "GND", True)]}


def _load(ref, x, y):  # 3 x 3 pins at 1 mm pitch, VDD/GND checkerboard (5 VDD vias), a via in each pad
    pins = [((i - 1) * MM, (j - 1) * MM, "VDD" if (i + j) % 2 == 0 else "GND", True)
            for i in range(3) for j in range(3)]
    return {"ref": ref, "kind": "load", "at": (x * MM, y * MM), "pkg": "BGA", "pins": pins}


def _vrm(ref, x, y):  # two VDD pins left, two GND pins right, a via in each pad
    pins = [(-MM, -0.5 * MM, "VDD", True), (-MM, 0.5 * MM, "VDD", True), (MM, -0.5 * MM, "GND", True),
            (MM, 0.5 * MM, "GND", True)]
    return {"ref": ref, "kind": "vrm", "at": (x * MM, y * MM), "pkg": "QFN", "pins": pins}


@cache
def _board():
    """(ports, branches, system, via-level Z at F_CHECK) of the test board (module docstring)."""
    parts = [_load("U1", 30, 22), _decap("C1", 34, 22), _decap("C2", 52, 30), _decap("C3", 9, 8),
             _decap("C4", 70, 41), _vrm("U5", 72, 9)]
    board = plane_pair_board(a=80 * MM, b=50 * MM, d=0.2e-3, parts=parts)
    cavs, _ = find_cavities(board, "VDD", "GND", fringing=False)  # the copper as drawn: the lift's algebra to 1e-9
    ports, stitches, _ = find_ports(board, RailSpec("VDD", 1.0, "U5", [("U1", 1.0)], port_ref="U1"), cavs, DECAPS)
    assert [(p.name, p.kind, len(p.nodes)) for p in ports] == [
        *((c, "decap", 1) for c in DECAPS), ("U1", "load", 5), ("U5", "vrm", 2)]
    branches = [port_branches(board, p, "VDD", "GND", cavs) for p in ports]
    assert all(b is not None and not b.fallback for b in branches)
    s = build_system(cavs, ports, stitches, 1 * MM)
    dl, _ = near_correction(s)
    zv = np.stack([z_vias_direct(s, f, dl=dl) for f in F_CHECK])
    return ports, branches, s, zv


def _branch_matrices(ports, branches, cols):
    """(columns, L, T) over every branch of the (computed) branch networks: each branch's via column by (key,
    cavity), the block-diagonal loop inductance with plate_l on the diagonal, the 0/1 branch-to-port incidence."""
    col, lb, tie = [], [], []
    for p, (port, b) in enumerate(zip(ports, branches)):
        col += [cols[(n.key, n.cavity)] for n in port.nodes]
        lb.append(b.l + np.diag(port.plate_l))
        tie += [p] * len(port.nodes)
    n = len(col)
    lmat = np.zeros((n, n))
    at = 0
    for blk in lb:
        lmat[at:at + len(blk), at:at + len(blk)] = blk
        at += len(blk)
    t = np.zeros((n, len(ports)))
    t[np.arange(n), tie] = 1.0
    return col, lmat, t


def _lift(ports, branches, cols, zv):
    """Z_board by the textbook formula (T^T W^-1 T)^-1 with explicit inverses, W = Z_v + j w L over the branches:
    the independent path to z_board's."""
    col, lmat, t = _branch_matrices(ports, branches, cols)
    out = []
    for f, z in zip(F_CHECK, zv):
        w = z[np.ix_(col, col)] + 2j * math.pi * f * lmat
        out.append(np.linalg.inv(t.T @ np.linalg.inv(w) @ t))
    return np.array(out)


def _elements():
    """Element models of the test board: 100 nF (C1, C2), 1 uF (C3, C4) with split ESL, VRM 1 mOhm + 1 nH."""
    small = Decap("C1 group 100n 0402", 2, 100e-9, 0.02, 0.5e-9, 0.9, "datasheet", True, ("C1", "C2"),
                  esl_body=0.4e-9, mounts=(0.6e-9, 0.6e-9))
    big = Decap("C3 group 1u 0603", 2, 1e-6, 0.01, 0.8e-9, 1.0, "datasheet", True, ("C3", "C4"),
                esl_body=0.6e-9, mounts=(0.7e-9, 0.7e-9))
    return [small, big], Vrm(1e-3, 1e-9, "default")


def _fake_port(ref, kind, x=0.0, y=0.0):
    return Port(ref, kind, ref, (x, y), "F.Cu", (), (), ())


# ---- Z_board ---------------------------------------------------------------------------------------------------------

def test_z_board_reciprocal():  # zb == zb^T within 1e-12 relative at every frequency, from 100 kHz to 1 GHz
    ports, branches, s, zv = _board()
    zb, kept, notes = z_board(zv, F_CHECK, ports, branches, port_columns(s))
    assert zb.shape == (len(F_CHECK), len(ports), len(ports)) and kept == list(range(len(ports))) and notes == []
    for z in zb:
        assert np.abs(z - z.T).max() <= 1e-12 * np.abs(z).max()


def test_z_board_is_the_branch_lift():  # the textbook (T^T W^-1 T)^-1 with explicit inverses
    ports, branches, s, zv = _board()
    cols = port_columns(s)
    zb, _, _ = z_board(zv, F_CHECK, ports, branches, cols)
    ref = _lift(ports, branches, cols, zv)
    for k in range(len(F_CHECK)):  # the loop part too: Z_board less its (nearly rank-1) plane-capacitance part
        d = zb[k] - zb[k, LOAD, LOAD]
        # 1e-9, or what Z_board's conditioning allows (10 cond eps: at 100 kHz cond is 3.7e7, so 4e-8; one CI runner's
        # BLAS gave 1.3e-9 there, this machine's 3.8e-10)
        tol = max(1e-9, 10 * np.linalg.cond(zb[k]) * np.finfo(float).eps)
        assert np.abs(zb[k] - ref[k]).max() <= tol * np.abs(zb[k]).max()
        assert np.abs(d - (ref[k] - ref[k, LOAD, LOAD])).max() <= 1e-7 * np.abs(d).max()


def test_z_board_one_branch_port_closed_form():  # C1: one branch: Z_11 = z_v + j w (l + plate_l)
    ports, branches, s, zv = _board()
    cols = port_columns(s)
    zb, kept, _ = z_board(zv, F_CHECK, ports[:1], branches[:1], cols)
    c = cols[(ports[0].nodes[0].key, ports[0].nodes[0].cavity)]
    expect = zv[:, c, c] + 2j * math.pi * F_CHECK * (branches[0].l[0, 0] + ports[0].plate_l[0])
    assert kept == [0]
    np.testing.assert_allclose(zb[:, 0, 0], expect, rtol=1e-12)


def test_z_board_maps_rows_by_key_not_position():  # R9.1: permuted columns and node order give the same Z_board
    ports, branches, s, zv = _board()
    cols = port_columns(s)
    perm = np.arange(zv.shape[1])[::-1]  # column j of the permuted via-level Z is column perm[j] of zv
    cols_p = {key: int(np.flatnonzero(perm == c)[0]) for key, c in cols.items()}
    zv_p = zv[:, perm][:, :, perm]
    u1, b1 = ports[LOAD], branches[LOAD]
    order = [2, 0, 4, 1, 3]  # U1's nodes (and its branch matrix's rows) in another order
    u1_p = dataclasses.replace(u1, nodes=tuple(u1.nodes[i] for i in order),
                               plate_l=tuple(u1.plate_l[i] for i in order))
    b1_p = dataclasses.replace(b1, l=b1.l[np.ix_(order, order)])
    ports_p = [*ports[:LOAD], u1_p, *ports[LOAD + 1:]]
    branches_p = [*branches[:LOAD], b1_p, *branches[LOAD + 1:]]
    zb, _, _ = z_board(zv, F_CHECK, ports, branches, cols)
    zb_p, _, _ = z_board(zv_p, F_CHECK, ports_p, branches_p, cols_p)
    np.testing.assert_allclose(zb_p, zb, rtol=1e-11, atol=1e-11 * np.abs(zb).max())


def test_port_columns_ports_only_first_per_node():  # stitch columns are not port columns; a shared node, one column
    ports, _, s, _ = _board()
    cols = port_columns(s)
    assert len(cols) == sum(len(p.nodes) for p in ports) == int((s.port_of >= 0).sum())
    shared = dataclasses.replace(s, vias=[*s.vias, s.vias[0]], port_of=np.r_[s.port_of, 1])
    assert port_columns(shared) == cols  # a second port column on C1's node: C1's column stays the node's


def test_shared_via_shares_its_column():  # R3.3: two ports listing one node drive one column
    ports, branches, s, zv = _board()
    cols = port_columns(s)
    c1 = ports[0]
    twin = dataclasses.replace(c1, name="C9", ref="C9")
    zb, kept, _ = z_board(zv, F_CHECK, [c1, twin], [branches[0], dataclasses.replace(branches[0], port="C9")], cols)
    assert kept == [0, 1]
    c = cols[(c1.nodes[0].key, c1.nodes[0].cavity)]
    w = 2j * math.pi * F_CHECK * (branches[0].l[0, 0] + c1.plate_l[0])
    np.testing.assert_allclose(zb[:, 0, 1], zv[:, c, c], rtol=1e-12)  # transfer: the shared node's own Z
    np.testing.assert_allclose(zb[:, 1, 1], zv[:, c, c] + w, rtol=1e-12)


def test_missing_column_opens_that_branch():  # R9.1: a node with no column: its row and column of l removed, noted
    ports, branches, s, zv = _board()
    cols = port_columns(s)
    u1, b1 = ports[LOAD], branches[LOAD]
    gone = (u1.nodes[2].key, u1.nodes[2].cavity)
    part = {k: v for k, v in cols.items() if k != gone}
    zb, kept, notes = z_board(zv, F_CHECK, [u1], [b1], part)
    keep = [0, 1, 3, 4]
    lk = b1.l[np.ix_(keep, keep)] + np.diag([u1.plate_l[i] for i in keep])
    ck = [cols[(u1.nodes[i].key, u1.nodes[i].cavity)] for i in keep]
    one = np.ones(4)
    for k, f in enumerate(F_CHECK):
        w = zv[k][np.ix_(ck, ck)] + 2j * math.pi * f * lk
        assert zb[k, 0, 0] == pytest.approx(1 / (one @ np.linalg.solve(w, one)), rel=1e-10)
    assert kept == [0] and len(notes) == 1 and u1.nodes[2].key in notes[0] and "U1" in notes[0]
    assert notes[0].severity == UNVALIDATED  # a load's network changed


def test_ports_left_out_with_a_note():  # R9.1, R3.4, R4.7: Branches None, no node, or no node with a column
    ports, branches, s, zv = _board()
    cols = port_columns(s)
    flat = Branches("C3", np.array([[MOUNTING_L]]), True, True, "C3: flat")
    no_node = dataclasses.replace(ports[2], nodes=(), plate_l=())
    c4_cols = {k: v for k, v in cols.items() if k[0] != ports[3].nodes[0].key}
    zb, kept, notes = z_board(zv, F_CHECK, [ports[0], ports[1], no_node, ports[3], ports[LOAD]],
                              [branches[0], None, flat, branches[3], branches[LOAD]], c4_cols)
    assert kept == [0, 4] and zb.shape == (len(F_CHECK), 2, 2)
    text = " | ".join(notes)
    assert all(ref in text for ref in ("C2", "C3", "C4")) and "U1" not in text and "C1" not in text
    assert all(n.severity == CAUTION for n in notes)  # decaps left out: conservative
    full, _, _ = z_board(zv, F_CHECK, [ports[0], ports[LOAD]], [branches[0], branches[LOAD]], cols)
    np.testing.assert_array_equal(zb, full)


def test_tied_fallback_joins_its_nodes():  # R9.2: one flat branch to the join, each node's plate_l in its own leg
    ports, _, s, zv = _board()
    cols = port_columns(s)
    u1 = ports[LOAD]
    flat = Branches("U1", np.array([[MOUNTING_L]]), True, True, "U1: flat")
    zb, kept, notes = z_board(zv, F_CHECK, [u1], [flat], cols)
    ck = [cols[(n.key, n.cavity)] for n in u1.nodes]
    one = np.ones(len(ck))
    for k, f in enumerate(F_CHECK):
        jw = 2j * math.pi * f
        legs = zv[k][np.ix_(ck, ck)] + jw * np.diag(u1.plate_l)  # the legs in parallel below the join
        assert zb[k, 0, 0] == pytest.approx(jw * MOUNTING_L + 1 / (one @ np.linalg.solve(legs, one)), rel=1e-10)
    assert kept == [0] and notes == []  # the fallback's own CAUTION note is Branches.note, the caller's


def test_z_board_rejects_mismatched_inputs():
    ports, branches, s, zv = _board()
    cols = port_columns(s)
    with pytest.raises(ValueError, match="frequencies"):
        z_board(zv, F_CHECK[:-1], ports, branches, cols)
    with pytest.raises(ValueError, match="branches"):
        z_board(zv, F_CHECK, ports, branches[:-1], cols)
    with pytest.raises(ValueError, match="U1"):
        z_board(zv, F_CHECK, [ports[LOAD]], [branches[0]], cols)


# ---- elements --------------------------------------------------------------------------------------------------------

def test_z_elements_per_part_body_esl():  # split ESL: the body only (the mounting is the branch's), per part, corners
    decaps, vrm = _elements()
    ports = [_fake_port(r, "decap") for r in ("C2", "C3")] + [_fake_port("U1", "load"), _fake_port("U5", "vrm")]
    f = np.array([1e5, 1e7, 1e9])
    w = 2 * math.pi * f
    for esl_s, der_s in ((1.0, 1.0), (1.2, 0.8)):
        z = z_elements(f, ports, decaps, vrm, esl_s, der_s)
        assert z.shape == (3, 4)
        np.testing.assert_allclose(z[:, 0], 0.02 + 1j * w * 0.4e-9 * esl_s + 1 / (1j * w * 100e-9 * 0.9 * der_s),
                                   rtol=1e-14)
        np.testing.assert_allclose(z[:, 1], 0.01 + 1j * w * 0.6e-9 * esl_s + 1 / (1j * w * 1e-6 * der_s), rtol=1e-14)
        assert np.isinf(z[:, 2]).all()  # the load: open
        np.testing.assert_allclose(z[:, 3], z_vrm(vrm, f), rtol=1e-14)


def test_z_elements_detected_default_drops_the_flat_mounting():  # no split, detect_decaps' default ESL: the package's
    d = Decap("C1 group 100n 0402", 2, 100e-9, 0.02, ESL_BY_PKG["0402"] + MOUNTING_L, 1.0, "default", False,
              ("C1", "C2"), ("esr", "esl", "derate"))
    f = np.array([1e8])
    z = z_elements(f, [_fake_port("C1", "decap")], [d], Vrm(1e-3, 1e-9, "default"))
    assert z[0, 0] == pytest.approx(0.02 + 2j * math.pi * 1e8 * ESL_BY_PKG["0402"] + 1 / (2j * math.pi * 1e8 * 1e-7),
                                    rel=1e-12)
    assert element_notes([_fake_port("C1", "decap")], [d]) == []


def test_z_elements_total_esl_used_whole_with_note():  # spec §4.3: a typed total ESL, whole, noted (counted twice)
    d = Decap("C1 group 100n 0402", 1, 100e-9, 0.02, 0.9e-9, 1.0, "user", True, ("C1",))
    f = np.array([1e8])
    ports = [_fake_port("C1", "decap")]
    z = z_elements(f, ports, [d], Vrm(1e-3, 1e-9, "default"))
    assert z[0, 0] == pytest.approx(0.02 + 2j * math.pi * 1e8 * 0.9e-9 + 1 / (2j * math.pi * 1e8 * 1e-7), rel=1e-12)
    (note,) = element_notes(ports, [d])
    assert note.severity == CAUTION and "C1 group" in note and "twice" in note


def test_z_elements_count_override_spreads_over_the_parts():  # n = 3 over 2 parts on the board: 1.5 parts per port
    d = Decap("C1 group 100n 0402", 3, 100e-9, 0.02, 0.5e-9, 1.0, "user", True, ("C1", "C2"), esl_body=0.4e-9,
              mounts=(0.6e-9,) * 3)
    f = np.array([1e6, 1e8])
    ports = [_fake_port("C1", "decap"), _fake_port("C2", "decap")]
    z = z_elements(f, ports, [d], Vrm(1e-3, 1e-9, "default"))
    w = 2 * math.pi * f
    one = 0.02 + 1j * w * 0.4e-9 + 1 / (1j * w * 100e-9)
    np.testing.assert_allclose(z, np.c_[one, one] / 1.5, rtol=1e-14)
    (note,) = element_notes(ports, [d])
    assert "n = 3" in note and note.severity == CAUTION


def test_bank_without_parts_attaches_at_the_vrm_port():  # an override bank (no refs): in parallel with the VRM
    bulk = Decap("bulk 470u", 2, 470e-6, 5e-3, 2e-9, 1.0, "user", True)
    vrm = Vrm(1e-3, 1e-9, "default")
    f = np.array([1e4, 1e6])
    ports = [_fake_port("U1", "load"), _fake_port("U5", "vrm")]
    z = z_elements(f, ports, [bulk], vrm, 1.2, 0.8)
    np.testing.assert_allclose(z[:, 1], 1 / (1 / z_vrm(vrm, f) + 1 / z_decap(bulk, f, 1.2, 0.8)), rtol=1e-14)
    (note,) = element_notes(ports, [bulk])
    assert "bulk 470u" in note and "U5" in note
    (note,) = element_notes(ports[:1], [bulk])  # no VRM port: left out
    assert "left out" in note


# ---- attach, terminations --------------------------------------------------------------------------------------------

def test_z_in_closed_form_two_ports():  # Z_11 - Z_12 Z_21 / (Z_22 + z)
    zb = np.array([[[2.0 + 1j, 0.5 - 0.2j], [0.5 - 0.2j, 1.0 + 3j]]])
    z_el = np.array([[np.inf, 0.3 + 0.1j]])
    assert z_in(zb, z_el, 0)[0] == pytest.approx(2.0 + 1j - (0.5 - 0.2j) ** 2 / (1.3 + 3.1j), rel=1e-14)
    assert z_in(zb, np.full((1, 2), np.inf), 0)[0] == zb[0, 0, 0]  # nothing attached: the bare board


def test_terminated_matches_closed_form_one_port():  # one port excited, the other in R_t: closed form
    zb = np.array([[[2.0 + 1j, 0.5 - 0.2j], [0.4 - 0.1j, 1.0 + 3j]]])  # not reciprocal: the formula's indices
    r_t = 0.25
    zi, v = z_terminated(zb, r_t, 0)
    expect = 2.0 + 1j - (0.5 - 0.2j) * (0.4 - 0.1j) / (1.0 + 3j + r_t)
    assert zi[0] == pytest.approx(expect, rel=1e-14) and v[0, 0] == zi[0]
    assert v[0, 1] == pytest.approx(r_t * (0.4 - 0.1j) / (1.0 + 3j + r_t), rel=1e-14)  # V_2 = -R_t I_2
    zi1, v1 = z_terminated(zb[:, :1, :1], r_t, 0)  # a single port: its own Z
    assert zi1[0] == zb[0, 0, 0] and v1.shape == (1, 1)


def test_terminated_currents_obey_the_terminations():  # V = Z I with I = 1 at the excited port and -V / R_t elsewhere
    ports, branches, s, zv = _board()
    zb, _, _ = z_board(zv, F_CHECK, ports, branches, port_columns(s))
    r_t = 0.1
    zi, v = z_terminated(zb, r_t, LOAD)
    i = -v / r_t
    i[:, LOAD] = 1.0
    np.testing.assert_allclose(np.einsum("fpq,fq->fp", zb, i), v, rtol=1e-9, atol=1e-12)
    np.testing.assert_array_equal(zi, v[:, LOAD])


def test_z_in_through_z_board_matches_one_solve():  # the two-step path vs one system of branches, ports, elements
    ports, branches, s, zv = _board()
    cols = port_columns(s)
    decaps, vrm = _elements()
    zb, _, _ = z_board(zv, F_CHECK, ports, branches, cols)
    z_el = z_elements(F_CHECK, ports, decaps, vrm)
    got = z_in(zb, z_el, LOAD)
    col, lmat, t = _branch_matrices(ports, branches, cols)
    nb, npt = t.shape
    for k, f in enumerate(F_CHECK):  # [W, -T; T^T, Y_el] [i; V] = [0; e_load]: one solve, Z_in = V_load
        y = np.where(np.isfinite(z_el[k]), 1 / np.where(np.isfinite(z_el[k]), z_el[k], 1.0), 0.0)
        a = np.block([[zv[k][np.ix_(col, col)] + 2j * math.pi * f * lmat, -t], [t.T, np.diag(y)]])
        rhs = np.zeros(nb + npt, dtype=complex)
        rhs[nb + LOAD] = 1.0
        assert got[k] == pytest.approx(np.linalg.solve(a, rhs)[nb + LOAD], rel=1e-8)


# ---- effectiveness ---------------------------------------------------------------------------------------------------

@cache
def _attached():
    ports, branches, s, zv = _board()
    decaps, vrm = _elements()
    zb, _, _ = z_board(zv, F_CHECK, ports, branches, port_columns(s))
    return ports, zb, z_elements(F_CHECK, ports, decaps, vrm)


ALL = np.ones(len(F_CHECK), dtype=bool)  # the band: every frequency of F_CHECK


def test_effectiveness_rows():
    ports, zb, z_el = _attached()
    rows = effectiveness(zb, z_el, F_CHECK, LOAD, ports, 1e7, ALL)
    assert [r["ref"] for r in rows] == DECAPS
    i1 = list(F_CHECK).index(1e6)
    for p, r in enumerate(rows):
        assert set(r) == {"ref", "dist_mm", "l_eff_h", "share", "dz_removed_ohm"}
        loop = zb[i1, LOAD, LOAD] - zb[i1, LOAD, p] - zb[i1, p, LOAD] + zb[i1, p, p]
        assert r["l_eff_h"] == pytest.approx(loop.imag / (2 * math.pi * 1e6), rel=1e-12)
        x0, y0 = ports[LOAD].xy
        assert r["dist_mm"] == pytest.approx(math.hypot(ports[p].xy[0] - x0, ports[p].xy[1] - y0) / MM, rel=1e-12)
    l_eff = [r["l_eff_h"] for r in rows]
    assert 0 < l_eff[0] < min(l_eff[1:])  # C1, 3.5 mm from U1: the shortest loop
    assert all(0.2e-9 < x < 5e-9 for x in l_eff)


def test_share_is_each_parts_current_per_amp_at_the_load():  # from the full circuit: V = Z I, I_e = -V_e / z_e
    ports, zb, z_el = _attached()
    k = list(F_CHECK).index(1e7)
    rows = effectiveness(zb, z_el, F_CHECK, LOAD, ports, 1e7, None)
    e = [p for p in range(len(ports)) if np.isfinite(z_el[k, p])]
    a = zb[k] + np.diag(np.where(np.isfinite(z_el[k]), z_el[k], 0.0))  # rows of E: (Z I)_e + z_e I_e = 0
    a = a[e + [LOAD]][:, e + [LOAD]]
    rhs = np.zeros(len(e) + 1, dtype=complex)
    a[-1] = 0.0
    a[-1, -1] = 1.0  # I_load = 1
    rhs[-1] = 1.0
    i = np.linalg.solve(a, rhs)
    for p, r in enumerate(rows):
        assert r["share"] == pytest.approx(abs(i[e.index(p)]), rel=1e-9)
        assert r["dz_removed_ohm"] is None  # no band


def test_removed_is_the_change_of_the_bands_worst_z():
    """dz_removed_ohm (final review I1): the band's worst |Z_in| with the part removed (open) less the band's worst
    |Z_in| with it, by rank-1 updates at every frequency of the band == a full recompute with the part open."""
    ports, zb, z_el = _attached()
    for top in (3, len(F_CHECK)):  # up to 3 MHz, the whole sweep
        band = np.arange(len(F_CHECK)) < top
        rows = effectiveness(zb, z_el, F_CHECK, LOAD, ports, 1e7, band)
        worst = np.abs(z_in(zb[band], z_el[band], LOAD)).max()
        for p, r in enumerate(rows):
            opened = z_el[band].copy()
            opened[:, p] = np.inf
            assert r["dz_removed_ohm"] == pytest.approx(np.abs(z_in(zb[band], opened, LOAD)).max() - worst,
                                                        rel=1e-8, abs=1e-15)


def test_removed_positive_for_a_part_that_holds_the_peak_down():
    """Final review I1: a decap whose removal raises the band's worst |Z_in| reads positive (it helps), though |Z_in| at
    the anti-resonance it sets (the old M1 reading) falls without it. One node: the plane's 10 nF, a 100 nF decap
    (10 mOhm, 1 nH) and the load on it; the band 1 - 100 MHz holds the anti-resonance near 53 MHz."""
    f = np.logspace(6, 8, 201)
    w = 2 * np.pi * f
    zp = 1 / (1j * w * 10e-9) + 1e-3
    zb = zp[:, None, None] * np.ones((1, 2, 2))
    zb[:, 0, 0] += 1j * w * 50e-12  # the decap's own branch
    z_el = np.full((len(f), 2), np.inf, dtype=np.complex128)
    z_el[:, 0] = 10e-3 + 1j * w * 1e-9 + 1 / (1j * w * 100e-9)
    ports = [_fake_port("C1", "decap", 1e-3), _fake_port("U1", "load")]
    (row,) = effectiveness(zb, z_el, f, 1, ports, f[0], np.ones(len(f), dtype=bool))
    z = np.abs(z_in(zb, z_el, 1))
    k = int(np.argmax(z))  # the anti-resonance: |Z_in| there falls without the part
    assert 40e6 < f[k] < 70e6 and abs(zp[k]) < z[k]
    assert row["dz_removed_ohm"] == pytest.approx(np.abs(zp).max() - z.max(), rel=1e-9) and row["dz_removed_ohm"] > 0


def test_effectiveness_needs_its_frequencies_on_the_sweep():
    ports, zb, z_el = _attached()
    with pytest.raises(ValueError, match="cursor"):
        effectiveness(zb, z_el, F_CHECK, LOAD, ports, 2e7, None)
    with pytest.raises(ValueError, match="band"):
        effectiveness(zb, z_el, F_CHECK, LOAD, ports, 1e7, ALL[1:])
    with pytest.raises(ValueError, match="1 MHz"):
        effectiveness(zb[1:], z_el[1:], F_CHECK[1:] * 1.5, LOAD, ports, F_CHECK[2] * 1.5, None)


def test_effectiveness_no_conductive_path_has_no_l_eff():
    """A decap port on a plane island of its own (no conductive path to the load in the plane model, e.g. a part
    whose island reaches the rail only through traces) couples to the load at most capacitively: its loop reactance
    Im(Z_LL - Z_LC - Z_CL + Z_CC) at F_LEFF is the two islands' plane capacitances, negative. Its l_eff_h is None,
    not a negative inductance; share and dz_removed_ohm as for any part. A part on the load's island keeps its loop
    inductance. Islands A (10 nF: U1, C1) and B (2 nF: C2), nothing between them."""
    f = np.array([1e6, 1e7])
    w = 2 * np.pi * f
    za, zb_ = 1 / (1j * w * 10e-9), 1 / (1j * w * 2e-9)
    zb = np.zeros((len(f), 3, 3), dtype=np.complex128)
    zb[:, 0, 0] = za + 1j * w * 400e-12  # U1
    zb[:, 1, 1] = za + 1j * w * 500e-12  # C1
    zb[:, 0, 1] = zb[:, 1, 0] = za + 1j * w * 100e-12  # their mutual: loop 400 + 500 - 2 x 100 = 700 pH
    zb[:, 2, 2] = zb_ + 1j * w * 500e-12  # C2, on island B
    ports = [_fake_port("U1", "load"), _fake_port("C1", "decap", 2e-3), _fake_port("C2", "decap", 0.0, 8e-3)]
    d = Decap("100n", 2, 100e-9, 10e-3, 0.5e-9, 1.0, "datasheet", True, ("C1", "C2"))
    z_el = z_elements(f, ports, [d], Vrm(1e-3, 1e-9, "default"))
    loop = (zb[0, 0, 0] + zb[0, 2, 2]).imag / w[0]
    assert loop < 0  # what the row used to report: a "negative inductance"
    c1, c2 = effectiveness(zb, z_el, f, 0, ports, 1e7, np.ones(len(f), dtype=bool))
    assert c1["ref"] == "C1" and c1["l_eff_h"] == pytest.approx(700e-12, rel=1e-12) and c1["share"] > 0.5
    assert c2["ref"] == "C2" and c2["l_eff_h"] is None
    assert c2["share"] == 0.0 and c2["dz_removed_ohm"] == 0.0 and c2["dist_mm"] == pytest.approx(8.0)
    (one,) = effectiveness(zb[:, :2, :2], z_el[:, :2], f, 0, ports[:2], 1e7, None)  # without C2: C1's row as before
    assert one["l_eff_h"] == c1["l_eff_h"] and one["share"] == pytest.approx(c1["share"], rel=1e-12)


def test_effectiveness_open_decap_row():  # a decap port with no element: no share, removing it changes nothing
    ports, zb, z_el = _attached()
    z_open = z_el.copy()
    z_open[:, 2] = np.inf
    rows = effectiveness(zb, z_open, F_CHECK, LOAD, ports, 1e7, ALL)
    assert rows[2]["share"] == 0.0 and rows[2]["dz_removed_ohm"] == 0.0 and rows[2]["l_eff_h"] > 0
