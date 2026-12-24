"""Pad-port network of the plane model (spec §4.2-§4.4, §5.5; rulings R9.1-R9.3): the board's port impedance matrix
Z_board at the components' pads, lifted from the via-level Z through each port's branch network; the decaps and the VRM
attached to it as circuits; terminations; the per-decap effectiveness table.

Z_board (z_board). The via-level Z (direct.z_vias_direct or modal.ModalModel.z_vias: (F, Vp, Vp) over the port columns
of a PlaneSystem) gives the voltages v of the via columns (the cavity voltage at each via, its near field included)
from their currents. Port p has one branch per node (branch.Branches): V_p - v_c(r) = j w sum_s l_p[r, s] i_s over its
branches, V_p the voltage of its pads' tie, c(r) the column of node r; the node's barrel through the near plate
(Port.plate_l, ruling R4.6) is added on l_p's diagonal (R9.2). Rows map to columns by the node's (key, cavity), through
port_columns (R9.1), never by position. A port on its plate (Port.connection "on_plate", ports.py rule A) has l_p = 0
and plate_l 0: its tie is its pad nodes, W there the columns' own Z_v. A tied fallback (R4.2: l = [[MOUNTING_L]]
whatever the nodes) is one flat branch from the tie to the port's nodes joined, each node's plate_l in its own leg below
the join (R9.2): the same equation with l_p = MOUNTING_L 1 1^T + diag(plate_l). With W = Z_v[c, c] + j w blockdiag(l_p)
over all n_b branches, T (n_b, P) the 0/1 branch-to-port incidence and the port currents I = T^T i:

    [ W    -T ] [ i ]   [ 0 ]
    [ T^T   0 ] [ V ] = [ I ],      so  Z_board = (T^T W^-1 T)^-1,

one dense solve of that system per frequency with the P unit port currents as right-hand sides. An open port's branches
stay in W: its tie still joins its vias (current may enter it through one via and leave through another). Two ports
listing one node (R3.3) both end on its column, whose via carries the sum of their branch currents.

Path islands (z_board's `islands`: paths.find_islands' port islands, then find_bridges' bridges, build_system's order).
An island's entries are port columns (mesh.py: port_of len(ports) + its index). In general every branch runs from a
"from" (a port's tie, or a column) to a column: A (Vp, n_b), the branches' column incidence, has +1 at its to-column
and -1 at its from-column, and W = A^T Z_v A + Z_br. An island adds one branch per terminal (PathIsland: its ports'
ties, then entries[1:], referenced to entries[0]): port k's tie -> entries[0]'s column, and entry e's column ->
entries[0]'s column (+1 at entries[0], -1 at e: the island's own V_e - V_0 = sum_j Z_ej I_j, I_e the current into the
island at e and out at entries[0], is that branch's KVL). Z_br is block diagonal: the ports' j w (l_p + diag(plate_l))
and each island's z_island(f) + j w L_b over its terminals' branches, L_b its barrels (PathIsland.plate_l):
entries[0]'s carries every terminal's current (plate_l[0] 1 1^T), entry e's its own (plate_l[e] on its diagonal). T
keeps one +1 per tie branch (one per island port) and none on entry branches, and Z_board = (T^T W^-1 T)^-1 as above.
Without islands every branch is +1 at its node's column alone (selection-only incidence): W = Z_v[c, c] + j w L, the
system above, computed by the same arithmetic (to the bit). A bridge (ports ()) adds its entry branches alone:
branches, never a port. A reference-net island stamps as a rail one, its currents and voltages counted from the pad
(I' = -I, V' = -V: every entry has ViaNode.sign +1), so its tie's current is the port's.
- A port on two islands (one per net: a nodeless decap with a rail trace and a GND pour) has one tie branch through
  both blocks in series (its current is the port's in each), its incidence 1/2 at each island's entries[0] column:
  the odd mode of a current entering the rail plate at one point and leaving the reference plate at another (the
  even half, both plates' currents one way, is no cavity mode); where the two points coincide, the +1 of one column.
  Two tie branches would put the nets' paths in parallel. The two islands' shared return energy is counted once
  (paths.py, Pairs: R3.8).
- A port with via nodes of one net on an island of the other (ruling R8.2: paths.find_islands searches only the net
  with no node) has the same series tie through its node branches (its Branches: the vias of the nodes' net alone
  and the part's body strip, branch.port_branches) and the island: the island's port terminal carries the sum of the
  node branches' currents (M's row of the port: 1 under each of them), and each node branch's incidence is 1/2 at its
  own column and 1/2 at the island's entries[0] column, so the cavity sees 1/2 over the via columns (split as the
  branches split it) and 1/2 at the island. A mixed port whose branch fell back (branch._fallback: its geometry
  search failed or its l failed the checks) is a tied fallback at its nodes as any port's, not in series with its
  island: its terminal on the island is left open (the island's other terminals stay), with a CAUTION note. Any
  other port with nodes on an island raises (nodes of both nets, an island of the nodes' net, two islands, or no
  Branches).
- A nodeless port on an island (paths.find_islands; a port on two islands of one net raises) is kept with no node: its
  tie branch carries its Branches' body_h (the two-pad body strip, ruling R8.6 (b); none without Branches) and its
  local_h (ΔL of the local field solve, branch.local_branch: 0 unless corrected), in series with its islands. An entry
  with no column (left out of the mesh, which mesh.build_system noted) is left open with a note (CAUTION where every
  port of the island is a decap, else UNVALIDATED): its terminal goes, the island's block M^T Z M, M selecting the kept
  terminals; where entries[0] has none, the island is referenced to its first entry q with one (M's row of q: -1 under
  every kept terminal, so q's barrel carries the whole current and entries[0]'s none). An island with no entry in the
  mesh is left out with a note, and its ports with it. An island's port that is not in `ports` (or is left out) leaves
  its tie open.

Left out of Z_board, with a note (CAUTION for a decap: leaving it out is conservative; UNVALIDATED for a load or the
VRM): a port with no Branches (over no cavity, or no pad on the rail or its reference: find_ports noted it), a port with
no node (not locally connected: R3.4, R4.7), and a port none of whose nodes has a column (its vias left out of the
mesh, which mesh.build_system noted). A node with no column leaves its branch open: its row and column of l_p go, with
a note. `kept` lists the ports in Z_board (indices into `ports`); z_elements, z_in and effectiveness work on
[ports[i] for i in kept] (R9.3). The Branches' own fallback notes are the caller's to report, as find_ports' are.

Elements (z_elements, R9.3). Each decap part at its port (Port.ref): ESR + j w L_part esl_s + 1 / (j w C derate der_s).
The mounting is the port's branch network, so L_part is the body's ESL:
- a group with a body ESL, Decap.esl_body (the plane run gives one to every group with parts but a typed total:
  run._element_decaps, R12.6; a split group of decap_detect.decaps_with_mounting): that;
- a group whose ESL is still detect_decaps' default (ESL unconfirmed and equal to ESL_BY_PKG[package] + MOUNTING_L):
  the package's ESL, the flat MOUNTING_L dropped;
- any other ESL (an override's total ESL, "including mounting"): used whole, with a CAUTION note (spec §4.3: the via
  through the cavity may then be counted twice; conservative).
A group of n parts over r refs (an override's n) puts n / r parts at each of its ports, noted when n != r. A bank with
no part on the board (an override's bulk or VRM output caps, which have no position) is attached in parallel with the
VRM at the VRM port, noted; with no VRM port it is left out, noted. elements.z_vrm is the VRM's element; loads are open
(inf), as is a decap port with no group. element_notes gives the notes.

Attach (z_in, z_terminated). E: the ports with a finite element, the load excluded; Z_in = Z_LL - Z_LE (Z_EE +
Z_el)^-1 Z_EL (spec §4.4). Terminated: every port but the excited one in r_t; per 1 A into the excited port, the port
voltages are V_o = r_t (Z_oo + r_t)^-1 Z_oe and V_e = Z_in = Z_ee - Z_eo (Z_oo + r_t)^-1 Z_oe.

Currents (port_currents, column_currents: the plane map's, planemap.py). Per 1 A into the load with the elements
attached, the ports carry I = 1 at the load, I_E = -(Z_EE + Z_el)^-1 Z_EL, 0 at the open ports; column_currents splits
any port currents I over the branches with z_board's system ([0; I] on its right: the branch currents i, the port
voltages V = Z_board I) and sums them per via column by each branch's incidence (an island's entry branch +1 at
entries[0], -1 at its own entry; a series tie half at each end: a nodeless port's at each of its two islands'
entries[0], a mixed port's at its via columns, as its branches split it, and at its island's entries[0]), the
currents a direct solve of the planes takes.
element_currents sums the elements' currents per element (the VRM, each decap group, the plane capacitance taking the
rest of the 1 A): the run's shares (PdnResult.shares, pdn.run's share); z_group is a group alone (pdn.run's z_elem).

Effectiveness (spec §5.5), a row per decap port C against the load L:
- l_eff_h: Im(Z_LL - Z_LC - Z_CL + Z_CC) / w of the bare Z_board at F_LEFF = 1 MHz: the loop inductance from the load's
  pads to the part's (PIPro's effective capacitor loop inductance). Static regime: the plane capacitance cancels in
  it, the first resonance is far above, and the plates' resistance is its real part. None where that reactance is
  not positive: the plane capacitance cancels only between ports on one plane island; a part whose island has no
  conductive path to the load's in the plane model (e.g. it reaches the rail through traces) couples to the load
  only capacitively, and its loop is the islands' capacitances, not an inductance;
- dist_mm: between the two ports' Port.xy;
- share: |current through the part| per 1 A drawn at the load with every element attached, at f_cursor:
  |((Z_EE + Z_el)^-1 Z_EL)_C|. The elements' and the plane's currents add up to the 1 A as complex numbers, so the
  shares of parts that ring against each other can sum past 1;
- dz_removed_ohm: the change of the band's worst |Z_in| when the part is removed (open): max over the band of |Z_in|
  without it less max over the band of |Z_in| with it (positive: the part helps; final review I1). The band is the
  sweep up to f_max (the caller's mask over f). Removing a part moves the anti-resonances, so |Z_in| at one fixed
  frequency (the old reading at M1) can fall where the band's worst rises: every frequency of the band is evaluated,
  by a rank-1 update of M = Z_EE + Z_el per frequency: Z_in' = Z_in + (Z_LE M^-1)_C (M^-1 Z_EL)_C / (M^-1)_CC. None
  without a band.
A decap port with no element has share 0 and dz_removed_ohm 0. F_LEFF and f_cursor must be frequencies of f (to
F_RTOL): evaluate Z_board there and on the band (the modal model is cheap per frequency).

Units: SI (H, ohm, Hz, m); dist_mm in mm.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np
from scipy.linalg import block_diag

from ...notes import CAUTION, UNVALIDATED, Note
from ..decap_detect import ESL_BY_PKG, ESL_UNKNOWN_PKG, MOUNTING_L
from ..elements import Decap, Vrm, z_decap, z_vrm
from .branch import Branches
from .direct import RHS_BYTES
from .mesh import PlaneSystem
from .paths import PathIsland, z_island
from .ports import Port

F_LEFF = 1e6  # Hz: L_eff is read here (static regime)
F_RTOL = 1e-9  # a frequency effectiveness needs must be a frequency of the sweep to this relative tolerance
_PKG_ESL = sorted({*ESL_BY_PKG.values(), ESL_UNKNOWN_PKG})  # detect_decaps' body ESLs


def port_columns(sys: PlaneSystem) -> dict[tuple[str, int], int]:
    """(via key, cavity index) -> its column of the via-level Z of sys (the port columns, port_of >= 0: the ports'
    nodes and the path islands' entries; the first where two ports or islands list one node, R3.3): the map z_board
    takes a port's branch rows and an island's entries through (R9.1)."""
    cols: dict[tuple[str, int], int] = {}
    for j, (v, p) in enumerate(zip(sys.vias, sys.port_of)):
        if p >= 0:
            cols.setdefault((v.key, v.cavity), j)
    return cols


def _severity(port: Port) -> str:  # a decap left out is conservative; a load or the VRM is not (as find_ports)
    return CAUTION if port.kind == "decap" else UNVALIDATED


def _blocks(n: int, item_bytes: int) -> Iterator[slice]:
    """Slices of range(n) holding about RHS_BYTES of items of item_bytes each (at least one item)."""
    step = max(1, RHS_BYTES // max(1, item_bytes))
    for a in range(0, n, step):
        yield slice(a, min(a + step, n))


def _left_out(port: Port, why: str) -> Note:
    return Note(f"{port.ref} ({port.kind}) is left out of the plane model's port matrix: {why}", _severity(port))


@dataclass
class _Lift:
    """z_board's system (module docstring): per branch b its column incidence, w[b] at column c[b] plus v[b] at column
    x[b] (v 0: none), and its row of T."""
    kept: list[int]  # the ports in Z_board (indices into ports)
    notes: list[Note]  # on the ports left out, the branches left open, the islands' entries left open
    lmat: np.ndarray  # (n_b, n_b) H: the ports' l_p with their plate_l, the islands' barrels
    t: np.ndarray  # (n_b, P) 0/1: each tie branch to its port
    c: np.ndarray  # (n_b,) column of each branch's end (its node's; an island's reference entry's)
    w: np.ndarray | None  # (n_b,) its weight there; None: every branch 1 at c alone (no island: today's system)
    x: np.ndarray  # (n_b,) a second column (an entry branch's own entry; a series tie's other island's reference)
    v: np.ndarray  # (n_b,) its weight there (-1, 1/2; 0: none)
    stamps: list[tuple[np.ndarray, PathIsland, np.ndarray]]  # per island stamped: its branches, it, M (T, T')


def _island_severity(isl: PathIsland, ports: list[Port]) -> str:
    """CAUTION where every port of the island (of `ports`) is a decap (leaving its path open is conservative), else
    UNVALIDATED (a load's, the VRM's, a bridge's)."""
    kinds = [p.kind for p in ports if p.name in isl.ports]
    return CAUTION if isl.ports and kinds and all(k == "decap" for k in kinds) else UNVALIDATED


def _check_islands(ports: list[Port], islands: list[PathIsland]) -> dict[str, list[int]]:
    """Port name -> the islands it is on (indices into islands), each island checked against PathIsland's shapes; a
    port with via nodes on an island, or on two islands of one net, raises."""
    on: dict[str, list[int]] = {}
    for k, isl in enumerate(islands):
        n_t = len(isl.ports) + len(isl.entries) - 1
        if not isl.entries or len(isl.plate_l) != len(isl.entries):
            raise ValueError(f"z_board: path island {isl.key} has {len(isl.entries)} entries and "
                             f"{len(isl.plate_l)} plate_l")
        if np.shape(isl.r_dc) != (n_t, n_t) or np.shape(isl.l) != (n_t, n_t):
            raise ValueError(f"z_board: path island {isl.key} has r_dc {np.shape(isl.r_dc)} and l {np.shape(isl.l)} "
                             f"for {n_t} terminals")
        for name in isl.ports:
            on.setdefault(name, []).append(k)
    for port in ports:
        at = on.get(port.name, [])
        nets = {n.net for n in port.nodes}
        if at and port.nodes and (len(at) > 1 or len(nets) > 1 or islands[at[0]].net in nets):
            raise ValueError(f"z_board: port {port.name} has via nodes and is on path island "
                             f"{', '.join(islands[k].key for k in at)} (find_islands gives a port with nodes of one "
                             "net at most one island, of the other net)")
        if len(at) > 2 or len({islands[k].net for k in at}) < len(at):
            raise ValueError(f"z_board: port {port.name} is on path islands "
                             f"{', '.join(islands[k].key for k in at)}: at most one per net")
    return on


def _lift(ports: list[Port], branches: list[Branches | None], cols: dict[tuple[str, int], int],
          islands: list[PathIsland] = ()) -> _Lift:
    """z_board's system (module docstring): the kept ports (indices into ports) and the notes on what is left out,
    the branches' inductance with plate_l on its diagonal and the islands' barrels, T (n_b, P) the branch-to-port
    incidence, each branch's columns and weights, and each island's branches and terminal map."""
    if len(branches) != len(ports):
        raise ValueError(f"z_board: {len(branches)} branches for {len(ports)} ports")
    islands = list(islands)
    on = _check_islands(ports, islands)
    ref: list[int | None] = []  # per island: its reference entry (its first with a column), None: none
    for isl in islands:
        ref.append(next((q for q, n in enumerate(isl.entries) if (n.key, n.cavity) in cols), None))
    kept: list[int] = []
    notes: list[Note] = []
    col: list[int] = []  # per branch: its column (c)
    tie: list[int] = []  # per branch: its port's position in kept
    blocks: list[np.ndarray] = []  # per kept port: its l_p, plate_l on the diagonal
    tie_of: dict[str, list[int]] = {}  # island port name -> its tie branches (a mixed port's: its via branches)
    half: dict[int, int] = {}  # a series tie's branch -> the column of its other half (module docstring)
    for i, (port, br) in enumerate(zip(ports, branches)):
        if br is not None and br.port != port.name:
            raise ValueError(f"z_board: port {port.name} was given the branches of {br.port}")
        at = on.get(port.name, [])
        if at and port.nodes and br is None:
            raise ValueError(f"z_board: port {port.name} has via nodes and path island {islands[at[0]].key} "
                             "but no branches (port_branches gives a \"path\" port with nodes Branches)")
        if at and port.nodes and br.tied:  # a mixed port's fallback: a flat branch at its nodes, its island's tie open
            notes.append(Note(f"{port.ref} ({port.kind}): its branch to the planes fell back to the flat default: "
                              f"its path island {islands[at[0]].key} is left open (not in series with it)", CAUTION))
            at = []
        if at:
            if dead := [islands[k].key for k in at if ref[k] is None]:
                notes.append(_left_out(port, f"none of the entries of its path island {dead[0]} is in the plane "
                                             "mesh"))
                continue
            first = islands[at[0]].entries[ref[at[0]]]
            if not port.nodes:
                tie_of[port.name] = [len(col)]
                col.append(cols[(first.key, first.cavity)])
                if len(at) == 2:
                    second = islands[at[1]].entries[ref[at[1]]]
                    half[len(col) - 1] = cols[(second.key, second.cavity)]
                tie.append(len(kept))
                blocks.append(np.full((1, 1), 0.0 if br is None else br.body_h + br.local_h))  # R8.6 (b), its ΔL
                kept.append(i)
                continue
        if br is None:
            notes.append(_left_out(port, "no branch to the planes (over no cavity, or no pad on the rail or its "
                                         "reference)"))
            continue
        if not port.nodes:
            notes.append(_left_out(port, "no via from its pads reaches a cavity (not locally connected)"))
            continue
        k = len(port.nodes)
        if len(port.plate_l) != k or (not br.tied and br.l.shape != (k, k)):
            raise ValueError(f"z_board: port {port.name} has {k} nodes, {len(port.plate_l)} plate_l and a "
                             f"{br.l.shape} branch matrix")
        rows = [r for r, n in enumerate(port.nodes) if (n.key, n.cavity) in cols]
        if not rows:
            notes.append(_left_out(port, "none of its vias is in the plane mesh"))
            continue
        notes += [Note(f"{port.ref} ({port.kind}): via {n.key} is not in the plane mesh: its branch is left open",
                       _severity(port)) for r, n in enumerate(port.nodes) if r not in rows]
        m = len(rows)
        lp = np.full((m, m), br.l[0, 0]) if br.tied else br.l[np.ix_(rows, rows)]
        blocks.append(lp + np.diag([port.plate_l[r] for r in rows]))
        if at:  # a mixed port: its via branches are its series tie, each half at its via, half at the island
            tie_of[port.name] = list(range(len(col), len(col) + m))
            half.update((b, cols[(first.key, first.cavity)]) for b in tie_of[port.name])
        col += [cols[(port.nodes[r].key, port.nodes[r].cavity)] for r in rows]
        tie += [len(kept)] * m
        kept.append(i)
    n_ties = len(col)
    t = np.zeros((n_ties, len(kept)))
    t[np.arange(n_ties), tie] = 1.0
    lmat = block_diag(*blocks) if blocks else np.zeros((0, 0))
    if not islands:
        return _Lift(kept, notes, lmat, t, np.asarray(col, dtype=np.int64), None, np.zeros(0, dtype=np.int64),
                     np.zeros(0), [])

    w, x, v = [1.0] * n_ties, list(col), [0.0] * n_ties
    for b, other in half.items():
        w[b], x[b], v[b] = 0.5, other, 0.5
    stamps: list[tuple[np.ndarray, PathIsland, np.ndarray]] = []
    for isl, q in zip(islands, ref):
        if q is None:
            notes.append(Note(f"path island {isl.key}: none of its entries is in the plane mesh: left out",
                              _island_severity(isl, ports)))
            continue
        n_p = len(isl.ports)
        has = [(n.key, n.cavity) in cols for n in isl.entries]
        notes += [Note(f"path island {isl.key}: entry {n.key} is not in the plane mesh: left open (the island's "
                       "current leaves through its other entries)", _island_severity(isl, ports))
                  for n, h in zip(isl.entries, has) if not h]
        c_ref = cols[(isl.entries[q].key, isl.entries[q].cavity)]
        idx: list[int] = []  # the branch of each kept terminal
        rows: list[int] = []  # its row among the island's terminals (ties, then entries[1:])
        for r, name in enumerate(isl.ports):
            if name in tie_of:  # a mixed port's terminal current is the sum of its via branches'
                idx += tie_of[name]
                rows += [r] * len(tie_of[name])
        for e in range(1, len(isl.entries)):
            if has[e] and e != q:
                idx.append(len(w))
                rows.append(n_p + e - 1)
                n = isl.entries[e]
                w.append(1.0)
                col.append(c_ref)
                x.append(cols[(n.key, n.cavity)])
                v.append(-1.0)
        if not idx:
            continue
        m = np.zeros((n_p + len(isl.entries) - 1, len(idx)))
        m[rows, np.arange(len(idx))] = 1.0
        if q:  # entries[0] left open: the current leaves through entries[q], the island re-referenced to it
            m[n_p + q - 1] = -1.0
        stamps.append((np.asarray(idx, dtype=np.int64), isl, m))
    nb = len(col)
    big = np.zeros((nb, nb))
    big[:n_ties, :n_ties] = lmat
    for idx, isl, m in stamps:
        barrels = isl.plate_l[0] * np.ones((m.shape[0], m.shape[0]))  # entries[0]'s: every terminal's current
        n_p = len(isl.ports)
        barrels[np.arange(n_p, m.shape[0]), np.arange(n_p, m.shape[0])] += np.asarray(isl.plate_l[1:])
        big[np.ix_(idx, idx)] += m.T @ barrels @ m
    t_all = np.zeros((nb, len(kept)))
    t_all[:n_ties] = t
    return _Lift(kept, notes, big, t_all, np.asarray(col, dtype=np.int64), np.asarray(w),
                 np.asarray(x, dtype=np.int64), np.asarray(v), stamps)


def _system(z_vias: np.ndarray, f: np.ndarray, lift: _Lift) -> np.ndarray:
    """z_board's matrix [[W, -T], [T^T, 0]] (F, n_b + P, n_b + P) at the frequencies f: W = A^T Z_v A + Z_br, A the
    branches' column incidence (Z_v[c, c] alone without islands), Z_br = j w L plus each island's terminal block."""
    t, c = lift.t, lift.c
    nb, p = t.shape
    jw = 2j * math.pi * f[:, None, None]
    a = np.zeros((len(f), nb + p, nb + p), dtype=np.complex128)
    if lift.w is None:
        a[:, :nb, :nb] = z_vias[:, c[:, None], c] + jw * lift.lmat
    else:  # A^T Z_v A with A = w at c (+ v at x): the second columns' terms only over the branches that have one
        w = lift.w
        s = np.flatnonzero(lift.v)
        x, v = lift.x[s], lift.v[s]
        blk = a[:, :nb, :nb]
        blk[...] = z_vias[:, c[:, None], c] * np.outer(w, w)
        blk[:, :, s] += z_vias[:, c[:, None], x] * np.outer(w, v)
        blk[:, s, :] += z_vias[:, x[:, None], c] * np.outer(v, w)
        blk[:, s[:, None], s] += z_vias[:, x[:, None], x] * np.outer(v, v)
        blk += jw * lift.lmat
        for idx, isl, m in lift.stamps:
            a[:, idx[:, None], idx] += np.einsum("ia,fij,jb->fab", m, z_island(isl, f), m)
    a[:, :nb, nb:] = -t
    a[:, nb:, :nb] = t.T
    return a


def z_board(z_vias: np.ndarray, f: np.ndarray, ports: list[Port], branches: list[Branches | None],
            cols: dict[tuple[str, int], int], islands: list[PathIsland] = ()
            ) -> tuple[np.ndarray, list[int], list[Note]]:
    """(Z_board (F, P, P) at the pad ports, kept, notes): the via-level Z (F, Vp, Vp) at the frequencies f (Hz) lifted
    through each port's branch network (`branches[i]` of `ports[i]`, port_branches; rows to columns by `cols`,
    port_columns) and the path islands (paths.find_islands' port islands, then find_bridges' bridges; their entries
    columns of the same Z); P = len(kept), kept the indices into ports of the ports in it (module docstring)."""
    z_vias = np.asarray(z_vias)
    f = np.atleast_1d(np.asarray(f, dtype=np.float64))
    if z_vias.ndim != 3 or z_vias.shape[1] != z_vias.shape[2]:
        raise ValueError(f"z_board: the via-level Z must be (F, Vp, Vp), got {z_vias.shape}")
    if len(f) != len(z_vias):
        raise ValueError(f"z_board: {len(f)} frequencies for {len(z_vias)} via-level matrices")
    if not (f > 0).all():
        raise ValueError("z_board: frequencies must be > 0 Hz")
    lift = _lift(ports, branches, cols, islands)
    nb, p = lift.t.shape
    out = np.zeros((len(f), p, p), dtype=np.complex128)
    if not p:
        return out, lift.kept, lift.notes
    n = nb + p
    for fs in _blocks(len(f), 16 * n * (n + p)):
        rhs = np.zeros((len(f[fs]), n, p), dtype=np.complex128)
        rhs[:, nb:] = np.eye(p)
        out[fs] = np.linalg.solve(_system(z_vias[fs], f[fs], lift), rhs)[:, nb:]
    return out, lift.kept, lift.notes


def column_currents(z_vias: np.ndarray, f: float, ports: list[Port], branches: list[Branches | None],
                    cols: dict[tuple[str, int], int], i_port: np.ndarray, islands: list[PathIsland] = ()
                    ) -> tuple[np.ndarray, np.ndarray]:
    """(i (Vp,), V (P,)) at one frequency f (Hz) for the port currents i_port (P,, into the board at the kept ports,
    z_board's order): each port's current split over its branches as z_board's network splits it (its system with
    [0; I] on the right), each branch's current put on its columns by its incidence (an island's entry branch +1 at
    its reference entry, -1 at its own; a series tie half at each end: a nodeless port's at each of its two islands'
    reference, a mixed port's at its via columns, as its branches split it, and at its island's reference) and summed
    per via column of z_vias (Vp, Vp) (a column with no branch carries none); V the port voltages, Z_board I. ports,
    branches, cols and islands as z_board."""
    z_vias = np.asarray(z_vias)
    if z_vias.ndim != 2 or z_vias.shape[0] != z_vias.shape[1]:
        raise ValueError(f"column_currents: the via-level Z must be (Vp, Vp), got {z_vias.shape}")
    if not f > 0:
        raise ValueError(f"column_currents: frequency must be > 0 Hz, got {f!r}")
    lift = _lift(ports, branches, cols, islands)
    nb, p = lift.t.shape
    i_port = np.asarray(i_port, dtype=np.complex128)
    if i_port.shape != (p,):
        raise ValueError(f"column_currents: {i_port.shape} port currents for {p} ports in Z_board")
    rhs = np.zeros(nb + p, dtype=np.complex128)
    rhs[nb:] = i_port
    x = np.linalg.solve(_system(z_vias[None], np.array([float(f)]), lift)[0], rhs)
    i = np.zeros(len(z_vias), dtype=np.complex128)
    if lift.w is None:
        np.add.at(i, lift.c, x[:nb])
    else:
        np.add.at(i, lift.c, lift.w * x[:nb])
        np.add.at(i, lift.x, lift.v * x[:nb])
    return i, x[nb:]


def _part_esl(d: Decap) -> tuple[float, bool]:
    """(the ESL of one part's element, whether it is a total ESL used whole) (module docstring)."""
    if d.esl_body is not None:
        return d.esl_body, False
    if "esl" in d.unconfirmed_fields:  # still detect_decaps' default: the package's ESL + MOUNTING_L
        for body in _PKG_ESL:
            if math.isclose(d.esl, body + MOUNTING_L, rel_tol=1e-9):
                return body, False
    return d.esl, True


def z_elements(f: np.ndarray, ports: list[Port], decaps: list[Decap], vrm: Vrm, esl_s: float = 1.0,
               der_s: float = 1.0) -> np.ndarray:
    """(F, P) complex: the element at each port of `ports` (the kept ones) at the frequencies f (Hz, > 0): each decap
    part's (body ESL x esl_s, C x derate x der_s), the VRM with the banks that have no part, inf (open) for loads and
    for decap ports with no group (module docstring)."""
    f = np.atleast_1d(np.asarray(f, dtype=np.float64))
    w = 2 * np.pi * f
    part: dict[str, np.ndarray] = {}  # ref -> the element at its port
    for d in decaps:
        if not d.refs:
            continue
        esl, _ = _part_esl(d)
        one = d.esr + 1j * w * esl * esl_s + 1.0 / (1j * w * d.c * d.derate * der_s)
        at = one * (len(d.refs) / d.n) if d.n > 0 else np.full(len(f), np.inf, dtype=np.complex128)
        part.update((ref, at) for ref in d.refs)
    out = np.full((len(f), len(ports)), np.inf, dtype=np.complex128)
    vrm_at = next((p for p, port in enumerate(ports) if port.kind == "vrm"), None)
    for p, port in enumerate(ports):
        if port.kind == "decap" and port.ref in part:
            out[:, p] = part[port.ref]
    if vrm_at is not None:
        y = 1.0 / z_vrm(vrm, f)
        for d in decaps:
            if not d.refs and d.n > 0:
                y = y + 1.0 / z_decap(d, f, esl_s, der_s)
        out[:, vrm_at] = 1.0 / y
    return out


def element_notes(ports: list[Port], decaps: list[Decap]) -> list[Note]:
    """The notes of z_elements on these ports (the kept ones) and decap groups: a total ESL used whole, a count n
    other than the parts on the board, a bank with no part attached at the VRM port or left out. A group none of whose
    parts has a port is not noted here (z_board and find_ports noted its ports)."""
    notes: list[Note] = []
    decap_refs = {p.ref for p in ports if p.kind == "decap"}
    vrm_port = next((p for p in ports if p.kind == "vrm"), None)
    for d in decaps:
        if not d.refs:
            if d.n <= 0:
                continue
            notes.append(Note(f"{d.name} has no part on the board: attached at the VRM port {vrm_port.ref}", CAUTION)
                         if vrm_port is not None else
                         Note(f"{d.name} has no part on the board and the rail has no VRM port: left out of the plane "
                              "model", CAUTION))
            continue
        if not decap_refs.intersection(d.refs):
            continue
        esl, whole = _part_esl(d)
        if whole:
            notes.append(Note(f"{d.name}: ESL {esl * 1e12:.0f} pH used whole per part: it includes a mounting that the "
                              "port's branch network adds again (the via through the cavity may be counted twice; "
                              "conservative)", CAUTION))
        if d.n != len(d.refs):
            notes.append(Note(f"{d.name}: n = {d.n} overrides the {len(d.refs)} parts on the board: each part's port "
                              f"carries {d.n / len(d.refs):.3g} parts", CAUTION))
    return notes


def _check(zb: np.ndarray, port: int, z_el: np.ndarray | None = None) -> None:
    if zb.ndim != 3 or zb.shape[1] != zb.shape[2]:
        raise ValueError(f"Z_board must be (F, P, P), got {zb.shape}")
    if z_el is not None and z_el.shape != zb.shape[:2]:
        raise ValueError(f"the elements are {z_el.shape}, Z_board {zb.shape}: one per port and frequency")
    if not 0 <= port < zb.shape[1]:
        raise ValueError(f"port index {port} out of range for {zb.shape[1]} ports")


def _attached(z_el: np.ndarray, load: int) -> np.ndarray:
    """E: the ports whose element is finite at every frequency, the load excluded."""
    fin = np.isfinite(z_el)
    every = fin.all(axis=0)
    if (fin.any(axis=0) & ~every).any():
        raise ValueError("an element is open at some frequencies only")
    e = np.flatnonzero(every)
    return e[e != load]


def _attach(zb: np.ndarray, z_e: np.ndarray, port: int, e: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(Z_in (F,), x (F, |E|)) at `port` with the elements z_e (F, |E|) at the ports e: x = (Z_EE + Z_el)^-1 Z_E,port
    (the elements' currents per 1 A into the port) and Z_in = Z_port,port - Z_port,E x."""
    zin = zb[:, port, port].copy()
    x = np.zeros((len(zb), len(e)), dtype=np.complex128)
    if not len(e):
        return zin, x
    eye = np.eye(len(e))
    for fs in _blocks(len(zb), 16 * len(e) * (len(e) + 2)):
        m = zb[fs][:, e[:, None], e] + z_e[fs][:, :, None] * eye
        x[fs] = np.linalg.solve(m, zb[fs][:, e, port, None])[..., 0]
        zin[fs] -= np.einsum("fe,fe->f", zb[fs][:, port, e], x[fs])
    return zin, x


def z_in(zb: np.ndarray, z_el: np.ndarray, load: int) -> np.ndarray:
    """(F,) Z_in at port `load` with the elements z_el (F, P; inf: open) attached: Z_LL - Z_LE (Z_EE + Z_el)^-1 Z_EL,
    E the ports with a finite element other than the load (spec §4.4)."""
    zb, z_el = np.asarray(zb), np.asarray(z_el)
    _check(zb, load, z_el)
    e = _attached(z_el, load)
    return _attach(zb, z_el[:, e], load, e)[0]


def port_currents(zb: np.ndarray, z_el: np.ndarray, load: int) -> np.ndarray:
    """(F, P) the currents into the board at every port per 1 A into port `load` with the elements z_el (F, P; inf:
    open) attached: 1 at the load, I_E = -(Z_EE + Z_el)^-1 Z_EL at the ports with an element (each element's voltage is
    then -Z_el I_E), 0 at the open ones (the other loads). Z_board I is the port voltages, Z_in at the load."""
    zb, z_el = np.asarray(zb), np.asarray(z_el)
    _check(zb, load, z_el)
    e = _attached(z_el, load)
    _, x = _attach(zb, z_el[:, e], load, e)
    out = np.zeros(zb.shape[:2], dtype=np.complex128)
    out[:, load] = 1.0
    out[:, e] = -x
    return out


def element_currents(i_port: np.ndarray, z_el: np.ndarray, f: np.ndarray, ports: list[Port], decaps: list[Decap],
                     vrm: Vrm) -> dict[str, np.ndarray]:
    """(F,) complex per element: the current through it per 1 A into the load, from port_currents' i_port (F, P) with
    the nominal elements z_el (z_elements on `ports`) attached: "VRM", each decap group by name (the sum over its
    parts' ports; zero with none in `ports`), then "Plane C", the rest of the 1 A (the current through the planes'
    capacitance; the other loads are open), so they sum to 1 as pdn.planemap.current_shares' do. The VRM and the
    banks with no part share the VRM port's current as their admittances do."""
    f = np.atleast_1d(np.asarray(f, dtype=np.float64))
    out = -np.asarray(i_port)  # through each port's element, out of the board
    zero = np.zeros(len(f), dtype=np.complex128)
    vrm_at = next((p for p, port in enumerate(ports) if port.kind == "vrm"), None)
    shares = {"VRM": zero if vrm_at is None else out[:, vrm_at] * z_el[:, vrm_at] / z_vrm(vrm, f)}
    for d in decaps:
        if d.refs:
            at = [p for p, port in enumerate(ports) if port.kind == "decap" and port.ref in d.refs]
            shares[d.name] = out[:, at].sum(axis=1) if at else zero
        elif vrm_at is not None and d.n > 0:
            shares[d.name] = out[:, vrm_at] * z_el[:, vrm_at] / z_decap(d, f)
        else:
            shares[d.name] = zero
    shares["Plane C"] = 1.0 - sum(shares.values())
    return shares


def z_group(d: Decap, f: np.ndarray) -> np.ndarray:
    """(F,) decap group d alone as the plane model attaches it, nominal: its n parts in parallel, each part's element
    as z_elements builds it (the part's ESL by the module docstring's rule); a bank with no part on the board as
    elements.z_decap (z_elements attaches it so, at the VRM port)."""
    f = np.atleast_1d(np.asarray(f, dtype=np.float64))
    if not d.refs:
        return z_decap(d, f)
    if d.n <= 0:
        return np.full(len(f), np.inf, dtype=np.complex128)
    w = 2 * np.pi * f
    esl, _ = _part_esl(d)
    return (d.esr + 1j * w * esl + 1.0 / (1j * w * d.c * d.derate)) / d.n


def z_terminated(zb: np.ndarray, r_t: float, excite: int) -> tuple[np.ndarray, np.ndarray]:
    """((F,) Z_in at port `excite` with every other port terminated in r_t (ohm), (F, P) the port voltages per 1 A
    into `excite`: column excite is Z_in, the others V_o = -r_t I_o)."""
    zb = np.asarray(zb)
    _check(zb, excite)
    if not (math.isfinite(r_t) and r_t >= 0):
        raise ValueError(f"z_terminated: r_t must be a finite resistance >= 0, got {r_t!r}")
    o = np.array([p for p in range(zb.shape[1]) if p != excite], dtype=np.int64)
    zin, x = _attach(zb, np.full((len(zb), len(o)), r_t, dtype=np.complex128), excite, o)
    v = np.empty(zb.shape[:2], dtype=np.complex128)
    v[:, excite] = zin
    v[:, o] = r_t * x
    return zin, v


def _at(f: np.ndarray, at: float, what: str) -> int:
    """The index of frequency `at` in f (to F_RTOL), else ValueError naming `what`."""
    i = int(np.argmin(np.abs(np.log(f / at)))) if at > 0 else 0
    if not (at > 0 and abs(f[i] / at - 1) <= F_RTOL):
        raise ValueError(f"effectiveness: {what} ({at:.6g} Hz) is not a frequency of the sweep: evaluate Z_board there")
    return i


def _removed(z: np.ndarray, z_e: np.ndarray, load: int, e: np.ndarray) -> np.ndarray:
    """(|E|,) over the frequencies of z (F, P, P) and z_e (F, |E|): the worst |Z_in| with each element of E removed
    (open) less the worst |Z_in| with every element, by rank-1 updates of M^-1, M = Z_EE + Z_el, per frequency
    (module docstring)."""
    if not len(e):
        return np.zeros(0)
    worst, worst_without = 0.0, np.zeros(len(e))
    eye = np.eye(len(e))
    for fs in _blocks(len(z), 16 * len(e) * (len(e) + 3)):
        m_inv = np.linalg.inv(z[fs][:, e[:, None], e] + z_e[fs][:, :, None] * eye)
        x = np.einsum("fij,fj->fi", m_inv, z[fs][:, e, load])
        y = np.einsum("fj,fji->fi", z[fs][:, load, e], m_inv)
        zin = z[fs][:, load, load] - np.einsum("fe,fe->f", z[fs][:, load, e], x)
        without = zin[:, None] + y * x / np.diagonal(m_inv, axis1=1, axis2=2)
        worst = max(worst, float(np.abs(zin).max()))
        worst_without = np.maximum(worst_without, np.abs(without).max(axis=0))
    return worst_without - worst


def effectiveness(zb: np.ndarray, z_el: np.ndarray, f: np.ndarray, load: int, ports: list[Port], f_cursor: float,
                  band: np.ndarray | None) -> list[dict]:
    """Per decap port of `ports` (the kept ones, Z_board's order), in that order: {"ref", "dist_mm", "l_eff_h",
    "share", "dz_removed_ohm"} against port `load`: L_eff at F_LEFF (None where the loop reactance there is not
    positive: capacitive coupling only, the part's plane island has no conductive path to the load in the plane
    model), the share at f_cursor, the change of the band's worst |Z_in| with the part removed (None when band is
    None) (module docstring). zb (F, P, P) and z_el (F, P) are at the frequencies f (Hz), which must include F_LEFF
    and f_cursor; band (F,) bool marks the band's frequencies (the sweep up to f_max), at least one."""
    zb, z_el = np.asarray(zb), np.asarray(z_el)
    f = np.atleast_1d(np.asarray(f, dtype=np.float64))
    _check(zb, load, z_el)
    if len(f) != len(zb) or len(ports) != zb.shape[1]:
        raise ValueError(f"effectiveness: {len(f)} frequencies and {len(ports)} ports for Z_board {zb.shape}")
    i1 = _at(f, F_LEFF, "1 MHz (L_eff)")
    ic = _at(f, f_cursor, "the cursor")
    if band is not None:
        band = np.asarray(band)
        if band.shape != f.shape or band.dtype != bool or not band.any():
            raise ValueError(f"effectiveness: the band must mark at least one of the {len(f)} frequencies (a bool "
                             f"mask), got {band.dtype} {band.shape}")
    e = _attached(z_el, load)
    where = {int(c): k for k, c in enumerate(e)}
    _, x = _attach(zb[ic:ic + 1], z_el[ic:ic + 1, e], load, e)
    dz = None if band is None else _removed(zb[band], z_el[band][:, e], load, e)
    z1, w1 = zb[i1], 2 * math.pi * f[i1]
    x0, y0 = ports[load].xy
    rows = []
    for p, port in enumerate(ports):
        if port.kind != "decap" or p == load:
            continue
        k = where.get(p)
        loop = float((z1[load, load] - z1[load, p] - z1[p, load] + z1[p, p]).imag / w1)
        rows.append({"ref": port.ref,
                     "dist_mm": math.hypot(port.xy[0] - x0, port.xy[1] - y0) * 1e3,
                     "l_eff_h": loop if loop > 0 else None,  # not positive: capacitive coupling only
                     "share": 0.0 if k is None else float(abs(x[0, k])),
                     "dz_removed_ohm": None if dz is None else (0.0 if k is None else float(dz[k]))})
    return rows
