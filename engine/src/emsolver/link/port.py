"""The link's view of KiCad: the KicadPort interface, its data types and errors.

The server (link/server.py) talks only to a KicadPort; kipy_port.py implements it over kicad-python and the tests
use an in-memory fake. Every method raises PortError with one of the link error codes below.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

NOT_REACHABLE = 2001  # KiCad not reachable (gone, crashed, API off, another instance at the socket)
VERSION_UNSUPPORTED = 2002  # KiCad older than 10.0
NOT_SUPPORTED = 2003  # not supported by this KiCad
NO_BOARD = 2004  # no board open in KiCad (or the board addressed is no longer open)
COMMENTS_OFF = 2005  # User.Comments layer is off
BUSY = 2006  # KiCad busy (timeout, not ready)
NOT_CONNECTED = 2007  # not connected


class PortError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class BoardDoc:
    """The board open in KiCad: its file name ("" for a board never saved), path (None then) and project folder."""
    name: str
    path: str | None
    project_dir: str | None


@dataclass(frozen=True)
class SelItem:
    """An item of KiCad's selection. kind: footprint pad track arc via zone other. `ref` is set for footprints;
    `layer` for footprints, tracks, arcs and zones (a zone on several layers is one SelItem per layer)."""
    kind: str
    uuid: str
    net: str = ""
    ref: str = ""
    layer: str = ""


class KicadPort(Protocol):
    def connect(self, socket: str, token: str, timeout_ms: int) -> None:
        """Connect to the KiCad API at `socket` (an ipc:// address) and check that it answers."""

    def close(self) -> None:
        """Drop the connection (never raises)."""

    def version(self) -> tuple[int, int, int, str]:
        """The connected KiCad's version: major, minor, patch and its full version string."""

    def api_version(self) -> str:
        """The KiCad API version the client library was built for, e.g. "10.0.8"."""

    def board_doc(self) -> BoardDoc | None:
        """The board open in KiCad's PCB editor, None when there is none."""

    def selection(self) -> list[SelItem]:
        """KiCad's current selection on that board."""

    def select(self, uuids: list[str], zones: list[tuple[str, str]], nets: list[str]) -> int:
        """Replace KiCad's selection, in one clear and one add, with the items of `uuids` (unknown ones skipped), the
        copper zones of each (net, layer) and the tracks, arcs and vias of each net; returns how many were selected.
        Nothing to select clears the selection."""

    def zoom_to_selection(self) -> None:
        """Frame KiCad's view on its selection."""
