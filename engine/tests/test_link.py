"""The link process (emsolver link) on a fake KiCad: connect and version handshake, state, selection both ways.

Most tests drive the server by hand: requests run synchronously and `tick(dt)` advances a fake clock and runs one
poller step, so polling intervals are exact and nothing sleeps. A few run the real poller thread with short intervals.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from emsolver.link.port import BoardDoc, PortError, SelItem
from emsolver.link.server import LinkServer, run
from fake_kicad import DEMO_DOC, FakePort, LinkDriver, demo_items

ROOT = Path(__file__).resolve().parents[2]
SOCK = "ipc:///tmp/kicad/api.sock"
DEMO = {"name": "demo.kicad_pcb", "path": "/work/demo.kicad_pcb", "project_dir": "/work"}
TOKEN = "tok-5f1d7c2e-9a41-4b7e-8c33-0d2f6b1a9e77"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class Link:
    """A LinkServer on a FakePort driven by hand (no poller thread)."""

    def __init__(self, port: FakePort | None = None, env: dict | None = None, **kw):
        self.port = port or FakePort()
        self.out, self.err = io.StringIO(), io.StringIO()
        self.clock = Clock()
        self.srv = LinkServer(self.port, self.out, err=self.err, env=env or {}, clock=self.clock, **kw)
        self.n = 0
        self._read = 0
        self.inbox: list[dict] = []  # notifications not yet taken

    def _drain(self) -> list[dict]:
        text = self.out.getvalue()
        new, self._read = text[self._read:], len(text)
        return [json.loads(line) for line in new.splitlines() if line]

    def request(self, method: str, params: dict) -> dict:
        self.n += 1
        self.srv._handle({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        reply = None
        for m in self._drain():
            if m.get("id") == self.n:
                reply = m
            else:
                self.inbox.append(m)
        assert reply is not None, f"no reply to {method}"
        return reply

    def call(self, method: str, **params):
        reply = self.request(method, params)
        assert "error" not in reply, reply
        return reply["result"]

    def call_err(self, method: str, **params) -> dict:
        reply = self.request(method, params)
        assert "error" in reply, reply
        return reply["error"]

    def tick(self, dt: float = 0.25) -> None:
        self.clock.t += dt
        self.srv.poll()
        self.inbox += self._drain()

    def take(self, method: str) -> list[dict]:
        """The params of every notification `method` received so far, removed from the inbox."""
        got = [m["params"] for m in self.inbox if m.get("method") == method]
        self.inbox = [m for m in self.inbox if m.get("method") != method]
        return got

    def connect(self, **params) -> dict:
        r = self.call("link.connect", socket=SOCK, **params)
        self.take("link.state")
        return r


@pytest.fixture
def link():
    made: list[Link] = []

    def make(port: FakePort | None = None, **kw) -> Link:
        made.append(Link(port, **kw))
        return made[-1]

    yield make
    for k in made:
        k.srv.close()


def _ids(note: dict) -> list[str]:
    return [i["uuid"] for i in note["items"]]


# ---- connect and version handshake ----------------------------------------------------------------------------------

def test_connect_reports_versions_and_board(link):
    k = link(env={"EMSOLVER_KICAD_TOKEN": "t0k", "EMSOLVER_KICAD_SOCKET": SOCK})
    r = k.call("link.connect", socket=SOCK)
    assert r == {"kicad_version": "10.0.9", "api_version": "10.0.8", "board": DEMO}
    assert k.port.connects == [(SOCK, "t0k", 3000)]
    assert k.take("link.state") == [{"state": "linked", "kicad_version": "10.0.9", "board": DEMO}]
    assert k.call("link.status") == {"state": "linked", "kicad_version": "10.0.9", "board": DEMO, "unsupported": []}


def test_connect_takes_only_a_local_kicad_socket(link):
    k = link()
    for params in ({"socket": "tcp://10.0.0.7:5555"}, {"socket": ""}, {}, {"socket": 5}):
        assert k.call_err("link.connect", **params)["code"] == -32602
    assert k.port.connects == []  # nothing was dialled
    assert k.call("link.status") == {"state": "off", "unsupported": []}


def test_env_token_goes_only_to_the_env_socket(link):
    """The token is bound to the socket the hand-off named (EMSOLVER_KICAD_SOCKET): a link.connect to any other socket,
    which the webview chooses, gets no token; nor does a token passed in params get through."""
    other = "ipc:///tmp/evil.sock"
    env = {"EMSOLVER_KICAD_TOKEN": TOKEN, "EMSOLVER_KICAD_SOCKET": f"  {SOCK}\n"}
    k = link(env=env)
    k.call("link.connect", socket=other)
    assert k.port.connects[-1] == (other, "", 3000)
    k.call("link.connect", socket=other, token="smuggled")
    assert k.port.connects[-1] == (other, "", 3000), "a token in params is not used"
    k.call("link.connect", socket=SOCK)
    assert k.port.connects[-1] == (SOCK, TOKEN, 3000), "the env socket (whitespace stripped) gets the token"
    k.call("link.connect", socket=SOCK + "x")
    assert k.port.connects[-1][1] == "", "an exact comparison, not a prefix"
    # a token without a socket in the environment is bound to nothing
    k2 = link(env={"EMSOLVER_KICAD_TOKEN": TOKEN})
    k2.call("link.connect", socket=SOCK)
    assert k2.port.connects[-1][1] == ""


def test_env_token_never_goes_to_a_whitespace_variant_of_the_env_socket(link):
    """The socket compared with the env socket is the socket dialled: a request for the env socket plus whitespace
    dials the stripped env socket (with its token), never a different path that merely strips to it."""
    k = link(env={"EMSOLVER_KICAD_TOKEN": TOKEN, "EMSOLVER_KICAD_SOCKET": SOCK})
    for padded in (SOCK + " ", " " + SOCK, f"\t{SOCK}\n"):
        k.call("link.connect", socket=padded)
        assert k.port.connects[-1] == (SOCK, TOKEN, 3000), repr(padded)


def test_kicad_9_is_refused_with_2002(link):
    k = link(FakePort(version=(9, 0, 4, "9.0.4")))
    assert k.call_err("link.connect", socket=SOCK) == {
        "code": 2002, "message": "KiCad 9.0.4 found: the KiCad link needs KiCad 10.0 or later; file-based solving still works"}
    assert not k.port.connected
    assert k.call("link.status") == {"state": "off", "unsupported": []}
    n = len(k.port.calls)
    k.tick(5.0)
    assert k.port.calls[n:] == []  # nothing is polled or retried
    assert k.take("link.state") == []


def test_calls_before_connect_are_2007(link):
    k = link()
    assert k.call("link.status") == {"state": "off", "unsupported": []}
    for method, params in (("link.select", {"uuids": ["fp-u1"]}), ("link.clear_selection", {})):
        assert k.call_err(method, **params) == {"code": 2007, "message": "not connected to KiCad: call link.connect first"}
    k.tick(5.0)
    assert k.port.calls == []  # the poller does not touch KiCad while off
    assert k.call("link.disconnect") == {}  # disconnecting while off is fine
    k.connect()
    assert k.call("link.disconnect") == {}
    assert k.take("link.state") == [{"state": "off"}]
    assert not k.port.connected and k.port.calls[-1] == "close"
    assert k.call_err("link.select", uuids=["fp-u1"])["code"] == 2007
    n = len(k.port.calls)
    k.tick(5.0)
    assert k.port.calls[n:] == []


# ---- the token ------------------------------------------------------------------------------------------------------

def test_token_from_env_never_echoed(capsys):
    """Every method, successes and failures, with the real poller thread: neither the env token nor a token passed in
    params appears on stdout or stderr, even when KiCad's own messages (and a bug's) carry it."""
    token2 = "tok-param-77c1e0a4-5b2d-4c8e-9f13-a6b0d4e2c911"
    port = FakePort()
    out, err = io.StringIO(), io.StringIO()
    srv = LinkServer(port, out, err=err, env={"EMSOLVER_KICAD_TOKEN": TOKEN, "EMSOLVER_KICAD_SOCKET": SOCK},
                     selection_interval=0.01, document_interval=0.02, reconnect_interval=0.05, echo_window=0.05)
    srv.start()
    d = LinkDriver(srv, out)
    try:
        assert d.call("link.connect", socket=SOCK)["kicad_version"] == "10.0.9"
        assert port.connects[-1][1] == TOKEN  # taken from the environment
        assert d.call("link.status")["state"] == "linked"
        assert d.call("link.select", uuids=["fp-u1"], zones=[{"net": "GND", "layer": "B.Cu"}], nets=["+3V3"],
                      zoom=True)["selected"] == 5
        d.call("link.clear_selection")
        port.kicad_select(["via-gnd-1"])
        assert d.note("link.selection", lambda p: _ids(p) == ["via-gnd-1"])
        # failures whose messages carry the token
        for code, method in ((2006, "select"), (2003, "zoom_to_selection"), (2004, "select")):
            port.fail_next(code, f"KiCad said {TOKEN}", method=method)
            d.request("link.select", uuids=["fp-u1"], zoom=True)
        assert [s["state"] for s in d.notes("link.state")] == ["linked"]  # so far, from link.connect
        port.fail_next(2001, f"refused {TOKEN}", method="connect")  # the first reconnect fails too
        port.fail_next(2001, f"KiCad gone {TOKEN}", method="select")
        assert d.call_err("link.select", uuids=["fp-u1"])["code"] == 2001
        assert d.note("link.state", lambda p: p["state"] == "lost")
        assert d.note("link.state", lambda p: p["state"] == "linked")
        assert "refused" not in str(port._fail)  # the failed reconnect happened
        port.fail_next(2001, f"lost in a poll {TOKEN}", method="selection")
        assert d.note("link.state", lambda p: p["state"] == "lost")
        assert d.note("link.state", lambda p: p["state"] == "linked")

        def bug(*a, **k):
            raise RuntimeError(f"a bug {TOKEN}")

        real = port.select
        port.select = bug
        assert d.call_err("link.select", uuids=["fp-u1"])["code"] == -32603
        port.select = real
        # protocol errors that would echo what was sent
        d.request("link." + TOKEN)
        d.request("link.select", uuids=TOKEN)
        srv.submit('{"jsonrpc": "2.0", "id": 99, "method": "link.status", "params": {"x": "' + TOKEN + '"')
        assert d.call("link.disconnect") == {}
        port.fail_next(2001, f"no KiCad {TOKEN}", method="connect")
        assert d.call_err("link.connect", socket=SOCK, token=token2)["code"] == 2001
        assert d.call("link.connect", socket=SOCK, token=token2)["kicad_version"] == "10.0.9"
        assert port.connects[-1][1] == TOKEN  # a token in params is ignored: only the environment's counts
        assert d.call("link.disconnect") == {}
        assert d.call_err("link.clear_selection")["code"] == 2007
    finally:
        srv.close()
    text, log = out.getvalue(), err.getvalue()
    assert "lost" in log and "KiCad gone" in log  # the log ran, without the token
    captured = capsys.readouterr()
    for stream in (text, log, captured.out, captured.err):
        assert TOKEN not in stream and token2 not in stream


# ---- selection both ways --------------------------------------------------------------------------------------------

def test_kicad_selection_is_notified_once(link):
    k = link()
    k.port.kicad_select(["fp-u1"])  # already selected in KiCad when the link connects: the baseline, not news
    k.connect()
    k.tick()
    k.tick()
    assert k.take("link.selection") == []
    k.port.kicad_select(["fp-c1", "pad-u1-1"])
    n = k.port.calls.count("selection")
    k.tick(0.1)
    assert k.port.calls.count("selection") == n  # polled every 250 ms, not more often
    k.tick(0.15)
    assert k.take("link.selection") == [{"items": [
        {"kind": "footprint", "uuid": "fp-c1", "net": "", "ref": "C1", "layer": "F.Cu"},
        {"kind": "pad", "uuid": "pad-u1-1", "net": "GND", "ref": "", "layer": ""}]}]
    k.tick()
    k.tick()
    assert k.take("link.selection") == []  # once per change
    k.port.kicad_select(["zone-gnd"])
    k.tick()
    assert k.take("link.selection") == [{"items": [  # a zone on two layers is one item per layer
        {"kind": "zone", "uuid": "zone-gnd", "net": "GND", "ref": "", "layer": "B.Cu"},
        {"kind": "zone", "uuid": "zone-gnd", "net": "GND", "ref": "", "layer": "In1.Cu"}]}]
    k.port.kicad_select([])
    k.tick()
    assert k.take("link.selection") == [{"items": []}]  # clearing it in KiCad is a change too

    k2 = link()
    k2.port.kicad_select(["fp-u1"])
    k2.connect()  # the baseline is read at connect, so a change right after it, before the first poll, is news
    k2.port.kicad_select(["fp-c1"])
    k2.tick()
    assert [_ids(p) for p in k2.take("link.selection")] == [["fp-c1"]]


def test_own_selection_is_not_echoed(link):
    k = link()
    k.connect()
    assert k.call("link.select", uuids=["fp-u1", "via-gnd-1", "no-such-uuid"]) == {"selected": 2}
    k.tick()
    k.tick(0.5)
    assert k.take("link.selection") == []  # KiCad now shows what the link selected: not sent back
    k.call("link.select", nets=["GND"], zones=[{"net": "+3V3", "layer": "In2.Cu"}])
    k.tick()
    assert k.take("link.selection") == []  # also when the link resolved nets and zones to items
    k.port.kicad_select(["fp-c1"])
    k.tick()
    assert [_ids(p) for p in k.take("link.selection")] == [["fp-c1"]]  # the user's own choice is news
    k.call("link.select", uuids=["fp-u1"])
    k.port.fail_next(2006, method="selection")  # KiCad busy: the next poll is skipped
    k.tick()
    k.tick()  # 0.5 s after the select: still inside the echo window
    assert k.take("link.selection") == []
    k.call("link.clear_selection")
    k.tick()
    assert k.take("link.selection") == []
    k.port.kicad_select(["fp-u1"])
    k.tick(1.5)
    assert [_ids(p) for p in k.take("link.selection")] == [["fp-u1"]]


def test_select_batches_one_call(link):
    vias = [SelItem("via", f"v{i:04d}", net="GND") for i in range(1990)]
    k = link(FakePort(items=demo_items() + vias))
    k.connect()
    uuids = [v.uuid for v in vias] + [f"missing-{i}" for i in range(10)]
    n = k.port.calls.count("select")
    assert k.call("link.select", uuids=uuids) == {"selected": 1990}
    assert k.port.calls.count("select") == n + 1  # one port call for 2000 uuids
    assert k.port.kicad_calls[-2:] == [("clear_selection", 0), ("add_to_selection", 2000)]

    # The KiCad adapter makes it one ClearSelection and one AddToSelection with every id (KiCad skips unknown ones).
    from emsolver.link.kipy_port import KipyPort

    class Board:
        def __init__(self):
            self.calls: list[tuple[str, int]] = []

        def clear_selection(self):
            self.calls.append(("clear_selection", 0))

        def add_to_selection(self, items):
            ids = [i.id.value for i in items]
            self.calls.append(("add_to_selection", len(ids)))
            return [i for i in items if not i.id.value.startswith("missing")]

    kp = KipyPort()
    kp._kicad, kp._board = object(), Board()
    assert kp.select(uuids, [], []) == 1990
    assert kp._board.calls == [("clear_selection", 0), ("add_to_selection", 2000)]
    kp._board.calls.clear()
    assert kp.select([], [], []) == 0  # an empty request clears the selection
    assert kp._board.calls == [("clear_selection", 0)]


def test_nets_and_zones_are_resolved(link):
    k = link()
    k.connect()
    r = k.call("link.select", zones=[{"net": "GND", "layer": "B.Cu"}, {"net": "+3V3", "layer": "F.Cu"}], nets=["+3V3"])
    assert r == {"selected": 4}  # the GND zone on B.Cu (none for +3V3 on F.Cu) and +3V3's track, arc and via
    assert sorted(k.port.sel) == ["arc-3v3-1", "trk-3v3-1", "via-3v3-1", "zone-gnd"]
    for bad in ({"zones": [{"net": "GND"}]}, {"zones": {"net": "GND", "layer": "B.Cu"}}, {"nets": "GND"},
                {"uuids": [1]}, {"zoom": "yes"}):
        assert k.call_err("link.select", **bad)["code"] == -32602

    # The KiCad adapter: copper zones by (net, layer) on any of their layers; nets as their tracks, arcs and vias.
    from emsolver.link.kipy_port import KipyPort
    from kipy.board_types import ArcTrack, Net, Pad, Track, Via, Zone
    from kipy.proto.board.board_types_pb2 import BoardLayer, ZoneType

    def item(cls, uid, net, **kw):
        it = cls()
        it.proto.id.value = uid
        it.net = Net(name=net)
        for key, v in kw.items():
            setattr(it, key, v)
        return it

    zone = item(Zone, "z-gnd", "GND", layers=[BoardLayer.BL_In1_Cu, BoardLayer.BL_B_Cu], type=ZoneType.ZT_COPPER)
    rule = Zone()
    rule.proto.id.value = "z-rule"
    rule.type = ZoneType.ZT_RULE_AREA
    rule.layers = [BoardLayer.BL_B_Cu]
    copper = [item(Track, "t1", "+3V3", layer=BoardLayer.BL_F_Cu), item(ArcTrack, "a1", "+3V3", layer=BoardLayer.BL_F_Cu),
              item(Via, "v1", "+3V3"), item(Track, "t2", "GND", layer=BoardLayer.BL_F_Cu)]

    class Board:
        def __init__(self):
            self.selected: list[str] = []

        def get_zones(self):
            return [zone, rule]

        def get_items(self, types):
            return copper

        def get_pads(self):
            return [item(Pad, "p1", "+3V3")]

        def clear_selection(self):
            self.selected = []

        def add_to_selection(self, items):
            self.selected = [i.id.value for i in items]
            return items

    kp = KipyPort()
    kp._kicad, kp._board = object(), Board()
    assert kp.select([], [("GND", "B.Cu"), ("", "B.Cu")], ["+3V3"]) == 4
    assert sorted(kp._board.selected) == ["a1", "t1", "v1", "z-gnd"]


def test_board_change_is_notified(link):
    k = link()
    k.connect()
    other = BoardDoc("other.kicad_pcb", "/work/other.kicad_pcb", "/work")
    k.port.set_board(other)
    k.tick(0.5)
    assert k.take("link.state") == []  # the open document is polled once a second
    k.tick(0.5)
    assert k.take("link.state") == [{"state": "linked", "kicad_version": "10.0.9", "board":
                                     {"name": "other.kicad_pcb", "path": "/work/other.kicad_pcb", "project_dir": "/work"}}]
    k.tick(1.0)
    assert k.take("link.state") == []  # once per change
    assert k.call("link.status")["board"]["name"] == "other.kicad_pcb"
    k.port.set_board(None)  # KiCad closed the board: the next selection poll finds out and reads the document now
    k.tick()
    assert k.take("link.state") == [{"state": "linked", "kicad_version": "10.0.9", "board": None}]
    assert k.call_err("link.select", uuids=["fp-u1"]) == {"code": 2004, "message": "no board open in KiCad"}
    k.port.set_board(DEMO_DOC)
    k.port.kicad_select(["fp-u1"])  # a board's selection when it appears is its baseline
    k.tick(1.0)
    assert k.take("link.state") == [{"state": "linked", "kicad_version": "10.0.9", "board": DEMO}]
    k.tick()
    assert k.take("link.selection") == []


def test_unsaved_board_has_null_path(link):
    k = link(FakePort(board=BoardDoc("", None, None)))
    assert k.connect()["board"] == {"name": "", "path": None, "project_dir": None}
    k.port.set_board(BoardDoc("new.kicad_pcb", "/home/u/new.kicad_pcb", "/home/u"))  # saved for the first time
    k.tick(1.0)
    assert [s["board"] for s in k.take("link.state")] == [
        {"name": "new.kicad_pcb", "path": "/home/u/new.kicad_pcb", "project_dir": "/home/u"}]


# ---- lost and found -------------------------------------------------------------------------------------------------

def test_lost_kicad_reports_lost_and_reconnects(link):
    k = link(env={"EMSOLVER_KICAD_TOKEN": "t0k", "EMSOLVER_KICAD_SOCKET": SOCK})
    k.connect()
    assert k.port.connects[-1][1] == "t0k"
    k.port.go_away()  # KiCad closes
    k.tick()  # the next selection poll, 250 ms later
    assert k.take("link.state") == [{"state": "lost", "reason": "KiCad not reachable: connection refused"}]
    assert k.call("link.status") == {"state": "lost", "unsupported": []}
    n = len(k.port.calls)
    assert k.call_err("link.select", uuids=["fp-u1"]) == {"code": 2001, "message": "KiCad not reachable: connection refused"}
    assert k.port.calls[n:] == []  # rejected without asking KiCad
    tries = len(k.port.connects)
    k.tick(1.0)
    assert len(k.port.connects) == tries  # retried every 2 s, not every tick
    k.tick(1.0)
    assert len(k.port.connects) == tries + 1
    assert k.take("link.state") == []  # still lost: nothing new to say
    k.port.come_back()
    k.port.kicad_select(["fp-c1"])  # KiCad is back with something selected: the new baseline
    k.tick(1.0)
    assert len(k.port.connects) == tries + 1
    k.tick(1.0)
    assert k.port.connects[-1] == (SOCK, "", 3000)  # a restarted KiCad has a new token: a reconnect sends none
    assert k.take("link.state") == [{"state": "linked", "kicad_version": "10.0.9", "board": DEMO}]
    k.tick()
    assert k.take("link.selection") == []
    assert k.call("link.select", uuids=["fp-u1"]) == {"selected": 1}
    # a call in flight when KiCad goes away fails with 2001 and the link is lost
    k.port.fail_next(2001, "KiCad not reachable: the connection to KiCad closed", method="select")
    assert k.call_err("link.select", uuids=["fp-u1"])["code"] == 2001
    assert k.take("link.state") == [{"state": "lost", "reason": "KiCad not reachable: the connection to KiCad closed"}]


def test_unsupported_call_is_2003_and_listed(link):
    k = link()
    k.connect()
    k.port.fail_next(2003, "not supported by this KiCad: select", method="select")
    assert k.call_err("link.select", uuids=["fp-u1"]) == {"code": 2003, "message": "not supported by this KiCad: select"}
    assert k.call("link.status")["unsupported"] == ["select"]
    n = k.port.calls.count("select")
    assert k.call_err("link.select", uuids=["fp-u1"])["code"] == 2003  # turned off: KiCad is not asked again
    assert k.call_err("link.clear_selection")["code"] == 2003
    assert k.port.calls.count("select") == n
    assert k.call("link.status")["state"] == "linked"

    k2 = link()
    k2.connect()
    k2.port.fail_next(2003, "not supported by this KiCad: zoom", method="zoom_to_selection")
    assert k2.call("link.select", uuids=["fp-u1"], zoom=True) == {"selected": 1}  # selected; only zoom is off
    assert k2.call("link.status")["unsupported"] == ["zoom"]
    assert k2.call("link.select", uuids=["fp-c1"], zoom=True) == {"selected": 1}
    assert k2.port.zooms == 0
    k2.port.fail_next(2003, "not supported by this KiCad: selection", method="selection")
    k2.tick()
    assert k2.call("link.status")["unsupported"] == ["zoom", "selection"]
    n = k2.port.calls.count("selection")
    k2.port.kicad_select(["fp-c1"])
    k2.tick()
    k2.tick()
    assert k2.port.calls.count("selection") == n and k2.take("link.selection") == []  # no longer polled
    k2.call("link.disconnect")
    k2.connect()
    assert k2.call("link.status")["unsupported"] == []  # a new connection asks again


# ---- process, threads and transport ---------------------------------------------------------------------------------

def test_poller_survives_unexpected_errors():
    port = FakePort()
    real = port.selection
    boom = [True]

    def flaky():
        if boom:
            boom.pop()
            raise RuntimeError("a bug in a poll")
        return real()

    out, err = io.StringIO(), io.StringIO()
    srv = LinkServer(port, out, err=err, env={}, selection_interval=0.01, document_interval=0.02)
    srv.start()
    d = LinkDriver(srv, out)
    try:
        d.call("link.connect", socket=SOCK)
        port.selection = flaky  # the next poll raises something that is not a PortError
        port.kicad_select(["fp-c1"])
        assert d.note("link.selection", lambda p: _ids(p) == ["fp-c1"])
        assert d.call("link.status")["state"] == "linked"
    finally:
        srv.close()
    assert "RuntimeError: a bug in a poll" in err.getvalue()


def test_stdin_eof_disconnects_and_stops():
    port = FakePort()
    out = io.StringIO()
    eof = []

    def stdin():  # the app sends link.connect, waits for the answer, then goes away
        yield json.dumps({"jsonrpc": "2.0", "id": 1, "method": "link.connect", "params": {"socket": SOCK}}) + "\n"
        deadline = time.monotonic() + 2
        while '"id": 1' not in out.getvalue() and time.monotonic() < deadline:
            time.sleep(0.005)
        assert port.connected
        eof.append(time.monotonic())

    assert run(stdin(), out, port, err=io.StringIO(), selection_interval=0.01) == 0
    assert time.monotonic() - eof[0] < 1.0
    assert not port.connected and port.calls[-1] == "close"
    assert not [th for th in threading.enumerate() if th.name == "link-poller"]


def test_non_string_method_is_an_invalid_request():
    """A request whose method is not a string (a JSON array or object included: unhashable) is -32600, and the link
    goes on serving (Endpoint.submit's inline check took a hash of it on the reader's thread: TypeError)."""
    out = io.StringIO()
    lines = [json.dumps({"jsonrpc": "2.0", "id": i, "method": m}) + "\n" for i, m in enumerate(([], {}, 5), 1)]
    lines.append(json.dumps({"jsonrpc": "2.0", "id": 4, "method": "link.status"}) + "\n")

    def stdin():  # the four requests, then EOF only once all four are answered (EOF cancels requests still queued)
        yield from lines
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if {m.get("id") for m in map(json.loads, out.getvalue().splitlines())} >= {1, 2, 3, 4}:
                break
            time.sleep(0.005)

    assert run(stdin(), out, FakePort(), err=io.StringIO(), selection_interval=0.01) == 0
    got = {m["id"]: m for m in map(json.loads, out.getvalue().splitlines()) if "id" in m}
    assert [got[i]["error"]["code"] for i in (1, 2, 3)] == [-32600] * 3
    assert "result" in got[4]


def test_link_cli_serves_stdio_and_exits_on_eof(tmp_path):
    env = {**os.environ, "EMSOLVER_KICAD_TOKEN": TOKEN}
    with subprocess.Popen([sys.executable, "-m", "emsolver", "link"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, env=env) as p:
        try:
            def req(i, method, **params):
                p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n")
                p.stdin.flush()
                return json.loads(p.stdout.readline())

            assert req(1, "link.status")["result"] == {"state": "off", "unsupported": []}
            e = req(2, "link.connect", socket=f"ipc://{tmp_path}/no-kicad/api.sock")["error"]
            assert e["code"] == 2001 and e["message"].startswith("KiCad not reachable")
            assert req(3, "link.connect", socket="tcp://127.0.0.1:9")["error"]["code"] == -32602
            assert req(4, "link.select", uuids=["x"])["error"]["code"] == 2007
            t = time.monotonic()
            p.stdin.close()  # the app went away
            assert p.wait(timeout=10) == 0
            assert time.monotonic() - t < 1.5
            rest, log = p.stdout.read(), p.stderr.read()
            assert rest == "" and TOKEN not in log  # stdout carries only the protocol
        finally:
            if p.poll() is None:
                p.kill()


def test_kipy_is_not_imported_by_the_engine():
    """`import emsolver`, the CLI and `emsolver serve` never load kipy (a link failure never blocks solving)."""
    code = (
        "import io, json, sys\n"
        "import emsolver, emsolver.cli, emsolver.rpc, emsolver.jsonrpc, emsolver.link.server, emsolver.link.kipy_port\n"
        "from emsolver.rpc import serve\n"
        "out = io.StringIO()\n"
        "serve(io.StringIO(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'engine.version'}) + '\\n'), out)\n"
        "assert json.loads(out.getvalue())['result']['version'], out.getvalue()\n"
        "assert 'kipy' not in sys.modules and 'pynng' not in sys.modules, 'kipy was imported'\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True, cwd=ROOT)


def test_writes_from_threads_never_interleave():
    class SlowOut:
        def __init__(self):
            self.chunks: list[str] = []

        def write(self, s):
            for i in range(0, len(s), 7):  # a write in pieces, yielding between them
                self.chunks.append(s[i:i + 7])
                time.sleep(0)

        def flush(self):
            pass

    out = SlowOut()
    srv = LinkServer(FakePort(), out, err=io.StringIO(), env={})
    items = [{"kind": "via", "uuid": f"u{i}", "net": "GND", "ref": "", "layer": ""} for i in range(5)]

    def spam(n):
        for _ in range(10):
            srv.notify("link.selection", {"items": items, "n": n})

    threads = [threading.Thread(target=spam, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    srv.close()
    lines = "".join(out.chunks).splitlines()
    assert len(lines) == 40 and all(json.loads(line)["params"]["items"] == items for line in lines)


# ---- the KiCad adapter's error mapping --------------------------------------------------------------------------------

def test_kipy_port_maps_kicad_errors():
    import pynng
    from emsolver.link.kipy_port import KipyPort
    from kipy.errors import ApiError
    from kipy.errors import ConnectionError as KipyConnectionError
    from kipy.proto.common import ApiStatusCode
    from kipy.proto.common.types import DocumentSpecifier

    logs: list[str] = []
    kp = KipyPort(log=logs.append)
    kp._kicad, kp._secrets, kp._timeout_ms = object(), [TOKEN], 3000

    def code_of(exc: BaseException) -> tuple[int, str]:
        def fn():
            raise exc

        with pytest.raises(PortError) as e:
            kp._call("select", fn)
        return e.value.code, e.value.message

    assert code_of(ApiError("x", code=ApiStatusCode.AS_UNHANDLED))[0] == 2003
    assert code_of(ApiError("x", code=ApiStatusCode.AS_UNIMPLEMENTED))[0] == 2003
    assert code_of(ApiError("x", code=ApiStatusCode.AS_BUSY))[0] == 2006
    assert code_of(ApiError("x", code=ApiStatusCode.AS_NOT_READY))[0] == 2006
    assert code_of(ApiError("x", code=ApiStatusCode.AS_TOKEN_MISMATCH))[0] == 2001
    assert code_of(KipyConnectionError("Failed to connect to KiCad: Connection refused"))[0] == 2001

    def timed_out():
        try:
            raise pynng.exceptions.Timeout("Timed out", 5)
        except pynng.exceptions.Timeout:
            raise KipyConnectionError("Error receiving reply from KiCad: Timed out") from None

    with pytest.raises(PortError) as e:
        kp._call("select", timed_out)
    assert (e.value.code, e.value.message) == (2006, "KiCad busy: no answer within 3000 ms")
    code, message = code_of(ValueError(f"something odd {TOKEN}"))  # anything else: treated as lost, and logged
    assert code == 2001 and TOKEN not in message
    assert logs and "ValueError" in logs[-1] and not any(TOKEN in line for line in logs)

    # KiCad answers "no handler" for a board that is no longer open: that is 2004, not "unsupported"
    doc = DocumentSpecifier(board_filename="demo.kicad_pcb")

    class Board:
        document = doc

        def get_selection(self, types=None):
            raise ApiError("no handler available", code=ApiStatusCode.AS_UNHANDLED)

    class KiCad:
        def __init__(self):
            self.open_docs: list = []

        def get_open_documents(self, doc_type):
            return self.open_docs

    kp._kicad, kp._board = KiCad(), Board()
    with pytest.raises(PortError) as e:
        kp.selection()
    assert e.value.code == 2004
    kp._kicad.open_docs, kp._board = [doc], Board()
    with pytest.raises(PortError) as e:
        kp.selection()
    assert e.value.code == 2003


# ---- the KiCad adapter against a local NNG Rep0 (the kipy internals it reads, and loss during a call) ---------------

def _rep0(tmp_path, handler, recv_timeout: int = 5000):
    """A Rep0 on a local ipc socket; `handler(sock, n)` runs for each request received. Returns (path, close)."""
    import pynng

    path = f"ipc://{tmp_path}/api.sock"
    sock = pynng.Rep0(listen=path, recv_timeout=recv_timeout)
    stop = threading.Event()

    def loop():
        n = 0
        while not stop.is_set():
            try:
                msg = sock.recv_msg()
            except pynng.exceptions.Timeout:  # no request yet (the client may still be starting): keep listening
                continue
            except pynng.exceptions.Closed:
                return
            n += 1
            handler(sock, n, msg)

    th = threading.Thread(target=loop, daemon=True)
    th.start()

    def close():
        stop.set()
        sock.close()

    return path, close


def _version_reply(request: bytes | None = None) -> bytes:
    """KiCad's answer: its version, or no open documents when the request is GetOpenDocuments."""
    from kipy.proto.common import ApiRequest, ApiResponse, ApiStatusCode
    from kipy.proto.common.commands import base_commands_pb2 as commands
    from kipy.proto.common.commands import editor_commands_pb2 as editor

    r = ApiResponse()
    r.status.status = ApiStatusCode.AS_OK
    if request is not None and b"GetOpenDocuments" in ApiRequest.FromString(request).message.type_url.encode():
        r.message.Pack(editor.GetOpenDocumentsResponse())
        return r.SerializeToString()
    v = commands.GetVersionResponse()
    v.version.major, v.version.minor, v.version.patch, v.version.full_version = 10, 0, 9, "10.0.9"
    r.message.Pack(v)
    return r.SerializeToString()


def test_the_fake_kicad_still_answers_after_a_quiet_spell(tmp_path):
    """A slow start (a cold CI runner importing numpy, scipy and kipy) must not make the fake KiCad stop answering."""
    from emsolver.link.kipy_port import KipyPort

    path, close = _rep0(tmp_path, lambda s, n, m: s.send(_version_reply()), recv_timeout=100)
    time.sleep(0.3)  # longer than the Rep0's receive timeout, with no request
    kp = KipyPort()
    try:
        kp.connect(path, "", 1000)
        assert kp.version() == (10, 0, 9, "10.0.9")
    finally:
        kp.close()
        close()


def test_kipy_internals_the_adapter_reads_exist(tmp_path):
    from emsolver.link.kipy_port import KipyPort

    path, close = _rep0(tmp_path, lambda s, n, m: s.send(_version_reply()))
    kp = KipyPort()
    try:
        kp.connect(path, "", 1000)
        conn = kp._kicad._client._conn
        assert kp._kicad._client.connected is True
        assert len(conn.pipes) == 1 and callable(conn.add_post_pipe_remove_cb) and callable(conn.close)
        assert kp.version() == (10, 0, 9, "10.0.9")
    finally:
        kp.close()
        close()


def test_missing_kipy_internal_is_2001_at_connect():
    from emsolver.link.kipy_port import KipyPort

    kp = KipyPort()
    for conn in (None, type("Conn", (), {"close": lambda self: None, "pipes": []})()):  # no connection / no callbacks
        kp._kicad = type("K", (), {"_client": type("C", (), {"_conn": conn})()})()
        with pytest.raises(PortError) as e:
            kp._close_on_peer_loss()
        assert e.value.code == 2001 and "kicad-python" in e.value.message


def test_our_own_close_starts_no_peer_lost_thread(tmp_path, monkeypatch):
    """close() removes the pipe, which fires the pipe-remove callback: that must not start a second close() on a
    daemon thread (it can still be inside nng_socket_close when the interpreter exits: nng panics)."""
    from emsolver.link.kipy_port import KipyPort

    started: list[threading.Thread] = []
    real_start = threading.Thread.start

    def recording_start(self, *a, **kw):
        started.append(self)
        return real_start(self, *a, **kw)

    path, close = _rep0(tmp_path, lambda s, n, m: s.send(_version_reply()))
    kp = KipyPort()
    try:
        kp.connect(path, "", 1000)
        monkeypatch.setattr(threading.Thread, "start", recording_start)
        kp.close()
        time.sleep(0.2)
        assert [t.name for t in started if t.name == "link-peer-lost"] == []
        assert not [t for t in threading.enumerate() if t.name == "link-peer-lost"]
    finally:
        monkeypatch.undo()
        close()


def _conn_of(kp):
    return kp._kicad._client._conn


def _record_thread_starts(monkeypatch) -> list[threading.Thread]:
    started: list[threading.Thread] = []
    real_start = threading.Thread.start

    def recording_start(self, *a, **kw):
        started.append(self)
        return real_start(self, *a, **kw)

    monkeypatch.setattr(threading.Thread, "start", recording_start)
    return started


def test_a_late_callback_of_the_old_connection_after_a_reconnect_starts_no_thread(tmp_path, monkeypatch):
    """The pipe-remove callback is bound to its connection: one nng delivers late, after connect() made a new
    connection, is not a peer loss of the new one and must not close the old (already closed) socket on a thread.
    Driven by hand (the late delivery cannot be timed): the internal method is called with the OLD conn."""
    from emsolver.link.kipy_port import KipyPort

    path, close = _rep0(tmp_path, lambda s, n, m: s.send(_version_reply()))
    kp = KipyPort()
    try:
        kp.connect(path, "", 1000)
        old = _conn_of(kp)
        kp.connect(path, "", 1000)  # close, then a new connection
        assert _conn_of(kp) is not old
        started = _record_thread_starts(monkeypatch)
        kp._peer_lost(old)
        time.sleep(0.1)
        assert [t.name for t in started if t.name == "link-peer-lost"] == []
        assert not [t for t in threading.enumerate() if t.name == "link-peer-lost"]
    finally:
        monkeypatch.undo()
        kp.close()
        close()


def test_a_callback_while_close_is_closing_the_socket_starts_no_thread_and_does_not_deadlock(tmp_path, monkeypatch):
    """nng may fire the callback synchronously inside conn.close() (same thread). close() holds no lock there."""
    from emsolver.link.kipy_port import KipyPort

    path, close = _rep0(tmp_path, lambda s, n, m: s.send(_version_reply()))
    kp = KipyPort()
    try:
        kp.connect(path, "", 1000)
        conn = _conn_of(kp)
        real_close = conn.close

        def close_with_callback():
            kp._peer_lost(conn)  # as nng's pipe-remove callback does, on this thread
            real_close()

        conn.close = close_with_callback
        started = _record_thread_starts(monkeypatch)
        t = time.monotonic()
        kp.close()
        assert time.monotonic() - t < 1.0
        assert [t.name for t in started if t.name == "link-peer-lost"] == []
    finally:
        monkeypatch.undo()
        close()


def test_a_peer_lost_thread_started_before_close_is_joined_by_close(tmp_path):
    from emsolver.link.kipy_port import KipyPort

    path, close = _rep0(tmp_path, lambda s, n, m: s.send(_version_reply()))
    kp = KipyPort()
    try:
        kp.connect(path, "", 1000)
        kp._peer_lost(_conn_of(kp))  # a real peer loss, by hand
        kp.close()
        assert not [t for t in threading.enumerate() if t.name == "link-peer-lost"]
    finally:
        close()


def test_a_reconnect_still_sees_the_new_peer_go_away_within_a_second(tmp_path):
    from emsolver.link.kipy_port import KipyPort

    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    path1, close1 = _rep0(tmp_path / "a", lambda s, n, m: s.send(_version_reply()))
    kp = KipyPort()
    try:
        kp.connect(path1, "", 3000)
        kp.close()
        close1()

        def handler(sock, n, msg):
            if n == 1:
                sock.send(_version_reply())
            else:  # the request is received, then KiCad dies before it answers
                threading.Timer(0.1, sock.close).start()

        path2, close2 = _rep0(tmp_path / "b", handler)
        try:
            kp.connect(path2, "", 3000)
            t = time.monotonic()
            with pytest.raises(PortError) as e:
                kp._call("poll", kp._kicad.get_version)
            assert e.value.code == 2001 and time.monotonic() - t < 1.0
        finally:
            close2()
    finally:
        kp.close()


def test_loss_during_a_call_in_flight_is_seen_within_a_second(tmp_path):
    from emsolver.link.kipy_port import KipyPort

    def handler(sock, n, msg):
        if n == 1:
            sock.send(_version_reply())
        else:  # the request is received, then KiCad dies before it answers
            threading.Timer(0.1, sock.close).start()

    path, close = _rep0(tmp_path, handler)
    kp = KipyPort()
    try:
        kp.connect(path, "", 3000)
        t = time.monotonic()
        with pytest.raises(PortError) as e:
            kp._call("poll", kp._kicad.get_version)
        took = time.monotonic() - t
        print(f"loss seen after {took:.2f} s")
        assert e.value.code == 2001 and took < 1.0
    finally:
        kp.close()
        close()


def test_a_call_that_is_never_answered_is_still_busy_2006(tmp_path):
    from emsolver.link.kipy_port import KipyPort

    path, close = _rep0(tmp_path, lambda s, n, m: s.send(_version_reply()) if n == 1 else None)
    kp = KipyPort()
    try:
        kp.connect(path, "", 300)
        with pytest.raises(PortError) as e:
            kp._call("poll", kp._kicad.get_version)
        assert e.value.code == 2006
    finally:
        kp.close()
        close()


# ---- UTF-8 stdio whatever the locale -----------------------------------------------------------------------------

def _run_cli(cmd: str, req: dict):
    env = {**os.environ, "PYTHONIOENCODING": "latin-1", "LC_ALL": "C", "LANG": "C", "PYTHONUTF8": "0"}
    env.pop("EMSOLVER_KICAD_TOKEN", None)
    r = subprocess.run([sys.executable, "-m", "emsolver", cmd], input=(json.dumps(req, ensure_ascii=False) + "\n").encode(),
                       capture_output=True, env=env, timeout=30)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    lines = [json.loads(line) for line in r.stdout.decode("utf-8").splitlines()]
    return next(m for m in lines if m.get("id") == 1), r.stderr  # the wire is UTF-8 whatever the locale


def test_serve_stdio_is_utf8_under_a_non_utf8_locale():
    req = {"jsonrpc": "2.0", "id": 1, "method": "dc.run", "params": {"board_id": "Zoë日本", "rail": {}}}
    reply, _ = _run_cli("serve", req)
    assert "Zoë" in reply["error"]["message"] and "日本" in reply["error"]["message"]


def test_link_stdio_is_utf8_under_a_non_utf8_locale(tmp_path):
    d = tmp_path / "Zoë日本"
    d.mkdir()
    path, close = _rep0(d, lambda s, n, m: s.send(_version_reply(m.bytes)))
    try:
        req = {"jsonrpc": "2.0", "id": 1, "method": "link.connect", "params": {"socket": path}}
        reply, _ = _run_cli("link", req)  # connects only if the socket path arrived undamaged
        assert "result" in reply, reply
    finally:
        close()


# ---- Task 7: snapshot, board hash, refill, net classes, stackup, markers --------------------------------------------

import hashlib  # noqa: E402

import zstandard  # noqa: E402
from emsolver.io.kicad import load_kicad_pcb  # noqa: E402
from fake_kicad import DEMO_NETCLASSES, DEMO_STACKUP, DEMO_TEXT, describe  # noqa: E402

COMMENTS_OFF_MSG = ("User.Comments is off on this board: enable it in Board Setup > Board Editor Layers, "
                    "then place the markers again")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_snapshot_writes_zst_not_rpc(link, tmp_path):
    k = link()
    k.connect()
    d = tmp_path / "snaps" / "deeper"  # created
    r = k.call("link.snapshot", dir=str(d))
    sha = _sha(DEMO_TEXT)
    assert set(r) == {"path", "sha256", "bytes", "ms"}
    assert r["sha256"] == sha and r["path"] == str(d / f"{sha[:16]}.kicad_pcb.zst")
    assert r["bytes"] == Path(r["path"]).stat().st_size
    assert zstandard.ZstdDecompressor().stream_reader(Path(r["path"]).open("rb")).read().decode("utf-8") == DEMO_TEXT
    assert "(kicad_pcb" not in k.out.getvalue() and "gr_text" not in k.out.getvalue()  # the text is not in the result
    assert [p.name for p in d.iterdir()] == [f"{sha[:16]}.kicad_pcb.zst"]  # no temp file left
    mtime = Path(r["path"]).stat().st_mtime_ns
    again = k.call("link.snapshot", dir=str(d))  # the same board: the file is reused, not rewritten
    assert again["path"] == r["path"] and again["sha256"] == sha and Path(r["path"]).stat().st_mtime_ns == mtime
    assert [p.name for p in d.iterdir()] == [f"{sha[:16]}.kicad_pcb.zst"]


def test_snapshot_loads_in_the_engine_with_the_same_hash(link, tmp_path):
    board = (ROOT / "examples" / "demo-kicad10" / "demo.kicad_pcb").read_text(encoding="utf-8")
    k = link()
    k.port.text = board
    k.connect()
    r = k.call("link.snapshot", dir=str(tmp_path))
    assert load_kicad_pcb(Path(r["path"])).sha256 == r["sha256"] == _sha(board)


def test_snapshot_params_and_refusals(link, tmp_path):
    k = link()
    assert k.call_err("link.snapshot", dir=str(tmp_path))["code"] == 2007
    k.connect()
    for params in ({}, {"dir": 5}, {"dir": ""}, {"dir": "relative/dir"}, {"dir": "snaps"}):
        assert k.call_err("link.snapshot", **params)["code"] == -32602
    assert not (tmp_path / "relative").exists()
    blocker = tmp_path / "file"
    blocker.write_text("x")
    err = k.call_err("link.snapshot", dir=str(blocker / "sub"))  # a dir that cannot be made
    assert err["code"] == 1002 and str(blocker) in err["message"]
    k.port.fail_next(2004, "no board open in KiCad", method="board_text")
    assert k.call_err("link.snapshot", dir=str(tmp_path))["code"] == 2004


def test_board_hash_respects_duty_cycle(link, tmp_path):
    k = link()
    k.port.text_hook = lambda: setattr(k.clock, "t", k.clock.t + 1.0)  # the hash takes 1 s
    k.connect()
    first = k.call("link.board_hash")
    assert first == {"sha256": _sha(DEMO_TEXT), "ms": 1000, "fresh": True}
    assert k.port.calls.count("board_text") == 1
    for dt in (0.5, 4.0, 4.0):  # 8.5 s after: inside max(2 s, 10 x 1 s)
        k.clock.t += dt
        assert k.call("link.board_hash") == {**first, "fresh": False}
    assert k.port.calls.count("board_text") == 1
    k.port.text = DEMO_TEXT + "; edited\n"
    k.clock.t += 2.0  # 10.5 s after the first
    r = k.call("link.board_hash")
    assert r["fresh"] is True and r["sha256"] == _sha(DEMO_TEXT + "; edited\n")
    assert k.port.calls.count("board_text") == 2


def test_board_hash_floor_is_two_seconds(link):
    k = link()
    k.connect()  # the fake hashes in no time: the floor of 2 s applies
    assert k.call("link.board_hash")["fresh"] is True
    k.clock.t += 1.9
    assert k.call("link.board_hash")["fresh"] is False
    k.clock.t += 0.2
    assert k.call("link.board_hash")["fresh"] is True


def test_snapshot_refreshes_the_cached_hash(link, tmp_path):
    k = link()
    k.connect()
    snap = k.call("link.snapshot", dir=str(tmp_path))
    n = k.port.calls.count("board_text")
    r = k.call("link.board_hash")
    assert r["sha256"] == snap["sha256"] and r["fresh"] is False and k.port.calls.count("board_text") == n


def test_board_hash_is_dropped_when_the_link_or_board_changes(link):
    k = link()
    k.connect()
    k.call("link.board_hash")
    k.port.set_board(BoardDoc(name="other.kicad_pcb", path="/work/other.kicad_pcb", project_dir="/work"))
    k.tick(1.0)  # the document poll sees another board
    assert k.call("link.board_hash")["fresh"] is True


def test_refill_reports_time(link):
    k = link()
    k.port.refill_hook = lambda: setattr(k.clock, "t", k.clock.t + 0.5)
    k.connect()
    assert k.call("link.refill") == {"ms": 500}
    assert k.port.refills == 1
    k.port.fail_next(2006, "KiCad busy: no answer within 60000 ms", method="refill")
    assert k.call_err("link.refill") == {"code": 2006, "message": "KiCad busy: no answer within 60000 ms"}


def test_netclasses_and_stackup_pass_through(link):
    k = link()
    assert k.call_err("link.netclasses")["code"] == 2007 and k.call_err("link.stackup")["code"] == 2007
    k.connect()
    assert k.call("link.netclasses") == {"classes": DEMO_NETCLASSES}
    assert k.call("link.stackup") == {"layers": DEMO_STACKUP}


def test_unsupported_new_features_are_2003_and_listed(link):
    k = link()
    k.connect()
    k.port.fail_next(2003, "not supported by this KiCad: refill", method="refill")
    assert k.call_err("link.refill")["code"] == 2003
    assert k.call("link.status")["unsupported"] == ["refill"]
    assert k.call_err("link.refill") == {"code": 2003, "message": "not supported by this KiCad: refill"}
    n = k.port.calls.count("refill")
    assert k.call_err("link.refill")["code"] == 2003 and k.port.calls.count("refill") == n  # refused without a call


def _mk(label="CopperEM hotspot 1", at=(10.0, 20.0), **kw):
    return {"label": label, "at_mm": list(at), **kw}


def test_markers_refuse_when_comments_layer_off(link):
    k = link()
    k.port.cmts_on = False
    k.connect()
    assert k.call_err("link.markers.place", markers=[_mk()]) == {"code": 2005, "message": COMMENTS_OFF_MSG}
    assert k.port.commits == [] and k.port.marker_items == []
    assert "place_markers" not in k.port.calls  # nothing tried, and the layer is never enabled


def test_markers_place_in_one_commit_and_replace_previous_group(link):
    k = link()
    k.connect()
    assert k.call("link.markers.place", markers=[_mk(), _mk("CopperEM hotspot 2", (30, 5), r_mm=2.0)]) == {"placed": 2}
    assert k.port.commits == ["begin", "push"]
    assert len(k.port.marker_items) == 4 and len(k.port.groups) == 1
    assert "circle r=1.5 at=(10.0, 20.0)" in k.port.marker_items[0][1]  # default radius
    assert "circle r=2.0" in k.port.marker_items[2][1]
    assert k.call("link.markers.place", markers=[_mk("CopperEM only", (1, 2))]) == {"placed": 1}
    assert len(k.port.marker_items) == 2 and len(k.port.groups) == 1  # the earlier ones are gone
    assert k.call("link.markers.place", markers=[]) == {"placed": 0}  # an empty list replaces with nothing
    assert k.port.marker_items == [] and k.port.groups == []


def test_marker_labels_are_prefixed(link):
    k = link()
    k.connect()
    k.call("link.markers.place", markers=[_mk("IR hotspot"), _mk("CopperEM already"), _mk("CopperEMx not a prefix")])
    texts = [w for _, w in k.port.marker_items if w.startswith("text ")]
    assert texts == ["text CopperEM IR hotspot", "text CopperEM already", "text CopperEM CopperEMx not a prefix"]


def test_marker_params_are_validated(link):
    k = link()
    k.connect()
    bad = [
        {}, {"markers": "x"}, {"markers": [5]}, {"markers": [_mk()] * 501},
        {"markers": [{"at_mm": [1, 2]}]}, {"markers": [_mk(label=5)]}, {"markers": [_mk(label="x" * 201)]},
        {"markers": [{"label": "a"}]}, {"markers": [_mk(at=(1,))]}, {"markers": [_mk(at=(1, 2, 3))]},
        {"markers": [_mk(at=("1", 2))]}, {"markers": [_mk(at=(float("nan"), 2))]},
        {"markers": [_mk(at=(1, float("inf")))]}, {"markers": [_mk(at=(True, 2))]}, {"markers": [{**_mk(), "at_mm": "ab"}]},
        {"markers": [_mk(r_mm=0)]}, {"markers": [_mk(r_mm=-1)]}, {"markers": [_mk(r_mm=50.1)]},
        {"markers": [_mk(r_mm="2")]}, {"markers": [_mk(r_mm=float("nan"))]}, {"markers": [_mk(r_mm=True)]},
    ]
    for params in bad:
        assert k.call_err("link.markers.place", **params)["code"] == -32602, params
    assert k.port.commits == [] and k.port.marker_items == []
    assert k.call("link.markers.place", markers=[_mk("x" * 200, r_mm=50)] * 500) == {"placed": 500}  # the limits themselves


def test_clear_markers_removes_group(link):
    k = link()
    k.connect()
    assert k.call("link.markers.clear") == {"removed": 0}  # no group: no commit
    assert k.port.commits == []
    k.call("link.markers.place", markers=[_mk(), _mk("CopperEM b", (3, 4))])
    k.port.commits.clear()
    assert k.call("link.markers.clear") == {"removed": 4}
    assert k.port.commits == ["begin", "push"] and k.port.marker_items == [] and k.port.groups == []
    assert k.port.foreign_edits == []  # the user's note on Cmts.User and the copper segment are untouched
    assert [describe(it) for it in k.port.kipy_board.items.values()] == ["text my note: check C12", "BoardSegment"]


def test_marker_calls_need_a_link(link):
    k = link()
    assert k.call_err("link.markers.place", markers=[])["code"] == 2007
    assert k.call_err("link.markers.clear")["code"] == 2007
    assert k.call_err("link.refill")["code"] == 2007 and k.call_err("link.board_hash")["code"] == 2007


def test_new_methods_share_the_kicad_lock(link):
    k = link()
    k.connect()
    seen = []
    k.port.refill_hook = lambda: seen.append(k.srv._lock.locked())
    k.port.text_hook = lambda: seen.append(k.srv._lock.locked())
    k.call("link.refill")
    k.call("link.board_hash")
    assert seen == [True, True]


def test_no_text_in_logs_or_notifications(link, tmp_path):
    k = link()
    k.connect()
    k.call("link.snapshot", dir=str(tmp_path))
    k.call("link.board_hash")
    assert "gr_text" not in k.out.getvalue() and "gr_text" not in k.err.getvalue()


def test_kipy_port_gives_board_text_and_refill_longer_timeouts():
    from emsolver.link.kipy_port import REFILL_TIMEOUT_MS, TEXT_TIMEOUT_MS, KipyPort

    assert (TEXT_TIMEOUT_MS, REFILL_TIMEOUT_MS) == (30000, 60000)
    seen = []

    class Conn:
        recv_timeout = send_timeout = 3000

    conn = Conn()
    kp = KipyPort()
    kp._kicad = type("K", (), {"_client": type("C", (), {"_conn": conn, "connected": True})()})()
    kp._timeout_ms = 3000
    assert kp._call("x", lambda: seen.append((conn.recv_timeout, conn.send_timeout)) or 1, timeout_ms=30000) == 1
    assert seen == [(30000, 30000)] and (conn.recv_timeout, conn.send_timeout) == (3000, 3000)  # restored

    def boom():
        raise ValueError("x")

    with pytest.raises(PortError):
        kp._call("x", boom, timeout_ms=60000)
    assert conn.recv_timeout == 3000  # restored after a failure too


def test_a_commit_that_fails_before_push_is_dropped():
    from emsolver.link.kipy_port import KipyPort

    class Board:
        def __init__(self, fail_push=False):
            self.log, self.fail_push = [], fail_push

        def begin_commit(self):
            self.log.append("begin")
            return "c1"

        def push_commit(self, commit, message):
            self.log.append(f"push {message}")
            if self.fail_push:
                raise ValueError("push failed")

        def drop_commit(self, commit):
            self.log.append(f"drop {commit}")

    kp = KipyPort()
    ok = Board()
    kp._in_commit(ok, lambda: ok.log.append("work"))
    assert ok.log == ["begin", "work", "push CopperEM: markers"]
    for b, work in ((Board(), lambda: (_ for _ in ()).throw(RuntimeError("boom"))), (Board(fail_push=True), lambda: None)):
        with pytest.raises((RuntimeError, ValueError)):
            kp._in_commit(b, work)
        assert b.log[0] == "begin" and b.log[-1] == "drop c1"


# ---- fix round 1, I1: the refill wait holds the KiCad lock for the budget at most -------------------------------

class _FakeTime:
    """kipy_port's `time` on a fake clock: sleep advances it and nothing waits."""

    def __init__(self):
        self.t = 0.0

    def monotonic(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


def _kipy_timeout(clock, conn):
    """What kipy raises when KiCad does not answer: the socket's recv timeout passes first."""
    import pynng
    from kipy.errors import ConnectionError as KipyConnectionError

    clock.t += conn.recv_timeout / 1000
    try:
        raise pynng.exceptions.Timeout("Timed out", 5)
    except pynng.exceptions.Timeout:
        raise KipyConnectionError("Error receiving reply from KiCad: Timed out") from None


def _kipy_busy():
    from kipy.errors import ApiError
    from kipy.proto.common import ApiStatusCode

    raise ApiError("KiCad returned error: busy", raw_message="busy", code=ApiStatusCode.AS_BUSY)


def _refill_port(monkeypatch, ping, refill="answers", refill_takes=0.0):
    """A KipyPort on a fake KiCad and a fake clock. RefillZones answers after `refill_takes` s (or is never answered:
    refill="hangs"); each Ping runs `ping(n, clock, conn)` (n counts from 1)."""
    from types import SimpleNamespace

    from emsolver.link import kipy_port

    clock = _FakeTime()
    monkeypatch.setattr(kipy_port, "time", clock)
    conn = SimpleNamespace(recv_timeout=3000, send_timeout=3000, pipes=[object()], waits=[])

    class Board:
        document = "doc"

        def __init__(self):
            self.refills: list[bool] = []

        def refill_zones(self, block=True):
            self.refills.append(block)
            if refill == "hangs":
                _kipy_timeout(clock, conn)
            clock.t += refill_takes

    class KiCad:
        _client = SimpleNamespace(_conn=conn, connected=True)

        def __init__(self):
            self.pings = 0

        def ping(self):
            self.pings += 1
            conn.waits.append(conn.recv_timeout)
            ping(self.pings, clock, conn)

        def get_open_documents(self, doc_type):
            return ["doc"]

    kp = kipy_port.KipyPort()
    kp._kicad, kp._board, kp._timeout_ms = KiCad(), Board(), 3000
    return kp, clock, conn


def test_kipy_refill_waits_while_kicad_answers_busy(monkeypatch):
    kp, clock, conn = _refill_port(monkeypatch, lambda n, clock, conn: _kipy_busy() if n <= 3 else None)
    kp.refill()
    assert kp._board.refills == [False] and kp._kicad.pings == 4  # busy three times, then the fill is done
    assert clock.t < 2.0
    assert (conn.recv_timeout, conn.send_timeout) == (3000, 3000)  # the socket's own timeout is back


def _busy_then_silent(n, clock, conn):
    if clock.t < 59.7:
        _kipy_busy()
    _kipy_timeout(clock, conn)


@pytest.mark.parametrize("refill, refill_takes, ping", [
    ("answers", 0.0, lambda n, clock, conn: _kipy_busy()),  # busy for ever
    ("answers", 0.0, _busy_then_silent),  # busy until just before the deadline, then no answer at all
    ("answers", 59.9, lambda n, clock, conn: _kipy_timeout(clock, conn)),  # RefillZones itself took most of it
    ("answers", 30.0, lambda n, clock, conn: _kipy_timeout(clock, conn)),
    ("hangs", 0.0, lambda n, clock, conn: None),  # RefillZones is never answered
], ids=["busy", "busy-then-silent", "slow-refill-then-silent", "half-then-silent", "refill-unanswered"])
def test_kipy_refill_holds_kicad_for_the_budget_at_most(monkeypatch, refill, refill_takes, ping):
    from emsolver.link.kipy_port import REFILL_TIMEOUT_MS

    kp, clock, conn = _refill_port(monkeypatch, ping, refill, refill_takes)
    with pytest.raises(PortError) as e:
        kp.refill()
    print(f"gave up after {clock.t:.2f} s (fake clock), ping timeouts {conn.waits[-3:]}")
    assert e.value.code == 2006
    assert clock.t <= REFILL_TIMEOUT_MS / 1000 + 1.0  # the budget, plus one short ping at most
    assert (conn.recv_timeout, conn.send_timeout) == (3000, 3000)


def test_kipy_refill_with_kicad_gone_is_2001(monkeypatch):
    import pynng
    from kipy.errors import ConnectionError as KipyConnectionError

    def closed(n, clock, conn):
        try:
            raise pynng.exceptions.Closed("Object closed", 7)
        except pynng.exceptions.Closed:
            raise KipyConnectionError("Error receiving reply from KiCad: Object closed") from None

    kp, _, _ = _refill_port(monkeypatch, lambda n, clock, conn: _kipy_busy() if n == 1 else closed(n, clock, conn))
    with pytest.raises(PortError) as e:
        kp.refill()
    assert e.value.code == 2001 and kp._kicad.pings == 2


# ---- fix round 1, I2 I3 I5: only identified markers are ever removed, and none is left that clear cannot find -----
# KipyPort's marker code on FakeKipyBoard: real kipy items, every edit recorded, and deleting a group deletes its
# members (the worst case), so a test fails when anything but a marker is removed.

from emsolver.link.port import MARKER_GROUP, Marker  # noqa: E402
from fake_kicad import (  # noqa: E402
    FakeKipyBoard,
    kipy_circle,
    kipy_marker,
    kipy_port_on,
    kipy_segment,
    kipy_text,
    user_items,
)


def _groups(board) -> list:
    return [g for g in board.items.values() if type(g).__name__ == "Group"]


def _members(board, group) -> set[str]:
    return {i.value for i in board.items[group.id.value].proto.items}


def _mine(board) -> list:
    """The items the link created that are still on the board, groups aside."""
    ids = {it.id.value for it in board.created}
    return [it for i, it in board.items.items() if i in ids and type(it).__name__ != "Group"]


def _on(board, *items) -> bool:
    return all(it.id.value in board.items for it in items)


def test_a_user_text_drawn_into_the_marker_group_survives_place_and_clear():
    board, logs = FakeKipyBoard(), []
    kp = kipy_port_on(board, logs.append)
    assert kp.place_markers([Marker("CopperEM a", 10, 20), Marker("CopperEM b", 30, 5)]) == 2
    (group,) = _groups(board)
    note = board.enter_group(group, kipy_text("check this", (11, 21)))  # drawn while the group was entered in KiCad
    own = board.enter_group(group, kipy_text("CopperEM my own text", (40, 40)))  # the prefix, but no circle for it
    assert kp.place_markers([Marker("CopperEM c", 1, 2)]) == 1
    assert _on(board, note, own, group)  # the group holds items that are not markers: it stays, with them
    assert _members(board, group) == {note.id.value, own.id.value}  # only its two markers went
    assert any("left alone" in line and group.id.value in line for line in logs)
    assert [describe(it) for it in _mine(board)] == ["circle r=1.5 at=(1.0, 2.0)", "text CopperEM c"]
    assert kp.clear_markers() == 2
    assert _on(board, note, own, group) and _mine(board) == []
    assert board.foreign_edits() == []


def test_other_layers_and_a_users_own_group_of_that_name_survive():
    board = FakeKipyBoard()
    kp = kipy_port_on(board)
    kp.place_markers([Marker("CopperEM a", 10, 20)])
    (group,) = _groups(board)
    line = board.enter_group(group, kipy_segment((0, 0), (1, 1), "Dwgs.User"))
    copper = board.enter_group(group, kipy_segment((0, 0), (1, 0), "F.Cu"))
    users = [board.add(kipy_circle((70, 70), 3.0)), board.add(kipy_text("CopperEM keep-out", (80, 80)))]
    theirs = board.add_group(MARKER_GROUP, users)  # the user's own group with that name
    kp.place_markers([Marker("CopperEM b", 5, 5)])
    assert _on(board, line, copper, group, theirs, *users)
    assert kp.clear_markers() == 2
    assert _on(board, line, copper, group, theirs, *users) and _mine(board) == []
    assert _members(board, theirs) == {u.id.value for u in users}
    empty = board.add_group(MARKER_GROUP, [])  # members not reported (or none): not known to hold only markers
    kp.place_markers([Marker("CopperEM c", 6, 6)])
    assert kp.clear_markers() == 2
    assert _on(board, empty, line, copper, group, theirs, *users)
    assert board.foreign_edits() == []


def test_an_item_added_meanwhile_is_not_grouped_or_removed():
    board = FakeKipyBoard()
    kp = kipy_port_on(board)
    meanwhile: list = []

    def user_draws():  # between the commit and the group step, the user (or another client) adds to Cmts.User
        board.after_push = None
        meanwhile.extend([board.add(kipy_text("user note", (12, 20))), board.add(kipy_circle((50, 50), 2.0))])

    board.after_push = user_draws
    assert kp.place_markers([Marker("CopperEM a", 10, 20)]) == 1
    (group,) = _groups(board)
    assert _members(board, group) == {it.id.value for it in _mine(board)} and len(_mine(board)) == 2
    assert kp.clear_markers() == 2
    assert _on(board, *meanwhile) and _mine(board) == [] and board.foreign_edits() == []


def test_clear_and_place_remove_ungrouped_markers_and_nothing_else():
    board = FakeKipyBoard()
    left_over = [board.add(it) for it in kipy_marker("CopperEM left over", (10, 10), 2.0)]  # its group was undone
    keep = [
        board.add(kipy_text("CopperEM text alone", (30, 30))),  # no circle drawn for it
        board.add(kipy_circle((60, 60), 1.5)),  # no text for it
        board.add(kipy_circle((90, 90), 1.5)),  # 10 µm off the layout of this text: not a marker
        board.add(kipy_text("CopperEM near", (90 + 1.5 + 0.5 + 0.010, 90))),
        board.add(kipy_circle((20, 40), 1.0)),  # a text without the prefix
        board.add(kipy_text("note", (21.5, 40))),
        *[board.add(kipy_circle((0, 0), 1.0, "Dwgs.User")), board.add(kipy_text("CopperEM x", (1.5, 0), "Dwgs.User"))],
    ]
    kp = kipy_port_on(board)
    assert kp.clear_markers() == 2
    assert not any(_on(board, it) for it in left_over) and _on(board, *keep)
    again = [board.add(it) for it in kipy_marker("CopperEM again", (5, 5))]
    kp.place_markers([Marker("CopperEM new", 0, 0)])  # replacing removes ungrouped markers too
    assert not any(_on(board, it) for it in again) and _on(board, *keep)
    assert [describe(it) for it in _mine(board)] == ["circle r=1.5 at=(0.0, 0.0)", "text CopperEM new"]
    removed = {r.id.value for r in board.removed if type(r).__name__ != "Group"}
    assert removed == {it.id.value for it in left_over + again}


@pytest.mark.parametrize("result, code", [("failed", 2003), ("silent", 2003), ("phantom", 2003), ("busy", 2006)])
def test_a_failed_group_step_removes_the_new_markers(result, code):
    board, logs = FakeKipyBoard(user_items()), []
    kp = kipy_port_on(board, logs.append)
    old = [board.add(it) for it in kipy_marker("CopperEM old", (40, 40))]
    before = set(board.items) - {it.id.value for it in old}
    board.group_result = result
    with pytest.raises(PortError) as e:
        kp.place_markers([Marker("CopperEM a", 10, 20), Marker("CopperEM b", 3, 4)])
    assert e.value.code == code, e.value.message  # a refused group is "not supported" (2003), never "lost" (2001)
    assert set(board.items) == before  # the new markers went again (the old ones were replaced): nothing ungrouped
    assert board.foreign_edits(markers=old) == [] and logs


def test_markers_a_failed_cleanup_leaves_are_found_by_clear():
    board = FakeKipyBoard()
    kp = kipy_port_on(board)
    board.group_result, board.fail_remove = "failed", 1  # no group, and removing the new markers again fails too
    with pytest.raises(PortError) as e:
        kp.place_markers([Marker("CopperEM a", 10, 20), Marker("CopperEM b", 3, 4)])
    assert e.value.code == 2003
    assert len(_mine(board)) == 4 and _groups(board) == []  # left on the board, ungrouped
    assert kp.clear_markers() == 4
    assert _mine(board) == []


def test_items_kicad_refuses_inside_the_commit_are_2003_and_the_commit_dropped():
    board = FakeKipyBoard(user_items())
    board.fail_create_in_commit = True
    kp = kipy_port_on(board)
    with pytest.raises(PortError) as e:
        kp.place_markers([Marker("CopperEM a", 10, 20)])
    assert e.value.code == 2003
    assert board.commits == ["begin", "drop"] and board.created == [] and board.removed == []


def test_a_refused_marker_group_turns_markers_off_but_keeps_the_link(link):
    k = link()
    k.connect()
    k.port.kipy_board.group_result = "failed"
    assert k.call_err("link.markers.place", markers=[_mk()])["code"] == 2003
    status = k.call("link.status")
    assert status["state"] == "linked" and status["unsupported"] == ["markers"]
    assert k.port.marker_items == [] and k.port.foreign_edits == []


def test_marker_items_have_explicit_attributes():
    from kipy.proto.common.types import (
        GraphicFillType,
        HorizontalAlignment,
        StrokeLineStyle,
        VerticalAlignment,
    )

    board = FakeKipyBoard()
    kipy_port_on(board).place_markers([Marker("CopperEM a", 10, 20, 2.0)])
    circle, text = _mine(board)
    stroke = circle.attributes.stroke
    assert (stroke.width, stroke.style) == (150_000, StrokeLineStyle.SLS_SOLID)
    assert circle.attributes.fill.proto.fill_type == GraphicFillType.GFT_UNFILLED
    assert (circle.center.x, circle.center.y, round(circle.radius())) == (10_000_000, 20_000_000, 2_000_000)
    a = text.attributes
    assert (a.size.x, a.size.y, a.stroke_width, a.line_spacing) == (1_000_000, 1_000_000, 150_000, 1.0)
    assert (a.horizontal_alignment, a.vertical_alignment) == (HorizontalAlignment.HA_LEFT, VerticalAlignment.VA_CENTER)
    assert (text.position.x, text.position.y) == (12_500_000, 20_000_000)  # 0.5 mm right of the circle


# ---- final review: selection types filter, tolerant mapping, net selection timeout, client name ---------------------

def _sel_items():
    """Real kipy 0.9.3 items of each kind the link maps."""
    from kipy.board_types import ArcTrack, FootprintInstance, Net, Pad, Track, Via, Zone
    from kipy.proto.board.board_types_pb2 import BoardLayer, ZoneType

    def item(cls, uid, net=None, **kw):
        it = cls()
        it.proto.id.value = uid
        if net is not None:
            it.net = Net(name=net)
        for key, v in kw.items():
            setattr(it, key, v)
        return it

    fp = item(FootprintInstance, "fp-u1", layer=BoardLayer.BL_F_Cu)
    fp.reference_field.text.value = "U1"
    return [fp, item(Pad, "pad-1", "GND"), item(Track, "trk-1", "+3V3", layer=BoardLayer.BL_F_Cu),
            item(ArcTrack, "arc-1", "+3V3", layer=BoardLayer.BL_B_Cu), item(Via, "via-1", "GND"),
            item(Zone, "zone-1", "GND", layers=[BoardLayer.BL_In1_Cu], type=ZoneType.ZT_COPPER)]


SEL_KINDS = [("footprint", "fp-u1"), ("pad", "pad-1"), ("track", "trk-1"), ("arc", "arc-1"), ("via", "via-1"),
             ("zone", "zone-1")]


class _Unmappable:
    """A selected item the link cannot map (what kipy gives for a type it half knows): reading it raises."""

    @property
    def id(self):
        raise AttributeError("no id on this item")


def test_kipy_selection_asks_kicad_only_for_the_types_the_link_maps():
    from emsolver.link.kipy_port import KipyPort
    from kipy.proto.common.types import KiCadObjectType as T

    asked = []

    class Board:
        document = "doc"

        def get_selection(self, types=None):
            asked.append(list(types))
            return _sel_items()

    kp = KipyPort(log=lambda line: None)
    kp._kicad, kp._board = object(), Board()
    assert [(i.kind, i.uuid) for i in kp.selection()] == SEL_KINDS
    assert asked == [[T.KOT_PCB_FOOTPRINT, T.KOT_PCB_PAD, T.KOT_PCB_TRACE, T.KOT_PCB_ARC, T.KOT_PCB_VIA,
                      T.KOT_PCB_ZONE]]


def test_selection_with_an_unmappable_item_stays_linked_and_reports_the_rest(link):
    """M3: an item the link cannot map is skipped (logged once, by its type name only), never a lost link."""
    from emsolver.link.kipy_port import KipyPort

    logs: list[str] = []

    class Board:
        document = "doc"

        def get_selection(self, types=None):
            return [_Unmappable(), *_sel_items()]

    kp = KipyPort(log=logs.append)
    kp._kicad, kp._board = object(), Board()
    assert [(i.kind, i.uuid) for i in kp.selection()] == SEL_KINDS
    assert [(i.kind, i.uuid) for i in kp.selection()] == SEL_KINDS
    assert logs == ["link: a selected _Unmappable was skipped: the link cannot read it"]  # once, the type name only

    # the same through the link server: still linked, and the mappable items are the selection it reports
    class Port(FakePort):
        def selection(self):
            self.calls.append("selection")
            return kp.selection()

    k = link(Port())
    k.connect()
    k.tick()
    assert k.call("link.status")["state"] == "linked"
    assert k.take("link.state") == []


def test_kipy_selection_reads_items_one_by_one_when_kipy_cannot_unwrap_one():
    """KiCad ignoring the types filter (an item type kipy 0.9.3 has no wrapper for): kipy's get_selection raises while
    unwrapping; the link then reads the same selection itself and unwraps item by item, skipping what it cannot."""
    from emsolver.link.kipy_port import KipyPort
    from kipy.proto.common.commands import editor_commands_pb2 as editor
    from kipy.proto.common.types import KiCadObjectType as T

    logs: list[str] = []
    sent = []
    items = _sel_items()

    class Client:
        def send(self, cmd, response_type):
            sent.append(cmd)
            assert response_type is editor.SelectionResponse
            r = editor.SelectionResponse()
            r.items.add().Pack(items[2].proto)
            odd = r.items.add()
            odd.type_url = "type.googleapis.com/kiapi.board.types.Mystery"
            r.items.add().Pack(items[4].proto)
            return r

    class Board:
        document = editor.GetOpenDocumentsResponse().documents.add()

        def get_selection(self, types=None):
            raise NotImplementedError("Missing type mapping for type.googleapis.com/kiapi.board.types.Mystery, "
                                      "can't unpack it")

    class KiCad:
        _client = Client()

    kp = KipyPort(log=logs.append)
    kp._kicad, kp._board = KiCad(), Board()
    for _ in range(2):
        assert [(i.kind, i.uuid) for i in kp.selection()] == [("track", "trk-1"), ("via", "via-1")]
    assert list(sent[0].types) == [T.KOT_PCB_FOOTPRINT, T.KOT_PCB_PAD, T.KOT_PCB_TRACE, T.KOT_PCB_ARC, T.KOT_PCB_VIA,
                                   T.KOT_PCB_ZONE]
    assert logs == ["link: a selected Mystery was skipped: the link cannot read it"]


def test_selecting_a_net_uses_the_long_timeout_for_its_fetch_and_the_selection():
    """M4: a net of thousands of items (GND) is fetched and selected under SELECT_TIMEOUT_MS, not the 3 s default."""
    from types import SimpleNamespace

    from emsolver.link import kipy_port

    conn = SimpleNamespace(recv_timeout=3000, send_timeout=3000, pipes=[object()])
    seen: list[tuple[str, int, int]] = []
    copper = [it for it in _sel_items() if it.proto.id.value in ("trk-1", "arc-1", "via-1")]

    class Board:
        document = "doc"

        def get_items(self, types):
            seen.append(("get_items", conn.recv_timeout, conn.send_timeout))
            return copper

        def get_zones(self):
            seen.append(("get_zones", conn.recv_timeout, conn.send_timeout))
            return []

        def clear_selection(self):
            seen.append(("clear_selection", conn.recv_timeout, conn.send_timeout))

        def add_to_selection(self, items):
            seen.append(("add_to_selection", conn.recv_timeout, conn.send_timeout))
            return items

    class KiCad:
        _client = SimpleNamespace(_conn=conn, connected=True)

    kp = kipy_port.KipyPort()
    kp._kicad, kp._board, kp._timeout_ms = KiCad(), Board(), 3000
    assert kipy_port.SELECT_TIMEOUT_MS == 30000
    assert kp.select(["fp-u1"], [], ["+3V3"]) == 3
    long = kipy_port.SELECT_TIMEOUT_MS
    assert seen == [("get_items", long, long), ("clear_selection", long, long), ("add_to_selection", long, long)]
    assert (conn.recv_timeout, conn.send_timeout) == (3000, 3000)  # restored afterwards
    seen.clear()
    assert kp.select(["fp-u1"], [], []) == 1  # uuids only: no net fetch, the default timeout
    assert seen == [("clear_selection", 3000, 3000), ("add_to_selection", 3000, 3000)]


def test_each_connection_has_its_own_client_name(monkeypatch):
    """A commit KiCad still holds for a lost connection belongs to that connection's client name, so the next
    connection (a new name) can open its own: markers work again without restarting KiCad."""
    from emsolver.link import kipy_port

    names: list[str] = []

    class KiCad:
        def __init__(self, socket_path, client_name, kicad_token, timeout_ms):
            names.append(client_name)

        def get_version(self):
            raise kipy_port._kipy().KipyConnectionError("Failed to connect to KiCad: Connection refused")

    monkeypatch.setattr(kipy_port._kipy(), "KiCad", KiCad)
    kp = kipy_port.KipyPort(log=lambda line: None)
    for _ in range(3):
        with pytest.raises(PortError):
            kp.connect(SOCK, "", 1000)
    other = kipy_port.KipyPort(log=lambda line: None)
    with pytest.raises(PortError):
        other.connect(SOCK, "", 1000)
    pid = os.getpid()
    assert all(n.startswith(f"CopperEM-{pid}-") for n in names), names
    assert len(set(names)) == 4
