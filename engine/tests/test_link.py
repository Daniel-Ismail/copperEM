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
    k = link()
    r = k.call("link.connect", socket=SOCK, token="t0k")
    assert r == {"kicad_version": "10.0.9", "api_version": "10.0.8", "board": DEMO}
    assert k.port.connects == [(SOCK, "t0k", 3000)]
    assert k.take("link.state") == [{"state": "linked", "kicad_version": "10.0.9", "board": DEMO}]
    assert k.call("link.status") == {"state": "linked", "kicad_version": "10.0.9", "board": DEMO, "unsupported": []}


def test_connect_takes_only_a_local_kicad_socket(link):
    k = link()
    for params in ({"socket": "tcp://10.0.0.7:5555"}, {"socket": ""}, {}, {"socket": 5}, {"socket": SOCK, "token": 7}):
        assert k.call_err("link.connect", **params)["code"] == -32602
    assert k.port.connects == []  # nothing was dialled
    assert k.call("link.status") == {"state": "off", "unsupported": []}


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
    srv = LinkServer(port, out, err=err, env={"EMSOLVER_KICAD_TOKEN": TOKEN}, selection_interval=0.01,
                     document_interval=0.02, reconnect_interval=0.05, echo_window=0.05)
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
        port.fail_next(2001, f"no KiCad {token2}", method="connect")
        assert d.call_err("link.connect", socket=SOCK, token=token2)["code"] == 2001
        assert d.call("link.connect", socket=SOCK, token=token2)["kicad_version"] == "10.0.9"
        assert port.connects[-1][1] == token2  # a token in params wins over the environment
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
    k = link()
    k.connect(token="t0k")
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

        def get_selection(self):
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

def _rep0(tmp_path, handler):
    """A Rep0 on a local ipc socket; `handler(sock, n)` runs for each request received. Returns (path, close)."""
    import pynng

    path = f"ipc://{tmp_path}/api.sock"
    sock = pynng.Rep0(listen=path, recv_timeout=5000)
    stop = threading.Event()

    def loop():
        n = 0
        while not stop.is_set():
            try:
                msg = sock.recv_msg()
            except Exception:  # noqa: BLE001 - closed or timed out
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
