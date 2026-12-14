"""KicadPort over kicad-python (kipy) 0.9.3: the only module that imports kipy, and only once a KipyPort is made.

A thin adapter: kipy calls, and their errors mapped to the link codes. It only reads and selects; it never calls
anything that changes the board. Behaviour of KiCad 10.0.9 it relies on (checked on the rig):
- KiCad answers "no handler" (AS_UNHANDLED) both for a command it does not know and for a document that is no longer
  open, so an AS_UNHANDLED on a board call is checked against the open documents (2004 when the board is gone).
- When KiCad dies, a request already sent waits for the whole timeout (NNG Req0 keeps it for a resend). So the
  socket is closed the moment its last pipe goes (a pipe-remove callback): the waiting call then fails at once with
  "Closed", which is 2001, and a call made later finds no pipe left (checked before every call).
- AddToSelection takes item ids, skips unknown ones and returns the resulting selection.
- A board never saved has board_filename "" and project path "".
"""

from __future__ import annotations

import contextlib
import os
import sys
import threading
import traceback
from collections.abc import Callable
from types import SimpleNamespace

from .port import BUSY, NO_BOARD, NOT_CONNECTED, NOT_REACHABLE, NOT_SUPPORTED, BoardDoc, PortError, SelItem

CLIENT_NAME = "copperem"
ZOOM_ACTION = "common.Control.zoomFitSelection"
_K: SimpleNamespace | None = None


def _kipy() -> SimpleNamespace:
    """The kipy names this module uses, imported on first use (never by `import emsolver`)."""
    global _K
    if _K is None:
        import pynng
        from kipy import KiCad
        from kipy.board import Board
        from kipy.board_types import ArcTrack, FootprintInstance, Pad, Track, Via, Zone
        from kipy.errors import ApiError
        from kipy.errors import ConnectionError as KipyConnectionError
        from kipy.proto.board.board_types_pb2 import ZoneType
        from kipy.proto.common import ApiStatusCode
        from kipy.proto.common.commands.editor_commands_pb2 import RunActionStatus
        from kipy.proto.common.types import KIID, DocumentType, KiCadObjectType
        from kipy.util.board_layer import canonical_name

        _K = SimpleNamespace(
            Timeout=pynng.exceptions.Timeout, KiCad=KiCad, Board=Board, ArcTrack=ArcTrack,
            FootprintInstance=FootprintInstance, Pad=Pad, Track=Track, Via=Via, Zone=Zone, ApiError=ApiError,
            KipyConnectionError=KipyConnectionError, ZT_COPPER=ZoneType.ZT_COPPER, Status=ApiStatusCode,
            RAS_OK=RunActionStatus.RAS_OK, RAS_FRAME_NOT_OPEN=RunActionStatus.RAS_FRAME_NOT_OPEN, KIID=KIID,
            PCB=DocumentType.DOCTYPE_PCB, COPPER_ITEMS=[KiCadObjectType.KOT_PCB_TRACE, KiCadObjectType.KOT_PCB_ARC,
                                                        KiCadObjectType.KOT_PCB_VIA],
            canonical_name=canonical_name)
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

    # ---- calls and their errors ---------------------------------------------------------
    def _doc_board(self):
        if self._board is None:
            self.board_doc()
        if self._board is None:
            raise PortError(NO_BOARD, "no board open in KiCad")
        return self._board

    def _doc_call(self, what: str, fn):
        """A call on the board: KiCad's "no handler" for a board that is no longer open is 2004, not 2003."""
        try:
            return self._call(what, fn)
        except PortError as e:
            if e.code != NOT_SUPPORTED or self._board is None:
                raise
            doc = self._board.document
            if doc in self._call(what, lambda: list(self._kicad.get_open_documents(_kipy().PCB))):
                raise
            self._board = None
            raise PortError(NO_BOARD, "no board open in KiCad: the board was closed or another one opened") from None

    def _call(self, what: str, fn):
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
                raise PortError(BUSY, f"KiCad busy: no answer within {self._timeout_ms} ms") from None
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
