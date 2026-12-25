"""Solver studies 1 and 2 (plate-field-solve, rulings R4.8 and R4.13): where a pad lies on its plate, is the field
solver right or the FastHenry family decks? Each study two cases (STUDIES) drawn identically for both solvers, each
solved at three levels by each, both extrapolated (Richardson, observed order); the decision rules are the briefs'
(.superpowers/sdd/2026-12-23-plate-field-solve/study-1-brief.md, study-2-brief.md), fixed before any run.

    python3 tools/fasthenry/solver_study.py                 # write the decks (tools/fasthenry/study/*.inp), print sizes
    python3 tools/fasthenry/solver_study.py --probe DECK    # FastHenry's filament count of one deck (stopped there)
    python3 tools/fasthenry/solver_study.py --run DECK --budget-gb B   # solve one deck, record it in the JSON
    python3 tools/fasthenry/solver_study.py --run DECK --budget-gb B --defer   # ... into its own result file
    python3 tools/fasthenry/solver_study.py --record        # merge the result files into the JSON (one recorder)
    python3 tools/fasthenry/solver_study.py --status        # the recorded runs and the extrapolations

The cases (STUDY_CASES, path-case dicts as make_cases.py's, in the study frame: the board's lower-left corner at 0):
- study_p4: path_plate_pad_p4's physics on a cropped board (BOARD_MM): the F.Cu VDD plate over the In1 GND plane,
  35 um copper, 0.2 mm between them (mid-planes 0.235 mm apart); C1's 1 x 1 mm VDD pad in the plate and its 1 x 1 mm
  GND pad 4 mm away (centres) in a clearance of the plate, two GND vias in the GND pad into In1, the far short F.Cu to
  In1 6.1 mm beyond the GND pad (the deck's 6 mm, rounded to the grid), the port an open gap across the two pads.
- study_p4_via_in2: the same with path_plate_pad_p4_via_in2's In2 VDD plane, its via in C1's VDD pad and its second
  via beside the far short, each through a clearance of In1.
- study_spokes (study 2): path_mixed_rail_spokes' physics on a 12 x 5 mm board (SPOKES_BOARD_MM): study_p4's plates,
  C1's 1 x 1 mm VDD pad in a square relief of the F.Cu plate (a 0.2 mm ring) joined to it by four 0.2 mm spokes on
  the pad's axes, its GND pad 2 mm on in a clearance with two GND vias into In1, the far short 6.1 mm beyond.
- study_bridge (study 2): path_bridge_two_nets' physics on a 14 x 7.2 mm board: the F.Cu VDD plate and the In1 GND
  plane both split by a 6 mm gap (BRIDGE_A_MM, BRIDGE_B_MM), crossed by a 1 mm VDD trace on F.Cu and a 1 mm GND
  trace on In1 5 mm apart; GND on B.Cu under everything, joined to In1's piece B by one via; C1's 0.4 x 0.4 mm VDD
  pad on plate A, its GND pad 1 mm on in a clearance with a via in the pad into In1; the far short on plate B.
Every copper edge lies on the coarsest lattice (COARSE_MM, anchored at the board's corner), so each level refines the
one before exactly; every via and short centre is a vertex of that lattice, so its strips sit alike at every level.
What was rounded against the decks is in ROUNDED.

The decks (DECKS, tools/fasthenry/study/<name>.inp):
- conforming (<case>_c<p>): each (layer, net) of copper one uniform FastHenry plane on the lattice of pitch p
  (make_cases._Raster: nodes at the cell centres, segments p wide between adjacent nodes, nhinc=3 rh=2, the
  clearance a hole), each pad one equipotential contact over its nodes, each via and the short a barrel of 8 plating
  strips tied at each end to the nearest node of its copper (make_cases._barrel, as the window decks): the field
  solver's grid and network, link for link (validation/test_solver_study.py checks it). Levels CONFORMING_MM.
- deck style (<case>_deck<s>): make_cases.inp_path on the same case at fh_scale s (DECK_SCALES): the family decks'
  drawing (seamed pieces, 0.5 mm base cells, refinement round contacts), FastHenry's PATH_FH_OPTS.

The local gate's conforming references (ruling R4.17, plate-field-solve Task 2b; GATE_CASES): each LOCAL_BODY deck
and each path-kind held-out deck of make_cases.py (their family decks SUPERSEDED there), and pair_5, redrawn as a
conforming case <base>_c in the study frame on its own coarsest lattice (coarse_mm), its levels GATE_LEVELS (three
nested, or two with FastHenry's order assumed 1: gate_extrapolation), its decks <base>_c<p>; what was rounded and
cropped against each base deck is in ROUNDED[<base>_c]. FastHenry only: their 2D and field-solver values are Task 7's
(held out), and validation/solver_study.py builds them (board) but solves none.

The JSON (JSON_PATH, never make_cases' mount_l_cases.json): "geometry" the cases (with each one's levels), "fasthenry"
one entry per deck run (this file's --run), "field" one per field-solver level (validation/solver_study.py). Each run
is one process and one entry, written under a lock (record): a run that dies is run again; a run with --defer writes
its entry to a result file of its own (OUT/results/), merged by one recorder (--record), so that two FastHenry runs
never write the JSON at once. FastHenry runs in OUT/<deck>/, its output in OUT/<deck>.log; nothing of it is committed
(FastHenry's licence: internal noncommercial use, a validation tool). This file reads nothing from emsolver.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import os
import re
import subprocess
import sys
import time
from itertools import pairwise
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STUDY_DIR = HERE / "study"
JSON_PATH = HERE / "solver_study.json"
OUT = ROOT / "out" / "fasthenry" / "study"


def _make_cases():
    spec = importlib.util.spec_from_file_location("fasthenry_make_cases_study", HERE / "make_cases.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mc = _make_cases()

# ---- the geometry (mm, the study frame: the board's lower-left corner at 0) -------------------------------------
COARSE_MM = 0.2  # the coarsest lattice: every copper edge on it, every via and short centre at one of its vertices
BOARD_MM = (14.0, 5.0)  # the crop (the decks' 20 x 10 mm): the finest levels' memory (study-1-report.md)
PAD_MM = 1.0  # C1's pads, square
VDD_PAD = (2.5, 2.5)  # C1's VDD pad centre (the deck's (-5, 0))
GND_PAD = (6.5, 2.5)  # C1's GND pad centre, 4 mm on (the deck's (-1, 0))
CLEARANCE_MM = 0.2  # the GND pad's clearance in the F.Cu plate (the deck's 0.12, rounded up to the lattice)
GND_VIAS = ((6.4, 2.2), (6.4, 2.8))  # drill 0.2, pad 0.4, F.Cu to In1 (the deck's (-1, +-0.25))
SHORT = (12.6, 2.6)  # the far short, drill 0.3, F.Cu to In1 (the deck's (5, 0))
VDD_VIAS = ((2.4, 2.6), (12.6, 3.6))  # study_p4_via_in2: drill 0.2, pad 0.4, F.Cu to In2 (the deck's (-5, 0), (5, 1))
IN1_CLEARANCE_MM = 0.8  # their square clearances in In1 (the deck's 0.6: a square about a vertex of the lattice)
ROUNDED = {
    "frame": "the study frame is the deck frame shifted by (+7.5, +2.5) mm",
    "board": "14 x 5 mm (deck frame x -7.5 to 6.5, y -2.5 to 2.5) against the decks' 20 x 10 mm",
    "clearance": "the GND pad's F.Cu clearance 0.2 mm against the decks' 0.12 mm",
    "gnd_vias": "(-1.1, -0.3) and (-1.1, 0.3) in the deck frame against the decks' (-1, -0.25) and (-1, 0.25)",
    "short": "(5.1, 0.1) in the deck frame against the decks' (5, 0)",
    "vdd_vias": "(-5.1, 0.1) and (5.1, 1.1) in the deck frame against the decks' (-5, 0) and (5, 1), in 0.8 mm "
                "square In1 clearances against the decks' 0.6 mm",
}


def _square(layer: str, xy: tuple[float, float], side: float) -> list:
    return [layer, xy[0] - side / 2, xy[1] - side / 2, xy[0] + side / 2, xy[1] + side / 2]


def _study(via_in2: bool) -> dict:
    w, h = BOARD_MM
    zones = [["VDD", "F.Cu", 0.0, 0.0, w, h], ["GND", "In1.Cu", 0.0, 0.0, w, h]]
    holes = [_square("F.Cu", GND_PAD, PAD_MM + 2 * CLEARANCE_MM)]
    vias = [["GND", x, y, 0.2, 0.4, "F.Cu", "In1.Cu"] for x, y in GND_VIAS]
    name, what = "study_p4", ("solver study 1: path_plate_pad_p4's physics on a 14 x 5 mm board, every edge on a "
                              "0.2 mm lattice (tools/fasthenry/solver_study.py)")
    if via_in2:
        zones.append(["VDD", "In2.Cu", 0.0, 0.0, w, h])
        holes += [_square("In1.Cu", xy, IN1_CLEARANCE_MM) for xy in VDD_VIAS]
        vias += [["VDD", x, y, 0.2, 0.4, "F.Cu", "In2.Cu"] for x, y in VDD_VIAS]
        name, what = "study_p4_via_in2", ("solver study 1: study_p4 with path_plate_pad_p4_via_in2's In2 VDD plane, "
                                          "its via in C1's VDD pad and its via beside the far short "
                                          "(tools/fasthenry/solver_study.py)")
    return mc._path(name, what, zones=zones, holes=holes, pads=mc._decap("C1", VDD_PAD, GND_PAD, (PAD_MM, PAD_MM)),
                    vias=vias, shorts=[[*SHORT, 0.3, "F.Cu", "In1.Cu"]], **mc.C1)


# Solver study 2 (ruling R4.13; .superpowers/sdd/2026-12-23-plate-field-solve/study-2-brief.md): the same lattice.
# study_spokes, path_mixed_rail_spokes' physics: the F.Cu VDD plate over the In1 GND plane, C1's VDD pad in a square
# relief of the plate joined to it by four spokes, its GND pad 2 mm on in a clearance with two GND vias into In1, the
# far short 6.1 mm beyond the GND pad (study_p4's), the deck frame shifted by (+5.5, +2.5).
SPOKES_BOARD_MM = (12.0, 5.0)  # the crop (the deck's 20 x 10 mm)
SPOKES_VDD_PAD = (2.5, 2.5)  # C1's VDD pad centre, 1 x 1 mm (the deck's (-3, 0))
SPOKES_GND_PAD = (4.5, 2.5)  # C1's GND pad centre, 2 mm on (the deck's (-1, 0))
RELIEF_GAP_MM = 0.2  # the relief's gap round the VDD pad (the deck's 0.12, rounded up to the lattice): a square ring
SPOKE_W_MM = 0.2  # each spoke's width (the deck's 0.3: off the lattice, 1.5 cells; 0.2 keeps each spoke on its pad's
#   axis, as the deck's, since a centred spoke on a 1 mm pad on this lattice is an odd number of 0.2 mm cells wide)
SPOKES_CLEARANCE_MM = 0.2  # the GND pad's clearance in the F.Cu plate (the deck's 0.12)
SPOKES_GND_VIAS = ((4.4, 2.2), (4.4, 2.8))  # drill 0.2, pad 0.4, F.Cu to In1 (the deck's (-1, +-0.25))
SPOKES_SHORT = (10.6, 2.6)  # the far short, drill 0.3, F.Cu to In1 (the deck's (5, 0))
# study_bridge, path_bridge_two_nets' physics: the F.Cu VDD plate and the In1 GND under it both split, plate A (C1's)
# and plate B (the far short's) crossed by a 1 mm VDD trace on F.Cu and a 1 mm GND trace on In1 5 mm apart, each 1 mm
# into both pieces; GND on B.Cu under everything, joined to In1's piece B by one via; C1's VDD pad on plate A, its GND
# pad in a clearance of it with a via in the pad into In1. Cropped piece by piece (no one shift of the deck frame):
# the gap 6 mm against the deck's 10, the pieces shorter and lower (ROUNDED).
BRIDGE_H_MM = 7.2  # every piece's height (the deck's 8: |y| <= 4)
BRIDGE_A_MM = (0.0, 3.6)  # plate A, on F.Cu and In1 alike (the deck's F.Cu -16..-10 and In1 -17..-10)
BRIDGE_B_MM = (9.6, 14.0)  # plate B, on F.Cu and In1 alike (the deck's F.Cu 0..6 and In1 0..7); B.Cu 0..14
BRIDGE_TRACE_Y = (1.1, 6.1)  # the VDD trace's (F.Cu) and the GND trace's (In1) centre lines (the deck's -2.5, 2.5)
BRIDGE_TRACE_W_MM = 1.0  # both traces (the deck's)
BRIDGE_PAD_MM = 0.4  # C1's pads, square (the deck's 0.5: off the lattice)
BRIDGE_VDD_PAD = (1.2, 3.6)  # C1's VDD pad centre (the deck's (-13.5, 0))
BRIDGE_GND_PAD = (2.2, 3.6)  # C1's GND pad centre, 1 mm on (the deck's (-12.5, 0)); its via at its centre
BRIDGE_CLEARANCE_MM = 0.2  # the GND pad's clearance in plate A (the deck's 0.1)
BRIDGE_SHORT = (13.0, 3.6)  # the far short, drill 0.3, F.Cu to In1, 3.4 mm into plate B (the deck's (3.5, 0): 3.5)
BRIDGE_BCU_VIA = (13.4, 0.6)  # the GND via In1 to B.Cu, drill 0.3, pad 0.6 (the deck's (6.5, -3.5))
ROUNDED.update({
    "study_spokes frame": "the deck frame shifted by (+5.5, +2.5) mm",
    "study_spokes board": "12 x 5 mm (deck frame x -5.5 to 6.5, y -2.5 to 2.5) against the deck's 20 x 10 mm",
    "study_spokes relief": "C1's VDD pad in a 1.4 mm square hole of the F.Cu plate (a 0.2 mm square ring) against the "
                           "deck's 1.24 mm (0.12 mm), cut by four spokes 0.2 mm wide on the pad's axes against the "
                           "deck's 0.3 mm, each from 0.1 mm inside the pad's edge to 0.1 mm into the plate (the deck's "
                           "0.1 and 0.13 mm)",
    "study_spokes clearance": "the GND pad's F.Cu clearance 0.2 mm against the deck's 0.12 mm",
    "study_spokes gnd_vias": "(-1.1, -0.3) and (-1.1, 0.3) in the deck frame against the deck's (-1, -0.25) and "
                             "(-1, 0.25)",
    "study_spokes short": "(5.1, 0.1) in the deck frame against the deck's (5, 0)",
    "study_bridge frame": "no one shift of the deck frame: each piece cropped; y 3.6 is the deck's y 0 (C1's pads, "
                          "the short), the traces 2.5 mm either side of it as the deck's",
    "study_bridge pieces": "plates A x 0 to 3.6 and B x 9.6 to 14 on F.Cu and In1 alike, y 0 to 7.2, B.Cu x 0 to 14, "
                           "against the deck's F.Cu A 6 and B 6 mm long, In1 A and B 7 mm (1 mm past F.Cu at the "
                           "outer ends), B.Cu 24 mm, all 8 mm high",
    "study_bridge gap": "6 mm (x 3.6 to 9.6) against the deck's 10 mm; the traces 8 mm long against 12 mm",
    "study_bridge pads": "C1's pads 0.4 x 0.4 mm at x 1.2 and 2.2 (1 mm apart, as the deck's) against the deck's "
                         "0.5 x 0.5 mm; the GND pad's clearance 0.2 mm against 0.1 mm (the plate between the VDD pad "
                         "and the clearance 0.4 mm, as the deck's); the VDD pad's edge 1 mm from plate A's outer edge "
                         "and the clearance's 1 mm from the gap, against the deck's 2.25 and 2.15 mm",
    "study_bridge short": "3.4 mm into plate B, 1 mm from its far edge, against the deck's 3.5 and 2.5 mm",
    "study_bridge bcu_via": "(13.4, 0.6), 0.6 mm in from plate B's far corner under F.Cu B, against the deck's "
                            "(6.5, -3.5), in In1's 1 mm past F.Cu B",
})


def _spokes() -> dict:
    """study_spokes (above): path_mixed_rail_spokes' copper, each spoke a track from 0.1 mm inside the pad's edge to
    0.1 mm into the plate (its round ends inside the pad and the plate, so that the copper's edges stay on the
    lattice)."""
    w, h = SPOKES_BOARD_MM
    (vx, vy), half = SPOKES_VDD_PAD, PAD_MM / 2
    zones = [["VDD", "F.Cu", 0.0, 0.0, w, h], ["GND", "In1.Cu", 0.0, 0.0, w, h]]
    holes = [_square("F.Cu", SPOKES_VDD_PAD, PAD_MM + 2 * RELIEF_GAP_MM),
             _square("F.Cu", SPOKES_GND_PAD, PAD_MM + 2 * SPOKES_CLEARANCE_MM)]
    a, b = half - 0.1, half + RELIEF_GAP_MM + 0.1  # each spoke's ends, from the pad's centre
    tracks = [["VDD", "F.Cu", vx + sx * a, vy + sy * a, vx + sx * b, vy + sy * b, SPOKE_W_MM]
              for sx, sy in ((0, 1), (0, -1), (-1, 0), (1, 0))]
    return mc._path("study_spokes", "solver study 2: path_mixed_rail_spokes' physics on a 12 x 5 mm board, its relief "
                    "a square ring cut by four 0.2 mm spokes, every edge on a 0.2 mm lattice "
                    "(tools/fasthenry/solver_study.py)", zones=zones, holes=holes, tracks=tracks,
                    pads=mc._decap("C1", SPOKES_VDD_PAD, SPOKES_GND_PAD, (PAD_MM, PAD_MM)),
                    vias=[["GND", x, y, 0.2, 0.4, "F.Cu", "In1.Cu"] for x, y in SPOKES_GND_VIAS],
                    shorts=[[*SPOKES_SHORT, 0.3, "F.Cu", "In1.Cu"]], **mc.C1)


def _bridge() -> dict:
    """study_bridge (above): path_bridge_two_nets' copper, each trace from 1 mm inside plate A to 1 mm into plate B
    (its round ends inside the plates)."""
    h, (a0, a1), (b0, b1) = BRIDGE_H_MM, BRIDGE_A_MM, BRIDGE_B_MM
    zones = [["VDD", "F.Cu", a0, 0.0, a1, h], ["VDD", "F.Cu", b0, 0.0, b1, h], ["GND", "In1.Cu", a0, 0.0, a1, h],
             ["GND", "In1.Cu", b0, 0.0, b1, h], ["GND", "B.Cu", a0, 0.0, b1, h]]
    holes = [_square("F.Cu", BRIDGE_GND_PAD, BRIDGE_PAD_MM + 2 * BRIDGE_CLEARANCE_MM)]
    (yv, yg), w = BRIDGE_TRACE_Y, BRIDGE_TRACE_W_MM
    tracks = [["VDD", "F.Cu", a1 - 1.0, yv, b0 + 1.0, yv, w], ["GND", "In1.Cu", a1 - 1.0, yg, b0 + 1.0, yg, w]]
    vias = [["GND", *BRIDGE_GND_PAD, 0.2, 0.4, "F.Cu", "In1.Cu"], ["GND", *BRIDGE_BCU_VIA, 0.3, 0.6, "In1.Cu", "B.Cu"]]
    return mc._path("study_bridge", "solver study 2: path_bridge_two_nets' physics, the gap 6 mm, on a 14 x 7.2 mm "
                    "board, every edge on a 0.2 mm lattice (tools/fasthenry/solver_study.py)", zones=zones,
                    holes=holes, tracks=tracks,
                    pads=mc._decap("C1", BRIDGE_VDD_PAD, BRIDGE_GND_PAD, (BRIDGE_PAD_MM, BRIDGE_PAD_MM)), vias=vias,
                    shorts=[[*BRIDGE_SHORT, 0.3, "F.Cu", "In1.Cu"]], **mc.C1)


STUDIES = {1: ("study_p4", "study_p4_via_in2"), 2: ("study_spokes", "study_bridge")}  # each study's cases
STUDY_CASES = {c["name"]: c for c in (_study(False), _study(True), _spokes(), _bridge())}
STUDY_OF = {name: n for n, names in STUDIES.items() for name in names}
CONFORMING_MM = (0.2, 0.1, 0.05)  # FastHenry's conforming levels, each cell halved
DECK_SCALES = (1.0, 0.5)  # the deck style's fh_scale
FIELD_MM = (0.1, 0.05, 0.025)  # the field solver's levels (validation/solver_study.py)
# FastHenry's defaults (as the window decks), the iteration cap raised from 200 to 300 (the conforming decks converge
# in under 100 iterations). FastHenry's GMRES reserves its whole Krylov space at the start, cap + 1 vectors of the mesh
# count: at -c 1000 that is 6.6 GB on study_p4_via_in2_c0p05 (412,460 meshes), past the address-space limit with the
# rest (AS_LIMIT_KB); the cap changes nothing else.
CONFORMING_OPTS = ("-c", "300")
BYTES_PER_FILAMENT = 13e3  # README: the BGA decks' 6.3 GB at about 482,000 filaments (the window decks' estimate)
BYTES_SLACK = 1.25  # an estimate's margin over the per-filament rate measured on the deck's coarser levels
AS_LIMIT_KB = 11_500_000  # every FastHenry run's address space (ulimit -v)


def _tag(v: float) -> str:
    return f"{v:g}".replace(".", "p")


# ---- the local gate's conforming references (ruling R4.17, plate-field-solve Task 2b) -----------------------------
# Task 7 scores the corrected 2D against FastHenry on make_cases' LOCAL_BODY decks and its held-out decks; the family
# drawing reads 4 to 36 % low where a pad lies on its plate (studies 1 and 2), so each path deck of those is redrawn
# here as a conforming case <base>_c, drawn as the study cases are: the study frame (the board's lower-left corner at
# 0), every copper edge on the case's own coarsest lattice (GATE_LEVELS[name][0]), every via and short centre at one
# of its vertices, the board cropped for memory (the same crop at every level). Each keeps its base's defining
# parameters: the pitch between C1's pads and the stack (the cavity gap) exactly, its GND pad's clearance and its
# relief's gap within half a coarse cell (local_p2_gap0p1's 0.1 mm cavity on a 0.1 mm lattice, no coarser than its
# gap), the via in the pad, the relief's four spokes at the deck's width on the pad's axes, the body strip
# (make_cases.body_lines on the pads' contact nodes). What the lattice needs rounded, and each crop, is in
# ROUNDED[<name>]. pair_5_c is pair_5 (ruling R11.1's via pair, s / r = 5; R4.3) on a 0.05 mm lattice.
# Held out (binding, task-2b-brief.md): nothing here or in its tests computes a 2D or field-solver value on a gate
# case; they are written, run, recorded and committed before Task 7 scores them once.

DEFS = {c["name"]: c for _, cs in mc.SECTIONS for c in cs}  # make_cases' case definitions, by name
GATE_MAX_BYTES = 11e9  # the brief's: three nested levels where the finest's planning estimate fits this, else two


def _r(v: float) -> float:
    """v rounded off its floating-point noise (every coordinate here is a multiple of a lattice pitch)."""
    return round(v + 0.0, 9) + 0.0


def _pt(xy) -> str:
    return f"({_r(xy[0]):g}, {_r(xy[1]):g})"


def _held(base: dict) -> bool:
    return base.get("what", "").endswith("(held out)")


def _gate_what(base: dict, p: float, board: tuple[float, float], body_w: float | None, extra: str = "") -> str:
    body = f", {mc.BODY_WHAT.format(w=body_w)}" if body_w is not None else ""
    return (f"the local gate's conforming redrawing of {base['name']} (ruling R4.17){extra}: its copper on a "
            f"{board[0]:g} x {board[1]:g} mm board, every edge on a {p:g} mm lattice{body} "
            f"(tools/fasthenry/solver_study.py; rounded: ROUNDED){' (held out)' if _held(base) else ''}")


def _base_pads(base: dict) -> tuple[list, list]:
    pads = {q[1]: q for q in base["pads"] if q[0] == "C1"}
    return pads["1"], pads["2"]


def _gate_plate_pad(base_name: str, p: float, board: tuple[float, float], vdd: tuple[float, float],
                    pad: tuple[float, float], clearance: float, gnd_vias: tuple, short: tuple[float, float],
                    relief: tuple[float, float, float] | None = None, vdd_vias: tuple = (),
                    in1_clearance: float = 0.0) -> tuple[dict, list[str]]:
    """(the gate case of the plate-pad deck base_name, its rounded values). The base's plates over the whole board;
    C1's VDD pad at vdd and its GND pad at the base's offset from it (the pitch exact), both pad x pad mm; the GND
    pad in a clearance of the F.Cu plate `clearance` wide, its GND vias at gnd_vias; the far short at `short`.
    relief (gap, a, b): the VDD pad in a hole of its plate `gap` wide, joined by four spokes of the base's width on the
    pad's axes, each from a to b mm from the pad's centre (round ends inside the pad and the plate). vdd_vias: the
    base's VDD vias F.Cu to In2 there, each in an in1_clearance square of In1."""
    base = DEFS[base_name]
    bv, bg = _base_pads(base)
    shift = (vdd[0] - bv[4], vdd[1] - bv[5])
    gnd = (_r(vdd[0] + bg[4] - bv[4]), _r(vdd[1] + bg[5] - bv[5]))

    def deck(xy) -> tuple[float, float]:  # a point in the deck frame
        return _r(xy[0] - shift[0]), _r(xy[1] - shift[1])

    w, h = board
    zones = [[net, layer, 0.0, 0.0, w, h] for net, layer, *_ in base["zones"]]
    holes = [["F.Cu", _r(gnd[0] - pad[0] / 2 - clearance), _r(gnd[1] - pad[1] / 2 - clearance),
              _r(gnd[0] + pad[0] / 2 + clearance), _r(gnd[1] + pad[1] / 2 + clearance)]]
    (_, _, _, gdrill, gpad, gla, glb), *_ = [v for v in base["vias"] if v[0] == "GND"]
    vias = [["GND", _r(x), _r(y), gdrill, gpad, gla, glb] for x, y in gnd_vias]
    (_, _, sdrill, sla, slb), = base["shorts"]
    tracks = []
    rounded = [f"the deck frame shifted by ({shift[0]:+g}, {shift[1]:+g}) mm",
               (f"board {w:g} x {h:g} mm (deck frame x {-shift[0]:g} to {_r(w - shift[0]):g}, y {-shift[1]:g} to "
                f"{_r(h - shift[1]):g}) against the deck's 20 x 10 mm; the far short {_r(short[0] - gnd[0]):g} mm "
                f"beyond the GND pad's centre against the deck's {_r(base['shorts'][0][0] - bg[4]):g} mm")]
    if (pad[0], pad[1]) != (bv[6], bv[7]) or (pad[0], pad[1]) != (bg[6], bg[7]):
        rounded.append(f"C1's pads {pad[0]:g} x {pad[1]:g} mm against the deck's {bv[6]:g} x {bv[7]:g} mm (the pitch "
                       f"between their centres the deck's, {_r(math.hypot(bg[4] - bv[4], bg[5] - bv[5])):g} mm)")
    bclr = next(hl for hl in base["holes"] if hl[0] == "F.Cu" and hl[1] < bg[4] < hl[3] and hl[2] < bg[5] < hl[4])
    bcl = _r((bclr[3] - bclr[1] - bg[6]) / 2)
    if clearance != bcl:
        rounded.append(f"the GND pad's F.Cu clearance {clearance:g} mm against the deck's {bcl:g} mm")
    base_gv = [(v[1], v[2]) for v in base["vias"] if v[0] == "GND"]
    if [deck(xy) for xy in gnd_vias] != [(_r(x), _r(y)) for x, y in base_gv]:
        rounded.append(f"the GND vias at {', '.join(_pt(deck(xy)) for xy in gnd_vias)} in the deck frame against the "
                       f"deck's {', '.join(_pt(xy) for xy in base_gv)}")
    if deck(short) != (_r(base["shorts"][0][0]), _r(base["shorts"][0][1])):
        rounded.append(f"the far short at {_pt(deck(short))} in the deck frame against the deck's "
                       f"{_pt(base['shorts'][0][:2])}")
    if relief is not None:
        gap, a, b = relief
        holes.insert(0, ["F.Cu", _r(vdd[0] - pad[0] / 2 - gap), _r(vdd[1] - pad[1] / 2 - gap),
                         _r(vdd[0] + pad[0] / 2 + gap), _r(vdd[1] + pad[1] / 2 + gap)])
        spokes = [t for t in base["tracks"] if t[:2] == ["VDD", "F.Cu"]]
        sw = spokes[0][6]
        tracks = [["VDD", "F.Cu", _r(vdd[0] + sx * a), _r(vdd[1] + sy * a), _r(vdd[0] + sx * b),
                   _r(vdd[1] + sy * b), sw] for sx, sy in ((0, 1), (0, -1), (-1, 0), (1, 0))]
        brel = next(hl for hl in base["holes"] if hl[0] == "F.Cu" and hl[1] < bv[4] < hl[3] and hl[2] < bv[5] < hl[4])
        bgap = _r((brel[3] - brel[1] - bv[6]) / 2)
        reach = sorted({_r(abs(x - bv[4]) + abs(y - bv[5])) for t in spokes for x, y in (t[2:4], t[4:6])})
        rounded.append(f"C1's VDD pad in a {_r(pad[0] + 2 * gap):g} x {_r(pad[1] + 2 * gap):g} mm hole of the F.Cu plate "
                       f"(a {gap:g} mm ring) against the deck's {_r(brel[3] - brel[1]):g} x {_r(brel[4] - brel[2]):g} "
                       f"mm ({bgap:g} mm), cut by four spokes {sw:g} mm wide (the deck's) on the pad's axes, each from "
                       f"{a:g} to {b:g} mm from the pad's centre (round ends inside the pad and the plate) against the "
                       f"deck's spoke ends at {', '.join(f'{v:g}' for v in reach)} mm from it")
    if vdd_vias:
        (_, _, _, vdrill, vpad, vla, vlb), *_ = [v for v in base["vias"] if v[0] == "VDD"]
        vias += [["VDD", _r(x), _r(y), vdrill, vpad, vla, vlb] for x, y in vdd_vias]
        holes += [_square("In1.Cu", xy, in1_clearance) for xy in vdd_vias]
        base_vv = [(v[1], v[2]) for v in base["vias"] if v[0] == "VDD"]
        bside = _r(next(hl[3] - hl[1] for hl in base["holes"] if hl[0] == "In1.Cu"))
        rounded.append(f"the VDD vias at {', '.join(_pt(deck(xy)) for xy in vdd_vias)} in the deck frame against the "
                       f"deck's {', '.join(_pt(xy) for xy in base_vv)}, in {in1_clearance:g} mm square In1 clearances "
                       f"against the deck's {bside:g} mm")
    pads = mc._decap("C1", (_r(vdd[0]), _r(vdd[1])), gnd, pad)
    copper = dict(zones=zones, holes=holes, tracks=tracks, pads=pads, vias=vias,
                  shorts=[[_r(short[0]), _r(short[1]), sdrill, sla, slb]], **mc.C1)
    if "body" in base:
        copper["body"] = base["body"]
    name = f"{base_name}_c"
    probe = {"name": name, **copper}
    body_w = mc.body_width(probe) if "body" in base else None
    if body_w is not None and body_w != mc.body_width(base):
        rounded.append(f"the body strip {body_w:g} mm wide (C1's pads) against the deck's {mc.body_width(base):g} mm")
    c = mc._path(name, _gate_what(base, p, board, body_w), gap=base["stack"]["gaps_mm"][0], **copper)
    if c["stack"] != base["stack"]:
        raise ValueError(f"{name}: the stack is not {base_name}'s")
    return c, rounded


def _cell_rects(cells: set[tuple[int, int]], p: float) -> list[list[float]]:
    """Cells (i, j) of pitch p merged into rectangles [x0, y0, x1, y1]: each row's runs, equal runs of consecutive rows
    joined."""
    runs = []
    for j in sorted({j for _, j in cells}):
        row = sorted(i for i, jj in cells if jj == j)
        start = prev = row[0]
        for i in [*row[1:], None]:
            if i is None or i != prev + 1:
                runs.append((start, prev, j))
                start = i
            prev = i if i is not None else prev
    open_, done = {}, []
    for a, b, j in runs:
        if (a, b) in open_ and open_[(a, b)][1] == j - 1:
            open_[(a, b)] = (open_[(a, b)][0], j)
            continue
        if (a, b) in open_:
            done.append((a, b, *open_[(a, b)]))
        open_[(a, b)] = (j, j)
    done += [(a, b, *v) for (a, b), v in open_.items()]
    return [[_r(a * p), _r(j0 * p), _r((b + 1) * p), _r((j1 + 1) * p)] for a, b, j0, j1 in sorted(done, key=lambda r:
                                                                                                    (r[2], r[0]))]


PAIR_MM = 0.05  # pair_5_c's coarsest lattice (pair_5's mesh)
PAIR_BOARD_MM = (2.55, 2.5)  # the crop of pair_5's 10 x 10 mm plates
PAIR_PORT = (0.9, 1.25)  # the port via's centre, a vertex; the return via s on along x, the board symmetric about both


def _gate_pair() -> tuple[dict, list[str]]:
    """pair_5_c: pair_5's plates (F.Cu the near plate, GND, with the antipad; In1 the far plate, VDD; 35 um copper,
    the 0.1 mm cavity), its port via VDD F.Cu to In1 (drill 0.25 mm, its pad the barrel's outer diameter) under C1's
    VDD pad (a square over the via's pad: the port's plus terminal at the near plate's level, as the via's top in
    pair_5), its return via a short of the same barrel s on. The antipad: the coarse cells whose centres lie within
    pair_5's radius of the port via (holes of the F.Cu plate); the ring contact: the cells within one coarse cell
    beyond (pair_5's ring, one mesh pitch), C1's GND pads, tied as the port's minus terminal."""
    base = mc.full(DEFS["pair_5"])
    g = mc.pair_geometry(base)
    p, (w, h), (px, py) = PAIR_MM, PAIR_BOARD_MM, PAIR_PORT
    r_a, r, s = g["antipad_r_mm"], g["r_mm"], g["s_mm"]
    rx = _r(px + s)
    cells = [(i, j) for i in range(round(w / p)) for j in range(round(h / p))]
    dist = {(i, j): math.hypot((i + 0.5) * p - px, (j + 0.5) * p - py) for i, j in cells}
    anti = {ij for ij, d in dist.items() if d <= r_a}
    ring = {ij for ij, d in dist.items() if r_a < d <= r_a + p}
    holes = [["F.Cu", *rect] for rect in _cell_rects(anti, p)]
    ring_rects = _cell_rects(ring, p)
    pads = [["C1", "1", "VDD", "F.Cu", px, py, _r(2 * r), _r(2 * r)]]
    pads += [["C1", str(k + 2), "GND", "F.Cu", _r((x0 + x1) / 2), _r((y0 + y1) / 2), _r(x1 - x0), _r(y1 - y0)]
             for k, (x0, y0, x1, y1) in enumerate(ring_rects)]
    drill = base["via_drill_mm"]
    copper = {"zones": [["GND", "F.Cu", 0.0, 0.0, w, h], ["VDD", "In1.Cu", 0.0, 0.0, w, h]], "holes": holes,
              "pads": pads, "vias": [["VDD", px, py, drill, _r(2 * r), "F.Cu", "In1.Cu"]],
              "shorts": [[rx, py, drill, "F.Cu", "In1.Cu"]], **mc.C1}
    what = _gate_what(base, p, (w, h), None, extra=f" (ruling R11.1's via pair, s / r = {base['s_over_r']:g}, R4.3)")
    c = mc._path("pair_5_c", what, gap=base["cavity_mm"], **copper)
    rounded = [(f"pair_5's 10 x 10 mm plates cropped to {w:g} x {h:g} mm, the port via at {_pt(PAIR_PORT)} and the "
                f"return via at {_pt((rx, py))} ({s:g} mm apart, as pair_5's), each {px:g} mm from its end of the "
                f"board and {py:g} mm from its sides"),
               (f"the antipad (pair_5's radius {r_a:g} mm about the port via) the {len(anti)} cells of {p:g} mm whose "
                f"centres lie within it, drawn as {len(holes)} rectangular holes of the F.Cu plate (a staircase "
                f"against pair_5's circle)"),
               (f"the ring contact (pair_5's: the near plate's mesh nodes within one mesh pitch, {p:g} mm, outside the "
                f"antipad) the {len(ring)} cells whose centres lie between {r_a:g} and {_r(r_a + p):g} mm of the port "
                f"via, drawn as {len(ring_rects)} rectangular GND pads of C1 (C1:2 to C1:{len(ring_rects) + 1}), tied "
                "together as the port's minus terminal, the same cells at every level"),
               (f"the port's plus terminal C1's VDD pad, {_r(2 * r):g} x {_r(2 * r):g} mm on F.Cu over the port via "
                f"(its pad {_r(2 * r):g} mm, the barrel's outer diameter), against pair_5's via top (its strips joined "
                "at the near plate's top surface)"),
               f"the return via a short of the same barrel (drill {drill:g} mm) F.Cu to In1, as pair_5's"]
    return c, rounded


# each gate case: its base deck (make_cases) and its builder's arguments; 0.2 mm cases as the study cases
_P_SERIES = {"p": 0.2, "pad": (1.0, 1.0), "clearance": 0.2}
_P2_FRAME = {"board": (12.0, 5.0), "vdd": (2.5, 2.5), "gnd_vias": ((4.4, 2.2), (4.4, 2.8)), "short": (10.6, 2.6)}
_P2_GAP0P1 = {"p": 0.1, "pad": (1.0, 1.0), "clearance": 0.1, "board": (12.0, 5.0), "vdd": (2.5, 2.5),
              "gnd_vias": ((4.5, 2.2), (4.5, 2.8)), "short": (10.5, 2.5)}
_P6_FRAME = {"board": (16.0, 5.0), "vdd": (2.5, 2.5), "gnd_vias": ((8.4, 2.2), (8.4, 2.8)), "short": (14.6, 2.6)}
_GATE_PLATE_PAD = {
    "path_plate_pad_p4_via_in2_body": {"board": BOARD_MM, "vdd": VDD_PAD, "gnd_vias": GND_VIAS, "short": SHORT,
                                       "vdd_vias": VDD_VIAS, "in1_clearance": IN1_CLEARANCE_MM, **_P_SERIES},
    "path_plate_pad_p112_body": {"p": 0.14, "pad": (0.98, 0.98), "clearance": 0.14, "board": (11.06, 4.9),
                                 "vdd": (2.45, 2.45), "gnd_vias": ((3.5, 2.24), (3.5, 2.66)), "short": (9.66, 2.52)},
    "path_plate_pad_p2_body": {**_P2_FRAME, **_P_SERIES},
    "path_plate_pad_p3_body": {"board": (13.0, 5.0), "vdd": (2.5, 2.5), "gnd_vias": ((5.4, 2.2), (5.4, 2.8)),
                               "short": (11.6, 2.6), **_P_SERIES},
    "path_plate_pad_p4_body": {"board": BOARD_MM, "vdd": VDD_PAD, "gnd_vias": GND_VIAS, "short": SHORT, **_P_SERIES},
    "path_mixed_rail_spokes_body": {"p": 0.1, "pad": (1.1, 1.1), "clearance": 0.1, "board": (12.0, 4.9),
                                    "vdd": (2.45, 2.45), "gnd_vias": ((4.4, 2.2), (4.4, 2.7)), "short": (10.5, 2.5),
                                    "relief": (0.1, 0.45, 0.75)},
    "local_p2_gap0p1": _P2_GAP0P1,
    "local_p2_gap0p1_body": _P2_GAP0P1,
    "local_p2_gap0p4": {**_P2_FRAME, **_P_SERIES},
    "local_p2_gap0p4_body": {**_P2_FRAME, **_P_SERIES},
    "local_p6": {**_P6_FRAME, **_P_SERIES},
    "local_p6_body": {**_P6_FRAME, **_P_SERIES},
    "local_0402_relief_body": {"p": 0.1, "pad": (0.6, 0.6), "clearance": 0.1, "board": (10.4, 5.0), "vdd": (2.0, 2.5),
                               "gnd_vias": ((3.0, 2.5),), "short": (9.0, 2.5), "relief": (0.1, 0.2, 0.5)},
}
_built = {f"{b}_c": _gate_plate_pad(b, **kw) for b, kw in _GATE_PLATE_PAD.items()} | {"pair_5_c": _gate_pair()}
GATE_CASES = {name: c for name, (c, _) in _built.items()}
GATE_BASE = {name: name[:-2] for name in GATE_CASES}  # each gate case's base deck (make_cases)
ROUNDED.update({name: "; ".join(rounded) for name, (_, rounded) in _built.items()})
# each case's levels, coarsest first, each cell halved: three where the finest fits GATE_MAX_BYTES (planning_bytes),
# else two (FastHenry's order then assumed 1: gate_extrapolation); the 0.1 mm cases' third level (0.025 mm) would not
_TWO_LEVELS = ("path_mixed_rail_spokes_body", "local_p2_gap0p1", "local_p2_gap0p1_body", "local_0402_relief_body")
_COARSEST = {b: kw["p"] for b, kw in _GATE_PLATE_PAD.items()} | {"pair_5": PAIR_MM}
GATE_LEVELS = {name: tuple(_r(_COARSEST[b] / 2 ** k) for k in range(2 if b in _TWO_LEVELS else 3))
               for name, b in GATE_BASE.items()}
# the study case each gate case's copper is like (its per-filament rate plans the gate case's memory)
GATE_LIKE = {name: ("study_p4_via_in2" if "via_in2" in name else
                    "study_spokes" if "spokes" in name or "relief" in name else "study_p4") for name in GATE_CASES}
CASES = {**STUDY_CASES, **GATE_CASES}
LEVELS_MM = {**{name: CONFORMING_MM for name in STUDY_CASES}, **GATE_LEVELS}  # each case's conforming levels


def coarse_mm(name: str) -> float:
    """Case `name`'s coarsest lattice: every copper edge on it, every via and short centre at one of its vertices."""
    return LEVELS_MM[name][0]


def conforming_deck(name: str, p: float) -> str:
    """The conforming deck of case `name` at pitch p: <case>_c<p> (a gate case's name already ends in _c)."""
    return f"{name}{_tag(p)}" if name in GATE_CASES else f"{name}_c{_tag(p)}"


def _decks() -> dict[str, dict]:
    out = {}
    for name in STUDY_CASES:
        for p in CONFORMING_MM:
            out[f"{name}_c{_tag(p)}"] = {"case": name, "style": "conforming", "level_mm": p}
        for s in DECK_SCALES:
            out[f"{name}_deck{_tag(s)}"] = {"case": name, "style": "deck", "fh_scale": s}
    for name in GATE_CASES:
        for p in GATE_LEVELS[name]:
            out[conforming_deck(name, p)] = {"case": name, "style": "conforming", "level_mm": p}
    return out


DECKS = _decks()


# ---- the conforming decks -------------------------------------------------------------------------------------------

def conforming(c: dict, p: float) -> tuple[list[str], dict, dict]:
    """(the deck's lines, its counts, its drawing) of case c on the lattice of pitch p (module docstring). The drawing,
    in lattice indices (i, j) of the cell centres ((i + 1/2) p, (j + 1/2) p): "cells" {"layer net": kept nodes},
    "pads" {"ref:num layer": the contact's nodes}, "strips" [[barrel, strip, top layer, (i, j), bottom layer, (i, j)]]
    with the barrels in the case's order (vias, then shorts): what validation/test_solver_study.py compares with the
    field solver's grid."""
    from shapely.geometry import Point, box

    copper = mc.path_copper(c)
    z_of = mc.path_z_mm(c)
    t = c["stack"]["t_mm"]
    keys = sorted(copper, key=lambda k: (mc.LAYERS.index(k[0]), k[1]))
    rasters = {k: mc._Raster(f"c{n}", copper[k], z_of[k[0]], p, t) for n, k in enumerate(keys)}
    reach = mc.TIE_REACH_P * p
    body, strips, barrels = [], [], 0
    spans = [(f"v{n}", net, x, y, drill, la, lb) for n, (net, x, y, drill, _, la, lb) in enumerate(c["vias"])]
    for n, (x, y, drill, la, lb) in enumerate(c["shorts"]):
        on = []
        for layer in (la, lb):
            hit = [net for (ly, net), g in copper.items() if ly == layer and g.covers(Point(x, y))]
            if len(hit) != 1:
                raise ValueError(f"{c['name']}: short {n} at ({x:g}, {y:g}) meets {len(hit)} plates on {layer}")
            on.append(hit[0])
        spans.append((f"s{n}", tuple(on), x, y, drill, la, lb))
    for b, (vid, net, x, y, drill, la, lb) in enumerate(spans):
        if isinstance(net, tuple):  # a short: its two plates
            ends = [(la, net[0]), (lb, net[1])]
        else:  # a via: tied where its net's copper meets the barrel (as the field solver and the window decks)
            disc = Point(x, y).buffer(drill / 2 + mc.PLATING_MM, quad_segs=16)
            span = mc.LAYERS[mc.LAYERS.index(la):mc.LAYERS.index(lb) + 1]
            ends = [(ly, net) for ly in span if (ly, net) in copper and copper[(ly, net)].intersects(disc)]
        body.append(f"* barrel {vid} at ({x:g}, {y:g}): {', '.join(f'{ly} {n}' for ly, n in ends)}")
        for s, (upper, lower) in enumerate(pairwise(ends)):
            ra, rb = rasters[upper], rasters[lower]
            lines, tops, _ = mc._barrel(f"{vid}_{s}", (x, y), drill / 2 + mc.PLATING_MM / 2, mc.PLATING_MM, ra.z, rb.z,
                                        "", join=False)
            body.extend(lines)
            for k, (end, xs, ys) in enumerate(tops):
                na = ra.tie(xs, ys, reach, f"{c['name']}: {vid} strip {k} on {upper[0]}")
                nb = rb.tie(xs, ys, reach, f"{c['name']}: {vid} strip {k} on {lower[0]}")
                body += [f".equiv {na} N{vid}_{s}t{k}", f".equiv {nb} {end}"]
                strips.append([b, k, upper, na, lower, nb])
            barrels += 1
    ties, pad_node, pads = ["* the pads: each one node"], {}, {}
    for ref, num, net, layer, cx, cy, sx, sy in c["pads"]:
        names = rasters[(layer, net)].nodes_in(box(cx - sx / 2, cy - sy / 2, cx + sx / 2, cy + sy / 2))
        if not names:
            raise ValueError(f"{c['name']}: pad {ref}:{num} holds no lattice node")
        pad_node[(ref, num)] = f"Npad{len(pad_node)}"
        ties += mc._equiv([pad_node[(ref, num)], *names])
        pads[(f"{ref}:{num} {layer}", (layer, net))] = names
    (port, plus, minus), = c["ports"]
    # a terminal on a part with more pads of its net (pair_5_c's ring): every such pad tied to it, one node
    for end, which in ((plus, "plus"), (minus, "minus")):
        ref, num = end[1:]
        net = next(q[2] for q in c["pads"] if (q[0], q[1]) == (ref, num))
        more = [pad_node[(q[0], q[1])] for q in c["pads"] if q[0] == ref and q[2] == net and q[1] != num]
        if more:
            ties += [f"* the port's {which} terminal: {ref}'s {net} pads", *mc._equiv([pad_node[(ref, num)], *more])]
    if c["name"] in GATE_CASES:
        head = (f"* local gate reference (ruling R4.17), conforming deck: {c['name']} on a {p:g} mm lattice "
                "(tools/fasthenry/solver_study.py)")
    else:
        head = (f"* solver study {STUDY_OF[c['name']]}, conforming deck: {c['name']} on a {p:g} mm lattice "
                "(tools/fasthenry/solver_study.py)")
    lines = [head, f"* {c['what']}", ".units mm", f".default sigma={mc.SIGMA_PER_MM:g}", ""]
    for r in rasters.values():
        lines += r.lines()
    lines += body + [""] + ties + [""]
    if "body" in c:  # the family decks' body strip (make_cases.body_lines) in place of the port's .external line
        lines += mc.body_lines(c, pad_node)
    else:
        lines.append(f".external {pad_node[tuple(plus[1:])]} {pad_node[tuple(minus[1:])]} {port}")
    lines += [f".freq fmin={mc.FREQ_HZ:g} fmax={mc.FREQ_HZ:g} ndec=1", ".end", ""]
    if bad := [k for k, line in enumerate(lines) if len(line) >= mc.FH_LINE - 1]:
        raise ValueError(f"{c['name']}: deck line {bad[0] + 1} is too long")
    if mc.open_ports("\n".join(lines)):
        raise ValueError(f"{c['name']}: the port's terminals are not joined (an open circuit)")
    per = {k: r.counts() for k, r in rasters.items()}
    segs = sum(s for _, s in per.values())
    counts = {"nodes": sum(n for n, _ in per.values()), "segments": segs + mc.NSTRIP * barrels,
              "filaments": 3 * segs + mc.NSTRIP * barrels, "planes": sum(len(r.groups) for r in rasters.values())}
    if "body" in c:  # its 2 segments, each nhinc 3 x nwinc BODY_NWINC filaments, and 4 nodes
        counts = {**counts, "nodes": counts["nodes"] + 4, "segments": counts["segments"] + 2,
                  "filaments": counts["filaments"] + 2 * 3 * mc.BODY_NWINC}
    ij = {k: {n: list(v) for v, n in r.names.items()} for k, r in rasters.items()}
    drawing = {"cells": {f"{k[0]} {k[1]}": sorted(map(list, r.ij.tolist())) for k, r in rasters.items()},
               "pads": {key: sorted(ij[k][n] for n in names) for (key, k), names in pads.items()},
               "strips": [[b, k, ua[0], ij[ua][na], lb_[0], ij[lb_][nb]] for b, k, ua, na, lb_, nb in strips]}
    return lines, counts, drawing


def deck_text(name: str) -> str:
    d = DECKS[name]
    c = CASES[d["case"]]
    if d["style"] == "conforming":
        return "\n".join(conforming(c, d["level_mm"])[0])
    text = mc.inp_path(c, d["fh_scale"])
    head = (f"* solver study {STUDY_OF[c['name']]}, deck style: {c['name']} at fh_scale {d['fh_scale']:g} "
            "(tools/fasthenry/solver_study.py)")
    return head + "\n" + text


def write() -> dict[str, str]:
    """The decks written (and the JSON's geometry made current, where the JSON is there)."""
    STUDY_DIR.mkdir(exist_ok=True)
    texts = {name: deck_text(name) for name in DECKS}
    for name, text in texts.items():
        (STUDY_DIR / f"{name}.inp").write_text(text)
    if JSON_PATH.is_file():
        record(None)
    return texts


def fh_opts(name: str) -> tuple[str, ...]:
    return CONFORMING_OPTS if DECKS[name]["style"] == "conforming" else mc.PATH_FH_OPTS


# ---- the JSON ----------------------------------------------------------------------------------------------------------

def _update(change) -> None:
    """change(doc) applied to JSON_PATH under an exclusive lock (the FastHenry and field runs write the same file),
    the geometry kept current."""
    try:
        import fcntl  # Unix only: imported here so that Windows can import this file
    except ImportError as e:
        raise RuntimeError("FastHenry recording runs on Linux or macOS only") from e
    OUT.mkdir(parents=True, exist_ok=True)
    lock = OUT / "solver_study.lock"  # out/ is not committed
    with open(lock, "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        doc = json.loads(JSON_PATH.read_text()) if JSON_PATH.is_file() else {}
        doc.update({"schema": 1, "note": ("solver studies 1 and 2 (plate-field-solve, rulings R4.8 and R4.13) and the "
                                          "local gate's conforming references (ruling R4.17, FastHenry only): "
                                          "tools/fasthenry/solver_study.py and validation/solver_study.py write it; "
                                          "L in pH, peak resident memory in MB, wall seconds"),
                    "geometry": {"cases": CASES, "coarse_mm": COARSE_MM, "rounded": ROUNDED,
                                 "levels_mm": {name: list(v) for name, v in LEVELS_MM.items()}}})
        for part in ("fasthenry", "fasthenry_checks", "field", "stopped"):
            doc.setdefault(part, {})
        change(doc)
        tmp = JSON_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=1) + "\n")
        os.replace(tmp, JSON_PATH)


def _set(doc: dict, section: str, key: str, entry: dict) -> None:
    doc.setdefault(section, {})[key] = entry
    doc[section] = dict(sorted(doc[section].items()))


def record(section: str | None, key: str = "", entry: dict | None = None) -> None:
    """Set JSON_PATH[section][key] = entry under the lock (_update), the geometry kept current (section None: the
    geometry alone, as write() keeps it)."""
    _update(lambda doc: None if section is None else _set(doc, section, key, entry))


# A run started with defer (--run DECK --defer: the chain's) writes its entry to a result file of its own, never the
# JSON; one recorder (record_results, --record) merges them, so that two FastHenry runs never write one JSON at once.

def _results_dir() -> Path:
    return OUT / "results"


def write_result(section: str, key: str, entry: dict) -> Path:
    """The entry JSON_PATH[section][key] would get, written to OUT/results/<section>.<key>.json (atomically)."""
    d = _results_dir()
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{section}.{key.replace(' ', '_').replace('[', '').replace(']', '')}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"section": section, "key": key, "entry": entry}, indent=1) + "\n")
    os.replace(tmp, path)
    return path


def _results() -> list[tuple[Path, dict]]:
    d = _results_dir()
    return [(f, json.loads(f.read_text())) for f in sorted(d.glob("*.json"))] if d.is_dir() else []


def recorded(pending: bool = False) -> dict:
    """The JSON (pending: with the result files not merged yet laid over it)."""
    doc = json.loads(JSON_PATH.read_text()) if JSON_PATH.is_file() else {"fasthenry": {}, "field": {}}
    if pending:
        for _, r in _results():
            doc.setdefault(r["section"], {})[r["key"]] = r["entry"]
    return doc


def record_results() -> int:
    """Merge every result file into JSON_PATH (each entry at its key, the geometry current), then move the files to
    OUT/results/merged/; the number merged."""
    got = _results()
    _update(lambda doc: [_set(doc, r["section"], r["key"], r["entry"]) for _, r in got])
    done = _results_dir() / "merged"
    done.mkdir(parents=True, exist_ok=True)
    for f, _ in got:
        os.replace(f, done / f.name)
    return len(got)


# ---- running FastHenry ------------------------------------------------------------------------------------------------

def _counts(text: str) -> dict:
    out = {}
    for key, pat in (("filaments", r"Number of filaments:\s+(\d+)"), ("segments", r"Number of segments:\s+(\d+)"),
                     ("nodes", r"Number of nodes:\s+(\d+)"), ("meshes", r"Number of meshes:\s+(\d+)"),
                     ("fh_memory_kb", r"Total Memory allocated: (\d+) kilobytes")):
        if m := re.search(pat, text):
            out[key] = int(m.group(1))
    if m := re.search(r"Calling gmres\.\.\.\n([\d ]+)", text):  # GMRES prints each iteration's number
        out["iterations"] = int(m.group(1).split()[-1])
    return out


def _rss_kb(pid: int) -> int:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except OSError:
        pass
    return 0


def _resource():
    """The resource module (Unix only: imported on use so that Windows can import this file)."""
    try:
        import resource
    except ImportError as e:
        raise RuntimeError("FastHenry recording runs on Linux or macOS only") from e
    return resource


def _limit() -> None:
    resource = _resource()
    resource.setrlimit(resource.RLIMIT_AS, (AS_LIMIT_KB * 1024, AS_LIMIT_KB * 1024))


def _deck_file(name: str) -> Path:
    """The committed deck of `name`, refused unless it is what this file writes."""
    path = STUDY_DIR / f"{name}.inp"
    if not path.is_file() or path.read_text() != deck_text(name):
        raise SystemExit(f"{name}: {path} is missing or not what solver_study.py writes; run it without arguments")
    return path


def _key(name: str, extra: tuple[str, ...] = ()) -> str:
    """A run's key: the deck's name, with its extra FastHenry options where it has any (a check run)."""
    return f"{name} [{' '.join(extra)}]" if extra else name


def _start(name: str, extra: tuple[str, ...] = ()) -> tuple[subprocess.Popen, Path, Path]:
    tag = _key(name, extra).replace(" ", "_").replace("[", "").replace("]", "")
    work = OUT / tag
    work.mkdir(parents=True, exist_ok=True)
    for f in work.iterdir():
        f.unlink()
    (work / "case.inp").write_text(_deck_file(name).read_text())
    log = OUT / f"{tag}.log"
    _resource()  # here, not only in _limit: Windows refuses preexec_fn with an error of its own
    with open(log, "w") as out:
        proc = subprocess.Popen([str(mc.BINARY), "case.inp", *fh_opts(name), *extra], cwd=work, stdout=out,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                preexec_fn=_limit)  # noqa: PLW1509 (this process starts no threads)
    return proc, work, log


def _reap(proc: subprocess.Popen, budget_kb: float | None) -> tuple[int, int, bool]:
    """Wait for proc (polling; killed where its resident memory passes budget_kb): (exit status, its own peak
    resident KB from wait4, whether it was killed at the budget)."""
    over = False
    while True:
        pid, status, ru = os.wait4(proc.pid, os.WNOHANG)
        if pid:
            proc.returncode = os.waitstatus_to_exitcode(status)
            return proc.returncode, ru.ru_maxrss, over
        if budget_kb is not None and not over and _rss_kb(proc.pid) > budget_kb:
            over = True
            proc.kill()
        time.sleep(1.0)


def probe(name: str) -> dict:
    """FastHenry's counts of one deck: run until it prints its filament count, then stop it."""
    proc, _, log = _start(name)
    got = {}
    try:
        while proc.returncode is None:
            pid, status, _ = os.wait4(proc.pid, os.WNOHANG)
            if pid:
                proc.returncode = os.waitstatus_to_exitcode(status)
                break
            # FastHenry prints the count after its multipole refinement, before the multipole set-up allocates
            if m := re.search(r"filaments after multipole refine: (\d+)", log.read_text(errors="replace")):
                got = {"filaments": int(m.group(1)), "rss_mb_at_count": _rss_kb(proc.pid) // 1024}
                break
            time.sleep(0.5)
    finally:
        if proc.returncode is None:
            proc.kill()
            os.wait4(proc.pid, 0)
            proc.returncode = -9
    if not got.get("filaments"):
        raise RuntimeError(f"{name}: FastHenry ended before printing its counts ({log})")
    return got


def estimate_bytes(name: str, filaments: int) -> float:
    """A run's peak memory: its filaments at the largest per-filament rate measured on its case's coarser levels of
    the same style (BYTES_SLACK over it), at least BYTES_PER_FILAMENT, and at least BYTES_SLACK over the peak of a run of
    the same deck stopped at its budget (FastHenry's GMRES keeps every iteration's vector, so a deck that converges
    slowly passes the per-filament rate)."""
    d = DECKS[name]
    doc = recorded(pending=True)
    rate = BYTES_PER_FILAMENT
    for other, e in doc.get("fasthenry", {}).items():
        od = DECKS.get(other)
        if od and od["case"] == d["case"] and od["style"] == d["style"] and e.get("filaments") and e.get("peak_mb"):
            rate = max(rate, BYTES_SLACK * e["peak_mb"] * 2 ** 20 / e["filaments"])
    # a run of this deck stopped at its budget needed more than that budget (its GMRES had not converged)
    floor = max((BYTES_SLACK * e["peak_mb"] * 2 ** 20 for key, e in doc.get("stopped", {}).items()
                 if key == name), default=0.0)
    if d["case"] in GATE_CASES:  # a gate case's planning estimate is its floor (planning_bytes)
        floor = max(floor, planning_bytes(d["case"], filaments))
    return max(rate * filaments, floor)


def planning_bytes(name: str, filaments: int) -> float:
    """A gate case's planned peak memory at `filaments`: BYTES_SLACK over the largest per-filament rate measured on
    the conforming levels of the study case its copper is like (GATE_LIKE), at least BYTES_PER_FILAMENT."""
    like = GATE_LIKE[name]
    rates = [e["peak_mb"] * 2 ** 20 / e["filaments"] for key, e in recorded().get("fasthenry", {}).items()
             if DECKS.get(key, {}).get("case") == like and DECKS[key]["style"] == "conforming"
             and e.get("filaments") and e.get("peak_mb")]
    return max(BYTES_PER_FILAMENT, BYTES_SLACK * max(rates, default=0.0)) * filaments


def _available_bytes() -> float:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) * 1024.0
    return 0.0


def run(name: str, budget_gb: float, extra: tuple[str, ...] = (), defer: bool = False) -> dict:
    """Solve deck `name` (one FastHenry run in OUT/<name>/), record it under "fasthenry" ("fasthenry_checks" with extra
    FastHenry options: a check of FastHenry's own settings); defer: write its result file instead (write_result), for
    the one recorder (record_results). Refused before it starts where its estimate (estimate_bytes: the conforming
    decks' filaments counted here, the deck style's by probe) passes budget_gb or the memory available; stopped where
    its resident memory passes budget_gb."""
    d = DECKS[name]
    put = write_result if defer else record
    if d["style"] == "conforming":
        filaments = conforming(CASES[d["case"]], d["level_mm"])[1]["filaments"]
    else:
        filaments = probe(name)["filaments"]
    est = estimate_bytes(name, filaments)
    avail = _available_bytes()
    print(f"{name}: {filaments} filaments, estimate {est / 1e9:.2f} GB; budget {budget_gb:g} GB, available "
          f"{avail / 1e9:.2f} GB", flush=True)
    if est > budget_gb * 1e9 or est > avail:
        raise SystemExit(f"{name}: not started: the estimate {est / 1e9:.2f} GB passes the budget or the memory free")
    t0 = time.time()
    proc, work, log = _start(name, extra)
    code, peak_kb, over = _reap(proc, budget_gb * 1e9 / 1024)
    seconds = time.time() - t0
    text = log.read_text(errors="replace")
    if over:  # kept, so that a re-run's estimate starts from it
        put("stopped", _key(name, extra), {**d, "opts": " ".join([*fh_opts(name), *extra]), **_counts(text),
                                          "estimate_mb": round(est / 2 ** 20), "budget_gb": budget_gb,
                                          "seconds": round(seconds, 1), "peak_mb": peak_kb // 1024,
                                          "finished": time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime())})
        raise SystemExit(f"{name}: stopped at the budget ({budget_gb:g} GB) after {seconds:.0f} s")
    if code != 0 or "Convergence not reached" in text or not (work / "Zc.mat").is_file():
        raise SystemExit(f"{name}: FastHenry failed (exit {code}) after {seconds:.0f} s; see {log}")
    zt = (work / "Zc.mat").read_text()
    head = re.search(r"Impedance matrix for frequency = ([-+0-9.eE]+) (\d+) x (\d+)\n", zt)
    num = r"([-+]?[0-9.]+(?:[eE][-+]?\d+)?)\s*([-+][0-9.]+(?:[eE][-+]?\d+)?)j"
    f = float(head.group(1))
    re_z, im_z = map(float, re.findall(num, zt[head.end():])[0])
    entry = {**d, "opts": " ".join([*fh_opts(name), *extra]), "estimate_mb": round(est / 2 ** 20), **_counts(text),
             "seconds": round(seconds, 1), "peak_mb": peak_kb // 1024, "f_hz": f, "z_ohm": [re_z, im_z],
             "l_ph": im_z / (2 * math.pi * f) * 1e12, "finished": time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime())}
    put("fasthenry_checks" if extra else "fasthenry", _key(name, extra), entry)
    print(f"{_key(name, extra)}: L {entry['l_ph']:.3f} pH, {seconds:.0f} s, peak {entry['peak_mb']} MB", flush=True)
    return entry


# ---- the extrapolation ------------------------------------------------------------------------------------------------

ORDER_RANGE = (0.3, 3.0)  # the brief's: an observed order outside it gives a bracket, not a value


def richardson(coarse: float, middle: float, fine: float, ratio: float = 2.0) -> dict:
    """Richardson's extrapolation of three levels, each step refining by `ratio`: the observed order p from the two
    differences, the value fine + (fine - middle) / (ratio^p - 1). Where p is undefined (the differences change
    sign or vanish) or outside ORDER_RANGE, "value" is None and "bracket" the extrapolations at the range's two
    orders (with the finest level in it)."""
    d1, d2 = middle - coarse, fine - middle
    p = math.log(d1 / d2) / math.log(ratio) if d1 * d2 > 0 and d1 != d2 else None
    at = lambda q: fine + d2 / (ratio ** q - 1)
    out = {"levels": [coarse, middle, fine], "order": p}
    if p is not None and ORDER_RANGE[0] <= p <= ORDER_RANGE[1]:
        out.update(value=at(p), bracket=None)
    else:
        lo, hi = sorted([at(ORDER_RANGE[0]), at(ORDER_RANGE[1]), fine])[::2]
        out.update(value=None, bracket=[lo, hi])
    return out


def gate_extrapolation(levels: list[float]) -> dict:
    """A gate case's FastHenry levels (coarsest first, each cell halved) extrapolated: three by richardson (the
    observed order); two by order 1 assumed, said so (the studies measured FastHenry's conforming order 0.87 to
    1.21): fine + (fine - coarse)."""
    levels = [float(v) for v in levels]
    if len(levels) == 3:
        return {**richardson(*levels), "order_assumed": False}
    coarse, fine = levels
    return {"levels": levels, "order": 1.0, "order_assumed": True, "value": 2 * fine - coarse, "bracket": None}


def gate(doc: dict | None = None) -> dict:
    """Each gate case's FastHenry levels and their extrapolation (gate_extrapolation; None while a level is missing):
    the local gate's references (no field-solver value: held out)."""
    fh = (recorded() if doc is None else doc).get("fasthenry", {})
    out = {}
    for name, levels in GATE_LEVELS.items():
        got = [fh.get(conforming_deck(name, p), {}).get("l_ph") for p in levels]
        out[name] = gate_extrapolation(got) if None not in got else {"levels": got, "value": None}
    return out


AGREE = 0.05  # the decision rule: the two solvers' extrapolated L within 5 % (of FastHenry's) on both cases


def verdict(doc: dict | None = None) -> dict:
    """Each case's extrapolations (richardson) of FastHenry's conforming levels and the field solver's, their
    difference against FastHenry's, whether the two agree (within AGREE; None while a level is missing), and the deck
    style's levels against both (informative); under "verdict" each study's (STUDIES): "agree" where every case of it
    agrees, "disagree" where any does not, None while a level is missing."""
    doc = recorded() if doc is None else doc
    fh, field = doc.get("fasthenry", {}), doc.get("field", {})
    out = {}
    for case in STUDY_CASES:
        c = [fh.get(f"{case}_c{_tag(p)}", {}).get("l_ph") for p in CONFORMING_MM]
        g = [field.get(f"{case}_g{_tag(v)}", {}).get("l_ph") for v in FIELD_MM]
        row = {"fasthenry": richardson(*c) if None not in c else None, "field": richardson(*g) if None not in g else None}
        if row["fasthenry"] and row["field"]:
            a, b = row["fasthenry"], row["field"]
            if a["value"] is not None and b["value"] is not None:
                row["difference"] = b["value"] / a["value"] - 1
                row["agree"] = abs(row["difference"]) <= AGREE
            else:  # a bracket: agree only where every pairing of the two ranges is within AGREE
                ra = a["bracket"] or [a["value"]] * 2
                rb = b["bracket"] or [b["value"]] * 2
                worst = max(abs(y / x - 1) for x in ra for y in rb)
                row["difference_bound"] = worst
                row["agree"] = worst <= AGREE
        # the deck style on the same geometry (not in the rule): each level against each extrapolation
        row["deck_style"] = {}
        for scale in DECK_SCALES:
            if (e := fh.get(f"{case}_deck{_tag(scale)}")) is not None:
                row["deck_style"][f"fh_scale {scale:g}"] = {
                    "l_ph": e["l_ph"], **{f"against_{k}": e["l_ph"] / row[k]["value"] - 1 for k in ("fasthenry", "field")
                                          if row[k] and row[k]["value"] is not None}}
        out[case] = row
    every = {n: [out[case].get("agree") for case in names] for n, names in STUDIES.items()}
    out["verdict"] = {f"study {n}": None if None in got else "agree" if all(got) else "disagree"
                      for n, got in every.items()}
    return out


def status() -> None:
    """The recorded runs, the extrapolations and the verdict, as markdown tables (README, study-1-report.md)."""
    doc = recorded()
    fh, field = doc.get("fasthenry", {}), doc.get("field", {})
    print("| Run | Level | Cells / filaments | Iterations | Seconds | Peak MB | L (pH) |")
    print("|---|---|---|---|---|---|---|")
    for name, d in DECKS.items():
        if name in fh:
            e = fh[name]
            level = f"{d['level_mm']:g} mm" if d["style"] == "conforming" else f"fh_scale {d['fh_scale']:g}"
            print(f"| FastHenry {d['style']}, {d['case']} | {level} | {e['filaments']:,} filaments | "
                  f"{e.get('iterations', '')} | {e['seconds']:.0f} | {e['peak_mb']:,} | {e['l_ph']:.2f} |")
    for key, e in sorted(field.items(), key=lambda kv: (kv[1]["case"], -kv[1]["g_mm"])):
        print(f"| field, {e['case']} | {e['g_mm']:g} mm | {e['cells']:,} cells ({e['filaments']:,} filaments) | "
              f"{e['iterations']} | {e['seconds']:.0f} | {e['peak_mb']:,} | {e['l_ph']:.2f} |")
    for key, e in doc.get("fasthenry_checks", {}).items():
        print(f"| check: FastHenry {key} | | {e['filaments']:,} filaments | {e.get('iterations', '')} | "
              f"{e['seconds']:.0f} | {e['peak_mb']:,} | {e['l_ph']:.3f} |")
    for key, e in doc.get("stopped", {}).items():
        print(f"| stopped at {e['budget_gb']:g} GB: FastHenry {key} | | {e.get('filaments', 0):,} filaments | "
              f"{e.get('iterations', '')} | {e['seconds']:.0f} | {e['peak_mb']:,} | none |")
    v = verdict(doc)
    print()
    print(json.dumps(v, indent=1))
    print()
    print("| Gate case | Levels (mm) | L per level (pH) | Order | L extrapolated (pH) |")
    print("|---|---|---|---|---|")
    for name, g in gate(doc).items():
        ls = ", ".join("-" if v is None else f"{v:.2f}" for v in g["levels"])
        order = "" if g["value"] is None else f"{g['order']:.2f}" + (" (assumed)" if g["order_assumed"] else "")
        value = "" if g["value"] is None else f"{g['value']:.2f}"
        print(f"| {name} | {', '.join(f'{p:g}' for p in GATE_LEVELS[name])} | {ls} | {order} | {value} |")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run", metavar="DECK", help="solve one deck and record it")
    ap.add_argument("--probe", metavar="DECK", help="print one deck's FastHenry counts")
    ap.add_argument("--budget-gb", type=float, help="--run: the most memory the run may take")
    ap.add_argument("--extra-opts", default="", help="--run: FastHenry options added (a check run, recorded apart)")
    ap.add_argument("--defer", action="store_true",
                    help="--run: write the run's result file (out/fasthenry/study/results/), not the JSON")
    ap.add_argument("--record", action="store_true", help="merge the deferred runs' result files into the JSON")
    ap.add_argument("--status", action="store_true", help="print the recorded runs and the extrapolations")
    a = ap.parse_args(argv)
    if a.status:
        status()
        return 0
    if a.record:
        print(f"{record_results()} result file(s) merged into {JSON_PATH}")
        return 0
    if a.probe:
        print(json.dumps(probe(a.probe)))
        return 0
    if a.run:
        if a.run not in DECKS:
            ap.error(f"unknown deck {a.run}: one of {', '.join(DECKS)}")
        if a.budget_gb is None:
            ap.error("--run needs --budget-gb")
        run(a.run, a.budget_gb, tuple(a.extra_opts.split()), defer=a.defer)
        return 0
    texts = write()
    for name, d in DECKS.items():
        if d["style"] == "conforming":
            n = conforming(CASES[d["case"]], d["level_mm"])[1]
            print(f"{name:28s} {n['filaments']:>8} filaments, estimate {estimate_bytes(name, n['filaments']) / 1e9:.2f}"
                  " GB")
        else:
            print(f"{name:28s} {len(texts[name].splitlines()):>8} lines")
    return 0


if __name__ == "__main__":
    sys.exit(main())
