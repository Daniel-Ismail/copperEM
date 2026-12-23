"""The local field solve's held-out synthetic boards (plate-field-solve plan Task 2; design 2026-12-23-plate-field-solve
§8.4): whole boards, solved whole by FastHenry through the window writer (validation/make_local_windows.py,
tools/fasthenry/make_cases.py inp_window) and, once recorded, scored once by the field solver and the corrected 2D.

Every board: rail VDD over GND, the path decks' stack (F.Cu | 0.2 | In1.Cu | 0.2 | In2.Cu | 0.2 | B.Cu, 35 um copper,
eps_r 4.3), the outline x -7..3, y -3..3 mm, plates over the whole outline less their clearances, and the deck's far
short: a barrel of drill 0.3 mm at (2, 0) across the F.Cu/In1 cavity (window.Short, the path decks' far closure).
A clearance is the copper it holds grown by the gap with square corners (shapely's mitre join), as the path decks'
rectangular clearances; a round antipad is a disc. A zone's fill is stored fractured (validated._fractured), with no
outline or pad connection: the plane model then judges a pad's joint to its plate from the copper alone.

- qfn16_board: U1, a 16-pin QFN-like part centred at (-3, 0). Its GND exposed pad (pad 17, 1.6 x 1.6 mm) lies on an
  F.Cu GND plate (no hole round it); 16 pins 0.25 x 0.7 mm at 0.5 mm pitch, 4 per side, their centres 1.45 mm from the
  part's centre (pin 1 at the left side's top, counter-clockwise as KiCad numbers a QFN in its y-down frame). Pins 4,
  8, 12 and 16 (each side's last) are GND, joined solid to that plate (no clearance), as a real QFN's GND pins tied to
  the top pour: they join the plate inside the pin ring, under the exposed pad, to the plate round the part (ruling
  R2.1). Pins 2 and 10 are VDD, each on a 0.25 mm F.Cu track from the middle of its outer edge to a VDD via (drill
  0.2, pad 0.4) 0.5 mm beyond that edge into an In1 VDD plate; the other 10 pins are on SW. Every pin but the GND ones
  sits in a 0.12 mm clearance of the plate, and so do the VDD tracks and the vias' pads. The plate is then opened by
  0.05 mm (QFN_MIN_WIDTH / 2), so that no copper narrower than 0.1 mm remains, as a zone fill's minimum width: the
  0.01 mm slivers that 0.25 mm pins at 0.5 mm pitch in 0.12 mm clearances leave between their clearances go. The nets
  mirror the other decks' (spec §8.4).
- th_connector_board: J1, a 1 x 3 header at 2.54 mm pitch, pins at (-5.54, 0), (-3, 0), (-0.46, 0): round pads 1.7 mm
  and plated holes drill 1.0 mm through all four layers (the pad on each). Pin 1 is VDD, joined solid to an F.Cu VDD
  plate, in a 0.3 mm antipad (clearance round its pad) of the In1 GND plate; pins 2 and 3 are GND, each in a 0.3 mm
  clearance of the F.Cu plate and joined solid to In1.
- three_pad_board: U2, three 1 x 1 mm pads: pad 1 VDD at (-5, 0) lying on the F.Cu VDD plate with a via in it (drill
  0.2, pad 0.4) into an In2 VDD plate through a 0.6 mm clearance (a disc 0.6 mm across, as path_plate_pad_p4_via_in2's
  0.6 mm square) of the In1 GND plate; pad 2 GND at (-1, 0) in a 0.12 mm clearance of the F.Cu plate, with two GND vias
  at (-1, +-0.25) into In1; pad 3 SW at (-3, 1.5) in a 0.12 mm clearance. A second VDD via at (2, 1) runs F.Cu to In2
  through a 0.6 mm clearance of In1 (path_plate_pad_p4_via_in2's stitch by the far short).

Each builder returns (board, spec, shorts): spec RailSpec VDD over GND with the part as its load and sign-off port.
Units: m (the board model's).
"""

from __future__ import annotations

from emsolver.constants import PLATING_DEFAULT_M
from emsolver.geometry import QUAD_SEGS, pad_polygon
from emsolver.model import (
    Board,
    CopperLayer,
    Dielectric,
    Footprint,
    Pad,
    Stackup,
    Track,
    Via,
    Zone,
)
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.local.window import Short
from emsolver.pdn.plane.validated import _fractured
from emsolver.project import RailSpec
from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union

MM = 1e-3
LAYERS = ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")
OUTLINE = (-7 * MM, -3 * MM, 3 * MM, 3 * MM)  # x0, y0, x1, y1
SHORT_XY, SHORT_DRILL = (2 * MM, 0.0), 0.3 * MM  # the far short across the F.Cu/In1 cavity
VIA_DRILL, VIA_PAD = 0.2 * MM, 0.4 * MM
GAP = 0.12 * MM  # the SMD pads' and the QFN's tracks' and vias' clearance
QFN_GND_PINS = ("4", "8", "12", "16")  # each side's last pin: GND, joined solid to the F.Cu GND plate (ruling R2.1)
QFN_MIN_WIDTH = 0.1 * MM  # the QFN's F.Cu GND plate keeps no copper narrower than this (ruling R2.1: a zone fill's
# minimum width; it removes the 0.01 mm slivers between the pins' clearances)


def _stack() -> Stackup:
    return Stackup([CopperLayer(n, k, 0.035 * MM) for k, n in enumerate(LAYERS)],
                   [Dielectric(0.2 * MM, 4.3, 0.02) for _ in LAYERS[1:]])


def _clear(geom, gap: float):
    """The clearance of gap round geom, square-cornered."""
    return geom.buffer(gap, quad_segs=QUAD_SEGS, join_style="mitre")


def _plate(net: str, layer: str, holes: list, min_width: float = 0.0) -> Zone:
    """A plate of net on layer over the whole outline less the holes; with min_width, opened by min_width / 2
    (shrunk, then grown back, square-cornered as the clearances) so that no copper narrower than min_width remains."""
    geom = box(*OUTLINE).difference(unary_union(holes)) if holes else box(*OUTLINE)
    if min_width > 0:
        geom = geom.buffer(-min_width / 2, join_style="mitre").buffer(min_width / 2, join_style="mitre")
    return Zone(net, layer, _fractured(geom))


def _disc(xy: tuple[float, float], d: float):
    return Point(xy).buffer(d / 2, quad_segs=QUAD_SEGS)


def _board(name: str, ref: str, pads: list[Pad], tracks: list[Track], vias: list[Via], zones: list[Zone]
           ) -> tuple[Board, RailSpec, list[Short]]:
    """The board, its rail spec (VDD over GND, `ref` the load and sign-off port) and its far short."""
    mine = [q for q in pads if q.ref == ref]
    xy = (sum(q.center[0] for q in mine) / len(mine), sum(q.center[1] for q in mine) / len(mine))
    x0, y0, x1, y1 = OUTLINE
    board = Board(f"<validation/local_boards.py {name}>", "0" * 64, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)],
                  _stack(), ["VDD", "GND", "SW"], pads, tracks, [], vias, zones,
                  [Footprint(ref, name, "", "F.Cu", xy, 0.0)], [])
    spec = RailSpec("VDD", 1.0, "", [(ref, 1.0)], port_ref=ref)
    cavs, _ = find_cavities(board, spec.net, spec.ref_net, fringing=False)
    cav = next(c for c in cavs if {c.upper, c.lower} == {"F.Cu", "In1.Cu"})
    return board, spec, [Short(SHORT_XY, cav.index, SHORT_DRILL / 2 + PLATING_DEFAULT_M)]


def qfn16_board() -> tuple[Board, RailSpec, list[Short]]:
    """local_qfn16_ep's board (module docstring)."""
    cx, cy = -3 * MM, 0.0
    along = [-0.75 * MM, -0.25 * MM, 0.25 * MM, 0.75 * MM]
    r, long, short = 1.45 * MM, 0.7 * MM, 0.25 * MM
    sides = [((-1, 0), along), ((0, 1), along), ((1, 0), along[::-1]), ((0, -1), along[::-1])]  # left, bottom, right, top
    pads, tracks, vias, holes = [], [], [], []
    for side, ((ux, uy), offs) in enumerate(sides):
        for k, s in enumerate(offs):
            number = str(4 * side + k + 1)
            x, y = cx + ux * r + abs(uy) * s, cy + uy * r + abs(ux) * s
            size = (long, short) if ux else (short, long)
            net = "VDD" if number in ("2", "10") else "GND" if number in QFN_GND_PINS else "SW"
            q = Pad("U1", number, net, ("F.Cu",), "rect", (x, y), size, 0.0)
            pads.append(q)
            if net == "GND":  # joined solid: no clearance
                continue
            held = [pad_polygon(q)]
            if net == "VDD":  # a track from the middle of the pin's outer edge to a via 0.5 mm beyond it
                ex, ey = x + ux * long / 2, y + uy * long / 2
                vx, vy = ex + ux * 0.5 * MM, ey + uy * 0.5 * MM
                tracks.append(Track("F.Cu", "VDD", (ex, ey), (vx, vy), short))
                vias.append(Via("VDD", (vx, vy), VIA_PAD, VIA_DRILL, ("F.Cu", "In1.Cu")))
                held += [LineString([(ex, ey), (vx, vy)]).buffer(short / 2, quad_segs=QUAD_SEGS),
                         _disc((vx, vy), VIA_PAD)]
            holes.append(_clear(unary_union(held), GAP))
    pads.append(Pad("U1", "17", "GND", ("F.Cu",), "rect", (cx, cy), (1.6 * MM, 1.6 * MM), 0.0))
    zones = [_plate("GND", "F.Cu", holes, QFN_MIN_WIDTH), _plate("VDD", "In1.Cu", [])]
    return _board("qfn16", "U1", pads, tracks, vias, zones)


def th_connector_board() -> tuple[Board, RailSpec, list[Short]]:
    """local_th_connector's board (module docstring)."""
    nets = ("VDD", "GND", "GND")
    pads = [Pad("J1", str(k + 1), net, LAYERS, "circle", (x * MM, 0.0), (1.7 * MM, 1.7 * MM), 0.0, drill=1.0 * MM)
            for k, (x, net) in enumerate(zip((-5.54, -3.0, -0.46), nets))]
    gap = 0.3 * MM
    zones = [_plate("VDD", "F.Cu", [_clear(pad_polygon(q), gap) for q in pads if q.net == "GND"]),
             _plate("GND", "In1.Cu", [_clear(pad_polygon(q), gap) for q in pads if q.net == "VDD"])]
    return _board("th_connector", "J1", pads, [], [], zones)


def three_pad_board() -> tuple[Board, RailSpec, list[Short]]:
    """local_three_pad_via_in2's board (module docstring)."""
    side = (1 * MM, 1 * MM)
    pads = [Pad("U2", "1", "VDD", ("F.Cu",), "rect", (-5 * MM, 0.0), side, 0.0),
            Pad("U2", "2", "GND", ("F.Cu",), "rect", (-1 * MM, 0.0), side, 0.0),
            Pad("U2", "3", "SW", ("F.Cu",), "rect", (-3 * MM, 1.5 * MM), side, 0.0)]
    stitches = [(-5 * MM, 0.0), (2 * MM, 1 * MM)]  # the via in pad 1 and the one by the far short, F.Cu to In2
    vias = [Via("VDD", xy, VIA_PAD, VIA_DRILL, ("F.Cu", "In2.Cu")) for xy in stitches]
    vias += [Via("GND", (-1 * MM, y * MM), VIA_PAD, VIA_DRILL, ("F.Cu", "In1.Cu")) for y in (-0.25, 0.25)]
    zones = [_plate("VDD", "F.Cu", [_clear(pad_polygon(q), GAP) for q in pads[1:]]),
             _plate("GND", "In1.Cu", [_disc(xy, 0.6 * MM) for xy in stitches]),
             _plate("VDD", "In2.Cu", [])]
    return _board("three_pad_via_in2", "U2", pads, [], vias, zones)
