"""The local gate's scoring (plate-field-solve plan Task 7; design 2026-12-23-plate-field-solve §8.3 to §8.6; rulings
R4.17, R7.1 to R7.5): each case of CASES scored as one row of engine/src/emsolver/pdn/local_cases.json, which
validation/make_local_cases.py writes and the engine's gate (local.correct.local_validated) reads.

The cases (CASES, case name to kind, in the record's order; rulings R4.17, R7.5):
- multi_pin, not held out: the family decks the field gate passes (validation/test_local_cases.py GATED_FAMILY: the
  family's other decks are reference-limited, R4.9, R4.14) and the solver studies' four cases in their place
  (tools/fasthenry/solver_study.py STUDY_CASES); held out: the conforming redrawings of local_p2_gap0p1, local_p2_gap0p4
  and local_p6 (<name>_c, solver_study GATE_CASES) and the three synthetic window decks (validation/local_boards.py);
  Kria: J_SOM240_1's window (local_kria_j_som240_1);
- two_pad, not held out: the conforming redrawings of the body decks (make_cases LOCAL_BODY, <name>_c); held out: the
  conforming body held-outs. Its Kria window, local_kria_c115, has no FastHenry value (ruling R2b.2): no row, so the
  kind fails closed on its required case (ruling R7.3).

Each case's problem is built as a plane run builds its own (the Task 5 carry: the run's configuration). Its cavities
are find_cavities' with the run's fringing (cavities.FRINGING), not the path decks' harness's fringing off
(validated._path_ports: FastHenry's plates end where they are drawn), so every 2D number below is the one a run
computes; the field solve reads no cavity outline (peec: copper, barrels and shorts alone). Its port is the kept port
as the run classifies it (find_islands on its ports and far shorts, then find_reliefs and find_plate_pads).
- A path deck (a family deck of mount_l_cases.json, a study or gate case of solver_study.py): validated.path_board, rail
  VDD over GND, its ports in its order (connection "path" where on an island), its far shorts (validated._path_short),
  mesh h validated.H_FASTHENRY; solved whole by window.whole_board with its far shorts and its body strip where it
  draws one (as validation/solver_study.board).
- A synthetic window deck: its local_boards board and far short, its port find_ports'; solved whole alike.
- The Kria window: the SOM_5V0 rail of examples/kria-k26 as plane/run.py _build builds it up to its mesh h (find_ports
  with the rail's decaps, run._paths with its path gate not started, the fallback ports to "vias", auto_h_of at the
  default sweep's top), J_SOM240_1's port; its deck is its window W itself.

A row (row()): the gate's keys (local.correct module docstring) and the scoring's own.
- fasthenry_h, reference, flags: reference(): a family deck's value by deck_references.reference (its _fine deck's
  where that moved FastHenry by more than FINE_MOVE); a study case's Richardson extrapolation of its three conforming
  levels; a gate case's extrapolation (solver_study.gate: three levels by Richardson, two with order 1 assumed), or,
  where its levels give only a bracket, its finest level, the bracket and "reference not converged" recorded (ruling
  R7.1); a window deck's single level (the window writer's lattice), not extrapolated.
- field_h: L_field of the deck solved whole at its grid_pitch (a Kria row: of W). field_error = field_h / fasthenry_h
  - 1 (null on a Kria row: its deck is W, field_h is the corrected value).
- l2d_h: the deck's own 2D (l2d_whole: validated.chain_z of the board, its ports and far shorts at F_FASTHENRY and h,
  each port's branch the path decks' (_deck_branch: no body strip) for multi_pin, the run's (the body strip) for
  two_pad, its first port's L); a Kria row: L_2D(W).
- dl_h = field_w_h - l2d_w_h: L_field(W) - L_2D(W), W window.window_board's (body where two_pad, the run's islands),
  its field solve at grid_pitch, its 2D local.correct.l2d at h_W = min(h, H_W_MAX_M): local.correct.solve_window's
  pieces (test_local_cases_json_no_drift reads the two through solve_window too).
- corrected_h = l2d_h + dl_h; error = corrected_h / fasthenry_h - 1.
- conv (design §8.5): |ΔL(variant) - ΔL| / L_2D(W) for g to g / 2 (W's field solve at half its pitch), m to 1.5 m (W
  with 1.5 times its margin), R_RET to 1.5 R_RET (W with r_ret 1.5 R_RET_M) and h_W to h_W / 2 (W's 2D); conv_dl_h
  each variant's ΔL.
- layers, d_m: the envelope's own measures of W (len(wspec.layers), local.correct.separations); min_feature_m
  (local.correct.smallest_feature), g_m (peec.grid_pitch), cells (peec.cells at g_m) of W.
- field_solves: every field solve of the row (what, the window's digest local.window.window_digest, g_m, cells, L):
  the drift test reads each L by its digest and pitch. A solve past peec.MAX_CELLS cells (the envelope's budget, which
  only a run's port is held to) or whose estimated peak passes kernels.MEM_LIMIT is solved offline for the scoring
  only, the limit lifted (to LIFT_BYTES for memory), and its row's flags say so.
- failures: what failed and why (a problem, window, solve or 2D side that raised: never raised out of row); each
  number it leaves unmeasured reads INF (error, field_error, a conv; JSON's Infinity), so the gate fails the row
  closed with that reason, and the flags say so.
- run_kind: paths.local_ports' kind of the port (the kind a run corrects it as; a family deck's two-pad part is
  scored multi_pin on its deck with no body), and the problem's own numbers (h_m, h_w_m, margin_m, r_ret_m).

Units: H, m.
"""

from __future__ import annotations

import contextlib
import functools
import importlib.util
import math
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

import local_boards
from deck_references import FINE_MOVE
from deck_references import reference as deck_reference
from emsolver.model import Board
from emsolver.pdn import mounting
from emsolver.pdn.plane import cavities as plane_cavities
from emsolver.pdn.plane import paths
from emsolver.pdn.plane.branch import port_branches
from emsolver.pdn.plane.cavities import Cavity, find_cavities
from emsolver.pdn.plane.local import correct, kernels, peec, window
from emsolver.pdn.plane.paths import (
    PathIsland,
    find_islands,
    find_plate_pads,
    find_reliefs,
)
from emsolver.pdn.plane.ports import Port, Stitch, find_ports
from emsolver.pdn.plane.validated import (
    F_FASTHENRY,
    H_FASTHENRY,
    _deck_branch,
    _path_short,
    chain_z,
    path_board,
    short_port,
)
from emsolver.project import RailSpec
from shapely.geometry import Point
from solver_study import study

ROOT = Path(__file__).resolve().parents[1]
KRIA = ROOT / "examples" / "kria-k26"
MM = 1e-3
LIFT_BYTES = 12e9  # the most a scoring solve may take with MEM_LIMIT lifted (this machine: 15 GB, 4 cores)
VARIANT = 1.5  # §8.5: m and R_RET each grown by half
INF = float("inf")  # a number a failed solve leaves unmeasured (row: it fails its row closed)
CONV = {"g": "g to g / 2", "m": "m to 1.5 m", "r_ret": "R_RET to 1.5 R_RET", "h_w": "h_W to h_W / 2"}  # §8.5

DOC = mounting.load_cases()
REFS = {c["geometry"]["name"]: c for key in ("path_cases", "local_cases") for c in DOC.get(key, [])}

# The family decks the field gate passes (validation/test_local_cases.py GATED_FAMILY, ruling R4.9), in its order
FAMILY = ("path_mixed_rail_spokes_far", "path_rail_spokes_far_in_fill", "path_plate_pad_p112", "path_plate_pad_p2",
          "path_on_plate_gnd_vias", "path_on_plate_via_in_pad")
# The synthetic window decks, solved whole: their board's builder and the part scored
SYNTHETIC = {"local_qfn16_ep": (local_boards.qfn16_board, "U1"),
             "local_th_connector": (local_boards.th_connector_board, "J1"),
             "local_three_pad_via_in2": (local_boards.three_pad_board, "U2")}
KRIA_PORTS = {"local_kria_j_som240_1": ("SOM_5V0", "J_SOM240_1")}  # local_kria_c115: no reference (ruling R2b.2)
_GATE_MULTI = ("local_p2_gap0p1_c", "local_p2_gap0p4_c", "local_p6_c")
_GATE_BODY = ("path_plate_pad_p4_via_in2_body_c", "path_plate_pad_p112_body_c", "path_plate_pad_p2_body_c",
              "path_plate_pad_p3_body_c", "path_plate_pad_p4_body_c", "path_mixed_rail_spokes_body_c",
              "local_p2_gap0p1_body_c", "local_p2_gap0p4_body_c", "local_p6_body_c", "local_0402_relief_body_c")

CASES: dict[str, str] = {
    **dict.fromkeys(FAMILY, "multi_pin"), **dict.fromkeys(study.STUDY_CASES, "multi_pin"),
    **dict.fromkeys(_GATE_MULTI, "multi_pin"), **dict.fromkeys(SYNTHETIC, "multi_pin"),
    **dict.fromkeys(KRIA_PORTS, "multi_pin"), **dict.fromkeys(_GATE_BODY, "two_pad"),
}


HELD_OUT = frozenset(c["name"] for c in study.mc.LOCAL_HELD_OUT)  # this plan's held-out decks (design §8.4)


def held_out(name: str) -> bool:
    """Whether case `name` is a held-out deck of this plan (design §8.4; make_cases LOCAL_HELD_OUT): one of them or
    its conforming redrawing (a gate case, <name>_c, ruling R4.17). The family decks the copper-path plan held out (H1
    to H3) are this plan's family (Task 4), and the study and Kria cases are not held out."""
    return study.GATE_BASE.get(name, name) in HELD_OUT


# ---- the references -----------------------------------------------------------------------------------------------

@functools.cache
def _study_doc() -> dict:
    return study.recorded()


def _ph(v: float) -> float:
    return float(v) * 1e-12


def reference(name: str) -> dict:
    """FastHenry's value of case `name` (H) and how it is read (module docstring): {reference, fasthenry_h, levels_h
    (coarsest first, or None), levels_mm, order, order_assumed, bracket_h (or None), flags}."""
    out = {"levels_h": None, "levels_mm": None, "order": None, "order_assumed": None, "bracket_h": None, "flags": []}
    if name in FAMILY:
        value, deck = deck_reference({n: c["reference_h"] for n, c in REFS.items()
                                      if c.get("reference_h") is not None}, name)
        return {**out, "fasthenry_h": float(value),
                "reference": f"FastHenry on the family deck {deck} (deck_references.reference: a _fine deck's value "
                             f"where it moved FastHenry by more than {100 * FINE_MOVE:g} %)"}
    if name in study.STUDY_CASES:
        r = study.verdict(_study_doc())[name]["fasthenry"]
        assert r is not None and r["value"] is not None, name
        return {**out, "fasthenry_h": _ph(r["value"]), "levels_h": [_ph(v) for v in r["levels"]],
                "levels_mm": list(study.CONFORMING_MM), "order": r["order"], "order_assumed": False,
                "reference": f"FastHenry extrapolated (Richardson, observed order {r['order']:.2f}) from its conforming "
                             f"decks at {', '.join(f'{v:g}' for v in study.CONFORMING_MM)} mm (solver study "
                             f"{study.STUDY_OF[name]}, tools/fasthenry/solver_study.json)"}
    if name in study.GATE_CASES:
        r = study.gate(_study_doc())[name]
        levels = list(study.GATE_LEVELS[name])
        assert None not in r["levels"], name
        out.update(levels_h=[_ph(v) for v in r["levels"]], levels_mm=levels, order=r["order"],
                   order_assumed=r["order_assumed"])
        at = ", ".join(f"{v:g}" for v in levels)
        if r["value"] is None:
            lo, hi = r["bracket"]
            order = "undefined" if r["order"] is None else f"{r['order']:.2f}"
            return {**out, "fasthenry_h": _ph(r["levels"][-1]), "bracket_h": [_ph(lo), _ph(hi)],
                    "reference": f"FastHenry's finest conforming level ({levels[-1]:g} mm) of its decks at {at} mm "
                                 "(ruling R7.1: its levels give only a bracket)",
                    "flags": [(f"reference not converged: FastHenry's levels give the bracket {lo:.2f} to {hi:.2f} pH "
                               f"(observed order {order}, outside {study.ORDER_RANGE[0]:g} to "
                               f"{study.ORDER_RANGE[1]:g}); its finest level, {r['levels'][-1]:.2f} pH, is the "
                               "reference (ruling R7.1)")]}
        how = ("order 1 assumed: two levels" if r["order_assumed"]
               else f"Richardson, observed order {r['order']:.2f}")
        flags = ["FastHenry's order 1 assumed (two levels; the solver studies measured 0.87 to 1.21)"] \
            if r["order_assumed"] else []
        return {**out, "fasthenry_h": _ph(r["value"]), "flags": flags,
                "reference": f"FastHenry extrapolated ({how}) from its conforming decks at {at} mm "
                             "(ruling R4.17, tools/fasthenry/solver_study.json)"}
    value = REFS[name]["reference_h"]
    assert value is not None and value > 0, name
    return {**out, "fasthenry_h": float(value),
            "reference": f"FastHenry on the window deck {name} (mount_l_cases.json: one level, the window writer's "
                         "0.05 mm lattice)",
            "flags": ["single FastHenry level (the window writer's 0.05 mm lattice), not extrapolated"]}


# ---- the problems -------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Problem:
    """A case as the plane run builds it (module docstring)."""
    board: Board
    spec: RailSpec
    cavities: list[Cavity]
    port: Port  # the port scored, as the run classifies it
    ports: list[Port]  # the 2D chain's ports (the port scored first); [] on a Kria row
    shorts: list[Port]  # the deck's far shorts (validated.short_port); [] on a Kria row
    stitches: list[Stitch]
    islands: list[PathIsland]
    h: float  # the run's mesh h
    whole: tuple | None  # (window Board, WindowSpec) of the deck solved whole; None on a Kria row


def _classified(board: Board, spec: RailSpec, cavs: list[Cavity], ports: list[Port], shorts: list[Port]
                ) -> tuple[list[Port], list[PathIsland]]:
    """The ports as the run classifies them, with their islands: find_islands on the ports and the far shorts, a port
    on an island "path", then find_reliefs and find_plate_pads (classifiers: no node or branch changes)."""
    islands, _ = find_islands(board, spec, cavs, [*ports, *shorts])
    on = {name for isl in islands for name in isl.ports}
    ports = [replace(p, connection="path") if p.name in on else p for p in ports]
    ports, _ = find_reliefs(board, spec, cavs, ports, islands)
    ports, _ = find_plate_pads(board, spec, cavs, ports)
    return ports, islands


def _wshort(s: Port) -> window.Short:
    node = s.nodes[0]
    return window.Short(node.xy, node.cavity, node.r)


def _path_problem(name: str, body: bool) -> Problem:
    case = REFS[name] if name in FAMILY else {"geometry": study.CASES[name]}
    geo = case["geometry"]
    board = path_board(case)
    roles = geo["roles"]
    spec = RailSpec("VDD", 1.0, roles.get("vrm", ""), [], port_ref="S0")
    cavs, _ = find_cavities(board, "VDD", "GND")  # the run's fringing (cavities.FRINGING)
    found, stitches, notes = find_ports(board, spec, cavs, list(roles.get("decaps", ())))
    by_name = {p.name: p for p in found}
    names = [p[0] for p in geo["ports"]]
    if sorted(by_name) != sorted(names):
        raise ValueError(f"{name}: ports {sorted(by_name)}, expected {names} ({notes})")
    shorts = [_path_short(cavs, k, s) for k, s in enumerate(geo["shorts"])]
    ports, islands = _classified(board, spec, cavs, [by_name[n] for n in names], shorts)
    whole = window.whole_board(board, spec, cavs, ports[0], body, tuple(_wshort(s) for s in shorts))
    return Problem(board, spec, cavs, ports[0], ports, shorts, stitches, islands, H_FASTHENRY, whole)


def _synthetic_problem(name: str, body: bool) -> Problem:
    make, ref = SYNTHETIC[name]
    board, spec, given = make()
    cavs, _ = find_cavities(board, spec.net, spec.ref_net)  # the run's fringing
    drawn, _ = find_cavities(board, spec.net, spec.ref_net, fringing=False)  # the builder's (its short's index)
    by = {c.index: c for c in drawn}
    shorts = []
    for k, s in enumerate(given):
        layers = {by[s.cavity].upper, by[s.cavity].lower}
        cav = next(c for c in cavs if {c.upper, c.lower} == layers and c.poly.covers(Point(s.xy)))
        shorts.append(short_port(k, window.Short(s.xy, cav.index, s.r)))
    found, stitches, notes = find_ports(board, spec, cavs, [])
    if ref not in {p.name for p in found}:
        raise ValueError(f"{name}: no port {ref} ({notes})")
    found = sorted(found, key=lambda p: p.name != ref)  # the port scored first
    ports, islands = _classified(board, spec, cavs, found, shorts)
    assert ports[0].name == ref, (name, [q.name for q in ports])
    whole = window.whole_board(board, spec, cavs, ports[0], body, tuple(_wshort(s) for s in shorts))
    return Problem(board, spec, cavs, ports[0], ports, shorts, stitches, islands, H_FASTHENRY, whole)


@contextlib.contextmanager
def _no_path_gate(run) -> Iterator[None]:
    start = run.start
    run.start = lambda fn: None
    try:
        yield
    finally:
        run.start = start


@functools.cache
def _kria_rail(net: str):
    """(board, spec, cavities, ports, stitches, islands, h) of a Kria rail as plane/run.py _build builds them up to its
    mesh h, its path gate (paths_validated, started beside the build) not started."""
    from emsolver.io.kicad import load_kicad_pcb
    from emsolver.pdn.plane import run
    from emsolver.pdn.plane.mesh import auto_h_of
    from emsolver.pipeline import pdn_models
    from emsolver.project import load_project

    spec_ = importlib.util.spec_from_file_location("kria_unpack", KRIA / "unpack.py")
    unpack = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(unpack)
    board = load_kicad_pcb(unpack.ensure_board())
    spec = next(s for s in load_project(KRIA / "kria-k26.project.toml").rails if s.net == net)
    decaps, _, _, _ = pdn_models(board, spec)
    cavs, _ = find_cavities(board, spec.net, spec.ref_net)
    ports, stitches, notes = find_ports(board, spec, cavs, [ref for d in decaps for ref in d.refs])
    with _no_path_gate(run):
        ports, islands, _, _, _ = run._paths(board, spec, cavs, ports, stitches, notes)
    branches = [port_branches(board, p, spec.net, spec.ref_net, cavs) for p in ports]
    ports = [replace(p, connection="vias") if p.nodes and p.connection == "path" and b is not None and b.fallback
             else p for p, b in zip(ports, branches)]
    h = auto_h_of(cavs, ports, stitches, float(run.default_grid().max()), islands).h
    return board, spec, cavs, ports, stitches, islands, h


def _kria_problem(name: str) -> Problem:
    net, ref = KRIA_PORTS[name]
    board, spec, cavs, ports, stitches, islands, h = _kria_rail(net)
    port = next(p for p in ports if p.name == ref)
    return Problem(board, spec, cavs, port, [], [], stitches, islands, h, None)


@functools.cache
def problem(name: str) -> Problem:
    """Case `name`'s problem as the plane run builds it (module docstring)."""
    body = CASES[name] == "two_pad"
    if name in KRIA_PORTS:
        return _kria_problem(name)
    if name in SYNTHETIC:
        return _synthetic_problem(name, body)
    return _path_problem(name, body)


def run_kind(name: str) -> str | None:
    """paths.local_ports' kind of the case's port: the kind a run would correct it as (None: not in the set)."""
    p = problem(name)
    ports = p.ports or _kria_rail(KRIA_PORTS[name][0])[3]
    return paths.local_ports(p.board, p.spec, p.cavities, ports).get(p.port.name)


def l2d_whole(name: str) -> float | None:
    """The deck's own 2D L (H): validated.chain_z of its board, its ports and far shorts at F_FASTHENRY and the deck's
    h, each port's branch the path decks' (_deck_branch) for multi_pin and the run's (the body strip) for two_pad, its
    first port's (the port scored); None on a Kria row (its deck is W: L_2D(W))."""
    p = problem(name)
    if p.whole is None:
        return None
    branch = (lambda br: br) if CASES[name] == "two_pad" else _deck_branch
    z, _ = chain_z(p.board, p.spec, p.cavities, p.ports, p.shorts, p.stitches, p.islands, [F_FASTHENRY], p.h, branch)
    return float(z[0, 0, 0].imag / (2 * math.pi * F_FASTHENRY))


def solve_window(name: str):
    """local.correct.solve_window on the case's port, as the plane run calls it: (L_field, L_2D, window Board,
    WindowSpec)."""
    p = problem(name)
    return correct.solve_window(p.board, p.spec, p.cavities, p.port, kind=CASES[name], h=p.h, islands=p.islands)


# ---- a row --------------------------------------------------------------------------------------------------------

@contextlib.contextmanager
def _mem_limit(limit: float) -> Iterator[None]:
    was = kernels.MEM_LIMIT
    kernels.MEM_LIMIT = limit
    try:
        yield
    finally:
        kernels.MEM_LIMIT = was


class _Row:
    """One row's field solves and 2D sides, each window's solved once (by its digest and pitch, h_W), and what failed:
    a solve, a 2D side or a window that raises is recorded by attempt (its reason, under what), not raised."""

    def __init__(self, name: str):
        self.name = name
        self.body = CASES[name] == "two_pad"
        self.flags: list[str] = []
        self.solves: list[dict] = []
        self.failures: dict[str, str] = {}
        self._field: dict = {}
        self._l2d: dict = {}

    def attempt(self, what: str, fn):
        """fn() or, where it raises (a window refused, a solve that does not converge, a 2D side that leaves the port
        out), None with the reason recorded under `what`."""
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 -- a row records what failed, whatever it is, and fails closed
            self.failures[what] = f"{type(e).__name__}: {e}"
            self.flags.append(f"{what} failed ({type(e).__name__}: {e})")
            return None

    def field(self, wb: Board, ws: window.WindowSpec, g: float, what: str) -> float:
        key = (window.window_digest(wb, ws), g)
        n = peec.cells(wb, ws, g)
        if key not in self._field:
            est = peec.peak_bytes(wb, ws, g)
            if est > LIFT_BYTES:
                raise ValueError(f"estimated peak {est / 1e9:.1f} GB passes LIFT_BYTES {LIFT_BYTES / 1e9:g} GB")
            if n > peec.MAX_CELLS:
                self.flags.append(f"{what}: {n} cells, past MAX_CELLS {peec.MAX_CELLS}: solved offline with the limit "
                                  "lifted for the scoring only")
            if est > kernels.MEM_LIMIT:
                self.flags.append(f"{what}: estimated peak {est / 1e9:.2f} GB, past MEM_LIMIT "
                                  f"{kernels.MEM_LIMIT / 1e9:g} GB: solved offline with the limit lifted to "
                                  f"{LIFT_BYTES / 1e9:g} GB for the scoring only")
            try:
                with _mem_limit(LIFT_BYTES if est > kernels.MEM_LIMIT else kernels.MEM_LIMIT):
                    self._field[key] = float(peec.field_l(wb, ws, g))
            except Exception as e:  # recorded (the drift test raises it again from the record), then raised
                self.solves.append({"what": what, "digest": key[0], "g_m": g, "cells": n, "l_h": None,
                                    "error_type": type(e).__name__, "error": str(e)})
                raise
        self.solves.append({"what": what, "digest": key[0], "g_m": g, "cells": n, "l_h": self._field[key]})
        return self._field[key]

    def l2d(self, wb: Board, ws: window.WindowSpec, h_w: float) -> float:
        key = (window.window_digest(wb, ws), h_w)
        if key not in self._l2d:
            self._l2d[key] = float(correct.l2d(wb, ws, h_w, self.body))
        return self._l2d[key]

    def window(self, p: Problem, what: str, **kw) -> tuple[Board, window.WindowSpec, float] | None:
        """(window Board, WindowSpec, its grid_pitch) of the port's window with window_board's keywords kw; None where
        it is refused (attempt)."""
        def build():
            wb, ws = window.window_board(p.board, p.spec, p.cavities, p.port, self.body, islands=p.islands, **kw)
            g = peec.grid_pitch(wb, ws)
            if g is None:
                raise ValueError("no pitch: a copper feature or gap below 2 G_MIN_M")
            return wb, ws, g
        return self.attempt(what, build)

    def delta(self, p: Problem, what: str, **kw) -> float | None:
        """ΔL of the port's window with window_board's keywords kw at its grid_pitch and h_W; None where it fails."""
        got = self.window(p, what, **kw)
        if got is None:
            return None
        wb, ws, g = got
        lf = self.attempt(f"{what}: its field solve", lambda: self.field(wb, ws, g, what))
        l2 = self.attempt(f"{what}: its 2D side", lambda: self.l2d(wb, ws, min(p.h, correct.H_W_MAX_M)))
        return None if lf is None or l2 is None else lf - l2


def _ratio(a: float | None, b: float | None) -> float:
    """a / b - 1, or INF where either is missing (a failed solve fails its row closed)."""
    return INF if a is None or b is None else a / b - 1


def row(name: str) -> dict:
    """Case `name`'s row of local_cases.json (module docstring). Where a solve, a 2D side or a window fails (_Row.
    attempt), its row keeps the reason (failures, flags) and the numbers it rests on read INF (error, field_error,
    conv; JSON's Infinity, which json reads back as inf), so the gate fails the row closed with its reason."""
    kind = CASES[name]
    ref = reference(name)
    r = _Row(name)
    r.flags.extend(ref["flags"])
    kria = name in correct.KRIA_CASES
    p = r.attempt("the case's problem", lambda: problem(name))
    h_w = None if p is None else float(min(p.h, correct.H_W_MAX_M))
    field_h = l2d_h = None
    if p is not None and p.whole is not None:
        wbw, wsw = p.whole
        field_h = r.attempt("the deck solved whole", lambda: r.field(wbw, wsw, peec.grid_pitch(wbw, wsw),
                                                                     "the deck solved whole"))
        l2d_h = r.attempt("the deck's own 2D", lambda: l2d_whole(name))
    base = None if p is None else r.window(p, "W")
    lf = l2 = dl = None
    variants: dict[str, float | None] = dict.fromkeys(CONV)
    measures: dict = {"layers": None, "d_m": None, "min_feature_m": None, "g_m": None, "cells": None,
                      "margin_m": None, "r_ret_m": None, "bbox_m": None}
    if base is not None:
        wb, ws, g = base
        cells = peec.cells(wb, ws, g)
        measures = {"layers": len(ws.layers), "d_m": correct.separations(ws),
                    "min_feature_m": r.attempt("W's smallest feature", lambda: correct.smallest_feature(wb, ws)),
                    "g_m": g, "cells": cells, "margin_m": ws.margin, "r_ret_m": ws.r_ret, "bbox_m": list(ws.bbox)}
        if cells > peec.MAX_CELLS:
            r.flags.append(f"W itself is past MAX_CELLS ({peec.MAX_CELLS}): a run refuses this port (window too large)")
        lf = r.attempt("W: its field solve", lambda: r.field(wb, ws, g, "W"))
        l2 = r.attempt("W: its 2D side", lambda: r.l2d(wb, ws, h_w))
        if lf is not None and l2 is not None:
            dl = lf - l2
            variants["m"] = r.delta(p, "W at 1.5 m", margin=VARIANT * ws.margin)
            variants["r_ret"] = r.delta(p, "W at 1.5 R_RET", r_ret=VARIANT * window.R_RET_M)
            lf_g = r.attempt("W at g / 2: its field solve", lambda: r.field(wb, ws, g / 2, "W at g / 2"))
            variants["g"] = None if lf_g is None else lf_g - l2
            l2_h = r.attempt("W at h_W / 2: its 2D side", lambda: r.l2d(wb, ws, h_w / 2))
            variants["h_w"] = None if l2_h is None else lf - l2_h
    if kria:  # its deck is W
        field_h, l2d_h = lf, l2
        r.flags.append("Kria window: its deck is W itself, so the corrected value is L_field(W) (field_error null)")
    corrected = None if l2d_h is None or dl is None else l2d_h + dl
    fh = ref["fasthenry_h"]
    conv = {k: INF if v is None or dl is None else abs(v - dl) / l2 for k, v in variants.items()}
    for k, what in CONV.items():
        if conv[k] == INF:
            r.flags.append(f"conv {k} not measured: ΔL under {what} could not be computed (failures); read as "
                           "infinite, which fails the row closed")
    return {
        "case": name, "kind": kind, "held_out": held_out(name), "kria": kria,
        "reference": ref["reference"], "fasthenry_h": fh,
        "field_h": field_h, "field_error": None if kria else _ratio(field_h, fh),
        "l2d_h": l2d_h, "dl_h": dl, "corrected_h": corrected, "error": _ratio(corrected, fh),
        "conv": conv, "conv_dl_h": variants,
        **{k: measures[k] for k in ("layers", "d_m", "min_feature_m", "g_m", "cells")},
        "field_w_h": lf, "l2d_w_h": l2, "h_m": None if p is None else float(p.h), "h_w_m": h_w,
        **{k: measures[k] for k in ("margin_m", "r_ret_m", "bbox_m")},
        "run_kind": None if p is None else r.attempt("the run's kind", lambda: run_kind(name)),
        "fasthenry_levels_h": ref["levels_h"], "fasthenry_levels_mm": ref["levels_mm"],
        "fasthenry_order": ref["order"], "fasthenry_order_assumed": ref["order_assumed"],
        "fasthenry_bracket_h": ref["bracket_h"], "fringing": plane_cavities.FRINGING,
        "field_solves": r.solves, "failures": r.failures, "flags": r.flags,
    }
