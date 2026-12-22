"""Pad-port network of the plane model (spec §4.3, §4.4, §5.5; rulings R9.1-R9.3): Z_board lifted from the via-level Z
through each port's branch network, the elements attached as circuits, terminations, decap effectiveness.

The board: plane_pair_board 80 x 50 mm, d = 0.2 mm (F.Cu | GND In1 | cavity | VDD In2 | B.Cu): a 3 x 3 pin load U1
(5 VDD vias: 5 branches), four 0402 decaps (one VDD via each), C1 next to U1 and C2..C4 further out, and a 2 + 2 pin
VRM U5 (2 branches). The via-level Z is direct.z_vias_direct (the arbiter) at F_CHECK. Units: m; MM converts."""

from __future__ import annotations

import dataclasses
import math
from functools import cache
from pathlib import Path

import numpy as np
import pytest
from cases import plane_pair_board
from scipy.linalg import block_diag
from shapely.geometry import MultiPolygon, box

from emsolver.constants import EPS0
from emsolver.io.kicad import load_kicad_pcb
from emsolver.notes import CAUTION, UNVALIDATED
from emsolver.pdn.decap_detect import ESL_BY_PKG, MOUNTING_L, detect_decaps
from emsolver.pdn.elements import Decap, Vrm, z_decap, z_vrm
from emsolver.pdn.plane import network
from emsolver.pdn.plane.branch import Branches, port_branches
from emsolver.pdn.plane.cavities import Cavity, find_cavities
from emsolver.pdn.plane.direct import RHS_BYTES, z_vias_direct
from emsolver.pdn.plane.mesh import build_system
from emsolver.pdn.plane.nearfield import near_correction
from emsolver.pdn.plane.network import (
    column_currents,
    effectiveness,
    element_notes,
    port_columns,
    z_board,
    z_elements,
    z_in,
    z_terminated,
)
from emsolver.pdn.plane.paths import PathIsland, z_island
from emsolver.pdn.plane.ports import Port, ViaNode, find_ports
from emsolver.pdn.plane.run import default_grid, plane_entry
from emsolver.project import RailSpec, load_project

ROOT = Path(__file__).resolve().parents[2]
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
def _base():
    """(cavities, ports, stitches, branches) of the test board (module docstring)."""
    parts = [_load("U1", 30, 22), _decap("C1", 34, 22), _decap("C2", 52, 30), _decap("C3", 9, 8),
             _decap("C4", 70, 41), _vrm("U5", 72, 9)]
    board = plane_pair_board(a=80 * MM, b=50 * MM, d=0.2e-3, parts=parts)
    cavs, _ = find_cavities(board, "VDD", "GND", fringing=False)  # the copper as drawn: the lift's algebra to 1e-9
    ports, stitches, _ = find_ports(board, RailSpec("VDD", 1.0, "U5", [("U1", 1.0)], port_ref="U1"), cavs, DECAPS)
    assert [(p.name, p.kind, len(p.nodes)) for p in ports] == [
        *((c, "decap", 1) for c in DECAPS), ("U1", "load", 5), ("U5", "vrm", 2)]
    branches = [port_branches(board, p, "VDD", "GND", cavs) for p in ports]
    assert all(b is not None and not b.fallback for b in branches)
    return cavs, ports, stitches, branches


@cache
def _board():
    """(ports, branches, system, via-level Z at F_CHECK) of the test board (module docstring)."""
    cavs, ports, stitches, branches = _base()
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


# ---- path islands (Task 4) -------------------------------------------------------------------------------------------
#
# Synthetic islands (PathIsland as paths.find_islands makes one) on the test board's cavity (GND In1 over VDD In2,
# Cavity.index 0): their entries are plate columns placed where the test wants them, their r_dc and l chosen, so each
# lift is checked against a network assembled by hand. Coordinates in mm.

T_ISL = 35e-6  # t_eff of the synthetic islands (z_island's skin rule)


def _entry(key, x, y, net="VDD"):  # an entry column at (x, y) mm on the cavity, sign +1 as paths makes every entry
    return ViaNode(key, net, 0, (x * MM, y * MM), 0.1 * MM, 1)


def _path_port(ref, kind, x, y):  # a port with no node (its pads reach the planes through an island)
    return Port(ref, kind, ref, (x * MM, y * MM), "F.Cu", (), (), (), "path")


def _island(key, ports, entries, r, lh, plate_l=None):
    """A PathIsland over `ports` (names) and `entries`: r_dc and l (T, T), T = len(ports) + len(entries) - 1, over the
    ports' ties then entries[1:], referenced to entries[0]."""
    r, lh = np.atleast_2d(np.asarray(r, dtype=float)), np.atleast_2d(np.asarray(lh, dtype=float))
    k = len(ports)
    return PathIsland(key, entries[0].net, tuple(ports), tuple(entries), tuple(plate_l or (0.0,) * len(entries)), r,
                      lh, T_ISL, tuple(np.diag(r)[:k]), tuple(np.diag(lh)[:k]), (1.0,) * k, ())


def _solve(ports, islands):
    """(system, via-level Z at F_CHECK, port columns) of the test board's cavity with `ports`, the board's stitches
    and `islands` attached."""
    cavs, _, stitches, _ = _base()
    s = build_system(cavs, ports, stitches, 1 * MM, islands=islands)
    dl, _ = near_correction(s)
    return s, np.stack([z_vias_direct(s, f, dl=dl) for f in F_CHECK]), port_columns(s)


def _z_board_today(z_vias, f, ports, branches, cols):
    """(Z_board, kept) as z_board computed it before path islands (commit cfbf32e), its arithmetic verbatim: the
    reference of the bit-identity test."""
    lb, col, tie, kept = [], [], [], []
    for i, (port, br) in enumerate(zip(ports, branches)):
        if br is None or not port.nodes:
            continue
        rows = [r for r, n in enumerate(port.nodes) if (n.key, n.cavity) in cols]
        if not rows:
            continue
        m = len(rows)
        lp = np.full((m, m), br.l[0, 0]) if br.tied else br.l[np.ix_(rows, rows)]
        lb.append(lp + np.diag([port.plate_l[r] for r in rows]))
        col += [cols[(port.nodes[r].key, port.nodes[r].cavity)] for r in rows]
        tie += [len(kept)] * m
        kept.append(i)
    t = np.zeros((len(col), len(kept)))
    t[np.arange(len(col)), tie] = 1.0
    lmat = block_diag(*lb) if lb else np.zeros((0, 0))
    c = np.asarray(col, dtype=np.int64)
    nb, p = t.shape
    n = nb + p
    out = np.zeros((len(f), p, p), dtype=np.complex128)
    step = max(1, RHS_BYTES // max(1, 16 * n * (n + p)))
    for a in range(0, len(f), step):
        fs = slice(a, min(a + step, len(f)))
        jw = 2j * math.pi * f[fs][:, None, None]
        m = np.zeros((len(f[fs]), n, n), dtype=np.complex128)
        m[:, :nb, :nb] = z_vias[fs][:, c[:, None], c] + jw * lmat
        m[:, :nb, nb:] = -t
        m[:, nb:, :nb] = t.T
        rhs = np.zeros((len(f[fs]), n, p), dtype=np.complex128)
        rhs[:, nb:] = np.eye(p)
        out[fs] = np.linalg.solve(m, rhs)[:, nb:]
    return out, kept


def test_no_islands_is_bit_identical():
    """With islands=() (and with the argument left out) z_board is today's to 0 ulp: the demo board's plane entry
    (examples/demo, its sign-off mesh's modal Z over the run's default sweep) and this module's board (direct solves
    at F_CHECK)."""
    project = load_project(ROOT / "examples" / "demo" / "demo.project.toml")
    board = load_kicad_pcb(project.board_path)
    spec = project.rails[0]
    plane = plane_entry(board, spec, detect_decaps(board, spec.net, spec.ref_net))
    f = default_grid()
    zv = plane.fine.z_vias(f, 1.0)
    cases = [(zv, f, plane.ports, plane.branches, port_columns(plane.fine.sys))]
    ports, branches, s, zv0 = _board()
    cases.append((zv0, F_CHECK, ports, branches, port_columns(s)))
    for z, ff, pp, bb, cols in cases:
        ref, ref_kept = _z_board_today(z, ff, pp, bb, cols)
        for got, kept, _ in (z_board(z, ff, pp, bb, cols, islands=()), z_board(z, ff, pp, bb, cols)):
            assert kept == ref_kept and np.array_equal(got, ref)
        i, v = column_currents(z[2], float(ff[2]), pp, bb, cols, np.arange(1, len(ref_kept) + 1.0), islands=())
        j, w = column_currents(z[2], float(ff[2]), pp, bb, cols, np.arange(1, len(ref_kept) + 1.0))
        assert np.array_equal(i, j) and np.array_equal(v, w)


def test_single_entry_island_adds_its_impedance():
    """C9, a decap with no node, on an island with one entry: its tie branch runs to the entry's column, so
    Z_board[f, C9, C9] is the island-free lift's at a port on that column (a zero branch; the other ports' ties stay in
    the network, open) plus z_island(f)[0, 0] (1e-12 relative); alone, Z_v[f, e, e] + z_island. The other ports are
    unchanged."""
    ports, branches = _base()[1:4:2]
    isl = _island("IVDD.0", ["C9"], [_entry("EIVDD.0.0", 62, 15)], [[5e-3]], [[2e-9]])
    c9 = _path_port("C9", "decap", 60, 15)
    _s, zv, cols = _solve([*ports, c9], [isl])
    zb, kept, notes = z_board(zv, F_CHECK, [*ports, c9], [*branches, None], cols, islands=[isl])
    assert kept == list(range(len(ports) + 1)) and notes == []
    e = cols[("EIVDD.0.0", 0)]
    pe = Port("Pe", "decap", "Pe", (62 * MM, 15 * MM), "F.Cu", (_entry("EIVDD.0.0", 62, 15),), (0.0,), ())
    zp, _, _ = z_board(zv, F_CHECK, [*ports, pe], [*branches, Branches("Pe", np.zeros((1, 1)), False, False, None)],
                       cols)
    zi = z_island(isl, F_CHECK)[:, 0, 0]
    np.testing.assert_allclose(zb[:, -1, -1], zp[:, -1, -1] + zi, rtol=1e-12)
    alone, _, _ = z_board(zv, F_CHECK, [c9], [None], cols, islands=[isl])
    np.testing.assert_allclose(alone[:, 0, 0], zv[:, e, e] + zi, rtol=1e-12)
    bare, _, _ = z_board(zv, F_CHECK, ports, branches, cols)
    np.testing.assert_allclose(zb[:, :-1, :-1], bare, rtol=1e-12, atol=1e-12 * np.abs(bare).max())


def test_reference_entry_barrel_is_in_series():
    """A via entry's plate_l (its barrel through the near plate in an antipad) is in series with the current through
    it: entries[0]'s carries the whole island's current, so it adds j w plate_l[0] to every element of the island's
    block (the same entry as a plate-edge one, plate_l 0, gives Z_v + z_island)."""
    ports, _branches = _base()[1:4:2]
    isl = _island("IVDD.0", ["C9"], [_entry("V77", 62, 15)], [[5e-3]], [[2e-9]], plate_l=[7e-12])
    c9 = _path_port("C9", "decap", 60, 15)
    s, zv, cols = _solve([*ports, c9], [isl])
    zb, _, _ = z_board(zv, F_CHECK, [c9], [None], cols, islands=[isl])
    e = cols[("V77", 0)]
    expect = zv[:, e, e] + z_island(isl, F_CHECK)[:, 0, 0] + 2j * math.pi * F_CHECK * 7e-12
    np.testing.assert_allclose(zb[:, 0, 0], expect, rtol=1e-12)
    assert s.port_plate_l[e] == 7e-12 and s.port_of[e] == len(ports) + 1  # its column: a port column of island 0


def _two_entry_hand(zv, cols, isl, keys, f):
    """Z at the tie of a one-port island with two entries, from the island's own equations (V_t - V_0 and V_1 - V_0
    against I_t = 1 and I_1, the current into the island at entry 1) with each entry's barrel in series and the
    plane's two-port Z at the entries' columns: the hand-assembled network."""
    c0, c1 = cols[(keys[0], 0)], cols[(keys[1], 0)]
    zi = z_island(isl, f)
    out = []
    for k, w in enumerate(2 * math.pi * f):
        zp = zv[k][np.ix_([c0, c1], [c0, c1])]
        z = zi[k]
        b0, b1 = 1j * w * isl.plate_l[0], 1j * w * isl.plate_l[1]
        # into the plate: j0 = 1 + I_1 at entry 0, j1 = -I_1 at entry 1; island side of entry 0 is v0 + b0 j0, of
        # entry 1 v1 - b1 I_1; the island: (v1 - b1 I_1) - (v0 + b0 j0) = z10 + z11 I_1
        d0, d1 = zp[1, 0] - zp[0, 0], zp[1, 1] - zp[0, 1]  # v1 - v0 = d0 j0 + d1 j1
        i1 = (z[1, 0] + b0 - d0) / (d0 - d1 - b0 - b1 - z[1, 1])
        j0, j1 = 1 + i1, -i1
        v0 = zp[0, 0] * j0 + zp[0, 1] * j1
        out.append(v0 + b0 * j0 + z[0, 0] + z[0, 1] * i1)
    return np.array(out)


def test_two_entry_island_matches_its_reduced_network():
    """A trace island with two entries on one plate (6 mm apart), barrels in both (plate_l 4 and 9 pH): the entry
    branch runs from entry 1's column (-1) to entry 0's (+1), the tie's from the tie to entry 0's, the block z_island
    + the barrels; Z_board (C9 alone: no other port's tie in the network) equals the network assembled by hand from
    the island's own equations within 1e-9."""
    ports, _branches = _base()[1:4:2]
    entries = [_entry("EIVDD.0.0", 62, 15), _entry("V78", 66, 19)]
    r = [[6e-3, 2e-3], [2e-3, 4e-3]]  # tie, entry 1; referenced to entry 0
    lh = [[3e-9, 1.1e-9], [1.1e-9, 2.2e-9]]
    isl = _island("IVDD.0", ["C9"], entries, r, lh, plate_l=[4e-12, 9e-12])
    c9 = _path_port("C9", "decap", 60, 15)
    _s, zv, cols = _solve([*ports, c9], [isl])
    zb, _kept, _ = z_board(zv, F_CHECK, [c9], [None], cols, islands=[isl])
    hand = _two_entry_hand(zv, cols, isl, ["EIVDD.0.0", "V78"], F_CHECK)
    np.testing.assert_allclose(zb[:, -1, -1], hand, rtol=1e-9)
    # the opposite entry sign is another network: the check pins it
    flipped = _island("IVDD.0", ["C9"], entries, [[6e-3, -2e-3], [-2e-3, 4e-3]], [[3e-9, -1.1e-9], [-1.1e-9, 2.2e-9]],
                      plate_l=[4e-12, 9e-12])
    other = _two_entry_hand(zv, cols, flipped, ["EIVDD.0.0", "V78"], F_CHECK)
    assert (np.abs(other - hand) / np.abs(hand)).max() > 0.1  # 41 % at 100 MHz, where the island's L shows


def test_island_entry_not_in_the_mesh_is_opened():
    """An entry with no column is left open, with a note: here entries[0], so the island is referenced to entry 1 (its
    block M^T Z M: V_t - V_1 = (z_tt - z_t1 - z_1t + z_11) I_t, entry 1's barrel now carrying the whole current)."""
    ports, _branches = _base()[1:4:2]
    entries = [_entry("EIVDD.0.0", 62, 15), _entry("V78", 66, 19)]
    isl = _island("IVDD.0", ["C9"], entries, [[6e-3, 2e-3], [2e-3, 4e-3]], [[3e-9, 1.1e-9], [1.1e-9, 2.2e-9]],
                  plate_l=[4e-12, 9e-12])
    c9 = _path_port("C9", "decap", 60, 15)
    _s, zv, cols = _solve([*ports, c9], [isl])
    part = {k: v for k, v in cols.items() if k != ("EIVDD.0.0", 0)}
    zb, kept, notes = z_board(zv, F_CHECK, [c9], [None], part, islands=[isl])
    z = z_island(isl, F_CHECK)
    e = cols[("V78", 0)]
    expect = zv[:, e, e] + z[:, 0, 0] - z[:, 0, 1] - z[:, 1, 0] + z[:, 1, 1] + 2j * math.pi * F_CHECK * 9e-12
    np.testing.assert_allclose(zb[:, 0, 0], expect, rtol=1e-12)
    assert kept == [0] and len(notes) == 1 and "IVDD.0" in notes[0] and "EIVDD.0.0" in notes[0]
    assert notes[0].severity == CAUTION  # its one port is a decap: conservative
    none = {k: v for k, v in part.items() if k != ("V78", 0)}  # no entry in the mesh: the port is left out
    zb, kept, notes = z_board(zv, F_CHECK, [c9], [None], none, islands=[isl])
    assert kept == [] and zb.shape == (len(F_CHECK), 0, 0) and any("C9" in n for n in notes)


def test_two_ports_share_their_trace():
    """Two decaps Ca, Cb on one trace island with one entry (shared R/L and each its own leg), their elements
    attached, U1 the load: the island and the parts are one shunt at the entry's column, Z_shared + (Z_a + el_a) ||
    (Z_b + el_b), so Z_in = Z_LL - Z_Le Z_eL / (Z_v,ee + that), Z' the island-free lift of U1 and a port on the
    entry with no branch (1e-9)."""
    ports, branches = _base()[1:4:2]
    u1, b1 = ports[LOAD], branches[LOAD]
    rs, ra, rb, ls, la, lb = 3e-3, 1e-3, 2e-3, 1.5e-9, 0.4e-9, 0.7e-9
    e = _entry("EIVDD.0.0", 62, 15)
    isl = _island("IVDD.0", ["Ca", "Cb"], [e], [[rs + ra, rs], [rs, rs + rb]], [[ls + la, ls], [ls, ls + lb]])
    ca, cb = _path_port("Ca", "decap", 58, 14), _path_port("Cb", "decap", 58, 16)
    _s, zv, cols = _solve([*ports, ca, cb], [isl])
    decaps = [Decap("100n", 1, 100e-9, 0.02, 0.5e-9, 1.0, "datasheet", True, ("Ca",), esl_body=0.4e-9),
              Decap("1u", 1, 1e-6, 0.01, 0.8e-9, 1.0, "datasheet", True, ("Cb",), esl_body=0.6e-9)]
    vrm = Vrm(1e-3, 1e-9, "default")
    sub = [u1, ca, cb]
    zb, _kept, _ = z_board(zv, F_CHECK, sub, [b1, None, None], cols, islands=[isl])
    el = z_elements(F_CHECK, sub, decaps, vrm)
    got = z_in(zb, el, 0)
    pe = Port("Pe", "decap", "Pe", e.xy, "F.Cu", (e,), (0.0,), ())
    zero = Branches("Pe", np.zeros((1, 1)), False, False, None)
    zp, _, _ = z_board(zv, F_CHECK, [u1, pe], [b1, zero], cols)  # the island-free lift: U1 and the entry's column
    zi = z_island(isl, F_CHECK)
    shared = zi[:, 0, 1]
    legs = (zi[:, 0, 0] - shared + el[:, 1]) * (zi[:, 1, 1] - shared + el[:, 2]) / \
        (zi[:, 0, 0] - shared + el[:, 1] + zi[:, 1, 1] - shared + el[:, 2])
    hand = zp[:, 0, 0] - zp[:, 0, 1] * zp[:, 1, 0] / (zp[:, 1, 1] + shared + legs)
    np.testing.assert_allclose(got, hand, rtol=1e-9)
    alone, _, _ = z_board(zv, F_CHECK, [pe], [zero], cols)  # the entry's port alone: its column's own Z_v
    np.testing.assert_allclose(alone[:, 0, 0], zv[:, cols[("EIVDD.0.0", 0)], cols[("EIVDD.0.0", 0)]], rtol=1e-12)


def test_open_port_on_an_island_keeps_the_system_regular(monkeypatch):
    """Review Focus 3. U1, the load (no element), has no node: its pads reach the plate through an island whose five
    entries are its own via nodes (entries[0] the first). Z_in at U1 with the decaps and the VRM attached is finite.
    With z_island set to 1e-9 I (the island a short) it matches the island-free board's, U1 directly on those five
    columns (a zero branch), within 1e-6."""
    ports, branches = _base()[1:4:2]
    u1 = ports[LOAD]
    entries = [ViaNode(n.key, n.net, n.cavity, n.xy, n.r, 1) for n in u1.nodes]
    t = 1 + len(entries) - 1
    rng = np.random.default_rng(4)
    a = rng.standard_normal((t, t))
    isl = _island("IVDD.0", ["U1"], entries, 1e-3 * (np.eye(t) + 0.1 * a @ a.T), 1e-10 * (np.eye(t) + 0.1 * a @ a.T))
    nodeless = _path_port("U1", "load", *(np.array(u1.xy) / MM))
    island_ports = [*ports[:LOAD], nodeless, *ports[LOAD + 1:]]
    island_branches = [*branches[:LOAD], None, *branches[LOAD + 1:]]
    _s, zv, cols = _solve(island_ports, [isl])
    decaps, vrm = _elements()
    el = z_elements(F_CHECK, ports, decaps, vrm)
    zb, kept, notes = z_board(zv, F_CHECK, island_ports, island_branches, cols, islands=[isl])
    assert kept == list(range(len(ports))) and notes == []
    assert np.isfinite(z_in(zb, el, LOAD)).all()
    monkeypatch.setattr(network, "z_island", lambda isl, f: 1e-9 * np.eye(len(isl.l))[None] *
                        np.ones((len(np.atleast_1d(f)), 1, 1)))
    short, _, _ = z_board(zv, F_CHECK, island_ports, island_branches, cols, islands=[isl])
    flat = [*branches[:LOAD], Branches("U1", np.zeros((5, 5)), False, False, None), *branches[LOAD + 1:]]
    direct = [*ports[:LOAD], dataclasses.replace(u1, plate_l=(0.0,) * 5), *ports[LOAD + 1:]]
    bare, _, _ = z_board(zv, F_CHECK, direct, flat, cols)
    np.testing.assert_allclose(z_in(short, el, LOAD), z_in(bare, el, LOAD), rtol=1e-6)


def test_port_with_islands_on_both_nets():
    """Review Focus 1. C9's rail pad sits on a VDD trace island and its GND pad on a GND pour island (one entry each):
    its tie branch runs through both blocks in series (one branch current), and crosses the cavity half at each
    island's entry (the odd mode of a current entering the rail plate at one point and leaving the reference plate at
    another: network.py, Z_board): C9 alone, Z_board[C9, C9] = z_vdd + z_gnd + (Z_v,rr + Z_v,rg + Z_v,gr + Z_v,gg) / 4
    (1e-12). So Re Z_in at 100 kHz, every port in and every other element attached, is at least r_vdd + r_gnd, where
    two parallel branches would give less than either."""
    ports, branches = _base()[1:4:2]
    rail = _island("IVDD.0", ["C9"], [_entry("EIVDD.0.0", 62, 15)], [[20e-3]], [[6e-9]])
    gnd = _island("IGND.0", ["C9"], [_entry("EIGND.0.0", 63, 13, net="GND")], [[8e-3]], [[1e-9]])
    c9 = _path_port("C9", "decap", 60, 15)
    _s, zv, cols = _solve([*ports, c9], [rail, gnd])
    zb, kept, notes = z_board(zv, F_CHECK, [*ports, c9], [*branches, None], cols, islands=[rail, gnd])
    assert kept == list(range(len(ports) + 1)) and notes == []
    r, g = cols[("EIVDD.0.0", 0)], cols[("EIGND.0.0", 0)]
    cross = (zv[:, r, r] + zv[:, r, g] + zv[:, g, r] + zv[:, g, g]) / 4
    expect = z_island(rail, F_CHECK)[:, 0, 0] + z_island(gnd, F_CHECK)[:, 0, 0] + cross
    alone, _, _ = z_board(zv, F_CHECK, [c9], [None], cols, islands=[rail, gnd])
    np.testing.assert_allclose(alone[:, 0, 0], expect, rtol=1e-12)
    decaps, vrm = _elements()
    c9_group = Decap("C9 100n", 1, 100e-9, 0.02, 0.5e-9, 1.0, "datasheet", True, ("C9",), esl_body=0.4e-9)
    el = z_elements(F_CHECK, [*ports, c9], [*decaps, c9_group], vrm)
    zin = z_in(zb, el, len(ports))
    assert np.isfinite(zin).all()
    k = list(F_CHECK).index(1e5)
    assert zin[k].real >= 20e-3 + 8e-3


def test_column_currents_with_islands():
    """column_currents with islands: the branch currents summed per column (the entry branches' -1 at their own
    column, the series tie's halves) carry each port's current into the planes, so the per-column currents sum to the
    port currents' sum, and V = Z_board I. 1 A at C9 alone: it splits between its two VDD entries and its GND entry's
    column, summing to its 1 A; an open port's columns carry what circulates through its tie (summing to 0)."""
    ports, branches = _base()[1:4:2]
    rail = _island("IVDD.0", ["C9"], [_entry("EIVDD.0.0", 62, 15), _entry("V78", 66, 19)],
                   [[6e-3, 2e-3], [2e-3, 4e-3]], [[3e-9, 1.1e-9], [1.1e-9, 2.2e-9]])
    gnd = _island("IGND.0", ["C9"], [_entry("EIGND.0.0", 63, 13, net="GND")], [[8e-3]], [[1e-9]])
    c9 = _path_port("C9", "decap", 60, 15)
    pp, bb = [*ports, c9], [*branches, None]
    _s, zv, cols = _solve(pp, [rail, gnd])
    zb, _, _ = z_board(zv, F_CHECK, pp, bb, cols, islands=[rail, gnd])
    k = list(F_CHECK).index(1e7)
    i_port = np.random.default_rng(1).standard_normal(len(pp)) + 1j * np.random.default_rng(2).standard_normal(len(pp))
    i, v = column_currents(zv[k], 1e7, pp, bb, cols, i_port, islands=[rail, gnd])
    assert i.sum() == pytest.approx(i_port.sum(), rel=1e-12, abs=1e-12)
    np.testing.assert_allclose(v, zb[k] @ i_port, rtol=1e-9)
    one = np.zeros(len(pp), dtype=complex)
    one[-1] = 1.0
    i, _ = column_currents(zv[k], 1e7, pp, bb, cols, one, islands=[rail, gnd])
    on = {cols[(key, 0)] for key in ("EIVDD.0.0", "V78", "EIGND.0.0")}
    assert i.sum() == pytest.approx(1.0, rel=1e-12)
    assert i[sorted(on)].sum() == pytest.approx(1.0, rel=1e-12)
    for port in ports:  # open: what enters one via leaves through another
        assert abs(i[[cols[(n.key, n.cavity)] for n in port.nodes]].sum()) < 1e-12
    assert i[cols[("EIGND.0.0", 0)]] == 0.5  # the series tie's half at the GND island's entry


def _mixed():
    """Ports with vias of one net and an island of the other (paths.py, Which ports: Task 8b): C1 (one VDD via) and
    U1 (five VDD vias) of the test board, each with a GND island of one entry (entries[0]'s barrel 6 pH, C1's)."""
    ports, branches = _base()[1:4:2]
    g1 = _island("IGND.0", ["C1"], [_entry("V91", 36, 20, net="GND")], [[9e-3]], [[1.4e-9]], plate_l=[6e-12])
    g2 = _island("IGND.1", ["U1"], [_entry("EIGND.1.0", 26, 18, net="GND")], [[3e-3]], [[0.2e-9]])
    return ports, branches, [g1, g2]


def _series(zv, f, port, br, cols, isl):
    """The mixed port alone, by hand: its via branches in parallel, each through half its own column and half the
    island's entries[0] column, all in series with the island (z_island plus entries[0]'s barrel): W over the via
    branches = j w (l + diag(plate_l)) + A^T Z_v A / 4 + (z_island + j w plate_l[0]) 1 1^T, A the via columns and
    the entry column, each 1; Z = 1 / (1^T W^-1 1), explicit inverses. A constant k = Z_v[x, x] taken out of Z_v
    (each column of A sums to 1: W - k 1 1^T) and added back to Z keeps the inverse well conditioned where the plane
    capacitance's 1 / (j w C) holds Z_v at low frequency."""
    c = [cols[(n.key, n.cavity)] for n in port.nodes]
    x = cols[(isl.entries[0].key, isl.entries[0].cavity)]
    one = np.ones(len(c))
    zi = z_island(isl, f)[:, 0, 0]
    out = []
    for k, (fk, z) in enumerate(zip(f, zv)):
        jw = 2j * math.pi * fk
        z = z - z[x, x]
        cav = (z[np.ix_(c, c)] + np.outer(z[c, x], one) + np.outer(one, z[x, c]) + z[x, x]) / 4
        w = jw * (br.l + np.diag(port.plate_l)) + cav + (zi[k] + jw * isl.plate_l[0]) * np.outer(one, one)
        out.append(1 / (one @ np.linalg.inv(w) @ one) + zv[k][x, x])
    return np.array(out)


def test_port_with_vias_and_an_island_of_the_other_net_is_one_series_tie():
    """Task 8b item 3 (the analogue of R4.1): a port with via nodes of VDD whose GND pads reach the planes through a
    GND island has one series tie through its via branches and the island: the whole port current flows in each side,
    the cavity takes half of it over the via columns (split as the branches split it) and half at the island's
    entries[0] column. Alone, C1 (one via) and U1 (five) are their hand-assembled series networks (_series, 1e-9);
    with every port in, nothing is left out and no note is made, and the other ports' rows are those of the network
    with the islands' ports open."""
    ports, branches, isl = _mixed()
    _s, zv, cols = _solve(ports, isl)
    for i, g in ((0, isl[0]), (LOAD, isl[1])):
        alone, kept, notes = z_board(zv, F_CHECK, [ports[i]], [branches[i]], cols, islands=[g])
        assert kept == [0] and notes == []
        np.testing.assert_allclose(alone[:, 0, 0], _series(zv, F_CHECK, ports[i], branches[i], cols, g), rtol=1e-9)
    c, x = cols[("V9", 0)], cols[("V91", 0)]
    jw = 2j * math.pi * F_CHECK
    one = (jw * (branches[0].l[0, 0] + ports[0].plate_l[0]) + z_island(isl[0], F_CHECK)[:, 0, 0]
           + jw * 6e-12 + (zv[:, c, c] + zv[:, c, x] + zv[:, x, c] + zv[:, x, x]) / 4)
    alone, _, _ = z_board(zv, F_CHECK, [ports[0]], [branches[0]], cols, islands=[isl[0]])
    np.testing.assert_allclose(alone[:, 0, 0], one, rtol=1e-9)
    zb, kept, notes = z_board(zv, F_CHECK, ports, branches, cols, islands=isl)
    assert kept == list(range(len(ports))) and notes == []
    np.testing.assert_allclose(zb, np.swapaxes(zb, 1, 2), rtol=1e-12, atol=1e-12 * np.abs(zb).max())


def test_mixed_port_column_currents_carry_half_on_each_side():
    """column_currents of a mixed port (Task 8b item 3): 1 A into U1 alone puts 1/2 A on its five via columns
    together and 1/2 A at its GND island's entries[0] column; C1's one via column and its entry carry 1/2 A each.
    Any port currents: the columns sum to the ports' sum, and V = Z_board I."""
    ports, branches, isl = _mixed()
    _s, zv, cols = _solve(ports, isl)
    k = list(F_CHECK).index(1e7)
    zb, _, _ = z_board(zv, F_CHECK, ports, branches, cols, islands=isl)
    for p, key in ((0, "V91"), (LOAD, "EIGND.1.0")):
        one = np.zeros(len(ports), dtype=complex)
        one[p] = 1.0
        i, v = column_currents(zv[k], 1e7, ports, branches, cols, one, islands=isl)
        vias = [cols[(n.key, n.cavity)] for n in ports[p].nodes]
        assert i[vias].sum() == pytest.approx(0.5, rel=1e-12)
        assert i[cols[(key, 0)]] == pytest.approx(0.5, rel=1e-12)
        np.testing.assert_allclose(v, zb[k][:, p], rtol=1e-9)
    rng = np.random.default_rng(3)
    i_port = rng.standard_normal(len(ports)) + 1j * rng.standard_normal(len(ports))
    i, v = column_currents(zv[k], 1e7, ports, branches, cols, i_port, islands=isl)
    assert i.sum() == pytest.approx(i_port.sum(), rel=1e-12)
    np.testing.assert_allclose(v, zb[k] @ i_port, rtol=1e-9)


def test_mixed_port_whose_branch_fell_back_is_its_flat_fallback():
    """A mixed port whose branch fell back (branch.port_branches: the flat MOUNTING_L, tied, with its CAUTION, e.g.
    an l singular once its coincident legs are one) is the flat fallback at its nodes, as any port whose branch fell
    back, never an exception: its island is not in series with it (its tie left open), with a CAUTION naming the port
    and the island. C1's island has one entry, so Z_board is the network without that island; column_currents runs
    on it too."""
    ports, branches, isl = _mixed()
    _s, zv, cols = _solve(ports, isl)
    flat = Branches("C1", np.array([[MOUNTING_L]]), True, True, None)
    fell = [flat, *branches[1:]]
    zb, kept, notes = z_board(zv, F_CHECK, ports, fell, cols, islands=isl)
    want, kept_w, notes_w = z_board(zv, F_CHECK, ports, fell, cols, islands=isl[1:])
    assert kept == kept_w == list(range(len(ports))) and notes_w == []
    np.testing.assert_allclose(zb, want, rtol=1e-12)
    assert notes == [("C1 (decap): its branch to the planes fell back to the flat default: its path island IGND.0 "
                      "is left open (not in series with it)")]
    assert notes[0].severity == CAUTION
    k = list(F_CHECK).index(1e7)
    one = np.zeros(len(ports), dtype=complex)
    one[0] = 1.0
    i, v = column_currents(zv[k], 1e7, ports, fell, cols, one, islands=isl)
    assert i[cols[("V9", 0)]] == pytest.approx(1.0, rel=1e-12) and i[cols[("V91", 0)]] == 0
    np.testing.assert_allclose(v, zb[k][:, 0], rtol=1e-9)


def _split_board():
    """A VDD plate split in two pieces 0.5 mm apart (20 x 20 mm each, one cavity of two parts, d 0.2 mm): the load
    U1 on the left piece, the decap C1 on the right, each one via with a 0.3 / 0.4 nH branch, and a bridge island
    BVDD.0 (no port) joining the pieces: entries[0] on the left piece, entry 1 on the right, 2 mOhm and 1 nH."""
    cav = Cavity(0, "In1.Cu", "In2.Cu", "In2.Cu", "In1.Cu", 0.2e-3, 4.3, 0.02, 35e-6, 35e-6,
                 MultiPolygon([box(0, 0, 20 * MM, 20 * MM), box(20.5 * MM, 0, 40.5 * MM, 20 * MM)]), 2 * 400 * MM ** 2,
                 ())
    u1 = Port("U1", "load", "U1", (10 * MM, 10 * MM), "F.Cu", (_entry("V0", 10, 10),), (0.0,), ())
    c1 = Port("C1", "decap", "C1", (30 * MM, 10 * MM), "F.Cu", (_entry("V1", 30, 10),), (0.0,), ())
    branches = [Branches("U1", np.array([[0.3e-9]]), False, False, None),
                Branches("C1", np.array([[0.4e-9]]), False, False, None)]
    bridge = _island("BVDD.0", [], [_entry("EBVDD.0.0", 19.8, 10), _entry("EBVDD.0.1", 20.7, 10)], [[2e-3]], [[1e-9]])
    return cav, [u1, c1], branches, bridge


def test_bridge_joins_split_plate():
    """Controller addition 1 (R2.5): a bridge (ports ()) adds only its entry branches. Without it the decap on the
    floating piece couples to the load not at all (two parts of one cavity: Z_in at U1 is Z_board's own, |Z_in| at
    100 kHz the left piece's plate capacitance). With it Re Z_in at 100 kHz is at least the bridge's group-tied R
    (r_dc[0, 0], its two entries), and |Z_in| follows the decap's 100 nF below its SRF (within 5 % at 100 kHz)."""
    cav, ports, branches, bridge = _split_board()
    s = build_system([cav], ports, [], 1 * MM, islands=[bridge])
    dl, _ = near_correction(s)
    f = np.array([1e5, 1e6])
    zv = np.stack([z_vias_direct(s, x, dl=dl) for x in f])
    cols = port_columns(s)
    d = Decap("100n", 1, 100e-9, 0.01, 0.5e-9, 1.0, "datasheet", True, ("C1",), esl_body=0.4e-9)
    el = z_elements(f, ports, [d], Vrm(1e-3, 1e-9, "default"))
    apart, _, _ = z_board(zv, f, ports, branches, cols)
    zin = z_in(apart, el, 0)
    np.testing.assert_allclose(zin, apart[:, 0, 0], rtol=1e-12)
    c_left = EPS0 * 4.3 * 400 * MM ** 2 / 0.2e-3
    assert abs(zin[0]) == pytest.approx(1 / (2 * math.pi * 1e5 * c_left), rel=0.05)
    joined, kept, _ = z_board(zv, f, ports, branches, cols, islands=[bridge])
    zin = z_in(joined, el, 0)
    assert kept == [0, 1] and zin[0].real >= bridge.r_dc[0, 0]
    assert abs(zin[0]) == pytest.approx(1 / (2 * math.pi * 1e5 * 100e-9), rel=0.05)


def test_portless_island_keeps_port_count():
    """A bridge adds branches, never a port: Z_board is (F, P, P), P = len(ports), with it or without it."""
    cav, ports, branches, bridge = _split_board()
    s = build_system([cav], ports, [], 1 * MM, islands=[bridge])
    zv = z_vias_direct(s, 1e6)[None]
    zb, kept, notes = z_board(zv, np.array([1e6]), ports, branches, port_columns(s), islands=[bridge])
    assert zb.shape == (1, 2, 2) and kept == [0, 1] and notes == []
    assert list(s.port_of) == [0, 1, 2, 2]  # the bridge's entries: port columns of island 0 (len(ports) + 0)


def test_z_board_rejects_mismatched_islands():
    ports, branches = _base()[1:4:2]
    e = [_entry("EIVDD.0.0", 62, 15)]
    _s, zv, cols = _solve(ports, [])
    with pytest.raises(ValueError, match="C1"):  # a port with nodes is on an island of its nodes' net: never
        z_board(zv, F_CHECK, ports, branches, cols, islands=[_island("IVDD.0", ["C1"], e, [[1e-3]], [[1e-9]])])
    g = [_entry("EIGND.0.0", 63, 13, net="GND")]
    with pytest.raises(ValueError, match="C1"):  # a port with nodes on two islands: never (Task 8b: one, the other net)
        z_board(zv, F_CHECK, ports, branches, cols, islands=[_island("IVDD.0", ["C1"], e, [[1e-3]], [[1e-9]]),
                                                             _island("IGND.0", ["C1"], g, [[1e-3]], [[1e-9]])])
    both = dataclasses.replace(ports[0], nodes=(*ports[0].nodes, ViaNode("V99", "GND", 0, (35 * MM, 22 * MM),
                                                                          0.1 * MM, 1)), plate_l=(0.0, 0.0))
    with pytest.raises(ValueError, match="C1"):  # a port with nodes of both nets on an island: never
        z_board(zv, F_CHECK, [both], [Branches("C1", np.eye(2) * 1e-10, False, False, None)], cols,
                islands=[_island("IGND.0", ["C1"], g, [[1e-3]], [[1e-9]])])
    with pytest.raises(ValueError, match="C1"):  # a mixed port has Branches (port_branches never gives it None)
        z_board(zv, F_CHECK, ports, [None, *branches[1:]], cols,
                islands=[_island("IGND.0", ["C1"], g, [[1e-3]], [[1e-9]])])
    with pytest.raises(ValueError, match="IVDD.0"):  # r_dc / l not (T, T)
        z_board(zv, F_CHECK, ports, branches, cols, islands=[_island("IVDD.0", ["C9"], e, [[1e-3, 0], [0, 1]],
                                                                     [[1e-9, 0], [0, 1]])])
    c9 = _path_port("C9", "decap", 60, 15)
    two = [_island("IVDD.0", ["C9"], e, [[1e-3]], [[1e-9]]), _island("IVDD.1", ["C9"], e, [[1e-3]], [[1e-9]])]
    with pytest.raises(ValueError, match="C9"):  # one island per net
        z_board(zv, F_CHECK, [c9], [None], cols, islands=two)
