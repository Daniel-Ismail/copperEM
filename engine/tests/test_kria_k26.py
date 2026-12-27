"""Antmicro's Kria K26 devboard (examples/kria-k26): a real, published 8-layer KiCad 7 board as an integration fixture.

The synthetic demo proves the solvers; this board proves the tool on what users open: 804 nets, 20 000 tracks, 1900
vias, 110 zone fills, library-style part values (C_100n_0402), regulators the name rules do not know (AP62301) and
hierarchical net names. The reference numbers (engine/tests/data/kria_k26_reference.json) lock the engine's answers
for the three rails of kria-k26.project.toml. They are a regression lock, not a validation: the closed-form checks
in validation/ are what say the physics is right.

After a deliberate change of the physics, regenerate the reference and review its diff:

    EMSOLVER_REGEN_KRIA=1 python -m pytest engine/tests/test_kria_k26.py -k reference
"""
import importlib.util
import io
import json
import math
import os
import time
from pathlib import Path

import pytest

from emsolver.classify import classify
from emsolver.io.kicad import load_kicad_pcb
from emsolver.pdn.decap_detect import detect_decaps
from emsolver.pipeline import run_pdn_rail, run_rail
from emsolver.project import load_project

ROOT = Path(__file__).resolve().parents[2]
KRIA = ROOT / "examples" / "kria-k26"
PROJECT = KRIA / "kria-k26.project.toml"
REFERENCE = Path(__file__).parent / "data" / "kria_k26_reference.json"
RTOL = 1e-6  # iterative DC solve and logspace sweep: the last digits move between CPUs, BLAS builds and OSes
# The refined sweep's size, compared within 10 %. PS_1V2's peak near 167 kHz is flat to 1e-8 over its refined
# points, so its local maxima there, and the points refinement adds around them, follow rounding noise: four CI
# runners counted 478, 481, 490 and 509 against 486 here, with every other field within RTOL. The demo goldens
# (engine/tests/data/demo_pdn_*.golden.json) lock the whole refined grid exactly; 10 % still fails a sweep that
# lost its refinement (321 points on PS_1V2).
N_POINTS_RTOL = 0.10
ISLAND_BUILD_MAX_S = 5.0  # s, per path island or bridge build (Review Focus 4; rulings R3.6, R3b.6)
# The local correction's set on each rail (design 2026-12-23-plate-field-solve §9: J_SOM240_1 and 15 two-pad decaps,
# 5 on SOM_5V0, 4 on PS_3V3, 6 on PS_1V2), by port and kind (paths.local_ports with the two-pad switch on).
LOCAL_SET = {"SOM_5V0": {"J_SOM240_1": "multi_pin", **dict.fromkeys(("C115", "C116", "C117", "C118", "C245"),
                                                                    "two_pad")},
             "PS_3V3": dict.fromkeys(("C235", "C236", "C237", "C238"), "two_pad"),
             "PS_1V2": dict.fromkeys(("C41", "C45", "C48", "C57", "C60", "C61"), "two_pad")}
# The rails whose verdict goes FAIL -> PASS only with [pdn] local_two_pad on (design §9, §10: listed in the PR). Task 7
# recorded both local gates False (local_cases.json): no port is corrected, so no rail can move.
DECAP_FAIL_TO_PASS: frozenset[str] = frozenset()
# Each rail's verdict before the local correction existed: run at commit 16a14d1 (the base this work branched from)
# with that commit's own code, report.assess on run_rail's results. A literal, so that a verdict moved by any change
# since shows, not only one the correction's switch makes.
BASE_VERDICTS = {"SOM_5V0": "FAIL", "PS_3V3": "NOT SIGNED OFF", "PS_1V2": "FAIL"}
LOCAL_RAIL_MAX_S = 60.0  # s, correct_ports on one rail (design §3: at most 60 s added to a Kria rail)

_spec = importlib.util.spec_from_file_location("kria_unpack", KRIA / "unpack.py")
unpack = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(unpack)


@pytest.fixture(scope="module")
def board():
    return load_kicad_pcb(unpack.ensure_board())


@pytest.fixture(scope="module")
def project():
    unpack.ensure_board()
    return load_project(PROJECT)


def test_unpacked_board_is_the_pinned_one(board):
    assert board.sha256 == unpack.BOARD_SHA256
    assert unpack.ensure_board() == unpack.BOARD  # idempotent: the second call only checks the hash


def test_a_board_that_differs_is_refused_not_overwritten(tmp_path, monkeypatch):
    fake = tmp_path / "kria-k26-devboard.kicad_pcb"
    fake.write_text("(kicad_pcb)")
    monkeypatch.setattr(unpack, "BOARD", fake)
    with pytest.raises(unpack.BoardMismatch, match="--force"):
        unpack.ensure_board()
    assert fake.read_text() == "(kicad_pcb)"
    assert unpack.ensure_board(force=True) == fake
    assert unpack._sha256(fake) == unpack.BOARD_SHA256


def test_kicad7_board_parses_completely(board):
    text_head = unpack.BOARD.read_text()[:64]
    assert "(version 20221018)" in text_head  # KiCad 7 format, older than every other fixture
    assert [c.name for c in board.stackup.copper] == ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "In5.Cu",
                                                      "In6.Cu", "B.Cu"]
    assert [round(c.thickness * 1e6, 3) for c in board.stackup.copper] == [35, 18, 18, 18, 18, 18, 18, 35]
    assert len(board.stackup.dielectrics) == 7
    counts = {"nets": len(board.nets), "tracks": len(board.tracks), "vias": len(board.vias), "zones": len(board.zones),
              "footprints": len(board.footprints)}
    assert counts == {"nets": 804, "tracks": 20447, "vias": 1901, "zones": 110, "footprints": 660}
    assert board.warnings == []  # every zone is filled, nothing unsupported
    assert all(z.filled for z in board.zones)
    assert len(board.outline) >= 4
    assert {"GND", "SOM_5V0", "PS_3V3", "PS_1V2", "PS_1V8", "PL_3V3"} <= set(board.nets)


def test_classification_of_real_nets(board):
    c = classify(board)
    for net in ("GND", "SOM_5V0", "PS_3V3", "PS_1V2", "PS_1V8", "PL_3V3"):
        assert c[net].cls == "power", (net, c[net])
    # every buck's switch node, though AP62301 and friends match no regulator name: the SW pin feeds an inductor
    sw = {n for n, x in c.items() if x.cls == "switching"}
    assert "/Power Supply/DC/DC conventers/SW_PS_3V3" in sw
    assert "/Power Supply/DC/DC conventers/SW_SOM_5V" in sw
    assert len(sw) == 9


def test_library_style_decap_values_are_detected(board):
    groups = {d.name: (d.n, d.c) for d in detect_decaps(board, "PS_3V3", "GND")}
    assert groups["C4 group C_100n_0402 0402"][1] == pytest.approx(100e-9)
    assert groups["C42 group C_4u7_0402 0402"][1] == pytest.approx(4.7e-6)
    assert groups["C237 group C_10u_0603 0603"][1] == pytest.approx(10e-6)
    assert sum(n for n, _ in groups.values()) >= 30


def _summary(spec, dc, pdn) -> dict:
    def at(f_hz):
        i = int(abs(pdn.f - f_hz).argmin())
        return [float(pdn.f[i]), float(pdn.z[i])]

    return {
        "net": spec.net,
        "dc": {"max_drop_v": dc.solution.max_drop, "band_v": [float(x) for x in dc.band], "passed": dc.passed,
               "converged": dc.converged, "h_used_m": dc.h_used,
               "load_drops_v": {k: float(v) for k, v in sorted(dc.solution.load_drops.items())},
               "i_source_a": dc.solution.i_source},
        "pdn": {"z_target_ohm": pdn.z_target, "f_max_hz": pdn.f_max, "z_at": [at(1e6), at(10e6), at(50e6), at(100e6)],
                "markers": {k: (None if v is None else [float(x) for x in v]) for k, v in sorted(pdn.markers.items())},
                "decaps": [[d.name, d.n, d.c] for d in pdn.decaps], "n_points": int(len(pdn.f)),
                "unconfirmed": list(pdn.unconfirmed)},
    }


def _close(got, want, path="$"):
    if isinstance(want, float) and not isinstance(want, bool):
        assert isinstance(got, (int, float)) and math.isclose(got, want, rel_tol=RTOL, abs_tol=1e-15), \
            f"{path}: {got!r} != {want!r}"
    elif isinstance(want, dict):
        assert isinstance(got, dict) and sorted(got) == sorted(want), f"{path}: keys {sorted(got)} != {sorted(want)}"
        for k in want:
            _close(got[k], want[k], f"{path}.{k}")
    elif isinstance(want, list):
        assert isinstance(got, list) and len(got) == len(want), f"{path}: {len(got)} items != {len(want)}"
        for i, (g, w) in enumerate(zip(got, want)):
            _close(g, w, f"{path}[{i}]")
    elif path.endswith(".n_points"):
        assert abs(got - want) <= N_POINTS_RTOL * want, f"{path}: {got!r} not within {N_POINTS_RTOL:.0%} of {want!r}"
    else:
        assert got == want, f"{path}: {got!r} != {want!r}"


def test_point_count_is_compared_within_its_band():
    _close({"n_points": 509}, {"n_points": 486})  # a CI runner's PS_1V2 count (Ubuntu, 2026-12-23)
    with pytest.raises(AssertionError, match="n_points"):
        _close({"n_points": 321}, {"n_points": 486})  # the unrefined 80-per-decade grid: refinement lost


@pytest.fixture(scope="module")
def rail_runs(board, project):
    """(spec, DcResult, PdnResult) of each rail of the project, run once for the module."""
    return [(spec, *run_rail(board, spec)) for spec in project.rails]


def test_reference_solve_of_every_rail(rail_runs):
    got = [_summary(spec, dc, pdn) for spec, dc, pdn in rail_runs]
    got = json.loads(json.dumps(got))  # tuples -> lists, numpy floats -> float
    if os.environ.get("EMSOLVER_REGEN_KRIA") == "1":
        REFERENCE.write_text(json.dumps({"_source": "engine/tests/test_kria_k26.py, board sha256 "
                                                    + unpack.BOARD_SHA256, "rails": got}, indent=1) + "\n")
        pytest.skip("reference regenerated: review its diff")
    _close(got, json.loads(REFERENCE.read_text())["rails"])
    for (spec, _, _), r in zip(rail_runs, got):  # the headline physics, readable
        assert r["dc"]["converged"] and r["dc"]["passed"], r["net"]
        assert r["dc"]["i_source_a"] == pytest.approx(sum(c for _, c in spec.sinks), rel=1e-3)  # current is conserved


def test_convergence_check_runs_on_every_rail(rail_runs):
    """Task 9. Every rail compares its convergence pair, (1.5 mm, 0.75 mm) on SOM_5V0 and PS_3V3 and (1.25 mm,
    0.625 mm) on PS_1V2 (the via floor is the finer), on the modal sweep: the stitch runs' inductance is positive
    definite on both meshes now that a stitch attached at the nearest copper, or spread over a cut cell, gets no
    near-field pair term (nearfield.py). Before, SOM_5V0 and PS_3V3 swept with direct solves (M's lowest eigenvalue
    -222 pH and -73 pH) and every rail skipped its pair: "convergence not checked". The check's answer is the board's:
    none converges at the via floor (|Z_in| moves 8 to 33 % between the meshes), an UNVALIDATED note each."""
    pairs = {"SOM_5V0": (1.5e-3, 0.75e-3), "PS_3V3": (1.5e-3, 0.75e-3), "PS_1V2": (1.25e-3, 0.625e-3)}
    for spec, _, r in rail_runs:
        q = r.quality
        assert r.model == "2d" and (q.h, q.h2) == pytest.approx(pairs[spec.net]), spec.net
        assert q.delta is not None and q.peak_shift is not None and q.rho == pytest.approx(0.5), spec.net
        assert q.modes > 0 and q.guard_err > 0, spec.net  # the modal sweep, guarded
        assert not any("not positive definite" in w or "direct solves" in w or "convergence mesh" in w
                       for w in r.warnings), spec.net
        assert any(w.startswith("plane model not converged") for w in r.warnings) == (not q.converged), spec.net


def test_every_regulator_and_decap_is_in_the_plane_model(board, project):
    """Each rail runs on the plane model (copper-path plan Task 8): its regulator, the 0R link (R161, R162, R156), is a
    node of the F.Cu rail plate it lies on, and every decap is a port of Z_board, through its own vias or through the
    copper outside the plates (its path islands: SOM_5V0's C115-C118, C244 and C245, PS_3V3's C12, PS_1V2's C49).
    No port is left out of the port matrix, so no rail falls back to the legacy model (R-CI.6). Task 8b (ruling R8.2):
    no port keeps the flat "not locally connected" mounting fallback; the ports with vias of one net whose other net's
    pads reach their plate through copper outside the plates (J_SOM240_1's SOM_5V0 spokes, C46's and C56's GND
    tracks) are "path" ports, their vias in series with that island. Ruling R8.7: J_SOM240_1's rail pads C59, C60 and
    D60 join the F.Cu SOM_5V0 fill only through thermal spokes (its pads A59, A60 and B60 sit on copper that holds
    SOM_5V0 vias), the relief form the 2D model reads low against FastHenry: that port alone is flagged, with a CAUTION
    (report.verdict then holds SOM_5V0 at NOT SIGNED OFF, never PASS); C46's and C56's GND tracks are not reliefs. No
    port is in the plate-pad form (paths.find_plate_pads): the parts with no body strip, J_SOM240_1, U17 and J12, have
    no pad of the rail or GND lying on its plate on their mounting layer, and the links R161, R162 and R156 have no
    GND pad (their return enters the planes under their pads). The local correction's set (design
    2026-12-23-plate-field-solve §9, LOCAL_SET) is J_SOM240_1 and 15 two-pad decaps: 16 rows with `local`. A row is
    "corrected" only where its kind's recorded gate passes and the port lies in the envelope; Task 7 recorded both
    gates False, so each row carries its kind's closed-gate reason in plain words (ruling R8.1), local_h 0, and the
    relief classification and its CAUTION stand."""
    from emsolver.pdn.plane.local import correct
    from emsolver.pdn.plane.run import local_gate_closed

    for kind in correct.KINDS:  # a gate that opens must re-derive the rows below (envelope, solve, passivity)
        assert not correct.local_validated(kind)[0], f"the {kind} gate passes now: re-derive the expected rows"
    rows = 0
    links = {"SOM_5V0": "R161", "PS_3V3": "R162", "PS_1V2": "R156"}
    mixed = {"SOM_5V0": "J_SOM240_1", "PS_3V3": "C46", "PS_1V2": "C56"}
    reliefs = {"SOM_5V0": {"J_SOM240_1": ["C59", "C60", "D60"]}, "PS_3V3": {}, "PS_1V2": {}}
    for spec in project.rails:
        assert spec.plane_model == "2d" and spec.source_ref == links[spec.net], spec.net
        r = run_pdn_rail(board, spec)
        assert r.model == "2d", spec.net
        kept = {p["ref"]: p for p in r.ports}
        decaps = [ref for d in r.decaps for ref in d.refs]
        assert decaps, spec.net
        assert [ref for ref in (*decaps, spec.source_ref) if ref not in kept] == [], spec.net
        assert kept[spec.source_ref]["connection"] in ("on_plate", "path"), spec.net
        assert [w for w in r.warnings if "is left out of the plane model's port matrix" in w] == [], spec.net
        assert kept[mixed[spec.net]]["connection"] == "path" and kept[mixed[spec.net]]["n_vias"] > 0, spec.net
        assert [w for w in r.warnings if "not locally connected" in w and "flat default" in w] == [], spec.net
        assert {ref: p["relief"] for ref, p in kept.items() if p.get("relief")} == reliefs[spec.net], spec.net
        flagged = [(w.severity, w.split(" ")[0]) for w in r.warnings if "only through a thermal relief" in w]
        assert flagged == [("caution", ref) for ref in reliefs[spec.net]], spec.net
        assert [ref for ref, p in kept.items() if p.get("plate_pads")] == [], spec.net
        assert [w for w in r.warnings if "has no body strip" in w] == []
        local = {ref: (p["local"], p["local_h"]) for ref, p in kept.items() if "local" in p}
        assert local == {ref: (f"not corrected: {local_gate_closed(kind)}", 0.0)
                         for ref, kind in LOCAL_SET[spec.net].items()}, spec.net
        rows += len(local)
    assert rows == 16


@pytest.mark.perf  # ruling R8.3
def test_island_build_time(board, project, monkeypatch):
    """Every path island and every bridge of the three rails builds in under ISLAND_BUILD_MAX_S (Review Focus 4;
    rulings R3.6 and R3b.6: 5 s), the reference-net islands of a board where GND is everywhere included. Timed as the
    plane run builds them (plane/run.py _paths: find_islands, then find_bridges among the kept ports), with the path
    gate not started beside them. An island's time is its search's top-level builds (every window step, before and
    after merges, with the partner builds inside them, and lone builds) plus its finish; a bridge build's, its window
    search (every merge into it included) plus its finish_bridges."""
    from emsolver.pdn.plane import paths
    from emsolver.pdn.plane import run as pr
    from emsolver.pdn.plane.cavities import find_cavities
    from emsolver.pdn.plane.ports import find_ports
    from emsolver.pipeline import pdn_models

    builds, finished, grows, bridged = [], {}, [], []
    depth = [0]
    build_init, finish = paths._Build.__init__, paths._Build.finish
    grow_bridge, finish_bridges = paths._grow_bridge, paths._BridgeBuild.finish_bridges

    def timed_init(self, ctx, net, group, w, **kw):
        if isinstance(self, paths._BridgeBuild):  # timed by its window search (_grow_bridge)
            return build_init(self, ctx, net, group, w, **kw)
        depth[0] += 1
        t = time.perf_counter()
        try:
            build_init(self, ctx, net, group, w, **kw)
        finally:
            depth[0] -= 1
        if depth[0] == 0:  # a partner build inside counts in its caller's time
            builds.append((net, {p.name for p, _ in group}, time.perf_counter() - t))

    def timed_finish(self, key):
        t = time.perf_counter()
        got = finish(self, key)
        finished[key] = time.perf_counter() - t
        return got

    def timed_grow(ctx, pieces, net, gids):
        t = time.perf_counter()
        got = grow_bridge(ctx, pieces, net, gids)
        grows.append((net, set(gids), time.perf_counter() - t))
        return got

    def timed_finish_bridges(self, build):
        t = time.perf_counter()
        got = finish_bridges(self, build)
        bridged.append((self.net, set(self.gids), time.perf_counter() - t))
        return got

    monkeypatch.setattr(paths._Build, "__init__", timed_init)
    monkeypatch.setattr(paths._Build, "finish", timed_finish)
    monkeypatch.setattr(paths, "_grow_bridge", timed_grow)
    monkeypatch.setattr(paths._BridgeBuild, "finish_bridges", timed_finish_bridges)
    monkeypatch.setattr(pr, "start", lambda fn: None)  # no path gate beside the builds
    times = {}
    for spec in project.rails:
        builds.clear(), finished.clear(), grows.clear(), bridged.clear()
        decaps, _, _, _ = pdn_models(board, spec)
        cavities, _ = find_cavities(board, spec.net, spec.ref_net)
        ports, stitches, port_notes = find_ports(board, spec, cavities, [ref for d in decaps for ref in d.refs])
        _, islands, _, _, _ = pr._paths(board, spec, cavities, ports, stitches, port_notes)
        for isl in islands:
            if isl.ports:
                times[f"{spec.net} {isl.key}"] = finished[isl.key] + sum(
                    dt for net, names, dt in builds if net == isl.net and names <= set(isl.ports))
        for k, (net, gids, dt) in enumerate(bridged):
            times[f"{spec.net} bridge build {k} ({net})"] = dt + sum(
                t for n, g, t in grows if n == net and g <= gids)
    assert {k for k in times if " I" in k} >= {"SOM_5V0 IGND.0", "PS_3V3 IGND.0", "PS_1V2 IGND.0"}
    assert any("bridge build" in k for k in times)  # PS_1V2's BGND.0
    slowest = max(times, key=times.get)
    assert times[slowest] < ISLAND_BUILD_MAX_S, "; ".join(f"{k} {v:.2f} s" for k, v in times.items())


def test_som_connector_window(board, project, monkeypatch):
    """The local field solve's window of J_SOM240_1 on SOM_5V0 (design 2026-12-23-plate-field-solve §5): a multi-pin
    part in the relief form (its SOM_5V0 pins C59, C60 and D60), so in the correction set (paths.local_ports). W is
    its relief pins, the GND pins and vias within R_RET of them and its SOM_5V0 island's pads and entries, grown by
    the margin: its pads in W are the window problem's port, a part of the connector's 240, each centred in W. Ports
    and islands are the plane run's (plane/run.py _build: find_cavities, find_ports, then _paths)."""
    from emsolver.pdn.plane import paths
    from emsolver.pdn.plane import run as pr
    from emsolver.pdn.plane.cavities import find_cavities
    from emsolver.pdn.plane.local.window import window_board
    from emsolver.pdn.plane.ports import find_ports
    from emsolver.pipeline import pdn_models
    from shapely.geometry import Point, box

    monkeypatch.setattr(pr, "start", lambda fn: None)  # no path gate beside the build
    spec = next(s for s in project.rails if s.net == "SOM_5V0")
    decaps, _, _, _ = pdn_models(board, spec)
    cavities, _ = find_cavities(board, spec.net, spec.ref_net)
    ports, stitches, port_notes = find_ports(board, spec, cavities, [ref for d in decaps for ref in d.refs])
    ports, islands, _, _, _ = pr._paths(board, spec, cavities, ports, stitches, port_notes)
    som = next(p for p in ports if p.name == "J_SOM240_1")
    assert paths.local_ports(board, spec, cavities, ports)["J_SOM240_1"] == "multi_pin"
    _, w = window_board(board, spec, cavities, som, False, islands=islands)
    assert {"J_SOM240_1:C59", "J_SOM240_1:C60", "J_SOM240_1:D60"} <= set(w.plus)
    assert len(w.plus) + len(w.minus) < 240
    centres = {f"{p.ref}:{p.number}": p.center for p in board.pads if p.ref == "J_SOM240_1"}
    assert all(box(*w.bbox).covers(Point(centres[k])) for k in (*w.plus, *w.minus))
    assert w.kind == "multi_pin" and w.layers[0] == som.layer


def _som_rail(board, project, monkeypatch, net: str = "SOM_5V0"):
    """(spec, cavities, ports, islands) of a rail as the plane run builds them (plane/run.py _build), its path gate
    not started beside the build."""
    from emsolver.pdn.plane import run as pr
    from emsolver.pdn.plane.cavities import find_cavities
    from emsolver.pdn.plane.ports import find_ports
    from emsolver.pipeline import pdn_models

    monkeypatch.setattr(pr, "start", lambda fn: None)
    spec = next(s for s in project.rails if s.net == net)
    decaps, _, _, _ = pdn_models(board, spec)
    cavities, _ = find_cavities(board, spec.net, spec.ref_net)
    ports, stitches, port_notes = find_ports(board, spec, cavities, [ref for d in decaps for ref in d.refs])
    ports, islands, _, _, _ = pr._paths(board, spec, cavities, ports, stitches, port_notes)
    return spec, cavities, ports, islands


def test_local_windows_take_the_spec_pitch(board, project, monkeypatch):
    """Ruling R4.12: grid_pitch is the rule of §6 alone (the largest of G_STEPS at most half the smallest copper
    feature or gap in W). J_SOM240_1's window (test_local_som_connector_window_under_budget's) takes 0.05 mm again,
    within MAX_CELLS (fix round 2's width rule took it to 0.025 mm: 182288 cells, 1097 MB), and the p4 window
    (test_perf's, test_local_peec._p4_window) its earlier 0.05 mm."""
    from emsolver.pdn.plane.local import peec
    from emsolver.pdn.plane.local.window import window_board
    from test_local_peec import _p4_window

    spec, cavities, ports, islands = _som_rail(board, project, monkeypatch)
    som = next(p for p in ports if p.name == "J_SOM240_1")
    wb, ws = window_board(board, spec, cavities, som, False, islands=islands)
    assert peec.grid_pitch(wb, ws) == peec.G_DEFAULT_M
    assert peec.cells(wb, ws, peec.G_DEFAULT_M) <= peec.MAX_CELLS
    assert peec.grid_pitch(*_p4_window()) == peec.G_DEFAULT_M


def test_a_bridge_in_a_window_is_out_of_the_envelope(board, project, monkeypatch):
    """Task 1's carry, found on PS_1V2 (Task 6 report): no port of the set (C41, C45, C48, C57, C60, C61, two-pad
    decaps on B.Cu) needs the bridge BGND.0 to reach the sign-off (their nodes are in its group), but the bridge
    enters C48's and C61's windows (entries on the In6/B.Cu cavity), where the run's Z_board carries it and W, which
    holds no bridge (window.py), does not: their ΔL would be taken without copper the run has, so they are out of the
    envelope (correct.bridged), the others not."""
    from emsolver.pdn.plane.local import correct
    from emsolver.pdn.plane.local.window import window_board
    from emsolver.pdn.plane.paths import local_ports

    spec, cavities, ports, islands = _som_rail(board, project, monkeypatch, "PS_1V2")
    assert [isl.key for isl in islands if not isl.ports] == ["BGND.0"]
    got = {}
    by = {p.name: p for p in ports}
    for name, kind in local_ports(board, spec, cavities, ports).items():
        _, ws = window_board(board, spec, cavities, by[name], kind == "two_pad", islands=islands)
        got[name] = correct.bridged(ws, islands)
    why = "outside the validated envelope: the bridge BGND.0 enters its window (no validated case has one)"
    assert got == {"C41": None, "C45": None, "C48": why, "C57": None, "C60": None, "C61": why}


@pytest.mark.perf  # ruling R8.3: a wall-time gate
def test_local_correction_time_per_rail(board, project, monkeypatch):
    """correct_ports' wall time on each rail is at most LOCAL_RAIL_MAX_S (design 2026-12-23-plate-field-solve §3, §8.7),
    timed as run._build calls it (its own arguments, captured from the rail's run): with the gates as recorded (Task 7:
    both closed, so no window is built) and with both forced open (local_validated (True, "") and an envelope that
    holds every window, as Tasks 6 and 7 timed it: only the pitch and cell limits refuse a window), the most the
    correction could cost once a gate opened. Printed: each port's seconds and result, and the slowest corrected
    port's peak traced memory (test_perf._local_budget, solved again alone)."""
    import functools

    from emsolver.pdn.plane import run as pr
    from emsolver.pdn.plane.local import correct
    from test_perf import _local_budget

    calls = {}
    real = pr.correct_ports

    def captured(board_, spec, cavities, ports, islands, branches, h):
        calls[spec.net] = (board_, spec, cavities, ports, islands, branches, h)
        return real(board_, spec, cavities, ports, islands, branches, h)

    monkeypatch.setattr(pr, "correct_ports", captured)
    wide = {"schema": 1, "version": "test", "rows": [],
            "envelope": {k: {"layers": [1, 64], "d_m": [0.0, 1.0]} for k in correct.KINDS}}
    slowest = None
    for spec in project.rails:
        pr.clear_cache()
        run_pdn_rail(board, spec)
        args = calls[spec.net]
        for label, gate in (("as recorded", None), ("forced open", (True, ""))):
            correct.clear_cache()
            with monkeypatch.context() as m:
                if gate is not None:
                    m.setattr(correct, "local_validated", functools.cache(lambda kind, g=gate: g))
                    m.setattr(correct, "load_local_cases", lambda: wide)
                t = time.perf_counter()
                _, local, _ = real(*args)
                wall = time.perf_counter() - t
            local, _ = pr._plain_gate(args[3], local, [])  # the words a run gives (ruling R8.1)
            print(f"{spec.net}, gates {label}: correct_ports {wall:.1f} s")
            for name, res in local.items():
                print(f"  {name} ({res.kind}): {res.seconds:.2f} s, {res.local}"
                      + (f" ({res.local_h * 1e12:+.1f} pH)" if res.local == "corrected" else ""))
                if res.local == "corrected" and (slowest is None or res.seconds > slowest[0]):
                    slowest = (res.seconds, args, name, res.kind)
            assert set(local) == set(LOCAL_SET[spec.net]), spec.net
            assert wall <= LOCAL_RAIL_MAX_S, (spec.net, label, wall)
    pr.clear_cache()
    correct.clear_cache()
    if slowest is not None:
        _, (board_, spec, cavities, ports, islands, _, h), name, kind = slowest
        port = next(p for p in ports if p.name == name)
        with monkeypatch.context() as m:
            m.setattr(correct, "local_validated", functools.cache(lambda kind: (True, "")))
            got = _local_budget(lambda: correct.solve_window(board_, spec, cavities, port, kind=kind, h=h,
                                                             islands=islands))
        print(f"slowest corrected port (gates forced open): {name} on {spec.net}: {got['seconds']} s alone, peak "
              f"{got['peak_mb']} MB")


def test_decap_correction_verdicts(board, project, rail_runs, monkeypatch):
    """Design 2026-12-23-plate-field-solve §9, §10: every rail run with [pdn] local_two_pad on and off; the rails whose
    verdict goes FAIL -> PASS only with it on are DECAP_FAIL_TO_PASS. Task 7 recorded both gates False, so no rail can
    move, and no rail that BASE_VERDICTS holds at FAIL or NOT SIGNED OFF reads PASS: each reads its pinned verdict. On,
    off and a run with no correction step at all (correct_ports passing the branches through) give the same verdict and
    reason, the same curves bit for bit and the
    same warnings but the INFO notes of the set's ports (on: all 16; off: J_SOM240_1's alone)."""
    from dataclasses import replace

    import numpy as np
    from emsolver.pdn.plane import run as pr
    from emsolver.report import assess

    def bare(board_, spec, cavities, ports, islands, branches, h):
        return list(branches), {}, []

    def local_notes(r):
        return [w for w in r.warnings if "local field solve" in w]

    moved = set()
    assert {spec.net for spec, _, _ in rail_runs} == set(BASE_VERDICTS)
    for spec, dc, on in rail_runs:
        off = run_pdn_rail(board, replace(spec, local_two_pad=False))
        pr.clear_cache()
        with monkeypatch.context() as m:
            m.setattr(pr, "correct_ports", bare)
            before = run_pdn_rail(board, spec)
        pr.clear_cache()  # the cache now holds the bare run under the rail's own key
        verdicts = [assess(board, spec, dc, r, project.overrides)[2:] for r in (on, off, before)]
        if verdicts[1][0] == "FAIL" and verdicts[0][0] == "PASS":
            moved.add(spec.net)
        assert verdicts[0] == verdicts[1] == verdicts[2], (spec.net, verdicts)
        base = BASE_VERDICTS[spec.net]
        for word, _ in verdicts:
            assert not (base in ("FAIL", "NOT SIGNED OFF") and word == "PASS"), (spec.net, base, word)
            assert word == base, (spec.net, base, word)
        for r in (on, off):
            for k in ("f", "z", "z_lo", "z_hi"):
                assert np.array_equal(getattr(r, k), getattr(before, k)), (spec.net, k)
            assert [w for w in r.warnings if w not in local_notes(r)] == list(before.warnings), spec.net
            assert all(w.severity == "info" for w in local_notes(r)), spec.net
        assert local_notes(before) == []
        assert {w.split(" ")[0] for w in local_notes(on)} == set(LOCAL_SET[spec.net]), spec.net
        assert {w.split(" ")[0] for w in local_notes(off)} == ({"J_SOM240_1"} if spec.net == "SOM_5V0" else set())
        band = on.f <= on.f_max
        k = int(np.argmax(np.where(band, on.z, -np.inf)))
        print(f"{spec.net}: worst |Z| up to f_max {on.z[k] * 1e3:.2f} mOhm at {on.f[k] / 1e6:.2f} MHz (Z_target "
              f"{on.z_target * 1e3:.1f} mOhm), the same on, off and before; verdict {verdicts[0][0]}")
    assert moved == DECAP_FAIL_TO_PASS


# The information solve's cap: C115's window at its pitch (0.0125 mm, 2.5 M cells, 14.9 M branches) took the solve
# past 14 GB on this 16 GB machine and was killed.
_INFO_CELLS = 200_000


# Ruling R4.2: the 5 s target is missed. solve_window's measured median on this window (the window, its pitch, the
# field solve and its 2D side at the run's h, 0.75 mm, so h_W 0.25 mm) sets a regression ceiling of 1.5 times it in its
# place; 400 MB stays. Ruling R7.4 (plate-field-solve Task 7, Step 0): 4 runs on 4 cores of an idle machine (no
# FastHenry), BLAS at one thread (conftest), one pytest process each: 17.90, 19.29, 19.72, 17.95 s, median 18.62
# (45774 cells, 307.8 MB). Task 5's 22.20 s was timed beside a FastHenry reference solve (one core, 6.5 GB): 23.96,
# 20.19, 24.45, 20.44 s. Task 4 timed the field solve alone with FastHenry not running, at 0.05 mm on the board's
# lattice (45774 cells, 83 iterations, 307.8 MB): 12.59, 12.91, 13.17, 13.32 s, 13.04 (fix round 3).
LOCAL_SOM_MEDIAN_S = 18.62


def _run_h(board, spec, cavities, ports, islands) -> float:
    """The plane run's mesh h on the rail (run._build: auto_h_of at run_pdn_plane's default sweep top)."""
    from emsolver.pdn.plane import run as pr
    from emsolver.pdn.plane.mesh import auto_h_of
    from emsolver.pdn.plane.ports import find_ports
    from emsolver.pipeline import pdn_models

    decaps, _, _, _ = pdn_models(board, spec)
    _, stitches, _ = find_ports(board, spec, cavities, [ref for d in decaps for ref in d.refs])
    return auto_h_of(cavities, ports, stitches, float(pr.default_grid().max()), islands).h


@pytest.mark.perf
def test_local_som_connector_window_under_budget(board, project, monkeypatch):
    """The local correction's budget (design 2026-12-23-plate-field-solve §6, §3: 5 s and 400 MB a port, the field
    solve and its 2D side) on J_SOM240_1's window (test_som_connector_window's: the multi-pin correction, no body)
    through local.correct.solve_window at the window's grid_pitch and the run's h, on 4 cores (test_perf.
    _local_budget). Target 5 s missed (LOCAL_SOM_MEDIAN_S); the wall time is held to 1.5 times that (ruling R4.2), the
    peak to 400 MB. Also printed, for information (not a gate: a window past MAX_CELLS is out of envelope): SOM_5V0's
    C115, a two-pad decap on the island IGND.0, with its body."""
    from emsolver.pdn.plane.local import correct, peec
    from emsolver.pdn.plane.local.window import window_board
    from test_perf import _local_budget

    spec, cavities, ports, islands = _som_rail(board, project, monkeypatch)
    h = _run_h(board, spec, cavities, ports, islands)
    print(f"SOM_5V0's run h {h * 1e3:.4g} mm: h_W {min(h, correct.H_W_MAX_M) * 1e3:.4g} mm")
    som = next(p for p in ports if p.name == "J_SOM240_1")
    got = _local_budget(lambda: correct.solve_window(board, spec, cavities, som, kind="multi_pin", h=h,
                                                     islands=islands))
    c115 = next((p for p in ports if p.name == "C115"), None)
    if c115 is not None:
        try:
            wb, ws = window_board(board, spec, cavities, c115, True, islands=islands)
            g = peec.grid_pitch(wb, ws)
            n = None if g is None else peec.cells(wb, ws, g)
            if n is None or n > _INFO_CELLS:
                print(f"C115 (information): pitch {g}, cells {n}: not solved (past {_INFO_CELLS} cells)")
            else:
                info = _local_budget(lambda: correct.solve_window(board, spec, cavities, c115, kind="two_pad", h=h,
                                                                  islands=islands))
                print(f"C115 (information): {info}")
        except Exception as e:  # noqa: BLE001 -- information only
            print(f"C115 (information): {type(e).__name__}: {e}")
    ceiling = 1.5 * LOCAL_SOM_MEDIAN_S
    print(f"target 5 s missed: measured {LOCAL_SOM_MEDIAN_S:.2f} s (median); ceiling {ceiling:.2f} s; this run "
          f"{got['wall']:.2f} s")
    assert got["wall"] <= ceiling and got["peak"] <= 400e6, got


def test_preconditioners_agree(board, project, monkeypatch):
    """J_SOM240_1's window (test_local_som_connector_window_under_budget's) solved with the two-level preconditioner
    (the default) and with the near-field blocks alone (precond="near", the reference): the same L within 10
    RESID_TOL, the two-level in fewer iterations."""
    from emsolver.pdn.plane.local import peec
    from emsolver.pdn.plane.local.window import window_board

    spec, cavities, ports, islands = _som_rail(board, project, monkeypatch)
    som = next(p for p in ports if p.name == "J_SOM240_1")
    wb, ws = window_board(board, spec, cavities, som, False, islands=islands)
    g = peec.grid_pitch(wb, ws)
    near = peec.field_solve(wb, ws, g, precond="near")
    two = peec.field_solve(wb, ws, g)
    print(f"J_SOM240_1: near {near.l * 1e12:.6f} pH in {near.iterations}, two-level {two.l * 1e12:.6f} pH in "
          f"{two.iterations} ({two.coarse} coarse functions)")
    assert abs(two.l - near.l) <= 10 * peec.RESID_TOL * abs(near.l)
    assert two.iterations < near.iterations


def test_b_cu_decap_window(board, project, monkeypatch):
    """The window of a part on B.Cu (design 2026-12-23-plate-field-solve §5; rulings R1.3, R1.5, R1.6): PS_1V2's C41,
    a two-pad decap on the bottom side over the In6/B.Cu cavity. WindowSpec.mount names its mounting layer; its
    layers run in stack order, B.Cu last. The run's other cavities (F.Cu/In1, In5/In6) lie outside those layers: each
    keeps its position and index, empty. Ports and islands as test_som_connector_window finds them."""
    from emsolver.pdn.plane import paths
    from emsolver.pdn.plane import run as pr
    from emsolver.pdn.plane.cavities import find_cavities
    from emsolver.pdn.plane.local.window import window_board
    from emsolver.pdn.plane.ports import find_ports
    from emsolver.pipeline import pdn_models
    from shapely.geometry import box

    monkeypatch.setattr(pr, "start", lambda fn: None)  # no path gate beside the build
    spec = next(s for s in project.rails if s.net == "PS_1V2")
    decaps, _, _, _ = pdn_models(board, spec)
    cavities, _ = find_cavities(board, spec.net, spec.ref_net)
    ports, stitches, port_notes = find_ports(board, spec, cavities, [ref for d in decaps for ref in d.refs])
    ports, islands, _, _, _ = pr._paths(board, spec, cavities, ports, stitches, port_notes)
    c41 = next(p for p in ports if p.name == "C41")
    assert c41.layer == "B.Cu" and paths.local_ports(board, spec, cavities, ports)["C41"] == "two_pad"
    _, w = window_board(board, spec, cavities, c41, True, islands=islands)
    st = board.stackup
    assert w.mount == "B.Cu" and w.layers == ("In6.Cu", "B.Cu") and w.layers[-1] == w.mount
    assert [st.index(n) for n in w.layers] == sorted(st.index(n) for n in w.layers)
    assert [c.index for c in w.cavities] == [c.index for c in cavities]
    inside = [c.upper in w.layers and c.lower in w.layers for c in w.cavities]
    assert inside == [False, False, True]
    for c, kept in zip(w.cavities, inside):
        assert c.poly.is_empty != kept and (c.area > 0) == kept
        assert not kept or box(*w.bbox).covers(c.poly)



def test_fullwave_check_is_refused_with_the_reason(board, rail_runs):
    """Task 9 (C): the full-wave check refuses every rail here, with a reason that names the parts it cannot draw and
    says the sign-off uses the 2D result: the regulator, a 0R link (R161, R162, R156), has no ground pad, and each
    port the 2D run reaches through traces or pours (its path ports, as pdn.fullwave passes the ports on: rpc's
    _fw_ports) is named too."""
    from types import SimpleNamespace

    from emsolver import rpc
    from emsolver.pdn.fullwave import FullwaveError
    from emsolver.pdn.fullwave.geometry import build_fw_model

    for spec, _, pdn in rail_runs:
        ports = rpc.Server._fw_ports(board, SimpleNamespace(spec=spec, result=pdn))
        with pytest.raises(FullwaveError) as e:
            build_fw_model(board, spec, ports)
        msg = str(e.value)
        assert msg.startswith(f"no full-wave check of {spec.net}: {spec.source_ref} has no ground pad (GND) on "
                              "F.Cu"), msg
        assert msg.endswith("; the sign-off uses the 2D result"), msg
        path = [p["name"] for p in pdn.ports if p["connection"] == "path" and p["name"] != spec.source_ref]
        assert all(name in msg for name in path) and ("traces or pours" in msg) == bool(path), (spec.net, path, msg)


def test_regulator_links_are_nodes_of_the_f_cu_rail_plate(board, project):
    """Each rail's regulator, the 0R link (R161, R162, R156), has no GND pad, and its rail pad lies on the F.Cu rail
    pour, the rail plate of the F.Cu/In1.Cu cavity: find_ports makes that pad a node of the plate (rule A of the
    copper-path ports design: connection "on_plate"), and no note names the VRM."""
    from emsolver.pdn.plane.cavities import find_cavities
    from emsolver.pdn.plane.ports import find_ports

    for spec in project.rails:
        cavities, _ = find_cavities(board, spec.net, spec.ref_net)
        ports, _, notes = find_ports(board, spec, cavities, [])
        vrm = next(p for p in ports if p.kind == "vrm")
        assert vrm.ref == spec.source_ref and vrm.connection == "on_plate", spec.net
        planes = {c.index: (c.upper, c.lower, c.rail_layer) for c in cavities}
        assert [(n.key, planes[n.cavity]) for n in vrm.nodes] == [(f"P{vrm.ref}.2", ("F.Cu", "In1.Cu", "F.Cu"))]
        assert not any(vrm.ref in n for n in notes), spec.net


def test_gnd_return_of_a_rail_fed_through_a_0r_link_needs_a_return_source(board, project):
    """Every rail here is fed through a 0R link (R161, R162, R156), which has no GND pad. Without a return source the
    engine says so instead of guessing; the suggested one is the buck regulator behind the link and its inductor."""
    from dataclasses import replace

    from emsolver.dc.return_net import return_rail
    from emsolver.suggest import suggest_rails

    found = {r.net: r for r in suggest_rails(board)[0]}
    for spec, regulator in zip(project.rails, ("U48", "U49", "U52"), strict=True):
        rail, why = return_rail(board, replace(spec, return_ref=""))
        assert rail is None and why == (f"{spec.source_ref} has no pad on net 'GND': set the return source to the "
                                        "regulator that makes this supply")
        source = next(s for s in found[spec.net].sources if s.ref == spec.source_ref)
        assert (source.return_ref, source.return_reason) == (regulator, "regulator that makes this supply")
        assert spec.return_ref == regulator and spec.gnd_in_budget
        rail, why = return_rail(board, spec)
        assert why is None and (rail.net, rail.source.ref, rail.source.voltage) == ("GND", regulator, 0.0)


def test_gnd_rise_to_the_regulator_and_to_its_output_capacitor(board, project):
    """PS_1V2 solved to U52's ground pad, and to that of its output capacitor C214, which lies nearer to the load: the
    capacitor reads about a quarter low, which is why it is refused as a return source."""
    from emsolver.dc.network import Rail, Terminal
    from emsolver.dc.return_net import run_return
    from emsolver.dc.run import run_dc

    spec = next(s for s in project.rails if s.net == "PS_1V2")
    ret, why = run_return(board, spec)
    assert why is None and ret.dc.converged and ret.source_ref == "U52"
    assert ret.load_rise_v["U17"] == pytest.approx(1.11e-3, rel=0.03)
    cap = run_dc(board, Rail("GND", Terminal("C214", voltage=0.0), [Terminal("U17", current=0.5)], spec.temp_c))
    assert 0.70 < cap.solution.load_drops["U17"] / ret.load_rise_v["U17"] < 0.85


def test_computed_mounting_l_on_a_real_board(board, project):
    """With computed mounting L, most decaps get a loop inductance in the physical range; the few the model cannot
    trace (decap on F.Cu fed by an F.Cu pour, no via within 10 mm) fall back with a reason, never a crash."""
    from dataclasses import replace

    from emsolver.pipeline import pdn_models

    for spec in project.rails:
        decaps, _, mounts, warnings = pdn_models(board, replace(spec, computed_mount_l=True))
        assert mounts is not None and len(mounts) >= 5, spec.net
        ok = [m for m in mounts if m["error"] is None]
        assert len(ok) >= 0.8 * len(mounts), (spec.net, [m["error"] for m in mounts if m["error"]])
        assert all(0.05e-9 < m["mount_h"] < 10e-9 for m in ok), spec.net
        for m in mounts:
            if m["error"] is not None:
                assert m["mount_h"] is None and any(m["ref"] in w for w in map(str, warnings))


def test_app_rpc_on_the_real_board():
    """What the app asks on open, on a real 8-layer board: project.open, board.geometry for every layer (the payload
    the board view draws), classification, and the focused 3D scene of each rail under its size cap."""
    from emsolver.rpc import Server

    unpack.ensure_board()
    s = Server(io.StringIO())
    p = s.m_project_open({"path": str(PROJECT)})
    b = p["board"]
    assert b["board_id"] == unpack.BOARD_SHA256[:12] and not b["live"]
    assert len(b["layers"]) == 8 and b["warnings"] == [] and len(b["footprints"]) == 660
    total = 0
    for layer in b["layers"]:
        g = s.m_board_geometry({"board_id": b["board_id"], "layer": layer})
        assert g["zones"] and g["pads"] is not None
        total += len(json.dumps(g))
    assert total < 80e6, f"geometry of all layers is {total / 1e6:.1f} MB"  # 56 MB today: a guard, not a target
    cls = {c["net"]: c["cls"] for c in s.m_nets_classify({"board_id": b["board_id"]})}
    assert cls["SOM_5V0"] == "power" and len(cls) == 804
    for rail in p["rails"]:
        scene = s.m_view3d_scene({"board_id": b["board_id"], "rail": rail})
        assert scene["vias"] and scene["decaps"], rail["net"]
        m = s.m_pdn_planemap({"board_id": b["board_id"], "rail": rail, "f_hz": 10e6})
        assert m["nx"] > 10 and m["ny"] > 10 and math.isfinite(m["z_port_ohm"]) and m["z_port_ohm"] > 0
