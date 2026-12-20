"""Mesh presets of the full-wave check (spec §6.7): Fast, Standard and Fine. Fine is the §6.3 rule as built (its
models, meshes and cache keys unchanged); Standard and Fast are coarser: their lines merged at a larger min_space,
fewer cells across each dielectric, the copper as zero-thickness sheets (an inner layer's thickness taken out of the
stack, so every dielectric keeps its own; an outer layer over no cavity keeps its height), the port boxes' faces kept
as lines. Every preset refines the concave corners and narrow features within the budget (Fast too: refining only
near the ports failed case 7's L, Task 20a). The preset is part of the run cache's key."""

from __future__ import annotations

import dataclasses
import itertools
import math
from pathlib import Path

import numpy as np
import pytest
import shapely
from cases import plane_pair_board
from emsolver.pdn.fullwave import FullwaveError
from emsolver.pdn.fullwave.cache import FwCache
from emsolver.pdn.fullwave.geometry import (
    MIN_SPACE_M,
    STRAP_GAP_M,
    FwModel,
    apply_preset,
    build_fw_model,
)
from emsolver.pdn.fullwave.mesh import CORNER_CELLS, CORNER_DIV, LAMBDA_DIV, build_mesh
from emsolver.pdn.fullwave.presets import PRESET_NAMES, PRESETS, get_preset
from emsolver.pdn.fullwave.runner import cfl_dt
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.ports import find_ports
from emsolver.project import RailSpec
from shapely.geometry import MultiPolygon, box
from test_fullwave_mesh import (
    SPEC_7,
    _board,
    _cells_over,
    _has_line,
    _lshape,
    _slot,
    _thin_copper,
)

MM = 1e-3
F_TOP = 3e9
F_TOP_7 = 4e9
SPEC = RailSpec("VDD", 1.0, "", [("U1", 1.0)], port_ref="U1")


def _ports(board, spec=SPEC, decaps=("C1",)):
    cavities, _ = find_cavities(board, spec.net, spec.ref_net)
    ports, _, _ = find_ports(board, spec, cavities, list(decaps))
    return ports


def _model(board, preset="fine", spec=SPEC, decaps=("C1",)):
    return build_fw_model(board, spec, _ports(board, spec, decaps), preset=preset)


def test_presets_coarse_to_fine():
    """Three presets, coarse to fine. Fine is today's rule (min_space MIN_SPACE_M, 3 cells across each dielectric,
    copper as solid layers, every corner refined within the budget). Standard and Fast are coarser on every count:
    a larger min_space, fewer cells across the dielectrics, copper as sheets, the port faces kept. All three refine
    every corner within the budget: refining only near the ports (the "ports" rule) saved 1.0 % of the demo's cells
    on Fast and read case 7's L resonance at 2.07 GHz 3.34 % high, past §6.6's 3 % (Task 20a)."""
    assert PRESET_NAMES == ("fast", "standard", "fine") and set(PRESETS) == set(PRESET_NAMES)
    fine, std, fast = (get_preset(n) for n in ("fine", "standard", "fast"))
    assert (fine.min_space, fine.cells_per_dielectric, fine.sheets, fine.corners, fine.pin_ports) == \
        (MIN_SPACE_M, 3, False, "budget", False)
    assert fine.min_space < std.min_space < fast.min_space
    assert fine.cells_per_dielectric > std.cells_per_dielectric > fast.cells_per_dielectric >= 1
    assert std.sheets and fast.sheets and std.pin_ports and fast.pin_ports
    assert std.corners == "budget" and fast.corners == "budget"
    with pytest.raises(FullwaveError, match="unknown mesh preset 'coarse'"):
        get_preset("coarse")


def test_fine_preset_is_todays_model_and_mesh():
    """preset="fine" (the default) builds the model and the mesh exactly as before: the same lines to the bit, and the
    run cache's key of the default build (no preset in it for fine: the recorded runs stay valid)."""
    board = _thin_copper(_board())
    ports = _ports(board)
    m0 = build_fw_model(board, SPEC, ports)
    m1 = build_fw_model(board, SPEC, ports, preset="fine")
    assert m0.preset == m1.preset == "fine" and m1.min_space == MIN_SPACE_M
    a, b = build_mesh(m0, F_TOP), build_mesh(m1, F_TOP)
    for u, v in zip((a.x, a.y, a.z), (b.x, b.y, b.z)):
        assert np.array_equal(u, v)
    assert FwCache.key(m0, a, 0.5, F_TOP) == FwCache.key(m1, b, 0.5, F_TOP)


@pytest.mark.parametrize("name", ["standard", "fast"])
def test_sheets_keep_the_cavities_and_the_pads_height(name):
    """With sheets every copper layer is a zero-thickness sheet. An inner layer's thickness is taken out of the stack,
    so every cavity and every dielectric between inner layers keeps its own thickness exactly. An outer layer that
    bounds no cavity (the pads' layer) keeps its height instead: its sheet at its outer face, its thickness added to
    the dielectric next to it, so the pads' top face (the pad ports) stays as far above the nearest plane as it is
    (case 7's L on Fast: its first resonance +5.6 % against the 2D model with that thickness taken out, +2.0 % with it
    kept; Fine +2.0 %). The vias run sheet to sheet; the stacked straps, their posts and ports keep their height over
    the pads. A note says so."""
    board = _thin_copper(_board())
    fine, m = _model(board), _model(board, name)
    assert m.preset == name and m.min_space == get_preset(name).min_space
    assert all(z0 == z1 for _, _, z0, z1 in m.metals)
    assert [round(b - a, 15) for a, b in m.cavities] == [round(b - a, 15) for a, b in fine.cavities]
    diel = sorted((z0, z1) for z0, z1, _, _ in m.dielectrics)
    fine_diel = sorted((z0, z1) for z0, z1, _, _ in fine.dielectrics)
    assert all(abs(b0 - a1) < 1e-15 for (_, a1), (b0, _) in itertools.pairwise(diel))  # they abut
    copper = {layer: z1 - z0 for layer, _, z0, z1 in fine.metals}
    t_top = copper["F.Cu"]
    t_bot = fine_diel[0][0] - min(z0 for *_, z0, _ in fine.vias)  # B.Cu: no copper of the rail, its vias' ends
    want = [fine_diel[0][1] - fine_diel[0][0] + t_bot, *(b - a for a, b in fine_diel[1:-1]),
            fine_diel[-1][1] - fine_diel[-1][0] + t_top]
    assert np.allclose([b - a for a, b in diel], want, rtol=0, atol=1e-15)
    assert abs(diel[0][0]) < 1e-15
    faces = np.array([z for d in diel for z in d])
    assert all(min(abs(faces - z)) < 1e-15 for _, _, z, _ in m.metals)
    top = max(z for _, _, z, _ in m.metals)
    assert abs(top - diel[-1][1]) < 1e-15  # the pads' sheet at the stack's top: their top face
    plane = max(z for layer, _, z, _ in m.metals if layer != "F.Cu")
    fine_plane = max(z1 for layer, _, _, z1 in fine.metals if layer != "F.Cu")  # the nearest plane's top face
    fine_top = max(z1 for _, _, _, z1 in fine.metals)
    assert math.isclose(top - plane, fine_top - fine_plane, abs_tol=1e-15)
    for (n0, _, z0), (n1, _, z1) in zip(fine.straps, m.straps):  # straps keep their height above the pads
        assert n0 == n1 and math.isclose(z1 - top, z0 - fine_top, abs_tol=1e-15)
    stacked = [(n, b) for n, b, ax in m.ports if ax == 2]
    assert stacked and all(math.isclose(abs(b[5] - b[2]), STRAP_GAP_M, rel_tol=1e-9) for _, b in stacked)
    for _, _, _, z0, z1 in m.vias:
        assert diel[0][0] - 1e-15 <= z0 < z1
    assert any("sheets" in n for n in m.notes)


def test_sheets_keep_a_cavity_on_an_outer_layer():
    """An outer layer that bounds a cavity (validation case 6's two plates, 35 um, 0.2 mm apart) has its sheet at the
    cavity's face: the cavity keeps its thickness, the layers' thickness goes; the ports across the cavity span it."""
    t, d = 35e-6, 0.2e-3
    plate = MultiPolygon([box(0.0, 0.0, 0.02, 0.02)])
    ports = [("P1", (0.005, 0.005, t, 0.006, 0.006, t + d), 2)]
    m = FwModel([("B.Cu", plate, 0.0, t), ("F.Cu", plate, t + d, t + d + t)], [], [(t, t + d, 4.3, 0.02)], ports, [],
                None, [], plate, {}, MIN_SPACE_M, [(t, t + d)])
    s = apply_preset(m, "fast")
    assert sorted(z0 for _, _, z0, _ in s.metals) == pytest.approx([0.0, d], abs=1e-15)
    assert all(z0 == z1 for _, _, z0, z1 in s.metals)
    assert s.dielectrics[0][:2] == pytest.approx((0.0, d), abs=1e-15)
    assert len(s.cavities) == 1 and s.cavities[0] == pytest.approx((0.0, d), abs=1e-15)
    assert s.ports[0][1][2] == pytest.approx(0.0, abs=1e-15) and s.ports[0][1][5] == pytest.approx(d)


def test_apply_preset_to_a_model_built_by_hand():
    """apply_preset gives a hand-built model without straps (validation case 6: plates, dielectrics, ports) the
    preset: its min_space, sheets, and its name; fine leaves it as it is. A model with stacked straps is refused (they
    were checked at its own min_space: build it for the preset instead)."""
    with_straps = _model(_thin_copper(_board()))
    with pytest.raises(FullwaveError, match="build it with build_fw_model"):
        apply_preset(with_straps, "fast")
    m = dataclasses.replace(with_straps, straps=[], notes=[])
    assert apply_preset(m, "fine") is m
    fast = apply_preset(m, "fast")
    assert fast.preset == "fast" and fast.min_space == get_preset("fast").min_space
    assert all(z0 == z1 for _, _, z0, z1 in fast.metals)
    assert m.preset == "fine" and any(z1 > z0 for _, _, z0, z1 in m.metals)  # the original is unchanged


@pytest.mark.parametrize("name", ["standard", "fast"])
def test_cells_across_each_dielectric(name):
    """Standard has at least 2 cells across each dielectric, Fast at least 1, each at most its thickness over that;
    the thinnest dielectric exactly that many (no smaller cell: the time step grows with the thinnest cell; a thicker
    one may be split further where its neighbours' cells are smaller, the RATIO grading)."""
    m = _model(_thin_copper(_board()), name)
    mesh = build_mesh(m, F_TOP)
    want = get_preset(name).cells_per_dielectric
    thinnest = min(z1 - z0 for z0, z1, _, _ in m.dielectrics)
    for z0, z1, _, _ in m.dielectrics:
        assert _has_line(mesh.z, z0) and _has_line(mesh.z, z1)
        cells = np.diff(mesh.z[(mesh.z > z0 - 1e-12) & (mesh.z < z1 + 1e-12)])
        assert len(cells) >= want and cells.max() <= (z1 - z0) / want * (1 + 1e-9), (z0, z1, cells)
        assert cells.min() >= 0.999 * thinnest / want
        if z1 - z0 == thinnest:
            assert len(cells) == want, (z0, z1, cells)


def test_presets_cheaper_and_longer_steps():
    """Coarser presets: fewer cells and a longer time step (the plain CFL figure of the smallest cells) on a board
    with 17 um inner copper and vias, Fast cheapest."""
    board = _thin_copper(_board())
    got = {}
    for name in PRESET_NAMES:
        mesh = build_mesh(_model(board, name), F_TOP)
        got[name] = (mesh.cells, cfl_dt(mesh), np.diff(mesh.x).min(), np.diff(mesh.y).min())
    assert got["fast"][0] < got["standard"][0] < got["fine"][0]
    assert got["fast"][1] > got["standard"][1] > got["fine"][1]
    assert got["fine"][1] * 2 < got["fast"][1]


def _small_gap_part(ref, kind, x, y):
    """A 0201-like part: two 0.5 mm pads 0.18 mm apart (the demo's C30-C33), a via in each."""
    return {"ref": ref, "kind": kind, "at": (x * MM, y * MM), "pkg": "0201",
            "pins": [(-0.34 * MM, 0.0, "VDD", True), (0.34 * MM, 0.0, "GND", True)]}


@pytest.mark.parametrize("name", ["standard", "fast"])
def test_port_faces_kept_as_lines(name):
    """A coarser min_space would merge a 0.18 mm pad gap's faces with the lines around them (the port moved or,
    on a coarse enough mesh, gone): on Standard and Fast every port box face is a mesh line exactly."""
    board = plane_pair_board(a=20 * MM, b=16 * MM, d=0.2 * MM,
                             parts=[_small_gap_part("U1", "load", 12, 8), _small_gap_part("C1", "decap", 6, 8)])
    m = _model(board, name, decaps=("C1",))
    mesh = build_mesh(m, F_TOP)
    lines = (mesh.x, mesh.y, mesh.z)
    for _, pbox, _ in m.ports:
        for k in range(3):
            assert _has_line(lines[k], pbox[k]) and _has_line(lines[k], pbox[k + 3]), (name, k, pbox)


def _l_corner_refined(name):
    h = 2.99792458e8 / (F_TOP_7 * math.sqrt(4.3)) / LAMBDA_DIV
    cap = h / CORNER_DIV
    c = 15 * MM
    mesh = build_mesh(_model(_lshape(), name, SPEC_7), F_TOP_7)
    near = _cells_over(mesh.x, c - CORNER_CELLS * cap, c + CORNER_CELLS * cap)
    return bool(near.max() <= cap * (1 + 1e-9))


def test_every_preset_refines_the_far_corner():
    """Case 7's L corner, 12.8 mm from either port, is refined on every preset (Fast too)."""
    for name in PRESET_NAMES:
        assert _l_corner_refined(name), name


def test_corner_rule_near_the_ports_only(monkeypatch):
    """The "ports" corner rule (a preset's option, no preset's default) refines the concave corners and narrow
    features near a port (within mesh.PORT_NEAR_M of its box) only: case 7's L corner, 12.8 mm from either port, is
    not refined; the slot board's slot, 4.25 mm from U1, is; the model's note says what was skipped."""
    monkeypatch.setitem(PRESETS, "fast", dataclasses.replace(PRESETS["fast"], corners="ports"))
    assert not _l_corner_refined("fast")
    m = _model(_slot(), "fast", SPEC_7)
    mesh = build_mesh(m, F_TOP_7)
    across = _cells_over(mesh.y, 9.5 * MM, 10.5 * MM)
    assert across.size >= 3
    m = _model(_lshape(), "fast", SPEC_7)
    build_mesh(m, F_TOP_7)
    assert any("only the corners and narrow features within 5 mm of a port" in n for n in m.notes)


def _snapped(geom, mesh):
    """geom with every vertex moved to the nearest mesh lines in x and y (where openEMS puts the metal's edges)."""
    xs, ys = np.sort(mesh.x), np.sort(mesh.y)

    def snap(c: np.ndarray) -> np.ndarray:  # (N, 2)
        return np.column_stack([xs[np.abs(xs[:, None] - c[None, :, 0]).argmin(0)],
                                ys[np.abs(ys[:, None] - c[None, :, 1]).argmin(0)]])

    return shapely.transform(geom, snap)


def _posts_touching_the_rail_strap(m, mesh):
    """(part, post centre) of every post through a rail strap that the strap, snapped to the mesh, touches (its
    port shorted)."""
    out = []
    for name, rail, z_rail in m.straps:
        if not name.endswith(".rail"):
            continue
        rail_s = _snapped(rail, mesh)
        for x, y, s, z0, z1 in m.vias:
            if z0 < z_rail < z1 and rail_s.intersects(_snapped(box(x - s / 2, y - s / 2, x + s / 2, y + s / 2), mesh)):
                out.append((name[:-5], round(x * 1e3, 3), round(y * 1e3, 3)))
    return out


@pytest.mark.parametrize("name", PRESET_NAMES)
def test_rail_strap_clear_of_the_posts_through_it(name):
    """A reference post passes through a hole in the rail strap, STRAP_HOLE_M (100 um) clear of it. Merged at a
    coarse min_space (Fast's 100 um) the post's edge and the hole's edge became one line and the strap touched the
    post: the demo's U1 port shorted on Fast (its Z_in about 20 dB below the 2D model's, Task 20a). On every preset
    the strap, snapped to the mesh, stays clear of every post through it."""
    from emsolver.io.kicad import load_kicad_pcb
    from emsolver.project import load_project

    root = Path(__file__).resolve().parents[2]
    p = load_project(root / "examples" / "demo" / "demo.project.toml")
    board = load_kicad_pcb(p.board_path)
    spec = p.rails[0]
    decaps = sorted({q.ref for q in board.pads if q.ref.startswith("C")})
    m = _model(board, name, spec, decaps)
    assert {n for n, _, _ in m.straps} >= {"U1.rail", "U1.ref", "U3.rail", "U3.ref"}
    assert _posts_touching_the_rail_strap(m, build_mesh(m, 1e9)) == []


def test_preset_in_the_cache_key():
    """The preset is part of the run cache's key: the same model and mesh under another preset's name is another
    key; fine's key has no preset in it (unchanged)."""
    m = _model(_thin_copper(_board()), "fast")
    mesh = build_mesh(m, F_TOP)
    k_fast = FwCache.key(m, mesh, 0.5, F_TOP)
    m.preset = "standard"
    assert FwCache.key(m, mesh, 0.5, F_TOP) != k_fast
    m.preset = "fine"
    assert FwCache.key(m, mesh, 0.5, F_TOP) not in (k_fast,)


def test_mesh_refuses_a_model_of_an_unknown_preset():
    m = _model(_thin_copper(_board()))
    m.preset = "coarse"
    with pytest.raises(FullwaveError, match="unknown mesh preset"):
        build_mesh(m, F_TOP)
