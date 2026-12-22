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
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from emsolver.classify import classify
from emsolver.io.kicad import load_kicad_pcb
from emsolver.notes import UNVALIDATED
from emsolver.pdn.decap_detect import detect_decaps
from emsolver.pipeline import run_pdn_rail, run_rail
from emsolver.project import load_project

ROOT = Path(__file__).resolve().parents[2]
KRIA = ROOT / "examples" / "kria-k26"
PROJECT = KRIA / "kria-k26.project.toml"
REFERENCE = Path(__file__).parent / "data" / "kria_k26_reference.json"
RTOL = 1e-6  # iterative DC solve and logspace sweep: the last digits move between CPUs, BLAS builds and OSes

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
    else:
        assert got == want, f"{path}: {got!r} != {want!r}"


def test_reference_solve_of_every_rail(board, project):
    got = [_summary(spec, *run_rail(board, spec)) for spec in project.rails]
    got = json.loads(json.dumps(got))  # tuples -> lists, numpy floats -> float
    if os.environ.get("EMSOLVER_REGEN_KRIA") == "1":
        REFERENCE.write_text(json.dumps({"_source": "engine/tests/test_kria_k26.py, board sha256 "
                                                    + unpack.BOARD_SHA256, "rails": got}, indent=1) + "\n")
        pytest.skip("reference regenerated: review its diff")
    _close(got, json.loads(REFERENCE.read_text())["rails"])
    for spec, r in zip(project.rails, got):  # the headline physics, readable
        assert r["dc"]["converged"] and r["dc"]["passed"], r["net"]
        assert r["dc"]["i_source_a"] == pytest.approx(sum(c for _, c in spec.sinks), rel=1e-3)  # current is conserved


def test_rails_fed_through_traces_run_on_the_legacy_model(board, project):
    """Each rail's regulator, the 0R link (R161, R162, R156), reaches the planes only through traces, which the plane
    model does not include: no via from its pads enters a cavity of the rail (R161, R162: where the planes do not
    overlap; R156: none within 10 mm). Without it the 2D curve has no VRM at all, so the rail runs on the legacy model
    on its default plane_model "2d", with a note naming the VRM after the plane model's note on its port (CI-fix
    ruling R-CI.6), and its curve is the legacy model's (plane_model "cavity")."""
    for spec in project.rails:
        assert spec.plane_model == "2d", spec.net
        r = run_pdn_rail(board, spec)
        assert r.model == "cavity" and r.quality is None and r.ports == [], spec.net
        why = (f"{spec.source_ref}, the VRM, is not connected to the planes in the plane model (see the notes before; "
               "a regulator fed through traces is not modelled yet): legacy lumped model used")
        at = r.warnings.index(why)
        assert r.warnings[at].severity == UNVALIDATED
        assert any(w.startswith(f"{spec.source_ref} (vrm) is not ") for w in r.warnings[:at]), spec.net
        legacy = run_pdn_rail(board, replace(spec, plane_model="cavity"))
        for name in ("f", "z", "z_lo", "z_hi"):
            assert np.array_equal(getattr(r, name), getattr(legacy, name)), (spec.net, name)
        assert r.markers == legacy.markers and r.z_target == legacy.z_target, spec.net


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


def test_gnd_return_of_a_rail_fed_through_a_0r_link_is_refused_with_the_reason(board, project):
    """Every rail here is fed through a 0R link (R161, R162, R156), which has no GND pad: the GND return solve needs a
    source with one, so it says why instead of guessing. (A separate return source would lift this.)"""
    from emsolver.dc.return_net import return_rail

    for spec in project.rails:
        rail, why = return_rail(board, spec)
        assert rail is None and why == (f"{spec.source_ref} has no pad on net 'GND': the return path cannot be solved")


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
