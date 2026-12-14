"""The link against real KiCad 10.0.9 (the rig, tools/kicad-rig): connect, versions, selection both ways, zoom,
and KiCad crashing and coming back. Skipped unless EMSOLVER_KICAD_RIG=1."""

from __future__ import annotations

import io
import subprocess
import time
import uuid
from pathlib import Path

import pytest
from emsolver.io.kicad import load_kicad_pcb
from emsolver.link.kipy_port import KipyPort
from emsolver.link.server import LinkServer
from fake_kicad import LinkDriver

pytestmark = pytest.mark.kicad
ROOT = Path(__file__).resolve().parents[2]
BOARD = {"name": "demo.kicad_pcb", "path": "/work/demo.kicad_pcb", "project_dir": "/work"}


@pytest.fixture(scope="module")
def demo10():
    """The board the rig opens, as the engine reads it (its KiCad uuids)."""
    return load_kicad_pcb(ROOT / "examples" / "demo-kicad10" / "demo.kicad_pcb")


def _kicad_board(rig):
    from kipy import KiCad

    return KiCad(socket_path=rig.socket, timeout_ms=10000).get_board()


@pytest.fixture
def link(kicad_rig):
    """A started link (KipyPort) connected to the rig's KiCad, with KiCad's selection cleared first."""
    _kicad_board(kicad_rig).clear_selection()
    out, err = io.StringIO(), io.StringIO()
    srv = LinkServer(KipyPort(), out, err=err, env={}, selection_interval=0.1, document_interval=0.5,
                     reconnect_interval=0.5, echo_window=1.0)
    srv.start()
    d = LinkDriver(srv, out, timeout=5.0)
    d.connected = d.call("link.connect", socket=kicad_rig.socket)
    yield d
    srv.close()


def test_link_connects_with_versions_and_board(link):
    assert link.connected == {"kicad_version": "10.0.9", "api_version": "10.0.8", "board": BOARD}
    assert link.call("link.status") == {"state": "linked", "kicad_version": "10.0.9", "board": BOARD, "unsupported": []}


def test_link_selects_a_via_in_kicad_and_zooms(link, kicad_rig, demo10):
    via = demo10.vias[0].uuid
    assert via
    assert link.call("link.select", uuids=[via], zoom=True) == {"selected": 1}
    assert [i.id.value for i in _kicad_board(kicad_rig).get_selection()] == [via]
    assert link.call("link.status")["unsupported"] == []  # zoom ran (RAS_OK)
    assert link.note("link.selection", timeout=1.0) is None  # KiCad's echo of the link's own selection


def test_kicad_selection_reaches_the_link_once(link, kicad_rig, demo10):
    board = _kicad_board(kicad_rig)
    u1 = next(f for f in board.get_footprints() if f.reference_field.text.value == "U1")
    board.add_to_selection([u1])
    note = link.note("link.selection")
    assert note == {"items": [{"kind": "footprint", "uuid": u1.id.value, "net": "", "ref": "U1", "layer": "F.Cu"}]}
    assert u1.id.value == next(f.uuid for f in demo10.footprints if f.ref == "U1")  # the file's uuid
    assert link.note("link.selection", timeout=0.6) is None  # once


def test_link_resolves_nets_and_zones_in_kicad(link, kicad_rig, demo10):
    gnd = {t.uuid for t in demo10.tracks + demo10.arcs + demo10.vias if t.net == "GND"}
    assert link.call("link.select", nets=["GND"]) == {"selected": len(gnd)}
    assert {i.id.value for i in _kicad_board(kicad_rig).get_selection()} == gnd
    from kipy.util.board_layer import canonical_name

    # the demo has GND zones on In1.Cu and on B.Cu (that one unfilled)
    b_cu = [z.id.value for z in _kicad_board(kicad_rig).get_zones()
            if z.net and z.net.name == "GND" and "B.Cu" in [canonical_name(layer) for layer in z.layers]]
    assert len(b_cu) == 1
    assert link.call("link.select", zones=[{"net": "GND", "layer": "B.Cu"}]) == {"selected": 1}
    assert [i.id.value for i in _kicad_board(kicad_rig).get_selection()] == b_cu
    unknown = [str(uuid.uuid4()) for _ in range(2000)]
    vias = [v.uuid for v in demo10.vias]
    assert link.call("link.select", uuids=unknown + vias) == {"selected": len(vias)}  # one call, unknown ids skipped
    assert link.call("link.clear_selection") == {"selected": 0}
    assert _kicad_board(kicad_rig).get_selection() == []


def test_link_reports_lost_and_relinks_after_kicad_restarts(link, kicad_rig, demo10):
    """KiCad crashes (container killed): `lost` within 2 s and calls fail with 2001; KiCad starts again (a new
    instance, a new token): the link relinks by itself. Last in this file: it restarts the session's rig."""
    subprocess.run(["docker", "kill", kicad_rig.name], check=True, capture_output=True, timeout=30)
    t = time.monotonic()
    lost = link.note("link.state", lambda p: p["state"] == "lost")
    assert lost and time.monotonic() - t < 2.0
    assert lost["reason"].startswith("KiCad not reachable")
    assert link.call_err("link.select", uuids=["x"])["code"] == 2001
    kicad_rig.restart()
    linked = link.note("link.state", lambda p: p["state"] == "linked", timeout=15.0)
    assert linked and linked["kicad_version"] == "10.0.9"
    if linked["board"] != BOARD:  # linked before KiCad finished loading the board: the document poll reports it
        assert link.note("link.state", lambda p: p.get("board") == BOARD, timeout=5.0)
    via = demo10.vias[0].uuid
    assert link.call("link.select", uuids=[via]) == {"selected": 1}
