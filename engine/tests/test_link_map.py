"""The voltage-drop map drawn in KiCad: link.map.show, link.map.clear, the PNG, and the board hash that ignores it."""

from __future__ import annotations

import base64
import hashlib
import io
import struct
import zlib

import numpy as np
import pytest
from emsolver.link.port import MapImage, without_maps
from emsolver.link.server import LinkServer
from emsolver.pngmap import MAP_SOFTWARE, value_map_png, png_rgba, turbo
from fake_kicad import DEMO_TEXT, FakePort, LinkDriver, kipy_port_on

SHA = hashlib.sha256(DEMO_TEXT.encode()).hexdigest()


def pixels(png: bytes) -> np.ndarray:
    w, h = struct.unpack(">II", png[16:24])
    at = png.index(b"IDAT")
    (n,) = struct.unpack(">I", png[at - 4:at])
    raw = np.frombuffer(zlib.decompress(png[at + 4:at + 4 + n]), np.uint8).reshape(h, 1 + 4 * w)
    return raw[:, 1:].reshape(h, w, 4)


def params(drop=None, **over) -> dict:
    a = np.asarray([[0, 10, np.nan], [20, 30, 40]] if drop is None else drop, "<f4")
    return {"x0_mm": 3.0, "y0_mm": 4.0, "h_mm": 0.5, "nx": a.shape[1], "ny": a.shape[0], "top": 40.0,
            "values": base64.b64encode(a.tobytes()).decode(), "sha256": SHA, **over}


@pytest.fixture
def k():
    out = io.StringIO()
    srv = LinkServer(FakePort(), out, err=io.StringIO(), env={})
    d = LinkDriver(srv, out)
    d.port = srv.port
    d.call("link.connect", socket="ipc:///tmp/kicad/api.sock")
    yield d
    srv.close()


def test_png_shows_the_drop_and_leaves_bare_board_transparent():
    png, px, w, h = value_map_png(np.array([[0.0, 40.0, np.nan]]), 40.0, 0.5)
    a = pixels(png)
    assert (px, w, h) == (0.5, 3, 1) and MAP_SOFTWARE.encode() in png
    assert a[0, 0].tolist() == [*turbo(np.array(0.0)), 255] and a[0, 1].tolist() == [*turbo(np.array(1.0)), 255]
    assert a[0, 2].tolist() == [0, 0, 0, 0]


def test_a_shrunk_map_keeps_its_peak_and_its_place():
    drop = np.zeros((5, 9))
    drop[4, 8] = 40.0
    png, px, w, h = value_map_png(drop, 40.0, 0.1, max_px=3)
    assert px == pytest.approx(0.3) and (w, h) == (3, 2)
    assert pixels(png)[1, 2, :3].tolist() == turbo(np.array(1.0)).tolist()


def test_a_ring_is_centred_on_its_finding_and_may_leave_the_map():
    a = pixels(value_map_png(np.zeros((100, 100)), 1.0, 0.1, [(5.0, 5.0), (0.0, 0.0), (500.0, 5.0)])[0])
    white = (a[..., :3] == 255).all(-1)
    ys, xs = np.nonzero(white[30:70, 30:70])
    assert abs(xs.mean() - 19.5) < 0.01 and abs(ys.mean() - 19.5) < 0.01
    assert white[:20, :20].any()


def test_a_coarse_map_is_refined_for_its_ring_and_close_rings_are_one():
    png, px, w, h = value_map_png(np.ones((10, 20)), 1.0, 1.0, [(5.0, 5.0)])
    assert px == pytest.approx(1 / 7) and (w * px, h * px) == pytest.approx((20.0, 10.0))
    assert value_map_png(np.ones((10, 20)), 1.0, 1.0, [(5.0, 5.0), (5.5, 5.0)])[0] == png
    assert value_map_png(np.ones((10, 20)), 1.0, 1.0)[1:] == (1.0, 20, 10)  # no ring: nothing to refine


def test_show_draws_one_image_in_the_right_place_and_replaces_it(k):
    for _ in range(2):
        assert k.call("link.map.show", **params()) == {"shown": True}
    board = k.port.kipy_board
    (im,) = board.get_reference_images()
    assert (im.position.x, im.position.y) == (3_750_000, 4_500_000)  # the centre of 1.5 x 1.0 mm from (3, 4)
    assert im.image_scale == pytest.approx(0.5 / (25.4 / 300))
    assert board.commits == ["begin", "push"] * 2  # each show is one undo step
    assert k.port.foreign_edits == []


def test_show_hides_the_copper_and_clear_restores_the_view(k):
    board = k.port.kipy_board
    before = set(board.visible)
    k.call("link.map.show", **params())
    k.call("link.map.show", **params())  # the view remembered is still the user's
    assert len(board.visible) == 4 and board.active != 3
    assert k.call("link.map.clear") == {"removed": 1}
    assert board.visible == before and board.get_reference_images() == []


def test_clear_keeps_layers_the_user_chose_meanwhile(k):
    board = k.port.kipy_board
    k.call("link.map.show", **params())
    chosen = set(list(board.enabled)[:2])
    board.visible = set(chosen)
    k.call("link.map.clear")
    assert board.visible == chosen


def test_clear_never_removes_the_users_own_image(k):
    from kipy.board_types import ReferenceImage

    mine = ReferenceImage()
    mine.image_data = png_rgba(np.zeros((2, 2, 4), np.uint8))
    k.port.kipy_board.add(mine)
    k.call("link.map.show", **params())
    assert k.call("link.map.clear") == {"removed": 1}
    assert k.call("link.map.clear") == {"removed": 0}
    assert len(k.port.kipy_board.get_reference_images()) == 1


def test_a_map_is_never_drawn_on_copper_it_was_not_solved_for(k):
    k.port.text = DEMO_TEXT + "; edited\n"
    assert k.call("link.map.show", **params()) == {"shown": False}
    assert "show_map" not in k.port.calls


def test_show_needs_user_comments_and_never_enables_it(k):
    k.port.cmts_on = False
    assert k.call_err("link.map.show", **params())["code"] == 2005
    assert "show_map" not in k.port.calls


def test_show_refuses_bad_parameters(k):
    bad = [{"h_mm": 0}, {"top": 0}, {"top": float("nan")}, {"nx": 0}, {"nx": True}, {"ny": 3}, {"x0_mm": None},
           {"values": "*"}, {"values": None}, {"rings_mm": [[1]]}, {"rings_mm": "x"}, {"sha256": None},
           {"nx": 10**6, "ny": 10**6}]
    for b in bad:
        assert k.call_err("link.map.show", **params(**b))["code"] == -32602, b
    assert k.call_err("link.map.show", **params([[np.nan]]))["code"] == -32602


def test_an_image_kicad_does_not_keep_is_reported():
    from fake_kicad import FakeKipyBoard

    board = FakeKipyBoard()
    port = kipy_port_on(board)
    with pytest.raises(Exception, match="did not keep the image"):
        port.show_map(MapImage(png_rgba(np.zeros((1, 1, 4), np.uint8)), 0, 0, 1))  # without the mark


def image_block(png: bytes) -> str:
    data = base64.b64encode(png).decode()
    lines = "\n".join(f'\t\t\t"{data[i:i + 76]}"' for i in range(0, len(data), 76)).strip()
    return f'\t(image\n\t\t(at 1 2)\n\t\t(layer "Cmts.User")\n\t\t(data {lines}\n\t\t)\n\t\t(uuid "a")\n\t)\n'


def test_the_board_text_leaves_out_only_copperem_maps():
    head, tail = '(kicad_pcb\n', '\t(segment\n\t\t(width 1)\n\t)\n)\n'
    noise = np.random.default_rng(1).random((60, 60)) * 40
    ours = image_block(value_map_png(noise, 40.0, 0.1)[0])
    users = image_block(png_rgba(np.random.default_rng(2).integers(0, 255, (60, 60, 4)).astype(np.uint8)))
    assert without_maps(head + users + ours + tail) == head + users + tail
    assert without_maps(head + tail) == head + tail


def test_an_outline_is_drawn_around_its_shape_and_checked(k):
    square = [[2.0, 2.0], [6.0, 2.0], [6.0, 6.0], [2.0, 6.0]]
    a = pixels(value_map_png(np.zeros((100, 100)), 1.0, 0.1, outlines=[square])[0])
    white = (a[..., :3] == 255).all(-1)
    mid = a.shape[0] * 4 // 10  # 4 mm of 10: the middle of the square
    assert white[mid].sum() >= 2 and not white[mid, mid]  # its two sides, not its inside
    assert k.call("link.map.show", **params(outlines_mm=[[[3.0, 4.0], [4.0, 4.0], [4.0, 5.0]]]))["shown"] is True
    for bad in ([[[0, 0], [1, 1]]], [[0, 0]], "x", [[[0, 0], [1, 1], [float("nan"), 1]]]):
        with pytest.raises(Exception, match="outlines_mm"):
            k.call("link.map.show", **params(outlines_mm=bad))


def test_a_close_up_is_framed_and_leaves_nothing_selected(k):
    k.call("link.map.show", **params())
    assert k.port.zooms == 0
    k.call("link.map.show", **params(zoom=True))
    assert k.port.zooms == 1 and k.port.sel == []
