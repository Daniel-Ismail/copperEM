"""FastHenry reference cases for the decap mounting-inductance model (spec 6.4, engine pdn/mounting.py) and for the
plane model's port inductance (spec 8 cases 5, 5b; ruling R11.1).

    python tools/fasthenry/make_cases.py            # write cases/<name>.inp only
    python tools/fasthenry/make_cases.py --run      # also run FastHenry and record the solved L in the JSON
    python tools/fasthenry/make_cases.py --run --only bga_2x2 bga_4x4   # those cases only, merged into the JSON
    python tools/fasthenry/make_cases.py --run --only via_in_pad_tied   # a barrel-tied variant (TIED_CASES, R11.11)
    python tools/fasthenry/make_cases.py --run --closure rail-via   # comparison closure: prints L only
    python tools/fasthenry/make_cases.py --derived  # only recompute the JSON's "derived" entries (no FastHenry run)

The case geometry is defined here once and written, with the solved reference L, to
engine/src/emsolver/pdn/mount_l_cases.json, which the engine re-reads: "cases" (CASES, two-pad decaps) check the
closed-form model (mount_l_validated); "tied_cases" (TIED_CASES: the same decaps with the far closure tied to the far
plane at the GND barrel, ruling R11.11), "multi_pin_cases" (BGA_CASES: rail/GND via fields, via-in-pad and with
dogbone escapes, case 5b), "pair_cases" (PAIR_CASES: a via pair across a plane pair, R11.1) and "phys_cases"
(PHYS_CASES: the Task 11 and demo footprints as their physical copper, R20.5: case 5 and the mounting L's near
closure) check only the plane model (pdn/plane/validated.py, validation/test_plane_mount.py, test_mount_l.py). Each
case's "derived" entry holds what the plane model's harness needs of the drawing (derived()): the decap cases' far-closure contact node, the tied cases' far-plane
ties, the BGA pads and vias, the pair geometry. See README.md for the FastHenry build and the modelling choices.

Coordinates in mm, z up: the bottom surface of the top (mounting) copper is z = 0. The decap's pads sit on the top
copper, the near plane's top surface is at z = -depth, the far plane's top surface at z = -(depth + t_plane +
cavity). Pad 1 (rail) is at x = -pitch/2, pad 2 (return) at x = +pitch/2; escapes run outward along x from the
pad's outer edge to the via.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CASES_DIR = HERE / "cases"
JSON_PATH = ROOT / "engine" / "src" / "emsolver" / "pdn" / "mount_l_cases.json"
BINARY = HERE / "FastHenry2" / "bin" / "fasthenry"
FREQ_HZ = 1e8  # 100 MHz: skin depth in copper 6.6 um, well below every conductor thickness (HF inductance)
SIGMA_PER_MM = 5.8e4  # copper, S/mm (FastHenry takes sigma in 1/(ohm * length unit))
FH_VERSION = ("FastHenry 3.0.1 (28May12), github.com/ediloren/FastHenry2 master @ "
              "363e43ed57ad3b9affa11cba5a86624fad0edaa9")

COMMON = dict(pad_pitch_mm=1.0, pad_len_mm=0.6, pad_w_mm=0.6, escape_w_mm=0.25, via_drill_mm=0.3,
              plating_mm=0.025, antipad_mm=0.8, top_t_mm=0.035, plane_t_mm=0.035, vias_per_pad=1,
              via_pitch_mm=0.0, near="ret")
THIN = dict(depth_mm=0.1, cavity_mm=0.075)  # 4-layer, examples/demo-like: F.Cu | 0.1 | GND | 0.075 | PWR
THICK = dict(depth_mm=0.2, cavity_mm=1.0)  # 1.6 mm 4-layer: F.Cu | 0.2 prepreg | GND | 1.0 core | PWR

CASES = [
    dict(name="via_in_pad", escape_mm=0.0, **THIN),
    dict(name="short_escape", escape_mm=0.5, **THIN),
    dict(name="long_escape", escape_mm=2.0, **THIN),
    dict(name="via_in_pad_thick", escape_mm=0.0, **THICK),
    dict(name="short_escape_thick", escape_mm=0.5, **THICK),
    dict(name="two_vias_short_escape", escape_mm=0.5, vias_per_pad=2, via_pitch_mm=0.7, **THIN),
]
# R11.11, the plane model's case 5: each decap case drawn again with the far closure of inp_bga (closure "tied"): the
# near-plane net's via(s) continued through the cavity and tied to a solid far plane at the barrel (no far-plane
# antipad, no port gap there), the port at the top (across a cut at the middle of the body strip). CASES' own entries
# stay as they are: they gate the shipped mounting L (mount_l_validated).
TIED = "tied"
TIED_CASES = [dict(c, name=f"{c['name']}_{TIED}", closure=TIED) for c in CASES]


# Plane-model cases (spec 8 case 5b, ruling R11.1): planes 10 x 10 mm, meshed at MESH_MM unless --mesh says otherwise.
PLANE_10X10 = (10.0, 10.0)
# 5b: n x n via-in-pad field, 1.0 mm pitch, rail (VDD) and GND alternating (checkerboard; the corner (0, 0) is rail),
# 0.3 mm drill; all rail via tops tied (one node), all GND via tops tied: the port between the two ties. Far closure:
# every GND via (the near plane's net) is continued through the cavity and tied to the far plane at its barrel.
BGA_COMMON = dict(kind="bga", pitch_mm=1.0, via_drill_mm=0.3, plating_mm=0.025, antipad_mm=0.8, top_t_mm=0.035,
                  plane_t_mm=0.035, near="ret", plane_mm=PLANE_10X10, **THIN)
# R11.9, dogbone: the same field of round pads (pad_d_mm), each escaping escape_mm from its edge on an escape_w_mm
# trace, diagonally and all the same way (+x, +y: a BGA dogbone fan-out, the vias in the interstitial sites), to its
# via; the straps tie the pad centres. Pads and vias drawn centred on the planes (bga_layout).
DOGBONE = {"pad_d_mm": 0.5, "escape_mm": 0.5, "escape_w_mm": 0.2}
BGA_CASES = [dict(name="bga_2x2", n=2, **BGA_COMMON), dict(name="bga_4x4", n=4, **BGA_COMMON),
             dict(name="bga_2x2_dogbone", n=2, **DOGBONE, **BGA_COMMON)]
# R11.1: a via pair across a plane pair, barrels r = 0.15 mm (outer: drill 0.25 mm + 25 um plating), centres s apart.
# The return via shorts both plates; the port via runs from the far plate up through an antipad in the near plate to
# the near plate's top surface; the port is between its top and the near plate (a ring contact on the antipad's rim).
PAIR_COMMON = {"kind": "pair", "via_drill_mm": 0.25, "plating_mm": 0.025, "antipad_mm": 0.8, "plane_t_mm": 0.035,
               "cavity_mm": 0.1, "plane_mm": PLANE_10X10}
PAIR_CASES = [dict(name="pair_2p5", s_over_r=2.5, **PAIR_COMMON), dict(name="pair_5", s_over_r=5.0, **PAIR_COMMON)]
ANTIPAD_GAP_MM = 0.05  # pair cases: the antipad stops this far short of the return via's barrel (copper to tie it)


def full(case: dict) -> dict:
    return {**COMMON, **case} if case.get("kind", "decap") == "decap" else dict(case)


def via_xy(c: dict, sign: int) -> list[tuple[float, float]]:
    """Via centres of the pad at x = sign * pitch/2 (sign -1: rail pad, +1: return pad)."""
    x = sign * (c["pad_pitch_mm"] / 2 + (c["pad_len_mm"] / 2 + c["escape_mm"] if c["escape_mm"] > 0 else 0.0))
    n = c["vias_per_pad"]
    return [(x, (k - (n - 1) / 2) * c["via_pitch_mm"]) for k in range(n)]


CLOSURES = ("far", "rail-via")  # --closure: the spec-6.4 cases' reference closure, and a comparison (study only)
DECAP_PLANE = (10.0, 6.0)  # mm, the decap cases' planes (README: plane size)
MESH_MM = 0.05  # the references' plane mesh pitch
NSTRIP = 8  # plating strips per via barrel (README: vias)


def _beside(c: dict, xy: tuple[float, float], mesh_mm: float) -> tuple[float, float]:
    """The plane node one mesh pitch outside the antipad of the via at xy, on the side facing the other pad."""
    x0, y0 = xy
    toward = -1.0 if x0 > 0 else 1.0
    return (x0 + toward * (c["antipad_mm"] / 2 + mesh_mm), y0)


def _near_net_xy(c: dict) -> list[tuple[float, float]]:
    """Via centres of the pad whose net is the near plane's (c["near"]): the vias the far closure continues."""
    return via_xy(c, +1 if c["near"] == "ret" else -1)


def far_contact_xy(c: dict, mesh_mm: float = MESH_MM) -> tuple[float, float]:
    """A decap case's far-closure contact, mm: the far-plane node (Ngport) the port is drawn to from the end of the
    near-plane net's continued via(s), beside the first of those vias (inp())."""
    return _beside(c, _near_net_xy(c)[0], mesh_mm)


def inp(c: dict, mesh_mm: float, plane_mm: tuple[float, float], closure: str = "far") -> str:
    """The FastHenry input for case c, planes meshed uniformly at mesh_mm over plane_mm (x, y), centred at 0.

    closure "far" (the reference, spec 6.4): the loop closes in the far plane of the pair (comment below).
    closure "rail-via" (comparison only, never written to the JSON): the near-plane net's vias stop at the near plane
    and the port spans the cavity at the rail via, between the far plane and the near plane at the edge of the rail
    via's antipad, so the rail via in the cavity is paired with the port, not with a return via (README: closure).
    closure "tied" (TIED_CASES, R11.11): the near-plane net's vias are continued to the far plane as for "far", but
    tied to it at the barrel, as inp_bga does (each strip's end to the far-plane node under it, no far-plane antipad
    round them); the port is at the top, across a cut at the middle of the body strip (the body still spans the pad
    centres, in two halves)."""
    if closure not in CLOSURES + (TIED,):
        raise ValueError(f"closure {closure!r} not in {CLOSURES + (TIED,)}")
    far_closure = closure == "far"
    tied = closure == TIED
    t, tp = c["top_t_mm"], c["plane_t_mm"]
    z_top = t / 2  # centre line of the top copper
    z_near = -c["depth_mm"] - tp / 2
    z_far = -(c["depth_mm"] + tp + c["cavity_mm"]) - tp / 2
    z_plane = {"near": z_near, "far": z_far}
    rail_plane, ret_plane = ("far", "near") if c["near"] == "ret" else ("near", "far")
    r_out = c["via_drill_mm"] / 2 + c["plating_mm"]
    r_mid = r_out - c["plating_mm"] / 2  # barrel strips sit on the mid-radius of the plating
    nstrip = NSTRIP
    strip_w = 2 * r_mid * math.sin(math.pi / nstrip)
    lines = [f"* decap mounting loop, case {c['name']} (tools/fasthenry/make_cases.py)", ".units mm",
             f".default sigma={SIGMA_PER_MM:g}", ""]
    ax, ay = plane_mm
    nx, ny = round(ax / mesh_mm), round(ay / mesh_mm)
    rail_xy, ret_xy = via_xy(c, -1), via_xy(c, +1)
    plane_nodes = {"near": [], "far": []}
    holes = {"near": [], "far": []}
    # Closure (spec 6.4: "via pair ... h = via length to the far plane of the pair"): the loop closes in the far
    # plane of the pair. The via(s) of the near-plane net are continued through the cavity to the far plane, and the
    # port is the small gap at the far plane between the end of that continuation and the far plane's node one mesh
    # pitch outside its antipad, facing the other pad (far_contact_xy). Each via passes through the other net's plane
    # in an antipad (hole circle). Tied closure: the continuation ends on the far plane, tied to it at the barrel.
    nets = [(p, rail_plane) for p in rail_xy] + [(p, ret_plane) for p in ret_xy]
    for xy, own in nets:
        if own == "far" or far_closure:  # rail-via, tied: no far antipad round the near-plane vias
            holes["far" if own == "near" else "near"].append(xy)
    body = []
    port, port_xy = None, None
    for vid, (xy, own) in enumerate(nets, start=1):
        x0, y0 = xy
        cont = (", continued to the far plane (closure)" if far_closure else
                ", continued to the far plane and tied to it at the barrel (closure)" if tied else "")
        body.append(f"* via {vid} at ({x0:g}, {y0:g}) to the {own} plane" + (cont if own == "near" else ""))
        body.append(f"Nv{vid} x={x0:g} y={y0:g} z={z_top:g}")
        for k in range(nstrip):
            a = 2 * math.pi * (k + 0.5) / nstrip
            xs, ys = x0 + r_mid * math.cos(a), y0 + r_mid * math.sin(a)
            seg = (f"w={strip_w:.5f} h={c['plating_mm']:g} wx={-math.sin(a):.5f} wy={math.cos(a):.5f} wz=0 "
                   "nwinc=1 nhinc=1")
            body.append(f"Nv{vid}t{k} x={xs:.5f} y={ys:.5f} z={z_top:g}")
            body.append(f"Nv{vid}b{k} x={xs:.5f} y={ys:.5f} z={z_plane[own]:g}")
            body.append(f"Ev{vid}s{k} Nv{vid}t{k} Nv{vid}b{k} {seg}")
            body.append(f".equiv Nv{vid} Nv{vid}t{k}")
            plane_nodes[own].append((f"Ngv{vid}b{k}", xs, ys, z_plane[own]))
            body.append(f".equiv Nv{vid}b{k} Ngv{vid}b{k}")
            if own == "near" and far_closure:
                body.append(f"Nv{vid}x{k} x={xs:.5f} y={ys:.5f} z={z_far:g}")
                body.append(f"Ev{vid}x{k} Nv{vid}b{k} Nv{vid}x{k} {seg}")
                port = port or f"Nv{vid}x{k}"
                body.append(f".equiv {port} Nv{vid}x{k}")
                if port_xy is None:  # the far plane beside the antipad's edge facing the other pad (far_contact_xy)
                    port_xy = _beside(c, xy, mesh_mm)
                    plane_nodes["far"].append(("Ngport", *port_xy, z_far))
            if own == "near" and tied:  # as inp_bga: each strip on down to the far plane, tied to the node under it
                body.append(f"Nv{vid}x{k} x={xs:.5f} y={ys:.5f} z={z_far:g}")
                body.append(f"Ev{vid}x{k} Nv{vid}b{k} Nv{vid}x{k} {seg}")
                body.append(f".equiv Nv{vid}x{k} Ngv{vid}x{k}")
                plane_nodes["far"].append((f"Ngv{vid}x{k}", xs, ys, z_far))
            if own == "far" and closure == "rail-via" and port_xy is None:  # port across the cavity at the rail via
                port_xy = _beside(c, xy, mesh_mm)
                port = "Ngportf"
                plane_nodes["far"].append(("Ngportf", *port_xy, z_far))
                plane_nodes["near"].append(("Ngport", *port_xy, z_near))
    # top copper: rail via(s) -> escape -> pad -> body -> pad -> escape -> return via(s), all on z_top
    xe = c["pad_pitch_mm"] / 2 + c["pad_len_mm"] / 2  # outer pad edge
    xp = c["pad_pitch_mm"] / 2
    strip = f"h={t:g} nhinc=3 rh=2 rw=2"
    # pads + body: one strip of pad width between the pad centres: the loop under the part (README); tied closure:
    # the same strip in two halves, the port across the cut between them (nodes Nbr, Nbg, both at x = 0)
    top = [f"Npr x={-xp:g} y=0 z={z_top:g}", f"Npg x={xp:g} y=0 z={z_top:g}"]
    if tied:
        port = "Nbr"
        top += [f"Nbr x=0 y=0 z={z_top:g}", f"Nbg x=0 y=0 z={z_top:g}",
                f"Ebodyr Npr Nbr w={c['pad_w_mm']:g} {strip} nwinc=7",
                f"Ebodyg Nbg Npg w={c['pad_w_mm']:g} {strip} nwinc=7"]
    else:
        top += [f"Ebody Npr Npg w={c['pad_w_mm']:g} {strip} nwinc=7"]
    nr = len(rail_xy)
    if c["escape_mm"] > 0:
        top += [f"Ner x={-xe:g} y=0 z={z_top:g}", f"Neg x={xe:g} y=0 z={z_top:g}",
                f"Epadr Ner Npr w={c['pad_w_mm']:g} {strip} nwinc=7",
                f"Epadg Npg Neg w={c['pad_w_mm']:g} {strip} nwinc=7"]
        top += [f"Eescr{k} Nv{1 + k} Ner w={c['escape_w_mm']:g} {strip} nwinc=5" for k in range(nr)]
        top += [f"Eescg{k} Neg Nv{1 + nr + k} w={c['escape_w_mm']:g} {strip} nwinc=5" for k in range(len(ret_xy))]
    else:  # via-in-pad: the via top node is the pad centre
        top += [f".equiv Npr Nv{1 + k}" for k in range(nr)]
        top += [f".equiv Npg Nv{1 + nr + k}" for k in range(len(ret_xy))]
    for which in ("near", "far"):
        z = z_plane[which]
        g = [f"G{which} x1={-ax / 2:g} y1={-ay / 2:g} z1={z:g} x2={ax / 2:g} y2={-ay / 2:g} z2={z:g} "
             f"x3={ax / 2:g} y3={ay / 2:g} z3={z:g}",
             f"+ thick={tp:g} seg1={nx} seg2={ny} nhinc=3 rh=2"]
        g += [f"+ {name} ({x:.5f},{y:.5f},{zz:g})" for name, x, y, zz in plane_nodes[which]]
        g += [f"+ hole circle ({x:g},{y:g},{z:g},{c['antipad_mm'] / 2:g})" for x, y in holes[which]]
        lines += g + [""]
    lines += body + [""] + top + [""]
    lines += [f".external {port} {'Nbg' if tied else 'Ngport'}",
              f".freq fmin={FREQ_HZ:g} fmax={FREQ_HZ:g} ndec=1", ".end", ""]
    return "\n".join(lines)


def _barrel(vid: str, xy: tuple[float, float], r_mid: float, plating: float, z0: float, z1: float, tag: str,
            nstrip: int = NSTRIP) -> tuple[list[str], list[tuple[str, float, float]], list[str]]:
    """A via barrel as nstrip plating strips on the circle r_mid around xy from z0 to z1 (as inp()): (lines, the
    strips' (x, y) at z1 as (name, x, y), the strips' end-node names at z1). The strips' z0 ends are tied to node
    N<vid>."""
    strip_w = 2 * r_mid * math.sin(math.pi / nstrip)
    x0, y0 = xy
    lines, ends, names = [], [], []
    for k in range(nstrip):
        a = 2 * math.pi * (k + 0.5) / nstrip
        xs, ys = x0 + r_mid * math.cos(a), y0 + r_mid * math.sin(a)
        seg = (f"w={strip_w:.5f} h={plating:g} wx={-math.sin(a):.5f} wy={math.cos(a):.5f} wz=0 "
               "nwinc=1 nhinc=1")
        lines += [f"N{vid}{tag}t{k} x={xs:.5f} y={ys:.5f} z={z0:g}",
                  f"N{vid}{tag}b{k} x={xs:.5f} y={ys:.5f} z={z1:g}",
                  f"E{vid}{tag}s{k} N{vid}{tag}t{k} N{vid}{tag}b{k} {seg}",
                  f".equiv N{vid} N{vid}{tag}t{k}"]
        ends.append((f"N{vid}{tag}b{k}", xs, ys))
        names.append(f"N{vid}{tag}b{k}")
    return lines, ends, names


def _plane(name: str, z: float, tp: float, plane_mm: tuple[float, float], mesh_mm: float,
           nodes: list[tuple[str, float, float]], holes: list[tuple[float, float, float]]) -> list[str]:
    """A uniform FastHenry ground plane centred at 0 (as inp()), with reference nodes and circular holes (x, y, r)."""
    ax, ay = plane_mm
    nx, ny = round(ax / mesh_mm), round(ay / mesh_mm)
    g = [(f"G{name} x1={-ax / 2:g} y1={-ay / 2:g} z1={z:g} x2={ax / 2:g} y2={-ay / 2:g} z2={z:g} "
          f"x3={ax / 2:g} y3={ay / 2:g} z3={z:g}"),
         f"+ thick={tp:g} seg1={nx} seg2={ny} nhinc=3 rh=2"]
    g += [f"+ {n} ({x:.5f},{y:.5f},{z:g})" for n, x, y in nodes]
    g += [f"+ hole circle ({x:g},{y:g},{z:g},{r:g})" for x, y, r in holes]
    return g + [""]


def _tie(ends: list[tuple[str, float, float]]) -> tuple[list[tuple[str, float, float]], list[str]]:
    """Plane reference nodes under strip ends (N<x> -> Ng<x>: FastHenry node names start with N), and the .equiv lines
    tying each end to its plane node."""
    nodes = [(f"Ng{n[1:]}", x, y) for n, x, y in ends]
    return nodes, [f".equiv {n} Ng{n[1:]}" for n, _, _ in ends]


def bga_xy(c: dict) -> list[tuple[float, float, bool]]:
    """(x, y, is_rail) of each ball of a BGA case, mm: an n x n field at pitch_mm centred at 0, rail where i + j is
    even (i along x from the left, j along y from the bottom). Via-in-pad: the vias are there."""
    n, p = c["n"], c["pitch_mm"]
    return [((i - (n - 1) / 2) * p, (j - (n - 1) / 2) * p, (i + j) % 2 == 0) for i in range(n) for j in range(n)]


def bga_layout(c: dict) -> list[tuple[tuple[float, float], tuple[float, float], bool]]:
    """(pad centre, via centre, is_rail) per ball of a BGA case, mm. Via-in-pad (no escape_mm): both at bga_xy. Dogbone:
    the via pad_d_mm / 2 + escape_mm from its pad's centre along (+x, +y) / sqrt 2, the pads at bga_xy less half that
    offset and the vias at bga_xy plus half of it (the drawing centred on the planes)."""
    e = (c["pad_d_mm"] / 2 + c["escape_mm"]) / math.sqrt(2) if c.get("escape_mm", 0) > 0 else 0.0
    return [((x - e / 2, y - e / 2), (x + e / 2, y + e / 2), is_rail) for x, y, is_rail in bga_xy(c)]


def inp_bga(c: dict, mesh_mm: float, plane_mm: tuple[float, float]) -> str:
    """FastHenry input of a BGA via field (spec 8 case 5b): the rail pads tied and the GND pads tied at the pad level
    (ideal straps: .equiv of the pad nodes), port between the two ties. Via-in-pad: the pad node is the via top.
    Dogbone (escape_mm, R11.9): each pad is a strip of the pad's diameter from its centre to its edge toward its via,
    then an escape_w_mm trace to the via top (35 um strips on the mounting layer, as the decap cases' pads and escapes),
    the pad centre tied. Far closure: the GND vias (near plane's net) are continued through the cavity to the far
    plane and tied to it at the barrel (unlike the decap cases: no far-plane antipad, no port gap there; one short
    across the cavity per GND via: with several near-net vias the loop closes at each). The rail vias pass the near
    plane in an antipad."""
    if c["near"] != "ret":
        raise ValueError("bga cases: the GND (return) plane must be the near one")
    t, tp = c["top_t_mm"], c["plane_t_mm"]
    z_top = t / 2
    z_near = -c["depth_mm"] - tp / 2
    z_far = -(c["depth_mm"] + tp + c["cavity_mm"]) - tp / 2
    r_mid = c["via_drill_mm"] / 2 + c["plating_mm"] / 2
    dogbone = c.get("escape_mm", 0) > 0
    lines = [f"* BGA via field, case {c['name']} (tools/fasthenry/make_cases.py)", ".units mm",
             f".default sigma={SIGMA_PER_MM:g}", ""]
    near_nodes, far_nodes, near_holes, body, rail, ret = [], [], [], [], [], []
    for vid, ((px, py), (x, y), is_rail) in enumerate(bga_layout(c), start=1):
        v = f"v{vid}"
        what = "rail, to the far plane" if is_rail else "GND, to the near plane, continued to the far plane (closure)"
        body += [f"* via {vid} at ({x:g}, {y:g}): {what}",
                 f"N{v} x={x:g} y={y:g} z={z_top:g}"]
        if dogbone:  # pad centre -> pad edge (pad width) -> escape trace -> via top
            strip = f"h={t:g} nhinc=3 rh=2 rw=2"
            r_pad = c["pad_d_mm"] / 2
            ux, uy = (x - px) / math.hypot(x - px, y - py), (y - py) / math.hypot(x - px, y - py)
            body += [f"* pad {vid} at ({px:g}, {py:g}), escaping {c['escape_mm']:g} mm from its edge to via {vid}",
                     f"Np{vid} x={px:.5f} y={py:.5f} z={z_top:g}",
                     f"Npe{vid} x={px + r_pad * ux:.5f} y={py + r_pad * uy:.5f} z={z_top:g}",
                     f"Epad{vid} Np{vid} Npe{vid} w={c['pad_d_mm']:g} {strip} nwinc=7",
                     f"Eesc{vid} Npe{vid} N{v} w={c['escape_w_mm']:g} {strip} nwinc=5"]
        (rail if is_rail else ret).append(f"Np{vid}" if dogbone else f"N{v}")
        if is_rail:
            seg, ends, _ = _barrel(v, (x, y), r_mid, c["plating_mm"], z_top, z_far, "")
            nodes, ties = _tie(ends)
            far_nodes += nodes
            near_holes.append((x, y, c["antipad_mm"] / 2))
            body += seg + ties
        else:
            seg, ends, _ = _barrel(v, (x, y), r_mid, c["plating_mm"], z_top, z_near, "")
            nodes, ties = _tie(ends)
            near_nodes += nodes
            body += seg + ties
            # the continuation: strips from each near-plane strip end down to the far plane, tied there
            for k, (n, xs, ys) in enumerate(ends):
                strip_w = 2 * r_mid * math.sin(math.pi / NSTRIP)
                a = 2 * math.pi * (k + 0.5) / NSTRIP
                body += [f"N{v}x{k} x={xs:.5f} y={ys:.5f} z={z_far:g}",
                         (f"E{v}x{k} {n} N{v}x{k} w={strip_w:.5f} h={c['plating_mm']:g} wx={-math.sin(a):.5f} "
                          f"wy={math.cos(a):.5f} wz=0 nwinc=1 nhinc=1"),
                         f".equiv N{v}x{k} Ng{v}x{k}"]
                far_nodes.append((f"Ng{v}x{k}", xs, ys))
    lines += _plane("near", z_near, tp, plane_mm, mesh_mm, near_nodes, near_holes)
    lines += _plane("far", z_far, tp, plane_mm, mesh_mm, far_nodes, [])
    lines += body + ["", "* the straps: every rail pad tied, every GND pad tied (ideal, at the pad level)",
                     f".equiv {' '.join(rail)}", f".equiv {' '.join(ret)}", ""]
    lines += [f".external {rail[0]} {ret[0]}", f".freq fmin={FREQ_HZ:g} fmax={FREQ_HZ:g} ndec=1", ".end", ""]
    return "\n".join(lines)


def pair_geometry(c: dict) -> dict:
    """Derived geometry of a pair case, mm: barrel radius r (outer), centre distance s, antipad radius r_a (the
    case's antipad, or less where the return via's barrel would reach into it: at most s - r - ANTIPAD_GAP_MM; the
    0.8 mm antipad of R11.1 cannot be drawn at s / r = 2.5, where the return barrel lies 0.225-0.525 mm from the
    port via), and the via centres (port via at x = -s / 2, return via at +s / 2)."""
    r = c["via_drill_mm"] / 2 + c["plating_mm"]
    s = c["s_over_r"] * r
    r_a = min(c["antipad_mm"] / 2, s - r - ANTIPAD_GAP_MM)
    return {"r_mm": r, "s_mm": s, "antipad_r_mm": r_a, "port_xy": (-s / 2, 0.0), "return_xy": (s / 2, 0.0)}


def inp_pair(c: dict, mesh_mm: float, plane_mm: tuple[float, float], nstrip: int = NSTRIP) -> str:
    """FastHenry input of a via pair (ruling R11.1): planes at z = -tp / 2 (near, top surface at 0) and below the
    cavity (far). The return via runs between the two planes' centre lines, tied to both at its barrel. The port via
    runs from the far plane's centre line, tied there, up through the near plane's antipad to the near plane's top
    surface (z = 0), its strips joined at node Ntop. The port's other terminal is the antipad's rim: every near-plane
    mesh node within one mesh pitch outside the antipad, tied together (the plate all round the via):
    .external Ntop Nring0."""
    g = pair_geometry(c)
    tp = c["plane_t_mm"]
    z_near = -tp / 2
    z_far = -(tp + c["cavity_mm"]) - tp / 2
    r_mid = g["r_mm"] - c["plating_mm"] / 2
    lines = [f"* via pair across a plane pair, case {c['name']} (tools/fasthenry/make_cases.py)", ".units mm",
             f".default sigma={SIGMA_PER_MM:g}", ""]
    (px, py), (qx, qy) = g["port_xy"], g["return_xy"]
    body = [f"* return via at ({qx:g}, {qy:g}): shorts both planes", f"Nret x={qx:g} y={qy:g} z={z_near:g}"]
    seg, ends, _ = _barrel("ret", (qx, qy), r_mid, c["plating_mm"], z_near, z_far, "", nstrip)
    far_nodes, ties = _tie(ends)
    body += seg + ties
    near_nodes = [(f"Ngrett{k}", x, y) for k, (_, x, y) in enumerate(ends)]
    body += [f".equiv Nrett{k} Ngrett{k}" for k in range(len(ends))]
    body += [f"* port via at ({px:g}, {py:g}): from the far plane up through the near plane's antipad",
             f"Ntop x={px:g} y={py:g} z=0"]
    seg, ends, _ = _barrel("top", (px, py), r_mid, c["plating_mm"], 0.0, z_far, "", nstrip)
    nodes, ties = _tie(ends)
    far_nodes += nodes
    body += seg + ties
    # the ring contact: every plane mesh node within one pitch outside the antipad's rim, tied together
    ax, ay = plane_mm
    nx, ny = round(ax / mesh_mm), round(ay / mesh_mm)
    reach = g["antipad_r_mm"] + mesh_mm
    ring = []
    for i in range(math.floor((px - reach + ax / 2) / mesh_mm), math.ceil((px + reach + ax / 2) / mesh_mm) + 1):
        for j in range(math.floor((py - reach + ay / 2) / mesh_mm), math.ceil((py + reach + ay / 2) / mesh_mm) + 1):
            x, y = i * ax / nx - ax / 2, j * ay / ny - ay / 2
            if g["antipad_r_mm"] < math.hypot(x - px, y - py) <= reach:
                ring.append((x, y))
    near_nodes += [(f"Nring{k}", x, y) for k, (x, y) in enumerate(ring)]
    lines += _plane("near", z_near, tp, plane_mm, mesh_mm, near_nodes, [(px, py, g["antipad_r_mm"])])
    lines += _plane("far", z_far, tp, plane_mm, mesh_mm, far_nodes, [])
    lines += body + ["", f".equiv {' '.join(f'Nring{k}' for k in range(len(ring)))}", ""]
    lines += [".external Ntop Nring0", f".freq fmin={FREQ_HZ:g} fmax={FREQ_HZ:g} ndec=1", ".end", ""]
    return "\n".join(lines)


# ---- physical copper (Task 20c, ruling R20.5) -----------------------------------------------------------------------
# The cases above draw the decap as the plane model draws it (a body strip of pad width between the pad centres, a pad
# strip from the centre to the escape, the via top at one node), so they cannot show an error in that drawing. Task
# 20a's arbitration drew the board's own copper instead and found the plane model's decap ports +34 ... +77 % high.
# PHYS_CASES draw the copper as it is on the board, from each case's explicit list of pads (their outlines), tracks
# (round ends, as KiCad's) and vias (barrel and annular pad), rasterised as FastHenry planes on a lattice of pitch
# top_mesh_mm. Nothing here reads emsolver: the drawing is independent of the plane model's (README: physical copper).
# The loop closes as spec §4.3 defines the port: "near" ends both nets' vias on the near plane (the branch network
# alone, what pdn/plane/branch.py computes); "tied" runs the rail vias to the far plane and continues the GND vias
# through the cavity, tied to the far plane at the barrel (case 5's closure, as TIED_CASES). The port: a two-pad part
# (one rail and one GND pad) has the gap between its pads filled with copper over the pads' common width and cut at its
# middle, each cut edge one node (the full-wave's lumped port across the gap); any other part ties every node over its
# rail pads and every node over its GND pads (spec §4.2's ideal ties), the port between the two ties.
PHYS_TOP_MM = 0.025  # the top copper's raster pitch (the arbitration's: C30 +1.1 % at half of it)
PHYS = "phys"
NEAR = "near"
DEMO_STACK = {"top_t_mm": 0.035, "depth_mm": 0.1, "near_t_mm": 0.017, "cavity_mm": 0.075, "far_t_mm": 0.017}


def phys_decap(c: dict) -> dict:
    """The physical copper of a spec-6.4 decap case (CASES; the board validated.composite_board builds for it): pads
    pad_len x pad_w (rect) at x = -/+ pitch/2, through vias at via_xy with a pad of drill + 0.15 mm, and each escape a
    track of escape_w from the middle of the pad's outer edge to its via (none for via-in-pad). mm, this file's
    frame."""
    c = full(c)
    pads, tracks, vias = [], [], []
    for sign, role in ((-1, "rail"), (1, "ret")):
        cx = sign * c["pad_pitch_mm"] / 2
        pads.append([role, "rect", cx, 0.0, c["pad_len_mm"], c["pad_w_mm"], 0.0])
        for x, y in via_xy(c, sign):
            vias.append([role, x, y, c["via_drill_mm"], round(c["via_drill_mm"] + 0.15, 6)])
            if c["escape_mm"] > 0:
                tracks.append([role, cx + sign * c["pad_len_mm"] / 2, 0.0, x, y, c["escape_w_mm"]])
    stack = {"top_t_mm": c["top_t_mm"], "depth_mm": c["depth_mm"], "near_t_mm": c["plane_t_mm"],
             "cavity_mm": c["cavity_mm"], "far_t_mm": c["plane_t_mm"]}
    ax, ay = DECAP_PLANE
    return {"stack": stack, "window_mm": [-ax / 2, -ay / 2, ax / 2, ay / 2], "antipad_mm": c["antipad_mm"],
            "plating_mm": c["plating_mm"], "top_mesh_mm": PHYS_TOP_MM, "pads": pads, "tracks": tracks, "vias": vias}


# The demo board's footprints (examples/demo, rail +0V85_CORE over GND, board mm): every pad of the part on the rail or
# GND ("other": a pad on another net, not drawn, but it makes U3 a three-pad part, ports with ties), and the tracks and
# vias of those nets inside the window (validation/test_plane_mount.py checks the board still has exactly these). U3
# has no tracks and its vias are in its pads, so its pads are equipotential: drawn at 0.05 mm.
DEMO_FOOTPRINTS = {
    "C10": {"window_mm": [15.0, 12.5, 21.0, 18.5], "top_mesh_mm": PHYS_TOP_MM,
            "pads": [["rail", "roundrect", 17.225, 15.0, 0.9, 0.95, 0.25],
                     ["ret", "roundrect", 18.775, 15.0, 0.9, 0.95, 0.25]],
            "tracks": [["rail", 17.225, 15.0, 17.225, 16.0, 0.3], ["ret", 18.775, 15.0, 18.775, 16.0, 0.3]],
            "vias": [["rail", 17.225, 16.0, 0.3, 0.6], ["ret", 18.775, 16.0, 0.3, 0.6]]},
    "C30": {"window_mm": [63.0, 6.5, 69.0, 11.0], "top_mesh_mm": PHYS_TOP_MM,
            "pads": [["rail", "roundrect", 65.68, 10.0, 0.46, 0.4, 0.25],
                     ["ret", "roundrect", 66.32, 10.0, 0.46, 0.4, 0.25]],
            "tracks": [["rail", 65.68, 10.0, 65.68, 9.4, 0.2], ["ret", 66.32, 10.0, 66.32, 10.6, 0.2]],
            "vias": [["rail", 65.68, 9.4, 0.3, 0.6], ["ret", 66.32, 10.6, 0.3, 0.6]]},
    "U1": {"window_mm": [68.5, 10.5, 76.5, 18.5], "top_mesh_mm": PHYS_TOP_MM,
           "pads": [["rail", "circle", x, y, 0.5, 0.5, 0.0] for x in (71.0, 72.0, 73.0) for y in (15.0, 14.0, 13.0)]
           + [["ret", "circle", 74.0, 15.0, 0.5, 0.5, 0.0], ["ret", "circle", 74.0, 13.0, 0.5, 0.5, 0.0]],
           "tracks": [["rail", vx, vy, vx + dx, vy + dy, 0.2] for vx, vy in ((71.5, 14.5), (72.5, 14.5), (71.5, 13.5),
                                                                              (72.5, 13.5))
                      for dx, dy in ((-0.5, 0.5), (0.5, 0.5), (-0.5, -0.5), (0.5, -0.5))]
           + [["ret", 74.0, 15.0, 74.0, 15.9, 0.25], ["ret", 74.0, 13.0, 74.0, 13.9, 0.25]],
           "vias": [["rail", x, y, 0.3, 0.6] for x, y in ((71.5, 14.5), (72.5, 14.5), (71.5, 13.5), (72.5, 13.5))]
           + [["ret", 74.0, 15.9, 0.3, 0.6], ["ret", 74.0, 13.9, 0.3, 0.6]]},
    "U3": {"window_mm": [8.0, 16.0, 16.0, 24.0], "top_mesh_mm": 0.05,
           "pads": [["rail", "rect", 10.4, 20.0, 2.4, 3.0, 0.0], ["ret", "rect", 13.6, 20.0, 2.4, 3.0, 0.0],
                    ["other", "rect", 12.0, 17.4, 1.0, 0.8, 0.0]],
           "tracks": [],
           "vias": [["rail", x, y, 0.3, 0.6] for x in (9.9, 10.9) for y in (19.0, 20.0, 21.0)]
           + [["ret", x, y, 0.3, 0.6] for x in (13.1, 14.1) for y in (19.0, 20.0, 21.0)]},
}
# Validation case 7's two-pad parts (validation/test_fullwave_vs_2d.py, cases.plane_pair_board's pins; Task 20d item
# 3): 0.5 mm square pads at -/+0.5 mm, a through via in each pad (0.2 mm drill, 0.4 mm pad), F.Cu | 0.1 mm | GND In1 |
# 0.2 mm | VDD In2, 35 um copper. The board draws no antipad: the plane model's fallback, barrel radius + 0.2 mm, is
# drawn here (0.65 mm across). On a 10 x 6 mm window, as the Task 11 footprints.
CASE7_FOOTPRINT = {"stack": {"top_t_mm": 0.035, "depth_mm": 0.1, "near_t_mm": 0.035, "cavity_mm": 0.2,
                             "far_t_mm": 0.035},
                   "window_mm": [-5.0, -3.0, 5.0, 3.0], "antipad_mm": 0.65, "plating_mm": 0.025,
                   "top_mesh_mm": PHYS_TOP_MM,
                   "pads": [["rail", "rect", -0.5, 0.0, 0.5, 0.5, 0.0], ["ret", "rect", 0.5, 0.0, 0.5, 0.5, 0.0]],
                   "tracks": [], "vias": [["rail", -0.5, 0.0, 0.2, 0.4], ["ret", 0.5, 0.0, 0.2, 0.4]]}


def _case7(stack: dict | None = None, **change) -> dict:
    """CASE7_FOOTPRINT with `change` (and `stack`'s entries) replaced."""
    c = json.loads(json.dumps(CASE7_FOOTPRINT))
    c["stack"].update(stack or {})
    return {**c, **change}


# The plane model's via-in-pad term (pdn/plane/ports.py, Task 20d fix round 1, ruling R20.11) is empirical. Its fit
# set (validation/README.md, "The via-in-pad term") is via_in_pad_phys, via_in_pad_thick_phys, case7_0402 and these
# variants of case 7's 0402 (one parameter changed; only the tied closure where the near deck would be case 7's own).
FIT_VARIANTS = {
    "case7_0402_cavity0p4": (_case7(stack={"cavity_mm": 0.4}), (TIED,), "cavity 0.4 mm"),
    "case7_0402_depth0p05": (_case7(stack={"depth_mm": 0.05}), (TIED, NEAR), "depth 0.05 mm"),
    "case7_0402_depth0p2": (_case7(stack={"depth_mm": 0.2}), (TIED, NEAR), "depth 0.2 mm"),
    "case7_0402_pads0p35": (_case7(pads=[["rail", "rect", -0.5, 0.0, 0.35, 0.35, 0.0],
                                         ["ret", "rect", 0.5, 0.0, 0.35, 0.35, 0.0]]), (TIED, NEAR), "pads 0.35 mm"),
}
# Its held-out set, declared before the fit and never scored in it: case 7's 0402 with one parameter changed (antipad
# 1.0 mm, cavity 0.1 mm, drill 0.3 mm with a 0.5 mm via pad), the same 0402 with its vias moved out of the pads, half
# out (via centre r_pad / 2 = 0.1 mm beyond the pad edge, the via pad overlapping the pad) and abutting (r_pad = 0.2 mm
# beyond: the via pad touches the pad edge, joined to it by a 0.25 mm track, as a board connects them), and an 0603
# (KiCad C_0603_1608Metric pads, 0.9 x 0.95 mm roundrect at -/+0.775 mm) with a via in each pad (0.3 mm drill, 0.6 mm
# pad, 0.9 mm antipad) on case 7's stack. Where the near closure would be case 7's own deck (the antipad and the cavity
# are not drawn in it), only the tied closure is run.
HELD_OUT = {
    "case7_0402_antipad1p0": (_case7(antipad_mm=1.0), (TIED,), "antipad 1.0 mm"),
    "case7_0402_cavity0p1": (_case7(stack={"cavity_mm": 0.1}), (TIED,), "cavity 0.1 mm"),
    "case7_0402_drill0p3": (_case7(vias=[["rail", -0.5, 0.0, 0.3, 0.5], ["ret", 0.5, 0.0, 0.3, 0.5]]), (TIED, NEAR),
                            "drill 0.3 mm, via pad 0.5 mm"),
    "case7_0402_half_in_pad": (_case7(vias=[["rail", -0.85, 0.0, 0.2, 0.4], ["ret", 0.85, 0.0, 0.2, 0.4]]),
                               (TIED, NEAR), "vias half out of the pads (escape 0.1 mm)"),
    "case7_0402_abutting": (_case7(vias=[["rail", -0.95, 0.0, 0.2, 0.4], ["ret", 0.95, 0.0, 0.2, 0.4]],
                                   tracks=[["rail", -0.75, 0.0, -0.95, 0.0, 0.25],
                                           ["ret", 0.75, 0.0, 0.95, 0.0, 0.25]]),
                            (TIED, NEAR), "vias abutting the pads (escape 0.2 mm)"),
    "via_in_pad_0603": (_case7(antipad_mm=0.9,
                               pads=[["rail", "roundrect", -0.775, 0.0, 0.9, 0.95, 0.25],
                                     ["ret", "roundrect", 0.775, 0.0, 0.9, 0.95, 0.25]],
                               vias=[["rail", -0.775, 0.0, 0.3, 0.6], ["ret", 0.775, 0.0, 0.3, 0.6]]),
                        (TIED, NEAR), "0603, a via in each pad"),
    # the final review's escape-width hand-over at the tangency (I2) and the strip term's ramp (M20d.13), declared
    # before that rule was chosen: case 7's 0402 with its vias 0.25 mm out of the pads (r_pad 0.2 < e < r_a 0.325, the
    # ramp, 50 um past abutting) on a 0.25 mm track, and the 0603 above with each via's pad tangent to its pad (e =
    # r_pad = 0.3 mm), joined by a 0.25 mm track
    "case7_0402_ramp": (_case7(vias=[["rail", -1.0, 0.0, 0.2, 0.4], ["ret", 1.0, 0.0, 0.2, 0.4]],
                               tracks=[["rail", -0.75, 0.0, -1.0, 0.0, 0.25], ["ret", 0.75, 0.0, 1.0, 0.0, 0.25]]),
                        (TIED, NEAR), "vias 0.25 mm out of the pads, in the strip term's ramp"),
    "via_tangent_0603": (_case7(antipad_mm=0.9,
                                pads=[["rail", "roundrect", -0.775, 0.0, 0.9, 0.95, 0.25],
                                      ["ret", "roundrect", 0.775, 0.0, 0.9, 0.95, 0.25]],
                                tracks=[["rail", -1.225, 0.0, -1.525, 0.0, 0.25],
                                        ["ret", 1.225, 0.0, 1.525, 0.0, 0.25]],
                                vias=[["rail", -1.525, 0.0, 0.3, 0.6], ["ret", 1.525, 0.0, 0.3, 0.6]]),
                         (TIED, NEAR), "0603, each via's pad tangent to its pad (escape 0.3 mm) on a 0.25 mm track"),
}
PHYS_CASES = ([dict(name=f"{c['name']}_{PHYS}_{TIED}", kind=PHYS, closure=TIED, footprint=c["name"], **phys_decap(c))
               for c in CASES]
              + [dict(name=f"{c['name']}_{PHYS}_{NEAR}", kind=PHYS, closure=NEAR, footprint=c["name"], **phys_decap(c))
                 for c in CASES]
              + [dict(name=f"demo_{ref}_{NEAR}", kind=PHYS, closure=NEAR, footprint=f"examples/demo {ref}",
                      stack=DEMO_STACK, antipad_mm=1.0, plating_mm=0.025, **fp) for ref, fp in DEMO_FOOTPRINTS.items()]
              + [dict(name=f"case7_0402_{closure}", kind=PHYS, closure=closure, footprint="validation case 7 0402",
                      **CASE7_FOOTPRINT) for closure in (TIED, NEAR)]
              + [dict(name=f"{name}_{closure}", kind=PHYS, closure=closure,
                      footprint=f"validation case 7 0402, {what} (via-in-pad fit set)", **fp)
                 for name, (fp, closures, what) in FIT_VARIANTS.items() for closure in closures]
              + [dict(name=f"{name}_{closure}", kind=PHYS, closure=closure,
                      footprint=f"validation case 7 0402, {what} (held out)" if name.startswith("case7") else
                      f"{what} (held out)", **fp)
                 for name, (fp, closures, what) in HELD_OUT.items() for closure in closures])
SECTIONS = (("cases", CASES), ("tied_cases", TIED_CASES), ("multi_pin_cases", BGA_CASES), ("pair_cases", PAIR_CASES),
            ("phys_cases", PHYS_CASES))


def phys_pad(pad: list):
    """A pad [role, shape, cx, cy, sx, sy, roundrect ratio] as a shapely polygon (board-frame sizes: no rotation)."""
    import shapely
    from shapely.geometry import Point, box

    _, shape, cx, cy, sx, sy, rr = pad
    if shape == "circle":
        return Point(cx, cy).buffer(sx / 2, quad_segs=16)
    if shape == "roundrect" and rr > 0:
        r = min(rr, 0.5) * min(sx, sy)
        return box(cx - sx / 2 + r, cy - sy / 2 + r, cx + sx / 2 - r, cy + sy / 2 - r).buffer(r, quad_segs=16)
    if shape != "rect":
        raise ValueError(f"pad shape {shape!r} not drawn")
    return shapely.box(cx - sx / 2, cy - sy / 2, cx + sx / 2, cy + sy / 2)


def _two_pad_gap(c: dict):
    """A two-pad part's gap fill: (rail fill, GND fill, cut) with cut = (axis 0 x / 1 y, position, lo, hi): the band
    between the pads over their common width, split at its middle. None for any other part."""
    from shapely.geometry import box

    if sorted(p[0] for p in c["pads"]) != ["rail", "ret"]:
        return None
    (ax0, ay0, ax1, ay1), (bx0, by0, bx1, by1) = (phys_pad(p).bounds for p in sorted(c["pads"], key=lambda p: p[0]))
    for axis in (0, 1):
        a0, a1, b0, b1 = (ax0, ax1, bx0, bx1) if axis == 0 else (ay0, ay1, by0, by1)
        lo, hi = (max(ay0, by0), min(ay1, by1)) if axis == 0 else (max(ax0, bx0), min(ax1, bx1))
        if hi <= lo:
            continue
        if a1 < b0:  # rail pad below (left of) the GND pad along the axis
            m = (a1 + b0) / 2
            spans = ((a1, m), (m, b0))
        elif b1 < a0:
            m = (b1 + a0) / 2
            spans = ((m, a0), (b1, m))
        else:
            continue
        fills = [box(s0, lo, s1, hi) if axis == 0 else box(lo, s0, hi, s1) for s0, s1 in spans]
        return fills[0], fills[1], (axis, m, lo, hi)
    raise ValueError(f"{c['name']}: the two pads overlap or share no width: no gap port")


class _Lattice:
    """The kept nodes of a raster of `geom` on the lattice of pitch p anchored at 0 (node centres at (k + 1/2) p), one
    FastHenry plane per connected piece; a node is kept where at least half its p x p cell is copper."""

    def __init__(self, name: str, geom, z: float, p: float, thick: float):
        import numpy as np
        import shapely
        from shapely.geometry import box

        self.name, self.z, self.p, self.thick = name, z, p, thick
        self.pieces = []  # (xs, ys, keep)
        for k, piece in enumerate(getattr(geom, "geoms", [geom])):
            bx0, by0, bx1, by1 = piece.bounds
            i0, j0 = math.floor(bx0 / p + 1e-6), math.floor(by0 / p + 1e-6)
            i1, j1 = math.ceil(bx1 / p - 1e-6), math.ceil(by1 / p - 1e-6)
            xs = (np.arange(i0, i1) + 0.5) * p
            ys = (np.arange(j0, j1) + 0.5) * p
            cells = np.array([box(x - p / 2, y - p / 2, x + p / 2, y + p / 2) for x in xs for y in ys], dtype=object)
            cover = np.asarray(shapely.area(shapely.intersection(cells, piece))).reshape(len(xs), len(ys))
            self.pieces.append((xs, ys, cover >= 0.5 * p * p - 1e-12))
        self.nodes: list[list[tuple[str, float, float]]] = [[] for _ in self.pieces]

    def kept(self):
        """(piece, x, y) of every kept node."""
        import numpy as np

        for k, (xs, ys, keep) in enumerate(self.pieces):
            ii, jj = np.nonzero(keep)
            for i, j in zip(ii, jj):
                yield k, float(xs[i]), float(ys[j])

    def nearest(self, x: float, y: float) -> tuple[int, float, float]:
        return min(self.kept(), key=lambda n: (n[1] - x) ** 2 + (n[2] - y) ** 2)

    def node(self, name: str, x: float, y: float, snap: bool = True) -> str:
        """Declare node `name` at the kept node nearest (x, y) (snap) or at the kept node at (x, y)."""
        k, sx, sy = self.nearest(x, y)
        if not snap and math.hypot(sx - x, sy - y) > 1e-9:
            raise ValueError(f"{name}: no kept node at ({x}, {y})")
        self.nodes[k].append((name, sx, sy))
        return name

    def lines(self) -> list[str]:
        import numpy as np

        out = []
        for k, (xs, ys, keep) in enumerate(self.pieces):
            z = self.z
            out += [(f"G{self.name}{k} x1={xs[0]:.6f} y1={ys[0]:.6f} z1={z:g} x2={xs[-1]:.6f} y2={ys[0]:.6f} "
                     f"z2={z:g} x3={xs[-1]:.6f} y3={ys[-1]:.6f} z3={z:g}"),
                    f"+ thick={self.thick:g} seg1={len(xs) - 1} seg2={len(ys) - 1} nhinc=3 rh=2"]
            out += [f"+ {n} ({x:.6f},{y:.6f},{z:g})" for n, x, y in self.nodes[k]]
            ii, jj = np.nonzero(~keep)
            out += [f"+ hole point ({xs[i]:.6f},{ys[j]:.6f},{z:g})" for i, j in zip(ii, jj)]
            out.append("")
        return out


def _equiv(names: list[str]) -> list[str]:
    """.equiv lines tying every name (40 a line, each with the first name: FastHenry's line length)."""
    return [".equiv " + " ".join([names[0], *names[k:k + 39]]) for k in range(1, len(names), 39)]


def inp_phys(c: dict, mesh_mm: float = MESH_MM, top_mm: float | None = None) -> str:
    """FastHenry input of a physical-copper case (PHYS_CASES, comment above): the top copper of each net (its pads,
    tracks with round ends, via pads; a two-pad part's half of the gap fill) rasterised at top_mm (default the case's
    top_mesh_mm), 35 um thick at the top copper's centre line; each via 8 plating strips from there to the plane's
    centre line, each strip's top tied to the nearest copper node of its net, its bottom to the plane node under it;
    the planes the case's window meshed at mesh_mm (as _plane, corners on the window), the near plane with an antipad
    (antipad_mm) round each rail via in the tied closure; the port as the comment above says."""
    from shapely.geometry import LineString, Point
    from shapely.ops import unary_union

    p_top = top_mm or c["top_mesh_mm"]
    st = c["stack"]
    z_top = st["top_t_mm"] / 2
    z_near = -st["depth_mm"] - st["near_t_mm"] / 2
    z_far = -(st["depth_mm"] + st["near_t_mm"] + st["cavity_mm"]) - st["far_t_mm"] / 2
    tied = c["closure"] == TIED
    if c["closure"] not in (TIED, NEAR):
        raise ValueError(f"{c['name']}: closure {c['closure']!r} not in ({TIED!r}, {NEAR!r})")
    shapes = {"rail": [], "ret": []}
    for pad in c["pads"]:
        if pad[0] in shapes:  # "other": another net's pad, not drawn
            shapes[pad[0]].append(phys_pad(pad))
    for role, x0, y0, x1, y1, w in c["tracks"]:
        shapes[role].append(LineString([(x0, y0), (x1, y1)]).buffer(w / 2, quad_segs=16))
    for role, x, y, _, d in c["vias"]:
        shapes[role].append(Point(x, y).buffer(d / 2, quad_segs=16))
    gap = _two_pad_gap(c)
    if gap is not None:
        shapes["rail"].append(gap[0])
        shapes["ret"].append(gap[1])
    tops = {role: _Lattice(tag, unary_union(shapes[role]), z_top, p_top, st["top_t_mm"])
            for role, tag in (("rail", "topr"), ("ret", "topg"))}
    lines = [f"* physical copper, case {c['name']} ({c['footprint']}; tools/fasthenry/make_cases.py)", ".units mm",
             f".default sigma={SIGMA_PER_MM:g}", ""]
    ties = []
    if gap is not None:  # the cut: each side's column (row) of nodes nearest it, within the pads' common width
        axis, m, lo, hi = gap[2]
        ends = {}
        for role, tag in (("rail", "r"), ("ret", "g")):
            lat = tops[role]
            _, sx, sy = lat.nearest(*((m, (lo + hi) / 2) if axis == 0 else ((lo + hi) / 2, m)))
            at = sx if axis == 0 else sy
            cut = [(x, y) for _, x, y in lat.kept() if abs((x, y)[axis] - at) < 1e-9
                   and lo - 1e-9 <= (x, y)[1 - axis] <= hi + 1e-9]
            names = [lat.node(f"Nc{tag}{n}", x, y, snap=False) for n, (x, y) in enumerate(cut)]
            ties += _equiv(names)
            ends[role] = names[0]
    else:  # ideal ties: every node over a pad of the net
        ends = {}
        for role, tag in (("rail", "r"), ("ret", "g")):
            lat = tops[role]
            pads = unary_union([phys_pad(p) for p in c["pads"] if p[0] == role])
            over = [q for q in lat.kept() if pads.buffer(1e-9).covers(Point(q[1], q[2]))]
            names = [lat.node(f"Nt{tag}{n}", x, y, snap=False) for n, (_, x, y) in enumerate(over)]
            ties += _equiv(names)
            ends[role] = names[0]
    near_nodes, far_nodes, near_holes, body = [], [], [], []
    plating = c["plating_mm"]
    for vid, (role, x, y, drill, _) in enumerate(c["vias"], start=1):
        r_mid = drill / 2 + plating / 2
        to_far = tied and role == "rail"
        what = ("to the far plane" if to_far else "to the near plane" +
                (", continued to the far plane and tied to it at the barrel" if tied else ""))
        body.append(f"* via {vid} ({role}) at ({x:g}, {y:g}) {what}")
        strip_w = 2 * r_mid * math.sin(math.pi / NSTRIP)
        if to_far:
            near_holes.append((x, y, c["antipad_mm"] / 2))
        for k in range(NSTRIP):
            a = 2 * math.pi * (k + 0.5) / NSTRIP
            xs, ys = x + r_mid * math.cos(a), y + r_mid * math.sin(a)
            seg = (f"w={strip_w:.5f} h={plating:g} wx={-math.sin(a):.5f} wy={math.cos(a):.5f} wz=0 "
                   "nwinc=1 nhinc=1")
            top = tops[role].node(f"Nv{vid}t{k}", xs, ys)
            body += [f"Nv{vid}a{k} x={xs:.5f} y={ys:.5f} z={z_top:g}",
                     f"Nv{vid}b{k} x={xs:.5f} y={ys:.5f} z={z_far if to_far else z_near:g}",
                     f"Ev{vid}s{k} Nv{vid}a{k} Nv{vid}b{k} {seg}", f".equiv Nv{vid}a{k} {top}"]
            (far_nodes if to_far else near_nodes).append((f"Ngv{vid}b{k}", xs, ys))
            body.append(f".equiv Nv{vid}b{k} Ngv{vid}b{k}")
            if tied and not to_far:
                body += [f"Nv{vid}x{k} x={xs:.5f} y={ys:.5f} z={z_far:g}", f"Ev{vid}x{k} Nv{vid}b{k} Nv{vid}x{k} {seg}",
                         f".equiv Nv{vid}x{k} Ngv{vid}x{k}"]
                far_nodes.append((f"Ngv{vid}x{k}", xs, ys))
    x0, y0, x1, y1 = c["window_mm"]
    for name, z, t, nodes, holes in (("near", z_near, st["near_t_mm"], near_nodes, near_holes),
                                     ("far", z_far, st["far_t_mm"], far_nodes, [])):
        if name == "far" and not tied:
            continue
        nx, ny = round((x1 - x0) / mesh_mm), round((y1 - y0) / mesh_mm)
        lines += [f"G{name} x1={x0:g} y1={y0:g} z1={z:g} x2={x1:g} y2={y0:g} z2={z:g} x3={x1:g} y3={y1:g} z3={z:g}",
                  f"+ thick={t:g} seg1={nx} seg2={ny} nhinc=3 rh=2"]
        lines += [f"+ {n} ({x:.5f},{y:.5f},{z:g})" for n, x, y in nodes]
        lines += [f"+ hole circle ({x:g},{y:g},{z:g},{r:g})" for x, y, r in holes] + [""]
    for role in ("rail", "ret"):
        lines += tops[role].lines()
    lines += body + ["", "* the port's ties"] + ties + [""]
    lines += [f".external {ends['rail']} {ends['ret']}", f".freq fmin={FREQ_HZ:g} fmax={FREQ_HZ:g} ndec=1", ".end", ""]
    return "\n".join(lines)


WRITERS: dict[str, Callable[[dict, float, tuple[float, float]], str]] = {"bga": inp_bga, "pair": inp_pair}


def case_inp(c: dict, mesh_mm: float, plane_mm: tuple[float, float] | None, closure: str = "far",
             nstrip: int = NSTRIP) -> str:
    """The FastHenry input of any case: plane_mm None is the case's own plane (decaps: DECAP_PLANE); closure other
    than "far" only for the spec-6.4 decap cases (a tied case has its own, c["closure"]); nstrip (strips per barrel)
    other than NSTRIP only for the pair cases (a study)."""
    kind = c.get("kind", "decap")
    own = c.get("closure")
    if closure != "far" and (kind != "decap" or own):
        raise ValueError(f"{c['name']}: closure {closure!r} applies to the spec-6.4 decap cases only")
    if nstrip != NSTRIP and kind != "pair":
        raise ValueError(f"{c['name']}: the strip count is a study knob of the pair cases only")
    if kind == "decap":
        return inp(c, mesh_mm, plane_mm or DECAP_PLANE, own or closure)
    if kind == "pair":
        return inp_pair(c, mesh_mm, plane_mm or tuple(c["plane_mm"]), nstrip)
    if kind == PHYS:
        if plane_mm is not None:
            raise ValueError(f"{c['name']}: a physical-copper case's planes are its window")
        return inp_phys(c, mesh_mm)
    return WRITERS[kind](c, mesh_mm, plane_mm or tuple(c["plane_mm"]))


def solve(text: str, binary: Path) -> float:
    """Run FastHenry on `text`; return the port inductance in H at FREQ_HZ (imag(Z) / omega)."""
    with tempfile.TemporaryDirectory(prefix="fh-") as tmp:
        p = Path(tmp) / "case.inp"
        p.write_text(text)
        subprocess.run([str(binary), p.name], cwd=tmp, check=True, capture_output=True)
        z = (Path(tmp) / "Zc.mat").read_text()
    m = re.search(r"([-+0-9.eE]+)\s*([-+][0-9.eE]+)j", z.split("\n", 2)[2])
    return float(m.group(2)) / (2 * math.pi * FREQ_HZ)


def derived(c: dict) -> dict:
    """What the plane model's harness needs of a case beyond its parameters, mm, in this file's frame (the planes'
    centre at 0): a decap case's far-closure contact (far_contact_xy, the reference mesh), or, tied, the centres of
    the vias tied to the far plane at their barrel (the near-plane net's); a BGA's vias (x, y, "rail" | "ret") and,
    with escapes, its pads (bga_layout); the pair's radius, spacing, antipad radius and via centres (pair_geometry)."""
    kind = c.get("kind", "decap")
    if kind == "decap" and c.get("closure") == TIED:
        return {"far_ties_xy": [list(xy) for xy in _near_net_xy(c)]}
    if kind == "decap":
        return {"far_contact_xy": list(far_contact_xy(c))}
    if kind == "bga":
        role = {True: "rail", False: "ret"}
        out = {"vias": [[x, y, role[r]] for _, (x, y), r in bga_layout(c)]}
        if c.get("escape_mm", 0) > 0:
            out["pads"] = [[x, y, role[r]] for (x, y), _, r in bga_layout(c)]
        return out
    if kind == "pair":
        return pair_geometry(c)
    if kind == PHYS:  # the copper is the geometry; tied: the vias tied to the far plane at their barrel (GND's)
        return {"far_ties_xy": [v[1:3] for v in c["vias"] if v[0] == "ret"]} if c["closure"] == TIED else {}
    raise ValueError(f"{c['name']}: unknown kind {kind!r}")


def _entry(c: dict, l_h: float, mesh_mm: float) -> dict:
    out = {"geometry": c, "reference_h": l_h, "source": "FastHenry", "inp": f"tools/fasthenry/cases/{c['name']}.inp"}
    if c.get("kind") == PHYS:
        x0, y0, x1, y1 = c["window_mm"]
        out["reference"] = (f"{FH_VERSION}; {FREQ_HZ:g} Hz; planes {x1 - x0:g} x {y1 - y0:g} mm meshed at {mesh_mm:g} "
                            f"mm; top copper rasterised at {c['top_mesh_mm']:g} mm")
    elif c.get("kind", "decap") != "decap" or c.get("closure"):  # "cases": in the document's "reference"
        px, py = c.get("plane_mm", DECAP_PLANE)
        out["reference"] = f"{FH_VERSION}; {FREQ_HZ:g} Hz; planes {px:g} x {py:g} mm meshed at {mesh_mm:g} mm"
    out["derived"] = derived(c)
    return out


def _plain(x):
    """x as JSON gives it back (tuples as lists)."""
    return json.loads(json.dumps(x))


def refresh_derived(doc: dict) -> dict:
    """doc with every case's "derived" entry recomputed from this file (no FastHenry run: the solved values are
    kept). A case whose geometry is not this file's (or that this file no longer defines) is refused: it needs --run."""
    defs = {c["name"]: full(c) for _, cs in SECTIONS for c in cs}
    out = json.loads(json.dumps(doc))
    for key, _ in SECTIONS:
        for e in out.get(key, []):
            name = e["geometry"].get("name")
            if name not in defs or e["geometry"] != _plain(defs[name]):
                raise ValueError(f"{name}: the JSON's geometry is not the one make_cases.py defines; rerun with --run")
            e["derived"] = _plain(derived(defs[name]))
    return out


def _merge(doc: dict | None, solved: dict[str, dict]) -> dict:
    """doc with each section's cases replaced by the solved ones (by name), the others kept, in SECTIONS order."""
    doc = dict(doc or {})
    doc.update({"schema": 1,
                "note": "Reference cases written by tools/fasthenry/make_cases.py; do not edit by hand. cases: decap "
                        "mounting inductance (spec 6.4, mount_l_validated); tied_cases: the same decaps with the far "
                        "closure tied to the far plane at the GND barrel and the port at the top, drawn as the plane "
                        "model draws them (ruling R11.11; the suite's, no longer case 5's); multi_pin_cases: BGA via "
                        "fields (case 5b); pair_cases: a via pair across a plane pair (ruling R11.1); phys_cases: the Task 11 and demo "
                        "footprints as their physical copper, closed in the near plane or tied (spec 8 case 5, "
                        "ruling R20.5). The last four check the plane model only.",
                "reference": f"{FH_VERSION}; {FREQ_HZ:g} Hz; planes {DECAP_PLANE[0]:g} x {DECAP_PLANE[1]:g} mm "
                             f"meshed at {MESH_MM:g} mm (cases; the other sections give their own)",
                "tolerance": 0.20})
    for key, defs in SECTIONS:
        have = {e["geometry"]["name"]: e for e in doc.get(key, [])}
        have.update({n: e for n, e in solved.items() if n in {c["name"] for c in defs}})
        doc[key] = [have[c["name"]] for c in defs if c["name"] in have]
    return doc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run", action="store_true", help="run FastHenry and write the JSON")
    ap.add_argument("--mesh", type=float, default=MESH_MM, help="plane mesh pitch, mm")
    ap.add_argument("--plane", type=float, nargs=2, default=None,
                    help="plane size x y, mm (default: each case's own, decaps 10 x 6, the others 10 x 10)")
    ap.add_argument("--only", nargs="+", help="case names (solved values merged into the JSON)")
    ap.add_argument("--binary", type=Path, default=BINARY)
    ap.add_argument("--jobs", type=int, default=1, help="FastHenry runs in parallel")
    ap.add_argument("--closure", choices=CLOSURES, default="far",
                    help="loop closure of the spec-6.4 decap cases; 'rail-via' is for comparison only: prints L, "
                         "writes no JSON and no cases/ (the tied cases have their own)")
    ap.add_argument("--strips", type=int, default=NSTRIP,
                    help="plating strips per barrel, pair cases only (a study: prints L, writes nothing)")
    ap.add_argument("--derived", action="store_true",
                    help="only recompute the JSON's \"derived\" entries (no FastHenry run, solved values kept)")
    a = ap.parse_args(argv)
    if a.derived:
        JSON_PATH.write_text(json.dumps(refresh_derived(json.loads(JSON_PATH.read_text())), indent=1) + "\n")
        print(JSON_PATH)
        return 0
    every = [full(case) for _, defs in SECTIONS for case in defs]
    unknown = set(a.only or ()) - {c["name"] for c in every}
    if unknown:
        ap.error(f"unknown case(s): {', '.join(sorted(unknown))}")
    todo = [c for c in every if not a.only or c["name"] in a.only]
    texts = [case_inp(c, a.mesh, tuple(a.plane) if a.plane else None, a.closure, a.strips) for c in todo]
    # only the reference set-up (far closure, the default mesh and planes) writes cases/ and the JSON; anything else
    # (a mesh or plane-size study, the rail-via closure) prints its numbers only
    reference = a.closure == "far" and a.mesh == MESH_MM and a.plane is None and a.strips == NSTRIP
    if reference:
        CASES_DIR.mkdir(exist_ok=True)
        for c, text in zip(todo, texts):
            (CASES_DIR / f"{c['name']}.inp").write_text(text)
    if a.run:
        solved = []
        with ThreadPoolExecutor(max_workers=a.jobs) as pool:
            # each value printed as it comes (in case order), so a run that fails later still shows the solved ones
            for c, l_h in zip(todo, pool.map(lambda t: solve(t, a.binary), texts)):
                solved.append(l_h)
                plane = a.plane or c.get("plane_mm", DECAP_PLANE)
                if c.get("kind") == PHYS:  # its window
                    plane = (c["window_mm"][2] - c["window_mm"][0], c["window_mm"][3] - c["window_mm"][1])
                print(f"{c['name']:24s} {l_h * 1e12:8.2f} pH ({c.get('closure', a.closure)} closure, planes "
                      f"{plane[0]:g} x {plane[1]:g} mm, mesh {a.mesh:g} mm, {a.strips} strips per barrel)", flush=True)
        if reference:
            old = json.loads(JSON_PATH.read_text()) if a.only and JSON_PATH.is_file() else None
            doc = _merge(old, {c["name"]: _entry(c, l_h, a.mesh) for c, l_h in zip(todo, solved)})
            JSON_PATH.write_text(json.dumps(doc, indent=1) + "\n")
            print(JSON_PATH)
    return 0


if __name__ == "__main__":
    sys.exit(main())
