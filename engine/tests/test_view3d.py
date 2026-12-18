"""view3d.scene: the focused 3D scene payload (spec 5.1)."""

import base64
import io
import json
import math
import time
from pathlib import Path

import numpy as np
import pytest
from cases import (
    board_with,
    large_8layer_board,
    realistic_4layer_board,
    two_layer_stackup,
)
from emsolver import rpc, view3d
from emsolver.geometry import _as_multi, _shapes
from emsolver.model import Pad, Zone
from emsolver.project import RailSpec
from shapely.geometry import MultiPolygon, Point, Polygon, box

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "examples" / "demo" / "demo.kicad_pcb"
# U1 alone: the demo's U5 GND pad sits on an unfilled zone, so the full rail's return cannot be solved (ruling R2)
RAIL_U1 = {"net": "+0V85_CORE", "ref_net": "GND", "voltage": 0.85, "source": {"ref": "U3"},
           "sinks": [{"ref": "U1", "current_a": 9.0}], "budget_pct": 3.0, "load_step_a": 3.0, "temp_c": 45.0}
RAIL_NET, REF_NET = "+0V85_CORE", "GND"


def _close(s: rpc.Server) -> None:
    s.pool.shutdown(wait=True)
    s.job_pool.shutdown(wait=True)
    s.return_pool.shutdown(wait=True)


@pytest.fixture(scope="module")
def srv():
    """An in-process server with the demo open and one DC job (rail + its GND return) of RAIL_U1."""
    s = rpc.Server(io.StringIO())
    bid = s.m_board_open({"path": str(DEMO)})["board_id"]
    job = s.m_dc_run({"board_id": bid, "rail": RAIL_U1})["job_id"]
    r = s.m_dc_result({"job_id": job})
    assert r["return"] is not None, r["return_error"]
    yield s, bid, job
    _close(s)


def _scene(s, bid, **kw):
    return s.m_view3d_scene({"board_id": bid, "rail": RAIL_U1, **kw})


def _dump(scene) -> str:
    return json.dumps(scene, allow_nan=False, default=rpc._json_default)


def _f32(b64: str) -> np.ndarray:
    return np.frombuffer(base64.b64decode(b64), dtype="<f4")


def _all_points(scene):
    for layer in scene["layers"]:
        for net in layer["nets"].values():
            for poly in net["rings"]:
                for ring in [poly["outer"], *poly["holes"]]:
                    yield from ring


def test_scene_only_rail_and_ref_nets(srv):
    s, bid, _ = srv
    sc = _scene(s, bid)
    assert sc["empty_reason"] is None
    assert [c["name"] for c in sc["stackup"]["copper"]] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert len(sc["stackup"]["dielectrics"]) == 3
    assert sc["stackup"]["dielectrics"][0] == {"thickness_mm": 0.1, "material": "FR4", "eps_r": 3.9}
    # z_top_mm positive down from the top surface of F.Cu: F.Cu 0, In1.Cu below F.Cu (35 um) + prepreg (0.1 mm)
    z = {c["name"]: c["z_top_mm"] for c in sc["stackup"]["copper"]}
    assert z["F.Cu"] == 0 and z["In1.Cu"] == pytest.approx(0.135)
    nets = {n for layer in sc["layers"] for n in layer["nets"]}
    assert nets == {RAIL_NET, REF_NET}
    assert [layer["name"] for layer in sc["layers"]] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]  # stackup order
    for layer in sc["layers"]:
        assert list(layer["nets"]) == [n for n in (RAIL_NET, REF_NET) if n in layer["nets"]]  # rail, then ref
    assert sc["vias"] and {v["net"] for v in sc["vias"]} <= {RAIL_NET, REF_NET}
    assert [d["ref"] for d in sc["decaps"]] == ["C10", "C11", "C30", "C31", "C32", "C33"]  # natural ref order
    for d in sc["decaps"]:
        assert {p["net"] for p in d["pads"]} == {RAIL_NET, REF_NET}
        assert d["mount"] is not None and d["mount"]["ref"] == d["ref"] and "used_in_pdn" in d["mount"]
    # ruling P3: with computed_mount_l off the loops are still computed for display, none used by the PDN
    assert not any(d["mount"]["used_in_pdn"] for d in sc["decaps"])
    on = s.m_view3d_scene({"board_id": bid, "rail": {**RAIL_U1, "computed_mount_l": True}})
    assert any(d["mount"]["used_in_pdn"] for d in on["decaps"])


def test_group_best_h_is_over_the_whole_rail(srv):
    """Ruling R10: a mount record's group_best_h is the lowest mount_h of its group over the whole rail (parts with an
    error left out), not only among the decaps in the region."""
    s, bid, _ = srv
    whole = {d["ref"]: d["mount"] for d in _scene(s, bid)["decaps"]}
    best = {}
    for m in whole.values():
        if m["error"] is None and m["mount_h"] is not None:
            best[m["group"]] = min(best.get(m["group"], math.inf), m["mount_h"])
    for m in whole.values():
        assert m["group_best_h"] == best[m["group"]]
    # a region holding only C11 and C33 (pads at y 24.5 and 17.8): their groups' best parts (C10, C30) lie outside it
    sc = _scene(s, bid, region_mm=[17.0, 17.5, 67.0, 25.0])
    refs = [d["ref"] for d in sc["decaps"]]
    assert "C10" not in refs and "C30" not in refs and {"C11", "C33"} <= set(refs)
    for d in sc["decaps"]:
        assert d["mount"]["group_best_h"] == best[d["mount"]["group"]]
    assert whole["C11"]["mount_h"] > best[whole["C11"]["group"]]


def test_group_best_h_skips_errors():
    ok = {"ref": "C1", "group": "a", "mount_h": 3e-10, "error": None}
    worse = {"ref": "C2", "group": "a", "mount_h": 5e-10, "error": None}
    bad = {"ref": "C3", "group": "a", "mount_h": 1e-10, "error": "not locally connected: ..."}
    alone = {"ref": "C4", "group": "b", "mount_h": None, "error": "no plane pair for this rail"}
    assert view3d.group_best_h([ok, worse, bad, alone]) == {"a": 3e-10, "b": None}


def test_region_clips_rings(srv):
    s, bid, job = srv
    whole = _scene(s, bid)
    x0, y0, x1, y1 = whole["region_mm"]
    region = [x0 + (x1 - x0) * 0.3, y0 + (y1 - y0) * 0.2, x0 + (x1 - x0) * 0.6, y0 + (y1 - y0) * 0.7]
    sc = _scene(s, bid, region_mm=region, dc_job_id=job)
    assert sc["region_mm"] == [round(v, 6) for v in region]
    pts = list(_all_points(sc))
    assert pts
    assert all(region[0] - 1e-6 <= x <= region[2] + 1e-6 and region[1] - 1e-6 <= y <= region[3] + 1e-6 for x, y in pts)
    assert len(pts) < len(list(_all_points(whole)))
    for v in sc["vias"]:
        assert region[0] <= v["at_mm"][0] <= region[2] and region[1] <= v["at_mm"][1] <= region[3]
    assert len(sc["vias"]) < len(whole["vias"])
    # every J grid lies inside the region (to one cell)
    for layer in sc["layers"]:
        for net in layer["nets"].values():
            g = net["j"]["grid"]
            assert g["x0_mm"] >= region[0] - g["h_mm"] and g["x0_mm"] + g["nx"] * g["h_mm"] <= region[2] + g["h_mm"]
            assert g["y0_mm"] >= region[1] - g["h_mm"] and g["y0_mm"] + g["ny"] * g["h_mm"] <= region[3] + g["h_mm"]


def _circle_board(radius: float):
    disc = Point(0, 0).buffer(radius, quad_segs=1024)  # 4096 vertices
    zone = Zone("N", "F.Cu", [list(disc.exterior.coords)[:-1]])
    pads = [Pad("J1", "1", "N", ("F.Cu",), "rect", (0.0, 0.0), (1e-3, 1e-3), 0.0),
            Pad("J1", "2", "GND", ("B.Cu",), "rect", (0.0, 0.0), (1e-3, 1e-3), 0.0)]
    return board_with(pads=pads, zones=[zone], stackup=two_layer_stackup()), disc


def _polys(net_entry) -> MultiPolygon:
    return MultiPolygon([Polygon(p["outer"], p["holes"]) for p in net_entry["rings"]])


@pytest.mark.parametrize("radius, region_mm", [(10e-3, None), (150e-3, None), (150e-3, [-20.0, -20.0, 20.0, 20.0])])
def test_simplify_tolerance_bound(radius, region_mm):
    b, disc = _circle_board(radius)
    spec = RailSpec("N", 1.0, "J1", [("J1", 1.0)], ref_net="GND")
    region_m = None if region_mm is None else tuple(v / 1e3 for v in region_mm)
    sc = view3d.build_scene(b, spec, None, None, [], region_m)
    x0, y0, x1, y1 = sc["region_mm"]
    tol_mm = min(0.05, math.hypot(x1 - x0, y1 - y0) / 4000)
    assert view3d.simplify_tol((x0 / 1e3, y0 / 1e3, x1 / 1e3, y1 / 1e3)) == pytest.approx(tol_mm / 1e3)
    assert tol_mm <= 0.05
    got = _polys(sc["layers"][0]["nets"]["N"])
    want = Polygon([(x * 1e3, y * 1e3) for x, y in disc.exterior.coords]).intersection(
        Polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)]))
    assert got.hausdorff_distance(want) <= tol_mm + 2e-6  # + the 1 nm rounding and the copper's hairline closing
    n_pts = sum(len(p["outer"]) for p in sc["layers"][0]["nets"]["N"]["rings"])
    if tol_mm > 0.01:
        assert n_pts < 4096  # a coarse tolerance does simplify


def test_j_grid_at_most_512(srv):
    s, bid, job = srv
    sc = _scene(s, bid, dc_job_id=job)
    res = s.m_dc_result({"job_id": job})
    assert max(res["grid"]["nx"], res["grid"]["ny"]) > 512  # the demo's finest DC grid is larger than the cap
    seen = 0
    for layer in sc["layers"]:
        for net in layer["nets"].values():
            j = net["j"]
            assert j is not None
            g = j["grid"]
            assert g["nx"] <= 512 and g["ny"] <= 512
            a = _f32(j["a_per_mm"])
            assert a.size == g["nx"] * g["ny"]
            assert np.isfinite(a).any() and np.nanmin(a) >= 0
            seen += 1
    assert seen == sum(len(layer["nets"]) for layer in sc["layers"])


def test_block_average_ignores_no_copper_cells():
    j = np.arange(1.0, 13.0).reshape(3, 4)
    copper = np.ones((3, 4), bool)
    copper[0, 0] = False
    out = view3d.block_mean(np.where(copper, j, np.nan), 2)
    assert out.shape == (2, 2)
    assert out[0, 0] == pytest.approx((2 + 5 + 6) / 3)  # the no-copper cell is not averaged in as 0
    assert out[1, 1] == pytest.approx((11 + 12) / 2)  # the partial edge block averages what it has
    assert np.isnan(view3d.block_mean(np.full((2, 2), np.nan), 1)).all()  # no copper at all: NaN, no warning


def test_scene_cap_error_1006(srv, monkeypatch):
    s, bid, job = srv
    monkeypatch.setattr(view3d, "SCENE_CAP_BYTES", 1000)
    with pytest.raises(rpc.RpcError) as e:
        _scene(s, bid, dc_job_id=job)
    assert e.value.code == rpc.SCENE_TOO_LARGE == 1006
    assert e.value.message.startswith("scene is ") and e.value.message.endswith(
        " MB, over the 0.001 MB limit: pick a smaller region")


def test_scene_cap_message_never_rounds_down_to_the_cap(srv, monkeypatch):
    s, bid, job = srv
    monkeypatch.setattr(view3d, "encoded_size", lambda scene: 25_000_001)
    with pytest.raises(rpc.RpcError) as e:
        _scene(s, bid, dc_job_id=job)
    assert e.value.code == rpc.SCENE_TOO_LARGE
    assert e.value.message == "scene is 25.01 MB, over the 25 MB limit: pick a smaller region"


def test_scene_deterministic_bytes(srv):
    s, bid, job = srv
    a, b = _scene(s, bid, dc_job_id=job), _scene(s, bid, dc_job_id=job)
    ta, tb = _dump(a), _dump(b)
    assert ta == tb
    assert a["bytes"] == len(ta.encode("utf-8"))  # the size of the result as the server sends it, bytes field included
    assert a["stale_keys"] == {"dc_job_id": job}


def test_empty_region_reason(srv):
    s, bid, _ = srv
    sc = _scene(s, bid, region_mm=[500.0, 500.0, 510.0, 510.0])  # off the board
    assert sc["empty_reason"] and RAIL_NET in sc["empty_reason"]
    assert sc["layers"] == [] and sc["vias"] == [] and sc["decaps"] == [] and sc["findings"] == []
    assert sc["region_mm"] == [500.0, 500.0, 510.0, 510.0] and sc["stackup"]["copper"]
    # zero area (a line or a point) is an empty region, not bad params; one through the middle of the rail copper too
    x0, y0, x1, y1 = _scene(s, bid)["region_mm"]
    cx = round((x0 + x1) / 2, 3)
    for zero in ([0, 0, 0, 1], [0, 0, 0, 0], [cx, y0, cx, y1], [x0, (y0 + y1) / 2, x1, (y0 + y1) / 2]):
        sc = _scene(s, bid, region_mm=zero)
        assert sc["empty_reason"] and RAIL_NET in sc["empty_reason"], zero
        assert sc["layers"] == [] and sc["vias"] == [] and sc["decaps"] == [] and sc["findings"] == []
    for bad in ([0, 0, 1], [0, 0, 1, float("nan")], [1, 0, 0, 1], [0, 1, 1, 0], "x",
                [0, 0, True, 1], [0, 0, 1, float("inf")]):
        with pytest.raises(rpc.RpcError) as e:
            _scene(s, bid, region_mm=bad)
        assert e.value.code == rpc.INVALID_PARAMS and "region_mm" in e.value.message


def test_no_dc_job_geometry_only(srv):
    s, bid, _ = srv
    sc = _scene(s, bid)
    assert sc["stale_keys"] == {"dc_job_id": None}
    assert all(net["j"] is None for layer in sc["layers"] for net in layer["nets"].values())
    segs = [g for v in sc["vias"] for g in v["segments"]]
    assert segs and all(g["current_a"] is None for g in segs)
    assert all(g["limit_a"] > 0 for g in segs)  # board geometry (drill), not a solve
    assert all(g["z0_mm"] < g["z1_mm"] for g in segs)
    assert all(g["connected"] is None for g in segs)  # unknown without a solve
    assert not any(f["rule"] == "VIA-CURRENT" for f in sc["findings"])
    assert sc["dc_status"] is None


def test_scene_with_dc_job_has_rail_and_return_currents(srv):
    s, bid, job = srv
    sc = _scene(s, bid, dc_job_id=job)
    by_net = {RAIL_NET: [], REF_NET: []}
    for v in sc["vias"]:
        by_net[v["net"]] += v["segments"]
    assert all(any(g["current_a"] for g in segs) for segs in by_net.values())  # rail and return vias carry current
    res = s.m_dc_result({"job_id": job})
    want = {(v["name"], v["from_layer"]): v["current_a"] for v in res["return"]["vias"]}
    for v in sc["vias"]:
        if v["net"] == REF_NET:
            for g in v["segments"]:
                assert g["current_a"] == want[(v["name"], g["from"])]  # physical return direction, as dc.result
    # connected passed through from the solve, as dc.result has it (rail and return)
    conn = {(v["name"], v["from_layer"]): v["connected"] for v in [*res["vias"], *res["return"]["vias"]]}
    segs = [(v["name"], g) for v in sc["vias"] for g in v["segments"]]
    assert segs and all(g["connected"] is conn[(name, g["from"])] for name, g in segs)
    names = [v["name"] for v in sc["vias"] if v["name"].startswith("via ")]
    assert names == sorted(names, key=lambda n: int(n[4:]))  # board order


def test_dc_job_errors(srv, monkeypatch):
    s, bid, job = srv
    monkeypatch.setitem(s.gone, "oldjob", RAIL_NET)  # removed again after the test: the fixture is shared
    with pytest.raises(rpc.RpcError) as e:
        _scene(s, bid, dc_job_id="oldjob")
    assert e.value.code == rpc.RESULT_GONE
    with pytest.raises(rpc.RpcError) as e:
        _scene(s, bid, dc_job_id="nope")
    assert e.value.code == rpc.INVALID_PARAMS
    with pytest.raises(rpc.RpcError) as e:
        s.m_view3d_scene({"board_id": bid, "rail": {**RAIL_U1, "ref_net": "SW_CORE"}, "dc_job_id": job})
    assert e.value.code == rpc.INVALID_PARAMS and "ref_net" in e.value.message


def test_8layer_demo_scene_size():
    """No 8-layer example board exists (see test_perf): the synthetic 8-layer board (4000 nets, 50 000 tracks,
    10 000 vias, GND planes on In1/In6, a +1V0 fill on In3), whole rail, geometry only."""
    b = large_8layer_board()
    spec = RailSpec("+1V0", 1.0, "R2", [("R2", 1.0)], ref_net="GND")
    _shapes(b)  # the board's shape index (built once per board by the app's board.geometry calls on open); the nets' copper is not cached yet
    t = time.perf_counter()
    sc = view3d.build_scene(b, spec, None, None, [], None)
    n = view3d.encoded_size(sc)
    dt = time.perf_counter() - t
    print(f"8-layer scene: {n / 1e6:.2f} MB in {dt:.2f} s, {len(sc['layers'])} layers, {len(sc['vias'])} vias")
    assert sc["empty_reason"] is None and {"In1.Cu", "In3.Cu", "In6.Cu"} <= {layer["name"] for layer in sc["layers"]}
    assert n < 25e6 and dt < 3.0


@pytest.mark.perf
def test_perforated_planes_scene_size():
    """The heavy geometry case: 100 x 100 mm rail and GND planes perforated by ~2300 antipads each, ~1700 vias.
    The first call builds both nets' copper (as a DC run does; ~1.5 s here) and simplifies the planes with topology
    kept (~1.4 s); a new region of the same rail reuses the copper."""
    b, _ = realistic_4layer_board(with_gnd=True)
    spec = RailSpec("N", 1.0, "U3", [("U1", 10.0)], ref_net="GND")
    _shapes(b)  # the board's shape index (built once per board by the app's board.geometry calls on open); the nets' copper is not cached yet
    t = time.perf_counter()
    sc = view3d.build_scene(b, spec, None, None, [], None)
    n = view3d.encoded_size(sc)
    dt = time.perf_counter() - t
    t = time.perf_counter()
    view3d.build_scene(b, spec, None, None, [], (20e-3, 20e-3, 60e-3, 60e-3))
    dt2 = time.perf_counter() - t
    print(f"perforated 4-layer scene: {n / 1e6:.2f} MB in {dt:.2f} s, {len(sc['vias'])} vias; a 40 mm region of it "
          f"{dt2:.2f} s")
    assert len(sc["vias"]) > 1500 and n < 25e6 and dt < 10.0 and dt2 < 3.0


def test_scene_dc_status_is_the_jobs(srv):
    """Ruling R8b: the scene carries the job's run status (as dc.result gives it), so the tab shows unvalidated or
    unconverged states exactly as the Board tab does without a second call."""
    s, bid, job = srv
    sc = _scene(s, bid, dc_job_id=job)
    res = s.m_dc_result({"job_id": job})
    assert list(sc["dc_status"]) == ["converged", "warnings", "return", "return_error", "budget_mode"]
    assert sc["dc_status"] == {"converged": res["converged"], "warnings": res["warnings"],
                               "return": {"converged": res["return"]["converged"],
                                          "warnings": res["return"]["warnings"]},
                               "return_error": res["return_error"], "budget_mode": res["budget_mode"]}
    assert sc["dc_status"]["return"]["warnings"]  # the demo's U1 return has a warning: the comparison is not vacuous
    empty = _scene(s, bid, region_mm=[500.0, 500.0, 510.0, 510.0], dc_job_id=job)
    assert empty["empty_reason"] and empty["dc_status"] == sc["dc_status"]  # the status of the job, whatever the region


def test_scene_dc_status_without_return(srv):
    s, bid, _ = srv
    rail = {**RAIL_U1, "sinks": [{"ref": "U1", "current_a": 9.0}, {"ref": "U5", "current_a": 1.0}],
            "gnd_in_budget": True}  # U5's GND pad sits on an unfilled zone: the return cannot be solved (ruling R2)
    job = s.m_dc_run({"board_id": bid, "rail": rail})["job_id"]
    res = s.m_dc_result({"job_id": job})
    assert res["return"] is None and res["return_error"]
    sc = s.m_view3d_scene({"board_id": bid, "rail": rail, "dc_job_id": job})
    assert sc["dc_status"] == {"converged": res["converged"], "warnings": res["warnings"], "return": None,
                               "return_error": res["return_error"], "budget_mode": "rail+return"}


@pytest.mark.parametrize("frac", [(0, 0, 1, 1), (0.37, 0.1, 1, 1), (0, 0.23, 0.71, 1), (0.05, 0.05, 0.97, 0.93)])
def test_j_grid_extent_stays_on_the_solve_grid(srv, frac):
    """A partial edge block is filled from the neighbouring fine cells, not padded past the cropped data: the coarse
    grid ends on the solve grid (it reaches past it only where the solve grid itself is not a whole number of blocks
    across, and there the solver has no copper: its grid covers the net's copper)."""
    s, bid, job = srv
    whole = _scene(s, bid)["region_mm"]
    x0, y0, x1, y1 = whole
    region = [x0 + (x1 - x0) * frac[0], y0 + (y1 - y0) * frac[1], x0 + (x1 - x0) * frac[2], y0 + (y1 - y0) * frac[3]]
    sc = _scene(s, bid, region_mm=region, dc_job_id=job)
    res = s.m_dc_result({"job_id": job})
    grids = {REF_NET: res["return"]["grid"], RAIL_NET: res["grid"]}
    checked = 0
    for layer in sc["layers"]:
        for net, entry in layer["nets"].items():
            g, fine = entry["j"]["grid"], grids[net]
            k = round(g["h_mm"] / fine["h_mm"])
            assert g["h_mm"] == pytest.approx(k * fine["h_mm"])
            for o, n, fo, fn, lo, hi in (("x0_mm", "nx", "x0_mm", "nx", region[0], region[2]),
                                         ("y0_mm", "ny", "y0_mm", "ny", region[1], region[3])):
                start, end = g[o], g[o] + g[n] * g["h_mm"]
                f_start, f_end = fine[fo], fine[fo] + fine[fn] * fine["h_mm"]
                assert start >= f_start - 1e-9
                # the coarse cells start on fine cell edges
                assert (start - f_start) / fine["h_mm"] == pytest.approx(round((start - f_start) / fine["h_mm"]))
                if fine[fn] >= g[n] * k:  # room on the solve grid: never past it
                    assert end <= f_end + 1e-9, (net, layer["name"], n)
                else:  # the solve grid is narrower than whole blocks: it is all used, padding only past its end
                    assert start == pytest.approx(f_start) and end - f_end < g["h_mm"]
                # the region (where the solve grid has it) is covered
                assert start <= max(lo, f_start) + 1e-9 and end >= min(hi, f_end) - 1e-9
            checked += k > 1
    assert checked  # at least one layer block-averaged with k > 1


def test_region_keeps_plane_holes():
    """Clipping and topology-preserving simplification keep the antipads of a perforated plane: the scene's holes
    equal those of a direct shapely intersection of the same copper with the region."""
    b, _ = realistic_4layer_board(n_antipads=600, with_gnd=True)
    spec = RailSpec("N", 1.0, "U3", [("U1", 10.0)], ref_net="GND")
    region_m = (20e-3, 20e-3, 60e-3, 60e-3)
    sc = view3d.build_scene(b, spec, None, None, [], region_m)
    total = 0
    for layer in sc["layers"]:
        for net, entry in layer["nets"].items():
            got = sum(len(p["holes"]) for p in entry["rings"])
            want = sum(len(p.interiors) for p in _as_multi(view3d._net_copper(b, net)[layer["name"]]
                                                           .intersection(box(*region_m))).geoms)
            assert got == want, (net, layer["name"])
            total += got
    assert total > 0


def test_scene_findings_carry_parts_vias_and_kicad_items(srv):
    """Merge of main (PR #4): the scene's findings have the wire shape of dc.result's (parts, vias, items)."""
    s, bid, job = srv
    sc = _scene(s, bid, dc_job_id=job)
    assert sc["findings"]
    for f in sc["findings"]:
        assert isinstance(f["parts"], list) and isinstance(f["vias"], list) and isinstance(f["items"], list)
        if f["rule"] == "VIA-CURRENT":
            assert len(f["vias"]) == 1 and f["title"].startswith(f["vias"][0] + " ")
