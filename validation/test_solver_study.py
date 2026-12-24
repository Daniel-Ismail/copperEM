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
    assert doc["geometry"]["cases"] == json.loads(json.dumps(study.STUDY_CASES))
    for name, e in doc.get("fasthenry", {}).items():
        d = study.DECKS[name]
        assert {k: e[k] for k in d} == d, name
