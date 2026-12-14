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


@dataclass(frozen=True)
class Marker:
    """A marker for User.Comments: a circle of radius `r_mm` at (x_mm, y_mm) and a text `label` beside it."""
    label: str
    x_mm: float
    y_mm: float
    r_mm: float = 1.5


MARKER_GROUP = "CopperEM markers"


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

    def board_text(self) -> str:
        """The open board as KiCad's board file text (SaveDocumentToString), with its unsaved edits. Large and slow
        on a big board: the adapter gives this call 30 s instead of the default timeout."""

    def refill(self) -> None:
        """Refill every zone of the open board and wait for it (RefillZones, blocking); the adapter allows 60 s. One of
        the two calls that change the board, only from the user's button."""

    def netclasses(self) -> dict[str, str]:
        """Net name -> KiCad net class name, for every net of the open board."""

    def stackup(self) -> list[dict]:
        """The board's stackup in KiCad's order: {name, type: copper|dielectric|other, thickness_mm,
        parts: [{thickness_mm, epsilon_r, loss_tangent}]} (`parts` on dielectric layers only)."""

    def layer_enabled(self, name: str) -> bool:
        """Whether the board has the layer enabled; `name` is a KiCad canonical layer name, e.g. "Cmts.User"."""

    def place_markers(self, markers: list[Marker]) -> int:
        """Replace the items of every `CopperEM markers` group with these markers, on Cmts.User, as one undo step
        (the group is made right after). Returns how many markers were placed. The second of the two calls that
        change the board. Never enables a layer: the caller has checked that Cmts.User is on."""

    def clear_markers(self) -> int:
        """Remove every `CopperEM markers` group and the items it holds (Cmts.User items only), in one commit;
        returns how many items were removed (groups not counted). No group: 0 and no commit."""
