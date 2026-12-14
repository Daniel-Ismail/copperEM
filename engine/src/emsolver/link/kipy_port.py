"""KicadPort over kicad-python (kipy) 0.9.3: the only module that imports kipy, and only once a KipyPort is made.

A thin adapter: kipy calls, and their errors mapped to the link codes. It reads and selects. Only two calls change
the board, each only from a user's button press: `refill_zones` (refill) and creating/removing the marker items and
their group on Cmts.User (place_markers, clear_markers). It never enables a layer, saves, reverts or updates items.
Behaviour of KiCad 10.0.9 it relies on (checked on the rig):
- KiCad answers "no handler" (AS_UNHANDLED) both for a command it does not know and for a document that is no longer
  open, so an AS_UNHANDLED on a board call is checked against the open documents (2004 when the board is gone).
- When KiCad dies, a request already sent waits for the whole timeout (NNG Req0 keeps it for a resend). So the
  socket is closed the moment its last pipe goes (a pipe-remove callback): the waiting call then fails at once with
  "Closed", which is 2001, and a call made later finds no pipe left (checked before every call).
- AddToSelection takes item ids, skips unknown ones and returns the resulting selection.
- A board never saved has board_filename "" and project path "".
- Items created inside an open commit come back with empty ids, and a group made in that commit fails silently: the
  group is created after push_commit, from the items that were not on Cmts.User before.
- Per-call timeouts: the board text 30 s, a refill 60 s, everything else the connect timeout (3 s by default).
"""

from __future__ import annotations

import contextlib
import os
import sys
import threading
import time
import traceback
from collections.abc import Callable
from types import SimpleNamespace

from .port import (
    BUSY,
    MARKER_GROUP,
    NO_BOARD,
    NOT_CONNECTED,
    NOT_REACHABLE,
    NOT_SUPPORTED,
    BoardDoc,
    Marker,
    PortError,
    SelItem,
)

CLIENT_NAME = "copperem"
ZOOM_ACTION = "common.Control.zoomFitSelection"
TEXT_TIMEOUT_MS = 30000  # SaveDocumentToString on a big board
REFILL_TIMEOUT_MS = 60000
MARKER_LINE_MM, MARKER_TEXT_MM = 0.15, 1.0
COMMIT_MESSAGE = "CopperEM: markers"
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
            Track,
            Via,
            Zone,
        )
        from kipy.errors import ApiError
        from kipy.errors import ConnectionError as KipyConnectionError
        from kipy.geometry import Vector2
        from kipy.proto.board.board_pb2 import BoardStackupLayerType
        from kipy.proto.board.board_types_pb2 import BoardLayer, ZoneType
        from kipy.proto.common import ApiStatusCode
        from kipy.proto.common.commands.editor_commands_pb2 import RunActionStatus
        from kipy.proto.common.types import KIID, DocumentType, KiCadObjectType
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
            BoardCircle=BoardCircle, BoardText=BoardText, Group=Group, Vector2=Vector2, BoardLayer=BoardLayer,
            BSLT=BoardStackupLayerType)
    return _K


def _stderr(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


class _Ref:
    """An item reference for Board.add_to_selection, which reads only `.id`."""

    __slots__ = ("id",)

    def __init__(self, kiid):
        self.id = kiid


class KipyPort:
    def __init__(self, log: Callable[[str], None] = _stderr):
        _kipy()
        self._log = log
        self._kicad = None  # kipy.KiCad once connected
        self._board = None  # kipy.Board of the document board_doc() last saw
        self._secrets: list[str] = []  # every token given to connect, kept out of log lines and messages
        self._timeout_ms = 0
        self._version: tuple[int, int, int, str] | None = None

    # ---- KicadPort ----------------------------------------------------------------------
    def connect(self, socket: str, token: str, timeout_ms: int) -> None:
        k = _kipy()
        self.close()
        self._timeout_ms = timeout_ms
        if token and token not in self._secrets:
            self._secrets.append(token)
        self._kicad = k.KiCad(socket_path=socket, client_name=CLIENT_NAME, kicad_token=token, timeout_ms=timeout_ms)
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
            add(lambda _pipe: threading.Thread(target=conn.close, daemon=True, name="link-peer-lost").start())
        except Exception as e:  # noqa: BLE001
            raise PortError(NOT_REACHABLE, f"KiCad not reachable: cannot watch the KiCad connection "
                                           f"({type(e).__name__})") from None

    def close(self) -> None:
        conn = getattr(getattr(self._kicad, "_client", None), "_conn", None)
        if conn is not None:
            with contextlib.suppress(Exception):  # closing must not fail
                conn.close()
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
        name, project = d.board_filename, d.project.path
        return BoardDoc(name=name, path=os.path.join(project, name) if name and project else None,
                        project_dir=project or None)

    def selection(self) -> list[SelItem]:
        k = _kipy()
        board = self._doc_board()
        out: list[SelItem] = []
        for it in self._doc_call("selection", board.get_selection):
            uid = it.id.value
            if isinstance(it, k.FootprintInstance):
                out.append(SelItem("footprint", uid, ref=it.reference_field.text.value, layer=k.canonical_name(it.layer)))
            elif isinstance(it, k.Pad):
                out.append(SelItem("pad", uid, net=it.net.name))
            elif isinstance(it, (k.Track, k.ArcTrack)):
                kind = "track" if isinstance(it, k.Track) else "arc"
                out.append(SelItem(kind, uid, net=it.net.name, layer=k.canonical_name(it.layer)))
            elif isinstance(it, k.Via):
                out.append(SelItem("via", uid, net=it.net.name))
            elif isinstance(it, k.Zone) and it.type == k.ZT_COPPER:
                out += [SelItem("zone", uid, net=it.net.name, layer=k.canonical_name(layer)) for layer in it.layers]
            else:
                out.append(SelItem("other", uid))
        return out

    def select(self, uuids: list[str], zones: list[tuple[str, str]], nets: list[str]) -> int:
        k = _kipy()
        board = self._doc_board()
        ids = list(uuids)
        if zones:
            want = set(zones)
            for z in self._doc_call("select", board.get_zones):
                if z.type == k.ZT_COPPER and any((z.net.name, k.canonical_name(layer)) in want for layer in z.layers):
                    ids.append(z.id.value)
        if nets:
            want_nets = set(nets)
            items = self._doc_call("select", lambda: board.get_items(types=k.COPPER_ITEMS))
            ids += [it.id.value for it in items if it.net.name in want_nets]
        ids = list(dict.fromkeys(ids))

        def replace() -> int:  # one ClearSelection, one AddToSelection with every id
            board.clear_selection()
            return len(board.add_to_selection([_Ref(k.KIID(value=u)) for u in ids])) if ids else 0

        return self._doc_call("select", replace)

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
        board = self._doc_board()
        deadline = time.monotonic() + REFILL_TIMEOUT_MS / 1000

        def run() -> None:
            k = _kipy()
            board.refill_zones(block=False)  # kipy's own wait loop never ends while KiCad answers busy: wait here
            while True:
                time.sleep(0.25)
                try:
                    self._kicad.ping()
                    return
                except k.ApiError as e:
                    if e.code != k.Status.AS_BUSY:
                        raise
                except k.KipyConnectionError as e:
                    if not isinstance(e.__context__, k.Timeout):
                        raise
                if time.monotonic() > deadline:
                    raise PortError(BUSY, f"KiCad busy: the zone refill did not finish within {REFILL_TIMEOUT_MS // 1000} s")

        self._doc_call("refill", run, timeout_ms=REFILL_TIMEOUT_MS)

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
    def _marker_items(self, board):
        """(groups named `CopperEM markers`, their Cmts.User members); a member on another layer is skipped and logged."""
        k = _kipy()
        groups = [g for g in self._call("markers", board.get_groups) if g.name == MARKER_GROUP]
        members = []
        for g in groups:
            for it in g.items:
                if getattr(it, "layer", None) == k.BoardLayer.BL_Cmts_User:
                    members.append(it)
                else:
                    self._log(f"link: marker group member {it.id.value} is not on Cmts.User: left alone")
        return groups, members

    def _cmts_ids(self, board) -> set[str]:
        """Ids of the shapes and texts on Cmts.User."""
        cmts = _kipy().BoardLayer.BL_Cmts_User
        return {it.id.value for it in [*board.get_shapes(), *board.get_text()] if it.layer == cmts}

    def _in_commit(self, board, work) -> None:
        """Run `work` inside one commit; whatever fails before push_commit drops the commit (never left open)."""
        commit = board.begin_commit()
        try:
            work()
            board.push_commit(commit, COMMIT_MESSAGE)
        except BaseException:
            with contextlib.suppress(Exception):
                board.drop_commit(commit)
            raise

    def place_markers(self, markers: list[Marker]) -> int:
        k = _kipy()
        board = self._doc_board()
        cmts = k.BoardLayer.BL_Cmts_User
        groups, old = self._doc_call("markers", lambda: self._marker_items(board))
        if not markers and not groups:
            return 0
        before = self._doc_call("markers", lambda: self._cmts_ids(board))
        new = []
        for m in markers:
            c = k.BoardCircle()
            c.layer = cmts
            c.center = k.Vector2.from_xy(k.from_mm(m.x_mm), k.from_mm(m.y_mm))
            c.radius_point = k.Vector2.from_xy(k.from_mm(m.x_mm + m.r_mm), k.from_mm(m.y_mm))
            c.attributes.stroke.width = k.from_mm(MARKER_LINE_MM)
            t = k.BoardText()
            t.layer = cmts
            t.value = m.label
            t.position = k.Vector2.from_xy(k.from_mm(m.x_mm + m.r_mm + 0.5), k.from_mm(m.y_mm))
            t.attributes.size = k.Vector2.from_xy(k.from_mm(MARKER_TEXT_MM), k.from_mm(MARKER_TEXT_MM))
            new += [c, t]

        def work() -> None:
            if groups:
                board.remove_items([*old, *groups])
            if new:
                board.create_items(new)

        self._doc_call("markers", lambda: self._in_commit(board, work))
        if new:
            self._doc_call("markers", lambda: self._group_new(board, before))
        return len(markers)

    def _group_new(self, board, before: set[str]) -> None:
        """Group the Cmts.User items that were not there before (a group can only hold items that exist, so this is
        after push_commit). When KiCad does not make the group, the new items are removed again: an ungrouped marker
        could never be cleared."""
        k = _kipy()
        cmts = k.BoardLayer.BL_Cmts_User
        fresh = [it for it in [*board.get_shapes(), *board.get_text()] if it.layer == cmts and it.id.value not in before]
        g = k.Group()
        g._proto.name = MARKER_GROUP
        g.items = fresh
        made = board.create_items(g) if fresh else []
        if not made:
            with contextlib.suppress(Exception):
                board.remove_items(fresh)
            raise PortError(NOT_SUPPORTED, "not supported by this KiCad: markers (KiCad made no group)")

    def clear_markers(self) -> int:
        board = self._doc_board()
        groups, members = self._doc_call("markers", lambda: self._marker_items(board))
        if not groups:
            return 0
        self._doc_call("markers", lambda: self._in_commit(board, lambda: board.remove_items([*members, *groups])))
        return len(members)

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
