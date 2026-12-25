"""ΔL of a port on its plate (pdn/plane/local/correct.py; design 2026-12-23-plate-field-solve §5, §7, §8.5): the 2D side
on the window (l2d, on validated.chain_z, the path decks' chain factored out), solve_window and its cache, the
validated envelope and the recorded gate (local_validated, local_cases.json).

The boards are the FastHenry path decks (tools/fasthenry/make_cases.py) as validated.path_board builds them, or the
p2 deck's copper built here as a Board and turned about C1's centre. Coordinates in mm below, metres in the boards.
"""

from __future__ import annotations

import copy
import importlib.resources
import math
import os
import re
import sys
from dataclasses import replace

import numpy as np
import pytest
from emsolver.constants import PLATING_DEFAULT_M
from emsolver.model import (
    Board,
    CopperLayer,
    Dielectric,
    Footprint,
    Pad,
    Stackup,
    Via,
    Zone,
)
from emsolver.pdn import mounting
from emsolver.pdn.plane import cavities as cavities_module
from emsolver.pdn.plane import paths, validated
from emsolver.pdn.plane.branch import port_branches
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.local import LOCAL_SOURCES, correct, peec, window
from emsolver.pdn.plane.ports import Port, ViaNode, find_ports
from emsolver.project import RailSpec
from shapely import affinity
from shapely.geometry import Point, box

MM = 1e-3
CASES = {c["geometry"]["name"]: c for c in mounting.load_cases()["path_cases"]}
P4 = CASES["path_plate_pad_p4"]

# Step 1 of the plan's Task 5: float.hex of validated.path_l(case)[0, 0] (and of path_l_with_body for p4), printed on
# the recording machine before chain_z was factored out of _path_chain: the record. Ruling R5.1: asserted exactly only
# there (EMSOLVER_BIT_RECORD=1), at 1e-12 relative elsewhere (another BLAS or CPU kernel may move the last bits); the
# refactor's bit identity is shown on every machine against the frozen chain below.
PATH_L_HEX = {"path_plate_pad_p4": "0x1.68083a40336f9p-32", "path_mixed_rail_spokes": "0x1.65a2cd9e3c532p-32",
              "path_bridge_two_nets": "0x1.e77d9b0372907p-28", "path_on_plate_via_in_pad": "0x1.9da5b0f1c94b3p-32"}
P4_WITH_BODY_HEX = "0x1.0ef55ef6a2f08p-30"
BIT_RECORD = os.environ.get("EMSOLVER_BIT_RECORD") == "1"  # the recording machine: the literals hold to the bit


@pytest.fixture(autouse=True)
def _fresh():
    """Each test starts with no cached window solve and no cached gate (local_validated is cached per process)."""
    correct.clear_cache()
    correct.local_validated.cache_clear()
    yield
    correct.clear_cache()
    correct.local_validated.cache_clear()


def _case(name: str, **change) -> dict:
    case = copy.deepcopy(CASES[name])
    case["geometry"].update(change)
    return case


def _deck(case: dict):
    """(board, spec, cavities, ports, islands) of a path case as the plane run classifies its ports (find_reliefs)."""
    board, spec, cavs, every, _, islands = validated._path_ports(case)
    ports, _ = paths.find_reliefs(board, spec, cavs, every[:len(case["geometry"]["ports"])], islands)
    return board, spec, cavs, ports, islands


def _window(case: dict, body: bool):
    board, spec, cavs, ports, islands = _deck(case)
    return window.window_board(board, spec, cavs, ports[0], body, islands=islands)


def _fake_field(monkeypatch, value: float = 1e-9) -> list:
    """peec.field_l replaced by a constant; the list collects each call's (window Board, WindowSpec, g)."""
    calls = []

    def fake(wboard, wspec, g=None, *a, **k):
        calls.append((wboard, wspec, g))
        return value

    monkeypatch.setattr(peec, "field_l", fake)
    return calls


# ---- the 2D side --------------------------------------------------------------------------------------------------

def _path_short_21ec8ab(cavs, k: int, short: list):
    """validated._path_short as of 21ec8ab, before short_port was factored out of it (a frozen copy: do not edit)."""
    x, y, drill, la, lb = short
    xy = (x * MM, y * MM)
    cav = next(c for c in cavs if {c.upper, c.lower} == {la, lb} and c.poly.covers(Point(xy)))
    node = ViaNode(f"S{k}", "GND", cav.index, xy, drill / 2 * MM + PLATING_DEFAULT_M, 1)
    return Port(f"S{k}", "decap", f"S{k}", xy, "F.Cu", (node,), (0.0,), ())


def _path_chain_21ec8ab(case: dict, f, h: float, branch):
    """validated._path_chain's body as of 21ec8ab, before chain_z was factored out of it (a frozen copy: do not
    edit), on validated's own helpers, which the refactor left as they were."""
    v = validated
    geo = case["geometry"]
    names = [p[0] for p in geo["ports"]]
    board, spec, cavs, every, stitches, islands = v._path_ports(case)
    ports = every[:len(names)]
    bridges, _ = v.find_bridges(board, spec, cavs, every, stitches, islands)
    islands = [*islands, *bridges]
    sys = v.build_system(cavs, every, stitches, h, islands=islands)
    dl, _ = v.near_correction(sys)
    f = np.atleast_1d(np.asarray(f, dtype=np.float64))
    cols = v.port_columns(sys)
    shorted = {cols[(p.nodes[0].key, p.nodes[0].cavity)] for p in every[len(ports):]}
    keep = [j for j in range(int((sys.port_of >= 0).sum())) if j not in shorted]
    zv = np.stack([v._shorted_at(v.z_vias_direct(sys, x, dl=dl), keep) for x in f])
    cols = {k: keep.index(j) for k, j in cols.items() if j in keep}
    branches = [branch(v.port_branches(board, p, "VDD", "GND", cavs)) for p in ports]
    zb, kept, notes = v.z_board(zv, f, ports, branches, cols, islands)
    if kept != list(range(len(ports))):
        raise ValueError(f"{geo['name']}: ports {[ports[i].name for i in kept]} in Z_board, expected {names} ({notes})")
    return zb, islands


def _frozen_l(case: dict, body: bool, monkeypatch) -> np.ndarray:
    """path_l (path_l_with_body where body) of a case on the frozen chain of 21ec8ab, its shorts built as then."""
    with monkeypatch.context() as mp:
        mp.setattr(validated, "_path_short", _path_short_21ec8ab)
        zb, _ = _path_chain_21ec8ab(case, [validated.F_FASTHENRY], validated.H_FASTHENRY,
                                    (lambda br: br) if body else validated._deck_branch)
    return zb[0].imag / (2 * math.pi * validated.F_FASTHENRY)


@pytest.mark.parametrize("name, body, hexed", [*((n, False, x) for n, x in PATH_L_HEX.items()),
                                               ("path_plate_pad_p4", True, P4_WITH_BODY_HEX)])
def test_chain_refactor_is_bit_identical(monkeypatch, name, body, hexed):
    """validated.chain_z is _path_chain's body after _path_ports (and short_port _path_short's node): path_l and
    path_l_with_body read as on the frozen chain of 21ec8ab, before they were factored out, every entry to the last
    bit on whatever machine runs it (the plan's Global Constraints; ruling R5.1). The Step 1 record of [0, 0]: to the
    bit on the recording machine (EMSOLVER_BIT_RECORD=1), at 1e-12 relative elsewhere."""
    case = CASES[name]
    got = (validated.path_l_with_body if body else validated.path_l)(case)
    frozen = _frozen_l(case, body, monkeypatch)
    assert got.shape == frozen.shape and got.dtype == frozen.dtype
    assert np.array_equal(got, frozen), (got - frozen).tolist()
    want = float.fromhex(hexed)
    if BIT_RECORD:
        assert float(got[0, 0]) == want
    else:
        assert float(got[0, 0]) == pytest.approx(want, rel=1e-12, abs=0.0)


def test_short_port_is_the_path_short():
    """short_port of a Short is _path_short's port of the same far short: one via node of its barrel's radius in
    its cavity."""
    _, _, cavs, _, _ = _deck(P4)
    x, y, drill, _, _ = P4["geometry"]["shorts"][0]
    got = validated._path_short(cavs, 0, P4["geometry"]["shorts"][0])
    s = window.Short((x * MM, y * MM), 0, drill / 2 * MM + window.PLATING_DEFAULT_M)
    assert validated.short_port(0, s) == got
    assert got.nodes[0].cavity == 0 and got.nodes[0].r == s.r and got.name == "S0"


def test_l2d_uses_the_runs_cavities(monkeypatch):
    """l2d takes the window's cavities (WindowSpec.cavities: the run's, clipped to W) and finds none again."""
    wboard, wspec = _window(P4, False)
    real = cavities_module.find_cavities

    def boom(*a, **k):
        raise AssertionError("find_cavities called")

    for mod in list(sys.modules.values()):
        if getattr(mod, "find_cavities", None) is real:
            monkeypatch.setattr(mod, "find_cavities", boom)
    got = correct.l2d(wboard, wspec, correct.H_W_MAX_M, False)
    assert math.isfinite(got) and got > 0


@pytest.mark.parametrize("h, h_w", [(0.5e-3, 0.25e-3), (0.1e-3, 0.1e-3)])
def test_h_w(monkeypatch, h, h_w):
    """solve_window meshes W at h_W = min(run h, H_W_MAX_M) (§5)."""
    seen = []
    real = validated.build_system

    def spy(*a, **k):
        seen.append(a[3])
        return real(*a, **k)

    monkeypatch.setattr(validated, "build_system", spy)
    _fake_field(monkeypatch)
    board, spec, cavs, ports, islands = _deck(P4)
    correct.solve_window(board, spec, cavs, ports[0], kind="multi_pin", h=h, islands=islands)
    assert seen == [h_w]
    assert correct.H_W_MAX_M == 0.25e-3


def test_l2d_body_follows_the_run():
    """With body l2d keeps the two-pad body strip as the run carries it (port_branches' Branches.body_h, in series on
    the tie); without, the strip is out (validated._deck_branch): the two differ by body_h."""
    wboard, wspec = _window(P4, True)
    with_body = correct.l2d(wboard, wspec, correct.H_W_MAX_M, True)
    without = correct.l2d(wboard, wspec, correct.H_W_MAX_M, False)
    spec = RailSpec("VDD", 1.0, "", [], port_ref="C1")
    found, _, _ = find_ports(wboard, spec, list(wspec.cavities), ["C1"])
    br = port_branches(wboard, found[0], "VDD", "GND", list(wspec.cavities))
    assert br.body_h > 0
    assert with_body - without == pytest.approx(br.body_h, rel=1e-9)


def test_l2d_closes_the_cut_edges_with_the_ring(monkeypatch):
    """W's cut edges keep the run's edge_m (fringing), so the 2D sees them as free edges: l2d closes each cavity of W
    with the ring (WindowSpec.shorts) as the field side does, one short across the cavity at each short's barrel
    (short_port, its column shorted), and with no ring the window is an open plate pair (a capacitance at 100 MHz)."""
    seen = []
    real = validated.build_system

    def spy(cavs, ports, stitches, h, islands=()):
        seen.append(ports)
        return real(cavs, ports, stitches, h, islands=islands)

    monkeypatch.setattr(validated, "build_system", spy)
    board, spec, cavs, ports, islands = _deck(P4)
    cavs = [replace(c, edge_m=0.2 * MM) for c in cavs]  # the run's fringing, kept at W's cut edges
    wboard, wspec = window.window_board(board, spec, cavs, ports[0], False, islands=islands)
    assert len(wspec.shorts) > 20 and all(c.edge_m == 0.2 * MM for c in wspec.cavities)
    closed = correct.l2d(wboard, wspec, correct.H_W_MAX_M, False)
    (got,) = seen
    assert [p.name for p in got] == ["C1", *(f"S{k}" for k in range(len(wspec.shorts)))]
    assert [(p.nodes[0].xy, p.nodes[0].cavity, p.nodes[0].r) for p in got[1:]] == [
        (s.xy, s.cavity, s.r) for s in wspec.shorts]
    assert closed > 0
    assert correct.l2d(wboard, replace(wspec, shorts=()), correct.H_W_MAX_M, False) < 0


def _three_plates(with_in2: bool) -> dict:
    """The p2 deck with an In2 VDD plate under its In1 GND plate (with_in2) or as it is."""
    geo = CASES["path_plate_pad_p2"]["geometry"]
    zones = [*geo["zones"], ["VDD", "In2.Cu", -10, -5, 10, 5]] if with_in2 else geo["zones"]
    return _case("path_plate_pad_p2", zones=zones)


def test_l2d_takes_the_empty_cavities():
    """Ruling R1.5: WindowSpec.cavities keeps every run cavity at its index, one whose plates are not both W's layers
    empty. The 2D chain on W takes them as they are: with an In2 VDD plate below the In1 GND plate (a cavity the
    port's current does not enter, empty in W) l2d reads as without it."""
    wb3, ws3 = _window(_three_plates(True), True)
    wb2, ws2 = _window(_three_plates(False), True)
    assert len(ws3.cavities) == 2 and ws3.cavities[1].poly.is_empty and ws3.layers == ("F.Cu", "In1.Cu")
    assert correct.l2d(wb3, ws3, correct.H_W_MAX_M, True) == pytest.approx(
        correct.l2d(wb2, ws2, correct.H_W_MAX_M, True), rel=1e-9)


_FLIP = dict(zip(validated.PATH_LAYERS, reversed(validated.PATH_LAYERS)))  # F.Cu <-> B.Cu, In1.Cu <-> In2.Cu


def _flipped(case: dict) -> dict:
    """The path case turned over: each layer's copper on its mirror layer (_FLIP), so that a part on F.Cu is on B.Cu,
    its plates below the others. The stack is its own mirror (every gap and copper alike)."""
    case = copy.deepcopy(case)
    geo = case["geometry"]
    assert len(set(geo["stack"]["gaps_mm"])) == 1
    assert not (geo["steer"] or geo["tracks"] or geo.get("fill_tracks"))

    def span(a: str, b: str) -> list[str]:
        return sorted((_FLIP[a], _FLIP[b]), key=validated.PATH_LAYERS.index)

    geo["zones"] = [[net, _FLIP[layer], *xy] for net, layer, *xy in geo["zones"]]
    geo["holes"] = [[_FLIP[layer], *xy] for layer, *xy in geo["holes"]]
    geo["pads"] = [[ref, num, net, _FLIP[layer], *rest] for ref, num, net, layer, *rest in geo["pads"]]
    geo["vias"] = [[net, x, y, drill, d, *span(a, b)] for net, x, y, drill, d, a, b in geo["vias"]]
    geo["shorts"] = [[x, y, drill, *span(a, b)] for x, y, drill, a, b in geo["shorts"]]
    return case


def test_l2d_takes_the_empty_cavities_of_a_bottom_part():
    """Review M5 (ruling R1.5): a part on B.Cu, the p2 deck turned over, with an In1 VDD plate over its In2 GND plate.
    The cavity the port's current does not enter (In1 over In2, empty in W) comes before the one it does, so l2d
    numbers the held cavity 0 and the ring's shorts, at index 1 in WindowSpec.cavities, with it. It reads as without
    the In1 plate, and as the same part on F.Cu."""
    wb3, ws3 = _window(_flipped(_three_plates(True)), True)
    wb2, ws2 = _window(_flipped(_three_plates(False)), True)
    assert ws3.mount == "B.Cu" and ws3.layers == ("In2.Cu", "B.Cu")
    assert len(ws3.cavities) == 2 and ws3.cavities[0].poly.is_empty and not ws3.cavities[1].poly.is_empty
    assert ws3.shorts and {s.cavity for s in ws3.shorts} == {1}
    seen = []
    real = validated.build_system

    def spy(cavs, ports, stitches, h, islands=()):
        seen.append(([c.index for c in cavs], {p.nodes[0].cavity for p in ports[1:]}))
        return real(cavs, ports, stitches, h, islands=islands)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(validated, "build_system", spy)
        bottom = correct.l2d(wb3, ws3, correct.H_W_MAX_M, True)
    assert seen == [([0], {0})]
    assert bottom == pytest.approx(correct.l2d(wb2, ws2, correct.H_W_MAX_M, True), rel=1e-9)
    wbf, wsf = _window(_three_plates(False), True)
    assert wsf.mount == "F.Cu"
    assert bottom == pytest.approx(correct.l2d(wbf, wsf, correct.H_W_MAX_M, True), rel=1e-6)


# ---- ΔL -----------------------------------------------------------------------------------------------------------

def test_delta_l_signs_on_the_p4_deck():
    """The p4 deck's window (§2): the multi-pin correction (no body: the 2D drops the plate between the VDD pad and
    the vias) raises the port, ΔL > 0; the two-pad one (the body strip, which the 2D overstates) lowers it, ΔL < 0."""
    board, spec, cavs, ports, islands = _deck(P4)
    lf, l2, _, ws = correct.solve_window(board, spec, cavs, ports[0], kind="multi_pin", h=validated.H_FASTHENRY,
                                         islands=islands)
    assert ws.kind == "multi_pin" and ws.body is None
    print(f"p4 multi_pin: L_field {lf * 1e12:.2f} pH, L_2D {l2 * 1e12:.2f} pH, ΔL {(lf - l2) * 1e12:+.2f} pH")
    assert lf - l2 > 0
    lf, l2, _, ws = correct.solve_window(board, spec, cavs, ports[0], kind="two_pad", h=validated.H_FASTHENRY,
                                         islands=islands)
    assert ws.kind == "two_pad" and ws.body is not None
    print(f"p4 two_pad: L_field {lf * 1e12:.2f} pH, L_2D {l2 * 1e12:.2f} pH, ΔL {(lf - l2) * 1e12:+.2f} pH")
    assert lf - l2 < 0


P2_CENTRE_MM = (-2.0, 0.0)  # C1's centre on the p2 deck (its pads at x = -3 and -1 mm)


def _p2_board(turn_deg: float) -> Board:
    """The p2 deck's copper (path_plate_pad_p2, read from its geometry as validated.path_board reads it: the F.Cu VDD
    plate less its clearance hole, the In1 GND plate, C1's two rect pads, its two GND vias) as a Board, every
    coordinate turned by turn_deg (counter-clockwise in these axes) about C1's centre, each pad's angle_deg with it
    (pad_polygon turns a pad by -angle_deg), on path_board's stack."""
    geo = CASES["path_plate_pad_p2"]["geometry"]
    centre = (P2_CENTRE_MM[0] * MM, P2_CENTRE_MM[1] * MM)

    def turn(g):
        return affinity.rotate(g, turn_deg, origin=centre)

    def at(x: float, y: float) -> tuple[float, float]:
        p = turn(Point(x * MM, y * MM))
        return (p.x, p.y)

    st = geo["stack"]
    stack = Stackup([CopperLayer(n, k, st["t_mm"] * MM) for k, n in enumerate(validated.PATH_LAYERS)],
                    [Dielectric(g * MM, 4.3, 0.02) for g in st["gaps_mm"]])
    holes = {}
    for layer, *xy in geo["holes"]:
        holes.setdefault(layer, []).append(box(*(v * MM for v in xy)))
    zones, plates = [], []
    for net, layer, *xy in geo["zones"]:
        plate = box(*(v * MM for v in xy))
        plates.append(plate)
        fill = plate
        for h in holes.get(layer, ()):
            fill = fill.difference(h)
        zones.append(Zone(net, layer, validated._fractured(turn(fill))))
    pads = [Pad(ref, num, net, (layer,), "rect", at(cx, cy), (sx * MM, sy * MM), -turn_deg)
            for ref, num, net, layer, cx, cy, sx, sy in geo["pads"]]
    vias = [Via(net, at(x, y), d * MM, drill * MM, (la, lb)) for net, x, y, drill, d, la, lb in geo["vias"]]
    x0, y0, x1, y1 = plates[0].bounds
    outline = list(turn(box(x0, y0, x1, y1)).exterior.coords)[:-1]
    fps = [Footprint("C1", "", "", "F.Cu", centre, -turn_deg)]
    return Board("<p2 turned>", "0" * 64, outline, stack, ["VDD", "GND"], pads, [], [], vias, zones, fps, [])


def _turned_delta_l(turn_deg: float, kind: str) -> tuple[float, float, float, window.WindowSpec]:
    """(ΔL, L_field, L_2D, WindowSpec) of C1 on the turned p2 board, as a plane run finds its cavities (fringing as
    the run's) and its port."""
    board = _p2_board(turn_deg)
    spec = RailSpec("VDD", 1.0, "", [], port_ref="C1")
    cavs, _ = find_cavities(board, "VDD", "GND")
    ports, _, notes = find_ports(board, spec, cavs, ["C1"])
    assert [p.name for p in ports] == ["C1"] and not notes
    lf, l2, _, ws = correct.solve_window(board, spec, cavs, ports[0], kind=kind, h=validated.H_FASTHENRY)
    return lf - l2, lf, l2, ws


def test_rotated_decap():
    """Review Focus 1: a decap turned off the grid axes. The field side rasterises it, body strip included, on the
    axis-aligned grid; the 2D on its own lattice. ΔL of the two-pad correction at 90 degrees reads as at 0 within
    1e-4 relative, at 45 degrees within 3 %."""
    got = {deg: _turned_delta_l(deg, "two_pad") for deg in (0.0, 90.0, 45.0)}
    for deg, (dl, lf, l2, ws) in got.items():
        print(f"p2 turned {deg:g} deg: ΔL {dl * 1e12:+.3f} pH (L_field {lf * 1e12:.3f}, L_2D {l2 * 1e12:.3f} pH), "
              f"W {tuple(round(v * 1e3, 3) for v in ws.bbox)} mm, ratio to 0 deg {dl / got[0.0][0] - 1:+.2e}")
    base = got[0.0][0]
    assert base < 0
    assert got[90.0][0] == pytest.approx(base, rel=1e-4)
    assert got[45.0][0] == pytest.approx(base, rel=0.03)


def test_cache_reuses_the_window(monkeypatch):
    """solve_window caches by (window_digest, g, h_W, body): a second call on the same window solves nothing; a via
    moved inside W is another window."""
    calls = _fake_field(monkeypatch)
    l2d_calls = []
    real = correct.l2d
    monkeypatch.setattr(correct, "l2d", lambda *a: l2d_calls.append(a) or real(*a))
    board, spec, cavs, ports, islands = _deck(P4)
    first = correct.solve_window(board, spec, cavs, ports[0], kind="multi_pin", h=0.5e-3, islands=islands)
    again = correct.solve_window(board, spec, cavs, ports[0], kind="multi_pin", h=0.5e-3, islands=islands)
    assert len(calls) == 1 and len(l2d_calls) == 1 and first[:2] == again[:2]
    # carry (a), review M6: both sides solve the one window Board (its vias at W's edge shrunk alike) and WindowSpec
    assert l2d_calls[0][0] is calls[0][0] and l2d_calls[0][1] is calls[0][1]
    v = board.vias[0]
    moved = replace(board, vias=[replace(v, center=(v.center[0], v.center[1] - 0.05 * MM)), *board.vias[1:]])
    correct.solve_window(moved, spec, cavs, ports[0], kind="multi_pin", h=0.5e-3, islands=islands)
    assert len(calls) == 2
    correct.solve_window(board, spec, cavs, ports[0], kind="multi_pin", h=0.5e-3, islands=islands, g=0.025e-3)
    assert len(calls) == 3  # another pitch is another solve
    correct.clear_cache()
    correct.solve_window(board, spec, cavs, ports[0], kind="multi_pin", h=0.5e-3, islands=islands)
    assert len(calls) == 4
    assert correct.CACHE_SIZE == 256


def test_cache_is_bounded(monkeypatch):
    """At most CACHE_SIZE windows are kept, the least recently used dropped first."""
    calls = _fake_field(monkeypatch)
    monkeypatch.setattr(correct, "CACHE_SIZE", 2)
    monkeypatch.setattr(correct, "l2d", lambda *a: 1e-10)
    board, spec, cavs, ports, islands = _deck(P4)

    def solve(h_w):
        correct.solve_window(board, spec, cavs, ports[0], kind="multi_pin", h=0.5e-3, islands=islands, h_w=h_w)

    for h_w in (0.25e-3, 0.2e-3, 0.25e-3, 0.15e-3, 0.25e-3, 0.2e-3):
        solve(h_w)
    assert len(calls) == 4  # 0.25, 0.2, (0.25 kept), 0.15 drops 0.2, (0.25 kept), 0.2 again


# ---- the envelope -------------------------------------------------------------------------------------------------

def _row(case: str, kind: str, *, error: float = 0.02, field_error: float = 0.01, kria: bool = False,
         conv: dict | None = None) -> dict:
    """A local_cases.json row (correct.py's schema) that passes every tolerance unless told otherwise."""
    return {"case": case, "kind": kind, "held_out": False, "kria": kria, "reference": case,
            "fasthenry_h": 5e-10, "field_h": 5.05e-10, "field_error": field_error, "l2d_h": 1e-10,
            "dl_h": 4e-10, "corrected_h": 5.1e-10, "error": error,
            "conv": {"g": 0.01, "m": 0.01, "r_ret": 0.01, "h_w": 0.01, **(conv or {})},
            "layers": 2, "d_m": [0.2e-3], "min_feature_m": 0.12e-3, "g_m": 0.05e-3, "cells": 37424}


def _record(rows: list[dict], version: str | None = None, envelope: dict | None = None) -> dict:
    env = {kind: {"layers": [2, 3], "d_m": [0.1e-3, 0.4e-3]} for kind in correct.KINDS}
    return {"schema": 1, "version": correct.local_version() if version is None else version,
            "tolerances": dict(correct.TOLERANCES), "rows": rows, "envelope": env if envelope is None else envelope}


def _good() -> list[dict]:
    """A passing row of each required case of both kinds (correct.REQUIRED_CASES), the Kria windows' marked so."""
    return [_row(case, kind, kria=case.startswith("local_kria_"))
            for kind, cases in correct.REQUIRED_CASES.items() for case in cases]


def _with(rows: list[dict], case: str, **change) -> list[dict]:
    """rows with the row of `case` changed (_row's keywords; its kind and Kria mark kept)."""
    return [_row(case, r["kind"], kria=r["kria"], **change) if r["case"] == case else r for r in rows]


def _load(monkeypatch, data) -> None:
    """The gate's loader (correct.load_local_cases) returns `data`, or raises it when it is an exception; nothing
    read before is kept (the record and the gate's verdicts are cached)."""
    def load():
        if isinstance(data, Exception):
            raise data
        return copy.deepcopy(data)

    monkeypatch.setattr(correct, "load_local_cases", load)
    correct.clear_cache()
    correct.local_validated.cache_clear()


def test_envelope_reasons(monkeypatch):
    """envelope: None inside the validated envelope (§8.5), else its reason (exact copy): the layer count and every
    cavity separation of W within the recorded range of the kind, a pitch of peec.G_STEPS (its smallest copper
    feature at least 2 G_MIN_M), the cells within peec.MAX_CELLS."""
    wboard, wspec = _window(P4, False)
    _load(monkeypatch, _record([_row("a", "multi_pin")]))
    assert correct.envelope(wboard, wspec, None, "multi_pin") is None
    _load(monkeypatch, _record([_row("a", "multi_pin")], envelope={"multi_pin": {"layers": [3, 4],
                                                                                "d_m": [0.1e-3, 0.4e-3]}}))
    assert correct.envelope(wboard, wspec, None, "multi_pin") == (
        "outside the validated envelope: 2 copper layers (validated 3 to 4)")
    assert correct.envelope(wboard, wspec, None, "two_pad") == "no recorded case of the two_pad correction"
    _load(monkeypatch, _record([_row("a", "multi_pin")], envelope={"multi_pin": {"layers": [2, 3],
                                                                                "d_m": [0.1e-3, 0.15e-3]}}))
    assert correct.envelope(wboard, wspec, None, "multi_pin") == (
        "outside the validated envelope: cavity separation 0.2 mm (validated 0.1 to 0.15 mm)")
    _load(monkeypatch, _record([_row("a", "multi_pin")]))
    narrow = _case("path_plate_pad_p4", holes=[["F.Cu", -1.51, -0.51, -0.49, 0.51]])  # a 0.01 mm clearance
    nb, ns = _window(narrow, False)
    assert peec.grid_pitch(nb, ns) is None
    x = correct.smallest_feature(nb, ns)
    assert x == pytest.approx(0.01 * MM, rel=1e-3)
    assert correct.envelope(nb, ns, None, "multi_pin") == (
        f"outside the validated envelope: its smallest copper feature is {x * 1e3:.3g} mm, below 2 x 0.0125 mm")
    assert f"{x * 1e3:.3g}" == "0.01"
    monkeypatch.setattr(peec, "MAX_CELLS", 1000)
    assert correct.envelope(wboard, wspec, None, "multi_pin") == "window too large for the local solve"
    monkeypatch.setattr(peec, "MAX_CELLS", peec.cells(wboard, wspec, peec.G_DEFAULT_M))
    assert correct.envelope(wboard, wspec, None, "multi_pin") is None
    assert correct.envelope(wboard, wspec, peec.G_DEFAULT_M / 2, "multi_pin") == "window too large for the local solve"


def test_envelope_refuses_a_coarser_pitch(monkeypatch):
    """Review M2: a solve's pitch g past grid_pitch's (§8.5: the smallest copper feature at least 2 g) is out of the
    envelope, though the cells at g fit; g at or under it is in."""
    _load(monkeypatch, _record([_row("a", "multi_pin")]))
    monkeypatch.setattr(peec, "MAX_CELLS", 10**7)
    fine = _case("path_plate_pad_p4", holes=[["F.Cu", -1.56, -0.56, -0.44, 0.56]])  # a 0.06 mm clearance
    wboard, wspec = _window(fine, False)
    assert peec.grid_pitch(wboard, wspec) == 0.025e-3
    assert correct.envelope(wboard, wspec, None, "multi_pin") is None
    assert correct.envelope(wboard, wspec, 0.025e-3, "multi_pin") is None
    assert correct.envelope(wboard, wspec, 0.0125e-3, "multi_pin") is None
    assert correct.envelope(wboard, wspec, 0.05e-3, "multi_pin") == (
        "outside the validated envelope: pitch 0.05 mm, coarser than the 0.025 mm its smallest copper feature allows")


def test_one_copper_collection(monkeypatch):
    """Review M1: grid_pitch and smallest_feature test one collection of the window's copper, peec.features': each
    layer's copper of each net, the body's strip as a layer of its own."""
    wboard, wspec = _window(P4, True)
    real = peec.features
    seen = []
    monkeypatch.setattr(peec, "features", lambda wb, ws: seen.append((wb, ws)) or real(wb, ws))
    assert peec.grid_pitch(wboard, wspec) == peec.G_DEFAULT_M
    assert correct.smallest_feature(wboard, wspec) == pytest.approx(0.12 * MM, rel=1e-3)
    assert len(seen) == 2 and all(wb is wboard and ws is wspec for wb, ws in seen)
    layers = real(wboard, wspec)
    assert len(layers) == len(wspec.layers) + 1 and len(layers[-1]) == 1  # the body's strip
    assert not hasattr(correct, "_features")


def test_envelope_fails_closed_without_a_record(monkeypatch):
    wboard, wspec = _window(P4, False)
    _load(monkeypatch, FileNotFoundError("local_cases.json"))
    assert correct.envelope(wboard, wspec, None, "multi_pin") == "local_cases.json is missing"


def test_smallest_feature_of_the_p4_window():
    """The p4 window's smallest feature or gap: its 0.12 mm clearance round C1's GND pad."""
    wboard, wspec = _window(P4, False)
    assert correct.smallest_feature(wboard, wspec) == pytest.approx(0.12 * MM, rel=1e-3)


# ---- the recorded gate --------------------------------------------------------------------------------------------

def test_local_version():
    """The stamp: sha256 over the package's sources (LOCAL_SOURCES, read as package data) and the constants it rests
    on, paths.PATH_MODEL_VERSION among them; stable within a process, another for another PATH_MODEL_VERSION."""
    v = correct.local_version()
    assert re.fullmatch(r"[0-9a-f]{64}", v) and correct.local_version() == v
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(paths, "PATH_MODEL_VERSION", paths.PATH_MODEL_VERSION + " (changed)")
        assert correct.local_version() != v
    assert correct.local_version() == v


def _sources(tmp_path, name: str, edit=lambda f, b: b):
    """A copy of the package's sources (LOCAL_SOURCES, as read by the stamp) in tmp_path / name, with LF line ends,
    each file's bytes passed through edit(file name, bytes)."""
    root = importlib.resources.files("emsolver.pdn.plane.local")
    d = tmp_path / name
    d.mkdir()
    for f in LOCAL_SOURCES:
        (d / f).write_bytes(edit(f, root.joinpath(f).read_bytes().replace(b"\r\n", b"\n")))
    return d


def _stamp_of(sources) -> str | None:
    """local_version() with the package's sources read from the directory `sources`."""
    def files(package):
        assert package == "emsolver.pdn.plane.local"
        return sources

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(importlib.resources, "files", files)
        return correct.local_version()


def test_local_version_reads_crlf_as_lf(tmp_path):
    """Review I1: a checkout with CRLF line ends (Windows' default for text) stamps as an LF one: the stamp reads
    each source with CRLF taken as LF, so the record made on one platform holds on the other."""
    lf = _sources(tmp_path, "lf")
    crlf = _sources(tmp_path, "crlf", lambda f, b: b.replace(b"\n", b"\r\n"))
    assert all(b"\r\n" in (crlf / f).read_bytes() and b"\r\n" not in (lf / f).read_bytes() for f in LOCAL_SOURCES)
    assert _stamp_of(lf) == _stamp_of(crlf) == correct.local_version()


@pytest.mark.parametrize("source", LOCAL_SOURCES)
def test_local_version_follows_the_sources(tmp_path, source):
    """Review M4: the stamp is the sources' (the freeze after Task 7 rests on it): the same bytes give the package's
    stamp, an edit of any one source another."""
    assert _stamp_of(_sources(tmp_path, "same")) == correct.local_version()
    edited = _sources(tmp_path, "edited", lambda f, b: b + b"# edited\n" if f == source else b)
    assert _stamp_of(edited) not in (None, correct.local_version())


def test_local_validated_fails_closed(monkeypatch):
    """Review Focus 4: local_validated reads the recorded rows (local_cases.json) and fails closed, each kind on its
    own, with its reason (exact copy)."""
    def check(data, kind="multi_pin"):
        _load(monkeypatch, data)
        return correct.local_validated(kind)

    good = _good()
    assert check(_record(good)) == (True, "")
    assert check(_record(good), "two_pad") == (True, "")
    assert check(FileNotFoundError("local_cases.json")) == (False, "local_cases.json is missing")
    assert check(_record(good, version="0" * 64)) == (
        False, "local_cases.json was recorded by another version of the local solver")
    assert check(_record([r for r in good if r["kind"] == "multi_pin"]), "two_pad") == (
        False, "no recorded case of the two_pad correction")
    assert check(_record(_with(good, "local_p6_c", error=0.16))) == (
        False, "local_p6_c: corrected 2D +16.0 % vs FastHenry, tolerance 15 %")
    assert check(_record(_with(good, "local_kria_j_som240_1", error=-0.151))) == (
        False, "local_kria_j_som240_1: corrected 2D -15.1 % vs FastHenry, tolerance 15 %")
    assert check(_record(_with(good, "local_p6_c", field_error=-0.06))) == (
        False, "local_p6_c: field solve -6.0 % vs FastHenry, tolerance 5 %")
    assert check(_record(_with(good, "local_kria_j_som240_1", field_error=0.2))) == (True, "")  # Kria: no field gate
    assert check(_record(_with(good, "local_p6_c", conv={"r_ret": -0.041}))) == (
        False, "local_p6_c: ΔL moves 4.1 % of L_2D(W) under R_RET to 1.5 R_RET, tolerance 3 %")
    assert check(_record(_with(good, "local_p6_c", conv={"g": 0.031}))) == (
        False, "local_p6_c: ΔL moves 3.1 % of L_2D(W) under g to g / 2, tolerance 3 %")
    near = [_row(r["case"], r["kind"], kria=r["kria"], error=0.09 if k % 2 else -0.08) for k, r in enumerate(good)]
    assert check(_record(near)) == (False, "mean |error| 8.43 % over the 7 multi_pin cases, tolerance 8 %")
    assert check(_record(_with(good, "local_p6_c", error=float("nan")))) == (
        False, "local_p6_c: corrected 2D +nan % vs FastHenry, tolerance 15 %")
    bad_body = _with(good, "local_p6_body_c", error=0.2)
    assert check(_record(bad_body), "two_pad") == (False, "local_p6_body_c: corrected 2D +20.0 % vs FastHenry, tolerance 15 %")
    assert check(_record(bad_body), "multi_pin") == (True, "")
    assert check(_record([*good, _row("an_extra_case", "multi_pin", error=0.2)])) == (
        False, "an_extra_case: corrected 2D +20.0 % vs FastHenry, tolerance 15 %")  # a row beyond the required: gated
    assert check({"schema": 2})[0] is False
    assert check({"schema": 1, "version": correct.local_version(), "rows": [{"case": "x"}]})[1].startswith(
        "local_cases.json cannot be read: ")


def test_required_cases():
    """Ruling R5.2: the cases each kind's gate rests on (spec §8.4: the held-out decks; §8.6: the Kria windows), as
    the validation suite records them, written out in the engine (which imports nothing from tools/). Ruling R7.2:
    the held-out path decks by their conforming redrawings' names (ruling R4.17: <name>_c,
    tools/fasthenry/solver_study.py GATE_CASES), the same cases; the window decks and the Kria windows as they are."""
    assert correct.REQUIRED_CASES == {
        "multi_pin": ("local_p2_gap0p1_c", "local_p2_gap0p4_c", "local_p6_c", "local_qfn16_ep", "local_th_connector",
                      "local_three_pad_via_in2", "local_kria_j_som240_1"),
        "two_pad": ("local_p2_gap0p1_body_c", "local_p2_gap0p4_body_c", "local_p6_body_c", "local_0402_relief_body_c",
                    "local_kria_c115"),
    }
    assert set(correct.REQUIRED_CASES) == set(correct.KINDS)


@pytest.mark.parametrize("kind, case", [(k, c) for k, cases in correct.REQUIRED_CASES.items() for c in cases])
def test_local_validated_requires_its_cases(monkeypatch, kind, case):
    """Review I3, ruling R5.2: a record without a required case of a kind fails that kind closed, with its reason
    (a deck dropped by the recorder, the Kria window that §8.6 makes a precondition), the other kind as it was. A row
    of the case under the other kind does not stand for it."""
    other = next(k for k in correct.KINDS if k != kind)
    rows = [r for r in _good() if r["case"] != case]
    why = f"{case}: a required case of the {kind} correction is not recorded"
    _load(monkeypatch, _record(rows))
    assert correct.local_validated(kind) == (False, why)
    assert correct.local_validated(other) == (True, "")
    _load(monkeypatch, _record([*rows, _row(case, other, kria=case.startswith("local_kria_"))]))
    assert correct.local_validated(kind) == (False, why)
    assert correct.local_validated(other) == (True, "")


def test_kria_rows_take_a_null_field_error(monkeypatch):
    """Review M7: a Kria window has no field-solver deck of its own (§8.6), so its row's field_error may be null; on
    any other row null is not a gate row, and the record cannot be read."""
    rows = [{**r, "field_error": None} if r["kria"] else r for r in _good()]
    assert sorted(r["case"] for r in rows if r["kria"]) == ["local_kria_c115", "local_kria_j_som240_1"]
    _load(monkeypatch, _record(rows))
    assert correct.local_validated("multi_pin") == (True, "")
    assert correct.local_validated("two_pad") == (True, "")
    k = next(k for k, r in enumerate(rows) if r["case"] == "local_p6_c")
    rows[k]["field_error"] = None
    _load(monkeypatch, _record(rows))
    assert correct.local_validated("multi_pin") == (False, f"local_cases.json cannot be read: row {k} is not a gate row")
    assert correct.local_validated("two_pad") == (False, f"local_cases.json cannot be read: row {k} is not a gate row")


def test_envelope_reads_the_gates_record(monkeypatch):
    """Review M8: envelope reads the record through the gate's cache: one read for any number of envelope and
    local_validated calls. clear_cache drops it with the windows and the gate's verdicts, so that the next call reads
    the record again."""
    reads = []
    record = _record(_good())
    monkeypatch.setattr(correct, "load_local_cases", lambda: reads.append(1) or copy.deepcopy(record))
    wboard, wspec = _window(P4, False)
    assert correct.envelope(wboard, wspec, None, "multi_pin") is None
    assert correct.local_validated("multi_pin") == (True, "")
    assert correct.envelope(wboard, wspec, None, "multi_pin") is None
    assert correct.local_validated("two_pad") == (True, "")
    assert len(reads) == 1
    record["version"] = "0" * 64
    assert correct.local_validated("multi_pin") == (True, "")  # cached until cleared
    correct.clear_cache()
    assert correct.local_validated("multi_pin") == (
        False, "local_cases.json was recorded by another version of the local solver")
    assert len(reads) == 2
    record["envelope"]["multi_pin"]["layers"] = [3, 4]
    correct.clear_cache()
    assert correct.envelope(wboard, wspec, None, "multi_pin") == (
        "outside the validated envelope: 2 copper layers (validated 3 to 4)")
    assert len(reads) == 3


def test_local_validated_reads_the_package_data(monkeypatch):
    """The loader reads LOCAL_CASES_FILE among emsolver.pdn's package data: a name the package does not hold is a
    missing record."""
    monkeypatch.setattr(correct, "LOCAL_CASES_FILE", "no_such_local_cases.json")
    assert correct.local_validated("multi_pin") == (False, "local_cases.json is missing")


def test_local_validated_fails_closed_without_a_stamp(monkeypatch):
    """The stamp cannot be computed (the sources cannot be read as data, as a sidecar that does not ship them):
    nothing is corrected."""
    record = _record([_row("p4", "multi_pin")])
    _load(monkeypatch, record)

    def boom(*a, **k):
        raise OSError("no sources here")

    monkeypatch.setattr(importlib.resources, "files", boom)
    assert correct.local_version() is None
    assert correct.local_validated("multi_pin") == (
        False, "the local solver's version stamp cannot be computed: OSError: no sources here")


def test_local_validated_is_cached(monkeypatch):
    """It reads the record once per process and kind (functools.cache)."""
    reads = []
    record = _record(_good())
    monkeypatch.setattr(correct, "load_local_cases", lambda: reads.append(1) or copy.deepcopy(record))
    assert correct.local_validated("multi_pin") == (True, "")
    assert correct.local_validated("multi_pin") == (True, "")
    assert len(reads) == 1


def test_the_package_holds_the_record():
    """Task 7 recorded local_cases.json (validation/make_local_cases.py; validation/test_local_cases.py gates each
    kind's outcome): it is package data, readable as a gate record, and this local solver's (its version the stamp),
    so an edit of the local package after the scoring, which fails both kinds closed, fails here too."""
    assert correct.LOCAL_CASES_FILE == "local_cases.json"
    assert importlib.resources.files("emsolver.pdn").joinpath(correct.LOCAL_CASES_FILE).is_file()
    correct.clear_cache()
    data, why = correct._recorded()
    assert data is not None, why
    assert data["version"] == correct.local_version()
    assert {r["kind"] for r in data["rows"]} == set(correct.KINDS)


def test_local_result_fields():
    r = correct.LocalResult("C1", "two_pad", 0.0, "not corrected: why", None, None, 0.0)
    assert (r.port, r.kind, r.local_h, r.local, r.field_h, r.l2d_h, r.seconds) == (
        "C1", "two_pad", 0.0, "not corrected: why", None, None, 0.0)
    with pytest.raises(AttributeError):
        r.local_h = 1.0


# ---- the Kria rows' flag and the bridges (Task 6, pre-freeze) -------------------------------------------------------

def test_kria_cases():
    """The Kria windows (spec §8.6) written out in the engine: a gate row is a Kria row exactly where its case is one
    of them."""
    assert correct.KRIA_CASES == ("local_kria_j_som240_1", "local_kria_c115")
    assert {c for cases in correct.REQUIRED_CASES.values() for c in cases if c.startswith("local_kria_")} == set(
        correct.KRIA_CASES)


@pytest.mark.parametrize("case, kria", [("local_p6_c", True), ("local_kria_c115", False)])
def test_a_rows_kria_flag_follows_kria_cases(monkeypatch, case, kria):
    """Task 5 re-review: the gate trusted a row's own `kria` flag, so a held-out deck marked kria with a null
    field_error skipped its field gate. A row whose flag disagrees with KRIA_CASES makes the record unreadable: both
    kinds fail closed, as any malformed record."""
    rows = [{**r, "kria": kria, "field_error": None if kria else 0.01} if r["case"] == case else r for r in _good()]
    k = next(k for k, r in enumerate(rows) if r["case"] == case)
    why = (f"local_cases.json cannot be read: row {k} ({case}) has kria {kria}, but {case} is "
           f"{'not ' if kria else ''}a Kria window (KRIA_CASES)")
    _load(monkeypatch, _record(rows))
    assert correct.local_validated("multi_pin") == (False, why)
    assert correct.local_validated("two_pad") == (False, why)
    wboard, wspec = _window(P4, False)
    assert correct.envelope(wboard, wspec, None, "multi_pin") == why


def _bridge(key: str, *entries, ports=()):
    from emsolver.pdn.plane.paths import PathIsland

    t = len(ports) + len(entries) - 1
    return PathIsland(key, "GND", tuple(ports), tuple(entries), (0.0,) * len(entries), 1e-3 * np.eye(t),
                      1e-9 * np.eye(t), 35e-6, (0.0,) * len(ports), (0.0,) * len(ports), (0.0,) * len(ports), ())


def test_a_bridge_entering_the_window_is_out_of_the_envelope():
    """Task 1's carry: W holds no bridge (window.py), so neither side of ΔL sees one, though the run's Z_board carries
    it: a port whose window a bridge of the run enters (an entry inside W on one of W's cavities, its plates W's
    layers) is out of the envelope (PS_1V2's C48 and C61 on Kria, BGND.0). A bridge whose entries lie outside W, or
    on a cavity W does not hold, and a port island (its ports are W's own business) leave it in."""
    _, wspec = _window(P4, False)
    x0, y0, x1, y1 = wspec.bbox
    (cav,) = [c.index for c in wspec.cavities]

    def node(key, xy, cavity=cav):
        return ViaNode(key, "GND", cavity, xy, 1e-4, 1, edge=True)

    inside, outside = node("EBGND.0.1", ((x0 + x1) / 2, (y0 + y1) / 2)), node("EBGND.0.0", (x1 + MM, y1 + MM))
    assert correct.bridged(wspec, []) is None
    assert correct.bridged(wspec, [_bridge("BGND.0", outside, outside)]) is None
    assert correct.bridged(wspec, [_bridge("BGND.0", outside, node("EBGND.0.1", inside.xy, cav + 1))]) is None
    assert correct.bridged(wspec, [_bridge("IGND.0", outside, inside, ports=("C1",))]) is None
    why = "outside the validated envelope: the bridge BGND.1 enters its window (no validated case has one)"
    assert correct.bridged(wspec, [_bridge("BGND.0", outside, outside), _bridge("BGND.1", outside, inside)]) == why
    edge = node("EBGND.1.1", (x1, y1))  # on W's edge: in it
    assert correct.bridged(wspec, [_bridge("BGND.1", outside, edge)]) == why
