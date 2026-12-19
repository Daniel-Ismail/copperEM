"""The Kria K26 devboard (examples/kria-k26) in real KiCad 10.0.9 (the rig, tools/kicad-rig), through the link:
KiCad 10 opens the KiCad 7 board, and the live snapshot the app solves is the same board the engine reads from the
file. Skipped unless EMSOLVER_KICAD_RIG=1."""

from __future__ import annotations

import importlib.util
import io
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from emsolver.classify import classify
from emsolver.dc import run_dc
from emsolver.io.kicad import load_kicad_pcb
from emsolver.link.kipy_port import KipyPort
from emsolver.link.server import LinkServer
from emsolver.pipeline import rail_of
from emsolver.project import load_project
from emsolver.stackup_compare import compare_stackup
from fake_kicad import LinkDriver

pytestmark = pytest.mark.kicad
ROOT = Path(__file__).resolve().parents[2]
KRIA = ROOT / "examples" / "kria-k26"

_spec = importlib.util.spec_from_file_location("kria_unpack_rig", KRIA / "unpack.py")
unpack = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(unpack)


@pytest.fixture(scope="module")
def kria_file():
    return load_kicad_pcb(unpack.ensure_board())


@pytest.fixture(scope="module")
def kria_rig(tmp_path_factory, rig_artifacts):
    """KiCad 10 with the Kria board and its .kicad_pro (net classes) open, from a scratch copy: KiCad may write to it."""
    from conftest import _rig_module

    work = tmp_path_factory.mktemp("rigboard_kria")
    shutil.copyfile(unpack.ensure_board(), work / "kria-k26-devboard.kicad_pcb")
    shutil.copyfile(KRIA / "kria-k26-devboard.kicad_pro", work / "kria-k26-devboard.kicad_pro")
    with _rig_module().KicadRig(work / "kria-k26-devboard.kicad_pcb") as rig:
        yield rig
        rig.dump(rig_artifacts, "kicad-rig-kria")


@pytest.fixture(scope="module")
def link(kria_rig):
    out, err = io.StringIO(), io.StringIO()
    srv = LinkServer(KipyPort(), out, err=err, env={}, selection_interval=0.1, document_interval=0.5,
                     reconnect_interval=0.5, echo_window=1.0)
    srv.start()
    d = LinkDriver(srv, out, timeout=120.0)  # a 52 MB board: the board text takes seconds
    d.call("link.connect", socket=kria_rig.socket)
    yield d
    srv.close()


@pytest.fixture(scope="module")
def snapshot(link, tmp_path_factory):
    snap = link.call("link.snapshot", dir=str(tmp_path_factory.mktemp("kria_snaps")))
    return snap, load_kicad_pcb(Path(snap["path"]))


def test_kicad10_opens_the_kicad7_board(kria_rig):
    from kipy import KiCad

    b = KiCad(socket_path=kria_rig.socket, timeout_ms=30000).get_board()
    assert b.name == "kria-k26-devboard.kicad_pcb"
    assert len(b.get_footprints()) == 660 and len(b.get_vias()) == 1901


def test_live_snapshot_is_the_same_board_as_the_file(snapshot, kria_file):
    snap, live = snapshot
    assert live.sha256 == snap["sha256"]
    assert set(live.nets) == set(kria_file.nets)
    assert [c.name for c in live.stackup.copper] == [c.name for c in kria_file.stackup.copper]
    key = lambda b: (len(b.pads), len(b.tracks), len(b.arcs), len(b.vias), len(b.footprints))
    assert key(live) == key(kria_file)
    assert {(z.net, z.layer) for z in live.zones} == {(z.net, z.layer) for z in kria_file.zones}
    assert all(z.filled for z in live.zones)  # KiCad 10 keeps the KiCad 7 fills: nothing to refill
    assert {p.uuid for p in live.pads} == {p.uuid for p in kria_file.pads}  # Select in KiCad works on file results


def test_dc_on_the_live_snapshot_matches_the_file(snapshot, kria_file):
    """KiCad 10 writes the board text again (another format version): the copper must not move."""
    _, live = snapshot
    for spec in load_project(KRIA / "kria-k26.project.toml").rails:
        budget = spec.voltage * spec.budget_pct / 100
        a = run_dc(kria_file, rail_of(spec), budget_v=budget).solution.max_drop
        b = run_dc(live, rail_of(spec), budget_v=budget).solution.max_drop
        assert b == pytest.approx(a, rel=1e-3), spec.net


def test_net_classes_and_stackup_from_kicad(link, kria_file):
    classes = link.call("link.netclasses")["classes"]
    assert set(classes) - {""} == set(kria_file.nets)  # KiCad also lists the unconnected net ""
    assert {"Default", "Supply"} <= set(classes.values())
    c = classify(kria_file, {}, classes)
    for net in ("SOM_5V0", "PS_3V3", "PS_1V2"):
        assert c[net].cls == "power" and c[net].rule == 7, (net, c[net], classes.get(net))  # net class "Supply"
    layers = link.call("link.stackup")["layers"]
    assert [la["name"] for la in layers if la["type"] == "copper"] == [c.name for c in kria_file.stackup.copper]
    assert compare_stackup(kria_file, layers) == []  # the file's stackup is the one KiCad has


def test_select_a_rails_decaps_in_kicad(link, kria_rig, kria_file):
    from kipy import KiCad

    refs = {"C4", "C42", "C237"}
    uuids = [p.uuid for p in kria_file.pads if p.ref in refs and p.net == "PS_3V3"]
    assert len(uuids) == 3
    assert link.call("link.select", uuids=uuids) == {"selected": 3}
    board = KiCad(socket_path=kria_rig.socket, timeout_ms=30000).get_board()
    assert len(board.get_selection()) == 3
    assert link.call("link.clear_selection") == {"selected": 0}


@pytest.mark.xfail(strict=True, reason="classifier rule 7 trusts the KiCad net class over plane ownership: this board "
                                       "puts GND in net class 'impedance_ctrl', so GND comes out high_speed")
def test_ground_plane_stays_power_whatever_its_net_class(link, kria_file):
    classes = link.call("link.netclasses")["classes"]
    assert classes["GND"] == "impedance_ctrl"
    assert classify(kria_file, {}, classes)["GND"].cls == "power"
