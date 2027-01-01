"""The link process (`emsolver link`): JSON-RPC 2.0 on stdio between the desktop app and a running KiCad 10.

Its own process, so a hung or crashed KiCad never blocks the engine. Requests run one at a time, in the order they
arrive. One lock serialises every KiCad call (requests and the poller) and every change of the link state;
notifications are written while it is held, so they come out in the order of the changes. While linked, the poller
thread reads KiCad's selection every 250 ms and its open board every 1 s; while lost, it reconnects every 2 s.
The KiCad token never leaves the process: every output and log line is scrubbed of it.
Method reference: docs/rpc.md, "Link process".
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import os
import sys
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict
from pathlib import Path
from typing import TextIO

import numpy as np
import zstandard

from ..jsonrpc import INVALID_PARAMS, Endpoint, RpcError, need
from ..pngmap import value_map_png
from .port import (
    COMMENTS_OFF,
    MARKER_PREFIX,
    NO_BOARD,
    NOT_CONNECTED,
    NOT_REACHABLE,
    NOT_SUPPORTED,
    VERSION_UNSUPPORTED,
    BoardDoc,
    KicadPort,
    MapImage,
    Marker,
    PortError,
    without_maps,
)

OFF, LINKED, LOST = "off", "linked", "lost"
TOKEN_ENV = "EMSOLVER_KICAD_TOKEN"
SOCKET_ENV = "EMSOLVER_KICAD_SOCKET"  # the one socket the token is for (the hand-off's)
MIN_MAJOR = 10
IO_ERROR = 1002  # the engine's code for a file that cannot be written
HASH_FLOOR_S = 2.0  # the board hash is recomputed at most once per max(this, HASH_DUTY x its duration)
HASH_DUTY = 10
MAX_MARKERS, MAX_LABEL = 500, 200
DEFAULT_R_MM, MAX_R_MM = 1.5, 50.0
LABEL_PREFIX = MARKER_PREFIX
MAX_MAP_CELLS = 16_000_000
MAX_OUTLINE = 5000  # points of one outline
COMMENTS_OFF_MSG = ("User.Comments is off on this board: enable it in Board Setup > Board Editor Layers, "
                    "then place the markers again")
COMMENTS_OFF_MAP_MSG = ("User.Comments is off on this board: enable it in Board Setup > Board Editor Layers, "
                        "then show the map again")


def _board(b: BoardDoc | None) -> dict | None:
    return None if b is None else {"name": b.name, "path": b.path, "project_dir": b.project_dir}


def _strings(params: dict, key: str) -> list[str]:
    v = params.get(key) or []
    if not isinstance(v, list) or not all(isinstance(s, str) for s in v):
        raise RpcError(INVALID_PARAMS, f"parameter '{key}' must be a list of strings")
    return v


def _finite(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _markers(params: dict) -> list[Marker]:
    """The validated markers of link.markers.place (-32602 on anything off), labels prefixed with `CopperEM `."""
    raw = params.get("markers")
    if not isinstance(raw, list):
        raise RpcError(INVALID_PARAMS, "parameter 'markers' must be a list")
    if len(raw) > MAX_MARKERS:
        raise RpcError(INVALID_PARAMS, f"at most {MAX_MARKERS} markers at a time, got {len(raw)}")
    out: list[Marker] = []
    for i, m in enumerate(raw):
        what = f"markers[{i}]"
        if not isinstance(m, dict):
            raise RpcError(INVALID_PARAMS, f"{what} must be an object {{label, at_mm, r_mm?}}")
        label, at, r = m.get("label"), m.get("at_mm"), m.get("r_mm", DEFAULT_R_MM)
        if not isinstance(label, str) or len(label) > MAX_LABEL:
            raise RpcError(INVALID_PARAMS, f"{what}.label must be a string of at most {MAX_LABEL} characters")
        if not isinstance(at, (list, tuple)) or len(at) != 2 or not all(_finite(c) for c in at):
            raise RpcError(INVALID_PARAMS, f"{what}.at_mm must be two finite numbers [x, y]")
        if not _finite(r) or not 0 < r <= MAX_R_MM:
            raise RpcError(INVALID_PARAMS, f"{what}.r_mm must be a finite number above 0 and at most {MAX_R_MM:g}")
        out.append(Marker(label if label.startswith(LABEL_PREFIX) else LABEL_PREFIX + label,
                          float(at[0]), float(at[1]), float(r)))
    return out


def _map_image(params: dict) -> MapImage:
    """The image of link.map.show (-32602 on anything off)."""
    def number(key: str, low: float) -> float:
        v = params.get(key)
        if not _finite(v) or not v > low:
            raise RpcError(INVALID_PARAMS, f"parameter '{key}' must be a finite number" + (" above 0" if low == 0 else ""))
        return float(v)

    x0, y0 = number("x0_mm", -math.inf), number("y0_mm", -math.inf)
    h, vmax = number("h_mm", 0), number("top", 0)
    nx, ny = params.get("nx"), params.get("ny")
    if any(not isinstance(n, int) or isinstance(n, bool) or n < 1 for n in (nx, ny)) or nx * ny > MAX_MAP_CELLS:
        raise RpcError(INVALID_PARAMS, f"parameters 'nx' and 'ny' must be positive integers, at most {MAX_MAP_CELLS} cells")
    try:
        raw = base64.b64decode(params.get("values"), validate=True)
    except (TypeError, ValueError, binascii.Error):
        raise RpcError(INVALID_PARAMS, "parameter 'values' must be base64") from None
    if len(raw) != 4 * nx * ny:
        raise RpcError(INVALID_PARAMS, "parameter 'values' must hold nx x ny float32 values")
    rings = params.get("rings_mm") or []
    if (not isinstance(rings, list) or len(rings) > MAX_MARKERS
            or not all(isinstance(p, list) and len(p) == 2 and all(_finite(c) for c in p) for p in rings)):
        raise RpcError(INVALID_PARAMS, f"parameter 'rings_mm' must be a list of at most {MAX_MARKERS} [x, y]")
    outlines = params.get("outlines_mm") or []
    if (not isinstance(outlines, list) or len(outlines) > MAX_MARKERS
            or not all(isinstance(s, list) and 3 <= len(s) <= MAX_OUTLINE for s in outlines)
            or not all(isinstance(p, list) and len(p) == 2 and all(_finite(c) for c in p) for s in outlines for p in s)):
        raise RpcError(INVALID_PARAMS, f"parameter 'outlines_mm' must be a list of at most {MAX_MARKERS} closed lines, each "
                                       f"3 to {MAX_OUTLINE} [x, y]")
    drop = np.frombuffer(raw, "<f4").reshape(ny, nx)
    if not np.isfinite(drop).any():
        raise RpcError(INVALID_PARAMS, "the map has no copper on this layer")
    png, px, w, hgt = value_map_png(drop, vmax, h, [(x - x0, y - y0) for x, y in rings],
                                    outlines=[[(x - x0, y - y0) for x, y in shape] for shape in outlines])
    return MapImage(png, x0 + w * px / 2, y0 + hgt * px / 2, px)


class LinkServer(Endpoint):
    def __init__(self, port: KicadPort, out: TextIO, *, err: TextIO | None = None, env: Mapping[str, str] | None = None,
                 clock: Callable[[], float] = time.monotonic, selection_interval: float = 0.25,
                 document_interval: float = 1.0, reconnect_interval: float = 2.0, echo_window: float = 1.0,
                 timeout_ms: int = 3000):
        super().__init__(out, workers=1)  # one worker: requests run in order (the last selection sent wins)
        self.port = port
        self.err = sys.stderr if err is None else err
        self.env = os.environ if env is None else env
        self.clock = clock
        self.selection_interval, self.document_interval = selection_interval, document_interval
        self.reconnect_interval, self.echo_window, self.timeout_ms = reconnect_interval, echo_window, timeout_ms
        self._lock = threading.Lock()  # every KiCad call and every change of the link state
        self._log_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._secrets: list[str] = []
        self._add_secret(self.env.get(TOKEN_ENV, ""))
        self._state = OFF
        self._reason = ""  # why the link is lost
        self._socket = ""
        self._kicad_version = self._api_version = ""
        self._board: BoardDoc | None = None
        self._unsupported: list[str] = []  # features this KiCad turned out not to support (2003)
        self._last_sel: frozenset[str] | None = None  # KiCad's selection at the last poll; None: the next is a baseline
        self._own: tuple[frozenset[str], float] | None = None  # what the link itself selected, and when
        self._next_sel = self._next_doc = self._next_retry = 0.0
        self._sent: dict = {"state": OFF}  # the last link.state sent
        self._said = ""  # the last repeated-failure log line, said once
        self._hash: tuple[str, int, float] | None = None  # board text sha256, ms it took, clock when it was computed

    # ---- output: never the token ---------------------------------------------------------
    def _add_secret(self, token: str) -> None:
        for s in (token, json.dumps(token)[1:-1]):  # as typed and as JSON escapes it
            if s and s not in self._secrets:
                self._secrets.append(s)

    def _scrub(self, text: str) -> str:
        for s in self._secrets:
            text = text.replace(s, "***")
        return text

    def encode(self, obj: dict) -> str:
        return self._scrub(super().encode(obj))

    def log(self, text: str) -> None:
        with self._log_lock:
            self.err.write(self._scrub(text) + "\n")
            self.err.flush()

    def _log_once(self, text: str) -> None:
        """Log a failure that may repeat every poll only when it differs from the last one."""
        if text != self._said:
            self._said = text
            self.log(text)

    # ---- lifecycle -----------------------------------------------------------------------
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="link-poller", daemon=True)
        self._thread.start()

    def close(self) -> None:
        """Stop the poller, drop queued requests and the KiCad connection. Returns within about a second even when
        KiCad hangs: a KiCad call already under way is left to its own timeout."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        self.pool.shutdown(wait=False, cancel_futures=True)
        if self._lock.acquire(timeout=1.0):
            try:
                self.port.close()
                self._state = OFF
            finally:
                self._lock.release()

    def _run(self) -> None:
        tick = min(self.selection_interval, self.document_interval, self.reconnect_interval)
        while not self._stop.wait(tick):
            try:
                self.poll()
            except Exception as e:  # noqa: BLE001 - the poller never dies
                self._log_once(f"link: poller error: {type(e).__name__}: {e}")

    # ---- the poller ----------------------------------------------------------------------
    def poll(self) -> None:
        """One poller step: whatever is due at the clock's time. The poller thread runs it every tick."""
        with self._lock:
            now = self.clock()
            if self._state == LOST and now >= self._next_retry:
                self._reconnect(now)
            elif self._state == LINKED:
                if "board" not in self._unsupported and now >= self._next_doc:
                    self._poll_doc(now)
                if (self._state == LINKED and self._board is not None and "selection" not in self._unsupported
                        and now >= self._next_sel):
                    self._poll_selection(now)

    def _poll_doc(self, now: float) -> None:
        self._next_doc = now + self.document_interval
        try:
            board = self.port.board_doc()
        except PortError as e:
            self._failed(e, "board", now)
            return
        if board != self._board:
            self._board, self._hash = board, None  # another board: the cached hash is not its
            self._last_sel = None  # the selection a board has when it appears is its baseline
            self._send_state()

    def _poll_selection(self, now: float) -> None:
        self._next_sel = now + self.selection_interval
        try:
            items = self.port.selection()
        except PortError as e:
            self._failed(e, "selection", now)
            if e.code == NO_BOARD and self._state == LINKED and "board" not in self._unsupported:
                self._poll_doc(now)  # the board was closed or replaced: find out now, not within the second
            return
        uuids = frozenset(i.uuid for i in items)
        if self._last_sel is None or uuids == self._last_sel:
            self._last_sel = uuids
            return
        self._last_sel = uuids
        if self._own is not None and self._own[0] == uuids and now - self._own[1] <= self.echo_window:
            self._own = None  # KiCad shows what the link itself selected: not news
            return
        self.notify("link.selection", {"items": [asdict(i) for i in items]})

    def _reconnect(self, now: float) -> None:
        self._next_retry = now + self.reconnect_interval
        try:
            self._open("")  # a restarted KiCad has a new token, so a reconnect sends none
        except PortError as e:
            self._log_once(f"link: reconnect failed: {e.message}")
            return
        self.log(f"link: linked again to KiCad {self._kicad_version}")
        self._send_state()

    # ---- link state ----------------------------------------------------------------------
    def _open(self, token: str) -> None:
        """Connect, check the version, read the board and the selection baseline; linked afterwards."""
        self.port.connect(self._socket, token, self.timeout_ms)
        unsupported: list[str] = []
        baseline = None
        try:
            major, minor, patch, _ = self.port.version()
            if major < MIN_MAJOR:
                raise PortError(VERSION_UNSUPPORTED, f"KiCad {major}.{minor}.{patch} found: the KiCad link needs "
                                                     "KiCad 10.0 or later; file-based solving still works")
            api = self.port.api_version()
            board = self.port.board_doc()
            if board is not None:
                try:
                    baseline = frozenset(i.uuid for i in self.port.selection())
                except PortError as e:
                    if e.code in (NOT_REACHABLE, NOT_CONNECTED):
                        raise
                    if e.code == NOT_SUPPORTED:
                        unsupported.append("selection")
        except PortError:
            self.port.close()
            raise
        now = self.clock()
        self._state, self._reason, self._said = LINKED, "", ""
        self._kicad_version, self._api_version, self._board = f"{major}.{minor}.{patch}", api, board
        self._unsupported, self._last_sel, self._own, self._hash = unsupported, baseline, None, None
        self._next_sel, self._next_doc = now + self.selection_interval, now + self.document_interval

    def _lose(self, reason: str, now: float) -> None:
        self.port.close()
        self._state, self._reason, self._said = LOST, reason, ""
        self._kicad_version, self._board, self._last_sel, self._own, self._hash = "", None, None, None, None
        self._next_retry = now + self.reconnect_interval
        self.log(f"link: KiCad lost: {reason}")
        self._send_state(reason)

    def _off(self) -> None:
        self.port.close()
        self._state, self._reason, self._kicad_version, self._board, self._hash = OFF, "", "", None, None
        self._send_state()

    def _send_state(self, reason: str = "") -> None:
        """link.state, when it differs from the last one sent."""
        p: dict = {"state": self._state}
        if self._state == LINKED:
            p.update(kicad_version=self._kicad_version, board=_board(self._board))
        if reason:
            p["reason"] = reason
        if p != self._sent:
            self._sent = p
            self.notify("link.state", p)

    def _failed(self, e: PortError, feature: str, now: float) -> None:
        """What a failed KiCad call means for the link: lost (2001), that feature off (2003), the board gone (2004:
        read the document at the next poll); a busy KiCad (2006) is simply asked again later."""
        if e.code in (NOT_REACHABLE, NOT_CONNECTED):
            self._lose(e.message, now)
        elif e.code == NOT_SUPPORTED and feature not in self._unsupported:
            self._unsupported.append(feature)
            self.log(f"link: {feature} turned off: {e.message}")
        elif e.code == NO_BOARD:
            self._next_doc = now

    def _require_linked(self) -> None:
        if self._state == OFF:
            raise RpcError(NOT_CONNECTED, "not connected to KiCad: call link.connect first")
        if self._state == LOST:
            raise RpcError(NOT_REACHABLE, self._reason)

    def _kicad(self, feature: str, fn):
        """A KiCad call for a request: refused at once when the feature is off; a PortError becomes the response."""
        if feature in self._unsupported:
            raise RpcError(NOT_SUPPORTED, f"not supported by this KiCad: {feature}")
        try:
            return fn()
        except PortError as e:
            self._failed(e, feature, self.clock())
            raise RpcError(e.code, e.message) from None

    def _then(self, feature: str, fn):
        """A KiCad call after the request's own work is done: skipped when the feature is off; only a lost KiCad
        fails the request, anything else returns None."""
        if feature in self._unsupported:
            return None
        try:
            return fn()
        except PortError as e:
            self._failed(e, feature, self.clock())
            if e.code in (NOT_REACHABLE, NOT_CONNECTED):
                raise RpcError(e.code, e.message) from None
            return None

    # ---- methods -------------------------------------------------------------------------
    def m_link_connect(self, params: dict) -> dict:
        socket = need(params, "socket").strip()
        if not socket.startswith("ipc://") or socket == "ipc://":
            raise RpcError(INVALID_PARAMS, "socket must be KiCad's local API socket (ipc://...)")
        # The token is KiCad's for the one socket the hand-off named; the socket asked for here comes from the webview,
        # so any other gets none (a KiCad started by hand accepts an empty token). Never a token from params.
        env_socket = self.env.get(SOCKET_ENV, "").strip()
        token = self.env.get(TOKEN_ENV, "") if env_socket and socket == env_socket else ""
        self._add_secret(token)
        with self._lock:
            if self._state != OFF:
                self.port.close()
            self._socket = socket
            try:
                self._open(token)
            except PortError as e:
                self._off()
                raise RpcError(e.code, e.message) from None
            self.log(f"link: linked to KiCad {self._kicad_version} at {socket}")
            self._send_state()
            return {"kicad_version": self._kicad_version, "api_version": self._api_version, "board": _board(self._board)}

    def m_link_status(self, params: dict) -> dict:
        with self._lock:
            s: dict = {"state": self._state}
            if self._state == LINKED:
                s.update(kicad_version=self._kicad_version, board=_board(self._board))
            s["unsupported"] = list(self._unsupported)
            return s

    def m_link_select(self, params: dict) -> dict:
        uuids, nets = _strings(params, "uuids"), _strings(params, "nets")
        zones = params.get("zones") or []
        if not isinstance(zones, list) or not all(
                isinstance(z, dict) and isinstance(z.get("net"), str) and isinstance(z.get("layer"), str) for z in zones):
            raise RpcError(INVALID_PARAMS, "parameter 'zones' must be a list of {net, layer}")
        zoom = params.get("zoom", False)
        if not isinstance(zoom, bool):
            raise RpcError(INVALID_PARAMS, "parameter 'zoom' must be a boolean")
        pairs = [(z["net"], z["layer"]) for z in zones]
        with self._lock:
            self._require_linked()
            n = self._kicad("select", lambda: self.port.select(uuids, pairs, nets))
            own = self._then("selection", self.port.selection)  # what KiCad now shows: the poller's echo to ignore
            self._own = None if own is None else (frozenset(i.uuid for i in own), self.clock())
            if zoom:
                self._then("zoom", self.port.zoom_to_selection)
            return {"selected": n}

    def m_link_clear_selection(self, params: dict) -> dict:
        return self.m_link_select({})

    # ---- the board's text, refill, net classes, stackup, markers ---------------------------
    def _text_hash(self) -> tuple[str, str]:
        """(board text without CopperEM's maps, its sha256) read from KiCad: the lock is held by the caller. The hash is of the UTF-8 bytes, as
        the engine's Board.sha256. Records it as the cached hash."""
        t0 = self.clock()
        text = without_maps(self._kicad("board_text", self.port.board_text))
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        now = self.clock()
        self._hash = (sha, round((now - t0) * 1000), now)
        return text, sha

    def m_link_snapshot(self, params: dict) -> dict:
        d = params.get("dir")
        if not isinstance(d, str) or not d or not os.path.isabs(d):
            raise RpcError(INVALID_PARAMS, "parameter 'dir' must be an absolute folder path")
        t0 = self.clock()
        with self._lock:
            self._require_linked()
            text, sha = self._text_hash()
        folder = Path(d)  # the compressing and writing happen outside the KiCad lock
        path = folder / f"{sha[:16]}.kicad_pcb.zst"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if not path.is_file():
                data = zstandard.ZstdCompressor(level=3).compress(text.encode("utf-8"))
                tmp = folder / f".{sha[:16]}.{os.getpid()}.{threading.get_ident()}.tmp"
                try:
                    tmp.write_bytes(data)
                    os.replace(tmp, path)
                finally:
                    tmp.unlink(missing_ok=True)
            size = path.stat().st_size
        except OSError as e:
            raise RpcError(IO_ERROR, f"cannot write the snapshot into {d}: {e.strerror or type(e).__name__}") from None
        return {"path": str(path), "sha256": sha, "bytes": size, "ms": round((self.clock() - t0) * 1000)}

    def m_link_board_hash(self, params: dict) -> dict:
        with self._lock:
            self._require_linked()
            now = self.clock()
            if self._hash is not None:
                sha, ms, at = self._hash
                if now - at < max(HASH_FLOOR_S, HASH_DUTY * ms / 1000):
                    return {"sha256": sha, "ms": ms, "fresh": False}
            _, sha = self._text_hash()
            return {"sha256": sha, "ms": self._hash[1], "fresh": True}

    def m_link_refill(self, params: dict) -> dict:
        with self._lock:
            self._require_linked()
            t0 = self.clock()
            self._kicad("refill", self.port.refill)
            self._hash = None  # the zones changed
            return {"ms": round((self.clock() - t0) * 1000)}

    def m_link_netclasses(self, params: dict) -> dict:
        with self._lock:
            self._require_linked()
            return {"classes": self._kicad("netclasses", self.port.netclasses)}

    def m_link_stackup(self, params: dict) -> dict:
        with self._lock:
            self._require_linked()
            return {"layers": self._kicad("stackup", self.port.stackup)}

    def m_link_markers_place(self, params: dict) -> dict:
        markers = _markers(params)
        with self._lock:
            self._require_linked()
            if markers and not self._kicad("markers", lambda: self.port.layer_enabled("Cmts.User")):
                raise RpcError(COMMENTS_OFF, COMMENTS_OFF_MSG)  # never enabled by the link
            placed = self._kicad("markers", lambda: self.port.place_markers(markers))
            self._hash = None  # the board text changed
            return {"placed": placed}

    def m_link_markers_clear(self, params: dict) -> dict:
        with self._lock:
            self._require_linked()
            removed = self._kicad("markers", self.port.clear_markers)
            self._hash = None
            return {"removed": removed}

    def m_link_map_show(self, params: dict) -> dict:
        image = _map_image(params)
        zoom = params.get("zoom", False)
        if not isinstance(zoom, bool):
            raise RpcError(INVALID_PARAMS, "parameter 'zoom' must be a boolean")
        sha = params.get("sha256")
        if not isinstance(sha, str) or not sha:
            raise RpcError(INVALID_PARAMS, "parameter 'sha256' must be the hash of the board that was solved")
        with self._lock:
            self._require_linked()
            if self._text_hash()[1] != sha:  # a map is only ever drawn on the copper it was solved for
                return {"shown": False}
            if not self._kicad("map", lambda: self.port.layer_enabled("Cmts.User")):
                raise RpcError(COMMENTS_OFF, COMMENTS_OFF_MAP_MSG)  # never enabled by the link
            self._kicad("map", lambda: self.port.show_map(image))
            if zoom:
                self._own = (frozenset(), self.clock())  # nothing is selected afterwards: no user's choice to pass on
                self._then("zoom", self.port.frame_map)
            return {"shown": True}

    def m_link_map_clear(self, params: dict) -> dict:
        with self._lock:
            self._require_linked()
            return {"removed": self._kicad("map", self.port.clear_map)}

    def m_link_disconnect(self, params: dict) -> dict:
        with self._lock:
            if self._state != OFF:
                self.log("link: disconnected")
                self._off()
        return {}


def run(stdin: Iterable[str], stdout: TextIO, port: KicadPort, err: TextIO | None = None, **options) -> int:
    """Serve the link on stdin/stdout until stdin ends (the app went away), then disconnect and stop."""
    server = LinkServer(port, stdout, err=err, **options)
    server.start()
    try:
        for line in stdin:
            server.submit(line)
    finally:
        server.close()
    return 0
