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
    antipad_half,
    apply_preset,
    build_fw_model,
)
from emsolver.pdn.fullwave.mesh import (
    CORNER_CELLS,
    CORNER_DIV,
    ESCAPE_INSET_M,
    LAMBDA_DIV,
    build_mesh,
)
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
    every corner within the budget: refining only near the ports (a rule since removed) saved 1.0 % of the demo's cells
    on Fast and read case 7's L resonance at 2.07 GHz 3.34 % high, past §6.6's 3 % (Task 20a)."""
    assert PRESET_NAMES == ("fast", "standard", "fine") and set(PRESETS) == set(PRESET_NAMES)
    fine, std, fast = (get_preset(n) for n in ("fine", "standard", "fast"))
    assert (fine.min_space, fine.cells_per_dielectric, fine.sheets, fine.pin_ports) == (MIN_SPACE_M, 3, False, False)
    assert fine.min_space < std.min_space < fast.min_space
    assert fine.cells_per_dielectric > std.cells_per_dielectric > fast.cells_per_dielectric >= 1
    assert std.sheets and fast.sheets and std.pin_ports and fast.pin_ports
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


def _pair_with_an_inner_layer():
    """A 6-layer stack whose rail/reference pair (VDD In3 over GND In1) has a copper layer inside it (In2, 35 um),
    its two dielectrics unlike (In1-In2 eps_r 3.9, tan_d 0.015; In2-In3 4.6, 0.025): 100 + 35 + 100 = 235 um."""
    from emsolver.model import Dielectric, Stackup

    board = plane_pair_board(a=30 * MM, b=20 * MM, d=0.235 * MM, layers=6, rail_layer="In3.Cu", ref_layer="In1.Cu",
                             parts=[_small_gap_part("U1", "load", 20, 10), _small_gap_part("C1", "decap", 8, 10)])
    st = board.stackup
    diels = list(st.dielectrics)
    diels[1] = Dielectric(diels[1].thickness, 3.9, 0.015)
    diels[2] = Dielectric(diels[2].thickness, 4.6, 0.025)
    return dataclasses.replace(board, stackup=Stackup(st.copper, diels))


@pytest.mark.parametrize("name", PRESET_NAMES)
def test_a_pair_keeps_the_2d_models_thickness_and_dielectric(name):
    """A plane pair with a copper layer inside it (a signal layer between the planes, common on 6-8 layer boards)
    keeps the 2D model's d on every preset: its span is the 2D cavity's d (z_between, the inner layer's thickness
    included), its plates' faces bound it, and the inner layer's thickness is filled with dielectric of the 2D
    cavity's own eps_r (the series average of the pair's dielectrics) and tan_d (thickness-weighted), so the pair has
    the 2D model's capacitance and loss: no air and no thinning inside it. Before, Standard and Fast took that
    layer's thickness out (200 um, C +17.5 %) and Fine filled it with the mean of its neighbours."""
    from emsolver.pdn.fullwave.csx import materials

    board = _pair_with_an_inner_layer()
    cav, _ = find_cavities(board, SPEC.net, SPEC.ref_net)
    assert len(cav) == 1 and cav[0].between_copper == ("In2.Cu",)
    c = cav[0]
    m = _model(board, name)
    assert len(m.cavities) == 1
    lo, hi = m.cavities[0]
    assert hi - lo == pytest.approx(c.d, rel=1e-9)
    plate_faces = [z1 for layer, _, _, z1 in m.metals if layer == "In3.Cu"] + \
        [z0 for layer, _, z0, _ in m.metals if layer == "In1.Cu"]
    assert plate_faces == pytest.approx([lo, hi], abs=1e-15)
    # the model's own dielectrics cover the pair, as a 2D cavity of eps_r c.eps_r and tan_d c.tan_d
    inside = sorted((z0, z1, e, t) for z0, z1, e, t in m.dielectrics if z0 >= lo - 1e-15 and z1 <= hi + 1e-15)
    assert inside[0][0] == pytest.approx(lo, abs=1e-15) and inside[-1][1] == pytest.approx(hi, abs=1e-15)
    assert all(abs(b[0] - a[1]) < 1e-15 for a, b in itertools.pairwise(inside))  # no gap: no air
    assert (hi - lo) / sum((z1 - z0) / e for z0, z1, e, _ in inside) == pytest.approx(c.eps_r, rel=1e-9)
    assert sum((z1 - z0) * t for z0, z1, _, t in inside) / (hi - lo) == pytest.approx(c.tan_d, rel=1e-9)
    # and what the XML writes there: the same slabs, nothing added
    slabs = sorted((z0, z1, e) for _, z0, z1, e, _ in materials(m, F_TOP, debye="cavity")
                   if z0 >= lo - 1e-15 and z1 <= hi + 1e-15)
    assert slabs == [(z0, z1, e) for z0, z1, e, _ in inside]
    assert any("In2.Cu" in n and "pair" in n for n in m.notes)


def _doubled_plane():
    """A doubled power plane (Task 20a re-review 1, New Breakage 1): VDD on In2 and In3 between GND on In1 and In4,
    100 / 100 / 200 / 100 / 100 um dielectrics, 35 um copper. The 2D model has four cavities: In2/In1 and In3/In4
    (100 um each), and the spanning In3/In1 and In2/In4 (335 um, the other VDD layer between)."""
    from emsolver.model import Dielectric, Stackup, Zone

    board = plane_pair_board(a=30 * MM, b=20 * MM, d=0.1 * MM, layers=6, rail_layer="In2.Cu", ref_layer="In1.Cu",
                             parts=[_small_gap_part("U1", "load", 20, 10), _small_gap_part("C1", "decap", 8, 10)])
    fill = board.zones[0].filled
    diels = [Dielectric(t, 4.3, 0.02) for t in (100e-6, 100e-6, 200e-6, 100e-6, 100e-6)]
    return dataclasses.replace(board, stackup=Stackup(board.stackup.copper, diels),
                               zones=[Zone("GND", "In1.Cu", fill), Zone("VDD", "In2.Cu", fill),
                                      Zone("VDD", "In3.Cu", fill), Zone("GND", "In4.Cu", fill)])


def _rail_pour_by_its_plane():
    """A VDD pour on In2 (a 12 x 16 mm island) between the VDD plane on In3 and the GND plane on In1, 6 layers, 35 um
    copper, d 235 um (Task 20a re-review 1): the 2D model has In2/In1 (100 um) and the spanning In3/In1 (235 um)."""
    from cases import _hole_free
    from emsolver.model import Zone
    from shapely.geometry import Polygon

    board = plane_pair_board(a=30 * MM, b=20 * MM, d=0.235 * MM, layers=6, rail_layer="In3.Cu", ref_layer="In1.Cu",
                             parts=[_small_gap_part("U1", "load", 20, 10), _small_gap_part("C1", "decap", 8, 10)])
    island = Polygon([(2 * MM, 2 * MM), (14 * MM, 2 * MM), (14 * MM, 18 * MM), (2 * MM, 18 * MM)])
    return dataclasses.replace(board, zones=[*board.zones, Zone("VDD", "In2.Cu", _hole_free(island))])


@pytest.mark.parametrize("name", PRESET_NAMES)
@pytest.mark.parametrize("make", [_doubled_plane, _rail_pour_by_its_plane], ids=["doubled_plane", "rail_pour"])
def test_a_filled_layer_that_is_a_plate_keeps_every_cavity(make, name):
    """A copper layer inside a plane pair that is itself a plate of another cavity (a doubled power plane, or a rail
    pour beside its plane: find_cavities pairs each rail layer with its nearest reference layer, so the outer rail
    layer's cavity spans the inner one) keeps every cavity's 2D d on every preset: for each 2D cavity, its plates'
    facing metal (the upper plate's lowest face, the lower plate's highest) is the 2D d apart, and each FwModel
    cavity span has metal at both its faces (mesh._plates). Before, Standard and Fast put such a filled layer's sheet
    at its bottom face: the cavity above it grew by the copper (In1/In2 135 um for 100, C -26 %)."""
    board = make()
    cav, _ = find_cavities(board, SPEC.net, SPEC.ref_net)
    assert any(c.between_copper for c in cav) and any(not c.between_copper for c in cav)
    m = _model(board, name)
    lo_face = {layer: z0 for layer, _, z0, _ in m.metals}
    hi_face = {layer: z1 for layer, _, _, z1 in m.metals}
    order = [c.name for c in board.stackup.copper]  # top first: a lower index is higher in z
    for c in cav:
        upper, lower = sorted((c.rail_layer, c.ref_layer), key=order.index)
        assert lo_face[upper] - hi_face[lower] == pytest.approx(c.d, rel=1e-9), (name, c.rail_layer, c.ref_layer)
    assert sorted(round(b - a, 12) for a, b in m.cavities) == sorted(round(c.d, 12) for c in cav)
    for a, b in m.cavities:
        assert any(abs(z1 - a) < 1e-15 for _, _, _, z1 in m.metals), (name, a, b)
        assert any(abs(z0 - b) < 1e-15 for _, _, z0, _ in m.metals), (name, a, b)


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


def _near_short_board():
    """A synthetic near-short (Task 20a review, Important 2): on In2 the VDD plate has a 10 x 10 mm hole whose edge
    is at x = 10 mm and a GND island in it from x = 10.16 mm, 160 um apart (past Fast's 100 um min_space); the GND
    plate on In1 has a hole whose edge at x = 10.08 mm sets a line between the two. Each of the three lines is under
    100 um from the next, so Fast merges them as one run into one line, onto which both In2 edges snap: the VDD plate
    touches the GND island. Standard (75 um) and Fine keep them apart."""
    from cases import _hole_free
    from emsolver.model import Zone
    from shapely.geometry import Polygon

    def ring(x0, y0, x1, y1):
        return [(x0 * MM, y0 * MM), (x1 * MM, y0 * MM), (x1 * MM, y1 * MM), (x0 * MM, y1 * MM)]

    board = plane_pair_board(a=30 * MM, b=20 * MM, d=0.2 * MM,
                             parts=[_small_gap_part("U1", "load", 25, 10), _small_gap_part("C1", "decap", 4, 10)])
    full = Polygon(ring(0, 0, 30, 20))
    zones = [Zone("VDD", "In2.Cu", _hole_free(full.difference(Polygon(ring(10, 5, 20, 15))))),
             Zone("GND", "In1.Cu", _hole_free(full.difference(Polygon(ring(10.08, 5.08, 19.92, 14.92))))),
             Zone("GND", "In2.Cu", [ring(10.16, 5.16, 19.84, 14.84)])]
    return dataclasses.replace(board, zones=zones)


@pytest.mark.parametrize("name", PRESET_NAMES)
def test_a_short_the_mesh_makes_is_refused(name):
    """build_mesh checks the model snapped to its lines (where openEMS puts the metal's edges): rail and reference
    copper on each layer, the vias through it, the straps and the posts through them. A contact there that the model
    does not have is a short the mesh made, and FwModel.min_space's merge can make one between edges two or three
    min_space apart (chained). On Fast the near-short board's VDD plate and GND island touch once snapped:
    FullwaveError naming the layer and the place, "pick a finer preset". Standard and Fine build it."""
    m = _model(_near_short_board(), name)
    if name == "fast":
        with pytest.raises(FullwaveError, match=r"VDD and GND copper on In2\.Cu touch at \(10\.08\d*, [\d.]+\) mm"
                                                r".*pick a finer preset"):
            build_mesh(m, F_TOP)
    else:
        build_mesh(m, F_TOP)


def test_a_strap_short_the_mesh_makes_is_refused(monkeypatch):
    """The demo's U1 short (Task 20a): without its strap clearances kept as lines, Fast's merge puts the U1 rail
    strap's hole edge and the GND post through it on one line (73.757 mm in Task 20a's report; 73.777 mm since the
    escapes' edges are lines too). build_mesh's check of the snapped model now refuses that mesh, naming the strap
    and the post, instead of a run 20 dB off."""
    from emsolver.io.kicad import load_kicad_pcb
    from emsolver.pdn.fullwave import mesh as fm
    from emsolver.project import load_project

    root = Path(__file__).resolve().parents[2]
    p = load_project(root / "examples" / "demo" / "demo.project.toml")
    board = load_kicad_pcb(p.board_path)
    spec = p.rails[0]
    decaps = sorted({q.ref for q in board.pads if q.ref.startswith("C")})
    m = _model(board, "fast", spec, decaps)
    build_mesh(m, 1e9)  # as built: clear

    def ports_only(model):
        boxes = [b for _, b, _ in model.ports]
        return [v for b in boxes for v in (b[0], b[3])], [v for b in boxes for v in (b[1], b[4])]

    monkeypatch.setattr(fm, "_pinned", ports_only)
    with pytest.raises(FullwaveError, match=r"a GND post at \(74\.000, 1[35]\.000\) mm and the U1\.rail strap touch at "
                                            r"\(73\.7[57]7, [\d.]+\) mm.*pick a finer preset"):
        build_mesh(m, 1e9)


def _via_field(n: int = 60, spacing_mm: float = 0.7, seed: int = 0):
    """Task 20a re-review 1's random two-net via field (/tmp/rr20a1/shorts_rand.py): n through vias (0.2 mm drill,
    0.4 mm pad), each VDD or GND at random, at least spacing_mm apart in 8 x 12 mm of a 30 x 20 mm plane pair. At the
    re-review's HEAD Fast and Standard refused every such field with 60 vias (check_shorts: the merge folded via
    faces onto their antipads' faces)."""
    import random

    from emsolver.model import Via

    rnd = random.Random(seed)
    pts: list[tuple[float, float, str]] = []
    while len(pts) < n:
        x, y = rnd.uniform(8, 16), rnd.uniform(4, 16)
        if all((x - a) ** 2 + (y - b) ** 2 >= spacing_mm ** 2 for a, b, _ in pts):
            pts.append((x, y, rnd.choice(["VDD", "GND"])))
    vias = [Via(net, (x * MM, y * MM), 0.4e-3, 0.2e-3, ("F.Cu", "B.Cu")) for x, y, net in pts]
    parts = [{"ref": "U1", "kind": "load", "at": (24 * MM, 10 * MM), "pkg": "0402",
              "pins": [(-0.5 * MM, 0.0, "VDD", True), (0.5 * MM, 0.0, "GND", True)]},
             {"ref": "C1", "kind": "decap", "at": (4 * MM, 10 * MM), "pkg": "0402",
              "pins": [(-0.5 * MM, 0.0, "VDD", True), (0.5 * MM, 0.0, "GND", True)]}]
    return plane_pair_board(a=30 * MM, b=20 * MM, d=0.2 * MM, parts=parts, vias=vias)


@pytest.mark.parametrize("name", PRESET_NAMES)
def test_a_via_field_is_not_shorted_by_the_merge(name):
    """An irregular two-net via field: the merge must not fold a via's prism face onto its antipad's face (the via
    then touches the other net's plane, and check_shorts refuses the mesh: Task 20a re-review 1 found Fast and
    Standard refused 8 of 8 such fields with 60 vias). On Standard and Fast every through via's prism and antipad
    faces are kept as lines (mesh._pinned), thinned so that no two kept lines are closer than min_space: the field
    builds on every preset, each via's faces snap to distinct lines, and no x or y cell is below min_space (the time
    step is not cut)."""
    m = _model(_via_field(), name)
    mesh = build_mesh(m, 1e9)
    if name != "fine":
        assert min(np.min(np.diff(mesh.x)), np.min(np.diff(mesh.y))) >= m.min_space * (1 - 1e-9)
    xs, ys = np.sort(mesh.x), np.sort(mesh.y)
    for x, y, s, _, _ in m.vias:
        a = antipad_half(s)
        for lines, c in ((xs, x), (ys, y)):
            near = [lines[np.argmin(np.abs(lines - v))] for v in (c - a, c - s / 2, c + s / 2, c + a)]
            assert near[0] < near[1] < near[2] < near[3], (name, x, y)


def _escaped_0201():
    """A 0201-like decap (C1: two 0.5 mm pads 0.18 mm apart, as _small_gap_part) whose pads escape outward along x on
    0.2 mm tracks, 0.6 mm long, to a 0.3 mm drill via each: escapes narrower than the via prism (side 0.275 mm),
    the demo's C30 (Task 20a's FastHenry arbitration). U1 as _small_gap_part, a via in each pad."""
    from emsolver.model import Track, Via

    board = plane_pair_board(a=20 * MM, b=16 * MM, d=0.2 * MM, parts=[
        _small_gap_part("U1", "load", 14, 8),
        {"ref": "C1", "kind": "decap", "at": (6 * MM, 8 * MM), "pkg": "0201",
         "pins": [(-0.34 * MM, 0.0, "VDD", False), (0.34 * MM, 0.0, "GND", False)]}])
    tracks, vias = [], []
    for net, x_pad, x_via in (("VDD", 5.66, 5.06 - 0.25), ("GND", 6.34, 6.94 + 0.25)):
        tracks.append(Track("F.Cu", net, (x_pad * MM, 8 * MM), (x_via * MM, 8 * MM), 0.2e-3))
        vias.append(Via(net, (x_via * MM, 8 * MM), 0.55e-3, 0.3e-3, ("F.Cu", "B.Cu")))
    return dataclasses.replace(board, tracks=[*board.tracks, *tracks], vias=[*board.vias, *vias])


@pytest.mark.parametrize("name", PRESET_NAMES)
def test_escapes_keep_their_width_on_the_mesh(name):
    """An escape narrower than the via prism got one mesh line across it (its edges, under MIN_EDGE_M long, set no
    line; the nearest lines were the prism's faces, outside it), so openEMS drew it as a thin wire: the demo's 0201
    C30 read its mounting loop +14..+20 % against FastHenry, +6 / +1 % with lines at the escape's edges (Task 20a's
    FastHenry arbitration, its lines ESCAPE_INSET_M, 1 um, inside each edge). On every preset each axis-parallel
    escape's two long edges are mesh lines (kept through the merge), ESCAPE_INSET_M inside them, so the strip has its
    width on the mesh and no line lies on its boundary; the model records the escapes (FwModel.escapes)."""
    board = _escaped_0201()
    m = _model(board, name)
    mesh = build_mesh(m, F_TOP)
    for t in board.tracks:
        y0, y1 = t.start[1] - t.width / 2, t.start[1] + t.width / 2
        assert _has_line(mesh.y, y0 + ESCAPE_INSET_M) and _has_line(mesh.y, y1 - ESCAPE_INSET_M), (name, t)
    assert sorted(m.escapes) == sorted(("F.Cu", *t.start, *t.end, t.width) for t in board.tracks)


def test_an_escape_two_min_space_wide_is_one_cell_on_fast():
    """The lines just inside an escape's edges (ESCAPE_INSET_M) leave an escape 2 min_space wide (the demo's 0201
    C30, 0.2 mm on Fast) one cell under 2 min_space across, which the grading cannot split: with its lines on the
    edges the cell was 2 min_space, split into two min_space cells, and the cells graded back from them cost the
    demo's Fast check mesh 8 % (771,552 against 712,896 cells; Task 20a fix round 2)."""
    from emsolver.io.kicad import load_kicad_pcb
    from emsolver.project import load_project

    root = Path(__file__).resolve().parents[2]
    p = load_project(root / "examples" / "demo" / "demo.project.toml")
    board = load_kicad_pcb(p.board_path)
    m = _model(board, "fast", p.rails[0], sorted({q.ref for q in board.pads if q.ref.startswith("C")}))
    mesh = build_mesh(m, 1e9)
    narrow = 0
    for _, x0, y0, x1, y1, w in m.escapes:
        if abs(x1 - x0) < 1e-12 < abs(y1 - y0) and w <= 2 * m.min_space * (1 + 1e-9):
            narrow += 1
            inside = mesh.x[(mesh.x > x0 - w / 2) & (mesh.x < x0 + w / 2)]
            assert inside.size == 2, (x0, w, inside)
    assert narrow >= 2  # C30's two escapes


@pytest.mark.parametrize("name", PRESET_NAMES)
def test_demo_escapes_have_two_lines_across(name):
    """On the demo board every axis-parallel escape has at least two mesh lines across it on every preset, so none is
    a thin wire. Where a line kept exactly lies closer than min_space outside an escape's edge (U1's GND escapes,
    0.25 mm wide, run between their post's edges 52 um outside them), the escape's line moves inside it to min_space
    from that line (two lines 0.154 mm apart on Fast; with only its edges tried, Fast had one line there)."""
    from emsolver.io.kicad import load_kicad_pcb
    from emsolver.project import load_project

    root = Path(__file__).resolve().parents[2]
    p = load_project(root / "examples" / "demo" / "demo.project.toml")
    board = load_kicad_pcb(p.board_path)
    spec = p.rails[0]
    decaps = sorted({q.ref for q in board.pads if q.ref.startswith("C")})
    m = _model(board, name, spec, decaps)
    mesh = build_mesh(m, 1e9)
    straight = 0
    for _, x0, y0, x1, y1, w in m.escapes:
        for k, lines in ((0, mesh.x), (1, mesh.y)):
            if abs((x1, y1)[k] - (x0, y0)[k]) < 1e-12 and abs((x1, y1)[1 - k] - (x0, y0)[1 - k]) > 1e-12:
                c = (x0, y0)[k]
                straight += 1
                assert np.count_nonzero(np.abs(lines - c) <= w / 2 + 1e-12) >= 2, (name, x0, y0, x1, y1, w)
    assert straight >= 14


# The run cache key of the thin-copper board's Fine model (default build, R_t 0.5 ohm, F_TOP) as the code before
# presets (1e12d73) gives it: computed there, and unchanged since (Task 20a fix 1).
PRE_PRESET_FINE_KEY = "308792d4c06c7b50c1d5beaa260ebc7f025a3b88ec43f0ad7a61b925713ba68e"


def test_preset_in_the_cache_key():
    """The preset is part of the run cache's key: the same model and mesh under another preset's name is another
    key; fine's key has no preset in it: the key a Fine model had before presets, to the digit (the recorded
    validation runs and every Fine run cached since stay valid)."""
    m = _model(_thin_copper(_board()), "fast")
    mesh = build_mesh(m, F_TOP)
    k_fast = FwCache.key(m, mesh, 0.5, F_TOP)
    m.preset = "standard"
    k_std = FwCache.key(m, mesh, 0.5, F_TOP)
    m.preset = "fine"
    assert len({k_fast, k_std, FwCache.key(m, mesh, 0.5, F_TOP)}) == 3
    fine = _model(_thin_copper(_board()))
    assert FwCache.key(fine, build_mesh(fine, F_TOP), 0.5, F_TOP) == PRE_PRESET_FINE_KEY


def test_mesh_refuses_a_model_of_an_unknown_preset():
    m = _model(_thin_copper(_board()))
    m.preset = "coarse"
    with pytest.raises(FullwaveError, match="unknown mesh preset"):
        build_mesh(m, F_TOP)
