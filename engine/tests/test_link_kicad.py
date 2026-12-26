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


def _started_link(rig):
    _kicad_board(rig).clear_selection()
    out, err = io.StringIO(), io.StringIO()
    srv = LinkServer(KipyPort(), out, err=err, env={}, selection_interval=0.1, document_interval=0.5,
                     reconnect_interval=0.5, echo_window=1.0)
    srv.start()
    d = LinkDriver(srv, out, timeout=60.0)  # refill and board text may take long on a loaded machine
    d.connected = d.call("link.connect", socket=rig.socket)
    return srv, d


@pytest.fixture
def link(kicad_rig):
    """A started link (KipyPort) connected to the rig's KiCad, with KiCad's selection cleared first."""
    srv, d = _started_link(kicad_rig)
    yield d
    srv.close()


@pytest.fixture
def link_cmts(kicad_rig_cmts):
    """The same, on the rig whose board has User.Comments enabled."""
    srv, d = _started_link(kicad_rig_cmts)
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


def test_snapshot_hash_matches_engine(link, tmp_path):
    snap = link.call("link.snapshot", dir=str(tmp_path / "snaps"))
    assert Path(snap["path"]).name == f"{snap['sha256'][:16]}.kicad_pcb.zst" and snap["bytes"] > 0
    assert load_kicad_pcb(Path(snap["path"])).sha256 == snap["sha256"]  # the engine's hash of the same text
    h = link.call("link.board_hash")
    assert h["sha256"] == snap["sha256"] and h["fresh"] is False  # the snapshot refreshed the cache


def test_netclasses_and_stackup_read(link):
    classes = link.call("link.netclasses")["classes"]
    assert len(classes) == 10 and set(classes.values()) == {"Default"}
    layers = link.call("link.stackup")["layers"]
    assert [la["name"] for la in layers if la["type"] == "copper"] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    eps = [la["parts"][0]["epsilon_r"] for la in layers if la["type"] == "dielectric"]
    assert eps == pytest.approx([3.9, 4.2, 3.9])
    assert all(isinstance(la["thickness_mm"], float) for la in layers)


def _cmts_items(board):
    from kipy.proto.board.board_types_pb2 import BoardLayer

    return ([s for s in board.get_shapes() if s.layer == BoardLayer.BL_Cmts_User],
            [t for t in board.get_text() if t.layer == BoardLayer.BL_Cmts_User])


def _copper_count(board):
    return len(board.get_tracks()) + len(board.get_vias()) + len(board.get_zones())


def _assert_marker_attributes(circles, texts):
    """The styles the link sets explicitly (none left at a zero value), as KiCad stored them."""
    from kipy.board_types import BoardCircle
    from kipy.proto.common.types import (
        GraphicFillType,
        HorizontalAlignment,
        StrokeLineStyle,
        VerticalAlignment,
    )

    for c in circles:
        assert isinstance(c, BoardCircle)
        assert (c.attributes.stroke.width, c.attributes.stroke.style) == (150_000, StrokeLineStyle.SLS_SOLID)
        assert c.attributes.fill.proto.fill_type == GraphicFillType.GFT_UNFILLED
    for t in texts:
        a = t.attributes
        assert (a.size.x, a.size.y, a.stroke_width) == (1_000_000, 1_000_000, 150_000)
        assert a.horizontal_alignment == HorizontalAlignment.HA_LEFT
        assert a.vertical_alignment == VerticalAlignment.VA_CENTER
        assert a.line_spacing == pytest.approx(1.0)


def test_markers_on_cmts_board(link_cmts, kicad_rig_cmts):
    from fake_kicad import kipy_text

    board = _kicad_board(kicad_rig_cmts)
    copper = _copper_count(board)
    (note,) = board.create_items(kipy_text("user note near the markers", (111, 80)))  # the user's, not a marker
    shapes0, texts0 = _cmts_items(board)
    r = link_cmts.call("link.markers.place", markers=[{"label": "hotspot 1", "at_mm": [110, 80]},
                                                      {"label": "CopperEM hotspot 2", "at_mm": [120, 85], "r_mm": 2.0}])
    assert r == {"placed": 2}
    shapes, texts = _cmts_items(board)  # both on Cmts.User
    assert len(shapes) - len(shapes0) == 2 and len(texts) - len(texts0) == 2
    assert sorted(t.value for t in texts if t.value.startswith("CopperEM ")) == ["CopperEM hotspot 1", "CopperEM hotspot 2"]
    old = {it.id.value for it in shapes0 + texts0}
    _assert_marker_attributes([s for s in shapes if s.id.value not in old], [t for t in texts if t.id.value not in old])
    groups = [g for g in board.get_groups() if g.name == "CopperEM markers"]
    assert len(groups) == 1 and len(groups[0].items) == 4
    assert link_cmts.call("link.markers.place", markers=[{"label": "again", "at_mm": [100, 70]}]) == {"placed": 1}  # replaces
    groups = [g for g in board.get_groups() if g.name == "CopperEM markers"]
    assert len(groups) == 1 and len(groups[0].items) == 2
    assert link_cmts.call("link.markers.clear") == {"removed": 2}
    assert [g for g in board.get_groups() if g.name == "CopperEM markers"] == []
    shapes, texts = _cmts_items(board)
    assert (len(shapes), len(texts)) == (len(shapes0), len(texts0))
    assert note.id.value in {t.id.value for t in texts}  # the user's note survived place, replace and clear
    assert _copper_count(board) == copper  # no copper item touched
    assert link_cmts.call("link.markers.clear") == {"removed": 0}


def test_markers_refused_on_demo(link, kicad_rig):
    from kipy.proto.board.board_types_pb2 import BoardLayer

    board = _kicad_board(kicad_rig)
    err = link.call_err("link.markers.place", markers=[{"label": "x", "at_mm": [1, 1]}])
    assert err["code"] == 2005 and err["message"].startswith("User.Comments is off on this board")
    assert BoardLayer.BL_Cmts_User not in board.get_enabled_layers()  # the link never turns the layer on


def test_refill_runs(link_cmts, kicad_rig_cmts):
    """The cmts rig's board has the In1.Cu GND zone's stored fill stripped (conftest `strip_zone_fill`). That zone
    (1..99 x 1..39 mm) has a GND via of its own inside (at 14.1, 20; through-hole F.Cu-B.Cu, net GND), so KiCad fills it.
    (The demo's B.Cu GND zone would not do: nothing of GND touches it and its island mode removes the fill.)"""
    from board_text import IN1_GND_ZONE
    from kipy.proto.board.board_types_pb2 import BoardLayer

    def in1_fill():  # the fill polygons of that zone on In1.Cu
        zone = next(z for z in _kicad_board(kicad_rig_cmts).get_zones() if z.id.value == IN1_GND_ZONE)
        return zone.filled_polygons.get(BoardLayer.BL_In1_Cu, [])

    assert in1_fill() == []  # unfilled before: the board file stores no fill for it
    r = link_cmts.call("link.refill")
    assert isinstance(r["ms"], int) and r["ms"] >= 0
    assert len(in1_fill()) > 0  # filled by the refill


def test_link_reports_lost_and_relinks_after_kicad_restarts(link, kicad_rig, demo10):
    """KiCad crashes (container killed): `lost` within 2 s and calls fail with 2001; KiCad starts again (a new
    instance, a new token): the link relinks by itself. Last in this file: it restarts the session's rig."""
    link.notes("link.state")  # the first connection's "linked": left unread, it would pass for the relink below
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


def test_a_map_is_drawn_and_cleared_without_a_trace(link_cmts, kicad_rig_cmts, tmp_path):
    """On real KiCad: the board hash ignores the map, one image at a time, and clear restores the board and the view."""
    import base64

    import numpy as np

    board = _kicad_board(kicad_rig_cmts)
    text, enabled = board.get_as_string(), set(board.get_enabled_layers())
    view, active = set(board.get_visible_layers()) & enabled, board.get_active_layer()
    sha = link_cmts.call("link.snapshot", dir=str(tmp_path))["sha256"]
    drop = np.tile(np.linspace(0, 35, 600, dtype="<f4"), (220, 1))
    p = {"x0_mm": 3.0, "y0_mm": 3.0, "h_mm": 0.155, "nx": 600, "ny": 220, "vmax_mv": 35.0, "sha256": sha,
         "drop_mv": base64.b64encode(drop.tobytes()).decode(), "rings_mm": [[73.0, 17.0]]}
    for _ in range(2):
        assert link_cmts.call("link.map.show", **p) == {"shown": True}
        (im,) = board.get_reference_images()
        box = board.get_item_bounding_box(im)
        assert [round(v / 1e6, 2) for v in (box.pos.x, box.pos.y, box.size.x, box.size.y)] == [3.0, 3.0, 93.0, 34.1]
        assert link_cmts.call("link.snapshot", dir=str(tmp_path))["sha256"] == sha
    assert link_cmts.call("link.map.clear") == {"removed": 1}
    assert board.get_as_string() == text
    assert set(board.get_visible_layers()) & enabled == view and board.get_active_layer() == active
