"""FakePort: an in-memory KiCad for the link's tests (the KicadPort interface of emsolver.link.port).

A board of items (SelItem, a zone on several layers is one item per layer), KiCad's selection, a version, and
failure injection: `fail_next(code)`, `go_away()` / `come_back()` (KiCad closes and starts again),
`set_board(BoardDoc | None)` and `kicad_select(uuids)` (the user selects in KiCad). Thread-safe: the link's poller
calls it while a test changes it.

FakeKipyBoard: a kipy Board in memory (real kipy items, every edit recorded) for the adapter's own marker code;
`kipy_port_on(board)` is a KipyPort talking to it. FakePort's markers run that code on such a board.
"""

from __future__ import annotations

import json
import threading
import time
import uuid

from emsolver.link.port import (
    COMMENTS_OFF,
    NO_BOARD,
    NOT_CONNECTED,
    NOT_REACHABLE,
    BoardDoc,
    Marker,
    PortError,
    SelItem,
)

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


DEMO_TEXT = '(kicad_pcb (version 20241229) (generator "pcbnew")\n  (net 0 "")\n  (gr_text "caf\u00e9 \u00b5m" (at 1 2))\n)\n'
DEMO_NETCLASSES = {"GND": "Default", "+3V3": "Power"}
DEMO_STACKUP = [
    {"name": "F.Cu", "type": "copper", "thickness_mm": 0.035, "parts": []},
    {"name": "dielectric 1", "type": "dielectric", "thickness_mm": 0.2,
     "parts": [{"thickness_mm": 0.2, "epsilon_r": 3.9, "loss_tangent": 0.02}]},
    {"name": "B.Cu", "type": "copper", "thickness_mm": 0.035, "parts": []},
]


# ---- a kipy Board in memory, for KipyPort's marker code ----------------------------------------------------------

def _kipy_mod():
    """The kipy names the fake uses (imported when first used, as the adapter does)."""
    from types import SimpleNamespace

    import kipy.board_types as bt
    from kipy.geometry import Vector2
    from kipy.proto.common.types import KiCadObjectType
    from kipy.util.board_layer import canonical_name, layer_from_canonical_name
    from kipy.util.units import from_mm, to_mm

    return SimpleNamespace(bt=bt, Vector2=Vector2, KOT=KiCadObjectType, canonical_name=canonical_name,
                           layer_of=layer_from_canonical_name, from_mm=from_mm, to_mm=to_mm)


def _is_group(it) -> bool:
    return type(it).__name__ == "Group"


def _layer_name(it) -> str:
    return "" if _is_group(it) else _kipy_mod().canonical_name(it.layer)


def kipy_text(value: str, at_mm: tuple[float, float], layer: str = "Cmts.User"):
    """A kipy BoardText (no id yet)."""
    m = _kipy_mod()
    t = m.bt.BoardText()
    t.layer, t.value = m.layer_of(layer), value
    t.position = m.Vector2.from_xy(m.from_mm(at_mm[0]), m.from_mm(at_mm[1]))
    return t


def kipy_circle(at_mm: tuple[float, float], r_mm: float, layer: str = "Cmts.User"):
    """A kipy BoardCircle (no id yet)."""
    m = _kipy_mod()
    c = m.bt.BoardCircle()
    c.layer = m.layer_of(layer)
    c.center = m.Vector2.from_xy(m.from_mm(at_mm[0]), m.from_mm(at_mm[1]))
    c.radius_point = m.Vector2.from_xy(m.from_mm(at_mm[0] + r_mm), m.from_mm(at_mm[1]))
    return c


def kipy_segment(start_mm: tuple[float, float], end_mm: tuple[float, float], layer: str = "F.Cu"):
    """A kipy BoardSegment (a graphic line; on a copper layer it is copper)."""
    m = _kipy_mod()
    g = m.bt.BoardSegment()
    g.layer = m.layer_of(layer)
    g.start = m.Vector2.from_xy(m.from_mm(start_mm[0]), m.from_mm(start_mm[1]))
    g.end = m.Vector2.from_xy(m.from_mm(end_mm[0]), m.from_mm(end_mm[1]))
    return g


def kipy_marker(label: str, at_mm: tuple[float, float], r_mm: float = 1.5) -> list:
    """A circle and a text laid out as link.markers.place lays them out (the text 0.5 mm right of the circle)."""
    return [kipy_circle(at_mm, r_mm), kipy_text(label, (at_mm[0] + r_mm + 0.5, at_mm[1]))]


def user_items() -> list:
    """What FakePort's board holds besides markers: a user's note on Cmts.User and a copper segment on F.Cu."""
    return [kipy_text("my note: check C12", (50.0, 50.0)), kipy_segment((0.0, 0.0), (5.0, 0.0), "F.Cu")]


def describe(it) -> str:
    """A short readable form of a kipy item: `circle r=1.5 at=(10.0, 20.0)`, `text <value>`, `group <name>`."""
    m = _kipy_mod()
    if _is_group(it):
        return f"group {it.name}"
    if isinstance(it, m.bt.BoardCircle):
        return f"circle r={m.to_mm(round(it.radius()))} at=({m.to_mm(it.center.x)}, {m.to_mm(it.center.y)})"
    if isinstance(it, m.bt.BoardText):
        return f"text {it.value}"
    return type(it).__name__


def _copy(it):
    return type(it)(proto=it.proto)


def kipy_timeout():
    """What kipy raises when KiCad gives no answer within the socket's timeout."""
    import pynng
    from kipy.errors import ConnectionError as KipyConnectionError

    try:
        raise pynng.exceptions.Timeout("Timed out", 5)
    except pynng.exceptions.Timeout:
        raise KipyConnectionError("Error receiving reply from KiCad: Timed out") from None


class FakeKipyBoard:
    """The calls KipyPort's marker code makes on a kipy Board, in memory, holding real kipy items (BoardCircle,
    BoardText, Group, ...) by id. KiCad's behaviour, as far as the link relies on it (rig and spikes): items created
    inside an open commit come back with empty ids and appear, with new ids, at push_commit; a group is made only of
    items that exist; a deleted item leaves its group. Deleting a group deletes its members too (the worst case: KiCad's
    own Delete does that), so a test sees a group deleted with something else in it. Every edit is recorded.

    Test controls: `add(item)` / `add_group(name, members)` put items on the board as a user would (not recorded as
    edits); `after_push` runs right after a commit is pushed (another client or the user edits then);
    `group_result` "ok", "failed" (KiCad refuses the group: kipy cannot unpack the empty result and raises
    ValueError), "silent" (KiCad answers, no group is made), "phantom" (KiCad answers with a group that is then not
    on the board), "busy" (no answer: kipy's timeout);
    `fail_create_in_commit` makes KiCad refuse the items of a commit; `fail_remove` makes the next N remove_items
    calls time out."""

    def __init__(self, items=()):
        from kipy.proto.common.types import DocumentSpecifier

        self.document = DocumentSpecifier(board_filename="demo.kicad_pcb")
        self.items: dict[str, object] = {}  # id -> item, in the order they appeared
        self.created: list = []  # every item an edit created (groups too)
        self.removed: list = []  # every item an edit removed (groups too)
        self.commits: list[str] = []  # "begin" / "push" / "drop"
        self.messages: list[str] = []  # the message of every pushed commit
        self.after_push = None
        self.group_result = "ok"
        self.fail_create_in_commit = False  # KiCad refuses an item inside the commit (kipy: ValueError)
        self.fail_remove = 0
        self._pending: list | None = None
        layer = _kipy_mod().layer_of
        self.enabled = {layer(n) for n in ("F.Cu", "In1.Cu", "B.Cu", "F.SilkS", "F.CrtYd", "Cmts.User", "Edge.Cuts")}
        self.visible = set(self.enabled)
        self.active = layer("F.Cu")
        for it in items:
            self.add(it)

    # ---- test controls -------------------------------------------------------------------------------------------
    def add(self, item):
        """Put an item on the board as the user would (not an edit of the link)."""
        item = _copy(item)
        item.id.value = item.id.value or str(uuid.uuid4())
        self.items[item.id.value] = item
        return item

    def add_group(self, name: str, members: list):
        """A group the user made (or a group the user drew into), holding `members` (items on the board)."""
        g = _kipy_mod().bt.Group()
        g.proto.name = name
        g.items = members
        return self.add(g)

    def enter_group(self, group, item):
        """The user draws `item` while `group` is entered in KiCad: KiCad puts it in the group."""
        item = self.add(item)
        self.items[group.id.value].proto.items.add(value=item.id.value)
        return item

    def ids(self) -> set[str]:
        return set(self.items)

    def foreign_edits(self, markers=()) -> list[str]:
        """Every edit of an item that is not a marker: removed though neither the link created it nor is it one of
        `markers` (markers a test put on the board), or created off Cmts.User."""
        mine = {it.id.value for it in [*self.created, *markers]}
        cmts = _kipy_mod().layer_of("Cmts.User")
        out = [f"removed {describe(it)}" for it in self.removed if it.id.value not in mine]
        out += [f"created {describe(it)} on {_layer_name(it)}" for it in self.created
                if not _is_group(it) and it.layer != cmts]
        return out

    # ---- the kipy Board calls ------------------------------------------------------------------------------------
    def begin_commit(self):
        assert self._pending is None, "a commit is already open"
        self._pending = []
        self.commits.append("begin")
        return "commit-1"

    def push_commit(self, commit, message: str = ""):
        pending, self._pending = self._pending, None
        assert pending is not None, "no commit open"
        for op, it in pending:
            if op == "create":
                self._create(it)
            else:
                self._remove(it)
        self.commits.append("push")
        self.messages.append(message)
        if self.after_push is not None:
            self.after_push()

    def drop_commit(self, commit):
        self._pending = None
        self.commits.append("drop")

    def create_items(self, items):
        items = [items] if isinstance(items, _kipy_mod().bt.BoardItem) else list(items)
        if self._pending is not None:
            if self.fail_create_in_commit:
                raise ValueError("Can't unpack empty Any protobuf message")
            out = []
            for it in items:
                self._pending.append(("create", _copy(it)))
                back = _copy(it)
                back.id.value = ""  # created inside a commit: it comes back with an empty id
                out.append(back)
            return out
        out = []
        for it in items:
            made = self._make_group(it) if _is_group(it) else _copy(self._create(it))
            if made is not None:
                out.append(made)
        return out

    def _make_group(self, g):
        if self.group_result == "failed" or any(i.value not in self.items for i in g.proto.items):
            raise ValueError("Can't unpack empty Any protobuf message")
        if self.group_result == "busy":
            kipy_timeout()
        if self.group_result == "silent":
            return None
        if self.group_result == "phantom":  # KiCad answers with a group that is not on the board
            back = _copy(g)
            back.id.value = str(uuid.uuid4())
            return back
        return _copy(self._create(g))

    def _create(self, it):
        new = _copy(it)
        new.id.value = str(uuid.uuid4())
        self.items[new.id.value] = new
        self.created.append(new)
        return new

    def remove_items(self, items):
        if self.fail_remove:
            self.fail_remove -= 1
            kipy_timeout()
        ids = [it.id.value for it in (items if isinstance(items, (list, tuple)) else [items])]
        if self._pending is not None:
            self._pending += [("remove", i) for i in ids]
        else:
            for i in ids:
                self._remove(i)

    def _remove(self, item_id: str):
        it = self.items.pop(item_id, None)
        if it is None:  # already gone: KiCad skips it
            return
        self.removed.append(it)
        if _is_group(it):
            for member in [i.value for i in it.proto.items]:
                self._remove(member)
        for g in self.items.values():
            if _is_group(g) and any(i.value == item_id for i in g.proto.items):
                keep = [i.value for i in g.proto.items if i.value != item_id]
                del g.proto.items[:]
                for v in keep:
                    g.proto.items.add(value=v)

    def get_items(self, types):
        m = _kipy_mod()
        bt, KOT = m.bt, m.KOT
        kinds = {KOT.KOT_PCB_GROUP: bt.Group, KOT.KOT_PCB_SHAPE: bt.BoardShape, KOT.KOT_PCB_TEXT: bt.BoardText,
                 KOT.KOT_PCB_TEXTBOX: bt.BoardTextBox}
        want = tuple(kinds[t] for t in ([types] if isinstance(types, int) else types))
        return [_copy(it) for it in self.items.values() if isinstance(it, want)]

    def get_reference_images(self):
        return [_copy(it) for it in self.items.values() if isinstance(it, _kipy_mod().bt.ReferenceImage)]

    def get_enabled_layers(self):
        return list(self.enabled)

    def get_visible_layers(self):
        return [*self.visible, 0]  # KiCad lists layers the board does not have, too

    def set_visible_layers(self, layers):
        self.visible = set(layers) & self.enabled

    def get_active_layer(self):
        return self.active

    def set_active_layer(self, layer):
        self.active = layer

    def get_shapes(self):
        return self.get_items(_kipy_mod().KOT.KOT_PCB_SHAPE)

    def get_text(self):
        KOT = _kipy_mod().KOT
        return self.get_items([KOT.KOT_PCB_TEXT, KOT.KOT_PCB_TEXTBOX])

    def get_groups(self):
        groups = self.get_items(_kipy_mod().KOT.KOT_PCB_GROUP)
        for g in groups:
            g._unwrapped_items = [_copy(self.items[i.value]) for i in g.proto.items if i.value in self.items]
        return groups


def kipy_port_on(board: FakeKipyBoard, log=lambda line: None):
    """A KipyPort whose KiCad is `board` (connected, the board open): the link's real adapter code on the fake."""
    from types import SimpleNamespace

    from emsolver.link.kipy_port import KipyPort

    kp = KipyPort(log=log)
    conn = SimpleNamespace(recv_timeout=3000, send_timeout=3000, pipes=[object()])
    kp._kicad = SimpleNamespace(_client=SimpleNamespace(_conn=conn, connected=True),
                                get_open_documents=lambda doc_type: [board.document])
    kp._board, kp._timeout_ms = board, 3000
    return kp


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
        self.text = DEMO_TEXT  # the board as KiCad would save it
        self.text_hook = None  # called inside board_text (a test advances its clock there)
        self.cmts_on = True  # the User.Comments layer is enabled
        self.netclass_map = dict(DEMO_NETCLASSES)
        self.stackup_layers = [dict(layer) for layer in DEMO_STACKUP]
        self.refills = 0
        self.refill_hook = None
        # markers: the link's own KipyPort marker code on a kipy board in memory, which also holds a user's note on
        # Cmts.User and a copper segment, so a test sees any edit of an item that is not a marker
        self.kipy_board = FakeKipyBoard(user_items())
        self.port_log: list[str] = []  # what that KipyPort logged
        self._markers = kipy_port_on(self.kipy_board, log=self.port_log.append)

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

    # ---- board text, refill, net classes, stackup, markers --------------------------------
    def board_text(self) -> str:
        with self.lock:
            self._enter("board_text")
            if self.board is None:
                raise PortError(NO_BOARD, "no board open in KiCad")
            if self.text_hook:
                self.text_hook()
            return self.text

    def refill(self) -> None:
        with self.lock:
            self._enter("refill")
            if self.board is None:
                raise PortError(NO_BOARD, "no board open in KiCad")
            self.refills += 1
            if self.refill_hook:
                self.refill_hook()

    def netclasses(self) -> dict[str, str]:
        with self.lock:
            self._enter("netclasses")
            return dict(self.netclass_map)

    def stackup(self) -> list[dict]:
        with self.lock:
            self._enter("stackup")
            return [dict(layer) for layer in self.stackup_layers]

    def layer_enabled(self, name: str) -> bool:
        with self.lock:
            self._enter("layer_enabled")
            return name != "Cmts.User" or self.cmts_on

    def place_markers(self, markers: list[Marker]) -> int:
        with self.lock:
            self._enter("place_markers")
            if not self.cmts_on:
                raise PortError(COMMENTS_OFF, "User.Comments is off")
            return self._markers.place_markers(markers)

    def clear_markers(self) -> int:
        with self.lock:
            self._enter("clear_markers")
            return self._markers.clear_markers()

    def frame_map(self) -> None:
        with self.lock:
            self._enter("frame_map")
            self.sel = []
            self.zooms += 1

    def show_map(self, image) -> None:
        with self.lock:
            self._enter("show_map")
            self._markers.show_map(image)

    def clear_map(self) -> int:
        with self.lock:
            self._enter("clear_map")
            return self._markers.clear_map()

    # ---- what the marker calls did to the board ----------------------------------------------------------------
    @property
    def commits(self) -> list[str]:
        """"begin" / "push" / "drop" of every commit, in order."""
        return self.kipy_board.commits

    @property
    def marker_items(self) -> list[tuple[str, str]]:
        """(layer, what) of every item the link created that is still on the board, groups aside."""
        b = self.kipy_board
        mine = {it.id.value for it in b.created}
        return [(_layer_name(it), describe(it)) for i, it in b.items.items() if i in mine and not _is_group(it)]

    @property
    def groups(self) -> list[dict]:
        """{name, items: [id]} of every group on the board."""
        return [{"name": g.name, "items": [i.value for i in g.proto.items]}
                for g in self.kipy_board.items.values() if _is_group(g)]

    @property
    def foreign_edits(self) -> list[str]:
        """Every edit of an item that is not a marker the link made: an item removed that the link did not create,
        or an item created off Cmts.User. Empty when the markers touched nothing else."""
        return self.kipy_board.foreign_edits()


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
