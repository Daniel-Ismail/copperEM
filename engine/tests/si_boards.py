"""Small boards for the signal integrity tests, in mm."""

from cases import board_with
from emsolver.model import (
    CopperLayer,
    Dielectric,
    Pad,
    SolderMask,
    Stackup,
    Track,
    Via,
    Zone,
)

MM = 1e-3
NAMES = ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")


def four(mask=False, gaps=(0.1, 1.2, 0.1), eps=4.2, t=35e-6):
    m = SolderMask(10e-6, 3.5, False) if mask else None
    kinds = ("prepreg", "core", "prepreg")
    return Stackup([CopperLayer(n, i, t) for i, n in enumerate(NAMES)],
                   [Dielectric(g * MM, eps, 0.02, kind=k) for g, k in zip(gaps, kinds)], m, m)


def rect(x0, y0, x1, y1):
    return [(x * MM, y * MM) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]


def zone(net, layer, *rings):
    return Zone(net, layer, [rect(*r) for r in rings])


def pad(ref, x, y, net="A", layers=("F.Cu",), size=0.4, number="1", **kw):
    return Pad(ref, number, net, layers, "rect", (x * MM, y * MM), (size * MM, size * MM), 0.0, **kw)


def track(x0, y0, x1, y1, net="A", layer="F.Cu", w=0.15):
    return Track(layer, net, (x0 * MM, y0 * MM), (x1 * MM, y1 * MM), w * MM)


def via(x, y, net="A", layers=("F.Cu", "B.Cu"), d=0.4):
    return Via(net, (x * MM, y * MM), d * MM, 0.2 * MM, layers)


FULL = (-10, -20, 40, 20)


def planes(gnd=("In1.Cu", "In2.Cu")):
    return [zone("GND", lay, FULL) for lay in gnd]


def board(pads, tracks, vias=(), zones=None, stackup=None, **kw):
    return board_with(pads=pads, tracks=tracks, vias=vias, zones=planes() if zones is None else zones,
                      stackup=stackup or four(), **kw)
