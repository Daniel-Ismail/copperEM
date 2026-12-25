"""Solver studies 1 and 2 (tools/fasthenry/solver_study.py, validation/solver_study.py): the two solvers see one
geometry.

- The study decks committed under tools/fasthenry/study/ are what the driver writes.
- Every copper edge of the study cases lies on the coarsest lattice and every via and short centre on one of its
  vertices, so that each level refines the one before exactly; so does every vertex of the copper drawn (the tracks'
  round ends and the via pads inside other copper of their net), and study_spokes' relief is a square ring cut by
  four spokes one coarse cell wide.
- Each conforming FastHenry deck is the field solver's grid at the same pitch: the same copper cells on every layer
  and net, the same cells in each pad's contact, and each barrel strip's two ends tied to the same cells.
- The JSON's geometry is the driver's.
"""

from __future__ import annotations

import json
import sys
from itertools import pairwise

import numpy as np
import pytest
import shapely
from emsolver.geometry import pad_polygon
from emsolver.pdn.plane.local import peec
from solver_study import board, study


def test_study_decks_are_the_drivers():
    for name in study.DECKS:
        path = study.STUDY_DIR / f"{name}.inp"
        assert path.is_file(), name
        assert path.read_text() == study.deck_text(name), name


def _on(v: float, p: float) -> bool:
    return abs(v / p - round(v / p)) < 1e-9


@pytest.mark.parametrize("name", sorted(study.STUDY_CASES))
def test_every_edge_is_on_the_coarsest_lattice(name):
    c = study.STUDY_CASES[name]
    p = study.COARSE_MM
    edges = [v for z in c["zones"] for v in z[2:]] + [v for h in c["holes"] for v in h[1:]]
    edges += [v for *_, cx, cy, sx, sy in c["pads"] for v in (cx - sx / 2, cx + sx / 2, cy - sy / 2, cy + sy / 2)]
    assert all(_on(v, p) for v in edges), name
    centres = [v for _, x, y, *_ in c["vias"] for v in (x, y)] + [v for x, y, *_ in c["shorts"] for v in (x, y)]
    assert all(_on(v, p) for v in centres), name
    assert all(min(z[2:4]) == 0.0 for z in c["zones"])  # the lattice's anchor, the field grid's bbox corner


@pytest.mark.parametrize("name", sorted(study.STUDY_CASES))
def test_the_copper_drawn_is_on_the_coarsest_lattice(name):
    """Every vertex of each (layer, net)'s copper as both solvers draw it (make_cases.path_copper: the zones less the
    holes, the tracks with their round ends, the pads, the via pads) lies on the coarsest lattice: the round ends and
    the via pads lie inside other copper of their net, so each level draws the copper exactly."""
    p = study.COARSE_MM
    for key, geom in study.mc.path_copper(study.STUDY_CASES[name]).items():
        xy = shapely.get_coordinates(geom)
        assert all(_on(x, p) and _on(y, p) for x, y in xy), (name, key)


def test_the_relief_is_a_square_ring_cut_by_four_spokes():
    """study_spokes at the coarsest lattice: round C1's VDD pad, the ring of cells RELIEF_GAP_MM wide holds VDD copper
    in four cells alone, one on each of the pad's axes (the spokes, SPOKE_W_MM = one cell wide)."""
    p, gap = study.COARSE_MM, study.RELIEF_GAP_MM
    _, _, deck = study.conforming(study.STUDY_CASES["study_spokes"], p)
    (cx, cy), half = study.SPOKES_VDD_PAD, study.PAD_MM / 2
    lo, hi = round((cx - half - gap) / p), round((cx + half + gap) / p)  # the ring's outer cells, x (and y: cx == cy)
    assert cx == cy and study.SPOKE_W_MM == p == gap
    ring = {(i, j) for i in range(lo, hi) for j in range(lo, hi)
            if not (lo + 1 <= i < hi - 1 and lo + 1 <= j < hi - 1)}
    mid = round((cx - p / 2) / p)
    assert {tuple(ij) for ij in deck["cells"]["F.Cu VDD"]} & ring == {(mid, lo), (mid, hi - 1), (lo, mid),
                                                                    (hi - 1, mid)}


def _field_drawing(name: str, p_mm: float) -> dict:
    """The field solver's grid at pitch p_mm as the conforming deck's drawing (solver_study.conforming)."""
    wb, ws = board(name)
    grid = peec._grid(wb, ws, p_mm * 1e-3)
    assert abs(grid.x0) < 1e-12 and abs(grid.y0) < 1e-12
    cells = {}
    for k, layer in enumerate(grid.names):
        for m, net in enumerate(grid.nets):
            ii, jj = np.nonzero(grid.lab[k] == m)
            if ii.size:
                cells[f"{layer} {net}"] = sorted(map(list, zip(ii.tolist(), jj.tolist())))
    X, Y = grid.xy()
    pads = {}
    for q in wb.pads:
        m = grid.nets.index(q.net)
        for layer in q.layers:
            k = grid.names.index(layer)
            ii, jj = np.nonzero(peec._cells_in(pad_polygon(q), grid, X, Y) & (grid.lab[k] == m))
            pads[f"{q.ref}:{q.number} {layer}"] = sorted(map(list, zip(ii.tolist(), jj.tolist())))
    s = peec._barrels(wb, ws, grid)

    def lij(flat: int) -> tuple[str, list[int]]:
        k, rest = divmod(int(flat), grid.nx * grid.ny)
        return grid.names[k], list(divmod(rest, grid.ny))

    strips = [[int(s.seg[n]), n % peec.NSTRIP, *lij(s.top[n]), *lij(s.bot[n])] for n in range(s.n)]
    net = peec._network(wb, ws, grid)
    return {"cells": cells, "pads": pads, "strips": strips, "filaments": 3 * (net.ix.size + net.iy.size) + s.n}


@pytest.mark.parametrize("p_mm", study.CONFORMING_MM)
@pytest.mark.parametrize("name", sorted(study.STUDY_CASES))
def test_conforming_decks_are_the_field_grid(name, p_mm):
    _, counts, deck = study.conforming(study.STUDY_CASES[name], p_mm)
    field = _field_drawing(name, p_mm)
    assert deck["cells"].keys() == field["cells"].keys()
    for key in deck["cells"]:
        assert deck["cells"][key] == field["cells"][key], key
    assert deck["pads"] == field["pads"]
    assert deck["strips"] == field["strips"]
    assert counts["filaments"] == field["filaments"]  # 3 a link and 1 a strip, in both


def test_the_json_geometry_is_the_drivers():
    if not study.JSON_PATH.is_file():
        pytest.skip("no study run recorded yet")
    doc = json.loads(study.JSON_PATH.read_text())
    assert doc["geometry"]["cases"] == json.loads(json.dumps(study.CASES))  # the studies' cases and the gate's
    for name, e in doc.get("fasthenry", {}).items():
        d = study.DECKS[name]
        assert {k: e[k] for k in d} == d, name


# ---- the local gate's conforming references (ruling R4.17, plate-field-solve Task 2b) ------------------------------
# Held-out discipline: nothing here computes a 2D or field-solver value on a gate case. A case is built as a Board
# through the study's builder (board) and checked to build; its decks are written and compared as text.

GATE = sorted(study.GATE_CASES)
MC = study.mc
DEFS = {c["name"]: c for _, cs in MC.SECTIONS for c in cs}


def _pads(c: dict, ref: str = "C1") -> dict:
    """{number: [net, layer, cx, cy, sx, sy]} of ref's pads."""
    return {q[1]: q[2:] for q in c["pads"] if q[0] == ref}


def _pitch(c: dict) -> float:
    v, g = _pads(c)["1"], _pads(c)["2"]
    return round(((g[2] - v[2]) ** 2 + (g[3] - v[3]) ** 2) ** 0.5, 9)


def test_gate_cases_are_the_superseded_decks_redrawn():
    """One conforming case <base>_c for each LOCAL_BODY deck and each path-kind LOCAL_HELD_OUT deck, and pair_5_c
    for pair_5 (ruling R4.3's via pair); a held-out base's case is held out ("(held out)" ends its description), the
    others are not; each is a path case of its base's kind of copper, with its base's body (or none)."""
    bases = [c["name"] for c in MC.LOCAL_BODY] + [c["name"] for c in MC.LOCAL_HELD_OUT if c["kind"] == MC.PATH]
    assert set(study.GATE_CASES) == {f"{b}_c" for b in bases} | {"pair_5_c"}
    assert not set(study.GATE_CASES) & set(study.STUDY_CASES) and not set(study.GATE_CASES) & set(DEFS)
    for name, c in study.GATE_CASES.items():
        base = DEFS[study.GATE_BASE[name]]
        assert name == f"{base['name']}_c" and c["name"] == name and c["kind"] == MC.PATH
        assert c["what"].endswith("(held out)") == base.get("what", "").endswith("(held out)"), name
        assert c.get("body") == base.get("body"), name
        assert c["ports"] == [["C1", ["pad", "C1", "1"], ["pad", "C1", "2"]]] and c["roles"] == {"decaps": ["C1"]}
    superseded = {n for n, _ in MC.SUPERSEDED}
    assert {study.GATE_BASE[n] for n in study.GATE_CASES} - {"path_plate_pad_p112_body", "pair_5"} <= superseded


@pytest.mark.parametrize("name", GATE)
def test_gate_levels_nest_and_fit(name):
    """Each case's levels halve its cells, coarsest first: three where the finest's estimate (the driver's planning
    rate, BYTES_SLACK over the per-filament rate measured on the study case its copper is like) fits GATE_MAX_BYTES,
    else two (FastHenry's order then assumed 1, the studies' measured conforming orders being 0.87 to 1.21)."""
    levels = study.GATE_LEVELS[name]
    assert len(levels) in (2, 3) and levels[0] == study.coarse_mm(name)
    assert all(abs(b - a / 2) < 1e-12 for a, b in pairwise(levels))
    c = study.GATE_CASES[name]
    est = [study.planning_bytes(name, study.conforming(c, p)[1]["filaments"]) for p in levels]
    assert est[-1] <= study.GATE_MAX_BYTES, (name, est)
    if len(levels) == 2:
        third = study.conforming(c, levels[-1] / 2)[1]["filaments"]
        assert study.planning_bytes(name, third) > study.GATE_MAX_BYTES, (name, third)
    assert [study.conforming_deck(name, p) for p in levels] == [d for d, e in study.DECKS.items() if e["case"] == name]


@pytest.mark.parametrize("name", GATE)
def test_gate_edges_are_on_their_coarsest_lattice(name):
    """Every zone, hole and pad edge of a gate case on its own coarsest lattice (anchored at the board's corner, 0),
    every via and short centre at one of its vertices; and every vertex of the copper as drawn (path_copper: the zones
    less the holes, the tracks with their round ends, the pads, the via pads), so each level draws it exactly."""
    c, p = study.GATE_CASES[name], study.coarse_mm(name)
    edges = [v for z in c["zones"] for v in z[2:]] + [v for h in c["holes"] for v in h[1:]]
    edges += [v for *_, cx, cy, sx, sy in c["pads"] for v in (cx - sx / 2, cx + sx / 2, cy - sy / 2, cy + sy / 2)]
    assert all(_on(v, p) for v in edges), name
    centres = [v for _, x, y, *_ in c["vias"] for v in (x, y)] + [v for x, y, *_ in c["shorts"] for v in (x, y)]
    assert all(_on(v, p) for v in centres), name
    assert all(min(z[2:4]) == 0.0 for z in c["zones"])
    for key, geom in MC.path_copper(c).items():
        assert all(_on(x, p) and _on(y, p) for x, y in shapely.get_coordinates(geom)), (name, key)


@pytest.mark.parametrize(("name", "p_mm"), [(n, p) for n in GATE for p in study.GATE_LEVELS[n]])
def test_gate_decks_are_the_field_grid(name, p_mm):
    """Task 2b review M1 (plate-field-solve Task 7, before any scoring): each gate case's conforming deck at each of
    its levels is the field solver's grid of the case's Board (validation/solver_study.board) at that pitch, as
    test_conforming_decks_are_the_field_grid has it for the study cases: the same copper cells on every layer and net,
    the same cells in each pad's contact, each barrel strip's two ends tied to the same cells. The field grid's body
    layer is left out (the deck draws the body as make_cases.body_lines' strip, test_gate_decks_draw_the_port), and so
    is the filament total (the body's). Geometry and connectivity only: the grid, its barrels and its network are
    built, nothing is solved (the held-out decks are scored once, by validation/make_local_cases.py)."""
    _, _, deck = study.conforming(study.GATE_CASES[name], p_mm)
    field = _field_drawing(name, p_mm)
    cells = {k: v for k, v in field["cells"].items() if not k.startswith("body ")}
    assert deck["cells"].keys() == cells.keys(), name
    for key in deck["cells"]:
        assert deck["cells"][key] == cells[key], (name, p_mm, key)
    assert deck["pads"] == field["pads"], (name, p_mm)
    assert deck["strips"] == field["strips"], (name, p_mm)
    assert (len(field["cells"]) > len(cells)) == ("body" in study.GATE_CASES[name]), name


@pytest.mark.parametrize("name", GATE)
def test_gate_cases_keep_their_defining_parameters(name):
    """Round only as far as the lattice needs, never through a defining parameter: the pitch between C1's pads and
    the stack (the cavity gap) exactly the base deck's; its body; and, by case, the via in the pad (an In2 VDD plate
    and a VDD via in C1's VDD pad into it), the relief (C1's VDD pad in a hole of its plate, joined by four spokes of
    the deck's width on the pad's axes), the via pair's s / r and barrel."""
    c, base = study.GATE_CASES[name], DEFS[study.GATE_BASE[name]]
    p = study.coarse_mm(name)
    if name == "pair_5_c":
        g = MC.pair_geometry(MC.full(base))
        (_, px, py, drill, _, la, lb), = c["vias"]
        (sx, sy, sdrill, sa, sb), = c["shorts"]
        assert drill == sdrill == base["via_drill_mm"] and (la, lb) == (sa, sb) == ("F.Cu", "In1.Cu")
        assert abs(((sx - px) ** 2 + (sy - py) ** 2) ** 0.5 - g["s_mm"]) < 1e-9
        assert abs(g["s_mm"] / (drill / 2 + base["plating_mm"]) - base["s_over_r"]) < 1e-9
        assert c["stack"] == {"t_mm": base["plane_t_mm"], "gaps_mm": [base["cavity_mm"], 0.2, 0.2]}
        return
    assert _pitch(c) == _pitch(base), name
    assert c["stack"] == base["stack"], name
    vdd = _pads(c)["1"]
    if "via_in2" in name:
        assert any(z[:2] == ["VDD", "In2.Cu"] for z in c["zones"])
        assert [v for v in c["vias"] if v[0] == "VDD" and abs(v[1] - vdd[2]) <= vdd[4] / 2
                and abs(v[2] - vdd[3]) <= vdd[5] / 2 and v[5:] == ["F.Cu", "In2.Cu"]]
    spokes = [t for t in c["tracks"] if t[:2] == ["VDD", "F.Cu"]]
    base_spokes = [t for t in base["tracks"] if t[:2] == ["VDD", "F.Cu"]]
    assert len(spokes) == len(base_spokes) and {t[6] for t in spokes} == {t[6] for t in base_spokes}, name
    for t in spokes:  # on one of the pad's axes
        assert (t[2] == t[4] == vdd[2]) or (t[3] == t[5] == vdd[3]), (name, t)
    holes = [h for h in c["holes"] if h[0] == "F.Cu"]
    relief = [h for h in holes if h[1] < vdd[2] < h[3] and h[2] < vdd[3] < h[4]]
    assert bool(relief) == bool(base_spokes), name  # the VDD pad in a hole of its plate where the base's is
    for h in relief:  # a ring gap round the pad within one coarse cell of the deck's 0.12 mm
        gap = (h[3] - h[1] - vdd[4]) / 2
        assert abs(gap - 0.12) <= p / 2 + 1e-9 and abs((h[4] - h[2] - vdd[5]) / 2 - gap) < 1e-9, (name, gap)


@pytest.mark.parametrize("name", GATE)
def test_gate_cases_build_as_boards(name):
    """Each gate case builds as a Board through the study's builder (validation/solver_study.board: the plane run's
    port, solved whole, its far short), so that Task 7 can compute the 2D and the field solver on it; its port's
    plus terminal is C1's VDD pad, its minus every GND pad of C1, the body strip where the case draws one."""
    _, ws = board(name)
    c = study.GATE_CASES[name]
    assert ws.plus == ("C1:1",) and ws.minus == tuple(f"C1:{q[1]}" for q in c["pads"] if q[2] == "GND"), name
    assert (ws.body is not None) == ("body" in c), name
    assert ws.layers[0] == "F.Cu" and len(ws.shorts) == len(c["shorts"])


def test_gate_decks_are_written_deterministically():
    """Every gate deck's text is the same at each writing, and the committed deck is that text (the held-out decks'
    provenance: written and committed before any run)."""
    decks = [d for d, e in study.DECKS.items() if e["case"] in study.GATE_CASES]
    assert len(decks) == sum(len(study.GATE_LEVELS[n]) for n in GATE)
    for name in decks:
        text = study.deck_text(name)
        assert study.deck_text(name) == text, name
        assert (study.STUDY_DIR / f"{name}.inp").read_text() == text, name


@pytest.mark.parametrize("name", GATE)
def test_gate_decks_draw_the_port(name):
    """A body case's deck draws the body as the family decks do (make_cases.body_lines on the pads' contact nodes:
    the strip at pad level on top of the F.Cu copper, the port across a cut at its middle) in place of the port's
    .external line; the others' port is across C1's pads, every GND pad of C1 one node (the via pair's ring)."""
    c = study.GATE_CASES[name]
    lines = study.deck_text(study.conforming_deck(name, study.coarse_mm(name))).splitlines()
    ext = [line for line in lines if line.startswith(".external ")]
    assert len(ext) == 1, name
    if "body" in c:
        assert ext == [".external NcutR NcutG C1"]
        k = lines.index("* body strip at pad level on top of the F.Cu copper, port across a cut at its middle")
        w = MC.body_width(c)
        assert lines[k + 5] == f"Ebodyr NbodyV NcutR w={w:g} h=0.035 nhinc=3 rh=2 rw=2 nwinc=7", name
        assert all(" z=0.0525" in line for line in lines[k + 1:k + 5])
        assert lines[k + 7:k + 9] == [".equiv NbodyV Npad0", ".equiv NbodyG Npad1"]
    else:
        assert ext == [".external Npad0 Npad1 C1"], name
    gnd = [q for q in c["pads"] if q[2] == "GND"]
    if len(gnd) > 1:
        tie = next(k for k, line in enumerate(lines) if line == "* the port's minus terminal: C1's GND pads")
        names = [w for line in lines[tie + 1:] if line.startswith(".equiv Npad1 ") for w in line.split()[2:]]
        assert names == [f"Npad{k}" for k in range(2, len(gnd) + 1)], name


def test_pair_5_c_is_pair_5_on_the_lattice():
    """pair_5_c: pair_5's plates (F.Cu GND with the antipad, In1 VDD, 35 um, the 0.1 mm cavity), its port via (drill
    0.25, F.Cu to In1) under C1's VDD pad, its return via a short of the same barrel s = 0.75 mm on; the antipad the
    coarse cells whose centres lie within pair_5's 0.4 mm of the port via's centre, the ring contact (C1's GND pads)
    the cells within one coarse cell beyond (pair_5's ring: one mesh pitch, 0.05 mm)."""
    c = study.GATE_CASES["pair_5_c"]
    p = study.coarse_mm("pair_5_c")
    (_, px, py, *_), = c["vias"]
    r_a = MC.pair_geometry(MC.full(DEFS["pair_5"]))["antipad_r_mm"]
    w, h = c["zones"][0][4:6]
    cells = [((i + 0.5) * p, (j + 0.5) * p) for i in range(round(w / p)) for j in range(round(h / p))]
    dist = {xy: ((xy[0] - px) ** 2 + (xy[1] - py) ** 2) ** 0.5 for xy in cells}

    def covered(rects, xy):
        return any(r[0] < xy[0] < r[2] and r[1] < xy[1] < r[3] for r in rects)

    holes = [h[1:] for h in c["holes"] if h[0] == "F.Cu"]
    ring = [(q[4] - q[6] / 2, q[5] - q[7] / 2, q[4] + q[6] / 2, q[5] + q[7] / 2) for q in c["pads"] if q[2] == "GND"]
    assert {xy for xy in cells if covered(holes, xy)} == {xy for xy, d in dist.items() if d <= r_a}
    assert {xy for xy in cells if covered(ring, xy)} == {xy for xy, d in dist.items() if r_a < d <= r_a + p}
    vdd = _pads(c)["1"]
    assert vdd[:2] == ["VDD", "F.Cu"] and (vdd[2], vdd[3]) == (px, py)
    assert c["zones"] == [["GND", "F.Cu", 0.0, 0.0, w, h], ["VDD", "In1.Cu", 0.0, 0.0, w, h]]


def test_two_level_extrapolation_assumes_order_one():
    """gate_extrapolation: three levels by richardson (the observed order); two by order 1 assumed (said so)."""
    three = study.gate_extrapolation([100.0, 90.0, 85.0])
    assert three["order"] == pytest.approx(1.0) and three["value"] == pytest.approx(80.0)
    assert three["order_assumed"] is False
    two = study.gate_extrapolation([100.0, 90.0])
    assert two == {"levels": [100.0, 90.0], "order": 1.0, "order_assumed": True, "value": 80.0, "bracket": None}


@pytest.mark.skipif(sys.platform == "win32", reason="FastHenry recording runs on Linux or macOS only (fcntl lock)")
def test_results_are_merged_by_one_recorder(tmp_path, monkeypatch):
    """A deferred run writes its entry to a result file of its own (OUT/results/<key>.json), never the JSON;
    record_results, one process, merges every result file into the JSON (each entry at its key, the geometry
    current), so that two FastHenry runs never write one JSON at once."""
    monkeypatch.setattr(study, "OUT", tmp_path / "out")
    monkeypatch.setattr(study, "JSON_PATH", tmp_path / "solver_study.json")
    a = {"case": "pair_5_c", "style": "conforming", "level_mm": 0.05, "l_ph": 70.0}
    b = {"case": "pair_5_c", "style": "conforming", "level_mm": 0.025, "l_ph": 71.0}
    study.write_result("fasthenry", "pair_5_c0p05", a)
    study.write_result("fasthenry", "pair_5_c0p025", b)
    assert not study.JSON_PATH.exists()
    assert study.recorded(pending=True)["fasthenry"] == {"pair_5_c0p05": a, "pair_5_c0p025": b}
    assert study.record_results() == 2
    doc = json.loads(study.JSON_PATH.read_text())
    assert doc["fasthenry"] == {"pair_5_c0p025": b, "pair_5_c0p05": a}
    assert doc["geometry"]["cases"] == json.loads(json.dumps(study.CASES))
    assert doc["geometry"]["levels_mm"]["pair_5_c"] == list(study.GATE_LEVELS["pair_5_c"])
