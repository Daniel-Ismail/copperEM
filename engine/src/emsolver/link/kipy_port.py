"""KicadPort over kicad-python (kipy) 0.9.3: the only module that imports kipy, and only once a KipyPort is made.

A thin adapter: kipy calls, and their errors mapped to the link codes. It reads and selects. Only three things change
the board, each only from a user's button press: `refill_zones` (refill), creating/removing the marker items and
their group on Cmts.User (place_markers, clear_markers), and drawing/removing the voltage-drop map there (show_map,
clear_map), a reference image, which KiCad never plots. It never enables a layer, saves, reverts or updates items.
Behaviour of KiCad 10.0.9 it relies on (checked on the rig):
- KiCad answers "no handler" (AS_UNHANDLED) both for a command it does not know and for a document that is no longer
  open, so an AS_UNHANDLED on a board call is checked against the open documents (2004 when the board is gone).
- When KiCad dies, a request already sent waits for the whole timeout (NNG Req0 keeps it for a resend). So the
  socket is closed the moment its last pipe goes (a pipe-remove callback): the waiting call then fails at once with
  "Closed", which is 2001, and a call made later finds no pipe left (checked before every call).
- AddToSelection takes item ids, skips unknown ones and returns the resulting selection.
- A board never saved has board_filename "" and project path "".
- Items created inside an open commit come back with empty ids, and a group made in that commit fails silently: the
  group is created after push_commit (a second undo step), from the items this call created, found on the board by
  what they are. A marker is only ever recognised by its text and the circle laid out for it (see the markers part).
- Per-call timeouts: the board text 30 s, a refill 60 s in all (RefillZones and the wait for the fill), selecting a
  net 30 s (fetching every copper item and adding them to the selection), everything else the connect timeout (3 s by
  default).
- The selection is asked for only the item types the link maps (GetSelection's `types`: footprints, pads, tracks,
  arcs, vias, zones). An item that cannot be read anyway is skipped (logged once per type name), never a lost link;
  when kipy itself cannot unwrap one, the selection is read again and unwrapped item by item.
- KiCad keeps an open commit per client name. Each connection has its own name (`CopperEM-<pid>-<n>`), so a commit
  left open by a connection that was lost (its reply never came) cannot block markers on the next one.
"""

from __future__ import annotations

import contextlib
import itertools
import os
import sys
import threading
import time
import traceback
from collections.abc import Callable
from types import SimpleNamespace

from ..pngmap import MAP_SOFTWARE
from .port import (
    BUSY,
    MARKER_GROUP,
    MARKER_PREFIX,
    NO_BOARD,
    NOT_CONNECTED,
    NOT_REACHABLE,
    NOT_SUPPORTED,
    BoardDoc,
    MapImage,
    Marker,
    PortError,
    SelItem,
)

CLIENT_PREFIX = "CopperEM"
_connections = itertools.count(1)  # numbers the connections of this process: a client name per connection
ZOOM_ACTION = "common.Control.zoomFitSelection"
TEXT_TIMEOUT_MS = 30000  # SaveDocumentToString on a big board
SELECT_TIMEOUT_MS = 30000  # selecting a net: every copper item of the board fetched, thousands added to the selection
REFILL_TIMEOUT_MS = 60000  # the whole refill: RefillZones and the wait for the fill, the KiCad lock held throughout
REFILL_POLL_S = 0.25  # between pings while KiCad answers busy
PING_FLOOR_MS = 100  # a ping's timeout when less than this is left of the refill budget
MARKER_LINE_MM, MARKER_TEXT_MM, MARKER_TEXT_LINE_MM = 0.15, 1.0, 0.15  # circle line, text height, text stroke
MARKER_GAP_MM = 0.5  # the text starts this far right of the circle, on its centre line
MATCH_NM = 1000  # 1 µm: how far an item may be from a marker's layout and still be recognised as that marker
COMMIT_MESSAGE = "CopperEM: markers"
MAP_MESSAGE = "CopperEM: map"
MAP_MARK = MAP_SOFTWARE.encode("ascii")
IMAGE_MM_PER_PX = 25.4 / 300  # KiCad draws a PNG that states no resolution at 300 dpi, times the image's scale
MAP_VIEW = ("Cmts.User", "Edge.Cuts", "F.SilkS", "F.CrtYd")  # the copper would show through the map and change its colours
_K: SimpleNamespace | None = None


def _kipy() -> SimpleNamespace:
    """The kipy names this module uses, imported on first use (never by `import emsolver`)."""
    global _K
    if _K is None:
        import pynng
        from kipy import KiCad
        from kipy.board import Board
        from kipy.board_types import (
            ArcTrack,
            BoardCircle,
            BoardText,
            FootprintInstance,
            Group,
            Pad,
            ReferenceImage,
            Track,
            Via,
            Zone,
            unwrap,
        )
        from kipy.errors import ApiError
        from kipy.errors import ConnectionError as KipyConnectionError
        from kipy.geometry import Vector2
        from kipy.proto.board.board_pb2 import BoardStackupLayerType
        from kipy.proto.board.board_types_pb2 import BoardLayer, ZoneType
        from kipy.proto.common import ApiStatusCode
        from kipy.proto.common.commands.editor_commands_pb2 import GetSelection, RunActionStatus, SelectionResponse
        from kipy.proto.common.types import (
            KIID,
            DocumentType,
            HorizontalAlignment,
            KiCadObjectType,
            StrokeLineStyle,
            VerticalAlignment,
        )
        from kipy.util.board_layer import canonical_name, layer_from_canonical_name
        from kipy.util.units import from_mm

        _K = SimpleNamespace(
            Timeout=pynng.exceptions.Timeout, KiCad=KiCad, Board=Board, ArcTrack=ArcTrack,
            FootprintInstance=FootprintInstance, Pad=Pad, Track=Track, Via=Via, Zone=Zone, ApiError=ApiError,
            KipyConnectionError=KipyConnectionError, ZT_COPPER=ZoneType.ZT_COPPER, Status=ApiStatusCode,
            RAS_OK=RunActionStatus.RAS_OK, RAS_FRAME_NOT_OPEN=RunActionStatus.RAS_FRAME_NOT_OPEN, KIID=KIID,
            PCB=DocumentType.DOCTYPE_PCB, COPPER_ITEMS=[KiCadObjectType.KOT_PCB_TRACE, KiCadObjectType.KOT_PCB_ARC,
                                                        KiCadObjectType.KOT_PCB_VIA],
            canonical_name=canonical_name, layer_from_canonical_name=layer_from_canonical_name, from_mm=from_mm,
            ReferenceImage=ReferenceImage, BoardCircle=BoardCircle, BoardText=BoardText, Group=Group, Vector2=Vector2, BoardLayer=BoardLayer,
            BSLT=BoardStackupLayerType, GROUP=KiCadObjectType.KOT_PCB_GROUP, SLS_SOLID=StrokeLineStyle.SLS_SOLID,
            HA_LEFT=HorizontalAlignment.HA_LEFT, VA_CENTER=VerticalAlignment.VA_CENTER,
            GetSelection=GetSelection, SelectionResponse=SelectionResponse, unwrap=unwrap,
            SELECT_TYPES=[KiCadObjectType.KOT_PCB_FOOTPRINT, KiCadObjectType.KOT_PCB_PAD, KiCadObjectType.KOT_PCB_TRACE,
                          KiCadObjectType.KOT_PCB_ARC, KiCadObjectType.KOT_PCB_VIA, KiCadObjectType.KOT_PCB_ZONE])
    return _K


def _stderr(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


class _Ref:
    """An item reference for Board.add_to_selection, which reads only `.id`."""

    __slots__ = ("id",)

    def __init__(self, kiid):
        self.id = kiid


def _match_key(it) -> tuple | None:
    """What a marker item is, for matching: ("circle", x, y, radius) or ("text", value, x, y), in nm."""
    k = _kipy()
    if isinstance(it, k.BoardCircle):
        return ("circle", it.center.x, it.center.y, round(it.radius()))
    if isinstance(it, k.BoardText):
        return ("text", it.value, it.position.x, it.position.y)
    return None


class _Near:
    """Items under keys of numbers and strings; take(key) removes and returns one whose key has the same strings and
    every number within MATCH_NM of the key's (the exact key first), or None."""

    def __init__(self):
        self._bins: dict[tuple, list] = {}

    def put(self, key: tuple, item) -> None:
        self._bins.setdefault(key, []).append(item)

    def take(self, key: tuple):
        def near(other: tuple) -> bool:
            return len(other) == len(key) and all(
                a == b if isinstance(a, str) or isinstance(b, str) else abs(a - b) <= MATCH_NM
                for a, b in zip(other, key))

        hits = self._bins.get(key) or next((v for k_, v in self._bins.items() if v and near(k_)), None)
        return hits.pop(0) if hits else None


class KipyPort:
    def __init__(self, log: Callable[[str], None] = _stderr):
        _kipy()
        self._log = log
        self._kicad = None  # kipy.KiCad once connected
        self._board = None  # kipy.Board of the document board_doc() last saw
        # (visible layers before the map, those shown with it, active layer before it), while a map's view is on
        self._view: tuple[set[int], set[int], int] | None = None
        self._secrets: list[str] = []  # every token given to connect, kept out of log lines and messages
        self._timeout_ms = 0
        self._version: tuple[int, int, int, str] | None = None
        # The connection whose pipe loss is a peer loss (None once close() has run), and the link-peer-lost threads
        # started for it. Both change only under _lock, which is held for those few lines and never across a call
        # into nng (conn.close(), join): the pipe-remove callback may fire inside conn.close() on this very thread,
        # or on nng's thread while close() waits, and must be able to take _lock then.
        self._lock = threading.Lock()
        self._watched = None
        self._lost: list[threading.Thread] = []
        self._skipped: set[str] = set()  # type names of selected items the link could not read (logged once each)

    # ---- KicadPort ----------------------------------------------------------------------
    def connect(self, socket: str, token: str, timeout_ms: int) -> None:
        k = _kipy()
        self.close()
        self._timeout_ms = timeout_ms
        if token and token not in self._secrets:
            self._secrets.append(token)
        name = f"{CLIENT_PREFIX}-{os.getpid()}-{next(_connections)}"  # KiCad keeps open commits per client name
        self._kicad = k.KiCad(socket_path=socket, client_name=name, kicad_token=token, timeout_ms=timeout_ms)
        try:
            v = self._call("connect", self._kicad.get_version)  # kipy dials on its first call, so the socket exists now
            self._close_on_peer_loss()
        except PortError:
            self.close()
            raise
        self._version = (v.major, v.minor, v.patch, v.full_version)

    def _close_on_peer_loss(self) -> None:
        """Close the socket when its pipe goes, so a call in flight fails at once instead of after the timeout."""
        conn = getattr(getattr(self._kicad, "_client", None), "_conn", None)
        add = getattr(conn, "add_post_pipe_remove_cb", None)
        if conn is None or add is None or not hasattr(conn, "pipes") or not hasattr(conn, "close"):
            raise PortError(NOT_REACHABLE, "KiCad not reachable: this kicad-python has no connection object the link "
                                           "can watch (expected kicad-python 0.9.3)")
        try:
            with self._lock:
                self._watched = conn  # the callback is bound to this conn: a late one of an older connection is not ours
            add(lambda _pipe: self._peer_lost(conn))
        except Exception as e:  # noqa: BLE001
            raise PortError(NOT_REACHABLE, f"KiCad not reachable: cannot watch the KiCad connection "
                                           f"({type(e).__name__})") from None

    def _peer_lost(self, conn) -> None:
        """The pipe-remove callback (runs on an nng thread, so the close is handed to a thread of ours). It is a peer
        loss only while `conn` is the watched connection: our own close() (and a reconnect) un-watch it first, and the
        removal of its pipe then starts nothing. The check, the append and the start are one step under _lock, so
        close() sees either no thread or a started one in its list."""
        with self._lock:
            if conn is not self._watched:
                return
            th = threading.Thread(target=conn.close, daemon=True, name="link-peer-lost")
            self._lost.append(th)
            th.start()

    def close(self) -> None:
        with self._lock:  # before conn.close(): its pipe removal must not start another close
            self._watched = None
            lost, self._lost = self._lost, []
        conn = getattr(getattr(self._kicad, "_client", None), "_conn", None)
        if conn is not None:
            with contextlib.suppress(Exception):  # closing must not fail; no lock is held here
                conn.close()
        deadline = time.monotonic() + 1.0  # no thread may still be inside nng when the process exits
        for th in lost:
            with contextlib.suppress(Exception):
                th.join(timeout=max(0.0, deadline - time.monotonic()))
        self._kicad = None
        self._board = None

    def version(self) -> tuple[int, int, int, str]:
        if self._kicad is None or self._version is None:
            raise PortError(NOT_CONNECTED, "not connected to KiCad")
        return self._version

    def api_version(self) -> str:
        if self._kicad is None:
            raise PortError(NOT_CONNECTED, "not connected to KiCad")
        v = self._kicad.get_api_version()  # the version kipy was built for (no KiCad call)
        return f"{v.major}.{v.minor}.{v.patch}"

    def board_doc(self) -> BoardDoc | None:
        k = _kipy()
        docs = self._call("board", lambda: list(self._kicad.get_open_documents(k.PCB)))
        if not docs:
            self._board = None
            return None
        d = docs[0]
        if self._board is None or self._board.document != d:
            self._board = k.Board(self._kicad._client, d)
            self._view = None  # that view was another board's
        name, project = d.board_filename, d.project.path
        return BoardDoc(name=name, path=os.path.join(project, name) if name and project else None,
                        project_dir=project or None)

    def selection(self) -> list[SelItem]:
        board = self._doc_board()
        out: list[SelItem] = []
        for it in self._doc_call("selection", lambda: self._selected(board)):
            try:
                out += self._sel_items(it)
            except Exception:  # noqa: BLE001 - an item the link cannot read is skipped, never a lost link
                self._skip(type(it).__name__)
        return out

    def _selected(self, board) -> list:
        """KiCad's selection, only the types the link maps. If kipy cannot unwrap an item (KiCad sent a type kipy
        has no wrapper for), the selection is read again and unwrapped item by item, skipping what it cannot."""
        k = _kipy()
        try:
            return list(board.get_selection(types=k.SELECT_TYPES))
        except (NotImplementedError, AssertionError, ValueError):  # kipy's unwrap: one item it cannot read
            pass
        cmd = k.GetSelection()
        cmd.header.document.CopyFrom(board.document)
        cmd.types.extend(k.SELECT_TYPES)
        out = []
        for raw in self._kicad._client.send(cmd, k.SelectionResponse).items:
            try:
                out.append(k.unwrap(raw))
            except Exception:  # noqa: BLE001 - skipped, by its type name
                self._skip(raw.type_url.rsplit(".", 1)[-1] or "item")
        return out

    def _sel_items(self, it) -> list[SelItem]:
        k = _kipy()
        uid = it.id.value
        if isinstance(it, k.FootprintInstance):
            return [SelItem("footprint", uid, ref=it.reference_field.text.value, layer=k.canonical_name(it.layer))]
        if isinstance(it, k.Pad):
            return [SelItem("pad", uid, net=it.net.name)]
        if isinstance(it, (k.Track, k.ArcTrack)):
            kind = "track" if isinstance(it, k.Track) else "arc"
            return [SelItem(kind, uid, net=it.net.name, layer=k.canonical_name(it.layer))]
        if isinstance(it, k.Via):
            return [SelItem("via", uid, net=it.net.name)]
        if isinstance(it, k.Zone) and it.type == k.ZT_COPPER:
            return [SelItem("zone", uid, net=it.net.name, layer=k.canonical_name(layer)) for layer in it.layers]
        return [SelItem("other", uid)]

    def _skip(self, type_name: str) -> None:
        """A selected item the link cannot read: logged once per type name (nothing of the item itself)."""
        if type_name not in self._skipped:
            self._skipped.add(type_name)
            self._log(f"link: a selected {type_name} was skipped: the link cannot read it")

    def select(self, uuids: list[str], zones: list[tuple[str, str]], nets: list[str]) -> int:
        k = _kipy()
        board = self._doc_board()
        ids = list(uuids)
        if zones:
            want = set(zones)
            for z in self._doc_call("select", board.get_zones):
                if z.type == k.ZT_COPPER and any((z.net.name, k.canonical_name(layer)) in want for layer in z.layers):
                    ids.append(z.id.value)
        timeout = None
        if nets:  # every copper item of the board, and maybe thousands selected (GND): the long timeout for both
            timeout = SELECT_TIMEOUT_MS
            want_nets = set(nets)
            items = self._doc_call("select", lambda: board.get_items(types=k.COPPER_ITEMS), timeout_ms=timeout)
            ids += [it.id.value for it in items if it.net.name in want_nets]
        ids = list(dict.fromkeys(ids))

        def replace() -> int:  # one ClearSelection, one AddToSelection with every id
            board.clear_selection()
            return len(board.add_to_selection([_Ref(k.KIID(value=u)) for u in ids])) if ids else 0

        return self._doc_call("select", replace, timeout_ms=timeout)

    def zoom_to_selection(self) -> None:
        k = _kipy()
        r = self._call("zoom", lambda: self._kicad.run_action(ZOOM_ACTION))
        if r.status == k.RAS_OK:
            return
        if r.status == k.RAS_FRAME_NOT_OPEN:
            raise PortError(NO_BOARD, "no board open in KiCad")
        raise PortError(NOT_SUPPORTED, f"not supported by this KiCad: zoom (no action {ZOOM_ACTION})")

    # ---- board text, refill, net classes, stackup ----------------------------------------
    def board_text(self) -> str:
        board = self._doc_board()
        return self._doc_call("board text", board.get_as_string, timeout_ms=TEXT_TIMEOUT_MS)

    def refill(self) -> None:
        """RefillZones, then Ping until KiCad no longer answers busy. The whole call, RefillZones included, holds KiCad
        for REFILL_TIMEOUT_MS at most (plus one ping of PING_FLOOR_MS): every request gets only what is left of it."""
        deadline = time.monotonic() + REFILL_TIMEOUT_MS / 1000
        board = self._doc_board()
        conn = getattr(getattr(self._kicad, "_client", None), "_conn", None)

        def left_ms() -> int:
            return int((deadline - time.monotonic()) * 1000)

        def give_up() -> PortError:
            return PortError(BUSY, f"KiCad busy: the zone refill did not finish within {REFILL_TIMEOUT_MS // 1000} s")

        def arm(ms: int) -> None:  # the next request may wait this long, never past the deadline
            if conn is not None:
                conn.recv_timeout = conn.send_timeout = max(PING_FLOOR_MS, ms)

        def run() -> None:
            k = _kipy()
            arm(left_ms())
            board.refill_zones(block=False)  # kipy's own wait loop never ends while KiCad answers busy: wait here
            while True:
                if left_ms() <= 0:
                    raise give_up()
                time.sleep(min(REFILL_POLL_S, max(left_ms(), 0) / 1000))
                if (left := left_ms()) <= 0:
                    raise give_up()
                arm(left)
                try:
                    self._kicad.ping()
                    return
                except k.ApiError as e:
                    if e.code != k.Status.AS_BUSY:
                        raise
                except k.KipyConnectionError as e:
                    if not isinstance(e.__context__, k.Timeout):
                        raise

        self._doc_call("refill", run, timeout_ms=REFILL_TIMEOUT_MS)  # restores the socket's own timeout afterwards

    def netclasses(self) -> dict[str, str]:
        board = self._doc_board()
        nets = self._doc_call("net classes", board.get_nets)
        if not nets:
            return {}
        classes = self._doc_call("net classes", lambda: board.get_netclass_for_nets(nets))
        return {name: c.name for name, c in classes.items()}

    def stackup(self) -> list[dict]:
        k = _kipy()
        board = self._doc_board()
        out: list[dict] = []
        diel = 0
        for layer in self._doc_call("stackup", board.get_stackup).layers:
            p = layer.proto
            mm = p.thickness.value_nm / 1e6
            if p.type == k.BSLT.BSLT_COPPER:
                out.append({"name": k.canonical_name(p.layer), "type": "copper", "thickness_mm": mm, "parts": []})
            elif p.type == k.BSLT.BSLT_DIELECTRIC:
                diel += 1
                parts = [{"thickness_mm": d.thickness.value_nm / 1e6, "epsilon_r": d.epsilon_r, "loss_tangent": d.loss_tangent}
                         for d in p.dielectric.layer]
                out.append({"name": f"dielectric {diel}", "type": "dielectric", "thickness_mm": mm, "parts": parts})
            else:
                name = k.canonical_name(p.layer) if p.layer != k.BoardLayer.BL_UNDEFINED else p.user_name
                out.append({"name": name or p.user_name, "type": "other", "thickness_mm": mm, "parts": []})
        return out

    def layer_enabled(self, name: str) -> bool:
        k = _kipy()
        board = self._doc_board()
        layer = k.layer_from_canonical_name(name)
        if layer == k.BoardLayer.BL_UNKNOWN:
            raise PortError(NOT_SUPPORTED, f"not supported by this KiCad: unknown layer {name}")
        return layer in self._doc_call("layers", board.get_enabled_layers)

    # ---- markers (User.Comments) ---------------------------------------------------------
    # A marker is a text on Cmts.User whose value starts with `CopperEM ` and the circle on Cmts.User drawn for it,
    # recognised by where place_markers puts the text: MARKER_GAP_MM right of the circle, on its centre line (within
    # MATCH_NM). Only such pairs are ever removed. A group named `CopperEM markers` goes with them only when it holds
    # markers and nothing else; otherwise its markers go and the group, with everything else in it, stays.
    def _marker_shapes(self, m: Marker) -> list:
        """The circle and the text of a marker, every attribute set (no style left at a zero value for KiCad)."""
        k = _kipy()
        cmts = k.BoardLayer.BL_Cmts_User
        c = k.BoardCircle()
        c.layer = cmts
        c.center = k.Vector2.from_xy(k.from_mm(m.x_mm), k.from_mm(m.y_mm))
        c.radius_point = k.Vector2.from_xy(k.from_mm(m.x_mm + m.r_mm), k.from_mm(m.y_mm))
        c.attributes.stroke.width = k.from_mm(MARKER_LINE_MM)
        c.attributes.stroke.style = k.SLS_SOLID
        c.attributes.fill.filled = False
        t = k.BoardText()
        t.layer = cmts
        t.value = m.label
        t.position = k.Vector2.from_xy(k.from_mm(m.x_mm + m.r_mm + MARKER_GAP_MM), k.from_mm(m.y_mm))
        a = t.attributes
        a.size = k.Vector2.from_xy(k.from_mm(MARKER_TEXT_MM), k.from_mm(MARKER_TEXT_MM))
        a.stroke_width = k.from_mm(MARKER_TEXT_LINE_MM)
        a.horizontal_alignment, a.vertical_alignment = k.HA_LEFT, k.VA_CENTER
        a.line_spacing = 1.0
        return [c, t]

    def _marker_groups(self, board) -> list:
        """The groups named `CopperEM markers` (their member ids only: nothing else is read)."""
        k = _kipy()
        return [g for g in board.get_items(types=[k.GROUP]) if g.name == MARKER_GROUP]

    def _scan(self, board) -> tuple[set[str], list, list]:
        """(ids of every shape and text on Cmts.User, the markers there as [circle, text] pairs, the groups named
        `CopperEM markers`)."""
        k = _kipy()
        cmts = k.BoardLayer.BL_Cmts_User
        items = [it for it in [*board.get_shapes(), *board.get_text()] if it.layer == cmts]
        gap = k.from_mm(MARKER_GAP_MM)
        circles = _Near()
        for c in items:
            if isinstance(c, k.BoardCircle):  # keyed by where its text would start
                circles.put((c.center.x + round(c.radius()) + gap, c.center.y), c)
        pairs = []
        for t in items:
            if isinstance(t, k.BoardText) and t.value.startswith(MARKER_PREFIX):
                c = circles.take((t.position.x, t.position.y))
                if c is not None:
                    pairs.append([c, t])
        return {it.id.value for it in items}, pairs, self._marker_groups(board)

    def _to_remove(self, pairs: list, groups: list) -> tuple[list, list]:
        """(the marker items, the groups to remove with them: those that hold markers and nothing else; a group that
        looks empty is left alone, as its members may just not have been reported)."""
        items = [it for pair in pairs for it in pair]
        ids = {it.id.value for it in items}
        whole = []
        for g in groups:
            members = [i.value for i in g.proto.items]
            others = [m for m in members if m not in ids]
            if others:
                self._log(f"link: group '{MARKER_GROUP}' {g.id.value} holds {len(others)} item(s) that are not "
                          "CopperEM markers: the group and those items are left alone, only its markers are removed")
            elif members:
                whole.append(g)
        return items, whole

    def _create(self, board, items, what: str = "markers"):
        """create_items; KiCad refusing an item (kipy cannot unpack the empty result: ValueError) is 2003, not 2001."""
        try:
            return board.create_items(items)
        except ValueError as e:
            raise PortError(NOT_SUPPORTED, f"not supported by this KiCad: {what} (KiCad did not create them: "
                                           f"{self._scrub(str(e))})") from None

    def _in_commit(self, board, work, message: str = COMMIT_MESSAGE) -> None:
        """Run `work` inside one commit; whatever fails before push_commit drops the commit (never left open)."""
        commit = board.begin_commit()
        try:
            work()
            board.push_commit(commit, message)
        except BaseException:
            with contextlib.suppress(Exception):
                board.drop_commit(commit)
            raise

    def place_markers(self, markers: list[Marker]) -> int:
        board = self._doc_board()
        before, pairs, groups = self._doc_call("markers", lambda: self._scan(board))
        old, whole = self._to_remove(pairs, groups)
        if not markers and not old and not whole:
            return 0
        new = [it for m in markers for it in self._marker_shapes(m)]

        def work() -> None:
            if old or whole:
                board.remove_items([*old, *whole])
            if new:
                self._create(board, new)

        self._doc_call("markers", lambda: self._in_commit(board, work))
        if new:
            self._doc_call("markers", lambda: self._group_new(board, new, before, {g.id.value for g in groups}))
        return len(markers)

    def _group_new(self, board, new: list, before: set[str], groups_before: set[str]) -> None:
        """Group the items this call created. A group holds only items that exist, so this comes after push_commit,
        and their ids come from the board: each created item is matched there by what it is (a text by label and
        position, a circle by centre and radius, within MATCH_NM) among the Cmts.User items not there `before`, so
        nothing else drawn meanwhile is taken. The group is confirmed on the board. Any failure removes the created
        items again (best effort, logged) and raises: what cannot be removed is an ungrouped marker, which
        clear_markers still finds."""
        k = _kipy()
        fresh: list = []
        try:
            fresh = self._find_new(board, new, before)
            if len(fresh) != len(new):
                raise PortError(NOT_SUPPORTED, f"not supported by this KiCad: markers (KiCad created {len(fresh)} of "
                                               f"{len(new)} marker items)")
            g = k.Group()
            g.proto.name = MARKER_GROUP
            g.items = fresh
            self._create(board, g)
            ids = {it.id.value for it in fresh}
            if not any({i.value for i in h.proto.items} == ids for h in self._marker_groups(board)):
                raise PortError(NOT_SUPPORTED, "not supported by this KiCad: markers (KiCad made no group)")
        except BaseException as e:
            self._remove_new(board, fresh, groups_before, e)
            raise

    def _find_new(self, board, new: list, before: set[str]) -> list:
        """The board's items that are the ones in `new` (created by this call), each matched once."""
        k = _kipy()
        cmts = k.BoardLayer.BL_Cmts_User
        found = _Near()
        for it in [*board.get_shapes(), *board.get_text()]:
            if it.layer == cmts and it.id.value not in before and (key := _match_key(it)) is not None:
                found.put(key, it)
        return [it for it in (found.take(_match_key(want)) for want in new) if it is not None]

    def _remove_new(self, board, fresh: list, groups_before: set[str], why: BaseException) -> None:
        """After a failed group step: remove the items this call created, and a `CopperEM markers` group made
        meanwhile holding only them. Best effort, logged."""
        what = f"{type(why).__name__}: {self._scrub(str(why))}"
        ids = {it.id.value for it in fresh}
        made: list = []
        with contextlib.suppress(Exception):
            made = [g for g in self._marker_groups(board)
                    if g.id.value not in groups_before and {i.value for i in g.proto.items} <= ids]
        if not fresh and not made:
            self._log(f"link: markers placed but not grouped ({what}): link.markers.clear removes them")
            return
        try:
            board.remove_items([*fresh, *made])
            self._log(f"link: markers not grouped ({what}): the {len(fresh)} new marker items were removed again")
        except Exception as e:  # noqa: BLE001 - best effort
            self._log(f"link: markers not grouped ({what}), and removing them again failed ({type(e).__name__}): "
                      "link.markers.clear removes them")

    def clear_markers(self) -> int:
        board = self._doc_board()
        _, pairs, groups = self._doc_call("markers", lambda: self._scan(board))
        old, whole = self._to_remove(pairs, groups)
        if not old and not whole:
            return 0
        self._doc_call("markers", lambda: self._in_commit(board, lambda: board.remove_items([*old, *whole])))
        return len(old)

    # ---- the voltage-drop map (User.Comments) ---------------------------------------------
    def _maps(self, board) -> list:
        """CopperEM's maps on the board: reference images whose PNG carries its mark. A user's images never do."""
        return [im for im in board.get_reference_images() if MAP_MARK in im.image_data]

    def show_map(self, image: MapImage) -> None:
        k = _kipy()
        board = self._doc_board()
        old = self._doc_call("map", lambda: self._maps(board))
        im = k.ReferenceImage()
        im.layer = k.BoardLayer.BL_Cmts_User
        im.position = k.Vector2.from_xy(k.from_mm(image.cx_mm), k.from_mm(image.cy_mm))
        im.image_scale = image.mm_per_px / IMAGE_MM_PER_PX
        im.image_data = image.png

        def work() -> None:
            if old:
                board.remove_items(old)
            self._create(board, [im], "map")

        self._doc_call("map", lambda: self._in_commit(board, work, MAP_MESSAGE))
        if len(self._doc_call("map", lambda: self._maps(board))) != 1:
            with contextlib.suppress(PortError):
                self.clear_map()
            raise PortError(NOT_SUPPORTED, "not supported by this KiCad: map (KiCad did not keep the image)")
        try:
            self._doc_call("map view", lambda: self._show_only_map(board))
        except PortError as e:  # the map is on the board: only harder to read
            self._log(f"link: the layers could not be hidden behind the map: {e}")

    def frame_map(self) -> None:
        """Frame the view on the map: KiCad can only frame what is selected, so it is selected for that moment."""
        board = self._doc_board()

        def pick() -> None:
            board.clear_selection()
            board.add_to_selection(self._maps(board))
        self._doc_call("map view", pick)
        try:
            self.zoom_to_selection()
        finally:
            self._doc_call("map view", board.clear_selection)

    def _shown(self, board) -> set[int]:
        """The visible layers among the board's own (KiCad also lists layers the board does not have)."""
        return set(board.get_visible_layers()) & set(board.get_enabled_layers())

    def _show_only_map(self, board) -> None:
        k = _kipy()
        enabled = set(board.get_enabled_layers())
        view = {k.layer_from_canonical_name(n) for n in MAP_VIEW} & enabled
        shown = self._shown(board)
        if self._view is None or shown != self._view[1]:
            self._view = (shown, view, board.get_active_layer())
        board.set_active_layer(k.BoardLayer.BL_Cmts_User)
        board.set_visible_layers(sorted(view))

    def clear_map(self) -> int:
        board = self._doc_board()
        old = self._doc_call("map", lambda: self._maps(board))
        if old:
            self._doc_call("map", lambda: self._in_commit(board, lambda: board.remove_items(old), MAP_MESSAGE))
        saved, self._view = self._view, None
        if saved is not None:
            before, during, active = saved

            def restore() -> None:
                if self._shown(board) == during:  # else the user chose other layers meanwhile: theirs stay
                    board.set_visible_layers(sorted(before))
                    board.set_active_layer(active)

            try:
                self._doc_call("map view", restore)
            except PortError as e:
                self._log(f"link: the layers shown before the map could not be restored: {e}")
        return len(old)

    # ---- calls and their errors ---------------------------------------------------------
    def _doc_board(self):
        if self._board is None:
            self.board_doc()
        if self._board is None:
            raise PortError(NO_BOARD, "no board open in KiCad")
        return self._board

    def _doc_call(self, what: str, fn, timeout_ms: int | None = None):
        """A call on the board: KiCad's "no handler" for a board that is no longer open is 2004, not 2003."""
        try:
            return self._call(what, fn, timeout_ms)
        except PortError as e:
            if e.code != NOT_SUPPORTED or self._board is None:
                raise
            doc = self._board.document
            if doc in self._call(what, lambda: list(self._kicad.get_open_documents(_kipy().PCB))):
                raise
            self._board = None
            raise PortError(NO_BOARD, "no board open in KiCad: the board was closed or another one opened") from None

    def _call(self, what: str, fn, timeout_ms: int | None = None):
        """Run a kipy call; `timeout_ms` replaces the socket's timeout for this call only."""
        if timeout_ms is None or timeout_ms == self._timeout_ms:
            return self._call_now(what, fn, self._timeout_ms)
        conn = getattr(getattr(self._kicad, "_client", None), "_conn", None)
        if conn is None:
            return self._call_now(what, fn, self._timeout_ms)
        saved = conn.recv_timeout, conn.send_timeout
        conn.recv_timeout = conn.send_timeout = timeout_ms
        try:
            return self._call_now(what, fn, timeout_ms)
        finally:
            with contextlib.suppress(Exception):  # the socket may be closed by now
                conn.recv_timeout, conn.send_timeout = saved

    def _call_now(self, what: str, fn, timeout_ms: int):
        if self._kicad is None:
            raise PortError(NOT_CONNECTED, "not connected to KiCad")
        if self._peer_gone():
            raise PortError(NOT_REACHABLE, "KiCad not reachable: the connection to KiCad closed")
        k = _kipy()
        try:
            return fn()
        except k.ApiError as e:
            raise self._api_error(e, what) from None
        except k.KipyConnectionError as e:
            if isinstance(e.__context__, k.Timeout):
                if self._peer_gone():
                    raise PortError(NOT_REACHABLE, "KiCad not reachable: the connection to KiCad closed") from None
                raise PortError(BUSY, f"KiCad busy: no answer within {timeout_ms} ms") from None
            raise PortError(NOT_REACHABLE, f"KiCad not reachable: {self._scrub(str(e.__context__ or e))}") from None
        except PortError:
            raise
        except Exception as e:  # noqa: BLE001 - anything else from kipy: treated as lost, and logged
            self._log(self._scrub(f"link: unexpected {type(e).__name__} from a KiCad call ({what}): {e}\n"
                                  f"{traceback.format_exc(limit=4)}"))
            raise PortError(NOT_REACHABLE, f"KiCad not reachable: unexpected {type(e).__name__} ({what})") from None

    def _api_error(self, e, what: str) -> PortError:
        s = _kipy().Status
        msg = self._scrub(e.raw_message or str(e))
        if e.code in (s.AS_UNHANDLED, s.AS_UNIMPLEMENTED, s.AS_BAD_REQUEST):
            return PortError(NOT_SUPPORTED, f"not supported by this KiCad: {what} ({msg})")
        if e.code in (s.AS_BUSY, s.AS_NOT_READY, s.AS_TIMEOUT):
            return PortError(BUSY, f"KiCad busy: {msg}")
        if e.code == s.AS_TOKEN_MISMATCH:
            return PortError(NOT_REACHABLE, "KiCad not reachable: the KiCad at this socket is another instance "
                                            "(token mismatch)")
        self._log(f"link: unexpected KiCad status {e.code} ({what}): {msg}")
        return PortError(NOT_REACHABLE, f"KiCad not reachable: unexpected answer from KiCad ({what}: {msg})")

    def _peer_gone(self) -> bool:
        """The client's socket has lost its connection to KiCad (KiCad closed, crashed, or its API was turned off)."""
        client = getattr(self._kicad, "_client", None)
        if not getattr(client, "connected", False):
            return False
        pipes = getattr(getattr(client, "_conn", None), "pipes", None)
        return pipes is not None and len(pipes) == 0

    def _scrub(self, text: str) -> str:
        for s in self._secrets:
            text = text.replace(s, "***")
        return text
