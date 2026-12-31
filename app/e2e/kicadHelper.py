"""The real-KiCad e2e spec's hands on KiCad (app/e2e/kicad.spec.ts). Test rig only: never bundled, never product code.

Each subcommand prints one JSON object on stdout. Nothing here ever has KiCad's token: the rig's KiCad accepts a client
that sends none.

  rig <board>                     start KiCad 10.0.9 on <board> (tools/kicad-rig, the board's folder mounted at its own
                                  path), print {"socket", "display", "board"} once its API is ready, keep it running until
                                  stdin closes, then stop it
  selection <socket>              KiCad's selection: {"items": [{"uuid", "kind", "ref"?}]}
  select-footprint <socket> <ref> clear KiCad's selection and select footprint <ref>: {"uuid"}
  select-track <socket> <net>     clear KiCad's selection and select the longest track of <net>, as a click does: {"uuid"}
  move-track <socket> [<dx_mm>]   move KiCad's first track by dx_mm (default 0.1) in x, an edit only this rig makes:
                                  {"uuid", "dx_mm"}
  maps <socket>                   CopperEM's view of the board: {"images", "visible", "layers"} (the reference images on
                                  the board; how many of its layers are visible, and how many it has)
  screenshot <display> <png>      the rig's X screen to <png>: {"path"}
"""

from __future__ import annotations

import importlib.util
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = Path(os.environ.get("KICAD_RIG_ARTIFACTS") or ROOT / "app" / "test-results" / "kicad-rig")


def _out(doc: dict) -> None:
    sys.stdout.write(json.dumps(doc) + "\n")
    sys.stdout.flush()


def _board(socket: str):
    from kipy import KiCad

    return KiCad(socket_path=socket, timeout_ms=15000).get_board()


def _rig_module():
    spec = importlib.util.spec_from_file_location("kicad_rig_mod", ROOT / "tools" / "kicad-rig" / "rig.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["kicad_rig_mod"] = mod
    spec.loader.exec_module(mod)
    return mod


def cmd_rig(board: str) -> None:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # a kill still stops the container (the context exits)
    with _rig_module().KicadRig(Path(board), same_path=True) as rig:
        try:
            _out({"socket": rig.socket, "display": rig.display, "board": rig.board_in_kicad})
            sys.stdin.read()  # until the spec closes stdin
        finally:
            rig.dump(ARTIFACTS, "e2e")


def cmd_selection(socket: str) -> None:
    items = []
    for it in _board(socket).get_selection():
        entry = {"uuid": it.id.value, "kind": type(it).__name__}
        ref = getattr(getattr(getattr(it, "reference_field", None), "text", None), "value", None)
        if ref:
            entry["ref"] = ref
        items.append(entry)
    _out({"items": items})


def cmd_select_footprint(socket: str, ref: str) -> None:
    board = _board(socket)
    fp = next((f for f in board.get_footprints() if f.reference_field.text.value == ref), None)
    if fp is None:
        sys.exit(f"no footprint {ref} on KiCad's board")
    board.clear_selection()
    board.add_to_selection([fp])
    _out({"uuid": fp.id.value})


def cmd_select_track(socket: str, net: str) -> None:
    from kipy.board_types import Track

    board = _board(socket)
    tracks = [t for t in board.get_tracks() if isinstance(t, Track) and t.net.name == net]
    if not tracks:
        sys.exit(f"no track of {net} on KiCad's board")
    track = max(tracks, key=lambda t: t.length())
    board.clear_selection()
    board.add_to_selection([track])
    _out({"uuid": track.id.value})


def cmd_move_track(socket: str, dx_mm: str = "0.1") -> None:
    from kipy.board_types import Track
    from kipy.geometry import Vector2

    board = _board(socket)
    track = next(t for t in board.get_tracks() if isinstance(t, Track))
    dx = round(float(dx_mm) * 1_000_000)  # nm
    track.start = Vector2.from_xy(track.start.x + dx, track.start.y)
    track.end = Vector2.from_xy(track.end.x + dx, track.end.y)
    board.update_items(track)  # rig only: product code never calls update_items
    _out({"uuid": track.id.value, "dx_mm": float(dx_mm)})


def cmd_maps(socket: str) -> None:
    board = _board(socket)
    enabled = set(board.get_enabled_layers())
    _out({"images": len(board.get_reference_images()), "visible": len(enabled & set(board.get_visible_layers())),
          "layers": len(enabled)})


def cmd_screenshot(display: str, png: str) -> None:
    Path(png).parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["import", "-display", display, "-window", "root", png], check=True, capture_output=True, timeout=60)
    _out({"path": png})


COMMANDS = {"rig": cmd_rig, "selection": cmd_selection, "select-footprint": cmd_select_footprint,
            "select-track": cmd_select_track,
            "move-track": cmd_move_track, "maps": cmd_maps, "screenshot": cmd_screenshot}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        sys.exit(__doc__)
    COMMANDS[sys.argv[1]](*sys.argv[2:])
