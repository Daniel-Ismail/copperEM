"""run_pdn_plane (pdn/plane/run.py), the per-rail plane_model setting and the pipeline's dispatch (Task 12).

Most tests run on a small plane pair (30 x 20 mm, d 0.2 mm; grown by the 0.094 mm edge extension, R20.10: N = 651 at
h = 1 mm, 1617 at the 0.625 mm floor) with a 3 x 3 pin load U1, two 0402 decaps and a VRM U5; the demo board's runs
are cached for the module."""

from __future__ import annotations

import dataclasses
import itertools
import json
import math
import os
import subprocess
import sys
import time
from functools import cache
from pathlib import Path

import numpy as np
import pytest
from cases import plane_pair_board, rail_only_board, split_gnd_board, zero_ohm_link
from golden import assert_same_numbers

from emsolver.constants import MU0, RHO_CU_20
from emsolver.dc import DcSetupError
from emsolver.io.kicad import load_kicad_pcb
from emsolver.model import Zone
from emsolver.notes import CAUTION, INFO, UNVALIDATED, note_dict
from emsolver.pdn.elements import Decap, Vrm
from emsolver.pdn.plane import run as pr
from emsolver.pdn.plane.direct import constant_part
from emsolver.pdn.plane.physics import z_series, z_surface
from emsolver.pdn.plane.validated import plane_model_validated
from emsolver.pdn.run import CORNERS, _local_maxima, run_pdn
from emsolver.pipeline import pdn_models, run_pdn_rail
from emsolver.project import ProjectError, load_project, project_to_dict, save_project

ROOT = Path(__file__).resolve().parents[2]
DEMO_PROJECT = ROOT / "examples" / "demo" / "demo.project.toml"
DEMO_BOARD = ROOT / "examples" / "demo" / "demo.kicad_pcb"
GOLDEN = Path(__file__).parent / "data" / "demo_pdn_cavity.golden.json"
MM = 1e-3
F_MAX = 100e6
Z_TARGET = 0.05
DECAPS = [Decap("C1 group 100n 0402", 2, 100e-9, 0.02, 0.5e-9, 0.9, "datasheet", True, ("C1", "C2"))]
VRM = Vrm(1e-3, 1e-9, "default")


def _decap(ref, x, y):  # 0402-like on F.Cu: VDD pad left, GND pad right, 1 mm apart, a via in each pad
    return {"ref": ref, "kind": "decap", "at": (x * MM, y * MM), "pkg": "Capacitor_SMD:C_0402_1005Metric",
            "value": "100n", "pins": [(-0.5 * MM, 0.0, "VDD", True), (0.5 * MM, 0.0, "GND", True)]}


def _load(ref, x, y, extra=()):  # 3 x 3 pins at 1 mm pitch, VDD/GND checkerboard, a via in each pad; extra pins
    pins = [((i - 1) * MM, (j - 1) * MM, "VDD" if (i + j) % 2 == 0 else "GND", True)
            for i in range(3) for j in range(3)]
    return {"ref": ref, "kind": "load", "at": (x * MM, y * MM), "pkg": "BGA", "pins": [*pins, *extra]}


def _vrm(ref, x, y):  # two VDD pins left, two GND pins right, a via in each pad
    pins = [(-MM, -0.5 * MM, "VDD", True), (-MM, 0.5 * MM, "VDD", True), (MM, -0.5 * MM, "GND", True),
            (MM, 0.5 * MM, "GND", True)]
    return {"ref": ref, "kind": "vrm", "at": (x * MM, y * MM), "pkg": "QFN", "pins": pins}


def _board(extra=()):
    parts = [_load("U1", 15, 10, extra), _decap("C1", 19, 10), _decap("C2", 8, 15), _vrm("U5", 26, 5)]
    return plane_pair_board(a=30 * MM, b=20 * MM, d=0.2e-3, parts=parts)


def _spec(**kw):
    from emsolver.project import RailSpec

    return RailSpec("VDD", 1.0, kw.pop("source", "U5"), [("U1", 1.0)], port_ref="U1", **kw)


def _run(board=None, spec=None, decaps=DECAPS, **kw):
    return pr.run_pdn_plane(board or _board(), spec or _spec(), decaps, VRM, Z_TARGET, F_MAX, **kw)


@pytest.fixture
def fresh(monkeypatch):
    """An empty plane-model cache before and after the test (its constants may be patched)."""
    pr.clear_cache()
    yield monkeypatch
    pr.clear_cache()


def _calls(monkeypatch, name):
    """Record the arguments of every call of run.py's `name` (still calling it)."""
    seen = []
    fn = getattr(pr, name)

    def spy(*a, **k):
        seen.append((a, k))
        return fn(*a, **k)

    monkeypatch.setattr(pr, name, spy)
    return seen


@cache
def _demo():
    pr.clear_cache()  # a cold run: its progress has every phase
    p = load_project(DEMO_PROJECT)
    board = load_kicad_pcb(p.board_path)
    spec = p.rails[0]
    phases = []
    r = run_pdn_rail(board, spec, progress=phases.append)
    return board, spec, r, phases


# ---- the demo board ------------------------------------------------------------------------------------------------

def test_demo_runs_2d():  # model "2d", ports include C* and the load, quality fields set
    _, spec, r, phases = _demo()
    assert r.model == "2d" and spec.plane_model == "2d"
    refs = [p["ref"] for p in r.ports]
    assert {"C10", "C11", "C30", "C31", "C32", "C33", "U1", "U3"} == set(refs)
    assert {p["kind"] for p in r.ports} == {"decap", "load", "vrm"}
    assert all(p["n_vias"] >= 1 and len(p["xy_mm"]) == 2 for p in r.ports)
    q = r.quality  # auto_h 1 mm; the via floor 0.875 mm (U3's 0.175 mm barrels) is over 0.75 h: the pair is (2h, h)
    assert q.h == pytest.approx(2e-3) and q.h2 == pytest.approx(1e-3) and q.rho == pytest.approx(0.5)
    assert q.delta is not None and q.peak_shift is not None and q.modes > 0 and q.unknowns > 3000
    assert 0 <= q.guard_err <= pr.GUARD_TOL and q.solve_s > 0
    assert r.validated == plane_model_validated()
    assert len(r.legacy_z) == len(r.f) == len(r.z) and np.all(r.z_lo <= r.z * (1 + 1e-12))
    assert np.all(r.z <= r.z_hi * (1 + 1e-12))
    assert r.markers["M2"][0] == F_MAX and r.markers["M3"] is not None and r.markers["M3"][0] > pr.M3_F_MIN
    assert [e["ref"] for e in r.effectiveness] == ["C10", "C11", "C30", "C31", "C32", "C33"]
    assert len(r.mounts) == 6 and not any(m["used_in_pdn"] for m in r.mounts) and r.mount_validated is None
    assert r.z_board_key is not None and r.other_loads == {}  # U5 has no via into the cavity
    assert any("U5 (load) is left out" in w for w in r.warnings)
    order = [d["phase"] for d in phases]
    assert order.index("mesh") < order.index("modes") < order.index("sweep") < order.index("converge")
    assert all(set(d) == {"phase", "step", "steps"} for d in phases)


def _worst_change(r, spec) -> dict[str, float]:
    """Each decap port's change of the worst |Z_in| up to f_max when it is removed, recomputed in full (the part's
    element open) on the run's cached curve at its band frequencies."""
    from emsolver.pdn.plane.network import z_elements, z_in

    curve = pr.curve_for(r, spec.port_ref)
    band = r.f[r.f <= r.f_max * (1 + 1e-12)]
    zb = curve.zb(band, 1.0)
    z_el = z_elements(band, curve.ports, curve.decaps, curve.vrm)
    worst = np.abs(z_in(zb, z_el, curve.load)).max()
    out = {}
    for p, port in enumerate(curve.ports):
        if port.kind == "decap":
            opened = z_el.copy()
            opened[:, p] = np.inf
            out[port.ref] = float(np.abs(z_in(zb, opened, curve.load)).max() - worst)
    return out


def test_demo_dz_removed_is_the_change_of_the_worst_z():
    """Final review I1: dz_removed_ohm is the change of the band's worst |Z_in| (up to f_max) with the part removed,
    positive where the part helps. Removing C10 or C11 (the 22 uF bulk pair) moves the anti-resonance; at the old
    fixed M1 frequency every demo part read negative."""
    board, spec, r, _ = _demo()
    want = _worst_change(r, spec)
    got = {e["ref"]: e["dz_removed_ohm"] for e in r.effectiveness}
    assert got == pytest.approx(want, rel=1e-9, abs=1e-12)
    assert any(v > 0 for v in got.values()), got


def test_demo_converges():  # R12.2/R12.3: at (2 mm, 1 mm), both at or above the via floor
    r = _demo()[2]
    assert r.quality.converged and not any(w.startswith("plane model not converged") for w in r.warnings)


def test_legacy_switch_bit_identical():  # plane_model="cavity" -> arrays equal to run_pdn on main (golden)
    want = json.loads(GOLDEN.read_text())
    p = load_project(DEMO_PROJECT)
    board = load_kicad_pcb(p.board_path)
    for name, switch in (("switch_off", False), ("switch_on", True)):
        spec = dataclasses.replace(p.rails[0], plane_model="cavity", computed_mount_l=switch)
        r = run_pdn_rail(board, spec)
        assert r.model == "cavity" and r.quality is None and r.legacy_z is None and r.ports == []
        got = {"f": r.f.tolist(), "z": r.z.tolist(), "z_lo": r.z_lo.tolist(), "z_hi": r.z_hi.tolist(),
               "z_re": r.z_complex.real.tolist(), "z_im": r.z_complex.imag.tolist(), "z_target": r.z_target,
               "markers": {k: list(v) if v else None for k, v in r.markers.items()},
               "warnings": [note_dict(w) for w in r.warnings], "unconfirmed": r.unconfirmed,
               "mounts": r.mounts, "mount_validated": list(r.mount_validated) if r.mount_validated else None}
        assert_same_numbers(json.loads(json.dumps(got)), want[name], f"$.{name}")


def test_element_only_rerun_uses_cache(monkeypatch):  # a changed decap C: nothing geometric is built again
    board, spec, first, _ = _demo()
    if first.z_board_key not in pr._CACHE:  # another test emptied the cache since: warm it again
        run_pdn_rail(board, spec)
    decaps, vrm, _, _ = pdn_models(board, spec)
    for name in ("find_cavities", "find_ports", "port_branches", "build_system", "near_correction", "build_modal",
                 "auto_h_of", "find_plane_and_layers"):
        monkeypatch.setattr(pr, name, lambda *a, _n=name, **k: pytest.fail(f"{_n} called on an element-only re-run"))
    changed = [dataclasses.replace(d, c=d.c * 2) for d in decaps]
    load_step = spec.load_step_a or 0.5 * sum(c for _, c in spec.sinks)
    t = time.perf_counter()
    r = pr.run_pdn_plane(board, spec, changed, vrm, spec.voltage * spec.ripple_pct / 100 / load_step, spec.fmax_hz)
    dt = time.perf_counter() - t
    print(f"demo element-only re-run: {dt:.3f} s")
    assert r.z_board_key == first.z_board_key and r.model == "2d"
    assert not np.allclose(np.interp(first.f, r.f, r.z), first.z, rtol=1e-3)  # the elements did change


def test_element_only_rerun_reuses_z_board(fresh):  # R12.7: only frequencies not seen before are evaluated
    first = _run()
    seen = []
    real = pr._Field.z_vias

    def spy(self, f, eps):
        seen.extend(float(x) for x in f)
        return real(self, f, eps)

    fresh.setattr(pr._Field, "z_vias", spy)
    changed = [dataclasses.replace(DECAPS[0], c=DECAPS[0].c * 2)]
    warm = _run(decaps=changed)
    assert seen and not set(seen) & set(first.f.tolist())  # the moved peaks' points only
    assert len(seen) < len(warm.f)
    pr.clear_cache()
    cold = _run(decaps=changed)  # the same elements on an empty cache: the same result
    for name in ("f", "z", "z_lo", "z_hi", "z_complex", "legacy_z"):
        assert np.array_equal(getattr(warm, name), getattr(cold, name)), name
    assert warm.markers == cold.markers and warm.effectiveness == cold.effectiveness
    assert dataclasses.replace(warm.quality, solve_s=0) == dataclasses.replace(cold.quality, solve_s=0)


def test_parallel_run_equals_serial(fresh):  # R12.1: workers change the time, not the result
    from emsolver.pdn.plane import threads

    fresh.setattr(pr, "PARALLEL_MIN_N", 0)  # this board's reduced system is small: chunk it all the same
    sizes = []

    def spy(fn, items):
        sizes.append(len(items))
        return threads.pmap(fn, items)

    fresh.setattr(pr, "pmap", spy)
    runs = []
    for n in (1, 4):
        fresh.setattr(threads, "WORKERS", n)
        pr.clear_cache()
        sizes.clear()
        runs.append(_run())
    assert max(sizes) >= 8  # the sweep's chunks went to the 4 workers
    serial, parallel = runs
    for name in ("f", "z", "z_lo", "z_hi", "z_complex", "legacy_z"):
        assert np.array_equal(getattr(serial, name), getattr(parallel, name)), name
    assert serial.markers == parallel.markers and serial.effectiveness == parallel.effectiveness
    assert {k: v.tolist() for k, v in serial.other_loads.items()} == {k: v.tolist() for k, v in
                                                                       parallel.other_loads.items()}
    assert dataclasses.replace(serial.quality, solve_s=0) == dataclasses.replace(parallel.quality, solve_s=0)
    assert serial.warnings == parallel.warnings


def test_threads_start_runs_beside_and_may_call_pmap(monkeypatch):  # R12.1: the convergence check beside the guard
    import threading

    from emsolver.pdn.plane import threads

    for n in (1, 4):
        monkeypatch.setattr(threads, "WORKERS", n)
        here = threading.get_ident()
        job = threads.start(lambda: (threading.get_ident(), threads.pmap(lambda x: x * x, list(range(20)))))
        where, squares = job.result(timeout=60)
        assert squares == [x * x for x in range(20)] and (where == here) == (n == 1)
        with pytest.raises(ZeroDivisionError):
            threads.start(lambda: 1 / 0).result(timeout=60)


# ---- fallbacks to the legacy model ---------------------------------------------------------------------------------

def test_no_cavity_falls_back_to_lumped(fresh):
    board = dataclasses.replace(_board(), zones=[rail_only_board().zones[0]])
    r = _run(board)
    legacy = run_pdn(board, "VDD", "GND", "U1", DECAPS, VRM, Z_TARGET, 1.0, 1.0, F_MAX)
    assert r.model == "cavity" and r.quality is None
    assert r.warnings[0] == "no plane pair for VDD over GND: lumped model" and r.warnings[0].severity == UNVALIDATED
    assert r.warnings[1:] == legacy.warnings
    for name in ("f", "z", "z_lo", "z_hi", "z_complex"):
        assert np.array_equal(getattr(r, name), getattr(legacy, name)), name
    assert r.markers == legacy.markers and r.z_target == legacy.z_target


def _islanded(strip: bool):
    """_board with its planes cut back to y <= 18 mm and, with `strip`, a 0.6 x 24 mm island of both planes beside
    them (y 18.5-19.1 mm), its vias 0.04 mm drills (the via floor 0.225 mm, under the island's neck / 3)."""
    from shapely.geometry import box

    board = _board()
    fill = [list(box(0, 0, 30 * MM, 18 * MM).exterior.coords)[:-1]]
    if strip:
        fill.append(list(box(3 * MM, 18.5 * MM, 27 * MM, 19.1 * MM).exterior.coords)[:-1])
    return dataclasses.replace(board, zones=[dataclasses.replace(z, filled=fill) for z in board.zones],
                               vias=[dataclasses.replace(v, diameter=0.1 * MM, drill=0.04 * MM) for v in board.vias])


def test_mesh_too_fine_reported_before_meshing(fresh):
    """N3: a thin island whose neck would force a mesh over BASE_UNKNOWN_CAP unknowns is reported before anything is
    meshed, in an UNVALIDATED note naming the island and the h it forces, and the run gives the legacy model instead
    of meshing it. The cap is lowered here to keep the board small: the island takes this board from 549 unknowns
    (h 1 mm) to ~8,800 (h 0.254 mm), over a cap of 4,000; the real cap holds the boards measured with room."""
    from emsolver.pdn.plane import mesh

    assert 10 * 29696 <= pr.BASE_UNKNOWN_CAP <= pr.UNKNOWN_CAP  # 10 x the largest board measured; within the pair's
    fresh.setattr(pr, "BASE_UNKNOWN_CAP", 4000)

    def meshed(*a, **k):
        raise AssertionError("the base mesh was built")

    fresh.setattr(pr, "_mesh", meshed)
    board = _islanded(True)
    r = _run(board)
    legacy = run_pdn(board, "VDD", "GND", "U1", DECAPS, VRM, Z_TARGET, 1.0, 1.0, F_MAX)
    assert r.model == "cavity" and r.quality is None
    why = r.warnings[0]
    assert why.severity == UNVALIDATED and why.startswith("mesh too fine: "), why
    assert ("the island of VDD on In2.Cu over GND on In1.Cu at (15, 18.8) mm (19 mm² and a 0.762 mm neck as meshed, "
            "with the fringing extension) forces h = 0.254 mm, about 8,813 unknowns over the plane model's cap of "
            "4,000: legacy lumped model used") in why, why
    for name in ("f", "z", "z_lo", "z_hi"):
        assert np.array_equal(getattr(r, name), getattr(legacy, name)), name
    plain = _islanded(False)  # without the island: h 1 mm, under that cap
    cavs, _ = pr.find_cavities(plain, "VDD", "GND")
    ports, stitches, _ = pr.find_ports(plain, _spec(), cavs, ["C1", "C2"])
    assert mesh.auto_h_of(cavs, ports, stitches, 1e9).cells < 4000


def test_signoff_port_not_in_model_falls_back(fresh):
    board = _board()
    board = dataclasses.replace(board, vias=[v for v in board.vias  # U1's nine pins: 14..16 x 9..11 mm
                                             if not (13.5 * MM < v.center[0] < 16.5 * MM
                                                     and 8.5 * MM < v.center[1] < 11.5 * MM)])
    r = _run(board)
    assert r.model == "cavity"
    assert any("U1, the sign-off port, is not in the plane model" in w and w.severity == UNVALIDATED
               for w in r.warnings)


def _trace_fed_vrm_board(vias: bool):
    """The small board with its VRM U5 at (26, 5) mm fed through a 12 mm F.Cu VDD trace from its VDD pad at (25, 4.5)
    to a VDD via at (13, 4.5) into the plane (as the Kria K26's regulators, through a 0R link and traces); vias: U5
    also has a via in each pad, as _board's."""
    from emsolver.model import Track, Via

    parts = [_load("U1", 15, 10), _decap("C1", 19, 10), _decap("C2", 8, 15), _vrm("U5", 26, 5)]
    if not vias:
        parts[-1]["pins"] = [(dx, dy, net, False) for dx, dy, net, _ in parts[-1]["pins"]]
    board = plane_pair_board(a=30 * MM, b=20 * MM, d=0.2e-3, parts=parts)
    trace = Track("F.Cu", "VDD", (25 * MM, 4.5 * MM), (13 * MM, 4.5 * MM), 0.5 * MM)
    feed = Via("VDD", (13 * MM, 4.5 * MM), 0.4 * MM, 0.2 * MM, ("F.Cu", "B.Cu"))
    return dataclasses.replace(board, tracks=[*board.tracks, trace], vias=[*board.vias, feed])


def test_vrm_not_in_plane_model_falls_back(fresh):
    """CI-fix ruling R-CI.6: a rail whose regulator (spec.source_ref, role "vrm") is not in the plane model's port
    matrix gets the legacy model, as one whose sign-off port is not: the plane notes first (U5 not locally
    connected: its trace reaches a via only 12 mm away), then the note naming the VRM."""
    board = _trace_fed_vrm_board(vias=False)
    r = _run(board)
    legacy = run_pdn(board, "VDD", "GND", "U1", DECAPS, VRM, Z_TARGET, 1.0, 1.0, F_MAX)
    assert r.model == legacy.model == "cavity" and r.quality is None and r.z_board_key is None
    for name in ("f", "z", "z_lo", "z_hi"):
        assert np.array_equal(getattr(r, name), getattr(legacy, name)), name
    assert r.markers == legacy.markers
    why = ("U5, the VRM, is not connected to the planes in the plane model (see the notes before; a regulator fed "
           "through traces is not modelled yet): legacy lumped model used")
    at = r.warnings.index(why)
    assert r.warnings[at].severity == UNVALIDATED
    port = next(k for k, w in enumerate(r.warnings) if w.startswith("U5 (vrm) is not locally connected"))
    assert port < at and r.warnings[port].severity == UNVALIDATED
    assert r.warnings[at + 1:] == legacy.warnings  # then the legacy model's own, as with the sign-off port
    # the plane map follows the curve: the legacy map (pdn.planemap.plane_map)
    from emsolver.pdn.plane.planemap import plane_maps
    from emsolver.pdn.planemap import plane_map

    (m,) = plane_maps(board, _spec(), DECAPS, VRM, 2e7, 24)
    ref = plane_map(board, _spec(), DECAPS, VRM, 2e7, 24)
    assert np.array_equal(m.z_ohm, ref.z_ohm, equal_nan=True) and m.z_port_ohm == ref.z_port_ohm


def test_vrm_with_vias_into_the_plane_runs_2d(fresh):
    """The same board with a via in each of U5's pads: U5 is a port of the plane model and the 2D model runs."""
    r = _run(_trace_fed_vrm_board(vias=True))
    assert r.model == "2d" and r.quality is not None
    assert [p["ref"] for p in r.ports] == ["C1", "C2", "U1", "U5"]
    assert not any("the VRM, is not connected" in w for w in r.warnings)


def test_vrm_rule_only_for_a_vrm_role(fresh):
    """No source_ref, or a source_ref that is also a decap or load of the rail (its existing _vrm_note): no VRM port
    is asked for, so the rule does not apply and the 2D model runs."""
    board = _trace_fed_vrm_board(vias=False)
    assert _run(board, _spec(source="")).model == "2d"
    both = _run(board, _spec(source="U1"))
    assert both.model == "2d"
    assert any("U1, the VRM, is also a load port of the rail" in w for w in both.warnings)
    assert not any("the VRM, is not connected" in w for w in both.warnings)


def test_vrm_note_survives_a_cached_entry_of_another_source(fresh):
    """No source_ref, and a source_ref that is the load, give the ports the same roles: their cache entries are still
    two, since the entry holds the _vrm_note."""
    note = "U1, the VRM, is also a load port of the rail"
    none = _run(spec=_spec(source=None))
    load = _run(spec=_spec(source="U1"))
    assert not any(note in w for w in none.warnings)
    assert any(note in w for w in load.warnings)


def test_capacitive_loop_decaps_are_named_in_one_caution(fresh):
    """C2 and C3 sit on a VDD island of their own, so they couple to the load only through the plane capacitance
    (l_eff_h None): one CAUTION names both."""
    parts = [_load("U1", 15, 10), _decap("C1", 19, 10), _decap("C2", 5, 15), _decap("C3", 5, 5), _vrm("U5", 26, 5)]
    board = plane_pair_board(a=30 * MM, b=20 * MM, d=0.2e-3, parts=parts)
    rings = [[(x0, 0.0), (x1, 0.0), (x1, 20 * MM), (x0, 20 * MM)] for x0, x1 in ((0.0, 9 * MM), (11 * MM, 30 * MM))]
    zones = [Zone("VDD", board.zones[0].layer, rings), board.zones[1]]
    decaps = [dataclasses.replace(DECAPS[0], n=3, refs=("C1", "C2", "C3"))]
    r = _run(dataclasses.replace(board, zones=zones), decaps=decaps)
    assert r.model == "2d"
    assert [e["ref"] for e in r.effectiveness if e["l_eff_h"] is None] == ["C2", "C3"]
    said = [w for w in r.warnings if "only capacitively" in w]
    assert said == [("C2, C3 reach the load only capacitively in the plane model (no conductive path to it on the "
                     "planes): no loop inductance")]
    assert said[0].severity == CAUTION
    assert not any("only capacitively" in w for w in _run().warnings)  # every part has a path: no note


# ---- the run on the small board ------------------------------------------------------------------------------------

@cache
def _small():
    pr.clear_cache()
    return _run()


def test_small_board_converges_with_markers_and_loads():
    r = _small()
    q = r.quality
    dz, pk = pr._limits(q.rho)  # the 0.125 mm barrels' floor, 0.625 mm, is the finer mesh (R12.3)
    assert r.model == "2d" and q.converged and q.delta <= dz and q.peak_shift <= pk
    # the 30 x 20 mm plane grown by the edge extension, 0.094 mm a side (R20.10): 49 x 33 cells at 0.625 mm
    assert (q.h, q.h2, q.rho) == pytest.approx((1e-3, 0.625e-3, 0.625)) and q.unknowns == 1617
    assert 0 < q.guard_err <= pr.GUARD_TOL
    assert [p["ref"] for p in r.ports] == ["C1", "C2", "U1", "U5"]
    assert np.isclose(r.f, 1e6, rtol=1e-12).any() and np.isclose(r.f, F_MAX, rtol=1e-12).any()  # C12.6
    m1 = r.markers["M1"]
    cursor = m1[0] if m1 else F_MAX
    assert [e["ref"] for e in r.effectiveness] == ["C1", "C2"] and all(e["share"] is not None
                                                                       for e in r.effectiveness)
    assert all(e["dz_removed_ohm"] is not None for e in r.effectiveness) and cursor > 0  # the band, M1 or not
    assert r.legacy_z.shape == r.f.shape and not any(w.startswith("plane model not") for w in r.warnings)


def test_other_loads_reported(fresh):
    board = plane_pair_board(a=30 * MM, b=20 * MM, d=0.2e-3, parts=[
        _load("U1", 15, 10), _load("U2", 6, 6), _decap("C1", 19, 10), _decap("C2", 8, 15), _vrm("U5", 26, 5)])
    from emsolver.project import RailSpec

    spec = RailSpec("VDD", 1.0, "U5", [("U1", 1.0), ("U2", 0.5)], port_ref="U1")
    r = _run(board, spec)
    assert list(r.other_loads) == ["U2"] and r.other_loads["U2"].shape == r.f.shape
    assert np.all(r.other_loads["U2"] > 0)


def test_demo_m3_is_the_plane_resonance():
    # the legacy model's M3 is the (1, 0) mode of the plane's bounding rectangle (786 MHz on the demo); the plane model
    # finds the first peak of the board's own self term at U1, which the real outline (notch, antipads) moves lower
    want = json.loads(GOLDEN.read_text())["switch_off"]["markers"]["M3"][0]
    f3, z3 = _demo()[2].markers["M3"]
    assert 0.85 * want < f3 < want and z3 > 0


# ---- carries C12.2, C12.8 ------------------------------------------------------------------------------------------

def test_overlapping_barrels_are_a_run_error(fresh):
    board = _board(extra=[(-1 * MM + 0.15 * MM, -1 * MM, "VDD", True)])  # a VDD via 0.15 mm from another (r 0.125)
    with pytest.raises(DcSetupError, match=r"rail VDD: .*vias V\d+ and V\d+ overlap"):
        _run(board)


def test_close_pair_noted(fresh):
    board = _board(extra=[(-1 * MM + 0.4 * MM, -1 * MM, "VDD", True)])  # s = 0.4 mm < 4 sqrt(r r) = 0.5 mm
    r = _run(board)
    note = next(w for w in r.warnings if "via pairs closer than 4 x their radii" in w)
    assert note.severity == UNVALIDATED and "(V0-V9)" in note


def test_vrm_also_a_load_noted(fresh):
    r = _run(spec=_spec(source="U1"))
    note = next(w for w in r.warnings if "the VRM, is also a load port" in w)
    assert note.startswith("U1") and note.severity == UNVALIDATED
    assert "vrm" not in {p["kind"] for p in r.ports}


def test_validation_gate_failure_noted(fresh):
    fresh.setattr(pr, "plane_model_validated", lambda: (False, "case 3: off by 9 %"))
    r = _run()
    assert r.validated == (False, "case 3: off by 9 %")
    assert any(w == "plane model not validated: case 3: off by 9 %" and w.severity == UNVALIDATED for w in r.warnings)


# ---- R12.6: the decaps' ESL with the plane model ---------------------------------------------------------------------

def _rail_run(spec):
    from emsolver.pipeline import run_pdn_rail

    return run_pdn_rail(_board(), spec)


def test_esl_body_h_used_whatever_the_switch(fresh):  # spec §4.3: the mounting is the branch network either way
    group = pdn_models(_board(), _spec())[0][0].name
    plain = {"name": group, "c_f": 100e-9, "esr_ohm": 0.02, "derate": 0.9, "source": "datasheet"}
    body = {**plain, "esl_body_h": 0.9e-9}
    off, on = (_rail_run(_spec(decap_overrides=[body], computed_mount_l=s)) for s in (False, True))
    plain = _rail_run(_spec(decap_overrides=[plain]))
    assert off.model == on.model == "2d"
    assert np.array_equal(off.z, on.z) and np.array_equal(off.z_lo, on.z_lo) and np.array_equal(off.z_hi, on.z_hi)
    assert not np.allclose(off.z, np.interp(off.f, plain.f, plain.z), rtol=1e-3)  # esl_body_h is attached
    switch = [w for w in off.warnings if "computed_mount_l" in w]
    assert len(switch) == 1 and switch[0].severity == INFO and not any("computed_mount_l" in w for w in on.warnings)
    assert not any("used whole" in w for w in [*off.warnings, *on.warnings])
    assert group not in off.unconfirmed and group not in on.unconfirmed  # a datasheet body ESL, C/ESR/derate given
    assert group in plain.unconfirmed  # the package's body ESL is a default
    _, a, b = np.intersect1d(off.f, plain.f, return_indices=True)  # the base grid (their refined peaks differ)
    assert len(a) > 300 and np.array_equal(off.legacy_z[a], plain.legacy_z[b])  # the legacy curve: flat mounting


def test_mount_switch_note_only_when_set_off(fresh):  # R12.9: a default run carries no note on the switch
    from emsolver.project import rail_spec_from_dict

    rail = {"net": "VDD", "voltage": 1.0, "source": {"ref": "U5"}, "sinks": [{"ref": "U1", "current_a": 1.0}],
            "port": {"ref": "U1"}}
    unset, off = rail_spec_from_dict(rail), rail_spec_from_dict(dict(rail, computed_mount_l=False))
    assert unset.computed_mount_l is None and off.computed_mount_l is False  # not given / set off by the user
    assert unset.settings()["computed_mount_l"] is False and off.settings() == unset.settings()
    assert not any("computed_mount_l" in w for w in _rail_run(unset).warnings)
    switch = [w for w in _rail_run(off).warnings if "computed_mount_l" in w]
    assert len(switch) == 1 and switch[0].severity == INFO and "legacy model only" in switch[0]
    assert not any("computed_mount_l" in w for w in _demo()[2].warnings)  # the demo project does not set it


def test_typed_total_esl_used_whole_whatever_the_switch(fresh):
    group = pdn_models(_board(), _spec())[0][0].name
    total = {"name": group, "esl_h": 1.2e-9, "source": "user"}
    for s in (False, True):
        r = _rail_run(_spec(decap_overrides=[total], computed_mount_l=s))
        note = next(w for w in r.warnings if "used whole" in w)
        assert note.severity == CAUTION and "1200 pH" in note


# ---- C12.7, R12.2, R12.3: the convergence pair ---------------------------------------------------------------------

def test_pair_meshes_stay_at_or_above_the_via_floor():
    mm = 1e-3
    assert pr._finer_h(1 * mm, 0.4 * mm) == pytest.approx(0.5 * mm)  # h / 2
    assert pr._finer_h(1 * mm, 0.625 * mm) == pytest.approx(0.625 * mm)  # the floor, at most 0.75 h
    assert pr._finer_h(1 * mm, 0.75 * mm) == pytest.approx(0.75 * mm)
    assert pr._finer_h(1 * mm, 0.875 * mm) is None  # the pair is (2 h, h)
    assert pr._finer_h(1 * mm, 1 * mm) is None
    assert pr._limits(0.5) == (pr.CONV_DZ, pr.CONV_PEAK)  # spec §5.6 exactly
    for rho in (0.5, 0.625, 0.75):  # the finer result's estimated error, change rho^2 / (1 - rho^2): 1 % and 1/3 %
        dz, pk = pr._limits(rho)
        est = rho**2 / (1 - rho**2)
        assert dz * est == pytest.approx(0.01) and pk * est == pytest.approx(0.01 / 3)


def _converged_second_time(fresh):
    """Patch _convergence: the first pair misses (delta 50 %), later pairs are measured."""
    real, calls = pr._convergence, []

    def conv(*a, **k):
        calls.append(a[0].sys.h)
        return (0.5, 0.0) if len(calls) == 1 else real(*a, **k)

    fresh.setattr(pr, "_convergence", conv)
    return calls


def test_extra_refinement_when_the_first_pair_misses(fresh):  # spec §5.6 / R12.2: (2 mm, 1 mm) then (1, 0.625 mm)
    real = pr.auto_h_of  # h / 2 = 1 mm is above the 0.625 mm floor; below 1 mm, the floor
    fresh.setattr(pr, "auto_h_of", lambda *a: dataclasses.replace(real(*a), h=2e-3))
    calls = _converged_second_time(fresh)
    builds = _calls(fresh, "build_modal")
    r = _run()
    q = r.quality
    assert calls == pytest.approx([2e-3, 1e-3])  # (2, 1) missed; then (1, 0.625) compared
    assert (q.h, q.h2, q.rho) == pytest.approx((1e-3, 0.625e-3, 0.625)) and q.converged and q.unknowns == 1617
    hs = [c[0][0].h for c in builds]  # the pair's two models are built side by side (threads.pmap): either first
    assert sorted(hs[:2]) == pytest.approx([1e-3, 2e-3]) and hs[2:] == pytest.approx([0.625e-3])
    assert not any(w.startswith("plane model not converged") for w in r.warnings)
    calls.clear()
    builds.clear()
    again = _run()  # an element-only re-run: the finer mesh is in the cache entry
    assert builds == [] and again.quality.h2 == pytest.approx(0.625e-3) and np.array_equal(again.z, r.z)


class _Stop(Exception):
    """What a progress callback raises to stop a run (rpc._fw_rebuilding: a full-wave check's warm-up rebuild
    cancelled, or out of its time)."""


def _same_as_fresh(r):
    """r equals a run of the rail on an empty cache (curve, warnings, quality but its time)."""
    pr.clear_cache()
    clean = _run()
    assert np.array_equal(r.z, clean.z) and np.array_equal(r.f, clean.f) and r.warnings == clean.warnings
    assert dataclasses.replace(r.quality, solve_s=0) == dataclasses.replace(clean.quality, solve_s=0)


@pytest.mark.parametrize("at", [("mesh", 0), ("mesh", 1), ("modes", 0), ("modes", 1)])
def test_stop_within_the_refinement_leaves_the_entry_whole(fresh, at):
    """A run stopped at a report of its extra refinement (spec §5.6), after its cache entry is stored, leaves the
    entry as if the refinement had not started: the next run of the rail refines and gives what a run on an empty
    cache gives, its "not converged" note included (final re-review I-1: it raised AttributeError on every later run
    until the entry was evicted)."""
    real = pr.auto_h_of  # (2, 1 mm), then the refinement to the 0.625 mm floor
    fresh.setattr(pr, "auto_h_of", lambda *a: dataclasses.replace(real(*a), h=2e-3))
    fresh.setattr(pr, "_convergence", lambda *a, **k: (0.5, 0.0))  # every pair misses: the run refines
    seen = []

    def stop(ev):
        seen.append(ev["phase"])
        if "converge" in seen and (ev["phase"], ev["step"]) == at:  # the first such report after the first pair's
            raise _Stop(at)

    with pytest.raises(_Stop):
        _run(progress=stop)
    assert seen[-1] == at[0] and seen.count("converge") == 2 and len(pr._CACHE) == 1  # stopped after it was stored
    again = _run()
    q = again.quality
    assert (q.h, q.h2) == pytest.approx((1e-3, 0.625e-3)) and not q.converged
    note = next(w for w in again.warnings if w.startswith("plane model not converged"))
    assert note.severity == UNVALIDATED and "from h = 1 mm to 0.625 mm" in note
    _same_as_fresh(again)


@pytest.mark.parametrize("where", ["report", "guard"])
def test_stop_while_the_convergence_check_runs_beside_waits_for_it(fresh, where):
    """A run stopped while its convergence check runs beside the guard (threads.start; at the "converge" report, or
    an error in the guard) returns only once that check has ended: it sweeps the entry's coarser mesh, which
    plane.lock no longer guards once the run has left (final re-review I-1). The next run gives what a fresh one
    gives."""
    import threading

    from emsolver.pdn.plane import threads

    fresh.setattr(threads, "WORKERS", 2)  # the check in a thread of its own
    real, beside, running, go = pr._convergence, [], [], threading.Event()

    def slow(*a, **k):
        beside.append(threading.current_thread().name)
        running.append(1)
        try:
            assert go.wait(30)  # until the run is stopped, then on for a while
            time.sleep(0.5)
            return real(*a, **k)
        finally:
            running.pop()

    def stop(ev):
        if where == "report" and ev["phase"] == "converge":
            go.set()
            raise _Stop

    def guard(*a, **k):
        go.set()
        raise _Stop

    fresh.setattr(pr, "_convergence", slow)
    if where == "guard":
        fresh.setattr(pr, "_guard", guard)
    with pytest.raises(_Stop):
        _run(progress=stop)
    assert beside == ["emsolver-plane-beside"] and running == []  # it ran beside the guard, and it has ended
    fresh.setattr(pr, "_convergence", real)
    fresh.undo()  # the real guard and threads again
    _same_as_fresh(_run())


def test_no_finer_mesh_than_the_floor_noted(fresh):  # the small board's first pair is (1, 0.625 mm): 0.625 is the floor
    calls = _converged_second_time(fresh)
    r = _run()
    q = r.quality
    assert calls == pytest.approx([1e-3]) and not q.converged and q.delta == 0.5
    assert (q.h, q.h2) == pytest.approx((1e-3, 0.625e-3))
    note = next(w for w in r.warnings if w.startswith("plane model not converged"))
    assert note.severity == UNVALIDATED and "from h = 1 mm to 0.625 mm" in note and "limit 1.6 %" in note
    assert "no finer mesh than h = 0.625 mm at or above the via floor of 0.625 mm" in note


def test_half_h_skipped_over_the_unknown_cap(fresh):
    fresh.setattr(pr, "UNKNOWN_CAP", 1000)  # 651 unknowns at h (31 x 21, the grown plane): 651 x 1.6^2 = 1667 estimated
    r = _run()
    q = r.quality
    assert q.h2 is None and q.delta is None and not q.converged and q.unknowns == 651 and q.rho is None
    note = next(w for w in r.warnings if "the convergence mesh h = 0.625 mm" in w)
    assert note.severity == UNVALIDATED and "1667 unknowns" in note and "1 mm has 651" in note


def test_half_h_skipped_when_a_branch_goes_non_passive(fresh):
    fresh.setattr(pr, "_non_passive_branches", lambda fld, ports, branches: ["U1"])
    r = _run()
    assert r.quality.h2 is None and not r.quality.converged
    assert any("branch of U1 non-passive" in w and w.severity == UNVALIDATED for w in r.warnings)


def test_non_passive_branch_check():
    pr.clear_cache()
    _run()
    plane = next(iter(pr._CACHE.values()))
    assert pr._non_passive_branches(plane.fine, plane.ports, plane.branches) == []
    neg = plane.fine.dl.copy()
    neg.data[:] = -1e-6  # a near field far below any branch: every port with columns goes non-passive
    fld = dataclasses.replace(plane.fine, dl=neg)
    assert pr._non_passive_branches(fld, plane.ports, plane.branches) == ["C1", "C2", "U1", "U5"]
    pr.clear_cache()


H_PAIR = 0.625e-3  # the small board's convergence mesh: its via floor


def _link_board(i: int, j: int):
    """The small board with the rail on F.Cu over GND In1, U1, C1 and C2 on B.Cu (their vias reach the F.Cu plate),
    and the VRM R5 a 0R link (zero_ohm_link: 0.8 x 0.95 mm pads, r_pad = 0.2235 (w + h) = 0.391 mm, ruling R2.1)
    whose rail pad lies on the F.Cu plate (ports.py rule A), its centre on cell (i, j)'s centre of the H_PAIR lattice
    (anchored at the grown outline's lower-left corner, -edge_m in x and y)."""
    def board(x: float, y: float):
        parts = [{**p, "layer": "B.Cu"} for p in (_load("U1", 15, 10), _decap("C1", 19, 10), _decap("C2", 8, 15))]
        parts.append(zero_ohm_link("R5", (x - 1.65 * MM / 2, y)))  # pad 2, on VDD, at (x, y)
        return plane_pair_board(a=30 * MM, b=20 * MM, d=0.2e-3, rail_layer="F.Cu", ref_layer="In1.Cu", parts=parts)

    e = pr.find_cavities(board(25 * MM, 5 * MM), "VDD", "GND")[0][0].edge_m
    return board(-e + (i + 0.5) * H_PAIR, -e + (j + 0.5) * H_PAIR)


def _pad_column(fld) -> int:
    return next(k for k, v in enumerate(fld.sys.vias) if v.pad)


def test_pad_node_on_a_cell_centre_keeps_the_convergence_mesh(fresh):
    """Ruling R2.2 in the convergence pair (Task 2 review, Important). R5's rail pad node sits on a cell centre of the
    pair's finer mesh (H_PAIR, the floor of U1's and the decaps' vias), where its near-field self term is
    (µ0 d / 2π) ln(r_e / r_pad) < 0 (r_pad = 0.391 mm over r_e = 0.1985 h = 0.124 mm), its branch zero and its
    plate segment 0. That is the finite pad's own field, not a branch going non-passive: the mesh is kept, and the
    pair compares (1 mm, 0.625 mm) with no "non-passive" skip."""
    board, spec = _link_board(40, 8), _spec(source="R5")
    cavities, _ = pr.find_cavities(board, "VDD", "GND")
    ports, stitches, _ = pr.find_ports(board, spec, cavities, ["C1", "C2"])
    r5 = next(p for p in ports if p.ref == "R5")
    assert r5.connection == "on_plate" and [n.key for n in r5.nodes] == ["PR5.2"]
    fld = pr._mesh(cavities, ports, stitches, H_PAIR, "VDD")
    k, rp = _pad_column(fld), r5.nodes[0].r
    assert fld.sys.b[:, k].nnz == 1  # on a cell centre
    r_e = H_PAIR * math.exp(-np.euler_gamma) / (2 * math.sqrt(2))
    assert rp > r_e and fld.dl[k, k] == pytest.approx(MU0 * cavities[0].d / (2 * math.pi) * math.log(r_e / rp))
    branches = [pr.port_branches(board, p, "VDD", "GND", cavities) for p in ports]
    assert pr._non_passive_branches(fld, ports, branches) == []

    r = _run(board, spec)
    assert r.model == "2d" and (r.quality.h, r.quality.h2) == pytest.approx((1e-3, H_PAIR))
    assert not any("non-passive" in w for w in r.warnings)


def test_pad_node_near_field_stays_in_the_modal_passivity_check(fresh):
    """What does check an on-plate port's lifted impedance (its columns' own Z_v: the branch is zero): the static
    via-loop inductance of the port columns, ΔL in it (modal.build_modal, M6.1). A pad term that outweighs the
    lattice's own spreading inductance (here -1 µH) makes the modal model not passive, naming the pad."""
    r = _run(_link_board(40, 8), _spec(source="R5"))
    plane = pr._CACHE[r.z_board_key]
    fld = plane.fine
    k = _pad_column(fld)
    assert fld.sys.vias[k].key == "PR5.2" and fld.model is not None
    neg = fld.dl.tolil()
    neg[k, k] = -1e-6
    model = pr.build_modal(fld.sys, plane.f_top, pr.MODAL_TOL, dl=neg.tocsr())
    assert not model.ok
    note = next(n for n in model.notes if "static via-loop inductance is not passive" in n)
    assert note.endswith("around vias PR5.2 (near-field terms of a dense via field): swept with direct solves")


# ---- the guard's check (spec §5.4; fix round 2) -------------------------------------------------------------------

def _guarded(board=None, spec=None):
    """A run's sign-off mesh with a fresh _Curve on it (the nominal elements, the load U1)."""
    r = _run(board, spec)
    plane = pr._CACHE[r.z_board_key]
    return plane.fine, pr._Curve(plane.fine, plane, r.decaps, VRM, "U1"), r


def test_guard_takes_out_the_lossy_constant_mode(fresh):
    """The guard compares Z_board's self term at the load less the constant mode as both solves carry it, lossy:
    direct.constant_part's term (the solves' own Y') is the modal model's constant-mode term to 1e-12 and 1 / (j w eps
    C (1 - j tan_d)) on this one-cavity board. What is left is the spreading: j w rho(f) static_l lifted through the
    branches (rho = Z' / (j w mu0 d): the plates' resistance and internal inductance), 0.289 mOhm + j w 99.6 pH,
    measured to 4e-9 at 100 kHz and 2e-8 at 1 MHz. With the lossless C taken out (before), 278 ohm and 27.9 ohm were
    left: 9.4e5 and 4.0e4 times that. The via-level path (_pad_modes None) gives the same to 1e-8."""
    fld, curve, _ = _guarded()
    m, cav, ld = fld.model, fld.sys.cavities[0], curve.load
    for f, eps in itertools.product((1e5, 1e6), (1.0, 1.05)):
        fa, w = np.array([f]), 2 * math.pi * f
        g, y = constant_part(fld.sys, f, eps)
        cap = np.einsum("c,cij->ij", eps * (1 - 1j * m.tan_d), m.const_c)
        np.testing.assert_allclose(g @ np.linalg.solve(y, g.T), m.const_g @ np.linalg.solve(cap, m.const_g.T) / (1j * w),
                                   rtol=1e-12)
        zv = fld.direct(f, eps)
        zb = curve._board(zv[None], fa)[0]
        rest = curve.checked(zb, f, eps)[1]
        lossy = 1 / (1j * w * eps * m.c_total[0] * (1 - 1j * cav.tan_d))
        assert abs(rest - (zb[ld, ld] - lossy)) < 1e-5 * abs(rest)
        zp = z_series(fa, cav.d, z_surface(fa, RHO_CU_20, cav.t_upper), z_surface(fa, RHO_CU_20, cav.t_lower))[0]
        spread = curve._board((zp / (MU0 * cav.d) * m.static_l)[None], fa)[0, ld, ld]
        assert abs(rest - spread) < 1e-6 * abs(rest)
        assert abs(zb[ld, ld] - 1 / (1j * w * eps * m.c_total[0])) > 1e4 * abs(rest)  # the lossless one: tan_d / (w C)
        curve._gp = None  # as for a port over two sets no run joins
        assert abs(curve.checked(zb, f, eps, z_vias=lambda zv=zv: zv)[1] - rest) < 1e-6 * abs(rest)
        curve._gp = False


def test_guard_trips_on_a_spreading_error_at_1_mhz(fresh):
    """3 pH more near field on the load's columns in the modal model (lam_pp: Z_board[L, L] gains j w rho 3 pH and
    nothing else) is a 3.5 % error of the load's spreading at 1 MHz (|rho| 1.28): the guard reads it at full scale
    there and trips. Z_in (the VRM and decaps attached, 9.1 mOhm) moves by 0.26 %, so the Z_board term trips it. With
    the lossless plane capacitance taken out (before), the same error read 8.7e-7."""
    fld, curve, _ = _guarded()
    at_1mhz = [(1e6, 1.0, 1.0, eps) for eps in pr.GUARD_EPS]
    assert pr._guard(curve, at_1mhz) < 1e-6  # measured 7e-8
    fa, ld = np.array([1e6]), curve.load
    good = curve.zb(fa, 1.0)[0]
    cols = [curve.cols[(n.key, n.cavity)] for n in curve.ports[ld].nodes]
    lam = fld.model.lam_pp.copy()
    lam[0][np.ix_(cols, cols)] += 3e-12
    fld.use(dataclasses.replace(fld.model, lam_pp=lam))
    bad = pr._Curve(fld, curve.plane, curve.decaps, VRM, "U1")
    err = pr._guard(bad, at_1mhz)
    zm, zd = bad.zb(fa, 1.0)[0], bad._board(fld.direct(1e6, 1.0)[None], fa)[0]
    a, b = bad.checked(zm, 1e6, 1.0), bad.checked(zd, 1e6, 1.0)
    assert err > pr.GUARD_TOL and abs(a[1] - b[1]) / abs(b[1]) == pytest.approx(err, rel=1e-3)
    assert abs(a[1] - b[1]) == pytest.approx(abs(zm[ld, ld] - good[ld, ld]), rel=1e-3)  # the error itself
    assert abs(a[0] - b[0]) / abs(b[0]) < pr.GUARD_TOL  # Z_in alone stays within the limit
    old = zd[ld, ld] - 1 / (2j * math.pi * 1e6 * fld.model.c_total[0])
    assert abs(a[1] - b[1]) / abs(old) < 1e-5


def _wide_load(ref, x, y):  # a VDD/GND pin pair at each end of a 36 mm part
    pins = [(-18 * MM, 0.0, "VDD", True), (-18 * MM, MM, "GND", True), (18 * MM, 0.0, "VDD", True),
            (18 * MM, MM, "GND", True)]
    return {"ref": ref, "kind": "load", "at": (x * MM, y * MM), "pkg": "BGA", "pins": pins}


def test_guard_on_a_load_over_two_unjoined_sets(fresh):
    """Review Focus 1: a load whose VDD pins sit over both islands of a split GND has columns in two constant-mode sets
    that no run joins, so the constant modes do not lift to the pads as one term (_pad_modes None): checked takes them
    out at the via level and lifts again. What is left is the spreading (measured 0.34 mOhm + j w 142 pH at 1 MHz),
    where the load's first set alone left 697 ohm; the run's guard passes on this path."""
    board = split_gnd_board(parts=[_wide_load("U1", 25, 20), _decap("C1", 8, 10), _decap("C2", 42, 10),
                                   _vrm("U5", 8, 30)])
    fld, curve, r = _guarded(board)
    assert r.model == "2d" and 0 < r.quality.guard_err <= pr.GUARD_TOL
    f, fa, w, ld = 1e6, np.array([1e6]), 2 * math.pi * 1e6, curve.load
    g, _ = constant_part(fld.sys, f, 1.0)
    assert curve._pad_modes(g) is None and len(fld.model.c_total) == 2
    zv = fld.direct(f, 1.0)
    zb = curve._board(zv[None], fa)[0]
    rest = curve.checked(zb, f, 1.0, z_vias=lambda: zv)[1]
    assert abs(rest) < 2e-3 and 50e-12 < rest.imag / w < 500e-12
    assert abs(zb[ld, ld] - 1 / (1j * w * fld.model.c_total[0] * (1 - 0.02j))) > 1e5 * abs(rest)


def test_check_points_hold_every_refined_peak_at_its_own_scales():
    """Spec §5.4 "every refined peak, and the εr corners" (R12.10): F_GUARD within the sweep and f_max at each
    GUARD_EPS scale with the nominal elements, the peaks of the nominal |Z_in| at εr 1 only, and each peak of the
    band's upper edge (pdn.run's _refine_peaks refines both) at the corner that sets the edge there, its ESL, derate
    and εr scales. The exact list is pinned: dropping a peak, or a scale of one, fails here."""
    f = np.array([1e5, 2e5, 5e5, 1e6, 2e6, 5e6, 1e7, 2e7])
    z = np.array([1.0, 2.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0], dtype=complex)  # a nominal peak at 200 kHz
    corners = np.full((len(CORNERS), len(f)), 0.5)
    corners[6, 1] = 4.0  # a corner tops the nominal peak
    corners[3, 5] = 3.0  # a peak of a corner alone at 5 MHz
    points = pr._check_points(f, z, corners, 1e7)
    fixed = [(x, 1.0, 1.0, eps) for eps in pr.GUARD_EPS for x in (1e5, 1e6, 1e7)]
    nominal = [*fixed, (2e5, 1.0, 1.0, 1.0)]
    assert points == [*nominal, (2e5, *CORNERS[6]), (5e6, *CORNERS[3])]
    assert pr._check_points(f, z, np.zeros((0, len(f))), 1e7) == nominal


def test_guard_checks_the_corner_peaks_at_their_scales(fresh):
    """On the small board the band's upper edge has peaks of its own (4: 10.2 MHz at (0.8, 0.8, 1.05), 807, 849 and
    915 MHz): each is a check point at its corner's scales, solved directly at its εr scale, and the guard passes."""
    seen, sweeps = [], []
    guard, sweep = pr._guard, pr._sweep_curve
    fresh.setattr(pr, "_guard", lambda curve, points: seen.append((curve, points)) or guard(curve, points))
    fresh.setattr(pr, "_sweep_curve", lambda *a: sweeps.append(sweep(*a)) or sweeps[-1])
    r = _run()
    (curve, points), = seen
    f, zc, corners = sweeps[0]
    rows = np.vstack([np.abs(zc), corners])
    edge = [i for i in _local_maxima(rows.max(axis=0)) if np.argmax(rows[:, i]) > 0]
    assert len(edge) >= 3
    for i in edge:
        point = (float(f[i]), *CORNERS[int(np.argmax(rows[:, i])) - 1])
        assert point in points and (point[0], point[3]) in curve.fld.direct_z
    assert 0 < r.quality.guard_err <= pr.GUARD_TOL


# ---- C12.4: the guard's remedies, a model that is not passive ------------------------------------------------------

def test_guard_miss_rebuilds_at_tol_over_10(fresh):
    builds = _calls(fresh, "build_modal")
    errs = iter([1.0, 0.0])
    fresh.setattr(pr, "_guard", lambda curve, f_check: next(errs))
    r = _run()
    assert [c[0][2] for c in builds] == [pr.MODAL_TOL, pr.MODAL_TOL, pr.MODAL_TOL / 10, pr.MODAL_TOL / 10]
    assert r.quality.modes > 0 and r.quality.guard_err == 0.0
    assert not any("direct-solve check" in w for w in r.warnings)


def test_guard_miss_twice_sweeps_direct(fresh):
    fresh.setattr(pr, "GUARD_TOL", -1.0)  # every check misses
    builds = _calls(fresh, "build_modal")
    r = _run(f=np.logspace(5, 9, 33))
    assert [c[0][2] for c in builds] == [pr.MODAL_TOL, pr.MODAL_TOL, pr.MODAL_TOL / 10]
    assert r.quality.modes == 0 and r.quality.guard_err == 0.0
    note = next(w for w in r.warnings if "misses its direct-solve check" in w)
    assert note.severity == CAUTION
    plane = next(iter(pr._CACHE.values()))
    assert plane.fine.model is None and plane.coarse.model is None


def test_model_not_passive_sweeps_direct(fresh):
    real = pr.build_modal

    def not_passive(sys, f_top, tol, *, dl):
        m = real(sys, f_top, tol, dl=dl)
        return dataclasses.replace(m, ok=False, notes=[*m.notes, "plane model: test: not passive"])

    fresh.setattr(pr, "build_modal", not_passive)
    direct = _calls(fresh, "z_vias_direct")
    r = _run(f=np.logspace(5, 9, 33))
    assert r.quality.modes == 0 and r.quality.guard_err == 0.0 and r.quality.h2 is None
    assert any("modal model is not passive" in w for w in r.warnings)  # h/2 skipped, h swept directly
    assert len(direct) >= 3 * len(r.f)  # every frequency at the three eps scales


# ---- cache ---------------------------------------------------------------------------------------------------------

def test_cache_is_an_lru_of_four(fresh):
    keys = []
    for k in range(5):
        board = _board()
        board = dataclasses.replace(board, vias=[*board.vias[:-1], dataclasses.replace(
            board.vias[-1], center=(board.vias[-1].center[0], board.vias[-1].center[1] + k * 1e-6))])
        keys.append(_run(board, f=np.logspace(5, 9, 17)).z_board_key)
    assert len(set(keys)) == 5 and list(pr._CACHE) == keys[1:]


def test_cache_key_follows_roles_and_board(fresh):
    a = _run(f=np.logspace(5, 9, 17)).z_board_key
    assert _run(f=np.logspace(5, 9, 17)).z_board_key == a
    assert _run(decaps=[dataclasses.replace(DECAPS[0], refs=("C1",), n=1)], f=np.logspace(5, 9, 17)).z_board_key != a


# ---- the setting and the dispatch ----------------------------------------------------------------------------------

def test_project_plane_model_roundtrip(tmp_path):  # absent -> "2d"; "cavity" saved and read back
    import shutil

    shutil.copy(DEMO_BOARD, tmp_path / "demo.kicad_pcb")
    p = load_project(DEMO_PROJECT)
    assert [r.plane_model for r in p.rails] == ["2d"] and p.plane_model_defaulted == [p.rails[0].net]
    d = project_to_dict(p)
    assert d["rails"][0]["plane_model"] == "2d"
    save_project(tmp_path / "a.toml", d["board"], d["rails"], d["overrides"])
    assert "plane_model" not in (tmp_path / "a.toml").read_text()  # the default is not written
    rails = [dict(d["rails"][0], plane_model="cavity")]
    save_project(tmp_path / "b.toml", d["board"], rails, d["overrides"])
    assert '"plane_model" = "cavity"' in (tmp_path / "b.toml").read_text()
    q = load_project(tmp_path / "b.toml")
    assert q.rails[0].plane_model == "cavity" and q.plane_model_defaulted == []
    assert q.rails[0].settings()["plane_model"] == "cavity"
    with pytest.raises(ProjectError, match="'plane_model' must be \"2d\" or \"cavity\""):
        save_project(tmp_path / "c.toml", d["board"], [dict(d["rails"][0], plane_model="3d")], d["overrides"])


def test_project_open_reports_defaulted_rails():
    import io

    from emsolver.rpc import Server

    s = Server(io.StringIO())
    got = s.m_project_open({"path": str(DEMO_PROJECT)})
    assert got["plane_model_defaulted"] == ["+0V85_CORE"] and got["rails"][0]["plane_model"] == "2d"


def test_shares_follow_the_port_model(fresh):
    """PdnResult.shares: per element, the current through it per 1 A into the load with the elements attached, from
    the run's own port matrix (network.port_currents): a group's parts summed over their ports, the VRM and a bank
    with no part splitting the VRM port's current as their impedances do, Plane C the rest of the 1 A."""
    from emsolver.pdn.elements import z_decap, z_vrm
    from emsolver.pdn.plane.network import port_currents, z_elements

    bank = Decap("bulk 100u", 1, 100e-6, 5e-3, 1e-9, 1.0, "user", True)
    r = _run(decaps=[*DECAPS, bank])
    assert list(r.shares) == ["VRM", DECAPS[0].name, bank.name, "Plane C"]
    assert all(v.shape == r.f.shape for v in r.shares.values())
    assert np.allclose(sum(r.shares.values()), 1.0, rtol=0, atol=1e-12)
    curve = pr.curve_for(r, "U1")
    cur = port_currents(curve.zb(r.f, 1.0), z_elements(r.f, curve.ports, curve.decaps, curve.vrm), curve.load)
    group = -sum(cur[:, k] for k, q in enumerate(curve.ports) if q.ref in ("C1", "C2"))
    assert np.allclose(r.shares[DECAPS[0].name], group, rtol=1e-9, atol=0)
    v = next(k for k, q in enumerate(curve.ports) if q.kind == "vrm")
    assert np.allclose(r.shares["VRM"] + r.shares[bank.name], -cur[:, v], rtol=1e-9, atol=1e-15)
    assert np.allclose(r.shares["VRM"] / r.shares[bank.name], z_decap(bank, r.f) / z_vrm(VRM, r.f), rtol=1e-9)
    cursor = r.markers["M1"][0] if r.markers["M1"] else F_MAX
    i = int(np.flatnonzero(r.f == cursor)[0])
    parts = {e["ref"]: e["share"] for e in r.effectiveness}
    assert abs(r.shares[DECAPS[0].name][i]) <= parts["C1"] + parts["C2"] + 1e-12  # a part's share: |its current|
    assert abs(r.shares["VRM"][0]) > 0.9  # 100 kHz: the VRM carries the load current
    legacy = run_pdn_rail(_board(), _spec(plane_model="cavity"))
    assert legacy.model == "cavity" and legacy.shares == {}


@pytest.mark.parametrize("entry", ["console script", "python -m emsolver", "sidecar entry"])
def test_entry_points_cap_blas_threads_before_numpy_loads(entry):
    """The engine's three ways in (the `emsolver` console script, `python -m emsolver`, the PyInstaller sidecar's
    engine/packaging/entry.py) have set OPENBLAS/OMP/MKL_NUM_THREADS to 1 when numpy is first imported: BLAS reads them
    when it loads (threads.capped() is a no-op without threadpoolctl)."""
    code = """
import importlib.abc, json, os, runpy, sys
VARS = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")
seen = {}
class Watch(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name == "numpy" and not seen:
            seen.update({v: os.environ.get(v) for v in VARS})
        return None
sys.meta_path.insert(0, Watch())
entry, sys.argv = sys.argv[1], ["emsolver", "--version"]
try:
    if entry == "console script":  # what the generated `emsolver` script runs
        from emsolver.cli import main
        sys.exit(main())
    elif entry == "python -m emsolver":
        runpy.run_module("emsolver", run_name="__main__", alter_sys=True)
    else:
        runpy.run_path(ENTRY, run_name="__main__")
except SystemExit:
    pass
print(json.dumps(seen))
""".replace("ENTRY", repr(str(ROOT / "engine" / "packaging" / "entry.py")))
    env = {k: v for k, v in os.environ.items() if not k.endswith("_NUM_THREADS")}
    done = subprocess.run([sys.executable, "-c", code, entry], env=env, capture_output=True, text=True, timeout=120,
                          check=False)  # its stderr goes into the failure message
    assert done.returncode == 0, done.stderr[-2000:]
    seen = json.loads(done.stdout.strip().splitlines()[-1])
    assert seen == {"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}, entry


def test_cli_caps_blas_threads_before_numpy():
    code = "import emsolver.cli, os; print(os.environ['OPENBLAS_NUM_THREADS'], os.environ['OMP_NUM_THREADS'])"
    env = {k: v for k, v in os.environ.items() if not k.endswith("_NUM_THREADS")}
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True).stdout
    assert out.split() == ["1", "1"]
    env["OPENBLAS_NUM_THREADS"] = "3"
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True).stdout
    assert out.split() == ["3", "1"]  # an environment that sets it wins
