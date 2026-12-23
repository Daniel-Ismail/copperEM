"""Plane voltage maps from the plane model (pdn/plane/planemap.py; spec §5.5, Task 13): one per cavity, |V| per 1 A
into the sign-off port with the elements attached, NaN outside the cavity's copper; the pieces behind them (port
currents with the elements attached, their split over the branch networks, the cells' voltages from a direct solve);
pdn.planemap's dispatch on plane_model.

Boards: plane_pair_board (VDD In2 over GND In1, d 0.2 mm) 30 x 20 mm, or an L of the same size, with a two-pin load U1
(one VDD via: its current enters the cavity at one point), a decap C1 and a VRM U5; the rectangle with its GND plane
split by a gap narrower than a mesh cell (two islands sharing the cells over it); the six-layer GND/VDD/GND board for
two cavities. Units: m; MM converts."""

from __future__ import annotations

import dataclasses
import math
import time
from functools import cache
from pathlib import Path

import numpy as np
import pytest
import shapely
from cases import plane_pair_board, six_layer_gnd_vdd_gnd
from shapely.geometry import Polygon

from emsolver.dc import DcSetupError
from emsolver.pdn import planemap as legacy
from emsolver.pdn.elements import Decap, Vrm
from emsolver.pdn.plane import cavities
from emsolver.pdn.plane import run as pr
from emsolver.pdn.plane.direct import v_cells_direct, z_vias_direct
from emsolver.pdn.plane.network import column_currents, port_columns, port_currents, z_board, z_elements, z_in
from emsolver.pdn.plane.planemap import _sample, plane_maps
from emsolver.project import RailSpec

MM = 1e-3
F_MAX = 100e6
DECAPS = [Decap("C1 group 100n 0402", 1, 100e-9, 0.02, 0.5e-9, 0.9, "datasheet", True, ("C1",))]
VRM = Vrm(1e-3, 1e-9, "default")
L_SHAPE = [(0.0, 0.0), (30 * MM, 0.0), (30 * MM, 10 * MM), (10 * MM, 10 * MM), (10 * MM, 20 * MM), (0.0, 20 * MM)]


def _two_pin(ref, kind, x, y):  # VDD pad left, GND pad right, 1 mm apart, a via in each pad (one VDD node)
    return {"ref": ref, "kind": kind, "at": (x * MM, y * MM), "pkg": "Capacitor_SMD:C_0402_1005Metric",
            "value": "100n", "pins": [(-0.5 * MM, 0.0, "VDD", True), (0.5 * MM, 0.0, "GND", True)]}


def _vrm(ref, x, y):  # two VDD pins left, two GND pins right, a via in each pad
    pins = [(-MM, -0.5 * MM, "VDD", True), (-MM, 0.5 * MM, "VDD", True), (MM, -0.5 * MM, "GND", True),
            (MM, 0.5 * MM, "GND", True)]
    return {"ref": ref, "kind": "vrm", "at": (x * MM, y * MM), "pkg": "QFN", "pins": pins}


def _spec(**kw):
    return RailSpec("VDD", 1.0, "U5", [("U1", 1.0)], port_ref="U1", **kw)


@cache
def _rect():
    parts = [_two_pin("U1", "load", 12, 9), _two_pin("C1", "decap", 26, 16), _vrm("U5", 4, 4)]
    return plane_pair_board(a=30 * MM, b=20 * MM, d=0.2e-3, parts=parts)


@cache
def _l_board():
    parts = [_two_pin("U1", "load", 5, 5), _two_pin("C1", "decap", 25, 5), _vrm("U5", 5, 15)]
    return plane_pair_board(a=0.0, b=0.0, d=0.2e-3, outline=L_SHAPE, parts=parts)


@cache
def _six():
    parts = [_two_pin("U1", "load", 20, 20), _two_pin("C1", "decap", 35, 25), _vrm("U5", 8, 8)]
    return six_layer_gnd_vdd_gnd(stitch=[(x * MM, y * MM) for x in (5, 25, 45) for y in (5, 35)], parts=parts)


@cache
def _split(xa, xb):
    """_rect with its GND plane split: island A x < xa (U1 and U5), island B x > xb (C1); xa, xb in mm."""
    board = _rect()
    gnd = [[(0.0, 0.0), (xa * MM, 0.0), (xa * MM, 20 * MM), (0.0, 20 * MM)],
           [(xb * MM, 0.0), (30 * MM, 0.0), (30 * MM, 20 * MM), (xb * MM, 20 * MM)]]
    return dataclasses.replace(board, zones=[board.zones[0], dataclasses.replace(board.zones[1], filled=gnd)])


def _board(name):
    return {"rect": _rect, "L": _l_board, "six": _six}[name]()


@cache
def _run(name):
    return pr.run_pdn_plane(_board(name), _spec(), DECAPS, VRM, 0.05, F_MAX)


def _centres(m):
    xs = (m.x0_mm + (np.arange(m.nx) + 0.5) * m.h_mm) * MM
    ys = (m.y0_mm + (np.arange(m.ny) + 0.5) * m.h_mm) * MM
    return np.meshgrid(xs, ys)


def _signoff(name):
    """The run on board `name`, its cache entry and its sign-off mesh (what the maps use); the run again when other
    boards' entries pushed this one out of the cache (CACHE_SIZE)."""
    r = _run(name)
    if r.z_board_key not in pr._CACHE:
        pr.run_pdn_plane(_board(name), _spec(), DECAPS, VRM, 0.05, F_MAX)
    plane = pr._CACHE[r.z_board_key]
    return r, plane, pr.signoff_mesh(plane, "U1")


# ---- the maps --------------------------------------------------------------------------------------------------

def test_planemap_peak_at_load_rect():
    """On a rectangle well below its first resonance, the decap drawing the current away: |V| is largest where the
    load's current enters, at its via's cell (within one cell of the sign-off mesh)."""
    r, _, fld = _signoff("rect")
    i = int(np.argmin(np.abs(np.log(r.f / 5e7))))
    f = float(r.f[i])
    (m,) = plane_maps(_rect(), _spec(), DECAPS, VRM, f, 96)
    assert m.cavity == "In1.Cu/In2.Cu" and m.z_ohm.dtype == np.float32 and m.z_ohm.shape == (m.ny, m.nx)
    assert (m.x0_mm, m.y0_mm) == pytest.approx((0.0, 0.0), abs=1e-9) and m.h_mm == pytest.approx(30 / 96)
    assert (m.nx, m.ny) == (96, 64)
    x, y = _centres(m)
    k = np.unravel_index(np.nanargmax(m.z_ohm), m.z_ohm.shape)
    via = (11.5 * MM, 9 * MM)  # U1's VDD pad and via: its port position too
    assert m.port_mm == pytest.approx((11.5, 9.0))
    h = fld.sys.h
    assert max(abs(x[k] - via[0]), abs(y[k] - via[1])) <= h + 0.5 * m.h_mm * MM, (x[k], y[k], h)
    far = np.nanmin(m.z_ohm)
    assert np.nanmax(m.z_ohm) > 1.5 * far  # a real gradient, not a flat map
    # linked to the Z(f) curve: the port's |V| is the run's |Z_in| at that frequency
    assert m.z_port_ohm == pytest.approx(r.z[i], rel=1e-6)
    assert [p[0] for p in m.ports_mm] == ["C1", "U1", "U5"]
    assert {n: (a, b) for n, a, b in m.ports_mm}["C1"] == pytest.approx((25.5, 16.0))


def test_planemap_nan_outside_l_shape():
    (m,) = plane_maps(_l_board(), _spec(), DECAPS, VRM, 2e7, 96)
    x, y = _centres(m)
    inside = shapely.contains_xy(Polygon(L_SHAPE), x, y)
    assert inside.any() and (~inside).any()
    assert np.array_equal(np.isfinite(m.z_ohm), inside)
    assert (m.z_ohm[inside] > 0).all()
    assert m.h_mm == pytest.approx(30 / 96) and (m.nx, m.ny) == (96, 64)


def test_planemap_one_per_cavity():
    """GND In1 / VDD In2 / GND In3: two cavities sharing the VDD plate, tied by the GND stitches; every port enters the
    upper one (its vias' first cavity), the lower one is driven through the stitches."""
    board = _six()
    assert _signoff("six")[0].model == "2d"
    maps = plane_maps(board, _spec(), DECAPS, VRM, 3e7, 64)
    assert [m.cavity for m in maps] == ["In1.Cu/In2.Cu", "In2.Cu/In3.Cu"]
    assert sorted(p[0] for p in maps[0].ports_mm) == ["C1", "U1", "U5"] and maps[1].ports_mm == []
    for m in maps:  # the full 50 x 40 mm rectangle is copper in both (the raster's last row lies past its edge)
        x, y = _centres(m)
        inside = (x < 50 * MM) & (y < 40 * MM)
        assert np.array_equal(np.isfinite(m.z_ohm), inside) and (m.z_ohm[inside] > 0).all()
        assert m.port_mm == maps[0].port_mm and m.z_port_ohm == maps[0].z_port_ohm


@pytest.mark.parametrize(("xa", "xb", "more"), [(15.2, 15.3, "B"), (15.4, 15.45, "A")],
                         ids=["A-column-in-a-cell-mostly-B", "B-column-in-a-cell-mostly-A"])
def test_planemap_split_narrower_than_a_cell(xa, xb, more, monkeypatch):
    """A GND split narrower than a mesh cell: the cell over it holds an unknown of each island (`more` has the more
    copper there), and each raster centre takes the voltage of the island whose copper holds it. Island B carries no
    current (C1 alone, nothing driven): its voltage is 0; island A's is the load's field. The fringing switch is off
    (cavities.FRINGING): `more` is set by the copper as drawn; grown by 0.09 mm each, both islands reach across the
    0.05-0.1 mm split."""
    monkeypatch.setattr(cavities, "FRINGING", False)
    board = _split(xa, xb)
    (m,) = plane_maps(board, _spec(), DECAPS, VRM, 2e7, 96)
    sys = pr.signoff_mesh(pr.plane_entry(board, _spec(), DECAPS), "U1").sys
    assert len(sys.grids) == len(sys.part_polys) == 2
    gap = 0.5 * (xa + xb) * MM
    cov = {}
    for name, p in zip("AB", np.argsort([poly.bounds[0] for poly in sys.part_polys])):
        g = sys.grids[p]
        i, j = math.floor((gap - g.x0) / g.h), g.ny // 2
        assert sys.node_index[p][j, i] >= 0  # an unknown of each island in the cell over the gap
        cov[name] = g.coverage[j, i]
        cell = (g.x0 + i * g.h, g.x0 + (i + 1) * g.h)
    assert max(cov, key=cov.get) == more, cov
    x, _ = _centres(m)
    on_a, on_b = x < xa * MM, x > xb * MM
    cols = x[0]
    a = int(np.flatnonzero(cols < xa * MM)[-1])  # A's last column, then B's first: both centres in the gap's cell
    b = int(np.flatnonzero(cols > xb * MM)[0])
    assert cell[0] <= cols[a] < xa * MM < xb * MM < cols[b] < cell[1], (cols[a], cols[b], cell)
    assert np.array_equal(np.isfinite(m.z_ohm), on_a | on_b)
    np.testing.assert_allclose(m.z_ohm[:, a], m.z_ohm[:, a - 1], rtol=1e-2)  # A's voltage, as its neighbour's
    assert np.nanmin(m.z_ohm[on_a]) > 0.1 * m.z_port_ohm
    assert np.nanmax(m.z_ohm[on_b]) < 1e-12 * m.z_port_ohm  # B's voltage: none


def test_planemap_edge_fallback_stays_on_its_island():
    """A centre on an island's copper whose mesh cell has no unknown of that island takes the island's nearest
    unknown, not the other island's nearer one (the cell over the gap stripped of island A's unknown)."""
    sys = pr.signoff_mesh(pr.plane_entry(_split(15.2, 15.3), _spec(), DECAPS), "U1").sys
    a = int(np.argmin([poly.bounds[0] for poly in sys.part_polys]))
    g = sys.grids[a]
    j = g.ny // 2
    x, y = np.array([15.15 * MM]), np.array([g.y0 + (j + 0.5) * g.h])  # on A, about h / 4 from B's unknown's centre
    i = math.floor((x[0] - g.x0) / g.h)
    idx = sys.node_index[a].copy()
    assert idx[j, i] >= 0 and idx[j, i - 1] >= 0
    idx[j, i] = -1
    stripped = dataclasses.replace(sys, node_index=[idx if p == a else n for p, n in enumerate(sys.node_index)])
    assert _sample(stripped, 0, x, y).tolist() == [sys.node_index[a][j, i - 1]]


def test_planemap_reuses_the_runs_cache_entry(monkeypatch):
    board = _rect()
    _signoff("rect")
    built = []
    monkeypatch.setattr(pr, "_build", lambda *a, **k: built.append(a) or pytest.fail("rebuilt"))
    plane_maps(board, _spec(), DECAPS, VRM, 1e7, 32)
    assert not built


def test_planemap_builds_the_entry_when_cold():
    """No run yet: the cache entry is built as run_pdn_plane builds it, and the run then finds it."""
    board = plane_pair_board(a=30 * MM, b=20 * MM, d=0.2e-3,
                             parts=[_two_pin("U1", "load", 15, 10), _two_pin("C1", "decap", 5, 5), _vrm("U5", 25, 15)])
    before = set(pr._CACHE)
    (m,) = plane_maps(board, _spec(), DECAPS, VRM, 1e7, 48)
    (key,) = set(pr._CACHE) - before
    built = len(pr._CACHE)
    r = pr.run_pdn_plane(board, _spec(), DECAPS, VRM, 0.05, F_MAX)
    assert r.z_board_key == key and len(pr._CACHE) == built
    assert np.isfinite(m.z_ohm).all() and m.z_port_ohm > 0


def test_planemap_attaches_the_elements():
    """The elements change the map: with C1 at 10 x its value the map is not the same, and the port's value is the
    run's |Z_in| with those elements."""
    board = _rect()
    r, _, _ = _signoff("rect")
    big = [dataclasses.replace(DECAPS[0], c=DECAPS[0].c * 10)]
    rb = pr.run_pdn_plane(board, _spec(), big, VRM, 0.05, F_MAX)
    i = int(np.argmin(np.abs(np.log(rb.f / 3e6))))
    (a,) = plane_maps(board, _spec(), DECAPS, VRM, float(rb.f[i]), 48)
    (b,) = plane_maps(board, _spec(), big, VRM, float(rb.f[i]), 48)
    assert not np.allclose(a.z_ohm, b.z_ohm, rtol=1e-3)
    assert b.z_port_ohm == pytest.approx(rb.z[i], rel=1e-6)
    assert a.z_port_ohm == pytest.approx(abs(np.interp(rb.f[i], r.f, r.z)), rel=1e-2)


# ---- the pieces: port currents, their split over the branches, the cells' voltages -----------------------------

def test_port_currents_with_elements_attached():
    _, plane, fld = _signoff("rect")
    kept, _ = pr._kept(fld, plane)
    ports = [plane.ports[i] for i in kept]
    cols = port_columns(fld.sys)
    load = next(k for k, p in enumerate(ports) if p.ref == "U1")
    f = np.array([2e7])
    zb, _, _ = z_board(fld.z_vias(f, 1.0), f, plane.ports, plane.branches, cols)
    zel = z_elements(f, ports, pr._element_decaps(_rect(), _spec(), DECAPS), VRM)
    i = port_currents(zb, zel, load)
    assert i.shape == (1, len(ports)) and i[0, load] == 1
    v = zb[0] @ i[0]
    assert v[load] == pytest.approx(z_in(zb, zel, load)[0], rel=1e-12)  # the load's voltage is Z_in
    for k in range(len(ports)):  # each element's voltage is its own drop: V_E = -Z_el I_E; open ports carry none
        if k != load:
            if np.isfinite(zel[0, k]):
                assert v[k] == pytest.approx(-zel[0, k] * i[0, k], rel=1e-9)
            else:
                assert i[0, k] == 0


def test_column_currents_split_each_port_current_over_its_vias():
    _, plane, fld = _signoff("rect")
    kept, _ = pr._kept(fld, plane)
    cols = port_columns(fld.sys)
    f = 2e7
    zv = fld.z_vias(np.array([f]), 1.0)[0]
    zb, _, _ = z_board(zv[None], np.array([f]), plane.ports, plane.branches, cols)
    rng = np.random.default_rng(1)
    i_port = rng.standard_normal(len(kept)) + 1j * rng.standard_normal(len(kept))
    i_cols, v_port = column_currents(zv, f, plane.ports, plane.branches, cols, i_port)
    assert i_cols.shape == (fld.vp,) and v_port.shape == (len(kept),)
    np.testing.assert_allclose(v_port, zb[0] @ i_port, rtol=1e-10)  # the system of z_board: V = Z_board I
    for k, p in zip(kept, (plane.ports[i] for i in kept)):  # KCL at each port's tie
        mine = [cols[(n.key, n.cavity)] for n in p.nodes if (n.key, n.cavity) in cols]
        assert i_cols[mine].sum() == pytest.approx(i_port[kept.index(k)], rel=1e-10)


@pytest.mark.parametrize("board", ["rect", "six"])
def test_cell_voltages_match_the_via_level_solve(board):
    """v_cells_direct's port-column voltages are z_vias_direct's Z times the currents (one factorisation path); the
    six-layer board carries stitch runs, whose currents the solve keeps as unknowns."""
    _, _, fld = _signoff(board)
    sys = fld.sys
    rng = np.random.default_rng(2)
    i = rng.standard_normal(fld.vp) + 1j * rng.standard_normal(fld.vp)
    for f in (1e6, 3e8):
        v, v_cols = v_cells_direct(sys, f, i, dl=fld.dl)
        assert v.shape == (len(sys.c_geom),) and v_cols.shape == (fld.vp,)
        np.testing.assert_allclose(v_cols, z_vias_direct(sys, f, dl=fld.dl) @ i, rtol=1e-9)
    if board == "six":
        assert sys.run_cols.shape[1] > 0


# ---- pdn.planemap's dispatch -------------------------------------------------------------------------------------

def test_dispatch_on_plane_model():
    """pdn.planemap.plane_maps: the legacy map (pdn.planemap.plane_map, unchanged, now naming its cavity and port) with
    plane_model "cavity", the plane model's maps with "2d"."""
    board = _rect()
    _signoff("rect")
    cavity = legacy.plane_maps(board, _spec(plane_model="cavity"), DECAPS, VRM, 2e7, 48)
    one = legacy.plane_map(board, _spec(plane_model="cavity"), DECAPS, VRM, 2e7, 48)
    assert len(cavity) == 1 and np.array_equal(cavity[0].z_ohm, one.z_ohm, equal_nan=True)
    assert cavity[0].cavity == "In1.Cu/In2.Cu" and cavity[0].ports_mm == [("U1", *one.port_mm)]
    two = legacy.plane_maps(board, _spec(), DECAPS, VRM, 2e7, 48)
    mine = plane_maps(board, _spec(), DECAPS, VRM, 2e7, 48)
    assert len(two) == 1 and np.array_equal(two[0].z_ohm, mine[0].z_ohm, equal_nan=True)
    assert two[0].z_port_ohm == mine[0].z_port_ohm != one.z_port_ohm  # another model
    assert not np.allclose(two[0].z_ohm, one.z_ohm, equal_nan=True)


def test_falls_back_to_the_legacy_map_as_the_run_does():
    """No cavity: the legacy map's error, as the RPC reports it; the sign-off port not in the plane model: the legacy
    map (run_pdn_plane gives the legacy curve there)."""
    board = _rect()
    no_gnd = dataclasses.replace(board, zones=[z for z in board.zones if z.net == "VDD"])
    with pytest.raises(DcSetupError, match="no plane pair for VDD/GND"):
        plane_maps(no_gnd, _spec(), DECAPS, VRM, 2e7, 48)
    u1 = [v for v in board.vias if 11 * MM < v.center[0] < 13 * MM and 8.5 * MM < v.center[1] < 9.5 * MM]
    assert len(u1) == 2  # U1's two vias: 11.5 and 12.5 x 9 mm
    no_u1 = dataclasses.replace(board, vias=[v for v in board.vias if v not in u1])
    assert pr.run_pdn_plane(no_u1, _spec(), DECAPS, VRM, 0.05, F_MAX).model == "cavity"
    (m,) = plane_maps(no_u1, _spec(), DECAPS, VRM, 2e7, 48)
    ref = legacy.plane_map(no_u1, _spec(), DECAPS, VRM, 2e7, 48)
    assert np.array_equal(m.z_ohm, ref.z_ohm, equal_nan=True) and m.z_port_ohm == ref.z_port_ohm


@pytest.mark.perf
def test_planemap_under_half_second():
    """Spec §9: a plane map at one frequency within 0.5 s, on the demo board after its run (the cursor's use)."""
    from emsolver.io.kicad import load_kicad_pcb
    from emsolver.pipeline import pdn_models, run_pdn_rail
    from emsolver.project import load_project

    p = load_project(Path(__file__).resolve().parents[2] / "examples" / "demo" / "demo.project.toml")
    board, spec = load_kicad_pcb(p.board_path), p.rails[0]
    r = run_pdn_rail(board, spec)
    assert r.model == "2d"
    decaps, vrm, _, _ = pdn_models(board, spec)
    f = r.markers["M1"][0] if r.markers["M1"] else 2e7
    t = time.perf_counter()
    maps = plane_maps(board, spec, decaps, vrm, f, 96)
    dt = time.perf_counter() - t
    print(f"plane map at {f:.4g} Hz: {dt:.3f} s, {len(maps)} cavities")
    assert dt < 0.5 and math.isfinite(maps[0].z_port_ohm)
