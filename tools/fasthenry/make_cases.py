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
ties, the BGA pads and vias, the pair geometry. "local_cases" (LOCAL_CASES, plate-field-solve plan Task 2) are the
local field solve's references: path cases with a part's body strip drawn (body_lines), held-out decks, and windows of
whole boards and of Kria ports (WINDOW: inp_window rasterises the copper of a window JSON file that
validation/make_local_windows.py writes from the engine's window Board; this file reads that JSON, never emsolver).
A defined deck whose reference is not recorded yet is in PENDING: its input is written, the JSON has no entry for it.
See README.md for the FastHenry build and the modelling choices.

Coordinates in mm, z up: the bottom surface of the top (mounting) copper is z = 0. The decap's pads sit on the top
copper, the near plane's top surface is at z = -depth, the far plane's top surface at z = -(depth + t_plane +
cavity). Pad 1 (rail) is at x = -pitch/2, pad 2 (return) at x = +pitch/2; escapes run outward along x from the
pad's outer edge to the via.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise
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
PAIR_CASES = [dict(name="pair_2p5", s_over_r=2.5, **PAIR_COMMON), dict(name="pair_5", s_over_r=5.0, **PAIR_COMMON),
              # plate-field-solve Task 4 (ruling R4.3), the deck's convergence: pair_5 at half the mesh (fh_scale:
              # 0.025 mm cells; the ring contact pair_5's, 0.05 mm wide, as the field test's: review I2), the field
              # solver reading 69.82 and 70.41 pH at its 0.05 and 0.025 mm grids against pair_5's 73.80 pH (-5.39,
              # -4.60 %)
              dict(name="pair_5_fine", s_over_r=5.0, fh_scale=0.5, **PAIR_COMMON)]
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
            nstrip: int = NSTRIP, join: bool = True) -> tuple[list[str], list[tuple[str, float, float]], list[str]]:
    """A via barrel as nstrip plating strips on the circle r_mid around xy from z0 to z1 (as inp()): (lines, the
    strips' (x, y) at z1 as (name, x, y), the strips' end-node names at z1). Strip k's z0 end is node N<vid><tag>t<k>,
    at the same (x, y); the z0 ends are tied to node N<vid>, unless join is False (the caller ties each end: the
    window writer)."""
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
                  f"E{vid}{tag}s{k} N{vid}{tag}t{k} N{vid}{tag}b{k} {seg}"]
        if join:
            lines.append(f".equiv N{vid} N{vid}{tag}t{k}")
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


def inp_pair(c: dict, mesh_mm: float, plane_mm: tuple[float, float], nstrip: int = NSTRIP,
             ring_mm: float | None = None) -> str:
    """FastHenry input of a via pair (ruling R11.1): planes at z = -tp / 2 (near, top surface at 0) and below the
    cavity (far). The return via runs between the two planes' centre lines, tied to both at its barrel. The port via
    runs from the far plane's centre line, tied there, up through the near plane's antipad to the near plane's top
    surface (z = 0), its strips joined at node Ntop. The port's other terminal is the antipad's rim: every near-plane
    mesh node within ring_mm (None: one mesh pitch) outside the antipad, tied together (the plate all round the via):
    .external Ntop Nring0. case_inp gives ring_mm the unscaled mesh, so that fh_scale refines the mesh alone and the
    ring keeps its width (plate-field-solve Task 4, review I2)."""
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
    # the ring contact: every plane mesh node within ring_mm (one pitch) outside the antipad's rim, tied together
    ax, ay = plane_mm
    nx, ny = round(ax / mesh_mm), round(ay / mesh_mm)
    reach = g["antipad_r_mm"] + (mesh_mm if ring_mm is None else ring_mm)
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
# ---- path islands, bridges and pads on plates (copper-path plan, Task 5) ---------------------------------------------
# PATH_CASES draw a part whose current reaches the plane model through copper the plates do not hold (path islands and
# bridges, engine pdn/plane/paths.py), as the whole chain: the plates, the path copper, its vias, the part's pads, and
# the loop closed across the cavity by a short at one point of the plates (case 5's far closure, ruling R20.5: a barrel
# of 8 plating strips tied to both plates; the plane model's side is a zero-impedance short of that barrel's radius).
# Each case lists its copper (mm, this file's frame: z up, the bottom of F.Cu at z = 0): zones (rectangles on a layer,
# the holes listed on that layer cut out), tracks (round ends, as KiCad's), pads (rect), vias (barrel and annular
# pad), the shorts; "steer" fills are the plane model's only (a small GND fill beside the plates that keeps the layer
# the rail layer's nearest reference layer, so a pour stays a pour: the plane model pairs a rail fill layer with the
# nearest layer holding a reference fill), carrying no current, and FastHenry does not draw them. The plane model's
# harness builds its board from the same lists (pdn/plane/validated.path_board); nothing here reads emsolver.
# - The port: each pad of the part tied (one node, as the plane model ties a pad), the port between the part's rail
#   pad and its GND pad. A part with no GND pad (a regulator's 0R link) is measured against the copper under its rail
#   pad on the layer named ("under"): the plane model refers its tie to the plane under it.
# - FastHenry's copper: each (layer, net)'s zones less its holes as FastHenry non-uniform ground planes (file=NONE): the
#   zones themselves when none overlaps another or is cut by a hole, else the rectangles of the grid of their edges;
#   two such planes sharing an edge tied by point contacts every PATH_SEAM_MM along it; a pad on no zone of its net
#   a plane of its own (pads are copper: as the plane model's, an equipotential tie that the copper under it faces).
#   A plane's cells start at PATH_BASE_MM and are refined (halved) under every track within PATH_REACH_MM of it in z
#   (bands w/2 + d, 3d, 7d, 15d wide across it, d the dielectric between, cells from min(w/4, d/2) doubling band by
#   band) and round every contact (barrels: r/2; pads, a track's end and its entry into a plane: a quarter of their
#   size), decaying away.
#   A track is one segment between its ends outside the pads and zones of its net and layer (nwinc filaments across,
#   denser at the edges: rw=2), its ends tied to a pad's node, to the plane it enters (an equipotential rectangle its
#   width wide along the plane's edge and PATH_ENTRY_MM deep, equiv_rect) or to another track's end. A pad is an
#   equiv_rect over it on the planes of its net (its own included), what touches it joined to that node (.equiv).
# - A via's barrel (8 plating strips, as above) runs between the outermost layers whose copper of its net touches it,
#   each strip end tied to that copper: a point contact on the plane, a pad's node, or the track end at the via.
PATH = "path"
LAYERS = ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")
NET_TAG = {"VDD": "r", "GND": "g"}  # nets FastHenry draws (the other nets carry no current)
PATH_BASE_MM = 0.5  # a plane's coarsest cell (its initial grid)
PATH_SEAM_MM = 0.05  # the tie pitch along a seam between two planes of one copper piece, and its cells
PATH_REACH_MM = 1.0  # a plane is refined for tracks and contacts at most this far from it in z
PATH_NUDGE_MM = (1.3e-4, 0.7e-4)  # refinement rectangles' edges kept off the cells' edges (_clip)
PATH_ENTRY_MM = 0.004  # the depth of a track's entry into a plane (_Plane.equiv_rect)
PATH_FH_OPTS = ("-p", "seg", "-c", "1000")  # FastHenry's per-segment preconditioner (its default one takes many
# minutes to form here) and up to 1000 GMRES iterations (a solve that stops short of its tolerance fails)
WINDOW_FH_OPTS = ("-p", "off", "-c", "1500")  # the window decks' (Task 2b, ruling R2b.2): no preconditioner. On
# the Kria windows FastHenry's mesh basis holds duplicate meshes (a plane cell beside a notch of holes is drawn twice,
# once as a cell, once as a tree mesh), so every sparse preconditioner (the default cube one, -p seg, -p diag) is
# singular: "Error on factor: 3", exit 1 (local_kria_j_som240_1, after about 8 min); the local one (-p loc) converges
# slower than none. Unpreconditioned GMRES solves the consistent system, in more iterations (456 on that window at
# 0.1 mm): up to 1500, whose Krylov space (cap + 1 vectors of the mesh count, reserved at GMRES's start) is 5.4 GB at
# that window's 226,000 meshes
PATH_DC_HZ = 1.0  # the DC resistance deck's frequency (skin depth 66 mm)
PLATING_MM = 0.025


def _stack(h: float, g2: float = 0.2, g3: float = 0.2) -> dict:
    """F.Cu | h | In1.Cu | g2 | In2.Cu | g3 | B.Cu, 35 um copper (mm)."""
    return {"t_mm": 0.035, "gaps_mm": [h, g2, g3]}


def _link(x: float, w: float = 1.0) -> list:
    """R1, a regulator's 0R link: its VDD pad (1 x w mm) at (x, 0) on F.Cu, its SW pad 1.65 mm to the left (SW is not
    drawn by FastHenry)."""
    return [["R1", "2", "VDD", "F.Cu", x, 0.0, 1.0, w], ["R1", "1", "SW", "F.Cu", x - 1.65, 0.0, 1.0, 1.0]]


def _decap(ref: str, vdd: tuple[float, float], gnd: tuple[float, float], size: tuple[float, float]) -> list:
    return [[ref, "1", "VDD", "F.Cu", *vdd, *size], [ref, "2", "GND", "F.Cu", *gnd, *size]]


def _square(layer: str, x: float, y: float, side: float) -> list:
    return [layer, x - side / 2, y - side / 2, x + side / 2, y + side / 2]


def _path(name: str, what: str, gap: float = 0.2, **copper) -> dict:
    """A path case: its copper (comment above; lists default to empty), stack F.Cu | gap | In1 | 0.2 | In2 | 0.2 |
    B.Cu, the far closure's short at (5, 0) between F.Cu and In1 unless given."""
    return {"name": name, "kind": PATH, "what": what, "stack": _stack(gap), "zones": [], "steer": [], "holes": [],
            "tracks": [], "pads": [], "vias": [], "shorts": [[5, 0, 0.3, "F.Cu", "In1.Cu"]], **copper}


VRM = {"ports": [["R1", ["pad", "R1", "2"], ["under", "R1", "2", "In1.Cu"]]], "roles": {"vrm": "R1"}}
C1 = {"ports": [["C1", ["pad", "C1", "1"], ["pad", "C1", "2"]]], "roles": {"decaps": ["C1"]}}
PLATE = ["VDD", "F.Cu", 0, -5, 10, 5]  # the VDD plate on F.Cu of most cases (the F.Cu/In1 cavity)
POUR_VIAS = [-1.875, -0.625, 0.625, 1.875]


def _strip(w: float, h: float) -> dict:
    """R1's VDD pad feeds a w wide VDD trace on F.Cu, 20 mm from the pad's inner edge to the edge of the VDD plate on
    F.Cu (x 0..10, |y| <= 5) over GND on In1 (under everything, h below): the plate pair F.Cu/In1."""
    return _path(f"path_strip_w{w:g}_h{h:g}",
                 f"a {w:g} mm VDD trace 20 mm over GND {h:g} mm below, into the edge of a VDD plate", gap=h,
                 zones=[PLATE, ["GND", "In1.Cu", -23.5, -5, 10, 5]], tracks=[["VDD", "F.Cu", -20, 0, 1, 0, w]],
                 pads=_link(-20.5, max(1.0, w)), **VRM)


PATH_STRIPS = [_strip(w, h) for w in (0.2, 0.5, 2.0) for h in (0.1, 0.2, 0.4)]
_POUR = {"tracks": [["VDD", "F.Cu", -11.5, 0, -9.5, 0, 1.0]], "pads": _link(-12.0)}
PATH_OTHERS = [
    _path("path_l_via", "an L-shaped 0.3 mm VDD trace (10 + 10 mm) over GND on In1 ending on a via into the VDD "
          "plate on In2", zones=[["GND", "In1.Cu", -13, -3, 5, 18], ["VDD", "In2.Cu", -5, 8, 5, 18]],
          holes=[_square("In1.Cu", 0, 10, 0.8)],
          tracks=[["VDD", "F.Cu", -10, 0, 0, 0, 0.3], ["VDD", "F.Cu", 0, 0, 0, 10, 0.3]], pads=_link(-10.5),
          vias=[["VDD", 0, 10, 0.3, 0.6, "F.Cu", "B.Cu"]], shorts=[[0, 15, 0.3, "In1.Cu", "In2.Cu"]], **VRM),
    # the pour: a VDD fill on F.Cu with no GND under it on In1 (the steer fill keeps In1 the F.Cu rail's nearest
    # reference layer, so the pour is no plate of a cavity with In2); its return is the GND on In2, two layers down
    _path("path_pour_4via", "a 5 x 10 mm VDD pour on F.Cu fed at one end through a 2 mm, 1 mm wide stub, leaving "
          "through 4 vias into the VDD plate on In1; GND on In2 under everything",
          zones=[["VDD", "F.Cu", -10, -2.5, -0.2, 2.5], ["VDD", "In1.Cu", -0.8, -5, 10, 5],
                 ["GND", "In2.Cu", -16, -5, 10, 5]], steer=[["GND", "In1.Cu", 12, -5, 14, 5]],
          vias=[["VDD", -0.5, y, 0.3, 0.6, "F.Cu", "In1.Cu"] for y in POUR_VIAS],
          shorts=[[5, 0, 0.3, "In1.Cu", "In2.Cu"]], ports=[["R1", ["pad", "R1", "2"], ["under", "R1", "2", "In2.Cu"]]],
          roles={"vrm": "R1"}, **_POUR),
    # its DC resistance: the same VDD copper on F.Cu and the 4 barrels, their In1 ends tied (the entries shorted), its
    # cells a quarter of the others' (fh_scale; R 1.871, 1.887, 1.899 mOhm at 1, 1/2, 1/4: converging from below)
    _path("path_pour_4via_dc", "path_pour_4via's VDD copper alone (pad, stub, pour, 4 barrels to In1 tied): its DC "
          "resistance", zones=[["VDD", "F.Cu", -10, -2.5, -0.2, 2.5]],
          vias=[["VDD", -0.5, y, 0.3, 0.6, "F.Cu", "In1.Cu"] for y in POUR_VIAS], shorts=[], freq_hz=PATH_DC_HZ,
          fh_scale=0.25,
          ports=[["R1", ["pad", "R1", "2"], ["vias", "In1.Cu"]]], roles={"vrm": "R1"}, **_POUR),
    _path("path_far_ref", "a 0.3 mm VDD trace on F.Cu, 15 mm, with no copper under it on In1: its reference is the "
          "GND on In2; a via into the VDD plate on In1",
          zones=[["VDD", "In1.Cu", 0, -5, 10, 5], ["GND", "In2.Cu", -18.5, -5, 10, 5]],
          tracks=[["VDD", "F.Cu", -15, 0, 0.5, 0, 0.3]], pads=_link(-15.5),
          vias=[["VDD", 0.5, 0, 0.3, 0.6, "F.Cu", "In1.Cu"]], shorts=[[5.5, 0, 0.3, "In1.Cu", "In2.Cu"]],
          ports=[["R1", ["pad", "R1", "2"], ["under", "R1", "2", "In2.Cu"]]], roles={"vrm": "R1"}),
    _path("path_two_decaps", "two 0402 decaps on one 0.5 mm VDD trace to the F.Cu VDD plate (C1 at its far end, 20 "
          "mm out, C2 halfway), each GND pad's via into the GND on In1 under everything",
          zones=[PLATE, ["GND", "In1.Cu", -24, -5, 10, 5]], tracks=[["VDD", "F.Cu", -20.25, 0, 1, 0, 0.5]],
          pads=_decap("C1", (-20.25, 0), (-20.25, -1), (0.6, 0.5)) + _decap("C2", (-10, 0), (-10, -1), (0.6, 0.5)),
          vias=[["GND", x, -1, 0.2, 0.4, "F.Cu", "In1.Cu"] for x in (-20.25, -10)],
          ports=[[r, ["pad", r, "1"], ["pad", r, "2"]] for r in ("C1", "C2")], roles={"decaps": ["C1", "C2"]}),
]
XV = -10.25  # path_trace_over_own_gnd's and path_twin_narrow's C1 VDD pad
SPLIT = [["VDD", "F.Cu", -20, -5, -10, 5], PLATE]  # the F.Cu VDD plate split into A and B
SPLIT_C1 = dict(holes=[["F.Cu", -14.85, -0.35, -14.15, 0.35]], pads=_decap("C1", (-15.5, 0), (-14.5, 0), (0.5, 0.5)),
                **C1)
PATH_RULINGS = [
    # R3.8, R3.9: the reviewer's probe (engine tests: _decap_over_own_gnd_board); the In1 GND outside the plate is
    # the port's own GND pour island under the trace, the In2 GND under everything faces it where F.Cu holds nothing
    _path("path_trace_over_own_gnd", "a 0.2 mm, 10 mm VDD trace at h 0.2 mm over its own decap's GND pour island",
          zones=[PLATE, ["GND", "In1.Cu", -16, -5, 10, 5], ["GND", "In2.Cu", -16, -5, 10, 5]],
          tracks=[["VDD", "F.Cu", XV, 0, 1, 0, 0.2]], pads=_decap("C1", (XV, 0), (XV - 1, 0), (0.5, 0.6)),
          vias=[["GND", XV - 1, 0, 0.2, 0.4, "F.Cu", "B.Cu"]], **C1),
    # R3.8, R3.9: twin narrow strips, each the other's only return beyond the plates
    _path("path_twin_narrow", "a 0.2 mm VDD trace on F.Cu over a 0.2 mm GND trace on In1 (10 mm, C1's two islands), "
          "no plane beyond", zones=[PLATE, ["GND", "In1.Cu", 0, -5, 10, 5]],
          tracks=[["VDD", "F.Cu", XV, 0, 1, 0, 0.2], ["GND", "In1.Cu", XV - 1, 0, 1, 0, 0.2]],
          pads=_decap("C1", (XV, 0), (XV - 1, 0), (0.5, 0.6)), vias=[["GND", XV - 1, 0, 0.2, 0.4, "F.Cu", "In1.Cu"]],
          **C1),
    # R3.11, R3.12, R3.14: C1's GND current through two stitched GND pours the same way; its VDD current back on the
    # B.Cu VDD pour under them (the loop's return plane), up into the In2 VDD plate (the In1/In2 cavity) at x = 1
    _path("path_stacked_parallel", "GND pours A (F.Cu) and B (In1), 5 x 20 mm, stitched at both ends, carrying C1's "
          "GND current the same way into the In1 GND plate; C1's VDD current back on a VDD pour on B.Cu under them",
          zones=[["GND", "F.Cu", -21, -2.5, -1, 2.5], ["GND", "In1.Cu", -21, -2.5, 0, 2.5],
                 ["GND", "In1.Cu", 0, -5, 10, 5], ["VDD", "In2.Cu", 0, -5, 10, 5],
                 ["VDD", "B.Cu", -23.5, -3.5, 1.5, 3.5]],
          steer=[["GND", "In2.Cu", 12, -5, 14, 5]],
          pads=[["C1", "2", "GND", "F.Cu", -20.5, 0, 1.0, 5.0], ["C1", "1", "VDD", "F.Cu", -22.5, 0, 1.0, 5.0]],
          vias=([["GND", x, y, 0.2, 0.4, "F.Cu", "In1.Cu"] for x in (-20.5, -1.5) for y in (-2, 0, 2)]
                + [["VDD", -22.5, y, 0.3, 0.6, "F.Cu", "B.Cu"] for y in (-2, 0, 2)]
                + [["VDD", 1, y, 0.3, 0.6, "In2.Cu", "B.Cu"] for y in (-2, 0, 2)]),
          shorts=[[5, 0, 0.3, "In1.Cu", "In2.Cu"]], **C1),
    # R3.11, R3.12: a GND hairpin of one island (engine tests: _hairpin_board with pours); C1's VDD pad on the F.Cu
    # VDD plate, so its GND island alone carries the path
    _path("path_out_and_back", "C1's GND current out 20 mm on a 5 mm GND pour on F.Cu to a row of vias, back on a 5 "
          "mm GND pour on In1 under it into the In1 GND plate; C1's VDD pad on the F.Cu VDD plate",
          zones=[PLATE, ["GND", "F.Cu", -21, -2.5, -0.5, 2.5], ["GND", "In1.Cu", -21, -2.5, 0, 2.5],
                 ["GND", "In1.Cu", 0, -5, 10, 5]],
          pads=[["C1", "2", "GND", "F.Cu", -1, 0, 1.0, 5.0], ["C1", "1", "VDD", "F.Cu", 1, 0, 1.0, 5.0]],
          vias=[["GND", -20.5, y, 0.2, 0.4, "F.Cu", "In1.Cu"] for y in (-2, -1, 0, 1, 2)], **C1),
    # R3.13, R3.14: the GND island's cells under C1's pads face the port's own pads (pair candidates)
    _path("path_pad_over_own_pour", "an 0603 decap at the edge of the F.Cu VDD plate, its VDD pad on the plate, its "
          "GND pad over its own GND pour island on In1, fed by a via at the pad's outer end, the pour running back "
          "under the pads into the In1 GND plate",
          zones=[PLATE, ["GND", "In1.Cu", -3, -1.5, 0, 1.5], ["GND", "In1.Cu", 0, -5, 10, 5]],
          pads=_decap("C1", (0.55, 0), (-1.0, 0), (0.9, 0.95)), vias=[["GND", -1.3, 0, 0.3, 0.6, "F.Cu", "In1.Cu"]],
          **C1),
    # R2.5: C1 on piece A, the load's far closure on piece B
    _path("path_bridge_split_plane", "the F.Cu VDD plate split in two (A x -20..-10, B x 0..10), joined only by a 10 "
          "mm, 0.5 mm F.Cu trace; C1 on A, the loop closed across the cavity on B",
          zones=[*SPLIT, ["GND", "In1.Cu", -22, -6, 12, 6]], tracks=[["VDD", "F.Cu", -11, 0, 1, 0, 0.5]],
          vias=[["GND", -14.5, 0, 0.2, 0.4, "F.Cu", "In1.Cu"]], **SPLIT_C1),
    # R4.1: a port on islands of both nets
    _path("path_both_nets", "an 0603 decap whose VDD pad sits on a 0.3 mm VDD trace to the F.Cu plate and whose GND "
          "pad sits on a GND pour island on F.Cu, two vias into the GND on In1 under everything",
          zones=[PLATE, ["GND", "F.Cu", -10, -2, -7.1, 2], ["GND", "In1.Cu", -12, -5, 10, 5]],
          tracks=[["VDD", "F.Cu", -6, 0, 1, 0, 0.3]], pads=_decap("C1", (-6, 0), (-7.55, 0), (0.9, 0.95)),
          vias=[["GND", -9.5, y, 0.3, 0.6, "F.Cu", "In1.Cu"] for y in (-1, 1)], **C1),
]
# Mixed ports (ruling R8.2, Task 8b): vias on one net, a path island on the other. C46/C56 style: C1's VDD via in its
# pad into the In2 VDD plate (the In1/In2 cavity); its GND pad on a 0.25 mm F.Cu trace (5.3 mm) that runs through R2's
# GND pad (as Kria's runs through R51's and R50's: the mounting search stops there) to two GND vias into the In1 GND
# plate. J_SOM240_1 style: C1's GND pad's two vias into the In1 GND plate under the F.Cu VDD plate; its VDD pad in a
# hole of that plate 0.12 mm wider than the pad all round, joined to the plate by four 0.3 mm thermal spokes.
MIXED_TRACE = [["GND", "F.Cu", -7, 0, -9.6, 0, 0.25], ["GND", "F.Cu", -9.9, 0, -12, 0, 0.25],
               ["GND", "F.Cu", -12, 0, -12, 0.8, 0.25]]
SPOKES = [["VDD", "F.Cu", -3, y0, -3, y1, 0.3] for y0, y1 in ((0.4, 0.75), (-0.4, -0.75))]
SPOKES += [["VDD", "F.Cu", x0, 0, x1, 0, 0.3] for x0, x1 in ((-3.4, -3.75), (-2.6, -2.25))]
PATH_MIXED = [
    _path("path_mixed_gnd_trace", "an 0402 whose VDD via in its pad enters the In2 VDD plate and whose GND pad's "
          "0.25 mm F.Cu trace (5.3 mm, through R2's GND pad) ends on two vias into the In1 GND plate",
          zones=[["GND", "In1.Cu", -16, -5, 10, 5], ["VDD", "In2.Cu", -16, -5, 10, 5]],
          holes=[_square("In1.Cu", -6, 0, 0.8)], tracks=MIXED_TRACE,
          pads=[*_decap("C1", (-6, 0), (-7, 0), (0.59, 0.64)), ["R2", "1", "GND", "F.Cu", -9.75, 0, 0.59, 0.64],
                ["R2", "2", "SW", "F.Cu", -9.75, 1.0, 0.59, 0.64]],
          vias=[["VDD", -6, 0, 0.2, 0.4, "F.Cu", "In2.Cu"],
                *(["GND", -12, y, 0.2, 0.4, "F.Cu", "In1.Cu"] for y in (0, 0.8))],
          shorts=[[5, 0, 0.3, "In1.Cu", "In2.Cu"]], **C1),
    _path("path_mixed_rail_spokes", "a decap on the F.Cu VDD plate over the In1 GND plate: its GND pad's two vias into "
          "In1, its VDD pad 0.12 mm inside a hole of the F.Cu plate joined to it by four 0.3 mm spokes",
          zones=[["VDD", "F.Cu", -10, -5, 10, 5], ["GND", "In1.Cu", -10, -5, 10, 5]],
          holes=[["F.Cu", -3.62, -0.62, -2.38, 0.62], ["F.Cu", -1.62, -0.62, -0.38, 0.62]], tracks=SPOKES,
          pads=_decap("C1", (-3, 0), (-1, 0), (1.0, 1.0)),
          vias=[["GND", -1, y, 0.2, 0.4, "F.Cu", "In1.Cu"] for y in (-0.25, 0.25)], **C1),
]
# Held out (ruling R8.5; "(held out)" ends each one's description): written and solved before any fix for
# path_mixed_rail_spokes was scored. Each clearance in the F.Cu VDD plate is 0.12 mm round the GND copper it holds (pad,
# track, via pads), as the spokes case's pad holes.
# H1, path_mixed_rail_spokes_far: the spokes case with its two GND vias 2 mm beyond the GND pad's outer edge, on a
# 0.25 mm F.Cu track (a T to the two vias). H2, path_on_plate_gnd_vias: an 0402-like decap whose VDD pad lies in the
# F.Cu VDD plate (no relief) and whose GND pad sits in a clearance of that plate, two vias beside it (the same T) into
# the In1 GND plate. H3 (ruling R8.6), path_on_plate_via_in_pad: H2's pads, plate and clearance, its two GND vias inside
# the GND pad (via in pad, no track), 0.26 mm apart across the pad (their barrels, drill / 2 + plating, clear of each
# other: the plane model refuses overlapping barrels), their annular pads 0.01 mm past its edges.
FAR_T = [["GND", "F.Cu", -1, 0, 1.5, 0, 0.25], *(["GND", "F.Cu", 1.5, 0, 1.5, y, 0.25] for y in (0.25, -0.25))]
NEAR_T = [["GND", "F.Cu", -2, 0, -1.4, 0, 0.25], *(["GND", "F.Cu", -1.4, 0, -1.4, y, 0.25] for y in (0.25, -0.25))]
PATH_HELD_OUT = [
    _path("path_mixed_rail_spokes_far", "path_mixed_rail_spokes with its two GND vias 2 mm beyond the GND pad's outer "
          "edge, on a 0.25 mm F.Cu track in a 0.12 mm clearance of the F.Cu VDD plate (held out)",
          zones=[["VDD", "F.Cu", -10, -5, 10, 5], ["GND", "In1.Cu", -10, -5, 10, 5]],
          holes=[["F.Cu", -3.62, -0.62, -2.38, 0.62], ["F.Cu", -1.62, -0.62, -0.38, 0.62],
                 ["F.Cu", -0.38, -0.245, 1.18, 0.245], ["F.Cu", 1.18, -0.57, 1.82, 0.57]], tracks=[*SPOKES, *FAR_T],
          pads=_decap("C1", (-3, 0), (-1, 0), (1.0, 1.0)),
          vias=[["GND", 1.5, y, 0.2, 0.4, "F.Cu", "In1.Cu"] for y in (-0.25, 0.25)], **C1),
    _path("path_on_plate_gnd_vias", "an 0402-like decap whose VDD pad lies in the F.Cu VDD plate (no relief) and whose "
          "GND pad sits in a 0.12 mm clearance of that plate with two vias beside it into the In1 GND plate (held out)",
          zones=[["VDD", "F.Cu", -10, -5, 10, 5], ["GND", "In1.Cu", -10, -5, 10, 5]],
          holes=[["F.Cu", -2.415, -0.57, -1.08, 0.57]], tracks=NEAR_T,
          pads=_decap("C1", (-3, 0), (-2, 0), (0.59, 0.64)),
          vias=[["GND", -1.4, y, 0.2, 0.4, "F.Cu", "In1.Cu"] for y in (-0.25, 0.25)], **C1),
    _path("path_on_plate_via_in_pad", "path_on_plate_gnd_vias (the same pads, plate and clearance) with its two GND "
          "vias inside the GND pad (via in pad, no track) into the In1 GND plate (held out)",
          zones=[["VDD", "F.Cu", -10, -5, 10, 5], ["GND", "In1.Cu", -10, -5, 10, 5]],
          holes=[["F.Cu", -2.415, -0.57, -1.08, 0.57]],
          pads=_decap("C1", (-3, 0), (-2, 0), (0.59, 0.64)),
          vias=[["GND", -2, y, 0.2, 0.4, "F.Cu", "In1.Cu"] for y in (-0.13, 0.13)], **C1),
]
# KiCad's form of a thermal relief (ruling R10.2): the spokes cases with their four spokes stored in the F.Cu VDD
# plate's fill ("fill_tracks": copper of the fill of their net and layer, as KiCad stores a relief's spokes in the
# zone's filled_polygon) in place of tracks, so C1's VDD pad touches its plate. The same copper: FastHenry draws fill
# tracks as tracks, so each deck is its spokes case's but for its first line, and its reference is that case's solve
# ("same_deck": no FastHenry run of its own; _merge copies it).
PATH_FILL = [
    _path(name, f"{base} with its four spokes in the F.Cu VDD plate's fill (KiCad's form of a thermal relief): the "
          "same copper and FastHenry deck", same_deck=base,
          **{**{k: v for k, v in c.items() if k not in ("name", "kind", "what")},
             "tracks": [t for t in c["tracks"] if t not in SPOKES], "fill_tracks": SPOKES})
    for name, base in (("path_rail_spokes_in_fill", "path_mixed_rail_spokes"),
                       ("path_rail_spokes_far_in_fill", "path_mixed_rail_spokes_far"))
    for c in PATH_MIXED + PATH_HELD_OUT if c["name"] == base]
# The two-net bridge (R3b.7 (c)): both plates split at one place, crossed by one VDD trace and one GND trace 5 mm
# apart; the plane model sums the two crossings in series. Gated like every other path case (ruling R10.1); measured
# 0.940 x FastHenry with the body strip left out (R8.6 (a); 0.975 x before), the model low
PATH_TWO_NETS = [
    _path("path_bridge_two_nets", "the F.Cu VDD plate (A x -16..-10, B x 0..6, |y| <= 4) and the In1 GND under it "
          "both split at x -10..0, crossed by a 1 mm VDD trace (F.Cu, y -2.5) and a 1 mm GND trace (In1, y 2.5); GND "
          "on B.Cu under everything, joined to the GND piece of B; C1 on A, the loop closed on B",
          zones=[["VDD", "F.Cu", -16, -4, -10, 4], ["VDD", "F.Cu", 0, -4, 6, 4], ["GND", "In1.Cu", -17, -4, -10, 4],
                 ["GND", "In1.Cu", 0, -4, 7, 4], ["GND", "B.Cu", -17, -4, 7, 4]],
          holes=[["F.Cu", -12.85, -0.35, -12.15, 0.35]], pads=_decap("C1", (-13.5, 0), (-12.5, 0), (0.5, 0.5)),
          tracks=[["VDD", "F.Cu", -11, -2.5, 1, -2.5, 1.0], ["GND", "In1.Cu", -11, 2.5, 1, 2.5, 1.0]],
          vias=[["GND", -12.5, 0, 0.2, 0.4, "F.Cu", "In1.Cu"], ["GND", 6.5, -3.5, 0.3, 0.6, "In1.Cu", "B.Cu"]],
          shorts=[[3.5, 0, 0.3, "F.Cu", "In1.Cu"]], **C1),
]
# The plate-pad form (known limit): a rail pad lying on its plate, the return entering the
# planes at the other pad's vias. FastHenry's L grows with the pitch (the plate copper between the pads); the 2D chain
# with no body strip reads the same at every pitch, 15 to 55 % low; with the two-pad body strip kept, above it.
PATH_PLATE_PAD = [
    _path(name, f"a decap whose VDD pad lies in the F.Cu VDD plate (no relief, no via) {pitch:g} mm from its GND pad, "
          "which sits in a 0.12 mm clearance of that plate with two vias in it into the In1 GND plate: a known limit "
          "of the plate-pad form",
          zones=[["VDD", "F.Cu", -10, -5, 10, 5], ["GND", "In1.Cu", -10, -5, 10, 5]],
          holes=[["F.Cu", -1.62, -0.62, -0.38, 0.62]],
          pads=_decap("C1", (-1 - pitch, 0), (-1, 0), (1.0, 1.0)),
          vias=[["GND", -1, y, 0.2, 0.4, "F.Cu", "In1.Cu"] for y in (-0.25, 0.25)], **C1)
    for name, pitch in (("path_plate_pad_p112", 1.12), ("path_plate_pad_p2", 2.0), ("path_plate_pad_p3", 3.0),
                        ("path_plate_pad_p4", 4.0))]
# Held out ("(held out)" in its description): written and solved before the 2D model was scored on it.
# path_plate_pad_p4's copper with C1's VDD pad stitched to a deeper VDD plate: a via of its own in the pad that runs
# through the GND plate into a VDD plate on In2, and a second such via by the far short, so the In1/In2 cavity carries
# loop current back to the F.Cu VDD plate and through the short.
PATH_PLATE_PAD_VIA = [
    _path("path_plate_pad_p4_via_in2", "path_plate_pad_p4 with a VDD plate on In2, a via in C1's VDD pad into it "
          "through a clearance of the In1 GND plate, and a second such via beside the far short (held out): "
          "a known limit of the plate-pad form",
          **{**{k: v for k, v in c.items() if k not in ("name", "kind", "what")},
             "zones": [*c["zones"], ["VDD", "In2.Cu", -10, -5, 10, 5]],
             "holes": [*c["holes"], _square("In1.Cu", -5, 0, 0.6), _square("In1.Cu", 5, 1, 0.6)],
             "vias": [*c["vias"], *(["VDD", x, y, 0.2, 0.4, "F.Cu", "In2.Cu"] for x, y in ((-5, 0), (5, 1)))]})
    for c in PATH_PLATE_PAD if c["name"] == "path_plate_pad_p4"]
PATH_CASES = (PATH_STRIPS + PATH_OTHERS + PATH_RULINGS + PATH_MIXED + PATH_HELD_OUT + PATH_FILL + PATH_TWO_NETS
              + PATH_PLATE_PAD + PATH_PLATE_PAD_VIA)

# ---- the local field solve (plate-field-solve plan Task 2; design 2026-12-23-plate-field-solve §8) ---------------------
# LOCAL_CASES ("local_cases") are the references of the local field solve's gates. None of them changes a deck above.
# - LOCAL_BODY (§8.2): the plate-pad decks and path_mixed_rail_spokes, each its base's copper with C1's body drawn
#   ("body": "C1", body_lines): the strip of the narrower pad's width at pad level on top of the F.Cu copper,
#   insulated from it, from pad centre to pad centre, the port across a cut at its middle, as the §2 throwaway decks
#   drew it (path_plate_pad_p112 388.65 pH, _p4 419.64 pH with FastHenry's default options). In batch A's run order:
#   the three-plate deck first.
# - LOCAL_HELD_OUT (§8.4; "(held out)" ends each description): written and committed before any run or scoring of
#   them. Path format: path_plate_pad_p2's copper at cavity gaps 0.1 and 0.4 mm, the p-series at a 6 mm pitch, each
#   also with its body, and an 0402 in a relief with its body. Window format (WINDOW): three whole synthetic boards
#   (validation/local_boards.py: a 16-pin QFN's GND pad on an F.Cu GND plate over In1 VDD, a through-hole connector's
#   VDD pin on an F.Cu VDD plate with through-hole GND pins, a three-pad part with one pin's via into an In2 plate).
# - LOCAL_KRIA (§8.6): the windows of Kria's J_SOM240_1 (relief pins, no body) and C115 (a two-pad decap on a path
#   island, with its body) on SOM_5V0, as the plane run finds the ports.
# A window case's copper is a window JSON file (tools/fasthenry/windows/<name>.json, written by
# validation/make_local_windows.py from the engine's local/window.window_json; the case records its sha256 and
# inp_window refuses any other file), rasterised on a uniform lattice of pitch lattice_mm (inp_window).
WINDOW = "window"
LATTICE_MM = 0.05  # the window decks' lattice pitch: the field solver's default grid g (design §6), the phys decks'
# U3 drawing; not measured here: the decks' convergence is Task 4's fh_scale 0.5 run (batch D, design §8.2)
_COPPER_KEYS = ("name", "kind", "what")


def _base_copper(c: dict) -> dict:
    return {k: v for k, v in c.items() if k not in _COPPER_KEYS}


def _base(name: str) -> dict:
    return next(c for c in PATH_CASES if c["name"] == name)


def _across(sx: float, sy: float, d: tuple[float, float]) -> float:
    """The size across direction d of an axis-aligned sx x sy rectangle (its extent perpendicular to d)."""
    n = math.hypot(*d)
    return abs(sx * d[1] / n) + abs(sy * d[0] / n)


def _body_port(c: dict) -> list:
    """The port of a path case with "body": ref: the one across two pads of that ref."""
    ref = c["body"]
    got = [p for p in c["ports"] if p[1][:2] == ["pad", ref] and p[2][:2] == ["pad", ref]]
    if len(got) != 1:
        raise ValueError(f"{c['name']}: {len(got)} ports across two pads of {ref}, the body's part")
    return got[0]


def body_width(c: dict) -> float:
    """The width w of the body strip of a path case with "body": ref (body_lines): the narrower of the port's two pads'
    sizes across the pad-to-pad axis."""
    port = _body_port(c)
    pads = {(q[0], q[1]): q for q in c["pads"]}
    v, g = pads[tuple(port[1][1:3])], pads[tuple(port[2][1:3])]
    d = (g[4] - v[4], g[5] - v[5])
    return min(_across(q[6], q[7], d) for q in (v, g))


BODY_WHAT = ("with C1's body strip drawn: {w:g} mm wide at pad level on top of the F.Cu copper, insulated from it, "
             "from pad centre to pad centre, the port across a cut at its middle")


def _with_body(c: dict, tail: str = "") -> dict:
    """Path case c with C1's body strip drawn ("body": "C1"), named <c>_body, described by c's name, BODY_WHAT (the
    strip's width, body_width) and tail."""
    copper = {**_base_copper(c), "body": "C1"}
    what = BODY_WHAT.format(w=body_width({"name": f"{c['name']}_body", **copper}))
    return _path(f"{c['name']}_body", f"{c['name']} {what}{tail}", **copper)


LOCAL_BODY = [_with_body(c) for c in [*PATH_PLATE_PAD_VIA, *PATH_PLATE_PAD, _base("path_mixed_rail_spokes")]]
_P2 = _base_copper(_base("path_plate_pad_p2"))
_P2_WHAT = ("a decap whose VDD pad lies in the F.Cu VDD plate (no relief, no via) {pitch} mm from its GND pad, which "
            "sits in a 0.12 mm clearance of that plate with two vias in it into the In1 GND plate")
_LOCAL_PATHS = [
    _path("local_p2_gap0p1", f"path_plate_pad_p2's copper ({_P2_WHAT.format(pitch=2)}) with the F.Cu/In1 cavity "
          "0.1 mm thick (held out)", gap=0.1, **{k: v for k, v in _P2.items() if k != "stack"}),
    _path("local_p2_gap0p4", f"path_plate_pad_p2's copper ({_P2_WHAT.format(pitch=2)}) with the F.Cu/In1 cavity "
          "0.4 mm thick (held out)", gap=0.4, **{k: v for k, v in _P2.items() if k != "stack"}),
    _path("local_p6", f"the plate-pad copper of path_plate_pad_p2 at a 6 mm pitch ({_P2_WHAT.format(pitch=6)}): C1's "
          "VDD pad at (-7, 0) (held out)", **{**_P2, "pads": _decap("C1", (-7, 0), (-1, 0), (1.0, 1.0))}),
]
_LOCAL_PATHS += [_with_body(c, " (held out)") for c in list(_LOCAL_PATHS)]
# the 0402 relief (§8.4: "an 0402 with a relief and its body"): 0.59 x 0.64 mm pads 1 mm apart, the VDD pad 0.12 mm
# inside a hole of the F.Cu VDD plate joined to it by four 0.2 mm spokes from the pad's edge to the hole's, the GND
# pad in a 0.12 mm clearance of the plate with a via in the pad into the In1 GND plate
RELIEF_0402 = [["VDD", "F.Cu", -2.295, 0, -2.415, 0, 0.2], ["VDD", "F.Cu", -1.705, 0, -1.585, 0, 0.2],
               ["VDD", "F.Cu", -2, 0.32, -2, 0.44, 0.2], ["VDD", "F.Cu", -2, -0.32, -2, -0.44, 0.2]]
_LOCAL_PATHS.append(
    _path("local_0402_relief_body", "an 0402 decap on the F.Cu VDD plate over the In1 GND plate: its VDD pad 0.12 mm "
          "inside a hole of the plate joined to it by four 0.2 mm spokes, its GND pad in a 0.12 mm clearance of the "
          "plate with a via in the pad into In1; with C1's body strip drawn (0.64 mm wide, at pad level on top of the "
          "F.Cu copper), the port across a cut at its middle (held out)",
          zones=[["VDD", "F.Cu", -10, -5, 10, 5], ["GND", "In1.Cu", -10, -5, 10, 5]],
          holes=[["F.Cu", -2.415, -0.44, -1.585, 0.44], ["F.Cu", -1.415, -0.44, -0.585, 0.44]], tracks=RELIEF_0402,
          pads=_decap("C1", (-2, 0), (-1, 0), (0.59, 0.64)), vias=[["GND", -1, 0, 0.2, 0.4, "F.Cu", "In1.Cu"]],
          body="C1", **C1))


def _window(name: str, what: str, sha256: str) -> dict:
    """A window case (WINDOW): its JSON file under tools/fasthenry/windows, that file's sha256, the lattice pitch."""
    return {"name": name, "kind": WINDOW, "what": what, "window": f"tools/fasthenry/windows/{name}.json",
            "sha256": sha256, "lattice_mm": LATTICE_MM}


# the descriptions are the JSON files' "what" (validation/make_local_windows.py WINDOWS), word for word
LOCAL_HELD_OUT = _LOCAL_PATHS + [
    _window("local_qfn16_ep", "a 16-pin QFN-like part (U1) whose 1.6 mm GND exposed pad lies on an F.Cu GND plate over "
            "an In1 VDD plate, its GND pins 4, 8, 12 and 16 joined solid to that plate, its VDD pins 2 and 10 each on a "
            "0.25 mm track to a via 0.5 mm outward into In1, solved whole (held out)",
            "9452eb8fe7cc0951c978e78bca408673adfb43ea8080f6dedfbf481e654b52cd"),
    _window("local_th_connector", "a 1 x 3 through-hole header (J1, 2.54 mm pitch, 1.7 mm pads, 1.0 mm holes) whose "
            "VDD pin 1 is joined solid to an F.Cu VDD plate and whose GND pins 2 and 3 are joined solid to the In1 GND "
            "plate, solved whole (held out)",
            "1a9720d6dd25038ea1b38479d72da55619284aefb78da3c004e620dada3cb62f"),
    _window("local_three_pad_via_in2", "a three-pad part (U2, 1 x 1 mm pads) whose VDD pad lies on the F.Cu VDD plate "
            "with a via in it into an In2 VDD plate, its GND pad in a clearance with two vias into the In1 GND plate, "
            "a second VDD via F.Cu to In2 by the far short, solved whole (held out)",
            "03bd9cb6465dde4d425fdf979e3960b7e5a6491ab16aa345b55e8571c4b6c6a1"),
]
LOCAL_KRIA = [
    _window("local_kria_c115", "Kria K26 devboard C115 on SOM_5V0 over GND: the window of a two-pad decap on its plate "
            "reached through a path island, with its body strip, closed by the window's ring of shorts",
            "89d2a65d0e56ce24d93092587637a396bb43d7961871adb9224c08c67d37cb64"),
    _window("local_kria_j_som240_1", "Kria K26 devboard J_SOM240_1 on SOM_5V0 over GND: the window of its relief pins "
            "and their GND pins and vias, no body strip, closed by the window's ring of shorts",
            "4daa58f27d03dafe54859d3345f23c225a183511858c04ac8ecedd979d088857"),
]
# plate-field-solve Task 4 Step 8 (design §8.2), the decks' own convergence: each family deck the field solve missed by
# more than 5 % drawn again at fh_scale 0.5 (inp_path: every cell and the seam pitch halved, filaments added across the
# tracks), named <case>_fine; the fill decks' are their spokes decks' (same_deck, as PATH_FILL). Measured (Task 4
# report, round 2: the field solve whole at g 0.05 mm against the deck): +6.32 % (path_mixed_rail_spokes), +8.88 %
# (path_mixed_rail_spokes_far), +14.82, +24.74 and +59.02 % (path_plate_pad_p3, p4, p4_via_in2)
FINE_WHAT = "{base} drawn finer (fh_scale 0.5: every cell and the seam pitch halved): the deck's convergence"


def _fine(name: str, same_deck: str | None = None) -> dict:
    """Path case `name` at fh_scale 0.5, named <name>_fine (same_deck: the deck it is drawn as)."""
    extra = {"same_deck": same_deck} if same_deck else {}
    return _path(f"{name}_fine", FINE_WHAT.format(base=name), **{**_base_copper(_base(name)), "fh_scale": 0.5, **extra})


LOCAL_FINE = [_fine(n) for n in ("path_mixed_rail_spokes", "path_mixed_rail_spokes_far", "path_plate_pad_p3",
                                 "path_plate_pad_p4", "path_plate_pad_p4_via_in2")]
LOCAL_FINE += [_fine(n, f"{base}_fine") for n, base in (("path_rail_spokes_in_fill", "path_mixed_rail_spokes"),
                                                       ("path_rail_spokes_far_in_fill", "path_mixed_rail_spokes_far"))]
LOCAL_CASES = LOCAL_BODY + LOCAL_HELD_OUT + LOCAL_KRIA + LOCAL_FINE
# Defined decks whose FastHenry reference is not recorded yet (no entry in the JSON; their inputs are committed and
# checked). A recording commit takes its batch's names out (README: "Local field-solve decks").
# the local decks (Task 2; Task 4's LOCAL_FINE) and pair_5_fine (Task 4, R4.3: the pair deck's convergence), for the
# controller to run, less those recorded (Task 2b: path_plate_pad_p112_body 388.65 pH, the §2 throwaway deck's 388.65;
# path_plate_pad_p3_fine 610.56 and _p4_fine 768.69 pH, +3.80 and +5.41 % over their base decks; the windows
# local_qfn16_ep 347.42, local_th_connector 532.42 and local_three_pad_via_in2 848.74 pH under FastHenry's defaults,
# local_kria_j_som240_1 110.01 pH under WINDOW_FH_OPTS). local_kria_c115 stays: under WINDOW_FH_OPTS its GMRES could
# not reserve its Krylov space within 14 GB (ruling R2b.2; README "Recorded windows")
RECORDED_LOCAL = ("path_plate_pad_p112_body", "path_plate_pad_p3_fine", "path_plate_pad_p4_fine", "local_qfn16_ep",
                  "local_th_connector", "local_three_pad_via_in2", "local_kria_j_som240_1")
# Ruling R4.17 (plate-field-solve Task 2b): decks replaced, before any run, by conforming decks of the same physics
# (tools/fasthenry/solver_study.py: <name>_c, each plate one uniform plane on a lattice that every edge lies on, three
# or two nested levels, extrapolated), never run. Their definitions and inputs stay as committed (the drift test still
# checks them); none has a JSON entry. (name, why) pairs.
_FAMILY_LOW = ("the family drawing reads 4 to 36 % low where a pad lies on its plate (solver studies 1 and 2, ruling "
               "R4.17): redrawn conforming as {name}_c (tools/fasthenry/solver_study.py)")
_FINE_SLOW = ("a family deck's own convergence: the family drawing creeps up slowly on refinement (solver study 1, "
              "ruling R4.17), so its fh_scale 0.5 deck cannot settle the reference; the conforming decks do")
SUPERSEDED: tuple[tuple[str, str], ...] = (
    *((c["name"], _FAMILY_LOW.format(name=c["name"])) for c in LOCAL_BODY if c["name"] not in RECORDED_LOCAL),
    *((c["name"], _FAMILY_LOW.format(name=c["name"])) for c in LOCAL_HELD_OUT if c["kind"] == PATH),
    *((c["name"], _FINE_SLOW) for c in LOCAL_FINE if c["name"] not in RECORDED_LOCAL),
    ("pair_5_fine", ("pair_5's own convergence (ruling R4.3): replaced by the conforming pair_5_c, three nested levels "
                     "extrapolated (ruling R4.17, tools/fasthenry/solver_study.py)")))
PENDING: tuple[str, ...] = tuple(c["name"] for c in LOCAL_CASES if c["name"] not in RECORDED_LOCAL
                                 and c["name"] not in {n for n, _ in SUPERSEDED})


def path_z_mm(c: dict) -> dict[str, float]:
    """Each layer's copper mid-plane z (mm; the bottom of F.Cu at 0)."""
    t, gaps = c["stack"]["t_mm"], c["stack"]["gaps_mm"]
    out, top = {}, t
    for k, layer in enumerate(LAYERS):
        out[layer] = top - t / 2
        top -= t + (gaps[k] if k < len(gaps) else 0.0)
    return out


def path_tracks(c: dict) -> list[list]:
    """The tracks FastHenry draws of a path case: its fill tracks (a thermal relief's spokes in a zone's fill,
    PATH_FILL) then its tracks. Copper is copper: a spoke in the fill is the same conductor as the track it replaces."""
    return [*c.get("fill_tracks", ()), *c["tracks"]]


def path_copper(c: dict) -> dict[tuple[str, str], object]:
    """{(layer, net): shapely geometry} of the copper FastHenry draws (NET_TAG's nets): zones less the holes on their
    layer, tracks with round ends, pads, and each via's annular pad on a layer where other copper of its net touches
    it."""
    from shapely.geometry import LineString, Point, box
    from shapely.ops import unary_union

    parts: dict[tuple[str, str], list] = {}
    holes: dict[str, list] = {}
    for layer, *xy in c["holes"]:
        holes.setdefault(layer, []).append(box(*xy))
    for net, layer, *xy in c["zones"]:
        cut = unary_union(holes.get(layer, []))
        parts.setdefault((layer, net), []).append(box(*xy).difference(cut))
    for net, layer, x0, y0, x1, y1, w in path_tracks(c):
        parts.setdefault((layer, net), []).append(LineString([(x0, y0), (x1, y1)]).buffer(w / 2, quad_segs=16))
    for _, _, net, layer, cx, cy, sx, sy in c["pads"]:
        parts.setdefault((layer, net), []).append(box(cx - sx / 2, cy - sy / 2, cx + sx / 2, cy + sy / 2))
    out = {k: unary_union(v) for k, v in parts.items() if k[1] in NET_TAG}
    for net, x, y, _, d, la, lb in c["vias"]:
        disc = Point(x, y).buffer(d / 2, quad_segs=16)
        for layer in LAYERS[LAYERS.index(la):LAYERS.index(lb) + 1]:
            have = out.get((layer, net))
            if have is not None and have.intersects(disc):
                out[(layer, net)] = have.union(disc)
    return out


def _plane_rects(zones: list[list[float]], holes: list[list[float]]) -> list[tuple[float, ...]]:
    """Rectangles (x0, y0, x1, y1) covering the zones less the holes: the zones themselves when no two overlap and no
    hole cuts one, else the grid of every zone and hole edge, each row's runs joined, equal runs of adjacent rows
    joined."""
    from shapely.geometry import box

    zb, hb = [box(*z) for z in zones], [box(*h) for h in holes]
    if (all(a.intersection(b).area < 1e-12 for i, a in enumerate(zb) for b in zb[i + 1:])
            and all(z.intersection(h).area < 1e-12 for z in zb for h in hb)):
        return [tuple(z) for z in zones]
    xs = sorted({v for r in zones + holes for v in (r[0], r[2])})
    ys = sorted({v for r in zones + holes for v in (r[1], r[3])})

    def inside(x: float, y: float) -> bool:
        return (any(z[0] < x < z[2] and z[1] < y < z[3] for z in zones)
                and not any(h[0] < x < h[2] and h[1] < y < h[3] for h in holes))

    out, active = [], {}  # active: run -> the y it started at
    for y0, y1 in pairwise(ys):
        runs = []
        for x0, x1 in pairwise(xs):
            if inside((x0 + x1) / 2, (y0 + y1) / 2):
                if runs and runs[-1][1] == x0:
                    runs[-1] = (runs[-1][0], x1)
                else:
                    runs.append((x0, x1))
        for run in [r for r in active if r not in runs]:
            out.append((run[0], active.pop(run), run[1], y0))
        for run in runs:
            active.setdefault(run, y0)
    out += [(run[0], y, run[1], ys[-1]) for run, y in active.items()]
    return out


def _pad_rects(c: dict, net: str, layer: str, rects: list[tuple[float, ...]]) -> list[tuple[float, ...]]:
    """The case's pads of `net` on `layer` that no rectangle of rects (its zones', _plane_rects) holds, as rectangles
    (x0, y0, x1, y1) of copper of their own (no hole cuts a pad); a pad partly over one is refused."""
    from shapely.geometry import box
    from shapely.ops import unary_union

    held = unary_union([box(*r) for r in rects]) if rects else None
    out = []
    for _, _, n, ly, cx, cy, sx, sy in c["pads"]:
        if n != net or ly != layer:
            continue
        r = (cx - sx / 2, cy - sy / 2, cx + sx / 2, cy + sy / 2)
        over = held.intersection(box(*r)).area if held is not None else 0.0
        if over > sx * sy * (1 - 1e-9):
            continue
        if over > 1e-12:
            raise ValueError(f"{c['name']}: pad at ({cx:g}, {cy:g}) on {layer} lies partly on a zone of {net}")
        out.append(r)
    return out


def _seams(rects: list[tuple[float, ...]]) -> list[tuple[int, int, int, float, float, float]]:
    """(i, j, axis, at, lo, hi): rects i and j share the edge axis = at (0: x, 1: y) over lo..hi of the other axis."""
    out = []
    for i, a in enumerate(rects):
        for j, b in enumerate(rects):
            for axis in (0, 1):
                if i != j and abs(a[2 + axis] - b[axis]) < 1e-9:
                    lo, hi = max(a[1 - axis], b[1 - axis]), min(a[3 - axis], b[3 - axis])
                    if hi - lo > 1e-9:
                        out.append((i, j, axis, a[2 + axis], lo, hi))
    return out


def _clip(rect: tuple[float, ...], x: float, y: float, sx: float, sy: float) -> tuple[float, ...] | None:
    """(centre x, centre y, size x, size y) of the rectangle centred (x, y), sx by sy, within rect, its edges moved
    inward by PATH_NUDGE_MM (FastHenry's refinement can fail on a rectangle whose edges lie on its cells' edges:
    "get_new_x_y: Vector never hits edge of box"); None outside."""
    x0, y0 = max(rect[0], x - sx / 2) + PATH_NUDGE_MM[0], max(rect[1], y - sy / 2) + PATH_NUDGE_MM[1]
    x1, y1 = min(rect[2], x + sx / 2) - PATH_NUDGE_MM[1], min(rect[3], y + sy / 2) - PATH_NUDGE_MM[0]
    if x1 - x0 < 1e-6 or y1 - y0 < 1e-6:
        return None
    return (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0


class _Plane:
    """One FastHenry non-uniform plane: a rectangle of a (layer, net)'s copper, its refinements, point contacts and
    equipotential rectangles."""

    def __init__(self, name: str, layer: str, net: str, rect: tuple[float, ...], z: float, t: float, base: float):
        self.name, self.layer, self.net, self.rect, self.z, self.t, self.base = name, layer, net, rect, z, t, base
        self.refine: list[str] = []
        self.points: list[tuple[str, float, float]] = []
        self.equivs: list[tuple[str, float, float, float, float]] = []

    def holds(self, x: float, y: float, eps: float = 1e-9) -> bool:
        r = self.rect
        return r[0] - eps <= x <= r[2] + eps and r[1] - eps <= y <= r[3] + eps

    def rect_cells(self, x: float, y: float, sx: float, sy: float, cx: float, cy: float) -> None:
        at = _clip(self.rect, x, y, sx, sy)
        if at is not None:
            self.refine.append(f"+ contact rect ({at[0]:.5f},{at[1]:.5f},{self.z:g},{at[2]:.5f},{at[3]:.5f},"
                               f"{min(cx, self.base):.5f},{min(cy, self.base):.5f})")

    def decay(self, x: float, y: float, sx: float, sy: float, cell: float) -> None:
        """Cells of at most `cell` in the rectangle, then rings three cells wide of cells twice as large, up to the
        plane's base cell (nested rects: FastHenry's decay_rect fails where its rings meet the cells' edges)."""
        while cell < self.base:
            self.rect_cells(x, y, sx, sy, cell, cell)
            sx, sy, cell = sx + 12 * cell, sy + 12 * cell, 2 * cell

    def point(self, name: str, x: float, y: float) -> str:
        r = self.rect  # a point on the edge is nudged inside
        self.points.append((name, min(max(x, r[0] + 1e-4), r[2] - 1e-4), min(max(y, r[1] + 1e-4), r[3] - 1e-4)))
        return name

    def equiv_rect(self, name: str, x0: float, y0: float, x1: float, y1: float,
                   cell: float | None = None) -> str | None:
        """Every node of the plane in the rectangle (its bounds 1 um wider, so nodes on them are in; FastHenry clamps
        it to the plane) at one potential, named `name`; the cells there refined to `cell` (default a quarter of its
        smaller side). A line on the plane's edge (an entry) is the strip PATH_ENTRY_MM deep inside it, its cells that
        deep across it: FastHenry finds no nodes on some planes' far edges (the clamped rectangle ends an ulp short of
        their cells). None where the plane holds none of it."""
        r = self.rect
        x0, y0, x1, y1 = max(x0, r[0]), max(y0, r[1]), min(x1, r[2]), min(y1, r[3])
        if x1 - x0 < -1e-9 or y1 - y0 < -1e-9 or (x1 - x0 < 1e-9 and y1 - y0 < 1e-9):
            return None
        if cell is None:
            cell = min(x1 - x0, y1 - y0) / 4 * self.base / PATH_BASE_MM
        self.decay((x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, cell), max(y1 - y0, cell), cell)
        d = PATH_ENTRY_MM
        if x1 - x0 < 1e-9 and (abs(x0 - r[0]) < 1e-9 or abs(x0 - r[2]) < 1e-9):
            x0, x1 = (r[0], r[0] + d) if abs(x0 - r[0]) < 1e-9 else (r[2] - d, r[2])
            self.rect_cells((x0 + x1) / 2, (y0 + y1) / 2, d, y1 - y0, d, cell)
        elif y1 - y0 < 1e-9 and (abs(y0 - r[1]) < 1e-9 or abs(y0 - r[3]) < 1e-9):
            y0, y1 = (r[1], r[1] + d) if abs(y0 - r[1]) < 1e-9 else (r[3] - d, r[3])
            self.rect_cells((x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, d, cell, d)
        x0, y0, x1, y1 = x0 - 1e-3, y0 - 1e-3, x1 + 1e-3, y1 + 1e-3
        self.equivs.append((name, (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0))
        return name

    def lines(self) -> list[str]:
        x0, y0, x1, y1 = self.rect
        z = self.z
        nx, ny = max(1, math.ceil((x1 - x0) / self.base - 1e-9)), max(1, math.ceil((y1 - y0) / self.base - 1e-9))
        out = [f"* {self.net} copper on {self.layer}: ({x0:g}, {y0:g}) to ({x1:g}, {y1:g})",
               f"{self.name} x1={x0:g} y1={y0:g} z1={z:g} x2={x1:g} y2={y0:g} z2={z:g} x3={x1:g} y3={y1:g} z3={z:g}",
               f"+ thick={self.t:g} file=NONE nhinc=3 rh=2", f"+ contact initial_grid ({nx},{ny})"]
        out += list(dict.fromkeys(self.refine))
        out += [f"+ contact equiv_rect {n} ({x:.5f},{y:.5f},{z:g},{sx:.5f},{sy:.5f})"
                for n, x, y, sx, sy in self.equivs]
        out += [f"+ {n} ({x:.5f},{y:.5f},{z:g})" for n, x, y in self.points]
        return out + [""]


def _nwinc(w: float, scale: float = 1.0) -> int:
    """Filaments across a track w wide (odd, 5 to 15 at scale 1)."""
    n = min(round(15 / scale), max(5, round(w / (0.05 * scale))))
    return n if n % 2 else n + 1


BODY_NWINC = 7  # filaments across a body strip: the decap decks' body (inp: Ebody ... nwinc=7), as the measured decks


def _body(v: tuple[float, float], g: tuple[float, float], z: float, w: float, t: float, plus: str, minus: str,
          port: str, face: str) -> list[str]:
    """A part's body (the plate-field-solve design's §2 and §5: the project convention, as the measured decks drew
    it): a strip w wide and t thick at height z from the rail pad's centre v to the return pad's centre g, insulated
    from the copper under it, joined to the pad nodes plus and minus at its ends (.equiv), the port `port` across a
    cut at its middle (each side of the cut one node, NcutR and NcutG, at the midpoint). It replaces the port's
    .external line. face: where the strip lies, for the comment line."""
    (xv, yv), (xg, yg) = v, g
    xm, ym = (xv + xg) / 2, (yv + yg) / 2
    strip = f"w={w:g} h={t:g} nhinc=3 rh=2 rw=2 nwinc={BODY_NWINC}"
    return [f"* body strip at pad level {face}, port across a cut at its middle",
            f"NbodyV x={xv:g} y={yv:g} z={z:g}", f"NbodyG x={xg:g} y={yg:g} z={z:g}",
            f"NcutR x={xm:g} y={ym:g} z={z:g}", f"NcutG x={xm:g} y={ym:g} z={z:g}",
            f"Ebodyr NbodyV NcutR {strip}", f"Ebodyg NcutG NbodyG {strip}",
            f".equiv NbodyV {plus}", f".equiv NbodyG {minus}", f".external NcutR NcutG {port}"]


def body_lines(c: dict, pad_name: dict) -> list[str]:
    """The body lines of a path case with "body": ref (inp_path draws them in place of that port's .external line):
    _body on the part's VDD pad and GND pad, the port's terminals ["pad", ref, n1] and ["pad", ref, n2], at z the
    top of the F.Cu copper plus t/2 (the strip lies on it), w the narrower pad's size across the pad-to-pad axis
    (body_width), t the stack's copper. pad_name: inp_path's pad nodes, by (ref, number)."""
    port = _body_port(c)
    (_, ref, n1), (_, _, n2) = port[1], port[2]
    pads = {(q[0], q[1]): q for q in c["pads"]}
    v, g = pads[(ref, n1)], pads[(ref, n2)]
    if (v[2], g[2]) != ("VDD", "GND") or v[3] != "F.Cu" or g[3] != "F.Cu":
        raise ValueError(f"{c['name']}: the body joins {ref}'s VDD and GND pads on F.Cu")
    t = c["stack"]["t_mm"]
    return _body((v[4], v[5]), (g[4], g[5]), path_z_mm(c)["F.Cu"] + t, body_width(c), t, pad_name[(ref, n1)],
                 pad_name[(ref, n2)], port[0], "on top of the F.Cu copper")


def inp_path(c: dict, scale: float = 1.0) -> str:
    """The FastHenry input of a path case (PATH_CASES, comment above): the zones as non-uniform planes, the tracks as
    segments, the pads, the vias' and shorts' barrels, the port ties, one .external per port in the case's order, at
    the case's frequency (FREQ_HZ; the DC deck's PATH_DC_HZ). scale < 1 shrinks every cell and the seam pitch by it,
    and adds filaments across the tracks (a convergence study). A case with "body": ref draws that part's body strip
    (body_lines) in place of its port's .external line."""
    base, seam = PATH_BASE_MM * scale, PATH_SEAM_MM * scale
    from shapely.geometry import LineString, Point, box
    from shapely.ops import unary_union

    z_of = path_z_mm(c)
    t = c["stack"]["t_mm"]
    copper = path_copper(c)
    lines = [f"* path case {c['name']}: {c['what']} (tools/fasthenry/make_cases.py)", ".units mm",
             f".default sigma={SIGMA_PER_MM:g}", ""]
    body: list[str] = []
    planes: list[_Plane] = []
    holes = c["holes"]
    for layer in LAYERS:
        for net, tag in NET_TAG.items():
            zones = [z[2:] for z in c["zones"] if z[0] == net and z[1] == layer]
            rects = _plane_rects(zones, [h[1:] for h in holes if h[0] == layer]) if zones else []
            rects += _pad_rects(c, net, layer, rects)
            if not rects:
                continue
            mine = [_Plane(f"G{tag}{LAYERS.index(layer)}_{k}", layer, net, r, z_of[layer], t, base)
                    for k, r in enumerate(rects)]
            for i, j, axis, at, lo, hi in _seams(rects):  # i's high edge on j's low edge
                n = max(1, round((hi - lo) / seam))
                ties = []
                for k in range(n):
                    s = lo + (k + 0.5) * (hi - lo) / n
                    xy = (at, s) if axis == 0 else (s, at)
                    ties.append((mine[i].point(f"N{mine[i].name}s{j}_{k}", *xy),
                                 mine[j].point(f"N{mine[j].name}s{i}_{k}", *xy)))
                for p in (mine[i], mine[j]):
                    m, d = ((at, (lo + hi) / 2), (4 * seam, hi - lo)) if axis == 0 else \
                        (((lo + hi) / 2, at), (hi - lo, 4 * seam))
                    p.rect_cells(*m, *d, seam, seam)
                body += [f".equiv {a} {b}" for a, b in ties]
            planes += mine

    def planes_at(layer: str, net: str | None, x: float, y: float) -> list[_Plane]:
        return [p for p in planes if p.layer == layer and (net is None or p.net == net) and p.holds(x, y)]

    # pads: their attachments, joined at the end under the pad's name
    pads = {(p[0], p[1]): p for p in c["pads"] if p[2] in NET_TAG}
    pad_name = {k: f"Np{k[0]}_{k[1]}" for k in pads}
    attach: dict[tuple[str, str], list[str]] = {k: [] for k in pads}
    for k, (_, _, net, layer, cx, cy, sx, sy) in pads.items():
        for q, p in enumerate(p for p in planes if p.layer == layer and p.net == net):
            name = p.equiv_rect(f"{pad_name[k]}r{q}", cx - sx / 2, cy - sy / 2, cx + sx / 2, cy + sy / 2)
            if name is not None:
                attach[k].append(name)

    def pad_at(layer: str, net: str, x: float, y: float, eps: float = 1e-9) -> tuple[str, str] | None:
        for k, (_, _, n, ly, cx, cy, sx, sy) in pads.items():
            if ly == layer and n == net and abs(x - cx) <= sx / 2 + eps and abs(y - cy) <= sy / 2 + eps:
                return k
        return None

    # tracks: the pieces outside their net's pads and zones on their layer
    ends: dict[tuple[str, float, float], str] = {}  # free ends: (layer, x, y) -> node
    pieces = []  # (layer, net, w, (xa, ya), (xb, yb)) for the planes' refinement
    for k, (net, layer, x0, y0, x1, y1, w) in enumerate(path_tracks(c)):
        if net not in NET_TAG:
            continue
        if x0 != x1 and y0 != y1:
            raise ValueError(f"{c['name']}: track {k} is not along x or y")
        cover = [box(*p.rect) for p in planes if p.layer == layer and p.net == net]
        cover += [box(cx - sx / 2, cy - sy / 2, cx + sx / 2, cy + sy / 2)
                  for _, _, n, ly, cx, cy, sx, sy in pads.values() if ly == layer and n == net]
        rest = LineString([(x0, y0), (x1, y1)]).difference(unary_union(cover)) if cover else \
            LineString([(x0, y0), (x1, y1)])
        for q, piece in enumerate(getattr(rest, "geoms", [rest])):
            if piece.is_empty or piece.length < 1e-6:
                continue
            (xa, ya), (xb, yb) = piece.coords[0], piece.coords[-1]
            pieces.append((layer, net, w, (xa, ya), (xb, yb)))
            seg_nodes = []
            for e, ((x, y), (ox, oy)) in enumerate((((xa, ya), (xb, yb)), ((xb, yb), (xa, ya)))):
                node = f"Nt{k}_{q}_{e}"
                body.append(f"{node} x={x:.5f} y={y:.5f} z={z_of[layer]:g}")
                seg_nodes.append(node)
                pk = pad_at(layer, net, x, y)
                into = planes_at(layer, net, x, y)
                if pk is not None:
                    attach[pk].append(node)
                elif into:  # its entry: the plane's nodes on its edge across the track's width, at one potential
                    (ex0, ex1), (ey0, ey1) = (((x, x), (y - w / 2, y + w / 2)) if y == oy else
                                              ((x - w / 2, x + w / 2), (y, y)))
                    names = [p.equiv_rect(f"Ne{k}_{q}_{e}_{i}", ex0, ey0, ex1, ey1, w / 4 * scale)
                             for i, p in enumerate(into)]
                    body.append(".equiv " + " ".join([node, *[n for n in names if n is not None]]))
                else:
                    key = (layer, round(x, 6), round(y, 6))
                    if key in ends:
                        body.append(f".equiv {ends[key]} {node}")
                    else:
                        ends[key] = node
            body.append(f"Et{k}_{q} {seg_nodes[0]} {seg_nodes[1]} w={w:g} h={t:g} nwinc={_nwinc(w, scale)} nhinc=3 "
                        "rw=2 rh=2")

    # barrels: vias and the shorts
    term_vias = {term[1] for port in c["ports"] for term in port[1:] if term[0] == "vias"}
    via_ends: list[str] = []
    barrels = [(f"v{k}", net, x, y, drill, d, la, lb) for k, (net, x, y, drill, d, la, lb) in enumerate(c["vias"])]
    barrels += [(f"s{k}", None, x, y, drill, drill, la, lb) for k, (x, y, drill, la, lb) in enumerate(c["shorts"])]
    contacts = []  # (layer, x, y, size, cell) for the planes' refinement
    for vid, net, x, y, drill, dpad, la, lb in barrels:
        span = LAYERS[LAYERS.index(la):LAYERS.index(lb) + 1]
        if net is None:  # a short: tied to the copper of both its layers
            tie = [la, lb]
        else:
            disc = Point(x, y).buffer(drill / 2 + PLATING_MM)
            tie = [layer for layer in span if (layer, net) in copper and copper[(layer, net)].intersects(disc)]
            tie += [layer for layer in span if layer in term_vias and layer not in tie]
            tie.sort(key=LAYERS.index)
        if len(tie) < 2:
            raise ValueError(f"{c['name']}: via {vid} at ({x}, {y}) joins fewer than two layers")
        r_mid = drill / 2 + PLATING_MM / 2
        strip_w = 2 * r_mid * math.sin(math.pi / NSTRIP)
        body.append(f"* {'short' if net is None else net + ' via'} {vid} at ({x:g}, {y:g}), {tie[0]} to {tie[-1]}")
        contacts += [(layer, x, y, 2 * r_mid + 2 * PLATING_MM, r_mid / 2 * scale) for layer in tie]
        for k in range(NSTRIP):
            a = 2 * math.pi * (k + 0.5) / NSTRIP
            xs_, ys_ = x + r_mid * math.cos(a), y + r_mid * math.sin(a)
            segw = (f"w={strip_w:.5f} h={PLATING_MM:g} wx={-math.sin(a):.5f} wy={math.cos(a):.5f} wz=0 "
                    "nwinc=1 nhinc=1")
            prev = None
            for q, layer in enumerate(tie):
                node = f"N{vid}_{k}_{q}"
                body.append(f"{node} x={xs_:.5f} y={ys_:.5f} z={z_of[layer]:g}")
                pk = None if net is None else pad_at(layer, net, x, y)
                on = planes_at(layer, net, xs_, ys_)
                end = None if net is None else next(
                    (n for (ly, ex, ey), n in ends.items() if ly == layer and math.hypot(ex - x, ey - y) <= dpad / 2),
                    None)
                if pk is not None:
                    attach[pk].append(node)
                elif on:
                    body.append(f".equiv {node} {on[0].point(f'Ng{vid}_{k}_{q}', xs_, ys_)}")
                elif end is not None:
                    body.append(f".equiv {end} {node}")
                elif layer in term_vias:
                    via_ends.append(node)
                else:
                    raise ValueError(f"{c['name']}: via {vid} has no copper to tie to on {layer}")
                if prev is not None:
                    body.append(f"E{vid}_{k}_{q} {prev} {node} {segw}")
                prev = node
    body.append("")

    # refinement: under every track and round every contact within reach
    for (layer, net, w, (xa, ya), (xb, yb)) in pieces:
        contacts += [(layer, xa, ya, w, w / 4 * scale), (layer, xb, yb, w, w / 4 * scale)]
    for k, (_, _, net, layer, cx, cy, sx, sy) in pads.items():
        contacts.append((layer, cx, cy, max(sx, sy), min(sx, sy) / 4 * scale))
    for p in planes:
        for layer, net, w, (xa, ya), (xb, yb) in pieces:
            dz = abs(z_of[layer] - p.z)
            if layer == p.layer or dz > PATH_REACH_MM:
                continue
            d = max(dz - t, PATH_SEAM_MM)
            along = max(w, 2 * d) * scale
            lo_x, hi_x, lo_y, hi_y = min(xa, xb), max(xa, xb), min(ya, yb), max(ya, yb)
            for b in range(4):
                half, cell = w / 2 + d * (2 ** (b + 1) - 1), min(w / 4, d / 2) * 2 ** b * scale
                if cell >= base:
                    break
                if ya == yb:
                    p.rect_cells((lo_x + hi_x) / 2, ya, hi_x - lo_x + 2 * half, 2 * half, along, cell)
                else:
                    p.rect_cells(xa, (lo_y + hi_y) / 2, 2 * half, hi_y - lo_y + 2 * half, cell, along)
        for layer, x, y, size, cell in contacts:
            dz = abs(z_of[layer] - p.z)
            if dz <= PATH_REACH_MM and p.holds(x, y, size):
                p.decay(x, y, size, size, max(cell, min(cell * 4, dz / 2)) if layer != p.layer else cell)

    def terminal(term: list) -> str:
        if term[0] == "vias":
            group = via_ends
        else:
            k = (term[1], term[2])
            if term[0] == "pad":
                return pad_name[k]
            _, _, _, _, cx, cy, sx, sy = pads[k]
            group = [p.equiv_rect(f"Nu{term[1]}_{term[2]}_{i}", cx - sx / 2, cy - sy / 2, cx + sx / 2, cy + sy / 2)
                     for i, p in enumerate(p for p in planes if p.layer == term[3])]
            group = [g for g in group if g is not None]
        if not group:
            raise ValueError(f"{c['name']}: port terminal {term} has no copper")
        body.extend(_equiv(group))
        return group[0]

    ext = [(name, terminal(plus), terminal(minus)) for name, plus, minus in c["ports"]]
    body.append("* the pads")
    for k, names in attach.items():
        if not names:
            raise ValueError(f"{c['name']}: pad {k} touches nothing")
        body.append(".equiv " + " ".join([*names, pad_name[k]]))
    for p in planes:
        lines += p.lines()
    lines += body + [""]
    held = _body_port(c)[0] if c.get("body") else None  # its .external line is the body's (body_lines)
    for name, p, m in ext:
        lines += body_lines(c, pad_name) if name == held else [f".external {p} {m} {name}"]
    f = c.get("freq_hz", FREQ_HZ)
    lines += [f".freq fmin={f:g} fmax={f:g} ndec=1", ".end", ""]
    return "\n".join(lines)


SECTIONS = (("cases", CASES), ("tied_cases", TIED_CASES), ("multi_pin_cases", BGA_CASES), ("pair_cases", PAIR_CASES),
            ("phys_cases", PHYS_CASES), ("path_cases", PATH_CASES), ("local_cases", LOCAL_CASES))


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


# ---- window decks (WINDOW: the local field solve's real-board and whole-board windows) ---------------------------
WINDOW_SCHEMA = 1  # the engine's window JSON schema (emsolver pdn/plane/local/window.py SCHEMA)
FH_LINE = 1000  # FastHenry reads a deck line into a 1000-character buffer (readGeom.c MAXLINE): longer lines split
# A barrel strip's end is tied to the kept lattice node of its copper nearest it within this many lattice pitches p
# (ValueError past it; replaces the old reaches r + 2p and drill/2 + PLATING_MM + 2p from the hole's centre). A strip
# on copper whose cell is kept lies within p/sqrt(2) = 0.71 p of a node. Set by the five window decks (measured on
# their JSONs, ruling R2.4): the farthest strip tie is 0.70 p at 0.05 mm (C115's ring short 4; J_SOM240_1's via 13
# 0.67 p; C115's three GND vias that the window's edge cuts, their strips up to 0.013 mm off the clipped copper,
# 0.69 p) and 0.93 p at fh_scale 0.5's 0.025 mm (those C115 vias). 2 p leaves twice that.
TIE_REACH_P = 2.0


def window_doc(c: dict) -> dict:
    """The window JSON of window case c: the file c["window"] (relative to the repository), refused unless its sha256
    is c["sha256"] and its schema WINDOW_SCHEMA."""
    data = (ROOT / c["window"]).read_bytes()
    got = hashlib.sha256(data).hexdigest()
    if got != c["sha256"]:
        raise ValueError(f"{c['name']}: {c['window']} has sha256 {got}, the case records {c['sha256'] or 'none'}")
    doc = json.loads(data)
    if doc.get("schema") != WINDOW_SCHEMA:
        raise ValueError(f"{c['name']}: window JSON schema {doc.get('schema')!r}, expected {WINDOW_SCHEMA}")
    return doc


def open_ports(text: str) -> list[str]:
    """The ports of a deck (its .external lines, in order) whose two terminals its conductors do not join: the nodes
    joined through its segments (E lines), its .equiv lines and its planes, each plane one conductor with its named
    points (+ N... and + contact equiv_rect N...; true of the window writer's planes, each a 4-connected group of
    lattice nodes), names folded to lower case as FastHenry folds them. The .external lines join nothing."""
    parent: dict[str, str] = {}

    def find(a: str) -> str:
        root = a
        while parent.setdefault(root, root) != root:
            root = parent[root]
        while parent[a] != root:
            parent[a], a = root, parent[a]
        return root

    def join(a: str, b: str) -> None:
        parent[find(a)] = find(b)

    plane, ports = None, []
    for line in text.splitlines():
        words = line.split()
        if not words or words[0].startswith("*"):
            continue
        low = [w.lower() for w in words]
        if low[0] == "+":
            if plane is not None and len(low) > 1 and low[1].startswith("n"):
                join(low[1], plane)
            elif plane is not None and low[1:3] == ["contact", "equiv_rect"] and len(low) > 3:
                join(low[3], plane)
            continue
        plane = None
        if low[0].startswith("g"):
            plane = low[0]
            find(plane)
        elif low[0].startswith("e") and len(low) >= 3:
            join(low[1], low[2])
        elif low[0] == ".equiv":
            for name in low[2:]:
                join(name, low[1])
        elif low[0] == ".external" and len(low) >= 3:
            ports.append((words[3] if len(words) > 3 else "", low[1], low[2]))
    return [port for port, a, b in ports if find(a) != find(b)]


def _hole_rects(mask) -> list[tuple[int, int, int, int]]:
    """(i0, j0, i1, j1), inclusive index boxes covering the False entries of mask (i along x, j along y): the runs
    along i in each j, equal runs of consecutive j joined."""
    import numpy as np

    out, open_ = [], {}  # open_: run (i0, i1) -> the j it started at
    for j in range(mask.shape[1]):
        d = np.diff(np.concatenate([[0], (~mask[:, j]).astype(np.int8), [0]]))
        runs = list(zip(np.flatnonzero(d == 1).tolist(), (np.flatnonzero(d == -1) - 1).tolist()))
        for run in [r for r in open_ if r not in runs]:
            out.append((run[0], open_.pop(run), run[1], j - 1))
        for run in runs:
            open_.setdefault(run, j)
    out += [(run[0], j0, run[1], mask.shape[1] - 1) for run, j0 in open_.items()]
    return out


class _Raster:
    """One (layer, net)'s copper of a window on the lattice of pitch p anchored at 0 (_Lattice's raster of each piece:
    node centres at (k + 1/2) p, a node kept where at least half its cell is copper; the pieces' kept nodes pooled),
    adjacent kept nodes joined by segments (nhinc=3 rh=2): one FastHenry plane per 4-connected group of two or more
    kept nodes, every other node of the group's index box a hole (a lone kept node joins nothing and is left out; a
    group one node wide gets a row or column of holes beside it, as a plane needs two nodes each way). Node names
    N<name>_<k>, one per node referred to (tie, nodes_in), in the order of reference."""

    def __init__(self, name: str, geom, z: float, p: float, thick: float):
        import numpy as np
        from scipy import ndimage

        self.name, self.z, self.p, self.thick = name, z, p, thick
        kept = set()
        for xs, ys, keep in _Lattice(name, geom, z, p, thick).pieces:
            if len(xs) and len(ys):
                ii, jj = np.nonzero(keep)
                i0, j0 = round(xs[0] / p - 0.5), round(ys[0] / p - 0.5)
                kept.update(zip((ii + i0).tolist(), (jj + j0).tolist()))
        self.groups: list[tuple[int, int, object]] = []  # (i0, j0, mask) per plane
        self.names: dict[tuple[int, int], str] = {}
        if not kept:
            self.ij = np.zeros((0, 2), dtype=np.int64)
            return
        a = np.array(sorted(kept), dtype=np.int64)
        lo = a.min(axis=0)
        grid = np.zeros(tuple(a.max(axis=0) - lo + 1), dtype=bool)
        grid[a[:, 0] - lo[0], a[:, 1] - lo[1]] = True
        lab, _ = ndimage.label(grid)  # the default structure: 4-connected
        nodes = []
        for k, (si, sj) in enumerate(ndimage.find_objects(lab), start=1):
            mask = lab[si, sj] == k
            if mask.sum() >= 2:
                gi, gj = int(lo[0] + si.start), int(lo[1] + sj.start)
                self.groups.append((gi, gj, mask))
                ii, jj = np.nonzero(mask)
                nodes.append(np.stack([ii + gi, jj + gj], axis=1))
        self.ij = np.concatenate(nodes) if nodes else np.zeros((0, 2), dtype=np.int64)
        self.xy = (self.ij + 0.5) * p

    def name_at(self, i: int, j: int) -> str:
        key = (int(i), int(j))
        if key not in self.names:
            self.names[key] = f"N{self.name}_{len(self.names)}"
        return self.names[key]

    def tie(self, x: float, y: float, reach: float, what: str) -> str:
        """The node named at the kept node nearest (x, y); ValueError where none lies within reach."""
        import numpy as np

        if not len(self.ij):
            raise ValueError(f"{what}: no lattice node of {self.name}")
        d2 = (self.xy[:, 0] - x) ** 2 + (self.xy[:, 1] - y) ** 2
        k = int(np.argmin(d2))
        if d2[k] > reach * reach:
            raise ValueError(f"{what}: the nearest lattice node of {self.name} is {math.sqrt(d2[k]):.4f} mm away")
        return self.name_at(*self.ij[k])

    def nodes_in(self, poly) -> list[str]:
        """The nodes named at every kept node whose centre lies in or on poly."""
        import numpy as np
        import shapely

        if not len(self.ij):
            return []
        b = poly.bounds
        near = np.flatnonzero((self.xy[:, 0] >= b[0] - 1e-9) & (self.xy[:, 0] <= b[2] + 1e-9)
                              & (self.xy[:, 1] >= b[1] - 1e-9) & (self.xy[:, 1] <= b[3] + 1e-9))
        inside = near[shapely.intersects_xy(poly, self.xy[near, 0], self.xy[near, 1])]
        return [self.name_at(*self.ij[k]) for k in inside]

    def counts(self) -> tuple[int, int]:
        """(kept nodes, segments) of the planes."""
        n = s = 0
        for _, _, m in self.groups:
            n += int(m.sum())
            s += int((m[1:, :] & m[:-1, :]).sum() + (m[:, 1:] & m[:, :-1]).sum())
        return n, s

    def lines(self) -> list[str]:
        import numpy as np

        p, z, out = self.p, self.z, []
        named = {}
        for (i, j), n in self.names.items():
            named.setdefault((i, j), n)
        for g, (gi, gj, mask) in enumerate(self.groups):
            if mask.shape[0] == 1:
                mask = np.vstack([mask, np.zeros_like(mask)])
            if mask.shape[1] == 1:
                mask = np.hstack([mask, np.zeros_like(mask)])
            ni, nj = mask.shape
            x0, y0, x1, y1 = (gi + 0.5) * p, (gj + 0.5) * p, (gi + ni - 0.5) * p, (gj + nj - 0.5) * p
            out += [(f"G{self.name}_{g} x1={x0:.6f} y1={y0:.6f} z1={z:g} x2={x1:.6f} y2={y0:.6f} z2={z:g} "
                     f"x3={x1:.6f} y3={y1:.6f} z3={z:g}"),
                    f"+ thick={self.thick:g} seg1={ni - 1} seg2={nj - 1} nhinc=3 rh=2"]
            out += [f"+ {n} ({(i + 0.5) * p:.6f},{(j + 0.5) * p:.6f},{z:g})" for (i, j), n in named.items()
                    if 0 <= i - gi < ni and 0 <= j - gj < nj and mask[i - gi, j - gj]]
            out += [(f"+ hole rect ({(gi + a + 0.5) * p:.6f},{(gj + b + 0.5) * p:.6f},{z:g},"
                     f"{(gi + c + 0.5) * p:.6f},{(gj + d + 0.5) * p:.6f},{z:g})") for a, b, c, d in _hole_rects(mask)]
            out.append("")
        return out


def _window_deck(c: dict, scale: float = 1.0) -> tuple[list[str], dict]:
    """(the deck's lines, its counts) of window case c (inp_window, window_counts)."""
    import shapely
    from shapely.geometry import MultiPolygon, Point, Polygon

    doc = window_doc(c)
    p = c["lattice_mm"] * scale
    order = [e["name"] for e in doc["layers"]]
    t_of = {e["name"]: e["t_mm"] for e in doc["layers"]}
    z_of = {e["name"]: e["z_mm"] + e["t_mm"] / 2 for e in doc["layers"]}  # each layer's copper mid-plane
    copper: dict[tuple[str, str], tuple[_Raster, object]] = {}
    for k, e in enumerate(doc["copper"]):
        geom = shapely.make_valid(MultiPolygon([Polygon(r[0], r[1:]) for r in e["polygons"]]))
        copper[(e["layer"], e["net"])] = (_Raster(f"c{k}", geom, z_of[e["layer"]], p, t_of[e["layer"]]), geom)
    body: list[str] = []
    barrels = 0
    reach = TIE_REACH_P * p

    def strips(vid: str, xy: tuple[float, float], drill: float, upper: tuple[str, str], lower: tuple[str, str],
               what: str) -> None:
        """A barrel (_barrel) between the copper upper and lower ((layer, net) each), each strip tied at each end, at
        its own place, to the kept node of that copper nearest it (as inp_path ties each strip to the plate under
        it)."""
        nonlocal barrels
        (ra, _), (rb, _) = copper[upper], copper[lower]
        seg, ends, _ = _barrel(vid, xy, drill / 2 + PLATING_MM / 2, PLATING_MM, ra.z, rb.z, "", join=False)
        body.extend(seg)
        for k, (end, xs, ys) in enumerate(ends):
            body.extend([f".equiv {ra.tie(xs, ys, reach, f'{what} strip {k} on {upper[0]}')} N{vid}t{k}",
                         f".equiv {rb.tie(xs, ys, reach, f'{what} strip {k} on {lower[0]}')} {end}"])
        barrels += 1

    for n, v in enumerate(doc["vias"]):  # vias and plated holes: tied where their net's copper meets the barrel
        x, y, net = v["x"], v["y"], v["net"]
        disc = Point(x, y).buffer(v["drill"] / 2 + PLATING_MM, quad_segs=16)
        span = order[order.index(v["from"]):order.index(v["to"]) + 1]
        tie = [layer for layer in span if (layer, net) in copper and copper[(layer, net)][1].intersects(disc)]
        if len(tie) < 2:
            body.append(f"* {net} via {n} at ({x:g}, {y:g}): its net's copper meets it on {len(tie)} layer of the "
                        "window, left out (no current)")
            continue
        body.append(f"* {net} via {n} at ({x:g}, {y:g}), {tie[0]} to {tie[-1]}")
        for s, (a, b) in enumerate(pairwise(tie)):
            strips(f"v{n}_{s}", (x, y), v["drill"], (a, net), (b, net), f"{c['name']}: {net} via {n}")
    for n, sh in enumerate(doc["shorts"]):  # the closure: each a barrel between its cavity's two plates
        x, y = sh["x"], sh["y"]
        nets = []
        for layer in (sh["upper"], sh["lower"]):
            on = [net for (ly, net), (_, g) in copper.items() if ly == layer and g.covers(Point(x, y))]
            if len(on) != 1:
                raise ValueError(f"{c['name']}: short {n} at ({x:g}, {y:g}) meets {len(on)} plates on {layer}")
            nets.append(on[0])
        body.append(f"* short {n} at ({x:g}, {y:g}): {nets[0]} on {sh['upper']} to {nets[1]} on {sh['lower']}")
        strips(f"s{n}", (x, y), sh["drill"], (sh["upper"], nets[0]), (sh["lower"], nets[1]), f"{c['name']}: short {n}")
    # the pads: each an equipotential contact (every kept node of its copper under it at one node, Npad<k>), one
    # per pad and layer (a pad clipped into several polygons is one contact)
    contact: dict[tuple[str, str], list[str]] = {}
    for e in doc["pads"]:
        poly = Polygon(e["polygon"][0], e["polygon"][1:])
        contact.setdefault((e["key"], e["layer"]), []).extend(copper[(e["layer"], e["net"])][0].nodes_in(poly))
    ties, pad_node = ["* the pads: each one node"], {}
    for k, (key, names) in enumerate(contact.items()):
        if not names:
            raise ValueError(f"{c['name']}: pad {key[0]} on {key[1]} holds no lattice node")
        pad_node[key] = f"Npad{k}"
        ties += _equiv([pad_node[key], *dict.fromkeys(names)])
    # the port: the part's spec.net pads tied (plus), its spec.ref_net pads tied (minus), on its mounting layer (a
    # plated hole's pad on the other layers is copper its barrel joins, not the port's tie): the window's first layer
    # or its last (layers in stack order)
    mount = doc["mount"]
    if mount not in (order[0], order[-1]):
        raise ValueError(f"{c['name']}: the mounting layer {mount} is neither the first nor the last of the window's "
                         f"layers {order}")
    top = mount == order[0]
    ends = []
    for side in ("plus", "minus"):
        missing = [key for key in doc[side] if (key, mount) not in pad_node]
        if missing or not doc[side]:
            raise ValueError(f"{c['name']}: {side} pads {missing or doc[side]} have no contact on {mount}")
        group = [pad_node[(key, mount)] for key in doc[side]]
        ties += [f"* the port's {side} terminal: {', '.join(doc[side])}", *_equiv(group)]
        ends.append(group[0])
    if doc["body"] is None:
        port = [f".external {ends[0]} {ends[1]} {doc['port']}"]
    else:  # on the mounting copper's outer face: above the window's top layer, below its bottom one
        t = t_of[mount]
        z = z_of[mount] + t if top else z_of[mount] - t
        port = _body(tuple(doc["body"]["from"]), tuple(doc["body"]["to"]), z, doc["body"]["w"], t, ends[0], ends[1],
                     doc["port"], f"{'on top of' if top else 'below'} the {mount} copper")
    lines = [f"* window case {c['name']}: {c['what']} (tools/fasthenry/make_cases.py)",
             (f"* {c['window']} (sha256 {c['sha256']}): port {doc['port']} on {mount}, the copper of {len(order)} "
              f"layers on a {p:g} mm lattice"), ".units mm", f".default sigma={SIGMA_PER_MM:g}", ""]
    for raster, _ in copper.values():
        lines += raster.lines()
    lines += body + [""] + ties + [""] + port
    lines += [f".freq fmin={FREQ_HZ:g} fmax={FREQ_HZ:g} ndec=1", ".end", ""]
    long = [k for k, line in enumerate(lines) if len(line) >= FH_LINE - 1]
    if long:
        raise ValueError(f"{c['name']}: deck line {long[0] + 1} is {len(lines[long[0]])} characters long")
    if open_ := open_ports("\n".join(lines)):
        raise ValueError(f"{c['name']}: the plus and minus terminals of port {open_[0]} are not joined through the "
                         "deck's conductors (its planes, barrels, shorts and pad contacts): an open circuit")
    per = {f"{layer} {net}": raster.counts() for (layer, net), (raster, _) in copper.items()}
    segs = sum(s for _, s in per.values())
    extra = NSTRIP * barrels + (2 if doc["body"] is not None else 0)  # the strips and the body's two segments
    counts = {"copper": {k: n for k, (n, _) in per.items()}, "nodes": sum(n for n, _ in per.values()),
              "segments": segs + extra, "filaments": 3 * segs + NSTRIP * barrels
              + (2 * 3 * BODY_NWINC if doc["body"] is not None else 0),
              "planes": sum(len(r.groups) for r, _ in copper.values())}
    return lines, counts


def inp_window(c: dict, scale: float = 1.0) -> str:
    """The FastHenry input of a window case (WINDOW; its window JSON, window_doc): each (layer, net)'s copper of the
    JSON rasterised (_Raster) at lattice_mm x scale, as thick as its layer's copper (the JSON's t_mm for that layer)
    at the layer's mid-plane; each pad an equipotential contact on its layer; each via or plated hole a barrel
    (_barrel: NSTRIP plating strips of PLATING_MM on the radius drill/2 + PLATING_MM/2) between the layers of its span
    where its net's copper meets the barrel, each strip tied there, at its own place, to that copper's kept node
    nearest it (within TIE_REACH_P pitches); each short a barrel between its cavity's two plates, tied alike; the port
    between the part's plus pads (tied) and its minus pads (tied) on its mounting layer, or across the body's cut
    (_body, on the mounting copper's outer face) where the JSON has a body; refused where the deck's conductors do not
    join the port's terminals (open_ports); run under WINDOW_FH_OPTS (fh_opts). scale < 1 refines the lattice (a
    convergence study)."""
    return "\n".join(_window_deck(c, scale)[0])


def window_counts(c: dict, scale: float = 1.0) -> dict:
    """A window deck's size: kept lattice nodes ("nodes", and per "layer net" in "copper"), segments (plane segments,
    barrel strips and the body's two), filaments (FastHenry's: nhinc 3 per plane segment, one per strip, nhinc 3 x
    nwinc BODY_NWINC per body segment) and planes. The memory of a FastHenry run grows with them."""
    return _window_deck(c, scale)[1]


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
        return inp_pair(c, mesh_mm * c.get("fh_scale", 1.0), plane_mm or tuple(c["plane_mm"]), nstrip, mesh_mm)
    if kind == PHYS:
        if plane_mm is not None:
            raise ValueError(f"{c['name']}: a physical-copper case's planes are its window")
        return inp_phys(c, mesh_mm)
    if kind == PATH:  # its own planes (inp_path): no plane mesh or size applies
        if plane_mm is not None:
            raise ValueError(f"{c['name']}: a path case's copper is its own drawing")
        return inp_path(c, c.get("fh_scale", 1.0))
    if kind == WINDOW:  # its window JSON's copper on its lattice (inp_window)
        if plane_mm is not None:
            raise ValueError(f"{c['name']}: a window case's copper is its window JSON's")
        return inp_window(c, c.get("fh_scale", 1.0))
    return WRITERS[kind](c, mesh_mm, plane_mm or tuple(c["plane_mm"]))


def fh_opts(c: dict) -> tuple[str, ...]:
    """FastHenry's options for a case's deck: PATH_FH_OPTS for a path case, WINDOW_FH_OPTS for a window case,
    FastHenry's defaults for the others."""
    return {PATH: PATH_FH_OPTS, WINDOW: WINDOW_FH_OPTS}.get(c.get("kind"), ())


def solve_z(text: str, binary: Path, opts: tuple[str, ...] = ()) -> tuple[float, list[list[complex]]]:
    """Run FastHenry on `text` (with options `opts`); return (its frequency, Hz; the port impedance matrix in ohm, the
    .external order)."""
    with tempfile.TemporaryDirectory(prefix="fh-") as tmp:
        p = Path(tmp) / "case.inp"
        p.write_text(text)
        run = subprocess.run([str(binary), p.name, *opts], cwd=tmp, check=True, capture_output=True, text=True,
                             stdin=subprocess.DEVNULL)
        out = run.stdout + run.stderr
        if "Convergence not reached" in out:
            raise RuntimeError("FastHenry's iterative solve did not converge")
        bad = [line for line in out.splitlines() if line.startswith("Error:") or "Internal error" in line]
        if bad:
            raise RuntimeError(f"FastHenry: {bad[0]}")
        z = (Path(tmp) / "Zc.mat").read_text()
    head = re.search(r"Impedance matrix for frequency = ([-+0-9.eE]+) (\d+) x (\d+)\n", z)
    n = int(head.group(2))
    rows = z[head.end():].strip().split("\n")[:n]
    num = r"([-+]?[0-9.]+(?:[eE][-+]?\d+)?)\s*([-+][0-9.]+(?:[eE][-+]?\d+)?)j"
    return float(head.group(1)), [[complex(float(a), float(b)) for a, b in re.findall(num, r)] for r in rows]


def solve(text: str, binary: Path) -> float:
    """Run FastHenry on `text`; return the port inductance in H at FREQ_HZ (imag(Z) / omega)."""
    f, z = solve_z(text, binary)
    return z[0][0].imag / (2 * math.pi * f)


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
    if kind in (PATH, WINDOW):  # the copper is the geometry (a window's: its JSON, by sha256)
        return {}
    raise ValueError(f"{c['name']}: unknown kind {kind!r}")


def _entry(c: dict, l_h: float, mesh_mm: float, z: tuple[float, list[list[complex]]] | None = None) -> dict:
    """A case's JSON entry. A path case's (z: solve_z's): reference_h the first port's L at FREQ_HZ, with two or more
    ports reference_matrix_h (their L matrix, the .external order); the DC deck's reference_r_ohm (Re Z) instead. A
    window case's "reference" names FastHenry's options, its JSON file and the lattice pitch."""
    out = {"geometry": c, "reference_h": l_h, "source": "FastHenry", "inp": f"tools/fasthenry/cases/{c['name']}.inp"}
    if c.get("kind") == PATH:
        f, zm = z
        w = 2 * math.pi * f
        if f < FREQ_HZ:
            out["reference_h"] = None
            out["reference_r_ohm"] = zm[0][0].real
        elif len(zm) > 1:
            out["reference_matrix_h"] = [[v.imag / w for v in row] for row in zm]
        scale = c.get("fh_scale", 1.0)
        body = f"; {c['body']}'s body strip drawn (body_lines)" if c.get("body") else ""
        out["reference"] = (f"{FH_VERSION} {' '.join(PATH_FH_OPTS)}; {f:g} Hz; zones as non-uniform planes from "
                            f"{PATH_BASE_MM * scale:g} mm cells, refined under tracks and round contacts"
                            f"{f' (cells x {scale:g})' if scale != 1 else ''}; tracks as segments{body}")
    elif c.get("kind") == WINDOW:
        f, _ = z
        out["reference"] = (f"{FH_VERSION} {' '.join(WINDOW_FH_OPTS)}; {f:g} Hz; {c['window']} (sha256 "
                            f"{c['sha256']}) rasterised on a {c['lattice_mm'] * c.get('fh_scale', 1.0):g} mm lattice")
    elif c.get("kind") == PHYS:
        x0, y0, x1, y1 = c["window_mm"]
        out["reference"] = (f"{FH_VERSION}; {FREQ_HZ:g} Hz; planes {x1 - x0:g} x {y1 - y0:g} mm meshed at {mesh_mm:g} "
                            f"mm; top copper rasterised at {c['top_mesh_mm']:g} mm")
    elif c.get("kind", "decap") != "decap" or c.get("closure"):  # "cases": in the document's "reference"
        px, py = c.get("plane_mm", DECAP_PLANE)
        out["reference"] = (f"{FH_VERSION}; {FREQ_HZ:g} Hz; planes {px:g} x {py:g} mm meshed at "
                            f"{mesh_mm * c.get('fh_scale', 1.0):g} mm")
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
                        "ruling R20.5); path_cases: parts fed through copper outside the plates (path islands, "
                        "bridges; copper-path plan Task 5), drawn whole (zones as non-uniform planes, tracks as "
                        "segments), the loop closed across the cavity at one point. Those five check the plane model "
                        "only. local_cases: the local field solve's references (plate-field-solve plan Task 2): the "
                        "plate-pad and relief path decks with the part's body strip drawn, held-out decks, and "
                        "windows of whole synthetic boards and of Kria ports, their copper read from window JSON "
                        "files (tools/fasthenry/windows) and rasterised on a uniform lattice.",
                "reference": f"{FH_VERSION}; {FREQ_HZ:g} Hz; planes {DECAP_PLANE[0]:g} x {DECAP_PLANE[1]:g} mm "
                             f"meshed at {MESH_MM:g} mm (cases; the other sections give their own)",
                "tolerance": 0.20})
    for key, defs in SECTIONS:
        have = {e["geometry"]["name"]: e for e in doc.get(key, [])}
        have.update({n: e for n, e in solved.items() if n in {c["name"] for c in defs}})
        for c in defs:  # a case drawn as another's deck (PATH_FILL) takes that case's solve
            if c.get("same_deck") in have:
                base = have[c["same_deck"]]
                have[c["name"]] = {**base, "geometry": _plain(full(c)), "inp": f"tools/fasthenry/cases/{c['name']}.inp",
                                   "reference": f"{base['reference']}; the deck of {c['same_deck']} (the same copper)",
                                   "derived": _plain(derived(full(c)))}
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
        solved, failed = [], []
        with ThreadPoolExecutor(max_workers=a.jobs) as pool:
            # each value printed as it comes (in case order); a case that fails is reported and the others still solved
            # and written
            solve = [(c, text) for c, text in zip(todo, texts) if not c.get("same_deck")]  # _merge copies those
            runs = [pool.submit(solve_z, text, a.binary, fh_opts(c)) for c, text in solve]
            for (c, _), run in zip(solve, runs):
                try:
                    f, z = run.result()
                except RuntimeError as e:
                    failed.append(c["name"])
                    print(f"{c['name']:24s} FAILED: {e}", flush=True)
                    continue
                l_h = z[0][0].imag / (2 * math.pi * f)
                solved.append((c, l_h, (f, z)))
                if c.get("kind") in (PATH, WINDOW):
                    what = (f"R {z[0][0].real * 1e3:.4f} mOhm at {f:g} Hz" if f < FREQ_HZ else
                            "L " + ", ".join(f"{v.imag / (2 * math.pi * f) * 1e12:.2f}" for row in z for v in row)
                            + " pH")
                    print(f"{c['name']:24s} {what} ({c['kind']} case)", flush=True)
                    continue
                plane = a.plane or c.get("plane_mm", DECAP_PLANE)
                if c.get("kind") == PHYS:  # its window
                    plane = (c["window_mm"][2] - c["window_mm"][0], c["window_mm"][3] - c["window_mm"][1])
                print(f"{c['name']:24s} {l_h * 1e12:8.2f} pH ({c.get('closure', a.closure)} closure, planes "
                      f"{plane[0]:g} x {plane[1]:g} mm, mesh {a.mesh * c.get('fh_scale', 1.0):g} mm, {a.strips} strips "
                      "per barrel)", flush=True)
        if reference and solved:
            old = json.loads(JSON_PATH.read_text()) if (a.only or failed) and JSON_PATH.is_file() else None
            doc = _merge(old, {c["name"]: _entry(c, l_h, a.mesh, z) for c, l_h, z in solved})
            JSON_PATH.write_text(json.dumps(doc, indent=1) + "\n")
            print(JSON_PATH)
        if failed:
            print(f"failed: {' '.join(failed)}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
