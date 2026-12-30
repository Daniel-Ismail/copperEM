"""Boards for the power tree tests: supply strips on F.Cu over one ground strip on B.Cu. Every pad spans its strip's full
width, so the copper between two pads is a plain resistor and every answer has a hand calculation."""

from cases import board_with, two_layer_stackup

from emsolver.dc.network import rho_at
from emsolver.model import Pad, Zone

CONTACT = 0.2e-3
T = 35e-6


def tree_board(strips: dict[str, list[tuple[str, float]]], ground: list[tuple[str, float]], w: float = 2e-3,
               w_gnd: float = 2e-3, gnd: str = "GND"):
    """strips: net -> [(part, x in m)]; ground: [(part, x)] on the ground strip."""
    pads, zones, count = [], [], {}

    def strip(net, layer, y, width, at):
        xs = [x for _, x in at]
        x0, x1 = min(xs) - CONTACT / 2, max(xs) + CONTACT / 2
        zones.append(Zone(net, layer, [[(x0, y), (x1, y), (x1, y + width), (x0, y + width)]]))
        for ref, x in at:
            count[ref] = count.get(ref, 0) + 1
            pads.append(Pad(ref, str(count[ref]), net, (layer,), "rect", (x, y + width / 2), (CONTACT, width), 0.0))

    for k, (net, at) in enumerate(strips.items()):
        strip(net, "F.Cu", k * 2 * w, w, at)
    strip(gnd, "B.Cu", 0.0, w_gnd, ground)
    return board_with(pads=pads, zones=zones, stackup=two_layer_stackup(t_top=T, t_bot=T))


def ohm(a: float, b: float, w: float = 2e-3, between: int = 0) -> float:
    """Resistance of a strip between the pads at a and b, with `between` more pads on the way."""
    return rho_at(20) * (abs(b - a) - (between + 1) * CONTACT) / (w * T)
