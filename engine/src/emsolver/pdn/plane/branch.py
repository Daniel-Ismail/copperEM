"""Branch network of a plane-model port: from its pads down to the near plate of the cavity its current enters
(spec §4.3), as a loop inductance matrix over its attached vias. The generalised, multi-pin mount_inductance with
the via closed in the near plate.

A port's nodes are all in one cavity c (ports.py: its current enters the planes in the first cavity it crosses).
Seen from the mounting layer `side` (Port.layer), c has a near plate N and a far plate F:
- Attached branches: the port's nodes (Port.nodes: same keys, same order), the vias and plated holes of F's net that
  the mounting search finds from the pads of that net (mounting._pad_mount, group_max None, as find_ports). Each
  runs from its pad along its escape and down its barrel to N. The barrel from N to F is the plane model's
  near-field term (§5.3), not a branch's.
- Return branches: the vias and plated holes of N's net that the same search finds from the pads of N's net toward
  N and that N's fill reaches (within the via's pad radius, as find_ports' attachment test); a pad on N itself (the
  part sits on the plate) is its own branch (radius half its width). A via found from two pads is one branch (the
  first pad's); same-net targets within one barrel radius of each other are one (shortest escape kept, as
  mounting._merge_coincident). Below N a return via that goes on to other plates of its net joins plates (a
  ports.Stitch), not part of the pad loop: with GND In1, VDD In2, GND In3 a top decap is one branch, its VDD via
  into In1/In2, and its GND via is the return to In1 here.
- Partial inductances. Via segments as mounting._via_network at h_v = Stackup.z_between(side, N): P_ab =
  -(mu0 h_v / 2 pi) ln d_ab, d_aa = r_a (barrel radius), d_ab = max(centre distance, r_a, r_b). Microstrip terms
  (mounting.microstrip_l_per_m) at the surface height h_s: each branch's own escape L'(w_esc, h_s) * escape on its
  diagonal (w_esc: the narrowest trace to its pad's nearest target, PadMount.escape_width_m), and each pad's run from
  its centre to where its escape leaves it, L'(pad width, h_s) * run, on the block of the branches that leave that
  pad (pad width: across the pad-to-pad axis of a two-pad part, as mount_geometry; else the pad's smaller side,
  mounting._pad_mount). A two-pad part (one pad on each net) adds its body, L'(narrower pad width, h_s) * pad
  pitch, to every entry, as mount_inductance. A multi-pin part (IC, VRM, more than two pads) has no body strip: pin
  to pin is its package, a short at board level (§4.2). h_s = Stackup.z_between(side, N) (z_between(side, F) for a
  part on N itself: mount_inductance's rule).
- Two-pad parts, drawn as the copper is (ruling R20.5, FastHenry on the physical copper: validation/
  test_plane_mount.py "phys_cases"). Their strips run from pad to pad and on to the via centres, so they already hold
  the loop down to N, the flux of the via segments' common loop: l less c 1 1^T, c that loop (the bare via segments
  with every node tied, _common_loop). With one via per pad this is l at h_v = 0; with several the via-to-via partials
  stay (a pad's vias with no escape are not one conductor, l stays positive definite). A pad's run is only its part
  beyond the body (mounting._run_out_m: none for an escape that leaves the pad sideways or toward the body), and
  each escape ends half a barrel radius short of its via's centre (mounting.escape_strip_m). mount_inductance's near
  closure draws the same. A multi-pin part keeps the via segments (between its ideal ties they are its loop).
- Ties: the attached branches meet at the port's pads of F's net and end at separate cavity nodes; the return
  branches are tied at both ends (the pads of N's net; the plate N).

The matrix. l (k x k, k = len(Port.nodes)): V_tie - V_node_i = j omega sum_j l[i, j] i_j, with V_tie the attached
pads' voltage against the return pads', V_node_i that of node i's barrel at N against N, i_j the current down
attached branch j and the total returning up the return branches. It is the Schur complement of the partial-
inductance system P = [[A, B], [B^T, C]] (attached, return): the return currents u (1^T u = 1^T i) and their drop v
solve [[C, 1], [1^T, 0]] [u; v] = [B^T i; 1^T i], and l = A - B U - 1 v^T (less the common loop for a two-pad part).
With every node tied, 1 / (1^T l^-1 1), a two-pad part's is mount_inductance(..., closure="near") of the same
geometry. On a bottom-side part the attached vias are the
reference net's; V_tie, V_node and i all change sign against the physical frame (V(rail) - V(reference), current
into the rail pads), so l is the same there: every port node has sign +1 (ports.py).

On the plate (rule A of the copper-path ports addendum: Port.connection "on_plate", ports.py). A port whose pads lie
on its cavity's rail plate, with no via and no reference pad (a regulator's 0R link), enters the plate at its pads:
nothing lies between its pads and its nodes, so l is zero, (k, k) with k = len(Port.nodes), one branch per node, not
tied, with no note. Its element (the regulator's R and L) closes from the pad to the reference plate under it.

Fallback (§4.3). A port whose geometry search fails is one flat branch: l = [[MOUNTING_L]] (1 x 1 whatever its
nodes), fallback and tied True, with a CAUTION note naming the port and the reason. The flat branch ends on all the
port's nodes joined (Branches). It applies when
- no via from its pads reaches a cavity (Port.nodes empty: "not locally connected");
- its nodes are in two or more cavities (a via passes, unconnected, the plate it would enter first and enters a
  deeper cavity than the others): no single near plate;
- no return via reaches its near plate ("not locally connected");
- an attached via touches a return via (decap_detect.COINCIDE: a short, no real loop);
- l is not finite, not symmetric, or singular (not positive definite) once its coincident legs are one (below): a
  vias port's and a mixed port's (_own_side) alike, except a mixed port's block of one leg or of zeros only, which
  may be a zero branch (_own_side).

Coincident legs (ruling R8.6 (c)). Two nodes on one conductor give two equal rows of l: two vias drilled at one spot,
or a part on its near plate (h_v = 0) with two vias in one pad and no escape, where nothing but the pad lies between
the tie and either via. Rows that coincide to TIE_RTOL (relative to l's largest entry) are one leg ending on all their
nodes joined (the pad joins them): their rows and columns are set to the group's mean, so that each node of the group
sees one drop from the tie, carrying the group's summed current, and the network's system (network.py: V_tie - V_node_i
= j omega sum_j l[i, j] i_j) holds the group's nodes at one voltage above their own barrels, as the tied fallback's
nodes are joined below its flat branch (MOUNTING_L 1 1^T), with the leg's computed L in place of the default. l must
be positive definite over one row per leg; the flat fallback stays for an l that is singular after that.

Body (ruling R8.6 (b)). A two-pad part (one pad on the rail, one on its reference) carries its body strip once,
on the port's tie: L'(w, h_s) x pad pitch (microstrip_l_per_m), w the narrower pad's width across the pad-to-pad
axis, as mounting.mount_inductance's body. It is Branches.body_h, whatever the port's connection, and one helper
computes it for every form (_body_h): a vias port's and a mixed port's l hold it in every entry (_block); a port
with no node on path islands has l (0, 0) and its tie carries body_h alone (network.py), with h_s from its pads'
layer to the nearest plane facing them (_facing_h). The FastHenry path decks have no body copper (their port is
across the pad gap): their 2D side takes the strip out (validated._deck_branch).

Local correction (design 2026-12-23-plate-field-solve §7). A port of the local correction set (paths.local_ports)
whose correction passes its gate and lies in its envelope carries ΔL = L_field(W) - L_2D(W) (local.correct) in series
on its tie, as Branches.local_h, placed exactly as body_h: added to every entry of l for a port with nodes, on the
tie of a port with no node (network.py: its tie block body_h + local_h). local_branch applies it, or refuses it with
its reason: no branch network, the flat fallback (its L is the default, not the geometry ΔL corrects), or a ΔL that
would make the branch non-passive (with nodes: l + local_h + diag(plate_l), the legs with their barrels through the
near plate, not positive semidefinite to SPD_RTOL of its largest entry; with no node: body_h + local_h < 0).

A port with no node because its vias meet the planes where they do not overlap ("not over a cavity", noted by
find_ports), or a part with no pad on the rail or its reference, gets None: it is not in Z_board.

Units: m, H.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.geometry import Point

from ...constants import MU0
from ...geometry import pad_polygon
from ...model import Board, Pad
from ...notes import CAUTION, Note
from ..decap_detect import COINCIDE, MOUNTING_L
from ..mounting import (
    SNAP_M,
    PadMount,
    _fills,
    _in_pad_m,
    _pad_mount,
    _run_out_m,
    _width_across,
    escape_strip_m,
    microstrip_l_per_m,
)
from .cavities import Cavity
from .ports import Port, _axis_pad, _far_plate, _plate_net

SPD_RTOL = 1e-12  # smallest eigenvalue of l over its largest below this: singular (two nodes on one conductor)
ZERO_RTOL = 1e-12  # a mixed port's l no larger than this over its subtracted common loop is 0 (_own_side)
TIE_RTOL = 1e-9  # rows of l this close (relative to its largest entry) are one leg (ruling R8.6 (c): _one_leg)


@dataclass(frozen=True)
class Branches:
    """The branch network of one port (module docstring).

    Computed (fallback and tied False): l is (k, k), k = len(Port.nodes); branch i runs from the port's tie to node i
    (Port.nodes order): V_tie - V_node_i = j omega sum_j l[i, j] i_j; nodes on one conductor have equal rows, one leg
    ending on them all (module docstring, Coincident legs). A port on its plate (Port.connection "on_plate") has l all
    zeros: its tie is its nodes.
    Fallback (fallback and tied True): l = [[MOUNTING_L]], one flat branch from the tie to every node of the port at
    once, the nodes joined (one voltage, V_node): V_tie - V_node = j omega MOUNTING_L sum_j i_j, the plane sharing
    the current among them. A port with no node (not locally connected) has no node for it to end on."""

    port: str
    l: np.ndarray  # (k, k) loop inductance matrix, H; symmetric positive definite (zero on the plate, and a mixed
    # port's where its legs hold nothing, _own_side), read-only
    fallback: bool  # True: no geometry; l = [[MOUNTING_L]], CAUTION note
    tied: bool  # True: l's one branch ends on all the port's nodes joined (the fallback); False: branch i on node i
    note: str | None  # the fallback's CAUTION Note, else None
    body_h: float = 0.0  # H: the two-pad body strip on the port's tie (module docstring, Body); in l, every entry, for
    # a port with nodes; a port with no node (on path islands) has l (0, 0) and its tie carries body_h alone
    local_h: float = 0.0  # H: ΔL of the local field solve in series on the port's tie (module docstring, Local
    # correction; local_branch), placed as body_h: in l, every entry, or on the tie of a port with no node; 0 unless
    # corrected


@dataclass(frozen=True)
class _Leg:  # one branch: pad -> escape -> barrel down to the near plate
    xy: tuple[float, float]
    r: float  # barrel radius (a pad on the plate: half its width)
    escape_m: float
    series_h: float  # its own escape, L'(w_esc, h_s) * escape_m
    pad: str  # "REF.NUM" it leaves from


def _keys(m: PadMount) -> list[str]:
    return [f"V{k}" for k in m.vias] + [f"H{h}" for h in m.holes]


def _pad_h(m: PadMount, h_s: float) -> float:
    """The pad's run from its centre to where its escape leaves it, at the pad width."""
    return microstrip_l_per_m(m.pad_w_m or m.escape_width_m, h_s) * _in_pad_m(m)


def _block(att: list[_Leg], ret: list[_Leg], h_v: float, pad_h: dict[str, float], body_h: float) -> np.ndarray:
    """l of one cavity: the Schur complement of the branches' partial-inductance matrix (module docstring)."""
    legs = [*att, *ret]
    k, n = len(att), len(legs)
    xy = np.array([g.xy for g in legs], dtype=float)
    r = np.array([g.r for g in legs], dtype=float)
    d = np.maximum(np.hypot(xy[:, None, 0] - xy[None, :, 0], xy[:, None, 1] - xy[None, :, 1]), np.maximum.outer(r, r))
    np.fill_diagonal(d, r)
    p = -(MU0 * h_v / (2 * math.pi)) * np.log(d)
    p[np.diag_indices(n)] += [g.series_h for g in legs]
    for name, h in pad_h.items():  # a pad's run is in series with every branch leaving it
        sel = [i for i, g in enumerate(legs) if g.pad == name]
        p[np.ix_(sel, sel)] += h
    a, b, c = p[:k, :k], p[:k, k:], p[k:, k:]
    m = n - k
    s = float(np.max(np.abs(p))) or 1.0  # the constraint rows are 1: scale C to them
    kkt = np.zeros((m + 1, m + 1))
    kkt[:m, :m] = c / s
    kkt[:m, m] = kkt[m, :m] = 1.0
    # least squares: C is singular only without a via segment (h_v = 0) and with zero-escape returns; v is unique
    sol = np.linalg.lstsq(kkt, np.vstack([b.T / s, np.ones((1, k))]), rcond=None)[0]
    u, v = sol[:m], sol[m] * s
    return a - b @ u - np.outer(np.ones(k), v) + body_h


def _common_loop(att: list[_Leg], ret: list[_Leg], h_v: float) -> np.ndarray:
    """c 1 1^T, c the loop L of the bare via segments (no escapes, pads or body) with every node tied: the via pair's
    flux between the port's rail and return sides, which a two-pad part's strips already hold (R20.5)."""
    bare = [[_Leg(g.xy, g.r, 0.0, 0.0, g.pad) for g in legs] for legs in (att, ret)]
    lv = _block(*bare, h_v, {}, 0.0)
    one = np.ones(len(att))
    c = 1.0 / float(one @ np.linalg.lstsq(lv, one, rcond=None)[0])
    return c * np.outer(one, one)


def _one_leg(mat: np.ndarray) -> tuple[np.ndarray, list[int]]:
    """(mat, one row per leg): rows i, j of l coincide where max |l[i] - l[j]| <= TIE_RTOL max |l| (ruling R8.6 (c):
    two nodes on one conductor, module docstring, Coincident legs); each group of coinciding rows is made one leg, its
    rows and columns set to their mean over the group (equal rows: one drop from the tie, carrying the group's summed
    current, ending on all its nodes joined). mat itself where no two rows coincide."""
    scale = float(np.max(np.abs(mat))) or 1.0
    groups: list[list[int]] = []
    for i in range(len(mat)):
        g = next((g for g in groups if np.max(np.abs(mat[i] - mat[g[0]])) <= TIE_RTOL * scale), None)
        if g is None:
            groups.append([i])
        else:
            g.append(i)
    if len(groups) == len(mat):
        return mat, list(range(len(mat)))
    member = np.zeros((len(mat), len(groups)))
    for k, g in enumerate(groups):
        member[g, k] = 1.0
    mean = member / member.sum(axis=0)
    return member @ (mean.T @ mat @ mean) @ member.T, [g[0] for g in groups]


def _checked(mat: np.ndarray) -> tuple[np.ndarray | None, str]:
    """(mat symmetrised, its coinciding legs made one (_one_leg) and read-only, "") if it is finite, symmetric and
    positive definite over one row per leg, else (None, why)."""
    if not np.all(np.isfinite(mat)):
        return None, "branch inductance matrix not finite"
    if np.max(np.abs(mat - mat.T)) > 1e-9 * np.max(np.abs(mat)):
        return None, "branch inductance matrix not symmetric"
    mat = (mat + mat.T) / 2
    mat, legs = _one_leg(mat)
    w = np.linalg.eigvalsh(mat[np.ix_(legs, legs)])
    if not w[0] > SPD_RTOL * w[-1]:
        return None, (f"branch inductance matrix singular, eigenvalues {w[0]:.3g} to {w[-1]:.3g} H: two of its nodes "
                      "on one conductor?")
    mat.flags.writeable = False
    return mat, ""


def local_branch(br: Branches | None, port: Port, local_h: float) -> tuple[Branches | None, str | None]:
    """`br` (port_branches' Branches of `port`) with ΔL = local_h (H) in series on the port's tie (module docstring,
    Local correction): (the corrected Branches, its l read-only, None), or (br unchanged, why it is refused)."""
    if br is None:
        return br, "the port has no branch network"
    if br.fallback:
        return br, "its branch fell back to the flat mounting L"
    if br.l.size:
        legs = br.l + local_h + np.diag(np.asarray(port.plate_l, dtype=float))
        w = np.linalg.eigvalsh((legs + legs.T) / 2)
        passive = bool(w[0] >= -SPD_RTOL * np.max(np.abs(legs)))  # False for a NaN
    else:
        passive = bool(br.body_h + local_h >= 0)
    if not passive:
        return br, "the correction would make its branch non-passive"
    mat = br.l + local_h
    mat.flags.writeable = False
    return replace(br, l=mat, local_h=float(local_h)), None


def _fallback(port: Port, reason: str) -> Branches:
    flat = np.array([[MOUNTING_L]])
    flat.flags.writeable = False
    note = Note(f"{port.ref} ({port.kind}): branch to the planes not computed ({reason}): flat default "
                f"{MOUNTING_L * 1e12:.0f} pH used", CAUTION)
    return Branches(port.name, flat, True, True, note)


def port_branches(board: Board, port: Port, net: str, ref_net: str, cavities: list[Cavity]) -> Branches | None:
    """Branch inductance matrix of `port` (find_ports) of rail `net` over `ref_net` in `cavities` (find_cavities):
    one branch per Port.nodes entry (all zero for a port on its plate), or the flat fallback, or None for a port over
    no cavity (module docstring). Never raises on degenerate geometry: that is a fallback with its note."""
    if port.connection == "on_plate":  # its pads are its nodes: no branch to compute or check (module docstring)
        zero = np.zeros((len(port.nodes), len(port.nodes)))
        zero.flags.writeable = False
        return Branches(port.name, zero, False, False, None)
    st = board.stackup
    side = port.layer
    pads = [p for p in board.pads if p.ref == port.ref]
    own = [p for p in pads if p.net in (net, ref_net)]

    def layer(pad: Pad) -> str:
        return side if side in pad.layers else pad.layers[0]

    if not port.nodes:
        if port.connection == "path":  # on path islands (paths.find_islands): its tie carries the body strip alone
            return _tie(board, port, pads, net, ref_net)
        if not own or _reaches_a_far_plate(board, pads, own, layer, side, net, ref_net, cavities):
            return None  # not over a cavity (find_ports noted it), or no pad on the rail or its reference
        return _fallback(port, f"not locally connected: no via from its pads reaches a {net}/{ref_net} cavity "
                               "within 10 mm")
    by_index = {c.index: c for c in cavities}
    entered = sorted({node.cavity for node in port.nodes})
    if len(entered) > 1:
        names = ", ".join(f"{by_index[i].upper}/{by_index[i].lower}" for i in entered)
        return _fallback(port, f"its vias enter {len(entered)} cavities, {names}: no single near plate")
    g = _Near(board, port, net, ref_net, by_index[entered[0]])
    h_s, two_pad, mixed = g.h_s, g.two_pad, port.connection == "path"
    found: dict[str, tuple[PadMount, float]] = {}  # attached key -> (its pad's mount, escape), first pad wins
    for pad in g.own:
        if pad.net != g.far_net:
            continue
        m, _ = _pad_mount(board, pad, g.other(pad), g.layer(pad), g.far, group_max=None)
        if m is not None:
            for key, e in zip(_keys(m), m.escapes_m):
                found.setdefault(key, (m, e))
    mounts: dict[str, PadMount] = {}
    att = []
    for node in port.nodes:
        if node.key not in found:
            raise ValueError(f"port {port.name}: node {node.key} is not found from its {g.far_net} pads")
        m, e = found[node.key]
        mounts[m.pad] = m
        att.append(_Leg(node.xy, node.r, e, microstrip_l_per_m(m.escape_width_m, h_s) * g.strip(e, node.r), m.pad))
    h_v = st.z_between(side, g.near)
    if mixed:  # Task 8b: its near_net side is a path island; the branch is its far_net side alone
        return _own_side(port, g, att, mounts, h_v)
    ret, ret_mounts, why = g.returns()
    if not ret:
        return _fallback(port, why)
    if any(math.hypot(a.xy[0] - b.xy[0], a.xy[1] - b.xy[1]) <= a.r + b.r for a in att for b in ret):
        return _fallback(port, COINCIDE)
    mounts.update(ret_mounts)
    body_h = _body_h(g.pads, net, ref_net, h_s)
    if two_pad:  # R20.5: only the run beyond the body (none for a sideways escape), the other pad's centre away
        centre = {name: m.path_mm[0] for name, m in mounts.items()}
        pad_h = {name: microstrip_l_per_m(m.pad_w_m or m.escape_width_m, h_s)
                 * _run_out_m(m, next(c for n, c in centre.items() if n != name)) for name, m in mounts.items()}
    else:
        pad_h = {name: _pad_h(m, h_s) for name, m in mounts.items()}
    mat = _block(att, ret, h_v, pad_h, body_h)
    if two_pad and h_v > 0:  # R20.5: the strips run to the via centres: the via pair's common loop is theirs
        mat = mat - _common_loop(att, ret, h_v)
    mat, why = _checked(mat)
    if mat is None:
        return _fallback(port, why)
    return Branches(port.name, mat, False, False, None, body_h)


def _own_side(port: Port, g: _Near, att: list[_Leg], mounts: dict[str, PadMount], h_v: float) -> Branches:
    """The branch of a mixed port (Port.connection "path" with nodes: vias of one net, g.far_net, while its pads of
    the other reach the planes through a path island of that net; paths.py, Which ports): its far_net vias alone, a
    leg from the tie to each node and no return leg. The return is the island, in series with these legs in Z_board
    (network.py, Path islands).

    Contract. l is (k, k), k = len(Port.nodes), V_tie - V_node_i = j omega sum_j l[i, j] i_j, as port_branches'. Leg
    i holds its escape (series_h), its pad's run (the two-pad rule beyond the body, else the run in the pad, as
    port_branches) and the body strip (body_h, every entry, _body_h), and the via segments from the mounting layer to
    the near plate N (h_v) only as their partials relative to their common loop: _common_loop (the bare segments'
    loop with every node tied, c 1 1^T) is subtracted for every part, two-pad or not (port_branches subtracts it for
    two-pad parts only). It must be: with no return leg, _block's l is the attached legs' partial-inductance block A
    alone (u empty, v = 0), whose segments keep the log-of-metres reference of P_ab = -(mu0 h_v / 2 pi) ln d_ab (only
    a loop is free of it); less c 1 1^T, what stays is how the current splits among the vias, free of any unit. That
    common loop, the height h_v between the pads' layer and N, closes through the island: its L is the other net's
    copper over the planes (paths.py), in series. So one via's leg is its escape, its pad's run and the body strip
    alone (its segment's A less c is 0), with h_v = 0 (a part on N, as J_SOM240_1 on Kria) or not; the barrel from N
    to the far plate is the plane model's near-field term (Port.plate_l), as for every port.

    A finite block of zeros only is a valid zero branch, as a pad on a plate's (the island carries the inductance):
    one via at its pad's centre with no escape, no pad run and no body strip is such a leg. At h_v > 0 that 0 is the
    difference of two computations of one segment (_block and _common_loop), which rounding leaves a few ulps (about
    1e-16 of the loop) either side of 0: entries no larger than ZERO_RTOL = 1e-12 of the subtracted common loop are
    set to 0, far above that rounding and far below any copper's share (1e-12 of a nH loop is 1e-21 H). At h_v = 0
    nothing is subtracted and only an exact 0 is one.

    Any other l goes through the checks of every computed branch (_checked: finite, symmetric, positive definite over
    one row per leg once its coincident legs are one, _one_leg; a positive one-leg block passes). One that fails is
    the flat fallback with its CAUTION (_fallback), as any port's: z_board takes it as any fallback, its island's tie
    left open (network.py)."""
    h_s = g.h_s
    if g.two_pad:
        other = {p.number: p.center for p in g.pads}
        pad_h = {name: microstrip_l_per_m(m.pad_w_m or m.escape_width_m, h_s)
                 * _run_out_m(m, next(tuple(c * 1e3 for c in xy) for n, xy in other.items()
                                     if f"{port.ref}.{n}" != name)) for name, m in mounts.items()}
    else:
        pad_h = {name: _pad_h(m, h_s) for name, m in mounts.items()}
    body_h = _body_h(g.pads, g.net, g.ref_net, h_s)
    mat = _block(att, [], h_v, pad_h, body_h)
    loop = 0.0
    if h_v > 0:
        common = _common_loop(att, [], h_v)
        mat, loop = mat - common, float(np.max(np.abs(common)))
    if np.all(np.abs(mat) <= ZERO_RTOL * loop):  # False for a NaN: _checked names it
        zero = np.zeros_like(mat)
        zero.flags.writeable = False
        return Branches(port.name, zero, False, False, None, body_h)
    mat, why = _checked(mat)
    if mat is None:
        return _fallback(port, why)
    return Branches(port.name, mat, False, False, None, body_h)


def is_two_pad(pads: list[Pad], net: str, ref_net: str) -> bool:
    """Whether a part with pads `pads` (all of them) is a two-pad part: exactly two pads, one on `net` and one on
    `ref_net` (module docstring, Body). Such a part carries its body strip (_body_h) and the two-pad mounting (_Near);
    any other part has neither (and paths.find_plate_pads flags it where a pad of it lies on its plate)."""
    return len(pads) == 2 and {p.net for p in pads} == {net, ref_net}


def _body_h(pads: list[Pad], net: str, ref_net: str, h_s: float) -> float:
    """The two-pad body strip of a part with pads `pads` (module docstring, Body): L'(w, h_s) x pad pitch, w the
    narrower pad's width across the pad-to-pad axis (mounting._pad_mount's pad width); 0 for any other part
    (is_two_pad). The one computation of it for every port form (a vias port's and a mixed port's at their _Near.h_s,
    a port with no node's at _facing_h)."""
    if not is_two_pad(pads, net, ref_net):
        return 0.0
    (x0, y0), (x1, y1) = (p.center for p in pads)
    axis = (x1 - x0, y1 - y0)
    if math.hypot(*axis) == 0:
        return 0.0
    w = min(_width_across(pad_polygon(p), axis) for p in pads)
    return microstrip_l_per_m(w, h_s) * math.hypot(*axis)


def _tie(board: Board, port: Port, pads: list[Pad], net: str, ref_net: str) -> Branches:
    """The Branches of a port with no node on path islands (Port.connection "path"): no leg (l (0, 0)), its tie
    carrying the body strip at h_s from its pads' layer to the nearest plane facing them (_facing_h)."""
    zero = np.zeros((0, 0))
    zero.flags.writeable = False
    own = [p for p in pads if p.net in (net, ref_net)]
    body = _body_h(pads, net, ref_net, _facing_h(board, own, port.layer, net, ref_net)) if len(own) == 2 else 0.0
    return Branches(port.name, zero, False, False, None, body)


def _facing_h(board: Board, pads: list[Pad], side: str, net: str, ref_net: str) -> float:
    """Stackup.z_between from `side` to the nearest other copper layer holding a fill of `net` or `ref_net` under the
    part (its pads' convex hull); none: to the farthest copper layer (as a path island's cell with no copper facing
    it, paths.py)."""
    st = board.stackup
    hull = shapely.convex_hull(shapely.union_all([pad_polygon(p) for p in pads]))
    others = [c.name for c in st.copper if c.name != side]
    facing = [layer for layer in others
              if any(shapely.intersects(f, hull) for n in (net, ref_net) for f in _fills(board, layer, n))]
    return min((st.z_between(side, layer) for layer in facing),
               default=max(st.z_between(side, layer) for layer in others))


class _Near:
    """A port's mounting toward the near plate of cavity c, the one its nodes enter (module docstring)."""

    def __init__(self, board: Board, port: Port, net: str, ref_net: str, c: Cavity):
        st = board.stackup
        self.board, self.side = board, port.layer
        self.pads = [p for p in board.pads if p.ref == port.ref]
        self.own = [p for p in self.pads if p.net in (net, ref_net)]
        self.net, self.ref_net = net, ref_net
        self.far = _far_plate(st, c, self.side)
        self.near = c.upper if self.far == c.lower else c.lower
        self.far_net, self.near_net = _plate_net(c, self.far, net, ref_net), _plate_net(c, self.near, net, ref_net)
        self.h_s = st.z_between(self.side, self.near) or st.z_between(self.side, self.far)
        self.two_pad = is_two_pad(self.pads, net, ref_net)
        # R20.5: a two-pad part's escape ends half a barrel radius short of its via's centre (escape_strip_m)
        self.strip = escape_strip_m if self.two_pad else (lambda e, _r: e)

    def layer(self, pad: Pad) -> str:
        return self.side if self.side in pad.layers else pad.layers[0]

    def other(self, pad: Pad) -> Pad:  # the pad-to-pad axis sets a two-pad part's pad width, as mount_geometry
        return _axis_pad(self.pads, pad, self.net, self.ref_net)

    def returns(self) -> tuple[list[_Leg], dict[str, PadMount], str]:
        holes = {f"{p.ref}.{p.number}": p for p in self.board.pads if p.drill > 0}
        return _returns(self.board, self.own, self.near, self.near_net, self.layer, self.other, holes, self.h_s,
                        self.strip)


def unreturned(board: Board, port: Port, net: str, ref_net: str, cavities: list[Cavity]) -> str | None:
    """The net of the near plate of a port whose via nodes all enter one cavity but whose pads of that net reach no
    return toward it (the mounting's "not locally connected" fallback, module docstring): the net its path island is
    searched on (paths.py, Which ports: a mixed port, Task 8b). None for any other port."""
    if not port.nodes or port.connection == "on_plate" or len({n.cavity for n in port.nodes}) > 1:
        return None
    c = next(c for c in cavities if c.index == port.nodes[0].cavity)
    g = _Near(board, port, net, ref_net, c)
    return None if g.returns()[0] else g.near_net


def _reaches_a_far_plate(board: Board, pads: list[Pad], own: list[Pad], layer, side: str, net: str, ref_net: str,
                         cavities: list[Cavity]) -> bool:
    """Whether the mounting search finds a via from the port's pads toward the far plate of any cavity (as
    find_ports: a port with such a via but no node is "not over a cavity")."""
    for c in cavities:
        far = _far_plate(board.stackup, c, side)
        for pad in own:
            if pad.net == _plate_net(c, far, net, ref_net):
                m, _ = _pad_mount(board, pad, _axis_pad(pads, pad, net, ref_net), layer(pad), far, group_max=None)
                if m is not None and (m.vias or m.holes):
                    return True
    return False


def _returns(board: Board, own: list[Pad], near: str, near_net: str, layer, other, holes: dict, h_s: float,
             strip) -> tuple[list[_Leg], dict[str, PadMount], str]:
    """Return branches of one cavity toward its near plate: (legs, mounts of the pads they leave, why none); each
    escape's strip length strip(escape, barrel radius)."""
    fill = shapely.geometrycollections(_fills(board, near, near_net))
    legs: list[_Leg] = []
    mounts: dict[str, PadMount] = {}
    whys: list[str] = []
    seen: set[str] = set()
    for pad in own:
        if pad.net != near_net:
            continue
        m, why = _pad_mount(board, pad, other(pad), layer(pad), near, group_max=None)
        if m is None:
            whys.append(why)
            continue
        if not (m.vias or m.holes):  # mounted on the near plate itself: the pad is the branch
            legs.append(_Leg(pad.center, (m.pad_w_m or m.escape_width_m) / 2, 0.0, 0.0, m.pad))
            mounts[m.pad] = m
            continue
        pad_r = [board.vias[k].diameter / 2 for k in m.vias] + [max(holes[h].size) / 2 for h in m.holes]
        l_esc = microstrip_l_per_m(m.escape_width_m, h_s)
        n0 = len(legs)
        for key, rp, (x, y, r), e in zip(_keys(m), pad_r, m.targets_m, m.escapes_m):
            if key in seen or not shapely.distance(fill, Point(x, y)) <= rp + SNAP_M:
                continue
            seen.add(key)
            legs.append(_Leg((x, y), r, e, l_esc * strip(e, r), m.pad))
        if len(legs) > n0:
            mounts[m.pad] = m
        else:
            whys.append(f"not locally connected: no via from {m.pad} connects to the {near_net} fill on {near}")
    kept: list[_Leg] = []
    for g in sorted(legs, key=lambda g: g.escape_m):  # one conductor, one branch: the shortest escape kept
        if all(math.hypot(g.xy[0] - q.xy[0], g.xy[1] - q.xy[1]) > max(g.r, q.r) for q in kept):
            kept.append(g)
    why = whys[0] if whys else f"not locally connected: no {near_net} pad"
    return kept, {g.pad: mounts[g.pad] for g in kept}, why
