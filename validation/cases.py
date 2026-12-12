"""Synthetic boards with closed-form answers, shared by the validation suite and unit tests.

All dimensions in metres. Boards are built directly as emsolver.model objects, so these
cases test the solvers, not the KiCad importer.
"""

from __future__ import annotations

from emsolver.model import Board, CopperLayer, Dielectric, Stackup


def two_layer_stackup(t_top: float = 35e-6, t_bot: float = 35e-6, gap: float = 1.5e-3, eps_r: float = 4.5) -> Stackup:
    return Stackup([CopperLayer("F.Cu", 0, t_top), CopperLayer("B.Cu", 1, t_bot)], [Dielectric(gap, eps_r, 0.02)])


def board_with(*, pads=(), tracks=(), arcs=(), vias=(), zones=(), footprints=(), stackup: Stackup | None = None,
               nets=None) -> Board:
    """Assemble a Board from parts; nets default to every net used by the parts."""
    st = stackup or two_layer_stackup()
    if nets is None:
        seen: dict[str, None] = {}
        for item in (*pads, *tracks, *arcs, *vias, *zones):
            if item.net:
                seen[item.net] = None
        nets = list(seen)
    return Board("<synthetic>", "0" * 64, [], st, list(nets), list(pads), list(tracks), list(arcs), list(vias),
                 list(zones), list(footprints), [])


# ---- closed-form DC cases -------------------------------------------------------------
# Imported lazily so the builders above stay usable before the DC solver exists.

import math  # noqa: E402

from shapely.geometry import Point  # noqa: E402

from emsolver.model import Pad, Via, Zone  # noqa: E402


def _rail(net, source_ref, sink_refs, current=1.0, voltage=1.0):
    from emsolver.dc import Rail, Terminal
    return Rail(net, Terminal(source_ref, voltage=voltage), [Terminal(r, current=current / len(sink_refs)) for r in sink_refs])


def _rect_ring(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def strip_board(L: float, w: float, t: float, contact: float = 0.1e-3):
    """Uniform strip, contacts of width `contact` centred at x = 0 and x = L spanning the full width.
    A contact is an equipotential, so the closed form is R = rho * (L - contact) / (w * t): the
    copper between the contacts' inner edges."""
    st = two_layer_stackup(t_top=t)
    zone = Zone("N", "F.Cu", [_rect_ring(-contact / 2, 0, L + contact / 2, w)])
    pads = [Pad("J1", "1", "N", ("F.Cu",), "rect", (0.0, w / 2), (contact, w), 0.0),
            Pad("J2", "1", "N", ("F.Cu",), "rect", (L, w / 2), (contact, w), 0.0)]
    return board_with(pads=pads, zones=[zone], stackup=st), _rail("N", "J1", ["J2"])


def annulus_board(a: float, b: float, t: float, n_ring: int = 256, ring_w: float = 0.5e-3):
    """Disc of radius b + ring_w. Sink: centre pad of radius a. Source: n_ring contiguous pads
    forming a ring from radius b to b + ring_w (all at the source voltage, so the ring is an
    equipotential). Closed form: R = ln(b / a) / (2 pi sigma t)."""
    st = two_layer_stackup(t_top=t)
    disc = Point(0, 0).buffer(b + ring_w, quad_segs=512)
    zone = Zone("N", "F.Cu", [list(disc.exterior.coords)[:-1]])
    pads = [Pad("U1", "1", "N", ("F.Cu",), "circle", (0.0, 0.0), (2 * a, 2 * a), 0.0)]
    rc = b + ring_w / 2
    seg = 2 * math.pi * rc / n_ring * 1.02  # slight overlap: no gaps between ring pads
    for k in range(n_ring):
        th = 2 * math.pi * k / n_ring
        # KiCad angle: +deg turns CCW on screen (y down) == clockwise in math axes.
        pads.append(Pad("J1", str(k + 1), "N", ("F.Cu",), "rect", (rc * math.cos(th), rc * math.sin(th)),
                        (ring_w, seg), -math.degrees(th)))
    return board_with(pads=pads, zones=[zone], stackup=st), _rail("N", "J1", ["U1"])


def two_layer_via_board(n_vias: int, drill: float, h_between: float, plating: float = 25e-6, t: float = 35e-6,
                        size: float = 4e-3):
    """Two square plates (F.Cu, B.Cu), each entirely covered by one terminal pad, joined by n_vias
    vias whose barrel length (mid-plane to mid-plane) is h_between. The source pad holds F.Cu at
    the source voltage and the sink pad makes B.Cu one equipotential node, so
    R = R_via / n_vias exactly, with R_via = rho * L / (pi * (r_o^2 - r_i^2))."""
    st = two_layer_stackup(t_top=t, t_bot=t, gap=h_between - t)
    ring = _rect_ring(0, 0, size, size)
    zones = [Zone("N", "F.Cu", [ring]), Zone("N", "B.Cu", [ring])]
    pads = [Pad("J1", "1", "N", ("F.Cu",), "rect", (size / 2, size / 2), (size, size), 0.0),
            Pad("U1", "1", "N", ("B.Cu",), "rect", (size / 2, size / 2), (size, size), 0.0)]
    pitch = size / (n_vias + 1)
    vias = [Via("N", (pitch * (k + 1), size / 2), drill + 0.3e-3, drill, ("F.Cu", "B.Cu")) for k in range(n_vias)]
    return board_with(pads=pads, zones=zones, vias=vias, stackup=st), _rail("N", "J1", ["U1"])


def strip_board_with_island(L: float = 20e-3, w: float = 1e-3, t: float = 35e-6):
    """strip_board plus a separate 2 x 2 mm square of the same net that touches nothing."""
    b, rail = strip_board(L, w, t)
    island = Zone("N", "F.Cu", [_rect_ring(5e-3, 3e-3, 7e-3, 5e-3)])
    return board_with(pads=b.pads, zones=[*b.zones, island], stackup=b.stackup), rail


def strip_board_sink_on_island(L: float = 20e-3, w: float = 1e-3, t: float = 35e-6):
    """Like strip_board_with_island, but the second sink (U9) sits on the island."""
    b, rail = strip_board_with_island(L, w, t)
    pads = [*b.pads, Pad("U9", "1", "N", ("F.Cu",), "rect", (6e-3, 4e-3), (0.5e-3, 0.5e-3), 0.0)]
    from emsolver.dc import Terminal
    rail = type(rail)(rail.net, rail.source, [*rail.sinks, Terminal("U9", current=0.5)])
    return board_with(pads=pads, zones=b.zones, stackup=b.stackup), rail


def board_with_nets(nets: list[str]) -> Board:
    """One small pad per net on footprint R<k>, nothing else."""
    pads = [Pad(f"R{k + 1}", "1", n, ("F.Cu",), "rect", (k * 1e-3, 0.0), (0.5e-3, 0.5e-3), 0.0) for k, n in enumerate(nets)]
    return board_with(pads=pads, nets=nets)
