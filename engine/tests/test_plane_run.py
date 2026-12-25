"""run_pdn_plane (pdn/plane/run.py), the per-rail plane_model setting and the pipeline's dispatch (Task 12).

Most tests run on a small plane pair (30 x 20 mm, d 0.2 mm; grown by the 0.094 mm edge extension, R20.10: N = 651 at
h = 1 mm, 1617 at the 0.625 mm floor) with a 3 x 3 pin load U1, two 0402 decaps and a VRM U5; the demo board's runs
are cached for the module."""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import itertools
import json
import math
import os
import subprocess
import sys
import time
from functools import cache
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from cases import (E2E_DECAPS, fill_around, plane_pair_board, rail_only_board, six_layer_gnd_vdd_gnd, split_gnd_board,
                   trace_fed_vrm_board, zero_ohm_link)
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
    # nor GND copper to a GND plate (its VDD pads reach the VDD plate through 0.9 mm of copper): left out, R4.8
    assert any(w.startswith("U5 (load): its GND copper outside the plates") for w in r.warnings)
    assert all(p["connection"] == "vias" for p in r.ports) and not any(" reaches the " in w for w in r.warnings)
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
    connected: its trace reaches a via only 12 mm away; its GND pads reach no GND plate, so its VDD path island alone
    does not connect it: ruling R4.8), then the note naming the VRM."""
    board = _trace_fed_vrm_board(vias=False)
    r = _run(board)
    legacy = run_pdn(board, "VDD", "GND", "U1", DECAPS, VRM, Z_TARGET, 1.0, 1.0, F_MAX)
    assert r.model == legacy.model == "cavity" and r.quality is None and r.z_board_key is None
    for name in ("f", "z", "z_lo", "z_hi"):
        assert np.array_equal(getattr(r, name), getattr(legacy, name)), name
    assert r.markers == legacy.markers
    why = ("U5, the VRM, is not connected to the planes in the plane model (see the notes before): legacy lumped "
           "model used")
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


# ---- ports fed through copper outside the plates: path islands in the run (copper-path plan Task 6) ----------------

E2E_SPEC_ARGS = ("VDD", 1.0, "R1", [("U1", 1.0)])
E2E_GROUPS = [Decap("10u", 2, 10e-6, 0.005, 0.0, 1.0, "datasheet", True, ("C1", "C2"), esl_body=0.4e-9),
              Decap("100n", 4, 100e-9, 0.02, 0.0, 1.0, "datasheet", True, ("C3", "C4", "C5", "C6"), esl_body=0.3e-9)]
# more F.Cu decaps on the end-to-end board (cases.trace_fed_vrm_board's parts), each fed through 0.3 mm traces: C7's
# VDD pad to a VDD via (In2) and its GND pad to a GND via (In1), so an island on each net; C9's VDD pad to a VDD via
# and its GND pad to nothing
C7 = ("C7", [("1", "VDD", 4.5, 25, 0.6, 0.5), ("2", "GND", 5.5, 25, 0.6, 0.5)],
      [("VDD", (4.5, 25), (4.5, 22), 0.3), ("VDD", (4.5, 22), (17, 22), 0.3), ("GND", (5.5, 25), (5.5, 28), 0.3),
       ("GND", (5.5, 28), (18, 28), 0.3)], [("VDD", 17, 22), ("GND", 18, 28)])
C9 = ("C9", [("1", "VDD", 4.5, 5, 0.6, 0.5), ("2", "GND", 5.5, 5, 0.6, 0.5)],
      [("VDD", (4.5, 5), (4.5, 8), 0.3), ("VDD", (4.5, 8), (17, 8), 0.3)], [("VDD", 17, 8)])


def _e2e_spec(**kw):
    from emsolver.project import RailSpec

    return RailSpec(*E2E_SPEC_ARGS, port_ref="U1", **kw)


def _e2e(board=None, decaps=E2E_GROUPS, f_max=F_MAX, **kw):
    """run_pdn_plane on the end-to-end board of validation/test_path_cases.py (cases.trace_fed_vrm_board: the VRM R1,
    a 0R link, fed through 20 mm of F.Cu trace to a via into the In2 VDD plate)."""
    return pr.run_pdn_plane(board or trace_fed_vrm_board(), _e2e_spec(), decaps, VRM, Z_TARGET, f_max, **kw)


def _islands(board, decap_refs=tuple(E2E_DECAPS)):
    """(cavities, the board's path islands as find_islands gives them to the run's ports)."""
    cavs, _ = pr.find_cavities(board, "VDD", "GND")
    ports, _, _ = pr.find_ports(board, _e2e_spec(), cavs, list(decap_refs))
    return cavs, pr.find_islands(board, _e2e_spec(), cavs, ports)[0]


def _on(islands, name):
    return [(isl, isl.ports.index(name)) for isl in islands if name in isl.ports]


def test_trace_fed_vrm_runs_on_the_plane_model(fresh):
    """Task 5's end-to-end board through run_pdn_plane: R1, the VRM, has no node (its trace meets a via 20 mm away),
    find_islands gives it a VDD island, and the run is the plane model's with R1 a "path" port: its R and L the
    island's (port_r_ohm, port_l_h), its length port_mm, its entries the island's, one INFO note "R1 reaches the
    <upper>/<lower> plate through <mm> mm of copper: <R>, <L>" (in place of find_ports' note that it is not locally
    connected), and the run waits on both validation gates (the path gate's case 9 named in validated)."""
    board = trace_fed_vrm_board()
    r = _e2e(board)
    assert r.model == "2d" and r.quality is not None
    cavs, islands = _islands(board)
    ((isl, k),) = _on(islands, "R1")
    rows = {p["ref"]: p for p in r.ports}
    assert set(rows) == {*E2E_DECAPS, "U1", "R1"}
    row = rows["R1"]
    assert row["kind"] == "vrm" and row["connection"] == "path" and row["n_vias"] == 0
    assert row["path_r_ohm"] == isl.port_r_ohm[k] and row["path_l_h"] == isl.port_l_h[k]
    assert row["path_mm"] == isl.port_mm[k] and row["entries"] == [n.key for n in isl.entries]
    assert row["shared_with"] == []
    assert all(p["connection"] == "vias" and "path_mm" not in p for ref, p in rows.items() if ref != "R1")
    c = cavs[isl.entries[0].cavity]
    note = (f"R1 reaches the {c.upper}/{c.lower} plate through {isl.port_mm[k]:.1f} mm of copper: "
            f"{isl.port_r_ohm[k] * 1e3:.1f} mΩ, {isl.port_l_h[k] * 1e9:.1f} nH")
    assert note == "R1 reaches the In1.Cu/In2.Cu plate through 20.5 mm of copper: 20.0 mΩ, 5.3 nH"
    reach = [w for w in r.warnings if w.startswith("R1 reaches")]
    assert reach == [note] and reach[0].severity == INFO
    assert not any(w.startswith("R1 (vrm) is not locally connected") for w in r.warnings)
    assert not any("λ/10" in w for w in r.warnings)  # 20.5 mm against 145 mm at 100 MHz
    assert not any("the VRM, is not connected" in w for w in r.warnings)
    assert r.validated[0] and "case 9" in r.validated[1]  # both gates


def test_island_ports_in_the_outputs(fresh, tmp_path):
    """Controller addition 7: on the end-to-end board the outputs run with the island port R1 (its entry column a
    port column, not a port): every decap gets an l_eff_h, the findings run, the Touchstone file holds one port per
    kept port, and the plane map's |Z| at the sign-off port is the curve's there."""
    from emsolver.findings import pdn_findings
    from emsolver.pdn.plane.planemap import plane_maps
    from emsolver.pdn.plane.touchstone import read_touchstone, write_touchstone

    board = trace_fed_vrm_board()
    r = _e2e(board)
    assert [e["ref"] for e in r.effectiveness] == list(E2E_DECAPS)
    assert all(e["l_eff_h"] is not None and e["l_eff_h"] > 0 for e in r.effectiveness)
    pdn_findings(_e2e_spec(), r)
    curve = pr.curve_for(r, "U1")
    assert [p.ref for p in curve.ports] == [p["ref"] for p in r.ports]
    f = r.f[:: len(r.f) // 4]
    path = tmp_path / f"e2e.s{len(r.ports)}p"
    write_touchstone(path, f, curve.zb(f, 1.0), r.ports)
    _, z, names = read_touchstone(path)
    assert z.shape[1:] == (len(r.ports), len(r.ports)) and names == [p["name"] for p in r.ports] and "R1" in names
    (m,) = plane_maps(board, _e2e_spec(), E2E_GROUPS, VRM, 2e7, 24)
    zin = abs(curve(np.array([2e7]), 1.0, 1.0, 1.0)[0])
    assert m.z_port_ohm == pytest.approx(zin, rel=1e-9)
    assert "R1" in [name for name, _, _ in m.ports_mm]  # its entry's cavity


def test_on_plate_vrm_note(fresh):
    """Task 2's board: R5's rail pad lies on the F.Cu plate (ports.py rule A): an "on_plate" port, with one INFO note
    "R5 reaches the F.Cu/In1.Cu plate on its pad" and no path fields."""
    r = _run(_link_board(40, 8), _spec(source="R5"))
    assert r.model == "2d"
    row = next(p for p in r.ports if p["ref"] == "R5")
    assert row["connection"] == "on_plate" and "path_mm" not in row
    reach = [w for w in r.warnings if w.startswith("R5 reaches")]
    assert reach == ["R5 reaches the F.Cu/In1.Cu plate on its pad"] and reach[0].severity == INFO
    assert not any(w.startswith(("U1 reaches", "C1 reaches")) for w in r.warnings)  # through vias: no note


def test_long_path_caution(fresh):
    """A path longer than λ/10 at f_max (λ = c0 / (f_max sqrt(εr)), εr of the dielectric under the island's main
    layer: F.Cu's, 4.3) gets a CAUTION naming its length and λ/10: R1's 20.5 mm at 1 GHz (λ/10 = 14.5 mm)."""
    from emsolver.constants import C0

    board = trace_fed_vrm_board()
    r = _e2e(board, f_max=1e9, f=np.logspace(5, 9, 41))
    _, islands = _islands(board)
    ((isl, k),) = _on(islands, "R1")
    tenth = C0 / (1e9 * math.sqrt(4.3)) / 10
    long = [w for w in r.warnings if "λ/10" in w]
    assert len(long) == 1 and long[0].severity == CAUTION and long[0].startswith("R1")
    assert f"{isl.port_mm[k]:.1f} mm" in long[0] and f"{tenth * 1e3:.1f} mm" in long[0]


def _bottom_fed_vrm_board(eps_bottom: float):
    """The end-to-end board with R1's run on B.Cu: a 1 mm F.Cu stub and a via down at x 9, the trace on B.Cu to the
    entry's via up to the VDD plate, which starts at x 15 (the via at x 9 passes beside it). The dielectric under B.Cu
    (toward In2) has eps_bottom, the one under F.Cu keeps 4.3."""
    import shapely
    from emsolver.model import Track, Via
    from emsolver.pdn.plane.validated import _fractured
    from shapely.geometry import box

    board = trace_fed_vrm_board()
    vias = [Via("VDD", v.center, v.diameter, v.drill, ("In2.Cu", "B.Cu")) if v.net == "VDD" and
            v.center == (28.4 * MM, 15 * MM) else v for v in board.vias]
    vias.append(Via("VDD", (9 * MM, 15 * MM), 0.6 * MM, 0.3 * MM, ("F.Cu", "B.Cu")))
    holes = shapely.union_all([shapely.Point(v.center).buffer(0.4 * MM, quad_segs=16) for v in vias if v.net == "VDD"])
    gnd = Zone("GND", "In1.Cu", _fractured(box(0, 0, 40 * MM, 30 * MM).difference(holes)))
    vdd = Zone("VDD", "In2.Cu", _fractured(box(15 * MM, 0, 40 * MM, 30 * MM)))
    tracks = [Track("F.Cu", "VDD", (8 * MM, 15 * MM), (9 * MM, 15 * MM), 0.5 * MM),
              Track("B.Cu", "VDD", (9 * MM, 15 * MM), (28.4 * MM, 15 * MM), 0.5 * MM)]
    st = board.stackup
    dielectrics = [*st.dielectrics[:2], dataclasses.replace(st.dielectrics[2], eps_r=eps_bottom)]
    return dataclasses.replace(board, vias=vias, tracks=tracks, zones=[gnd, vdd],
                               stackup=dataclasses.replace(st, dielectrics=dielectrics))


def test_long_path_caution_takes_the_islands_main_layer(fresh):
    """R1 is mounted on F.Cu (εr 4.3 under it) and its path runs on B.Cu (εr 3.0): λ/10 is that of the dielectric
    under the island's main layer, B.Cu: 17.3 mm at 1 GHz, not F.Cu's 14.5 mm."""
    from emsolver.constants import C0

    board = _bottom_fed_vrm_board(3.0)
    _, islands = _islands(board)
    ((isl, k),) = _on(islands, "R1")
    assert isl.main_layer == "B.Cu"
    tenth = C0 / (1e9 * math.sqrt(3.0)) / 10
    assert isl.port_mm[k] > tenth * 1e3
    r = _e2e(board, f_max=1e9, f=np.logspace(5, 9, 41))
    (long,) = [w for w in r.warnings if "λ/10" in w]
    assert f"({tenth * 1e3:.1f} mm at 1000 MHz, εr 3 under B.Cu)" in long


def test_path_note_numbers_below_one():
    """The INFO note's length, R and L: one decimal, two significant digits below 1 (a short path's mΩ and nH)."""
    from types import SimpleNamespace

    from emsolver.pdn.plane.ports import Port, ViaNode

    board = trace_fed_vrm_board()
    cavs, _ = pr.find_cavities(board, "VDD", "GND")
    isl = dataclasses.replace(
        _toy_island("IVDD.0", "VDD", ["C7"], [ViaNode("V1", "VDD", 0, (0.0, 0.0), 1e-4, 1)], [0.8], [0.447e-3],
                    [0.318e-9]), main_layer="F.Cu")
    port = Port("C7", "decap", "C7", (1e-3, 2e-3), "F.Cu", (), (), ())
    (note,) = pr._reach_notes(board, [port], SimpleNamespace(islands=[isl], cavities=cavs), F_MAX)
    assert note == "C7 reaches the In1.Cu/In2.Cu plate through 0.8 mm of copper: 0.45 mΩ, 0.32 nH"


def test_vrm_with_no_reachable_plate_still_falls_back(fresh):
    """R-CI.6 when the regulator's trace meets no plate (the small board's U5 trace with no via at its end): no
    island, so the legacy model, with find_islands' note on U5's VDD copper before the R-CI.6 note."""
    board = _trace_fed_vrm_board(vias=False)
    board = dataclasses.replace(board, vias=board.vias[:-1])  # no feed via
    r = _run(board)
    assert r.model == "cavity"
    why = ("U5, the VRM, is not connected to the planes in the plane model (see the notes before): legacy lumped "
           "model used")
    at = r.warnings.index(why)
    assert r.warnings[at].severity == UNVALIDATED
    vdd = next(k for k, w in enumerate(r.warnings) if w.startswith("U5 (vrm): its VDD copper outside the plates"))
    assert vdd < at and "meets no VDD plate within 32 mm of its pads: not in the plane model" in r.warnings[vdd]


def test_port_with_an_island_on_one_net_only_is_dropped(fresh):
    """Ruling R4.8: a port needs a node, an on-plate pad or an island on both nets. C9's VDD trace reaches a VDD via,
    its GND pad nothing: it is not kept (find_islands' note names it) and its VDD island goes with it. A VRM so
    (the small board's U5: its trace reaches the VDD plate, its GND pads nothing) takes the R-CI.6 fallback."""
    board = trace_fed_vrm_board(parts=[C9])
    _, islands = _islands(board, (*E2E_DECAPS, "C9"))
    assert [i.ports for i in islands] == [("C9",), ("R1",)]  # C9 has a VDD island
    groups = [*E2E_GROUPS, Decap("1u", 1, 1e-6, 0.01, 0.0, 1.0, "datasheet", True, ("C9",), esl_body=0.3e-9)]
    r = _e2e(board, groups)
    assert r.model == "2d" and "C9" not in [p["ref"] for p in r.ports]
    note = next(w for w in r.warnings if w.startswith("C9 (decap): its GND copper outside the plates"))
    assert note.severity == CAUTION and note.endswith("not in the plane model")
    assert [i.ports for i in pr._CACHE[r.z_board_key].islands] == [("R1",)]

    small = _trace_fed_vrm_board(vias=False)
    cavs, _ = pr.find_cavities(small, "VDD", "GND")
    ports, _, _ = pr.find_ports(small, _spec(), cavs, ["C1", "C2"])
    assert [i.ports for i in pr.find_islands(small, _spec(), cavs, ports)[0]] == [("U5",)]  # its VDD island
    legacy = _run(small)
    assert legacy.model == "cavity"
    assert any(w.startswith("U5 (vrm): its GND copper outside the plates") for w in legacy.warnings)
    assert ("U5, the VRM, is not connected to the planes in the plane model (see the notes before): legacy lumped "
            "model used") in legacy.warnings


def test_port_on_two_islands(fresh):
    """Controller addition 6 (R4.1): C7 reaches the planes through a VDD trace and a GND trace, an island on each net:
    its row sums them (in series), lists both islands' entries, and its INFO note names both nets' lengths."""
    board = trace_fed_vrm_board(parts=[C7])
    cavs, islands = _islands(board, (*E2E_DECAPS, "C7"))
    on = _on(islands, "C7")
    assert [isl.net for isl, _ in on] == ["VDD", "GND"]
    groups = [*E2E_GROUPS, Decap("1u", 1, 1e-6, 0.01, 0.0, 1.0, "datasheet", True, ("C7",), esl_body=0.3e-9)]
    r = _e2e(board, groups)
    assert r.model == "2d"
    row = next(p for p in r.ports if p["ref"] == "C7")
    (va, a), (vb, b) = on
    assert row["connection"] == "path"
    assert row["path_mm"] == pytest.approx(va.port_mm[a] + vb.port_mm[b], rel=1e-12)
    assert row["path_r_ohm"] == pytest.approx(va.port_r_ohm[a] + vb.port_r_ohm[b], rel=1e-12)
    assert row["path_l_h"] == pytest.approx(va.port_l_h[a] + vb.port_l_h[b], rel=1e-12)
    assert row["entries"] == [n.key for n in (*va.entries, *vb.entries)] and row["shared_with"] == []
    c = cavs[va.entries[0].cavity]
    note = (f"C7 reaches the {c.upper}/{c.lower} plate through {va.port_mm[a]:.1f} mm of VDD copper and "
            f"{vb.port_mm[b]:.1f} mm of GND copper: {row['path_r_ohm'] * 1e3:.1f} mΩ, {row['path_l_h'] * 1e9:.1f} nH")
    reach = [w for w in r.warnings if w.startswith("C7 reaches")]
    assert reach == [note] and reach[0].severity == INFO
    assert next(e for e in r.effectiveness if e["ref"] == "C7")["l_eff_h"] is not None


def _toy_island(key, net, ports, entries, mm, r, ll):
    from emsolver.pdn.plane.paths import PathIsland

    t = len(ports) + len(entries) - 1
    return PathIsland(key, net, tuple(ports), tuple(entries), (0.0,) * len(entries), 1e-3 * np.eye(t),
                      1e-9 * np.eye(t), 35e-6, tuple(r), tuple(ll), tuple(mm), ())


def test_path_rows_sum_and_share():
    """_port_rows: a port's path fields over its islands (two nets: summed in series; entries of both), shared_with
    the refs of the other ports of the run on its islands (a port the run does not hold is not listed)."""
    from emsolver.pdn.plane.ports import Port, ViaNode

    def path_port(name):
        return Port(name, "decap", name, (1e-3, 2e-3), "F.Cu", (), (), ())

    v = _toy_island("IVDD.0", "VDD", ["C7", "C8", "C9"], [ViaNode("V1", "VDD", 0, (0.0, 0.0), 1e-4, 1)],
                    [3.0, 4.0, 5.0], [0.01, 0.02, 0.03], [1e-9, 2e-9, 3e-9])
    g = _toy_island("IGND.0", "GND", ["C7"], [ViaNode("V2", "GND", 0, (0.0, 0.0), 1e-4, 1),
                                              ViaNode("EIGND.0.1", "GND", 0, (0.0, 0.0), 1e-4, 1, edge=True)],
                    [6.0], [0.04], [4e-9])
    ports = [path_port("C7"), path_port("C8")]  # C9 is not in the run
    rows = pr._port_rows(ports, [v, g], {})
    assert rows[0]["connection"] == rows[1]["connection"] == "path"
    assert rows[0]["path_mm"] == 9.0 and rows[0]["path_r_ohm"] == pytest.approx(0.05, rel=1e-12)
    assert rows[0]["path_l_h"] == pytest.approx(5e-9, rel=1e-12)
    assert rows[0]["entries"] == ["V1", "V2", "EIGND.0.1"] and rows[0]["shared_with"] == ["C8"]
    assert rows[1]["path_mm"] == 4.0 and rows[1]["entries"] == ["V1"] and rows[1]["shared_with"] == ["C7"]
    assert rows[0]["xy_mm"] == [1.0, 2.0] and rows[0]["n_vias"] == 0


def test_relief_port_is_marked_through_the_run(fresh):
    """Ruling R8.7, the plane run's wiring: _paths classifies its kept mixed ports (paths.find_reliefs), so the
    port of the spokes case (path_mixed_rail_spokes: C1's GND vias, its VDD pad in a thermal relief of the F.Cu VDD
    plate) keeps its vias and island, carries Port.relief and its CAUTION is among the build's notes; _port_rows
    gives its row "relief" (the pads), which report.verdict reads; a port with no relief has no such key."""
    from emsolver.pdn.mounting import load_cases
    from emsolver.pdn.plane import validated
    from emsolver.project import RailSpec

    fresh.setattr(pr, "start", lambda fn: None)  # no path gate beside the build
    case = next(c for c in load_cases()["path_cases"] if c["geometry"]["name"] == "path_mixed_rail_spokes")
    board, spec = validated.path_board(case), RailSpec("VDD", 1.0, "", [])
    cavities, _ = pr.find_cavities(board, "VDD", "GND", fringing=False)
    ports, stitches, port_notes = pr.find_ports(board, spec, cavities, ["C1"])
    kept, islands, _, _, notes = pr._paths(board, spec, cavities, ports, stitches, port_notes)
    (c1,) = kept
    assert c1.connection == "path" and c1.nodes and c1.relief == ("1",)
    assert [n for n in notes if "thermal relief" in n] == [n for n in notes if n.startswith("C1 (decap): its VDD pad")]
    assert len([n for n in notes if "thermal relief" in n]) == 1
    (row,) = pr._port_rows(kept, islands, {})
    assert row["relief"] == ["1"] and row["connection"] == "path"
    (plain,) = pr._port_rows([dataclasses.replace(c1, relief=())], islands, {})
    assert "relief" not in plain


# the spokes case (path_rail_spokes_in_fill: C1's VDD pad in a relief whose four 0.3 mm spokes lie in the F.Cu VDD
# plate's fill, as KiCad stores them) as a rail: load U1 and VRM U5 beside it, each with its VDD pad on solid plate
# copper and its GND pad's two vias into the In1 GND plate
IN_FILL_SPOKES = [["VDD", "F.Cu", -3, y0, -3, y1, 0.3] for y0, y1 in ((0.4, 0.75), (-0.4, -0.75))]
IN_FILL_SPOKES += [["VDD", "F.Cu", x0, 0, x1, 0, 0.3] for x0, x1 in ((-3.4, -3.75), (-2.6, -2.25))]


def _in_fill_rail(relief=True):
    from emsolver.pdn.plane import validated

    parts = [("C1", -3, 0, -1, 0), ("U1", 4, 0, 5.5, 0), ("U5", 4, 3, 5.5, 3)]  # ref, VDD pad xy, GND pad xy
    geo = {"name": "rail_in_fill", "stack": {"t_mm": 0.035, "gaps_mm": [0.2, 0.2, 0.2]},
           "zones": [["VDD", "F.Cu", -10, -5, 10, 5], ["GND", "In1.Cu", -10, -5, 10, 5]], "steer": [],
           "holes": [["F.Cu", gx - 0.62, gy - 0.62, gx + 0.62, gy + 0.62] for _, _, _, gx, gy in parts],
           "tracks": [], "fill_tracks": IN_FILL_SPOKES if relief else [],
           "pads": [p for ref, vx, vy, gx, gy in parts for p in ([ref, "1", "VDD", "F.Cu", vx, vy, 1.0, 1.0],
                                                     [ref, "2", "GND", "F.Cu", gx, gy, 1.0, 1.0])],
           "vias": [["GND", gx, gy + dy, 0.2, 0.4, "F.Cu", "In1.Cu"] for *_, gx, gy in parts for dy in (-0.25, 0.25)]}
    if relief:
        geo["holes"].append(["F.Cu", -3.62, -0.62, -2.38, 0.62])
    return validated.path_board({"geometry": geo})


def test_relief_in_the_fill_holds_the_rail_through_the_run(fresh, demo_dc):
    """Ruling R10.2 end to end: a rail whose decap C1 reaches its F.Cu plate only through a relief stored in the
    plate's fill (C1 a vias port on its near plate, no island) runs on the plane model with C1's row carrying
    "relief" and its CAUTION among the run's warnings, and report.verdict reads NOT SIGNED OFF naming C1, where the
    same rail with C1's joint solid reads PASS (every other hold reason cleared alike: a clean DC check, the models
    confirmed, a validated result, the class confirmed)."""
    from emsolver.pdn.plane.paths import relief_miss
    from emsolver.project import RailSpec
    from emsolver.report import verdict

    spec = RailSpec("VDD", 1.0, "U5", [("U1", 1.0)], port_ref="U1")
    decaps = [Decap("C1 100n 0402", 1, 100e-9, 0.02, 0.5e-9, 0.9, "datasheet", True, ("C1",))]
    dc = dataclasses.replace(demo_dc, passed=True)
    got = {}
    for relief in (True, False):
        r = pr.run_pdn_plane(_in_fill_rail(relief), spec, decaps, VRM, 10.0, F_MAX)
        assert r.model == "2d" and {p["ref"]: p["connection"] for p in r.ports} == {"C1": "vias", "U1": "vias",
                                                                                      "U5": "vias"}
        rows = {p["ref"]: p for p in r.ports}
        assert [ref for ref, p in rows.items() if p.get("relief")] == (["C1"] if relief else [])
        assert (rows["C1"].get("relief") == ["1"]) == relief
        assert any(w.startswith("C1 (decap): its VDD pad 1 reaches the VDD plate on F.Cu only through a thermal "
                                "relief (the plate covers 29 %") for w in r.warnings) == relief
        assert r.markers.get("M1") is None
        got[relief] = verdict([], dc, dataclasses.replace(r, unconfirmed=[]), "validated", class_confirmed=True)
    word, why = got[True]
    assert word == "NOT SIGNED OFF"
    assert why == ("Checks pass, but C1 reaches its plate through a thermal relief, a form the 2D model reads low "
                   f"against FastHenry ({relief_miss()}).")
    assert got[False][0] == "PASS"


# the plate-pad form as a rail: the parts of _in_fill_rail with no relief (C1 and the VRM U5 two-pad parts, each with
# its VDD pad on solid F.Cu VDD plate copper and its GND pad's two vias into the In1 GND plate) and the load U1 with a
# third pad, a GND pad with two vias of its own (`third`): U1 then has no body strip, and its VDD pad lies on the plate
def _plate_pad_rail(third=True):
    from emsolver.pdn.plane import validated

    parts = [("C1", -3, 0, -1, 0), ("U1", 4, 0, 5.5, 0), ("U5", 4, 3, 5.5, 3)]  # ref, VDD pad xy, GND pad xy
    gnd = [(gx, gy) for *_, gx, gy in parts] + ([(5.5, -1.5)] if third else [])
    geo = {"name": "rail_plate_pad", "stack": {"t_mm": 0.035, "gaps_mm": [0.2, 0.2, 0.2]},
           "zones": [["VDD", "F.Cu", -10, -5, 10, 5], ["GND", "In1.Cu", -10, -5, 10, 5]], "steer": [],
           "holes": [["F.Cu", gx - 0.62, gy - 0.62, gx + 0.62, gy + 0.62] for gx, gy in gnd], "tracks": [],
           "pads": [p for ref, vx, vy, gx, gy in parts for p in ([ref, "1", "VDD", "F.Cu", vx, vy, 1.0, 1.0],
                                                     [ref, "2", "GND", "F.Cu", gx, gy, 1.0, 1.0])]
           + ([["U1", "3", "GND", "F.Cu", 5.5, -1.5, 1.0, 1.0]] if third else []),
           "vias": [["GND", gx, gy + dy, 0.2, 0.4, "F.Cu", "In1.Cu"] for gx, gy in gnd for dy in (-0.25, 0.25)]}
    return validated.path_board({"geometry": geo})


PLATE_PAD_SPEC_ARGS = ("VDD", 1.0, "U5", [("U1", 1.0)])
PLATE_PAD_DECAPS = [Decap("C1 100n 0402", 1, 100e-9, 0.02, 0.5e-9, 0.9, "datasheet", True, ("C1",))]


def test_plate_pad_port_is_marked_through_the_run(fresh, demo_dc):
    """The plane run's wiring of the plate-pad form: _paths classifies its kept ports after the relief form
    (paths.find_plate_pads), so U1 (three pads: no body strip; its VDD pad on the plate)
    keeps its vias, carries Port.plate_pads and its CAUTION is among the run's warnings; _port_rows gives its row
    "plate_pads" (a row with none has no such key), and report.verdict reads NOT SIGNED OFF naming U1 where the same
    rail with U1 a two-pad part reads PASS (every other hold reason cleared alike)."""
    from emsolver.pdn.plane.paths import plate_pad_miss
    from emsolver.project import RailSpec
    from emsolver.report import verdict

    spec = RailSpec(*PLATE_PAD_SPEC_ARGS, port_ref="U1")
    board = _plate_pad_rail()
    cavities, _ = pr.find_cavities(board, "VDD", "GND")
    ports, stitches, port_notes = pr.find_ports(board, spec, cavities, ["C1"])
    kept, islands, gate, _, notes = pr._paths(board, spec, cavities, ports, stitches, port_notes)
    assert islands == [] and gate is None  # every port on its own vias: no island, no path gate
    by = {p.ref: p for p in kept}
    assert {ref: p.plate_pads for ref, p in by.items()} == {"C1": (), "U1": ("1",), "U5": ()}
    assert by["U1"] == dataclasses.replace(next(p for p in ports if p.ref == "U1"), plate_pads=("1",))
    assert [n for n in notes if "has no body strip" in n] == [(
        "U1 (load): its VDD pad 1 lies on the VDD plate on F.Cu and the part has no body strip: "
        "the 2D model leaves out the plate copper from such a pad to where the return current enters the planes and "
        "reads that form low against FastHenry, with or without a via in the pad "
        f"({plate_pad_miss()}), so the rail is not signed off on it")]
    rows = {r["ref"]: r for r in pr._port_rows(kept, islands, {})}
    assert rows["U1"]["plate_pads"] == ["1"] and "plate_pads" not in rows["C1"] and "plate_pads" not in rows["U5"]
    dc = dataclasses.replace(demo_dc, passed=True)
    got = {}
    for third in (True, False):
        r = pr.run_pdn_plane(_plate_pad_rail(third), spec, PLATE_PAD_DECAPS, VRM, 10.0, F_MAX)
        rows = {p["ref"]: p for p in r.ports}
        assert r.model == "2d" and set(rows) == {"C1", "U1", "U5"} and r.markers.get("M1") is None
        assert [ref for ref, p in rows.items() if p.get("plate_pads")] == (["U1"] if third else [])
        assert any(w.startswith("U1 (load): its VDD pad 1 lies on the VDD plate on F.Cu and the part has no body")
                   and w.severity == CAUTION for w in r.warnings) == third
        got[third] = verdict([], dc, dataclasses.replace(r, unconfirmed=[]), "validated", class_confirmed=True)
    assert got[True] == ("NOT SIGNED OFF", ("Checks pass, but U1 has a pad on its plate, a "
                                            f"form the 2D model reads low against FastHenry ({plate_pad_miss()})."))
    assert got[False][0] == "PASS"


def test_plate_pad_changes_no_z(fresh):
    """The plate-pad rule is a classifier only (Global Constraints): the flagged rail's Z_board, Z_in and its band
    are bit-identical with find_plate_pads run and with it replaced by one that flags nothing, and so is every port
    row but for U1's "plate_pads" and every warning but for its CAUTION."""
    from emsolver.project import RailSpec

    spec = RailSpec(*PLATE_PAD_SPEC_ARGS, port_ref="U1")
    f = np.array([1e6, 3e7, 1e8])
    flagged = pr.run_pdn_plane(_plate_pad_rail(), spec, PLATE_PAD_DECAPS, VRM, 10.0, F_MAX)
    zb_flagged = pr.curve_for(flagged, "U1").zb_at(f, (1.0,))[1.0]
    pr.clear_cache()
    fresh.setattr(pr, "find_plate_pads", lambda board, spec, cavities, ports: (ports, []))
    plain = pr.run_pdn_plane(_plate_pad_rail(), spec, PLATE_PAD_DECAPS, VRM, 10.0, F_MAX)
    zb_plain = pr.curve_for(plain, "U1").zb_at(f, (1.0,))[1.0]
    assert [(p["ref"], p.get("plate_pads")) for p in flagged.ports] == [("C1", None), ("U1", ["1"]), ("U5", None)]
    assert zb_flagged.shape == (3, 3, 3) and np.array_equal(zb_flagged, zb_plain)
    for k in ("f", "z", "z_lo", "z_hi"):
        assert np.array_equal(getattr(flagged, k), getattr(plain, k)), k
    assert [{k: v for k, v in p.items() if k != "plate_pads"} for p in flagged.ports] == plain.ports
    assert [w for w in flagged.warnings if "has no body strip" not in w] == plain.warnings
    assert len(flagged.warnings) == len(plain.warnings) + 1


# ---- the local correction on the port's tie (design 2026-12-23-plate-field-solve §7; plan Task 6) ------------------
# The gate (local.correct.local_validated) is closed until Task 7 records local_cases.json: these tests open it
# (_local_gate) with a record whose envelope holds the rails' windows and a fake field solve (peec.field_l, a constant
# per kind: its 2D side, l2d, is the real one). The rails: _plate_pad_rail (C1 and U5 two-pad parts on their plate,
# U1 three pads, so multi_pin) and _in_fill_rail (C1 a two-pad part in the relief form).
FIELD_TWO_PAD_H = 168e-12  # a two-pad window's fake L_field: p2's C1 at 0° measures 167.98 pH (Task 5 report)
FIELD_MULTI_PIN_H = 400e-12  # a multi-pin window's: above U1's L_2D(W), the relief and plate-pad side


def _cached(value):
    """A stand-in for local.correct.local_validated (functools.cache'd there, so clear_cache can drop it)."""
    return functools.cache(lambda kind: value)


def _wide_record() -> dict:
    """A readable local_cases.json whose envelope holds every window of these rails (local.correct._malformed)."""
    from emsolver.pdn.plane.local import correct

    return {"schema": 1, "version": "test", "rows": [],
            "envelope": {k: {"layers": [1, 64], "d_m": [0.0, 1.0]} for k in correct.KINDS}}


@pytest.fixture
def local(fresh):
    """The local gate open (_cached (True, "") for both kinds, _wide_record), the window cache empty, peec.field_l
    the fake (FIELD_TWO_PAD_H on a two-pad window, else FIELD_MULTI_PIN_H) recording each call's WindowSpec.port."""
    from emsolver.pdn.plane.local import correct, peec

    correct.clear_cache()
    fresh.setattr(correct, "local_validated", _cached((True, "")))
    fresh.setattr(correct, "load_local_cases", _wide_record)
    calls = []

    def field(wboard, wspec, g=None, *a, **k):
        calls.append(wspec.port)
        return FIELD_TWO_PAD_H if wspec.kind == "two_pad" else FIELD_MULTI_PIN_H

    fresh.setattr(peec, "field_l", field)
    yield SimpleNamespace(mp=fresh, calls=calls)
    correct.clear_cache()


def _closed(fresh, why="x"):
    """The local gate closed with `why` from now on; the plane and window caches empty (a fresh run)."""
    from emsolver.pdn.plane.local import correct

    pr.clear_cache()
    correct.clear_cache()
    fresh.setattr(correct, "local_validated", _cached((False, why)))


def _plate_run(board=None, spec=None, decaps=PLATE_PAD_DECAPS):
    from emsolver.project import RailSpec

    return pr.run_pdn_plane(board or _plate_pad_rail(), spec or RailSpec(*PLATE_PAD_SPEC_ARGS, port_ref="U1"),
                            decaps, VRM, 10.0, F_MAX)


def _snap(r) -> dict:
    """A run's curves and its Z_board at the sign-off load (U1) on three frequencies, taken now (from the plane
    cache, which a later run of the same key replaces)."""
    f = np.array([1e6, 3e7, 1e8])
    return {**{k: getattr(r, k) for k in ("f", "z", "z_lo", "z_hi", "z_complex")},
            "z_board": pr.curve_for(r, "U1").zb_at(f, (1.0,))[1.0]}


def _same(a: dict, b: dict) -> None:
    assert a.keys() == b.keys()
    for k, v in a.items():
        assert np.array_equal(v, b[k]), k


def test_local_h_is_placed_as_body_h(local):
    """Branches.local_h rides on the port's tie as body_h does (spec §7): in every entry of l for a port with nodes
    (C1, a vias port: l is its uncorrected l plus local_h), on the tie for a port with no node (network._lift: the tie
    block body_h + local_h), and Z_board is the uncorrected one with a series inductor at each corrected port: Z_pp
    plus j omega local_h, every other entry as it was (the hand stamp, on one mesh)."""
    from emsolver.pdn.plane import branch as branch_mod
    from emsolver.pdn.plane.network import _lift, port_columns, z_board
    from emsolver.pdn.plane.ports import Port, ViaNode

    board = _plate_pad_rail()
    r = _plate_run(board)
    plane = pr._CACHE[r.z_board_key]
    assert {k: v.local for k, v in plane.local.items()} == {"C1": "corrected", "U1": "corrected", "U5": "corrected"}
    plain = [branch_mod.port_branches(board, p, "VDD", "GND", plane.cavities) for p in plane.ports]
    for p, br, before in zip(plane.ports, plane.branches, plain):
        dl = plane.local[p.name].local_h
        assert br.local_h == dl and br.body_h == before.body_h and br.fallback is False
        assert np.array_equal(br.l, before.l + dl) and not br.l.flags.writeable
    c1 = plane.local["C1"]
    assert c1.local_h == pytest.approx(c1.field_h - c1.l2d_h, rel=1e-12) and c1.field_h == FIELD_TWO_PAD_H
    # a port with no node: its tie block is body_h + local_h
    node = ViaNode("V0", "VDD", 0, (0.0, 0.0), 1e-4, 1)
    tie = Port("C9", "decap", "C9", (1e-3, 0.0), "F.Cu", (), (), (), connection="path")
    isl = _toy_island("IVDD.0", "VDD", ["C9"], [node], [1.0], [0.01], [1e-9])
    bare = branch_mod.Branches("C9", np.zeros((0, 0)), False, False, None, 3e-10)
    got, why = branch_mod.local_branch(bare, tie, -1e-10)
    assert why is None and got.local_h == -1e-10 and got.l.shape == (0, 0) and got.body_h == 3e-10
    lift = _lift([tie], [got], {("V0", 0): 0}, [isl])
    assert lift.lmat[0, 0] == pytest.approx(2e-10, rel=1e-15)
    # Z_board: the hand stamp of a series inductor on each corrected port's tie
    fld = plane.signoff
    f = np.array([1e6, 3e7, 1e8])
    zv = fld.z_vias(f, 1.0)
    cols = port_columns(fld.sys)
    zc, kept, _ = z_board(zv, f, plane.ports, plane.branches, cols, plane.islands)
    zu, kept_u, _ = z_board(zv, f, plane.ports, plain, cols, plane.islands)
    assert kept == kept_u == [0, 1, 2]
    stamp = np.array([plane.local[plane.ports[i].name].local_h for i in kept])
    want = zu + (2j * math.pi * f)[:, None, None] * np.diag(stamp)[None]
    assert np.allclose(zc, want, rtol=0, atol=1e-9 * np.abs(zu).max())


def test_corrected_port_lifts_its_flag(local, demo_dc):
    """A port of the correction set corrected where the gate passes and it lies in the envelope (spec §7, Flags):
    U1 (three pads, multi_pin, its VDD pad on the plate) keeps plate_pads as classification, its row says local
    "corrected" with local_h > 0, its INFO note gives ΔL (exact copy), its plate-pad CAUTION is gone, and neither
    report.verdict nor results.validation_status holds the rail on it."""
    from emsolver.report import verdict
    from emsolver.results import validation_status

    r = _plate_run()
    rows = {p["ref"]: p for p in r.ports}
    u1 = rows["U1"]
    assert u1["plate_pads"] == ["1"] and u1["local"] == "corrected" and u1["local_h"] > 0
    l2d_h = pr._CACHE[r.z_board_key].local["U1"].l2d_h  # L_2D(W) as correct.l2d gave it on U1's window
    assert 0 < l2d_h < FIELD_MULTI_PIN_H and u1["local_h"] == FIELD_MULTI_PIN_H - l2d_h
    note = f"U1 (load): its pad on the plate is corrected by a local field solve: {u1['local_h'] * 1e12:+.1f} pH"
    assert [w for w in r.warnings if w.startswith("U1 (load): its pad on the plate")] == [note]
    assert next(w for w in r.warnings if w == note).severity == INFO
    assert not [w for w in r.warnings if "has no body strip" in w]
    dc = dataclasses.replace(demo_dc, passed=True)
    word, why = verdict([], dc, dataclasses.replace(r, unconfirmed=[]), "validated", class_confirmed=True)
    assert word == "PASS" and "U1" not in why
    assert "has a pad on its plate" not in validation_status({}, {"VDD": r})
    assert all(p["local"] == "corrected" for p in r.ports)


def test_unvalidated_correction_is_never_applied(local, demo_dc):
    """Spec §7: with the gate failing (local_validated (False, "x")) nothing is applied: every curve, Z_board and
    verdict equals the run's with correct_ports passing the branches through unchanged, bit for bit; each port of
    the set says why in its row (and an INFO note), and U1's plate-pad CAUTION and its NOT SIGNED OFF stand. No
    window is solved. Ruling R8.1: the why is in plain words, the kind's ("two-pad" for C1 and U5, "multi-pin" for
    U1); the gate's own reason ("x") is in no row and no warning (the report's plane model section gives it)."""
    from emsolver.pdn.plane.local import correct
    from emsolver.report import verdict

    dc = dataclasses.replace(demo_dc, passed=True)
    _closed(local.mp)
    built = []
    real = correct.window_board
    local.mp.setattr(correct, "window_board", lambda *a, **k: built.append(a[3].name) or real(*a, **k))
    shut = _plate_run()
    snap = _snap(shut)
    assert local.calls == [] and built == []  # a closed gate costs no window (the 30 s perf gate)
    rows = {p["ref"]: p for p in shut.ports}
    closed = "the local correction has not passed its FastHenry validation for {} parts"
    words = {"C1": "two-pad", "U1": "multi-pin", "U5": "two-pad"}
    assert {ref: (p["local"], p["local_h"]) for ref, p in rows.items()} == {
        ref: (f"not corrected: {closed.format(w)}", 0.0) for ref, w in words.items()}
    notes = [w for w in shut.warnings if "local field solve" in w]
    assert sorted(notes) == [f"{ref} ({rows[ref]['kind']}): its pad on the plate is not corrected by a local field "
                             f"solve: {closed.format(w)}" for ref, w in sorted(words.items())]
    assert all(w.severity == INFO for w in notes)
    assert not [w for w in shut.warnings if "(x)" in w or "local gate" in w]
    assert [w for w in shut.warnings if "has no body strip" in w and w.severity == CAUTION]
    pr.clear_cache()
    local.mp.setattr(pr, "correct_ports", lambda board, spec, cavities, ports, islands, branches, h: (
        list(branches), {}, []))
    plain = _plate_run()
    _same(snap, _snap(plain))
    got = [verdict([], dc, dataclasses.replace(x, unconfirmed=[]), "validated", class_confirmed=True)
           for x in (shut, plain)]
    assert got[0] == got[1] and got[0][0] == "NOT SIGNED OFF" and "U1 has a pad on its plate" in got[0][1]


def test_two_pad_decap_reads_lower_when_corrected(local):
    """A two-pad decap on its plate (C1 of _plate_pad_rail, not flagged) gets ΔL < 0 where its body strip overstates
    the loop (spec §2, §10), and its loop to the load (the effectiveness table's l_eff_h) reads lower than
    uncorrected, by about that ΔL. C1 alone is corrected here (the other windows' solves fail): the loop to U1 holds
    U1's tie too, which a correction of U1 would move."""
    from emsolver.pdn.plane.local import peec

    def field(wboard, wspec, g=None, *a, **k):
        if wspec.port != "C1":
            raise ValueError("not this one")
        return FIELD_TWO_PAD_H

    local.mp.setattr(peec, "field_l", field)
    r = _plate_run()
    assert {p["ref"]: p["local"] == "corrected" for p in r.ports} == {"C1": True, "U1": False, "U5": False}
    c1 = next(p for p in r.ports if p["ref"] == "C1")
    assert c1["local"] == "corrected" and c1["local_h"] < 0 and "plate_pads" not in c1 and "relief" not in c1
    _closed(local.mp)
    plain = _plate_run()
    before = next(e for e in plain.effectiveness if e["ref"] == "C1")["l_eff_h"]
    after = next(e for e in r.effectiveness if e["ref"] == "C1")["l_eff_h"]
    assert after < before
    assert after - before == pytest.approx(c1["local_h"], rel=0.05)


def test_local_two_pad_off_reads_as_today(local):
    """[pdn] local_two_pad = false (RailSpec.local_two_pad False, §10): the two-pad parts are out of the set, so a rail
    of two-pad decaps on their plate (_plate_pad_rail(third=False): C1, U1 and U5) reads exactly as the gate-off run,
    with no `local` in any row and no window solved; a two-pad part in the relief form (_in_fill_rail's C1) stays in
    the set, not corrected, and keeps its relief flag and CAUTION. The switch is part of the plane cache's key."""
    from emsolver.pdn.plane.local import correct
    from emsolver.project import RailSpec

    off = RailSpec(*PLATE_PAD_SPEC_ARGS, port_ref="U1", local_two_pad=False)
    on = RailSpec(*PLATE_PAD_SPEC_ARGS, port_ref="U1")
    assert pr._key(_plate_pad_rail(False), off, ["C1"], 1e9) != pr._key(_plate_pad_rail(False), on, ["C1"], 1e9)
    assert pr._key(_plate_pad_rail(False), on, ["C1"], 1e9) == pr._key(
        _plate_pad_rail(False), dataclasses.replace(on, local_two_pad=True), ["C1"], 1e9)
    corrected = _plate_run(_plate_pad_rail(False), on)
    assert [p.get("local") for p in corrected.ports] == ["corrected"] * 3
    pr.clear_cache()
    del local.calls[:]
    switched = _plate_run(_plate_pad_rail(False), off)
    snap = _snap(switched)
    assert local.calls == [] and all("local" not in p and "local_h" not in p for p in switched.ports)
    assert not [w for w in switched.warnings if "local field solve" in w]
    _closed(local.mp)
    _same(snap, _snap(_plate_run(_plate_pad_rail(False), off)))
    local.mp.setattr(correct, "local_validated", _cached((True, "")))
    pr.clear_cache()
    relief = _plate_run(_in_fill_rail(), off)
    rows = {p["ref"]: p for p in relief.ports}
    why = "the decap correction is off ([pdn] local_two_pad = false)"
    assert rows["C1"]["relief"] == ["1"] and rows["C1"]["local"] == f"not corrected: {why}"
    assert rows["C1"]["local_h"] == 0.0 and "local" not in rows["U1"] and "local" not in rows["U5"]
    assert any(w.startswith("C1 (decap): its VDD pad 1 reaches the VDD plate on F.Cu only through a thermal relief")
               and w.severity == CAUTION for w in relief.warnings)
    assert f"C1 (decap): its pad on the plate is not corrected by a local field solve: {why}" in relief.warnings


def test_non_passive_correction_is_refused(local):
    """Review Focus 2: a ΔL so negative that the branch would go non-passive (here -10 x the largest entry of the
    port's l, on every port of the set) is refused (branch.local_branch): each row says so, and Z reads exactly as the
    gate-off run."""
    from emsolver.pdn.plane.branch import port_branches
    from emsolver.pdn.plane.local import correct
    from emsolver.project import RailSpec

    board = _plate_pad_rail()
    cavities, _ = pr.find_cavities(board, "VDD", "GND")
    ports, _, _ = pr.find_ports(board, RailSpec(*PLATE_PAD_SPEC_ARGS, port_ref="U1"), cavities, ["C1"])
    big = {p.name: float(np.max(np.abs(port_branches(board, p, "VDD", "GND", cavities).l))) for p in ports}
    local.mp.setattr(correct, "solve_window", lambda board, spec, cavities, port, **k: (
        -10 * big[port.name], 0.0, None, None))
    r = _plate_run(board)
    snap = _snap(r)
    assert {p["ref"]: p["local"] for p in r.ports} == {
        ref: "not corrected: the correction would make its branch non-passive" for ref in ("C1", "U1", "U5")}
    assert all(p["local_h"] == 0.0 for p in r.ports)
    _closed(local.mp)
    _same(snap, _snap(_plate_run(board)))


def test_failed_local_solve_reads_as_today(local):
    """Review Focus 3: a local solve that fails, of whatever exception, or does not converge leaves the port as today
    with the reason (exact copy), and the run completes: nothing raises out of run_pdn_plane. peec.field_l raising
    NotConverged for C1 and ValueError("x") for U1; then solve_window raising MemoryError and KeyError, and
    window_board R1.2's one-net refusal. Z reads exactly as the gate-off run."""
    from emsolver.pdn.plane.local import correct, peec

    def field(wboard, wspec, g=None, *a, **k):
        raise {"C1": peec.NotConverged("no"), "U1": ValueError("x")}.get(wspec.port, ValueError("y"))

    local.mp.setattr(peec, "field_l", field)
    r = _plate_run()
    snap = _snap(r)
    assert {p["ref"]: p["local"] for p in r.ports} == {
        "C1": "not corrected: the local solve did not converge", "U1": "not corrected: the local solve failed: x",
        "U5": "not corrected: the local solve failed: y"}
    _closed(local.mp)
    plain = _snap(_plate_run())
    _same(snap, plain)
    pr.clear_cache()
    local.mp.setattr(correct, "local_validated", _cached((True, "")))

    def solve(board, spec, cavities, port, **k):
        raise {"C1": MemoryError(), "U1": KeyError("k")}[port.name]

    real = correct.window_board

    def window(board, spec, cavities, port, body, **k):
        if port.name == "U5":
            raise ValueError("U5: the window holds no GND pad")
        return real(board, spec, cavities, port, body, **k)

    local.mp.setattr(correct, "solve_window", solve)
    local.mp.setattr(correct, "window_board", window)
    r = _plate_run()
    assert {p["ref"]: p["local"] for p in r.ports} == {
        "C1": "not corrected: the local solve failed: MemoryError",
        "U1": "not corrected: the local solve failed: 'k'",
        "U5": "not corrected: the local solve failed: U5: the window holds no GND pad"}
    _same(_snap(r), plain)


def test_element_only_rerun_solves_no_window(local):
    """Spec §7, Cache: an element-only rerun (a decap's C changed) reuses the plane cache entry and its corrections:
    no window is solved again, and the rows carry the same correction."""
    first = _plate_run()
    n = len(local.calls)
    assert sorted(local.calls) == ["C1", "U1", "U5"]
    again = _plate_run(decaps=[dataclasses.replace(PLATE_PAD_DECAPS[0], c=47e-9)])
    assert len(local.calls) == n
    assert [(p["local"], p["local_h"]) for p in again.ports] == [(p["local"], p["local_h"]) for p in first.ports]


def test_ports_are_corrected_on_the_pool(local):
    """Spec §7: the ports of the set are corrected side by side on the plane run's worker pool: a threads.pmap call
    over the set (its order) for the refusals, then one over the ports left to solve, each port's window solved in
    it."""
    from emsolver.pdn.plane import threads

    seen = []
    real = threads.pmap

    def spy(fn, items):
        seen.append(list(items))
        return real(fn, items)

    local.mp.setattr(threads, "pmap", spy)
    _plate_run()
    assert [[x[1] for x in items] for items in seen] == [["C1", "U1", "U5"]] * 2


def test_one_solvable_port_takes_every_fft_worker(local):
    """The FFT workers are shared only over the ports that are solved: with U1 and U5 out of the envelope, C1 is the
    one window of the set that is solved, and its field solve gets every worker; with all three solved, each gets its
    share."""
    from emsolver.pdn.plane import threads
    from emsolver.pdn.plane.local import correct, peec

    local.mp.setattr(threads, "WORKERS", 4)
    local.mp.setattr(peec, "FFT_WORKERS", None)
    seen = {}

    def field(wboard, wspec, g=None, *a, **k):
        seen[wspec.port] = peec.FFT_WORKERS
        return FIELD_TWO_PAD_H if wspec.kind == "two_pad" else FIELD_MULTI_PIN_H

    local.mp.setattr(peec, "field_l", field)
    _plate_run()
    assert seen == {"C1": 1, "U1": 1, "U5": 1}
    seen.clear()
    pr.clear_cache()
    correct.clear_cache()
    local.mp.setattr(correct, "envelope", lambda wb, ws, g, kind: None if ws.port == "C1" else "out")
    r = _plate_run()
    assert seen == {"C1": 4} and peec.FFT_WORKERS is None
    assert [p["local"] == "corrected" for p in sorted(r.ports, key=lambda p: p["ref"])] == [True, False, False]


def test_local_branch_refusals():
    """branch.local_branch refuses a port with no branch network, one on the flat fallback L (not the geometry ΔL
    corrects) and, for a port with no node, a ΔL below -body_h; each gives back the Branches it was given."""
    from emsolver.pdn.plane import branch as branch_mod
    from emsolver.pdn.plane.ports import Port

    port = Port("C9", "decap", "C9", (0.0, 0.0), "F.Cu", (), (), (), connection="path")
    assert branch_mod.local_branch(None, port, 1e-10) == (None, "the port has no branch network")
    flat = branch_mod._fallback(port, "x")
    got, why = branch_mod.local_branch(flat, port, 1e-10)
    assert got is flat and why == "its branch fell back to the flat mounting L"
    bare = branch_mod.Branches("C9", np.zeros((0, 0)), False, False, None, 3e-10)
    got, why = branch_mod.local_branch(bare, port, -4e-10)
    assert got is bare and why == "the correction would make its branch non-passive"
    assert branch_mod.local_branch(bare, port, -3e-10)[1] is None


def test_corrected_relief_port_drops_its_caution(local, demo_dc):
    """Spec §7, Flags, the relief form: C1 of _in_fill_rail (its VDD pad through a thermal relief), corrected, keeps
    relief as classification, loses its relief CAUTION and no longer holds the rail."""
    from emsolver.report import verdict

    r = _plate_run(_in_fill_rail())
    c1 = next(p for p in r.ports if p["ref"] == "C1")
    assert c1["relief"] == ["1"] and c1["local"] == "corrected"
    assert not [w for w in r.warnings if w.startswith("C1 (decap)") and "through a thermal relief" in w
                and w.severity == CAUTION]
    dc = dataclasses.replace(demo_dc, passed=True)
    _, why = verdict([], dc, dataclasses.replace(r, unconfirmed=[]), "validated", class_confirmed=True)
    assert "through a thermal relief" not in why


def test_local_solve_runs_inside_the_runs_blas_cap(local):
    """Task 5's measurement: the local solve is about 9 times slower with BLAS uncapped beside other work. It runs
    inside run_pdn_plane's capped() block (threads.capped: threadpoolctl's limit where importable; the engine's entry
    points cap the BLAS threads before numpy loads, test_entry_points_cap_blas_threads_before_numpy_loads), from the
    pool's threads as well: every field solve and every 2D side of a window sees the block open."""
    from emsolver.pdn.plane.local import correct

    inside = []
    seen = []

    @contextlib.contextmanager
    def capped():
        inside.append(1)
        try:
            yield
        finally:
            inside.pop()

    def field(wboard, wspec, g=None, *a, **k):
        seen.append(("field", bool(inside)))
        return FIELD_TWO_PAD_H

    real = correct.l2d
    local.mp.setattr(pr, "capped", capped)
    local.mp.setattr(correct.peec, "field_l", field)
    local.mp.setattr(correct, "l2d", lambda *a: seen.append(("l2d", bool(inside))) or real(*a))
    _plate_run()
    assert sorted(seen) == [("field", True)] * 3 + [("l2d", True)] * 3


def test_side_by_side_solves_share_the_fft_workers(local):
    """peec's Threads: field_l never calls pmap, and a caller that runs it inside pmap sets FFT_WORKERS there. The
    ports of the set solved side by side (three on four workers) each take one FFT worker, and FFT_WORKERS is back to
    its default (None: threads.workers()) after the run; one port alone keeps them all."""
    from emsolver.pdn.plane import threads
    from emsolver.pdn.plane.local import correct, peec
    from emsolver.project import RailSpec

    seen = []

    def field(wboard, wspec, g=None, *a, **k):
        seen.append(peec.FFT_WORKERS)
        return FIELD_TWO_PAD_H

    local.mp.setattr(threads, "WORKERS", 4)
    local.mp.setattr(peec, "field_l", field)
    assert peec.FFT_WORKERS is None
    _plate_run()
    assert seen == [1, 1, 1] and peec.FFT_WORKERS is None
    pr.clear_cache()
    correct.clear_cache()
    del seen[:]
    _plate_run(_plate_pad_rail(), dataclasses.replace(RailSpec(*PLATE_PAD_SPEC_ARGS, port_ref="U1"),
                                                      local_two_pad=False))
    assert seen == [4] and peec.FFT_WORKERS is None  # U1 alone: the two-pad parts are out of the set


def test_mixed_port_whose_branch_falls_back_reads_as_a_vias_port(fresh):
    """A mixed port whose branch fails the checks of every computed branch (branch._own_side through _checked; here
    an l that is singular) takes the documented fallback, never an exception: the flat MOUNTING_L branch at its nodes
    with its CAUTION among the build's notes, as a mixed port whose island search failed. The build gives it
    connection "vias" again, so its row has no path fields and no note says it reaches the plate through copper;
    Z_board leaves its island's tie open, with a CAUTION naming the port and the island. Its relief flag stays (the
    rail is not signed off on it either way)."""
    from emsolver.pdn.mounting import load_cases
    from emsolver.pdn.plane import branch, validated
    from emsolver.pdn.plane.network import port_columns
    from emsolver.project import RailSpec

    fresh.setattr(pr, "start", lambda fn: None)  # no path gate beside the build
    fresh.setattr(branch, "_block", lambda *_a, **_k: np.array([[1.0, 2.0], [2.0, 4.0]]) * 1e-10)
    case = next(c for c in load_cases()["path_cases"] if c["geometry"]["name"] == "path_mixed_rail_spokes")
    board, spec = validated.path_board(case), RailSpec("VDD", 1.0, "", [])
    plane = pr._build(board, spec, ["C1"], 1e8, "mixed-fallback", lambda _: None)
    (c1,), (br,) = plane.ports, plane.branches
    assert c1.nodes and c1.connection == "vias" and c1.relief == ("1",)
    assert br.fallback and br.note in plane.notes and "singular" in br.note
    assert [isl.ports for isl in plane.islands] == [("C1",)]
    kept, notes = pr._kept(plane.fine, plane)
    assert kept == [0]
    assert [n for n in notes if "left open" in n] == [
        (f"C1 (decap): its branch to the planes fell back to the flat default: its path island "
         f"{plane.islands[0].key} is left open (not in series with it)")]
    (row,) = pr._port_rows(plane.ports, plane.islands, port_columns(plane.fine.sys))
    assert row["connection"] == "vias" and "path_mm" not in row and "entries" not in row and row["relief"] == ["1"]
    assert not [n for n in pr._reach_notes(board, plane.ports, plane, 1e8) if n.startswith("C1 reaches")]


def test_mixed_port_whose_one_via_is_at_its_pad_centre_is_a_zero_branch(fresh):
    """The spokes case with a third pad on C1 (no two-pad part) and one GND via at its GND pad's centre: its leg has no
    escape, no pad run and no body strip, so its branch is l = [[0]], the island carrying the inductance, as a pad on a
    plate's zero branch: no fallback, the island in series with it."""
    from emsolver.pdn.mounting import load_cases
    from emsolver.pdn.plane import validated
    from emsolver.pdn.plane.network import port_columns
    from emsolver.project import RailSpec

    fresh.setattr(pr, "start", lambda fn: None)  # no path gate beside the build
    geo = next(c for c in load_cases()["path_cases"]
               if c["geometry"]["name"] == "path_mixed_rail_spokes")["geometry"]
    geo = {**geo, "pads": [*geo["pads"], ["C1", "3", "SW", "F.Cu", -1, 3, 0.4, 0.4]],
           "vias": [["GND", -1, 0, 0.2, 0.4, "F.Cu", "In1.Cu"]]}
    board, spec = validated.path_board({"geometry": geo}), RailSpec("VDD", 1.0, "", [])
    plane = pr._build(board, spec, ["C1"], 1e8, "mixed-zero-leg", lambda _: None)
    (c1,), (br,) = plane.ports, plane.branches
    assert len(c1.nodes) == 1 and c1.connection == "path"
    assert not br.fallback and not br.tied and br.note is None
    np.testing.assert_array_equal(br.l, [[0.0]])
    kept, notes = pr._kept(plane.fine, plane)
    assert kept == [0] and not [n for n in notes if "left open" in n]
    (row,) = pr._port_rows(plane.ports, plane.islands, port_columns(plane.fine.sys))
    assert row["connection"] == "path" and row["entries"]


def test_element_only_rerun_reuses_islands(fresh):
    """R12.7 with islands: a second run with other decap values builds no island and no bridge again (one call each
    of find_islands and find_bridges), on the same cache entry."""
    islands, bridges = _calls(fresh, "find_islands"), _calls(fresh, "find_bridges")
    a = _e2e()
    b = _e2e(decaps=[dataclasses.replace(E2E_GROUPS[0], c=22e-6), E2E_GROUPS[1]])
    assert len(islands) == len(bridges) == 1 and a.z_board_key == b.z_board_key
    assert not np.allclose(a.z, np.interp(a.f, b.f, b.z), rtol=1e-3)


def test_cache_key_follows_the_path_model_version(fresh):
    """Controller addition 8: the cache key holds paths.PATH_MODEL_VERSION (islands and bridges alike)."""
    from emsolver.pdn.plane import paths

    board, spec = _board(), _spec()
    a = pr._key(board, spec, ["C1", "C2"], 1e9)
    fresh.setattr(paths, "PATH_MODEL_VERSION", paths.PATH_MODEL_VERSION + " (changed)")
    assert pr._key(board, spec, ["C1", "C2"], 1e9) != a


def test_run_with_islands_waits_on_the_path_gate(fresh):
    """R5.4: a run with path islands starts paths_validated beside the build and its validated flag is both gates':
    a failing path gate reports the plane model as not validated, as a failing case 1-8 does."""
    fresh.setattr(pr, "paths_validated", lambda: (False, "case 9: off by 20 %"))
    r = _e2e()
    assert r.model == "2d" and r.validated == (False, "case 9: off by 20 %")
    assert any(w == "plane model not validated: case 9: off by 20 %" and w.severity == UNVALIDATED for w in r.warnings)


def test_run_without_islands_skips_the_path_gate(fresh):
    """R5.4: a run with no island and no bridge never calls paths_validated: the small board (every port has vias),
    and the demo board, whose load U5 gets a VDD island that R4.8 drops (its GND pads reach no GND plate)."""
    calls = []
    fresh.setattr(pr, "paths_validated", lambda: calls.append(1) or (False, "case 9: never asked"))
    r = _run()
    assert r.model == "2d" and r.validated[0] and not calls
    p = load_project(DEMO_PROJECT)
    demo = run_pdn_rail(load_kicad_pcb(p.board_path), p.rails[0])
    assert demo.model == "2d" and demo.validated[0] and not calls
    assert not pr._CACHE[demo.z_board_key].islands


def test_proximity_notes_leave_out_edge_entries():
    """R4.7: _proximity_notes leaves out every pair with a plate-edge entry (ViaNode.edge: a contact strip, not a
    barrel); the same pair of vias is noted."""
    from emsolver.pdn.plane.cavities import Cavity
    from emsolver.pdn.plane.mesh import build_system
    from emsolver.pdn.plane.ports import Port, ViaNode
    from shapely.geometry import MultiPolygon, box

    sq = box(0, 0, 10 * MM, 10 * MM)
    cav = Cavity(0, "In1.Cu", "In2.Cu", "In2.Cu", "In1.Cu", 0.2e-3, 4.3, 0.02, 35e-6, 35e-6, MultiPolygon([sq]),
                 float(sq.area), ())
    via = ViaNode("V0", "VDD", 0, (5 * MM, 5 * MM), 0.125 * MM, 1)
    c1 = Port("C1", "decap", "C1", via.xy, "F.Cu", (via,), (1e-12,), ())
    r2 = Port("R2", "vrm", "R2", (5.3 * MM, 5 * MM), "F.Cu", (), (), ())

    def notes(edge):
        entry = ViaNode("EIVDD.0.0", "VDD", 0, (5.3 * MM, 5 * MM), 0.25 * MM, 1, edge=edge)
        isl = _toy_island("IVDD.0", "VDD", ["R2"], [entry], [1.0], [0.01], [1e-9])
        return pr._proximity_notes(build_system([cav], [c1, r2], [], 1 * MM, islands=[isl]))

    assert len(notes(False)) == 1 and "V0-EIVDD.0.0" in notes(False)[0]
    assert notes(True) == []


def test_proximity_notes_name_only_pairs_that_get_the_term():
    """M9.5, M2.1: the UNVALIDATED proximity note names only pairs that get the proximity term (nearfield.py: two
    barrels in one part of the cavity, neither a contact node, both spreads on their vias). Two vias 0.4 mm apart (r
    0.15 mm, under 4 x their radii) are named where their cells hold copper; inside a hole of the plate (each attached
    at the nearest copper: no pair term) they are not, nor is a via inside a pad node's pad (a contact: no proximity
    term), nor a pair in two parts of the cavity."""
    from emsolver.pdn.plane.cavities import Cavity
    from emsolver.pdn.plane.mesh import build_system
    from emsolver.pdn.plane.ports import Port, ViaNode
    from shapely.geometry import MultiPolygon, box

    def cav(poly):
        return Cavity(0, "In1.Cu", "In2.Cu", "In2.Cu", "In1.Cu", 0.1e-3, 4.3, 0.02, 35e-6, 35e-6, MultiPolygon(poly),
                      float(sum(g.area for g in poly)), ())

    def notes(shape, nodes):
        ports = [Port(v.key, "decap", v.key, v.xy, "F.Cu", (v,), (1e-12,), ()) for v in nodes]
        return pr._proximity_notes(build_system([cav(shape)], ports, [], 1 * MM))

    def via(key, x, y, r=0.15):
        return ViaNode(key, "VDD", 0, (x * MM, y * MM), r * MM, 1)

    square = [box(0, 0, 20 * MM, 20 * MM)]
    holed = [box(0, 0, 20 * MM, 20 * MM).difference(box(8.5 * MM, 4 * MM, 13 * MM, 16 * MM))]
    halves = [box(0, 0, 9.5 * MM, 20 * MM), box(9.7 * MM, 0, 20 * MM, 20 * MM)]
    placed = notes(square, [via("V0", 5.3, 10.2), via("V1", 5.3, 10.6)])
    assert len(placed) == 1 and "(V0-V1)" in placed[0] and placed[0].severity == UNVALIDATED
    assert notes(holed, [via("V0", 9.3, 10.2), via("V1", 9.3, 10.6)]) == [], "holed"
    pad = dataclasses.replace(via("PR1.2", 10.5, 10.5, r=0.894), pad=True)
    assert notes(square, [pad, via("V3", 10.8, 10.5)]) == []
    assert notes(halves, [via("V0", 9.3, 10.2), via("V1", 9.8, 10.2)]) == []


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


def _stitched_hole_board():
    """GND In1, VDD In2, GND In3 (30 x 20 mm, d 0.2 mm; U1 at (10, 10) mm, C1, C2 and U5 as the small board) with a
    4 x 4 mm hole in the VDD plane at (19..23, 8..12) mm and two GND stitches V17, V18 0.7 mm apart inside it, 0.3 mm
    from its edge: on the 0.625 mm convergence mesh both stitches are attached to one copper cell beside the hole in
    each cavity (the near-field pair term then once read them 0.7 mm apart while the lattice holds them in one cell)."""
    parts = [_load("U1", 10, 10), _decap("C1", 14, 10), _decap("C2", 8, 15), _vrm("U5", 26, 5)]
    board = six_layer_gnd_vdd_gnd(a=30 * MM, b=20 * MM, stitch=[(19.3 * MM, 10 * MM), (19.795 * MM, 10.495 * MM)],
                                  parts=parts)
    hole = fill_around(19 * MM, 8 * MM, 23 * MM, 12 * MM, 30 * MM, 20 * MM)
    return dataclasses.replace(board, zones=[dataclasses.replace(z, filled=hole) if z.net == "VDD" else z
                                             for z in board.zones])


def test_stitches_attached_to_one_cell_keep_the_convergence_mesh(fresh):
    """Task 9. Two stitch runs moved onto one copper cell of the 0.625 mm mesh have no pair near-field term, so the
    stitch runs' inductance stays positive definite and the pair (1 mm, 0.625 mm) is compared (it once skipped the
    0.625 mm mesh as "not positive definite"), on the modal sweep."""
    r = _run(_stitched_hole_board())
    q = r.quality
    assert r.model == "2d" and (q.h, q.h2) == pytest.approx((1e-3, 0.625e-3))
    assert q.delta is not None and q.peak_shift is not None and q.modes > 0
    assert sum("attached at the nearest copper" in w for w in r.warnings) == 4
    assert not any("not positive definite" in w or "direct solves" in w for w in r.warnings)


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
