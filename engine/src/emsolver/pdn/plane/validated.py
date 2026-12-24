"""plane_model_validated() and paths_validated(): the plane model's results count for sign-off only while it reproduces
its validation references, checked at run time, fail-closed, as mounting.mount_l_validated() gates the computed
mounting inductance. Rulings P5 (reduced cases, cached per process, under 10 s) and R11.3 (the sidecar ships the
references: it cannot import validation/). Two gates (ruling R5.3), each cached once per process:

- plane_model_validated: spec §8's cases 1-5b and 8, and 9a (CASE_ORDER). Every plane-model run waits on it.
- paths_validated: case 9 alone (PATH_CASE_ORDER), the copper-path plan's path cases. Only a run with path islands or
  bridges uses what it validates, so only such a run waits on it (run_pdn_plane wires that: ruling R5.4).

What runs. Small fixed versions of the validation cases on the shipped solver, each against reference values that do
not come from the 2D solver (geometry in CASE_GEOMETRY):

- 1: validation case 1's 93 x 34 mm rectangle (d 75 um, eps_r 4.2, full Z'): a 4 mm square port of uniform current at
  (0.2 a, 0.3 b) and the mean voltage over a 4 mm square at (0.7 a, 0.7 b), z_cells_direct; self and transfer |Z|
  less the plane capacitance 1 / (Y' a b) against pdn/cavity.py's modal sum, 6 frequencies to 0.95 GHz (the (1, 0)
  mode at 0.77 GHz between them). Tolerance 1 %.
- 2: three via pairs (r = 0.15 mm, s / r = 2.5 with both vias in one cell, 5 and 10) as port pairs of one 20 x 20 mm
  plane pair (d 0.1 mm), ideal plates (full_zs=False), z_vias_direct at 1 MHz: Im(Z11 + Z22 - 2 Z12) / w against the
  exact two-cylinder (mu0 d / pi) acosh(s / 2r), computed here (a closed form). Tolerance 3 %.
- 3: validation case 3's L (80 x 60 mm, 25 mm arms, d 0.1 mm, full Z'), its two vias (r = 0.125 mm),
  z_vias_direct; |Z11|, |Z21|, |Z22| less 1 / (Y' A) against segmentation of analytic rectangles, 6 frequencies to
  0.75 GHz. Tolerance 2 %.
- 4: validation case 4's GND/VDD/GND cavities (80 x 50 mm, d 0.2 mm) joined by its four stitches (their plate
  segment), a via into each cavity; |Z11|, |Z21|, |Z22| less 1 / (Y' 2 a b) against the analytic cavities joined
  through the stitches, 5 frequencies to 0.76 GHz. Tolerance 3 %. 4b: the L's Re(Z11 + Z22 - 2 Z12) at 100 kHz
  against the DC solver's VDD + GND plate resistance between the same barrels (dc.run_dc). Tolerance 15 %.
- 5: the FastHenry references on the physical copper (mount_l_cases.json "phys_cases", ruling R20.5: the pads,
  gap, escapes, via pads and barrels as on the board, drawn by tools/fasthenry/make_cases.py without the plane
  model's strips): the six Task 11 footprints tied (the far closure a short across the cavity at each GND via, of its
  barrel radius: FastHenry continues the GND via(s) through the cavity and ties them to the far plane at the barrel,
  derived "far_ties_xy") and closed in the near plane (the branch network alone, spec §4.3's mounting L), and the
  demo's C10, C30, U1 and U3 closed in the near plane; phys_l (the cavity as drawn: _port_l). REQUIRED_PHYS must be
  there. Tolerance 20 %. The
  barrel-tied references of R11.11 ("tied_cases") draw the model's own strips and are checked by the suite only.
- 5b: the FastHenry BGA via fields ("multi_pin_cases", bga_l): via-in-pad 2 x 2 and 4 x 4, and the 2 x 2 with
  dogbone escapes (ruling R11.9: the escapes and pad runs of the multi-pin branch network); FastHenry ties each GND
  via to the far plane at its barrel, so the short is at every GND via. All three required. Tolerance 20 %.
- 8: validation case 8's legacy equivalence: every element spread over the plane, the load a 3 mm square,
  network.z_elements / z_in, nominal and the (ESL x 1.2, derate x 0.8) corner; |Z_in| against the legacy model (its
  plane capacitance as lossy as its modal sum), 10 frequencies 0.1 MHz - 1 GHz. Tolerance 1 %.
- 9: the FastHenry path cases (mount_l_cases.json "path_cases", copper-path plan Task 5: a part fed through copper
  the plates do not hold, drawn whole by tools/fasthenry/make_cases.py: the plates, the path copper, its vias and
  pads, the loop closed across the cavity by a short at one point, as case 5's far closure): the nine 20 mm strips
  (w 0.2, 0.5 and 2 mm at h 0.1, 0.2 and 0.4 mm) from a regulator's pad into a plate's edge, the pour leaving
  through four vias, two decaps on one trace (both loops and their transfer term), a split plate joined by a trace
  (a bridge), a decap on islands of both nets (controller addition 5: these two fit the time) and a mixed port, a
  decap with a VDD via whose GND pad reaches its plate through a track (path_mixed_gnd_trace, ruling R8.9); path_l,
  the islands and bridges of paths.find_islands / find_bridges in the network (path_z). REQUIRED_PATHS must be
  there. Tolerance 15 % per row and, as the suite, 8 % on the mean |error| of the rows (TOL_MEAN).
- 9a: the on_plate form (rule A: a pad lying on its own plate, its node the pad; ports.py), which a run uses with or
  without path islands, so in plane_model_validated: case 9's FastHenry deck path_on_plate_gnd_vias (ON_PLATE_PATHS:
  an 0402-like decap whose VDD pad lies in the F.Cu VDD plate and whose GND pad reaches the In1 GND plate through two
  vias beside it), path_rows as case 9. Tolerance 15 %.

Reduced: fewer frequencies (each more than 5 % in f from every peak and dip of its reference, checked when the
references are made), one port pair, one shape (the L) and no peak search; the mesh is the one the validation suite
applies its tolerances on (h = 0.5 mm: auto_h / 2 for cases 3, 4, 5, 5b; min(1 mm, port side / 2) / 2 for 1 and 8), so
the tolerances are the suite's (TOL), none looser. The convergence and the peaks stay with the suite.

References. Cases 1, 3, 4, 4b and 8 are in plane_cases.json (package data next to mount_l_cases.json), written by
validation/make_plane_cases.py from the validation suite's own references for CASE_GEOMETRY, which the file repeats: a
file for another geometry is refused. validation/test_plane_mount.py regenerates them and checks the file has not
drifted; the generator also checks the hand-made cases 3 and 4 against the suite's boards (find_ports). Cases 5, 5b,
9 and 9a read the FastHenry values in mount_l_cases.json (one copy; case 5 its "phys_cases", 9 and 9a its
"path_cases"). Case 2's reference is computed here.

Fail closed: an unreadable or mismatched reference file, a reference or result that is not finite, a missing required
FastHenry case, any exception while computing a case, or a case outside its tolerance gives (False, "case <n>:
<reason>") for the first case that fails, in the gate's order. Cached per process: the references and the solver do
not change while the engine runs. On an idle 4-core machine plane_model_validated takes about 2 s and
paths_validated about 3.5 s.

The case 5 / 5b / pair harnesses (phys_board, composite_board, bga_board, phys_l, composite_l, bga_l, pair_l) are
also what validation/test_plane_mount.py runs at full size; case 9's (path_board, path_z, path_l, path_rows) what
validation/test_path_cases.py runs on every path case.

Units: SI (m, H, ohm, Hz); the FastHenry geometry in mm as mount_l_cases.json gives it.
"""

from __future__ import annotations

import functools
import json
import math
from collections.abc import Callable
from dataclasses import replace
from importlib import resources

import numpy as np
import scipy.sparse as sp
import shapely
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box

from ...constants import MU0, PLATING_DEFAULT_M
from ...model import (
    Board,
    CopperLayer,
    Dielectric,
    Footprint,
    Pad,
    Stackup,
    Track,
    Via,
    Zone,
)
from ...project import RailSpec
from ..elements import Decap, Vrm
from ..fullwave.presets import PRESET_NAMES
from ..mounting import REQUIRED_CASES, load_cases
from .branch import Branches, port_branches
from .cavities import Cavity, find_cavities
from .direct import z_cells_direct, z_vias_direct
from .local.window import Short
from .mesh import PlaneSystem, auto_h, build_system
from .nearfield import near_correction
from .network import port_columns, z_board, z_elements, z_in
from .paths import PathIsland, find_bridges, find_islands, find_plate_pads, find_reliefs
from .physics import y_shunt
from .ports import Port, Stitch, ViaNode, find_ports

CASES_FILE = "plane_cases.json"  # in emsolver.pdn, written by validation/make_plane_cases.py
F_FASTHENRY = 1e8  # Hz: the FastHenry references' frequency (tools/fasthenry/make_cases.py FREQ_HZ)
F_TOP = 1e9  # Hz: the sweep's top, for auto_h
H_FASTHENRY = 0.5e-3  # m: cases 5 and 5b's mesh (auto_h / 2 on their boards, where the suite applies its tolerance)
MM = 1e-3
TOL = {"1": 0.01, "2": 0.03, "3": 0.02, "4": 0.03, "4b": 0.15, "5": 0.20, "5b": 0.20, "8": 0.01,  # spec §8
       "9": 0.15, "9a": 0.15}  # the copper-path plan's FastHenry path cases (Task 5), the suite's band
TOL_MEAN = {"9": 0.08}  # case 9's mean |error| over its rows: validation/test_path_cases.py's TOL_MEAN
TIED_SECTION = "tied_cases"  # R11.11's barrel-tied FastHenry references (the model's own strips; the suite's)
PHYS_SECTION = "phys_cases"  # case 5's FastHenry references on the physical copper in mount_l_cases.json (R20.5)
# case 5: the decap cases the sign-off rests on (mount_l_validated's REQUIRED_CASES), tied and near, and the demo's
REQUIRED_PHYS = (*(f"{name}_phys_{closure}" for closure in ("tied", "near") for name in REQUIRED_CASES),
                 "demo_C10_near", "demo_C30_near", "demo_U1_near", "demo_U3_near")
REQUIRED_BGAS = ("bga_2x2", "bga_4x4", "bga_2x2_dogbone")  # case 5b
PATH_SECTION = "path_cases"  # case 9's FastHenry references in mount_l_cases.json (copper-path plan Task 5)
PATH_LAYERS = ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")  # a path case's stack (path_board)
# case 9: the nine strips, the pour leaving through four vias, two decaps on one trace, a bridge, a port on islands
# of both nets (controller addition 5: these two fit in the gate's time) and a mixed port (ruling R8.9)
REQUIRED_PATHS = (*(f"path_strip_w{w:g}_h{h:g}" for w in (0.2, 0.5, 2.0) for h in (0.1, 0.2, 0.4)),
                  "path_pour_4via", "path_two_decaps", "path_bridge_split_plane", "path_both_nets",
                  "path_mixed_gnd_trace")
# case 9a: the on_plate form (rule A, a pad lying on its own plate), which a run uses with or without path islands
ON_PLATE_PATHS = ("path_on_plate_gnd_vias",)
CASE_ORDER = ("1", "2", "3", "4", "4b", "5", "5b", "8", "9a")  # plane_model_validated (every run)
PATH_CASE_ORDER = ("9",)  # paths_validated (a run with path islands or bridges; ruling R5.3)
NO_FILE_REFERENCE = ("2", "5", "5b", "9", "9a")  # cases whose references are not in plane_cases.json

# The reduced cases' geometry (SI). plane_cases.json repeats each entry; the gate refuses a file for another one.
CASE_GEOMETRY: dict[str, dict] = {
    # pairs: (s / r, first via's offset in its cell (x, y) / h, direction of the second, rad); the first pair lies in
    # one cell; the first vias are 4 mm apart along x from (6 mm, 10 mm)
    "2": {"side": 20e-3, "d": 0.1e-3, "r": 0.15e-3, "h": 0.5e-3, "f": 1e6,
          "pairs": [[2.5, 0.1, 0.1, 0.785], [5.0, 0.37, 0.71, 1.9], [10.0, 0.6, 0.2, 4.0]]},
    "1": {"a": 93e-3, "b": 34e-3, "d": 75e-6, "eps_r": 4.2, "tan_d": 0.02, "t_cu": 35e-6, "port": [18.6e-3, 10.2e-3],
          "obs": [65.1e-3, 23.8e-3], "w": 4e-3, "h": 0.5e-3, "full_zs": True,
          "f": [1e7, 5e7, 2e8, 5e8, 6.5e8, 9.5e8]},
    "3": {"outline": [[0.0, 0.0], [80e-3, 0.0], [80e-3, 25e-3], [25e-3, 25e-3], [25e-3, 60e-3], [0.0, 60e-3]],
          "d": 0.1e-3, "eps_r": 4.3, "tan_d": 0.02, "t_cu": 35e-6, "r": 0.1e-3 + PLATING_DEFAULT_M,
          "ports": [[68e-3, 12e-3], [12e-3, 50e-3]], "h": 0.5e-3, "f": [1e7, 5e7, 1.5e8, 3e8, 5e8, 7.5e8]},
    "4": {"a": 80e-3, "b": 50e-3, "d": 0.2e-3, "eps_r": 4.3, "tan_d": 0.02, "t_cu": 35e-6,
          "r": 0.1e-3 + PLATING_DEFAULT_M, "antipad_fallback": 0.2e-3, "p1": [24e-3, 20e-3], "p2": [52e-3, 35e-3],
          "stitch": [[3e-3, 3e-3], [77e-3, 3e-3], [3e-3, 47e-3], [77e-3, 47e-3]], "h": 0.5e-3,
          "f": [1e7, 5e7, 2e8, 4e8, 7.6e8]},
    "4b": {"shape": "3", "f": 1e5, "h": 0.5e-3},
    "8": {"a": 93e-3, "b": 34e-3, "d": 75e-6, "eps_r": 4.2, "tan_d": 0.02, "t_cu": 35e-6, "load": [27.9e-3, 13.6e-3],
          "load_w": 3e-3, "h": 0.5e-3,
          # Decap(name, n, c, esr, esl, derate) per group, far-closure total ESL (case 8: typed, used whole)
          "decaps": [["C1 group 100n 0402", 10, 100e-9, 0.020, 0.70e-9, 0.9],
                     ["C11 group 1u 0603", 4, 1e-6, 0.010, 0.90e-9, 0.8],
                     ["C15 group 10u 0805", 2, 10e-6, 0.005, 1.10e-9, 0.6]],
          "vrm": [1e-3, 1e-9], "corner": [1.2, 0.8],
          "f": [1e5, 1.5e6, 2.7e6, 8e6, 3e7, 1e8, 3e8, 6.3e8, 7.4e8, 1e9]},
}


# ---- boards and harnesses of the FastHenry cases (5, 5b, pairs) ----------------------------------------------------

def _fractured(geom) -> list[list[tuple[float, float]]]:
    """Rings of geom with its holes cut open (slabs across each hole), as KiCad's fractured fills: a Zone.filled."""
    todo = list(getattr(geom, "geoms", [geom]))
    rings = []
    while todo:
        g = todo.pop()
        if g.is_empty or g.area <= 0:
            continue
        if g.geom_type != "Polygon":
            todo.extend(getattr(g, "geoms", ()))
        elif not g.interiors:
            rings.append([(float(x), float(y)) for x, y in list(g.exterior.coords)[:-1]])
        else:
            hx0, _, hx1, _ = Polygon(g.interiors[0]).bounds
            x0, y0, x1, y1 = g.bounds
            for a, b in ((x0 - 1, hx0), (hx0, hx1), (hx1, x1 + 1)):
                todo.append(g.intersection(box(a, y0 - 1, b, y1 + 1)))
    return rings


def _four_layer(geo: dict) -> Stackup:
    """F.Cu | depth | In1.Cu (the near plane, GND) | cavity | In2.Cu (the far plane, VDD) | 0.1 mm | B.Cu."""
    t_top, t_pl = geo["top_t_mm"] * MM, geo["plane_t_mm"] * MM
    copper = [CopperLayer("F.Cu", 0, t_top), CopperLayer("In1.Cu", 1, t_pl), CopperLayer("In2.Cu", 2, t_pl),
              CopperLayer("B.Cu", 3, t_top)]
    return Stackup(copper, [Dielectric(geo["depth_mm"] * MM, 4.3, 0.02), Dielectric(geo["cavity_mm"] * MM, 4.3, 0.02),
                            Dielectric(0.1 * MM, 4.3, 0.02)])


def _planes_board(geo: dict, centre: tuple[float, float], pads: list[Pad], vias: list[Via], tracks: list[Track],
                  fp: Footprint) -> Board:
    """GND In1 and VDD In2 over geo's plane (centred at centre), each with an antipad (geo's diameter) round every via
    of the other net: the FastHenry cases' planes."""
    if geo["near"] != "ret":
        raise ValueError(f"{geo['name']}: the reference (GND) plane must be the near one")
    px, py = (v * MM for v in geo.get("plane_mm", (10.0, 6.0)))
    rect = box(centre[0] - px / 2, centre[1] - py / 2, centre[0] + px / 2, centre[1] + py / 2)
    r_a = geo["antipad_mm"] / 2 * MM
    zones = []
    for net, layer in (("GND", "In1.Cu"), ("VDD", "In2.Cu")):
        holes = shapely.union_all([Point(v.center).buffer(r_a, quad_segs=16) for v in vias if v.net != net])
        zones.append(Zone(net, layer, _fractured(rect.difference(holes))))
    return Board("<fasthenry case>", "0" * 64, [tuple(p) for p in rect.exterior.coords][:-1], _four_layer(geo),
                 ["VDD", "GND"], pads, tracks, [], vias, zones, [fp], [])


DECAP_CENTRE = (5 * MM, 3 * MM)  # composite_board: the centre of the 10 x 6 mm planes (make_cases.py's origin)


def composite_board(geo: dict) -> Board:
    """A decap case of mount_l_cases.json ("cases", "tied_cases") as a board, as tools/fasthenry/make_cases.py draws
    it (the closure aside): C1's VDD pad (pad_len x pad_w) left and GND pad right, pad_pitch apart, centred on 10 x 6 mm
    planes; vias_per_pad vias per pad (via_pitch apart in y) at the end of an escape trace from the middle of the pad's
    outer edge (none for via-in-pad), through vias (pad = drill + 0.15 mm), the GND plane In1 (the near plane) and the
    VDD plane In2."""
    centre = DECAP_CENTRE
    pitch, plen, pw = geo["pad_pitch_mm"] * MM, geo["pad_len_mm"] * MM, geo["pad_w_mm"] * MM
    esc, drill = geo["escape_mm"] * MM, geo["via_drill_mm"] * MM
    n, via_pitch = geo["vias_per_pad"], geo["via_pitch_mm"] * MM
    pads, vias, tracks = [], [], []
    for number, (sign, net) in enumerate(((-1, "VDD"), (1, "GND")), 1):
        cx = centre[0] + sign * pitch / 2
        pads.append(Pad("C1", str(number), net, ("F.Cu",), "rect", (cx, centre[1]), (plen, pw), 0.0))
        vx = cx + sign * (plen / 2 + esc if esc > 0 else 0.0)
        for k in range(n):
            at = (vx, centre[1] + (k - (n - 1) / 2) * via_pitch)
            vias.append(Via(net, at, drill + 0.15 * MM, drill, ("F.Cu", "B.Cu")))
            if esc > 0:
                tracks.append(Track("F.Cu", net, (cx + sign * plen / 2, centre[1]), at, geo["escape_w_mm"] * MM))
    fp = Footprint("C1", "100n", "Capacitor_SMD:C_0402_1005Metric", "F.Cu", centre, 0.0)
    return _planes_board(geo, centre, pads, vias, tracks, fp)


def bga_board(case: dict) -> Board:
    """A BGA case of mount_l_cases.json ("multi_pin_cases") as a board, centred on its planes (derived: mm from the
    planes' centre; "rail" VDD, "ret" GND): U1 with a via at every via of the case's field (derived["vias"]).
    Via-in-pad: a 0.5 mm square pad on each via. Dogbone (derived["pads"], the k-th pad's via the k-th via): round
    pads of pad_d_mm, each with an escape_w_mm trace from its centre to its via, as make_cases.py draws it."""
    geo = case["geometry"]
    centre = (geo["plane_mm"][0] / 2 * MM, geo["plane_mm"][1] / 2 * MM)
    drill = geo["via_drill_mm"] * MM
    der = case["derived"]

    def at(x: float, y: float) -> tuple[float, float]:
        return (centre[0] + x * MM, centre[1] + y * MM)

    pads, vias, tracks = [], [], []
    for number, (x, y, role) in enumerate(der["vias"], 1):
        net = {"rail": "VDD", "ret": "GND"}[role]
        vias.append(Via(net, at(x, y), drill + 0.15 * MM, drill, ("F.Cu", "B.Cu")))
        if "pads" not in der:
            pads.append(Pad("U1", str(number), net, ("F.Cu",), "rect", at(x, y), (0.5 * MM, 0.5 * MM), 0.0))
            continue
        px, py, pad_role = der["pads"][number - 1]
        if pad_role != role:
            raise ValueError(f"{geo['name']}: pad {number} is {pad_role}, its via {role}")
        d = geo["pad_d_mm"] * MM
        pads.append(Pad("U1", str(number), net, ("F.Cu",), "circle", at(px, py), (d, d), 0.0))
        tracks.append(Track("F.Cu", net, at(px, py), at(x, y), geo["escape_w_mm"] * MM))
    return _planes_board(geo, centre, pads, vias, tracks, Footprint("U1", "BGA", "BGA", "F.Cu", centre, 0.0))


_ROLE_NET = {"rail": "VDD", "ret": "GND", "other": "SW"}  # "other": a pad on another net


def _phys_ref(case: dict) -> tuple[str, str]:
    """(ref, port kind) of a physical-copper case's part: a two-pad part (one rail pad, one GND pad) is decap C1 (the
    demo's own ref when it is a demo footprint); any other part is a load (its rail pads tied, its GND pads tied)."""
    geo = case["geometry"]
    two_pad = sorted(p[0] for p in geo["pads"]) == ["rail", "ret"]
    ref = geo["footprint"].split()[-1] if geo["footprint"].startswith("examples/") else ("C1" if two_pad else "U1")
    return ref, "decap" if two_pad else "load"


def phys_board(case: dict) -> Board:
    """A physical-copper case of mount_l_cases.json ("phys_cases") as a board: its pads, tracks and through vias as
    listed (mm, the case's frame; "rail" VDD, "ret" GND), the case's stack (F.Cu | depth | In1.Cu GND, the near plane
    | cavity | In2.Cu VDD | 0.1 mm | B.Cu), each plane the case's window less an antipad (antipad_mm) round every via
    of the other net. The plane model draws this copper its own way (mounting search, branch network); only the board
    is shared with FastHenry's drawing."""
    geo = case["geometry"]
    st = geo["stack"]
    ref, _ = _phys_ref(case)
    pads = [Pad(ref, str(k), _ROLE_NET[role], ("F.Cu",), shape, (cx * MM, cy * MM), (sx * MM, sy * MM), 0.0, rr)
            for k, (role, shape, cx, cy, sx, sy, rr) in enumerate(geo["pads"], 1)]
    tracks = [Track("F.Cu", _ROLE_NET[role], (x0 * MM, y0 * MM), (x1 * MM, y1 * MM), w * MM)
              for role, x0, y0, x1, y1, w in geo["tracks"]]
    vias = [Via(_ROLE_NET[role], (x * MM, y * MM), d * MM, drill * MM, ("F.Cu", "B.Cu"))
            for role, x, y, drill, d in geo["vias"]]
    copper = [CopperLayer("F.Cu", 0, st["top_t_mm"] * MM), CopperLayer("In1.Cu", 1, st["near_t_mm"] * MM),
              CopperLayer("In2.Cu", 2, st["far_t_mm"] * MM), CopperLayer("B.Cu", 3, st["top_t_mm"] * MM)]
    stack = Stackup(copper, [Dielectric(st["depth_mm"] * MM, 4.3, 0.02), Dielectric(st["cavity_mm"] * MM, 4.3, 0.02),
                             Dielectric(0.1 * MM, 4.3, 0.02)])
    x0, y0, x1, y1 = (v * MM for v in geo["window_mm"])
    rect = box(x0, y0, x1, y1)
    r_a = geo["antipad_mm"] / 2 * MM
    zones = []
    for net, layer in (("GND", "In1.Cu"), ("VDD", "In2.Cu")):
        holes = shapely.union_all([Point(v.center).buffer(r_a, quad_segs=16) for v in vias if v.net != net])
        zones.append(Zone(net, layer, _fractured(rect.difference(holes))))
    centre = ((x0 + x1) / 2, (y0 + y1) / 2)
    fp = Footprint(ref, "", geo["footprint"], "F.Cu", centre, 0.0)
    return Board("<fasthenry physical-copper case>", "0" * 64, [tuple(p) for p in rect.exterior.coords][:-1], stack,
                 ["VDD", "GND", "SW"], pads, tracks, [], vias, zones, [fp], [])


def phys_l(case: dict, h: float | None = None) -> float:
    """The plane model's L (H) at F_FASTHENRY of a physical-copper case (phys_board). Closure "near" (both nets' vias
    end on the near plate, as FastHenry draws it): the port's branch network alone with every node on the plate,
    1 / (1^T l^-1 1) of port_branches' l (spec §4.3's mounting L; no plane solve, h unused). Closure "tied": the
    whole chain with the far closure a short across the cavity at each GND via, of its barrel radius (composite_l's,
    case 5), at h (None: auto_h)."""
    geo = case["geometry"]
    board = phys_board(case)
    ref, kind = _phys_ref(case)
    if geo["closure"] == "tied":
        gnd = [v for v in board.vias if v.net == "GND"]
        return _port_l(board, ref, kind, [v.center for v in gnd], gnd[0].drill / 2 + PLATING_DEFAULT_M, h)
    if geo["closure"] != "near":
        raise ValueError(f"{geo['name']}: closure {geo['closure']!r} is not 'near' or 'tied'")
    spec = RailSpec("VDD", 1.0, "", [(ref, 1.0)] if kind == "load" else [])
    cavs, _ = find_cavities(board, "VDD", "GND", fringing=False)  # as _port_l (the branches do not read the mesh)
    ports, _, notes = find_ports(board, spec, cavs, [ref] if kind == "decap" else [])
    if len(cavs) != 1 or len(ports) != 1 or notes:
        raise ValueError(f"{ref}: expected one cavity and one port, got {len(cavs)}, {len(ports)} ({notes})")
    br = port_branches(board, ports[0], "VDD", "GND", cavs)
    if br is None or br.fallback:
        raise ValueError(f"{ref}: no computed branch network ({br.note if br else 'none'})")
    ones = np.ones(len(br.l))
    return float(1.0 / (ones @ np.linalg.solve(br.l, ones)))


def _shorted(z: np.ndarray, k: int) -> np.ndarray:
    """The first k columns' Z with the others shorted (zero voltage): Z_kk - Z_ks Z_ss^-1 Z_sk."""
    return z[:k, :k] - z[:k, k:] @ np.linalg.solve(z[k:, k:], z[k:, :k])


def _shorted_at(z: np.ndarray, keep: list[int]) -> np.ndarray:
    """The Z of the columns `keep` (in that order) with every other column shorted (zero voltage), as _shorted."""
    s = [j for j in range(len(z)) if j not in set(keep)]
    k = np.asarray(keep, dtype=np.int64)
    if not s:
        return z[np.ix_(k, k)]
    s = np.asarray(s, dtype=np.int64)
    return z[np.ix_(k, k)] - z[np.ix_(k, s)] @ np.linalg.solve(z[np.ix_(s, s)], z[np.ix_(s, k)])


def _port_l(board: Board, ref: str, kind: str, shorts_at: list[tuple[float, float]], r_short: float,
            h: float | None) -> float:
    """L (H) at F_FASTHENRY of port `ref` of rail VDD over GND, with a zero-impedance short across the cavity at each
    point of shorts_at (a via node of radius r_short, its column shorted): the FastHenry far closure. h None:
    auto_h. The cavity as drawn (find_cavities' fringing off): FastHenry is magnetoquasistatic and its plates end at
    the window, so the plane model's fringing extension (an electric-field term, cavities.py) has no counterpart there;
    on the 1.0 mm cores it would grow the 10 x 6 mm window by 0.45 mm a side and move the 2D -0.5 / -1.5 %."""
    spec = RailSpec("VDD", 1.0, "", [(ref, 1.0)] if kind == "load" else [])
    cavs, _ = find_cavities(board, "VDD", "GND", fringing=False)  # FastHenry's plates end at the window
    ports, stitches, notes = find_ports(board, spec, cavs, [ref] if kind == "decap" else [])
    if len(cavs) != 1 or len(ports) != 1 or stitches or notes:
        raise ValueError(f"{ref}: expected one cavity and one port, got {len(cavs)}, {len(ports)} ({notes})")
    port = ports[0]
    br = port_branches(board, port, "VDD", "GND", cavs)
    if br is None or br.fallback:
        raise ValueError(f"{ref}: no computed branch network ({br.note if br else 'none'})")
    shorts = [Port(f"S{k}", "decap", f"S{k}", xy, port.layer, (ViaNode(f"S{k}", "GND", cavs[0].index, xy, r_short, 1),),
                   (0.0,), ()) for k, xy in enumerate(shorts_at)]
    if h is None:
        h = auto_h(cavs, [port, *shorts], [], F_TOP)
    sys = build_system(cavs, [port, *shorts], [], h)
    k = len(port.nodes)
    zs = _shorted(z_vias_direct(sys, F_FASTHENRY), k)
    cols = {key: j for key, j in port_columns(sys).items() if j < k}
    zb, kept, notes = z_board(zs[None], np.array([F_FASTHENRY]), [port], [br], cols)
    if kept != [0] or notes:
        raise ValueError(f"{ref}: port not in Z_board ({notes})")
    return float(zb[0, 0, 0].imag / (2 * math.pi * F_FASTHENRY))


def composite_l(case: dict, h: float | None = None) -> float:
    """Spec §8 case 5: the plane model's port L (H) of a barrel-tied decap case of mount_l_cases.json ("tied_cases";
    composite_board of its geometry), its far closure a short across the cavity at each via FastHenry ties to the far
    plane (derived["far_ties_xy"]: the GND vias), of the GND barrel's radius (ruling R11.11); at h (None: auto_h)."""
    geo = case["geometry"]
    if "far_ties_xy" not in case["derived"]:
        raise ValueError(f"{geo['name']}: not a barrel-tied case (no derived far_ties_xy)")
    ties = [(DECAP_CENTRE[0] + x * MM, DECAP_CENTRE[1] + y * MM) for x, y in case["derived"]["far_ties_xy"]]
    return _port_l(composite_board(geo), "C1", "decap", ties, geo["via_drill_mm"] / 2 * MM + PLATING_DEFAULT_M, h)


def bga_l(case: dict, h: float | None = None) -> float:
    """Spec §8 case 5b: the plane model's port L (H) of a BGA case (bga_board: U1 a load, its rail pads tied and its
    GND pads tied), every GND via shorted across the cavity at its barrel (FastHenry ties each to the far plane
    there); at h (None: auto_h)."""
    board = bga_board(case)
    gnd = [v for v in board.vias if v.net == "GND"]
    return _port_l(board, "U1", "load", [v.center for v in gnd], gnd[0].drill / 2 + PLATING_DEFAULT_M, h)


def pair_l(case: dict, h: float) -> float:
    """Ruling R11.1: the plane model's L (H) of a pair case of mount_l_cases.json ("pair_cases") at F_FASTHENRY: two
    via nodes of barrel radius r on its plane (a hand-made cavity of the case's plane, d and plates), the return via's
    column shorted, plus the port via's barrel through the near plate mu0 t / (2 pi) ln(r_antipad / r) (the
    Port.plate_l formula with the case's antipad)."""
    geo, der = case["geometry"], case["derived"]
    px, py = (v * MM for v in geo["plane_mm"])
    t = geo["plane_t_mm"] * MM
    sq = MultiPolygon([box(0.0, 0.0, px, py)])
    cav = Cavity(0, "In1.Cu", "In2.Cu", "In2.Cu", "In1.Cu", geo["cavity_mm"] * MM, 4.3, 0.02, t, t, sq, sq.area, ())
    r = der["r_mm"] * MM
    ports = []
    for name in ("port", "return"):
        x, y = der[f"{name}_xy"]
        at = (px / 2 + x * MM, py / 2 + y * MM)
        ports.append(Port(name, "decap", name, at, "F.Cu", (ViaNode(name, "VDD", 0, at, r, 1),), (0.0,), ()))
    z = _shorted(z_vias_direct(build_system([cav], ports, [], h), F_FASTHENRY), 1)[0, 0]
    plate = MU0 * t / (2 * math.pi) * math.log(der["antipad_r_mm"] / der["r_mm"])
    return float(z.imag / (2 * math.pi * F_FASTHENRY)) + plate


def path_board(case: dict) -> Board:
    """A path case of mount_l_cases.json ("path_cases", tools/fasthenry/make_cases.py) as a board: its zones and
    steer fills (each rectangle less the holes listed on its layer, with its "fill_tracks" of its net and layer that
    meet it in its fill: a thermal relief's spokes as KiCad stores them), tracks, rect pads and vias as listed (mm,
    the case's frame), on F.Cu | gaps[0] | In1.Cu | gaps[1] | In2.Cu | gaps[2] | B.Cu (copper t_mm, eps_r 4.3), each
    part's footprint at its pads' centroid. The shorts (the far closure) are path_z's, not copper."""
    geo = case["geometry"]
    st = geo["stack"]
    copper = [CopperLayer(n, k, st["t_mm"] * MM) for k, n in enumerate(PATH_LAYERS)]
    stack = Stackup(copper, [Dielectric(g * MM, 4.3, 0.02) for g in st["gaps_mm"]])
    holes: dict[str, list] = {}
    for layer, *xy in geo["holes"]:
        holes.setdefault(layer, []).append(box(*(v * MM for v in xy)))
    rects = [(net, layer, box(*(v * MM for v in xy))) for net, layer, *xy in [*geo["zones"], *geo["steer"]]]
    spokes = [(net, layer, LineString([(x0 * MM, y0 * MM), (x1 * MM, y1 * MM)]).buffer(w / 2 * MM))
              for net, layer, x0, y0, x1, y1, w in geo.get("fill_tracks", ())]
    zones = []
    for net, layer, r in rects:
        fill = r.difference(shapely.union_all(holes.get(layer, [])))
        if mine := [t for n, la, t in spokes if (n, la) == (net, layer) and t.intersects(fill)]:
            fill = shapely.union_all([fill, *mine])
        zones.append(Zone(net, layer, _fractured(fill)))
    tracks = [Track(layer, net, (x0 * MM, y0 * MM), (x1 * MM, y1 * MM), w * MM)
              for net, layer, x0, y0, x1, y1, w in geo["tracks"]]
    pads = [Pad(ref, num, net, (layer,), "rect", (cx * MM, cy * MM), (sx * MM, sy * MM), 0.0)
            for ref, num, net, layer, cx, cy, sx, sy in geo["pads"]]
    vias = [Via(net, (x * MM, y * MM), d * MM, drill * MM, (la, lb)) for net, x, y, drill, d, la, lb in geo["vias"]]
    fps = []
    for ref in dict.fromkeys(p.ref for p in pads):
        mine = [p for p in pads if p.ref == ref]
        xy = (sum(p.center[0] for p in mine) / len(mine), sum(p.center[1] for p in mine) / len(mine))
        fps.append(Footprint(ref, "", "", mine[0].layers[0], xy, 0.0))
    x0, y0, x1, y1 = shapely.union_all([r for *_, r in rects]).bounds
    return Board("<fasthenry path case>", "0" * 64, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], stack,
                 ["VDD", "GND", "SW"], pads, tracks, [], vias, zones, fps, [])


def _path_short(cavs: list[Cavity], k: int, short: list) -> Port:
    """The far closure's short [x, y, drill, layer_a, layer_b] (mm) as port S<k> (short_port): one via node of the
    short barrel's radius in the cavity between those layers that holds it (as _port_l's)."""
    x, y, drill, la, lb = short
    xy = (x * MM, y * MM)
    cav = next(c for c in cavs if {c.upper, c.lower} == {la, lb} and c.poly.covers(Point(xy)))
    return short_port(k, Short(xy, cav.index, drill / 2 * MM + PLATING_DEFAULT_M))


def short_port(k: int, s: Short) -> Port:
    """A short across a cavity (a path deck's far closure, _path_short; a window's ring, local/window.py's Short) as
    port S<k>: one via node of the short's barrel radius s.r in cavity s.cavity at s.xy, which chain_z shorts (its
    column at zero voltage). The node's net, "GND" as the path decks' reference, is read by nothing: a short joins
    both plates, and network.z_board reads the nets of the ports it keeps alone."""
    node = ViaNode(f"S{k}", "GND", s.cavity, s.xy, s.r, 1)
    return Port(f"S{k}", "decap", f"S{k}", s.xy, "F.Cu", (node,), (0.0,), ())


def path_z(case: dict, f, h: float = H_FASTHENRY) -> tuple[np.ndarray, list[PathIsland]]:
    """(Z (F, P, P) ohm at the frequencies f (Hz), the islands and bridges attached) of a path case (path_board): rail
    VDD over GND, the case's ports in its order (FastHenry's .external order: the VRM's or the decaps' refs), the
    far closure a zero-impedance short across the cavity at each of its "shorts" (its column shorted, as _port_l),
    the cavities as drawn (fringing off: FastHenry's plates end where they are drawn), at h. The islands
    (find_islands) and bridges (find_bridges) are the plane model's for these ports and shorts; the sign-off port of
    the bridge search is the first short, S0 (the load's far closure). Each port's branch is the deck's
    (_deck_branch: the two-pad body strip left out)."""
    return _path_chain(case, f, h, _deck_branch)


def path_l_with_body(case: dict, h: float = H_FASTHENRY) -> np.ndarray:
    """(P, P) L (H) at F_FASTHENRY of a path case's ports on path_z's chain with each port's branch as the plane run
    builds it (port_branches, no _deck_branch: the two-pad body strip kept, ruling R8.6 (b)): Im Z / w. The plate-pad
    known-limit rows (validation/test_path_cases.py) compare it with FastHenry: a two-pad part, which carries the
    strip in every run, reads at or above it."""
    return _path_chain(case, [F_FASTHENRY], h, lambda br: br)[0][0].imag / (2 * math.pi * F_FASTHENRY)


def _path_chain(case: dict, f, h: float, branch: Callable[[Branches | None], Branches | None]
                ) -> tuple[np.ndarray, list[PathIsland]]:
    """path_z's chain with `branch` applied to each port's port_branches: chain_z on _path_ports' case."""
    geo = case["geometry"]
    n = len(geo["ports"])
    board, spec, cavs, every, stitches, islands = _path_ports(case)
    try:
        return chain_z(board, spec, cavs, every[:n], every[n:], stitches, islands, f, h, branch)
    except ValueError as e:
        raise ValueError(f"{geo['name']}: {e}") from e


def chain_z(board: Board, spec: RailSpec, cavities: list[Cavity], ports: list[Port], shorts: list[Port],
            stitches: list[Stitch], islands: list[PathIsland], f, h: float,
            branch: Callable[[Branches | None], Branches | None]) -> tuple[np.ndarray, list[PathIsland]]:
    """(Z (F, P, P) ohm at the frequencies f (Hz) of `ports`, the islands and bridges attached): the plane model's 2D
    chain of rail spec.net over spec.ref_net on `cavities` at mesh h, with each of `shorts` (short_port: one node
    each) a zero-impedance short across its cavity (its column shorted). The bridges are find_bridges' for `ports`,
    `shorts`, `stitches` and `islands` (find_islands'), the sign-off port of the search spec.port_ref; each port's
    branch is `branch` of its port_branches. ValueError where Z_board leaves out a port. path_z's chain on a path
    case (_path_chain) and l2d's on a window (local/correct.py)."""
    every = [*ports, *shorts]
    bridges, _ = find_bridges(board, spec, cavities, every, stitches, islands)
    islands = [*islands, *bridges]
    sys = build_system(cavities, every, stitches, h, islands=islands)
    dl, _ = near_correction(sys)
    f = np.atleast_1d(np.asarray(f, dtype=np.float64))
    cols = port_columns(sys)
    shorted = {cols[(p.nodes[0].key, p.nodes[0].cavity)] for p in shorts}
    keep = [j for j in range(int((sys.port_of >= 0).sum())) if j not in shorted]
    zv = np.stack([_shorted_at(z_vias_direct(sys, x, dl=dl), keep) for x in f])
    cols = {k: keep.index(j) for k, j in cols.items() if j in keep}
    branches = [branch(port_branches(board, p, spec.net, spec.ref_net, cavities)) for p in ports]
    zb, kept, notes = z_board(zv, f, ports, branches, cols, islands)
    if kept != list(range(len(ports))):
        raise ValueError(f"ports {[ports[i].name for i in kept]} in Z_board, expected {[p.name for p in ports]} "
                         f"({notes})")
    return zb, islands


def _path_ports(case: dict) -> tuple[Board, RailSpec, list[Cavity], list[Port], list[Stitch], list[PathIsland]]:
    """(board, spec, cavities, every, stitches, islands) of a path case as path_z builds its chain: path_board, rail
    VDD over GND, the cavities as drawn (fringing off), every port of the case in its order (connection "path" where
    on an island, as run._paths: a mixed port's branch is then its vias' alone) then its shorts (_path_short), and
    their path islands (find_islands)."""
    geo = case["geometry"]
    board = path_board(case)
    roles = geo["roles"]
    names = [p[0] for p in geo["ports"]]
    spec = RailSpec("VDD", 1.0, roles.get("vrm", ""), [], port_ref="S0")
    cavs, _ = find_cavities(board, "VDD", "GND", fringing=False)  # FastHenry's plates end where they are drawn
    found, stitches, notes = find_ports(board, spec, cavs, list(roles.get("decaps", ())))
    by_name = {p.name: p for p in found}
    if sorted(by_name) != sorted(names):
        raise ValueError(f"{geo['name']}: ports {sorted(by_name)}, expected {names} ({notes})")
    ports = [by_name[n] for n in names]
    every = [*ports, *(_path_short(cavs, k, s) for k, s in enumerate(geo["shorts"]))]
    islands, _ = find_islands(board, spec, cavs, every)
    on = {name for isl in islands for name in isl.ports}
    ports = [replace(p, connection="path") if p.name in on else p for p in ports]
    return board, spec, cavs, [*ports, *every[len(ports):]], stitches, islands


def path_reliefs(case: dict) -> dict[str, tuple[str, ...]]:
    """The ports of a path case in the relief form (paths.find_reliefs on path_z's ports and islands, as the plane run
    classifies its own: ruling R8.7), each with its relief pads."""
    board, spec, cavs, every, _, islands = _path_ports(case)
    ports, _ = find_reliefs(board, spec, cavs, every[:len(case["geometry"]["ports"])], islands)
    return {p.name: p.relief for p in ports if p.relief}


def path_plate_pads(case: dict) -> dict[str, tuple[str, ...]]:
    """The ports of a path case in the plate-pad form (paths.find_plate_pads on find_reliefs' ports, as the plane run
    classifies its own), each with its plate pads."""
    board, spec, cavs, every, _, islands = _path_ports(case)
    ports, _ = find_reliefs(board, spec, cavs, every[:len(case["geometry"]["ports"])], islands)
    ports, _ = find_plate_pads(board, spec, cavs, ports)
    return {p.name: p.plate_pads for p in ports if p.plate_pads}


def _deck_branch(br: Branches | None) -> Branches | None:
    """A path deck's port branch (ruling R8.6 (a)): the plane run's (port_branches) less the part's two-pad body strip
    (Branches.body_h), for every port of the deck alike (vias, mixed and island ports). The FastHenry path decks draw
    no body copper: their port is across the gap between the part's pads, so the 2D chain compared with them (path_z;
    validation/test_path_cases.py, case 9) leaves the strip out. The mount_l harness (case 5, phys_l; validation/
    test_plane_mount.py) keeps it: its decks fill the gap, and gate the strip itself."""
    if br is None or not br.body_h:
        return br
    lp = br.l - br.body_h
    lp.flags.writeable = False
    return replace(br, l=lp, body_h=0.0)


def path_l(case: dict, h: float = H_FASTHENRY) -> np.ndarray:
    """(P, P) L (H) at F_FASTHENRY of a path case's ports (path_z): Im Z / w."""
    return path_z(case, [F_FASTHENRY], h)[0][0].imag / (2 * math.pi * F_FASTHENRY)


def path_reference(case: dict) -> np.ndarray:
    """(P, P) FastHenry L (H) of a path case: its reference_matrix_h (two or more ports), else [[reference_h]]; each
    entry finite and > 0."""
    ref = np.array(case.get("reference_matrix_h") or [[case["reference_h"]]], dtype=np.float64)
    if not (np.all(np.isfinite(ref)) and np.all(ref > 0)):
        raise ValueError(f"{case['geometry']['name']}: FastHenry reference {ref.tolist()} is not finite and > 0")
    return ref


def path_rows(case: dict, h: float = H_FASTHENRY) -> list[tuple[float, str, float, float]]:
    """(|L_2D / L_FH - 1|, what, L_2D, L_FH) of a path case at h: each port's loop L and each pair's transfer term
    (the upper triangle of path_l against path_reference)."""
    name, ports = case["geometry"]["name"], [p[0] for p in case["geometry"]["ports"]]
    ref, l2d = path_reference(case), path_l(case, h)
    if l2d.shape != ref.shape:
        raise ValueError(f"{name}: {l2d.shape} 2D ports for FastHenry's {ref.shape}")
    rows = []
    for i, j in zip(*np.triu_indices(len(ref))):
        what = f"{name} {ports[i]}" if i == j else f"{name} {ports[i]}-{ports[j]}"
        rows.append((abs(l2d[i, j] / ref[i, j] - 1), what, float(l2d[i, j]), float(ref[i, j])))
    return rows


# ---- the reduced cases ------------------------------------------------------------------------------------------

def _rel(a: complex, b: complex) -> float:
    """| |a| / |b| - 1 |."""
    return abs(abs(a) / abs(b) - 1)


def _worst(rows: list[tuple[float, str]]) -> tuple[float, str]:
    """The row with the largest error; a non-finite error counts as the worst (NaN never passes)."""
    bad = [r for r in rows if not math.isfinite(r[0])]
    return bad[0] if bad else max(rows)


def _rect(a: float, b: float, d: float, eps_r: float, tan_d: float, t: float, index: int = 0,
          layers: tuple[str, str, str, str] = ("In1.Cu", "In2.Cu", "In2.Cu", "In1.Cu"), poly=None) -> Cavity:
    poly = poly if poly is not None else MultiPolygon([box(0.0, 0.0, a, b)])
    return Cavity(index, *layers, d, eps_r, tan_d, t, t, poly, float(poly.area), ())


def _square(sys: PlaneSystem, xy, w: float) -> np.ndarray:
    """(N,) uniform current over the w x w square centred at xy (one-part system): cell overlap / w^2."""
    g, idx = sys.grids[0], sys.node_index[0]
    xe, ye = g.x0 + np.arange(g.nx + 1) * g.h, g.y0 + np.arange(g.ny + 1) * g.h
    ox = np.clip(np.minimum(xe[1:], xy[0] + w / 2) - np.maximum(xe[:-1], xy[0] - w / 2), 0, None)
    oy = np.clip(np.minimum(ye[1:], xy[1] + w / 2) - np.maximum(ye[:-1], xy[1] - w / 2), 0, None)
    share = np.outer(oy, ox) / w**2
    on = share > 0
    if (idx[on] < 0).any() or abs(share.sum() - 1) > 1e-9:
        raise ValueError("square port not wholly over the plane's cells")
    inj = np.zeros(len(sys.c_geom))
    inj[idx[on]] = share[on]
    return inj


def _mode00(f: float, eps_r: float, tan_d: float, d: float, area: float) -> complex:
    """The plane capacitance term 1 / (Y' area) (full Z': the constant mode carries tan_d alone)."""
    return complex(1.0 / (y_shunt(np.array([f]), eps_r, tan_d, d)[0] * area))


def _via_port(name: str, xy, r: float, cavity: int = 0) -> Port:
    at = (float(xy[0]), float(xy[1]))
    return Port(name, "decap", name, at, "F.Cu", (ViaNode(name, "VDD", cavity, at, r, 1),), (0.0,), ())


def case_1(refs: dict) -> tuple[float, str]:
    g = CASE_GEOMETRY["1"]
    sys = build_system([_rect(g["a"], g["b"], g["d"], g["eps_r"], g["tan_d"], g["t_cu"])], [], [], g["h"])
    inj = sp.csc_matrix(np.c_[_square(sys, g["port"], g["w"]), _square(sys, g["obs"], g["w"])])
    ref = refs["z"]
    rows = []
    for k, f in enumerate(g["f"]):
        z = z_cells_direct(sys, f, inj, full_zs=g["full_zs"])
        m00 = _mode00(f, g["eps_r"], g["tan_d"], g["d"], g["a"] * g["b"])
        for e, (what, z2d) in enumerate((("self", z[0, 0]), ("transfer", z[1, 0]))):
            zr = ref[k][e]
            rows.append((_rel(z2d - m00, zr), (f"{what} |Z| at {f / 1e6:g} MHz: 2D {abs(z2d - m00):.4g} ohm vs "
                                               f"cavity.py {abs(zr):.4g} ohm")))
    return _worst(rows)


def case_2(_refs: dict) -> tuple[float, str]:
    """Via pairs (CASE_GEOMETRY["2"]) as ports of one system, ideal plates (full_zs=False) at 1 MHz: the loop
    Im(Z11 + Z22 - 2 Z12) / w of each against the exact two-cylinder (mu0 d / pi) acosh(s / 2r)."""
    g = CASE_GEOMETRY["2"]
    side, d, r, h = g["side"], g["d"], g["r"], g["h"]
    ports, rows = [], []
    for k, (s_over_r, ox, oy, angle) in enumerate(g["pairs"]):
        a = np.array([math.floor(6e-3 / h) * h + 4e-3 * k + ox * h, math.floor(10e-3 / h) * h + oy * h])
        b = a + s_over_r * r * np.array([math.cos(angle), math.sin(angle)])
        ports += [_via_port(f"P{k}a", a, r), _via_port(f"P{k}b", b, r)]
    z = z_vias_direct(build_system([_rect(side, side, d, 4.3, 0.02, 35e-6)], ports, [], h), g["f"], full_zs=False)
    loop = np.array([1.0, -1.0])
    for k, (s_over_r, *_) in enumerate(g["pairs"]):
        l2d = float((loop @ z[2 * k:2 * k + 2, 2 * k:2 * k + 2] @ loop).imag / (2 * math.pi * g["f"]))
        exact = MU0 * d / math.pi * math.acosh(s_over_r / 2)
        detail = f"s / r = {s_over_r:g}: 2D {l2d * 1e12:.2f} pH vs acosh {exact * 1e12:.2f} pH"
        rows.append((abs(l2d / exact - 1), detail))
    return _worst(rows)


def _l_shape() -> tuple[Cavity, list[Port]]:
    g = CASE_GEOMETRY["3"]
    poly = MultiPolygon([Polygon(g["outline"])])
    cav = _rect(0.0, 0.0, g["d"], g["eps_r"], g["tan_d"], g["t_cu"], poly=poly)
    return cav, [_via_port(f"P{k + 1}", xy, g["r"]) for k, xy in enumerate(g["ports"])]


ENTRIES = ((0, 0), (1, 0), (1, 1))  # Z11, Z21, Z22


def _entries(z2d: np.ndarray, zr: np.ndarray, m00: complex, where: str) -> list[tuple[float, str]]:
    return [(_rel(z2d[e] - m00, zr[k]), (f"|Z{e[0] + 1}{e[1] + 1}| at {where}: 2D {abs(z2d[e] - m00):.4g} ohm vs "
                                         f"reference {abs(zr[k]):.4g} ohm")) for k, e in enumerate(ENTRIES)]


def case_3(refs: dict) -> tuple[float, str]:
    g = CASE_GEOMETRY["3"]
    cav, ports = _l_shape()
    sys = build_system([cav], ports, [], g["h"])
    rows = []
    for k, f in enumerate(g["f"]):
        m00 = _mode00(f, g["eps_r"], g["tan_d"], g["d"], cav.area)
        rows += _entries(z_vias_direct(sys, f), refs["z"][k], m00, f"{f / 1e6:g} MHz")
    return _worst(rows)


def case_4(refs: dict) -> tuple[float, str]:
    g = CASE_GEOMETRY["4"]
    common = (g["a"], g["b"], g["d"], g["eps_r"], g["tan_d"], g["t_cu"])
    cavs = [_rect(*common, 0, ("In1.Cu", "In2.Cu", "In2.Cu", "In1.Cu")),
            _rect(*common, 1, ("In2.Cu", "In3.Cu", "In2.Cu", "In3.Cu"))]
    r = g["r"]
    plate_l = MU0 * g["t_cu"] / (2 * math.pi) * math.log((r + g["antipad_fallback"]) / r)  # Stitch.plate_l
    ports = [_via_port("P1", g["p1"], r, 0), _via_port("P2", g["p2"], r, 1)]
    stitches = []
    for k, xy in enumerate(g["stitch"]):
        at = (float(xy[0]), float(xy[1]))
        nodes = (ViaNode(f"S{k}", "GND", 0, at, r, 1), ViaNode(f"S{k}", "GND", 1, at, r, -1))
        stitches.append(Stitch(f"S{k}", nodes, (plate_l,), (0, 0)))
    sys = build_system(cavs, ports, stitches, g["h"])
    rows = []
    for k, f in enumerate(g["f"]):
        m00 = _mode00(f, g["eps_r"], g["tan_d"], g["d"], 2 * g["a"] * g["b"])
        rows += _entries(z_vias_direct(sys, f), refs["z"][k], m00, f"{f / 1e6:g} MHz")
    return _worst(rows)


def case_4b(refs: dict) -> tuple[float, str]:
    g = CASE_GEOMETRY["4b"]
    cav, ports = _l_shape()
    loop = np.array([1.0, -1.0])
    r2d = float((loop @ z_vias_direct(build_system([cav], ports, [], g["h"]), g["f"]) @ loop).real)
    r_dc = float(refs["r_dc"])
    return abs(r2d / r_dc - 1), f"Re(Z) at {g['f'] / 1e3:g} kHz: 2D {r2d * 1e3:.4g} mOhm vs DC {r_dc * 1e3:.4g} mOhm"


def _fasthenry(cases: list[dict], required: tuple[str, ...], l_of: Callable[[dict], float]) -> tuple[float, str]:
    got = {c["geometry"]["name"]: c for c in cases}
    missing = [n for n in required if n not in got]
    if missing:
        return math.inf, f"required FastHenry case(s) missing: {', '.join(missing)}"
    rows = []
    for name, c in got.items():
        ref = float(c["reference_h"])
        if not (math.isfinite(ref) and ref > 0):
            return math.inf, f"{name}: FastHenry reference {ref!r} is not finite and > 0"
        l2d = l_of(c)
        rows.append((abs(l2d / ref - 1), f"{name}: 2D {l2d * 1e12:.1f} pH vs FastHenry {ref * 1e12:.1f} pH"))
    return _worst(rows)


def case_5(_refs: dict) -> tuple[float, str]:
    return _fasthenry(load_cases()[PHYS_SECTION], REQUIRED_PHYS, lambda c: phys_l(c, H_FASTHENRY))


def case_5b(_refs: dict) -> tuple[float, str]:
    return _fasthenry(load_cases()["multi_pin_cases"], REQUIRED_BGAS, lambda c: bga_l(c, H_FASTHENRY))


def _path_cases(required: tuple[str, ...], tol: float, tol_mean: float | None = None) -> tuple[float, str]:
    """The worst row (path_rows) of the FastHenry path cases `required` ("path_cases"); (inf, reason) for one of them
    missing or, with tol_mean, for a mean |error| over the rows past it while every row is within tol."""
    got = {c["geometry"]["name"]: c for c in load_cases().get(PATH_SECTION, [])}
    missing = [n for n in required if n not in got]
    if missing:
        return math.inf, f"required FastHenry case(s) missing: {', '.join(missing)}"
    rows = [r for n in required for r in path_rows(got[n], H_FASTHENRY)]
    worst = _worst([(err, f"{what}: 2D {l2d * 1e12:.1f} pH vs FastHenry {ref * 1e12:.1f} pH")
                    for err, what, l2d, ref in rows])
    mean = float(np.mean([r[0] for r in rows]))
    if tol_mean is not None and worst[0] <= tol and mean > tol_mean:  # a row past the band (or NaN) fails as itself
        return math.inf, (f"mean |error| {100 * mean:.2f} % over the {len(rows)} rows of the required path cases, "
                          f"tolerance {100 * tol_mean:g} %")
    return worst


def case_9(_refs: dict) -> tuple[float, str]:
    return _path_cases(REQUIRED_PATHS, TOL["9"], TOL_MEAN["9"])


def case_9a(_refs: dict) -> tuple[float, str]:
    return _path_cases(ON_PLATE_PATHS, TOL["9a"])


def case_8(refs: dict) -> tuple[float, str]:
    g = CASE_GEOMETRY["8"]
    sys = build_system([_rect(g["a"], g["b"], g["d"], g["eps_r"], g["tan_d"], g["t_cu"])], [], [], g["h"])
    inj = sp.csc_matrix(np.c_[_square(sys, g["load"], g["load_w"]), sys.c_geom / sys.c_geom.sum()])
    decaps, refs_of = [], []
    first = 1
    for name, n, c, esr, esl, der in g["decaps"]:
        names = tuple(f"C{k}" for k in range(first, first + n))
        first += n
        decaps.append(Decap(name, n, c, esr, esl, der, "datasheet", True, names))
        refs_of += names
    kinds = [(r, "decap") for r in refs_of] + [("U1", "load"), ("U5", "vrm")]
    ports = [Port(r, kind, r, (0.0, 0.0), "F.Cu", (), (), ()) for r, kind in kinds]
    cols = [1] * len(refs_of) + [0, 1]  # injection per port: the decaps and the VRM spread, the load its square
    f = np.array(g["f"], dtype=np.float64)
    zb = np.array([z_cells_direct(sys, float(fk), inj, full_zs=False)[np.ix_(cols, cols)] for fk in f])
    vrm = Vrm(*g["vrm"], "default")
    rows = []
    for key, (esl_s, der_s) in (("nominal", (1.0, 1.0)), ("corner", tuple(g["corner"]))):
        z = z_in(zb, z_elements(f, ports, decaps, vrm, esl_s, der_s), len(refs_of))
        zr = refs[key]
        rows += [(_rel(z[k], zr[k]), (f"|Z_in| ({key}) at {f[k] / 1e6:g} MHz: 2D {abs(z[k]):.4g} ohm vs legacy "
                                      f"{abs(zr[k]):.4g} ohm")) for k in range(len(f))]
    return _worst(rows)


CASES: dict[str, Callable[[dict], tuple[float, str]]] = {
    "1": case_1, "2": case_2, "3": case_3, "4": case_4, "4b": case_4b, "5": case_5, "5b": case_5b, "8": case_8,
    "9": case_9, "9a": case_9a}


def _plain(x):
    """x as JSON gives it back (tuples as lists): for comparing CASE_GEOMETRY with the file's copy."""
    return json.loads(json.dumps(x))


def load_references() -> dict:
    """plane_cases.json's references per case (importlib.resources: source checkout and frozen sidecar alike), each
    checked to be for CASE_GEOMETRY's geometry; complex values as [re, im] pairs."""
    doc = json.loads(resources.files("emsolver.pdn").joinpath(CASES_FILE).read_text(encoding="utf-8"))
    out = {}
    for name, entry in doc["cases"].items():
        if _plain(entry["geometry"]) != _plain(CASE_GEOMETRY.get(name)):
            raise ValueError(f"case {name}: the references are for another geometry (regenerate {CASES_FILE})")
        out[name] = entry
    return out


COMPLEX_KEYS = ("z", "nominal", "corner")  # references stored as [re, im] pairs


def _parse(entry: dict) -> dict:
    """The case's reference values as arrays (complex for COMPLEX_KEYS), each finite."""
    out = {}
    for key, val in entry.items():
        if key == "geometry":
            continue
        arr = np.array(val, dtype=np.float64)
        if not np.all(np.isfinite(arr)):
            raise ValueError(f"reference {key!r} is not finite")
        if key in COMPLEX_KEYS:
            if not arr.ndim or arr.shape[-1] != 2:
                raise ValueError(f"reference {key!r} is not a list of [re, im] pairs")
            arr = arr[..., 0] + 1j * arr[..., 1]
        out[key] = arr
    return out


def _gate(order: tuple[str, ...], refs: dict) -> tuple[bool, str]:
    """(True, summary) while every case of `order` is within its tolerance (TOL), else (False, "case <n>: <reason>")
    for the first that is not, in that order. refs: plane_cases.json's entries (load_references); a case not in
    NO_FILE_REFERENCE without its entry fails. Any error while computing a case is False with the case named."""
    worst = []
    for name in order:
        try:
            entry = refs.get(name)
            if entry is None and name not in NO_FILE_REFERENCE:
                raise ValueError(f"no reference in {CASES_FILE}")
            err, detail = CASES[name](_parse(entry) if entry is not None else {})
        except Exception as e:  # noqa: BLE001 - one bad case must not crash the engine or pass silently
            return False, f"case {name}: not computable ({type(e).__name__}: {e})"
        tol = TOL[name]
        if not math.isfinite(err):
            return False, f"case {name}: {detail}"
        if err > tol:
            return False, f"case {name}: {detail} ({100 * err:.2f} %, tolerance {100 * tol:g} %)"
        worst.append((err / tol, name, err, detail))
    _, name, err, detail = max(worst)
    which = f"cases {', '.join(order)}" if len(order) > 1 else f"case {order[0]}"
    return True, (f"{which} within tolerance (reduced, h 0.5 mm); closest to its tolerance: "
                  f"case {name}, {detail} ({100 * err:.2f} %, tolerance {100 * TOL[name]:g} %)")


@functools.cache
def plane_model_validated() -> tuple[bool, str]:
    """(True, summary) while every reduced case of CASE_ORDER (spec §8's cases 1-5b and 8, and 9a, the pad on its
    plate: module docstring) is within its tolerance (TOL), else (False, "case <n>: <reason>") for the first that is
    not, in CASE_ORDER. Fails closed: an unreadable reference file, references for another geometry or not finite, a
    missing required FastHenry case, or any error while computing a case is False with the case named. Cached per
    process. Case 9 is paths_validated's."""
    try:
        refs = load_references()
    except Exception as e:  # noqa: BLE001 - fail closed on anything
        return False, f"plane-model validation references unreadable: {type(e).__name__}: {e}"
    return _gate(CASE_ORDER, refs)


@functools.cache
def paths_validated() -> tuple[bool, str]:
    """(True, summary) while case 9 (PATH_CASE_ORDER: the copper-path plan's FastHenry path cases, REQUIRED_PATHS in
    mount_l_cases.json "path_cases") is within its tolerance (TOL["9"] per row, TOL_MEAN["9"] on their mean), else
    (False, "case 9: <reason>"). Fails closed as plane_model_validated: a missing required case, a reference not
    finite and > 0, a result not finite, or any error while computing it is False with the case named. It reads no
    plane_cases.json entry. Cached per process. A run waits on it only when it has path islands or bridges (ruling
    R5.3)."""
    return _gate(PATH_CASE_ORDER, {})


# ---- fullwave_validated(): validation cases 6 and 7 as the openems job records them ---------------------------------

FW_CASES_FILE = "fw_cases.json"  # in emsolver.pdn.fullwave: validation/test_fullwave_rect.py (6), _vs_2d.py (7)
# spec §8 (R20.15): full-wave results are "validated" only while case 6 passes, on every mesh preset (Fine too).
# Case 7 (the 2D model against openEMS) is recorded with its own §6.6 verdict as the 2D model's agreement with
# full-wave (fullwave_agreement) and does not gate.
FW_REQUIRED = ("6",)
AGREEMENT_CASES = {"7_lshape": "the L-shaped plane", "7_slot": "the slotted plane"}  # case 7's boards


def fw_cases_path():
    """The full-wave validation record (package data next to the full-wave code: the frozen sidecar ships it)."""
    return resources.files("emsolver.pdn.fullwave").joinpath(FW_CASES_FILE)


def _fw_cases(preset: str) -> dict:
    """The record's case entries of a mesh preset (Fine: "cases"; the others: "presets": {name: {"cases": ...}}).
    Raises on a missing or unreadable record, or a preset not in it: KeyError with the reason for those."""
    path = fw_cases_path()
    if not path.is_file():
        raise KeyError(f"no full-wave validation record ({FW_CASES_FILE}: run the openems validation job)")
    doc = json.loads(path.read_text(encoding="utf-8"))
    if preset == "fine":
        cases = doc["cases"]
    else:
        entry = (doc.get("presets") or {}).get(preset)
        if entry is None:
            raise KeyError(f"not recorded in {FW_CASES_FILE} (run the openems validation job)")
        cases = entry["cases"]
    if not isinstance(cases, dict) or not all(isinstance(c, dict) for c in cases.values()):
        raise ValueError("'cases' is not an object of case records")
    return cases


def fullwave_validated(preset: str = "fine") -> tuple[bool, str]:
    """(True, summary) while the full-wave validation record (fw_cases_path: validation case 6, the openEMS full check
    of a 20 x 20 mm plane pair against the analytic cavity, as the openems validation job last wrote it) holds, for
    the mesh preset `preset`: case 6 recorded and passed (FW_REQUIRED, spec §8, R20.15). Case 7 (the 2D model against
    openEMS on an L-shape and a slotted plane) does not gate: fullwave_agreement reports it. Fine (the default) reads
    the record's "cases", Standard and Fast their own entry, "presets": {name: {"cases": ...}}, their reasons
    prefixed "<preset> mesh preset: ". Fails closed: no record, an unreadable one, a preset not recorded, case 6 not in
    it or not passed (its "passed" must be true), or an unknown preset gives (False, reason). Not cached: the job may
    rewrite the record while the engine runs, and reading it is cheap."""
    if preset not in PRESET_NAMES:
        return False, f"unknown mesh preset {preset!r}: one of {', '.join(PRESET_NAMES)}"
    fine = preset == "fine"
    pre = "" if fine else f"{preset} mesh preset: "
    try:
        cases = _fw_cases(preset)
    except KeyError as e:
        return False, pre + str(e.args[0])
    except Exception as e:  # noqa: BLE001 - fail closed on anything
        return False, f"{pre}full-wave validation record unreadable: {type(e).__name__}: {e}"
    for name in FW_REQUIRED:
        if name not in cases:
            return False, f"{pre}case {name}: not recorded in {FW_CASES_FILE}"
        c = cases[name]
        if c.get("passed") is not True:
            why = c.get("why") or _fw_why(c)
            return False, f"{pre}case {name}: failed" + (f" ({why})" if why else "")
    on = "" if fine else f" on the {preset} mesh preset"
    c = cases[FW_REQUIRED[0]]
    built = str(c["openems"]) if c.get("openems") else "version not recorded"
    try:
        row = f": case {FW_REQUIRED[0]} {float(c['max_db']):.2f} dB off the peaks (tolerance {float(c['db_tol']):g} dB)"
    except (KeyError, TypeError, ValueError):
        row = ""
    return True, f"full-wave case {', '.join(FW_REQUIRED)} passes{on} (openEMS {built}){row}"


def fullwave_agreement(preset: str = "fine") -> list[dict]:
    """The 2D model's agreement with full-wave on a mesh preset: one row per recorded case 7 entry (AGREEMENT_CASES,
    in that order): {"case", "passed" (its §6.6 verdict), "resonance_pct" (the largest |difference| of its resonances
    that have a partner, signed, in %; None when none), "unpartnered" (a resonance has no partner), "max_db" (|Z| off the
    resonances), "peak_tol", "db_tol"}. Informational (R20.15): [] for an unknown preset, a missing, unreadable or
    malformed record, or a preset without case 7; it never raises."""
    if preset not in PRESET_NAMES:
        return []
    try:
        cases = _fw_cases(preset)
    except Exception:  # noqa: BLE001 - informational only
        return []
    rows = []
    for name in AGREEMENT_CASES:
        c = cases.get(name)
        if not isinstance(c, dict):
            continue
        try:
            peaks = c.get("peaks") or []
            diffs = [float(p[2]) for p in peaks if p[0] is not None and p[1] is not None and p[2] is not None]
            rows.append({"case": name, "passed": c.get("passed") is True,
                         "resonance_pct": 100 * max(diffs, key=abs) if diffs else None,
                         "unpartnered": len(diffs) < len(peaks), "max_db": float(c["max_db"]),
                         "peak_tol": float(c["peak_tol"]), "db_tol": float(c["db_tol"])})
        except (KeyError, TypeError, ValueError, IndexError):
            continue
    return rows


def agreement_line(row: dict) -> str:
    """One row of fullwave_agreement as a line: "2D vs full-wave on <case>: resonance <x> %, |Z| <y> dB, within / outside
    the 3 % / 2 dB limits" (outside when its verdict failed or a resonance has no partner)."""
    x = row["resonance_pct"]
    res = "no resonance" if x is None else f"{x:+.1f} %"
    if row["unpartnered"]:
        res += " (a resonance has no partner)"
    within = "within" if row["passed"] and not row["unpartnered"] else "outside"
    return (f"2D vs full-wave on {AGREEMENT_CASES[row['case']]}: resonance {res}, |Z| {row['max_db']:.2f} dB, "
            f"{within} the {row['peak_tol'] * 100:g} % / {row['db_tol']:g} dB limits")


def _fw_why(c: dict) -> str:
    """What a failed case's own numbers say failed: each resonance past its peak_tol or without a partner, and |Z|
    off the resonances past db_tol ("" when the record holds neither)."""
    def ghz(x) -> str:
        return f"{float(x) / 1e9:.3g} GHz"

    out = []
    try:
        tol = float(c.get("peak_tol", math.inf))
        for a, b, r in c.get("peaks") or []:
            if a is None:
                out.append(f"a full-wave resonance at {ghz(b)} with no partner in the reference")
            elif b is None or r is None:
                out.append(f"the resonance at {ghz(a)} with no full-wave partner")
            elif abs(float(r)) > tol:
                out.append(f"the resonance at {ghz(a)} {float(r) * 100:+.1f} % (limit {tol * 100:g} %)")
        db, db_tol = float(c.get("max_db", 0.0)), float(c.get("db_tol", math.inf))
        if db > db_tol:
            out.append(f"|Z| {db:.1f} dB off the resonances at {ghz(c.get('at_hz', math.nan))} (limit {db_tol:g} dB)")
    except (TypeError, ValueError):
        return "its record is malformed"
    return "; ".join(out)
