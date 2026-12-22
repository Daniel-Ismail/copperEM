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
voltages V = Z_board I) and sums them per via column, the currents a direct solve of the planes takes.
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

import numpy as np
from scipy.linalg import block_diag

from ...notes import CAUTION, UNVALIDATED, Note
from ..decap_detect import ESL_BY_PKG, ESL_UNKNOWN_PKG, MOUNTING_L
from ..elements import Decap, Vrm, z_decap, z_vrm
from .branch import Branches
from .direct import RHS_BYTES
from .mesh import PlaneSystem
from .ports import Port

F_LEFF = 1e6  # Hz: L_eff is read here (static regime)
F_RTOL = 1e-9  # a frequency effectiveness needs must be a frequency of the sweep to this relative tolerance
_PKG_ESL = sorted({*ESL_BY_PKG.values(), ESL_UNKNOWN_PKG})  # detect_decaps' body ESLs


def port_columns(sys: PlaneSystem) -> dict[tuple[str, int], int]:
    """(via key, cavity index) -> its column of the via-level Z of sys (the port columns, port_of >= 0; the first
    where two ports list one node, R3.3): the map z_board takes a port's branch rows through (R9.1)."""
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


def _lift(ports: list[Port], branches: list[Branches | None], cols: dict[tuple[str, int], int]
          ) -> tuple[list[int], list[Note], np.ndarray, np.ndarray, np.ndarray]:
    """(kept, notes, L, T, c) of z_board's system (module docstring): the kept ports (indices into ports) and the
    notes on those left out, the branches' inductance blockdiag(l_p) (n_b, n_b) with plate_l on its diagonal, T
    (n_b, P) the branch-to-port incidence, c (n_b,) each branch's via column."""
    if len(branches) != len(ports):
        raise ValueError(f"z_board: {len(branches)} branches for {len(ports)} ports")
    kept: list[int] = []
    notes: list[Note] = []
    col: list[int] = []  # per branch: its column
    tie: list[int] = []  # per branch: its port's position in kept
    blocks: list[np.ndarray] = []  # per kept port: its l_p, plate_l on the diagonal
    for i, (port, br) in enumerate(zip(ports, branches)):
        if br is None:
            notes.append(_left_out(port, "no branch to the planes (over no cavity, or no pad on the rail or its "
                                         "reference)"))
            continue
        if br.port != port.name:
            raise ValueError(f"z_board: port {port.name} was given the branches of {br.port}")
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
        col += [cols[(port.nodes[r].key, port.nodes[r].cavity)] for r in rows]
        tie += [len(kept)] * m
        kept.append(i)
    t = np.zeros((len(col), len(kept)))
    t[np.arange(len(col)), tie] = 1.0
    return kept, notes, block_diag(*blocks) if blocks else np.zeros((0, 0)), t, np.asarray(col, dtype=np.int64)


def _system(z_vias: np.ndarray, f: np.ndarray, lmat: np.ndarray, t: np.ndarray, c: np.ndarray) -> np.ndarray:
    """z_board's matrix [[W, -T], [T^T, 0]] (F, n_b + P, n_b + P) at the frequencies f, W = Z_v[c, c] + j w L."""
    nb, p = t.shape
    jw = 2j * math.pi * f[:, None, None]
    a = np.zeros((len(f), nb + p, nb + p), dtype=np.complex128)
    a[:, :nb, :nb] = z_vias[:, c[:, None], c] + jw * lmat
    a[:, :nb, nb:] = -t
    a[:, nb:, :nb] = t.T
    return a


def z_board(z_vias: np.ndarray, f: np.ndarray, ports: list[Port], branches: list[Branches | None],
            cols: dict[tuple[str, int], int]) -> tuple[np.ndarray, list[int], list[Note]]:
    """(Z_board (F, P, P) at the pad ports, kept, notes): the via-level Z (F, Vp, Vp) at the frequencies f (Hz) lifted
    through each port's branch network (`branches[i]` of `ports[i]`, port_branches; rows to columns by `cols`,
    port_columns); P = len(kept), kept the indices into ports of the ports in it (module docstring)."""
    z_vias = np.asarray(z_vias)
    f = np.atleast_1d(np.asarray(f, dtype=np.float64))
    if z_vias.ndim != 3 or z_vias.shape[1] != z_vias.shape[2]:
        raise ValueError(f"z_board: the via-level Z must be (F, Vp, Vp), got {z_vias.shape}")
    if len(f) != len(z_vias):
        raise ValueError(f"z_board: {len(f)} frequencies for {len(z_vias)} via-level matrices")
    if not (f > 0).all():
        raise ValueError("z_board: frequencies must be > 0 Hz")
    kept, notes, lmat, t, c = _lift(ports, branches, cols)
    nb, p = t.shape
    out = np.zeros((len(f), p, p), dtype=np.complex128)
    if not p:
        return out, kept, notes
    n = nb + p
    for fs in _blocks(len(f), 16 * n * (n + p)):
        rhs = np.zeros((len(f[fs]), n, p), dtype=np.complex128)
        rhs[:, nb:] = np.eye(p)
        out[fs] = np.linalg.solve(_system(z_vias[fs], f[fs], lmat, t, c), rhs)[:, nb:]
    return out, kept, notes


def column_currents(z_vias: np.ndarray, f: float, ports: list[Port], branches: list[Branches | None],
                    cols: dict[tuple[str, int], int], i_port: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(i (Vp,), V (P,)) at one frequency f (Hz) for the port currents i_port (P,, into the board at the kept ports,
    z_board's order): each port's current split over its branches as z_board's network splits it (its system with
    [0; I] on the right), summed per via column of z_vias (Vp, Vp) (a column with no branch carries none); V the port
    voltages, Z_board I. ports, branches and cols as z_board."""
    z_vias = np.asarray(z_vias)
    if z_vias.ndim != 2 or z_vias.shape[0] != z_vias.shape[1]:
        raise ValueError(f"column_currents: the via-level Z must be (Vp, Vp), got {z_vias.shape}")
    if not f > 0:
        raise ValueError(f"column_currents: frequency must be > 0 Hz, got {f!r}")
    _, _, lmat, t, c = _lift(ports, branches, cols)
    nb, p = t.shape
    i_port = np.asarray(i_port, dtype=np.complex128)
    if i_port.shape != (p,):
        raise ValueError(f"column_currents: {i_port.shape} port currents for {p} ports in Z_board")
    rhs = np.zeros(nb + p, dtype=np.complex128)
    rhs[nb:] = i_port
    x = np.linalg.solve(_system(z_vias[None], np.array([float(f)]), lmat, t, c)[0], rhs)
    i = np.zeros(len(z_vias), dtype=np.complex128)
    np.add.at(i, c, x[:nb])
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
