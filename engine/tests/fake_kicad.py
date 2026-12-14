"""FakePort: an in-memory KiCad for the link's tests (the KicadPort interface of emsolver.link.port).

A board of items (SelItem, a zone on several layers is one item per layer), KiCad's selection, a version, and
failure injection: `fail_next(code)`, `go_away()` / `come_back()` (KiCad closes and starts again),
`set_board(BoardDoc | None)` and `kicad_select(uuids)` (the user selects in KiCad). Thread-safe: the link's poller
calls it while a test changes it.
"""

from __future__ import annotations

import json
import threading
import time

from emsolver.link.port import NO_BOARD, NOT_CONNECTED, NOT_REACHABLE, BoardDoc, PortError, SelItem

DEMO_DOC = BoardDoc(name="demo.kicad_pcb", path="/work/demo.kicad_pcb", project_dir="/work")


def demo_items() -> list[SelItem]:
    """A small board: two footprints, pads, tracks, an arc, vias and zones (GND on two layers)."""
    return [
        SelItem("footprint", "fp-u1", ref="U1", layer="F.Cu"),
        SelItem("footprint", "fp-c1", ref="C1", layer="F.Cu"),
        SelItem("pad", "pad-u1-1", net="GND"),
        SelItem("pad", "pad-c1-1", net="+3V3"),
        SelItem("track", "trk-gnd-1", net="GND", layer="F.Cu"),
        SelItem("track", "trk-gnd-2", net="GND", layer="B.Cu"),
        SelItem("track", "trk-3v3-1", net="+3V3", layer="F.Cu"),
        SelItem("arc", "arc-3v3-1", net="+3V3", layer="F.Cu"),
        SelItem("via", "via-gnd-1", net="GND"),
        SelItem("via", "via-3v3-1", net="+3V3"),
        SelItem("zone", "zone-gnd", net="GND", layer="B.Cu"),
        SelItem("zone", "zone-gnd", net="GND", layer="In1.Cu"),
        SelItem("zone", "zone-3v3", net="+3V3", layer="In2.Cu"),
    ]


class FakePort:
    def __init__(self, version=(10, 0, 9, "10.0.9"), api_version="10.0.8", board: BoardDoc | None = DEMO_DOC,
                 items: list[SelItem] | None = None):
        self.lock = threading.Lock()
        self.ver = version
        self.api = api_version
        self.board = board
        self.items = list(demo_items() if items is None else items)
        self.sel: list[str] = []
        self.connected = False
        self.away = False
        self.connects: list[tuple[str, str, int]] = []  # (socket, token, timeout_ms) of every connect attempt
        self.calls: list[str] = []  # every port method called, in order
        self.kicad_calls: list[tuple[str, int]] = []  # the KiCad API calls select made: (name, item count)
        self.zooms = 0
        self._fail: list[tuple[int, str, str | None]] = []

    # ---- test controls ------------------------------------------------------------------
    def fail_next(self, code: int, message: str | None = None, method: str | None = None) -> None:
        """The next call (of `method`, or of any method) raises PortError(code, message)."""
        with self.lock:
            self._fail.append((code, message or f"injected failure {code}", method))

    def go_away(self) -> None:
        with self.lock:
            self.away = True
            self.connected = False

    def come_back(self) -> None:
        with self.lock:
            self.away = False

    def set_board(self, doc: BoardDoc | None) -> None:
        with self.lock:
            self.board = doc
            self.sel = []

    def kicad_select(self, uuids: list[str]) -> None:
        with self.lock:
            self.sel = list(dict.fromkeys(uuids))

    # ---- KicadPort ----------------------------------------------------------------------
    def _enter(self, method: str) -> None:
        self.calls.append(method)
        for i, (code, message, m) in enumerate(self._fail):
            if m is None or m == method:
                del self._fail[i]
                if code == NOT_REACHABLE:
                    self.connected = False
                raise PortError(code, message)
        if self.away:
            self.connected = False
            raise PortError(NOT_REACHABLE, "KiCad not reachable: connection refused")
        if not self.connected and method != "connect":
            raise PortError(NOT_CONNECTED, "not connected to KiCad")

    def connect(self, socket: str, token: str, timeout_ms: int) -> None:
        with self.lock:
            self.connects.append((socket, token, timeout_ms))
            self._enter("connect")
            self.connected = True

    def close(self) -> None:
        with self.lock:
            self.calls.append("close")
            self.connected = False

    def version(self) -> tuple[int, int, int, str]:
        with self.lock:
            self._enter("version")
            return self.ver

    def api_version(self) -> str:
        with self.lock:
            self._enter("api_version")
            return self.api

    def board_doc(self) -> BoardDoc | None:
        with self.lock:
            self._enter("board_doc")
            return self.board

    def selection(self) -> list[SelItem]:
        with self.lock:
            self._enter("selection")
            if self.board is None:
                raise PortError(NO_BOARD, "no board open in KiCad")
            chosen = set(self.sel)
            return [i for i in self.items if i.uuid in chosen]

    def select(self, uuids: list[str], zones: list[tuple[str, str]], nets: list[str]) -> int:
        with self.lock:
            self._enter("select")
            if self.board is None:
                raise PortError(NO_BOARD, "no board open in KiCad")
            want_zones, want_nets = set(zones), set(nets)
            resolved = [i.uuid for i in self.items if i.kind == "zone" and (i.net, i.layer) in want_zones]
            resolved += [i.uuid for i in self.items if i.kind in ("track", "arc", "via") and i.net in want_nets]
            # KiCad's two calls: ClearSelection, then one AddToSelection with every id (it ignores unknown ones)
            self.kicad_calls.append(("clear_selection", 0))
            if uuids or resolved:
                self.kicad_calls.append(("add_to_selection", len(uuids) + len(resolved)))
            known = {i.uuid for i in self.items}
            self.sel = list(dict.fromkeys([u for u in uuids if u in known] + resolved))
            return len(self.sel)

    def zoom_to_selection(self) -> None:
        with self.lock:
            self._enter("zoom_to_selection")
            self.zooms += 1


class LinkDriver:
    """Drives a started LinkServer as the app does: request lines in through `submit`, responses and notifications
    read back from its output (an io.StringIO). Waits poll the output for at most `timeout` seconds."""

    def __init__(self, srv, out, timeout: float = 2.0):
        self.srv, self.out, self.timeout = srv, out, timeout
        self.n = 0
        self.used: set[int] = set()  # indices of output messages already returned

    def messages(self) -> list[dict]:
        text = self.out.getvalue()
        return [json.loads(line) for line in text[: text.rfind("\n") + 1].splitlines() if line]

    def _wait(self, pred, timeout: float | None = None) -> dict | None:
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        while True:
            for i, m in enumerate(self.messages()):
                if i not in self.used and pred(m):
                    self.used.add(i)
                    return m
            if time.monotonic() > deadline:
                return None
            time.sleep(0.005)

    def request(self, method: str, **params) -> dict:
        self.n += 1
        rid = self.n
        self.srv.submit(json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}))
        reply = self._wait(lambda m: m.get("id") == rid)
        assert reply is not None, f"no reply to {method}"
        return reply

    def call(self, method: str, **params):
        reply = self.request(method, **params)
        assert "error" not in reply, reply
        return reply["result"]

    def call_err(self, method: str, **params) -> dict:
        reply = self.request(method, **params)
        assert "error" in reply, reply
        return reply["error"]

    def note(self, method: str, pred=lambda p: True, timeout: float | None = None) -> dict | None:
        """The params of the next notification `method` not yet returned that satisfies `pred`, or None."""
        m = self._wait(lambda m: "id" not in m and m.get("method") == method and pred(m["params"]), timeout)
        return None if m is None else m["params"]

    def notes(self, method: str) -> list[dict]:
        """Every notification `method` not yet returned (no waiting)."""
        out = []
        while (p := self.note(method, timeout=0)) is not None:
            out.append(p)
        return out
