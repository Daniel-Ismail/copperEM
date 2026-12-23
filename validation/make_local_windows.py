"""Write tools/fasthenry/windows/<name>.json: the window JSON of each window deck of the local field solve
(plate-field-solve plan Task 2; design 2026-12-23-plate-field-solve §5, §8.4, §8.6), the input of
tools/fasthenry/make_cases.py's window writer (inp_window), which reads nothing from emsolver:

    python3 validation/make_local_windows.py            # every window
    python3 validation/make_local_windows.py local_kria_c115   # those named

Each file is the engine's local/window.window_json of a window problem, in mm, every coordinate and length rounded to
1e-6 mm (DECIMALS), so that the last digits a shapely or GEOS build gives do not reach the file. Its sha256 goes into
make_cases.py's case (LOCAL_HELD_OUT, LOCAL_KRIA), so a deck is written only from the JSON it was defined on, and
validation/test_local_decks.py checks that each committed file is what this script writes now (parsed, its numbers
within 1e-6 mm) and that its bytes are the ones the case records.

- The held-out synthetic boards (validation/local_boards.py), solved whole: window_json(*whole_board(board, spec,
  cavities, port, body=False, shorts)), the cavities find_cavities' with fringing off (the decks' plates end where
  they are drawn), the port find_ports'.
- Kria K26 (examples/kria-k26): the window of a port on SOM_5V0 as the plane run finds it (plane/run.py _build:
  find_cavities, find_ports with the rail's decaps, then _paths, its path gate not started), window_json(
  *window_board(board, spec, cavities, port, body, islands=islands)): J_SOM240_1 (its relief pins) with no body,
  C115 (a two-pad decap on its plate reached through a path island) with its body.
"""

from __future__ import annotations

import functools
import hashlib
import importlib.util
import json
import sys
from collections.abc import Callable
from pathlib import Path

import local_boards
from emsolver.model import Board
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.local.window import (
    WindowSpec,
    whole_board,
    window_board,
    window_json,
)
from emsolver.pdn.plane.ports import find_ports

ROOT = Path(__file__).resolve().parents[1]
WINDOWS_DIR = ROOT / "tools" / "fasthenry" / "windows"
KRIA = ROOT / "examples" / "kria-k26"
DECIMALS = 6  # every float of a window JSON is a coordinate or a length in mm, written rounded to 1e-6 mm (ruling R2.3)


def _whole(make: Callable, ref: str, what: str) -> tuple[Board, WindowSpec, str]:
    board, spec, shorts = make()
    cavities, _ = find_cavities(board, spec.net, spec.ref_net, fringing=False)
    ports, _, _ = find_ports(board, spec, cavities, [])
    port = next(p for p in ports if p.name == ref)
    return (*whole_board(board, spec, cavities, port, False, shorts), what)


@functools.cache
def _kria_rail(net: str):
    """(board, spec, cavities, ports, islands) of a Kria rail as the plane run builds them (_build), its path gate
    (paths_validated, started beside the build) not started."""
    from emsolver.io.kicad import load_kicad_pcb
    from emsolver.pdn.plane import run
    from emsolver.pipeline import pdn_models
    from emsolver.project import load_project

    spec_ = importlib.util.spec_from_file_location("kria_unpack", KRIA / "unpack.py")
    unpack = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(unpack)
    board = load_kicad_pcb(unpack.ensure_board())
    spec = next(s for s in load_project(KRIA / "kria-k26.project.toml").rails if s.net == net)
    decaps, _, _, _ = pdn_models(board, spec)
    cavities, _ = find_cavities(board, spec.net, spec.ref_net)
    ports, stitches, notes = find_ports(board, spec, cavities, [ref for d in decaps for ref in d.refs])
    start = run.start
    run.start = lambda fn: None
    try:
        ports, islands, _, _, _ = run._paths(board, spec, cavities, ports, stitches, notes)
    finally:
        run.start = start
    return board, spec, cavities, ports, islands


def _kria(ref: str, body: bool, what: str) -> tuple[Board, WindowSpec, str]:
    board, spec, cavities, ports, islands = _kria_rail("SOM_5V0")
    port = next(p for p in ports if p.name == ref)
    return (*window_board(board, spec, cavities, port, body, islands=islands), what)


# name -> (window board, WindowSpec, description); the descriptions are make_cases.py's cases' "what", word for word
WINDOWS: dict[str, Callable[[], tuple[Board, WindowSpec, str]]] = {
    "local_qfn16_ep": lambda: _whole(
        local_boards.qfn16_board, "U1", "a 16-pin QFN-like part (U1) whose 1.6 mm GND exposed pad lies on an F.Cu "
        "GND plate over an In1 VDD plate, its GND pins 4, 8, 12 and 16 joined solid to that plate, its VDD pins 2 and "
        "10 each on a 0.25 mm track to a via 0.5 mm outward into In1, solved whole (held out)"),
    "local_th_connector": lambda: _whole(
        local_boards.th_connector_board, "J1", "a 1 x 3 through-hole header (J1, 2.54 mm pitch, 1.7 mm pads, 1.0 mm "
        "holes) whose VDD pin 1 is joined solid to an F.Cu VDD plate and whose GND pins 2 and 3 are joined solid to the "
        "In1 GND plate, solved whole (held out)"),
    "local_three_pad_via_in2": lambda: _whole(
        local_boards.three_pad_board, "U2", "a three-pad part (U2, 1 x 1 mm pads) whose VDD pad lies on the F.Cu VDD "
        "plate with a via in it into an In2 VDD plate, its GND pad in a clearance with two vias into the In1 GND plate, "
        "a second VDD via F.Cu to In2 by the far short, solved whole (held out)"),
    "local_kria_c115": lambda: _kria(
        "C115", True, "Kria K26 devboard C115 on SOM_5V0 over GND: the window of a two-pad decap on its plate reached "
        "through a path island, with its body strip, closed by the window's ring of shorts"),
    "local_kria_j_som240_1": lambda: _kria(
        "J_SOM240_1", False, "Kria K26 devboard J_SOM240_1 on SOM_5V0 over GND: the window of its relief pins and "
        "their GND pins and vias, no body strip, closed by the window's ring of shorts"),
}


def _rounded(x):
    """x with every float rounded to DECIMALS places (-0.0 written as 0.0)."""
    if isinstance(x, dict):
        return {k: _rounded(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_rounded(v) for v in x]
    if isinstance(x, float):
        return float(round(x, DECIMALS)) + 0.0
    return x


def text(name: str) -> str:
    """The window JSON of `name` as written (indent 1, as mount_l_cases.json), its numbers rounded (_rounded)."""
    wboard, wspec, what = WINDOWS[name]()
    return json.dumps(_rounded(window_json(wboard, wspec, name, what)), indent=1) + "\n"


def write(name: str) -> Path:
    path = WINDOWS_DIR / f"{name}.json"
    WINDOWS_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(text(name))
    return path


def main(argv: list[str] | None = None) -> int:
    names = list(argv if argv is not None else sys.argv[1:]) or list(WINDOWS)
    unknown = [n for n in names if n not in WINDOWS]
    if unknown:
        print(f"unknown window(s): {' '.join(unknown)}", file=sys.stderr)
        return 2
    for name in names:
        path = write(name)
        print(f"{path.relative_to(ROOT)} sha256 {hashlib.sha256(path.read_bytes()).hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
