"""Synthetic boards with closed-form answers, shared by the validation suite and unit tests.

All dimensions in metres. Boards are built directly as emsolver.model objects, so these
cases test the solvers, not the KiCad importer.
"""

from __future__ import annotations

from dataclasses import replace

from emsolver.model import Board, CopperLayer, Dielectric, Footprint, Stackup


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

from shapely.geometry import Point, Polygon  # noqa: E402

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


def rail_and_return_strips(rail_r: float, return_r: float, L: float = 50e-3, t: float = 35e-6,
                           contact: float = 0.1e-3, temp_c: float = 20.0) -> Board:
    """Two uniform strips on F.Cu: net VDD (y from 0) and net GND (y from 10 mm), each with a source pad
    J1 at x = 0 and a load pad U1 at x = L spanning its width, as strip_board. Widths are chosen so the
    copper between the contacts is rail_r (VDD) and return_r (GND) ohm at temp_c: with I through the load,
    rail drop = I * rail_r and GND rise = I * return_r."""
    from emsolver.dc.network import rho_at

    rho, span = rho_at(temp_c), L - contact
    pads, zones = [], []
    for k, (net, r, y0) in enumerate((("VDD", rail_r, 0.0), ("GND", return_r, 10e-3))):
        w = rho * span / (r * t)
        zones.append(Zone(net, "F.Cu", [_rect_ring(-contact / 2, y0, L + contact / 2, y0 + w)]))
        pads += [Pad("J1", str(k + 1), net, ("F.Cu",), "rect", (0.0, y0 + w / 2), (contact, w), 0.0),
                 Pad("U1", str(k + 1), net, ("F.Cu",), "rect", (L, y0 + w / 2), (contact, w), 0.0)]
    return board_with(pads=pads, zones=zones, stackup=two_layer_stackup(t_top=t))


def board_with_nets(nets: list[str]) -> Board:
    """One small pad per net on footprint R<k>, nothing else."""
    pads = [Pad(f"R{k + 1}", "1", n, ("F.Cu",), "rect", (k * 1e-3, 0.0), (0.5e-3, 0.5e-3), 0.0) for k, n in enumerate(nets)]
    return board_with(pads=pads, nets=nets)


def synthetic_4layer_board(a: float = 100e-3, b: float = 100e-3, n_vias: int = 200):
    """Performance case: net N has full planes on In1.Cu and In2.Cu, a VRM pad (U3) and two
    BGA-like loads (U1, U2: 6 x 6 balls each) on F.Cu, and n_vias through vias stitching F.Cu
    pads to both planes."""
    st = Stackup([CopperLayer("F.Cu", 0, 35e-6), CopperLayer("In1.Cu", 1, 35e-6), CopperLayer("In2.Cu", 2, 35e-6),
                  CopperLayer("B.Cu", 3, 35e-6)],
                 [Dielectric(100e-6, 3.9, 0.02), Dielectric(1.2e-3, 4.5, 0.02), Dielectric(100e-6, 3.9, 0.02)])
    ring = _rect_ring(1e-3, 1e-3, a - 1e-3, b - 1e-3)
    zones = [Zone("N", "In1.Cu", [ring]), Zone("N", "In2.Cu", [ring])]
    from emsolver.model import Track
    pads, vias, tracks = [], [], []
    src = (8e-3, 8e-3)
    pads.append(Pad("U3", "1", "N", ("F.Cu",), "rect", src, (12e-3, 12e-3), 0.0))
    for ref, (cx, cy) in (("U1", (70e-3, 30e-3)), ("U2", (40e-3, 80e-3))):
        for i in range(6):
            for j in range(6):  # one dogbone via per ball, in the gap below-right of it
                bx, by = cx + i * 1e-3, cy + j * 1e-3
                pads.append(Pad(ref, f"{i}{j}", "N", ("F.Cu",), "circle", (bx, by), (0.5e-3, 0.5e-3), 0.0))
                vias.append(Via("N", (bx + 0.5e-3, by + 0.5e-3), 0.45e-3, 0.2e-3, ("F.Cu", "B.Cu")))
                tracks.append(Track("F.Cu", "N", (bx, by), (bx + 0.5e-3, by + 0.5e-3), 0.2e-3))
    for k in range(n_vias - len(vias)):  # the rest under the VRM output pad, 1 mm grid
        vias.append(Via("N", (src[0] - 5.5e-3 + (k % 12) * 1e-3, src[1] - 5.5e-3 + (k // 12 % 12) * 1e-3), 0.6e-3,
                        0.3e-3, ("F.Cu", "B.Cu")))
    board = board_with(pads=pads, tracks=tracks, vias=vias, zones=zones, stackup=st)
    from emsolver.dc import Rail, Terminal
    return board, Rail("N", Terminal("U3", voltage=1.0), [Terminal("U1", current=10.0), Terminal("U2", current=5.0)])


def via_in_plane_board(b: float = 10e-3, drill: float = 0.3e-3, t: float = 35e-6, barrel: float = 1.5e-3,
                       ring_w: float = 0.5e-3, n_ring: int = 256):
    """One via at the centre of a B.Cu disc. The sink pad on F.Cu covers all F.Cu copper; the source
    is a ring of pads around the disc edge (equipotential). Closed form:
    R = R_barrel + ln(b / r_w) / (2 pi sigma t), r_w = drill / 2 (the barrel shorts its hole)."""
    st = two_layer_stackup(t_top=t, t_bot=t, gap=barrel - t)
    disc = Point(0, 0).buffer(b + ring_w, quad_segs=512)
    zones = [Zone("N", "B.Cu", [list(disc.exterior.coords)[:-1]]),
             Zone("N", "F.Cu", [_rect_ring(-0.5e-3, -0.5e-3, 0.5e-3, 0.5e-3)])]
    pads = [Pad("U1", "1", "N", ("F.Cu",), "rect", (0.0, 0.0), (1e-3, 1e-3), 0.0)]
    rc = b + ring_w / 2
    seg = 2 * math.pi * rc / n_ring * 1.02
    for k in range(n_ring):
        th = 2 * math.pi * k / n_ring
        pads.append(Pad("J1", str(k + 1), "N", ("B.Cu",), "rect", (rc * math.cos(th), rc * math.sin(th)),
                        (ring_w, seg), -math.degrees(th)))
    vias = [Via("N", (0.0, 0.0), drill + 0.3e-3, drill, ("F.Cu", "B.Cu"))]
    return board_with(pads=pads, zones=zones, vias=vias, stackup=st), _rail("N", "J1", ["U1"])


def angled_track_board(L: float, w: float, angle_deg: float, t: float = 35e-6, contact: float = 0.1e-3):
    """One straight track of length L and width w at angle_deg to the grid's x axis, with a
    rectangular contact (contact along the track x w across it) centred on each end. As in
    strip_board the contacts are equipotential, so R = rho * (L - contact) / (w * t)."""
    from emsolver.model import Track

    a = math.radians(angle_deg)
    p0, p1 = (1e-3, 1e-3), (1e-3 + L * math.cos(a), 1e-3 + L * math.sin(a))
    # KiCad pad angle: +deg turns CCW on screen (y down) == clockwise in these axes
    pads = [Pad("J1", "1", "N", ("F.Cu",), "rect", p0, (contact, w), -angle_deg),
            Pad("J2", "1", "N", ("F.Cu",), "rect", p1, (contact, w), -angle_deg)]
    st = two_layer_stackup(t_top=t)
    return board_with(pads=pads, tracks=[Track("F.Cu", "N", p0, p1, w)], stackup=st), _rail("N", "J1", ["J2"])


def realistic_4layer_board(size: float = 100e-3, n_antipads: int = 3000, seed: int = 0, with_gnd: bool = False):
    """Performance case from the final review: a 100 x 100 mm 4-layer board whose power plane on
    In2.Cu is perforated by ~2300 antipads (0.7 mm, random, merged where they overlap) and stored
    KiCad-style as one fractured outline; 400 scattered vias with 1 mm F.Cu stubs, an 8 x 8 BGA
    (0.8 mm pitch, 0.4 mm balls) with 45-degree dogbone vias, and a 20 x 20 via field under the
    VRM pad. ~900 vias in all. Source U3 (VRM pad), sink U1 (BGA) drawing 10 A.
    with_gnd adds the return net GND, built the same way and drawn after N (N is unchanged): the same
    perforated plane on In1.Cu, a U3 GND pad with its own 20 x 20 via field, an 8 x 8 block of U1 GND balls
    next to the N balls with dogbone vias, and 400 scattered vias with F.Cu stubs."""
    import numpy as np
    from shapely.geometry import box as _box
    from shapely.ops import unary_union

    from emsolver.dc import Rail, Terminal
    from emsolver.model import Track

    st = Stackup([CopperLayer("F.Cu", 0, 35e-6), CopperLayer("In1.Cu", 1, 17e-6), CopperLayer("In2.Cu", 2, 17e-6),
                  CopperLayer("B.Cu", 3, 35e-6)],
                 [Dielectric(100e-6, 3.9, 0.02), Dielectric(1.2e-3, 4.5, 0.02), Dielectric(100e-6, 3.9, 0.02)])
    rng = np.random.default_rng(seed)
    holes = [Point(x, y).buffer(0.35e-3, quad_segs=8) for x, y in rng.uniform(2e-3, size - 2e-3, size=(n_antipads, 2))]
    plane = _box(1e-3, 1e-3, size - 1e-3, size - 1e-3).difference(unary_union(holes))
    plane = max(getattr(plane, "geoms", [plane]), key=lambda g: g.area)

    def fracture(poly):  # holes joined to the bottom edge by zero-width bridges, as KiCad stores fills
        minx, miny, maxx, maxy = poly.bounds
        ring = [(minx, miny)]
        for hole in sorted(poly.interiors, key=lambda r: min(c[0] for c in r.coords)):
            c = list(hole.coords)[:-1]
            if hole.is_ccw:
                c = c[::-1]
            k = int(np.argmin([cc[1] for cc in c]))
            c = c[k:] + c[:k]
            ring += [(c[0][0], miny), c[0], *c[1:], c[0], (c[0][0], miny)]
        return ring + [(maxx, miny), (maxx, maxy), (minx, maxy)]

    zones = [Zone("N", "In2.Cu", [fracture(plane)])]
    pads = [Pad("U3", "1", "N", ("F.Cu",), "rect", (8e-3, 8e-3), (6e-3, 6e-3), 0.0)]
    vias, tracks = [], []
    for _ in range(400):
        x, y = rng.uniform(5e-3, size - 5e-3, 2)
        tracks.append(Track("F.Cu", "N", (x, y), (x + 1e-3, y), 0.2e-3))
        vias.append(Via("N", (x + 1e-3, y), 0.45e-3, 0.2e-3, ("F.Cu", "B.Cu")))
    for i in range(8):
        for j in range(8):
            bx, by = 70e-3 + i * 0.8e-3, 60e-3 + j * 0.8e-3
            pads.append(Pad("U1", f"{i}_{j}", "N", ("F.Cu",), "circle", (bx, by), (0.4e-3, 0.4e-3), 0.0))
            vias.append(Via("N", (bx + 0.4e-3, by + 0.4e-3), 0.45e-3, 0.2e-3, ("F.Cu", "B.Cu")))
            tracks.append(Track("F.Cu", "N", (bx, by), (bx + 0.4e-3, by + 0.4e-3), 0.15e-3))
    for k in range(400):
        vias.append(Via("N", (5e-3 + (k % 20) * 0.5e-3, 5e-3 + (k // 20) * 0.5e-3), 0.45e-3, 0.2e-3, ("F.Cu", "B.Cu")))
    if with_gnd:
        # the antipads keep clear of the GND balls' vias (1 mm): one of them would otherwise cut G6_0 off its plane by 14 um
        field = _box(77.4e-3, 60.4e-3, 83e-3, 66e-3).buffer(1e-3)
        gnd = plane.union(unary_union([p for p in holes if p.intersects(field)]))
        zones.append(Zone("GND", "In1.Cu", [fracture(gnd)]))
        pads.append(Pad("U3", "2", "GND", ("F.Cu",), "rect", (20.75e-3, 8e-3), (6e-3, 6e-3), 0.0))
        for _ in range(400):
            x, y = rng.uniform(5e-3, size - 5e-3, 2)
            tracks.append(Track("F.Cu", "GND", (x, y), (x + 1e-3, y), 0.2e-3))
            vias.append(Via("GND", (x + 1e-3, y), 0.45e-3, 0.2e-3, ("F.Cu", "B.Cu")))
        for i in range(8):
            for j in range(8):
                bx, by = 77e-3 + i * 0.8e-3, 60e-3 + j * 0.8e-3
                pads.append(Pad("U1", f"G{i}_{j}", "GND", ("F.Cu",), "circle", (bx, by), (0.4e-3, 0.4e-3), 0.0))
                vias.append(Via("GND", (bx + 0.4e-3, by + 0.4e-3), 0.45e-3, 0.2e-3, ("F.Cu", "B.Cu")))
                tracks.append(Track("F.Cu", "GND", (bx, by), (bx + 0.4e-3, by + 0.4e-3), 0.15e-3))
        for k in range(400):
            vias.append(Via("GND", (16e-3 + (k % 20) * 0.5e-3, 5e-3 + (k // 20) * 0.5e-3), 0.45e-3, 0.2e-3,
                            ("F.Cu", "B.Cu")))
    board = board_with(pads=pads, zones=zones, vias=vias, tracks=tracks, stackup=st)
    return board, Rail("N", Terminal("U3", voltage=1.0), [Terminal("U1", current=10.0)])


def large_8layer_board(n_nets: int = 4000, n_tracks: int = 50_000, n_vias: int = 10_000, size: float = 100e-3,
                       seed: int = 0) -> Board:
    """Performance case for opening a real-size board: 8 copper layers, `n_nets` nets with short random tracks spread
    over every layer, `n_vias` through vias, a two-pad part per net on F.Cu, GND planes on In1.Cu and In6.Cu and a
    power fill on In3.Cu. Deterministic for a given seed. The shapes are scattered, not routed: only the counts matter."""
    import numpy as np

    from emsolver.model import Footprint, Track

    names = ["F.Cu", *[f"In{k}.Cu" for k in range(1, 7)], "B.Cu"]
    st = Stackup([CopperLayer(n, i, 35e-6 if i in (0, 7) else 17e-6) for i, n in enumerate(names)],
                 [Dielectric(100e-6 if i in (0, 6) else 200e-6, 4.2, 0.02) for i in range(7)])
    rng = np.random.default_rng(seed)
    nets = ["GND", "+1V0", *[f"/sig/N{k}" for k in range(n_nets - 2)]]
    xy = rng.uniform(2e-3, size - 2e-3, size=(n_tracks, 2))
    ang = rng.uniform(0, 2 * math.pi, n_tracks)
    ln = rng.uniform(0.5e-3, 3e-3, n_tracks)
    tnet = rng.integers(0, n_nets, n_tracks)
    tlay = rng.integers(0, 8, n_tracks)
    tracks = [Track(names[tlay[k]], nets[tnet[k]], (float(xy[k, 0]), float(xy[k, 1])),
                    (float(xy[k, 0] + ln[k] * math.cos(ang[k])), float(xy[k, 1] + ln[k] * math.sin(ang[k]))), 0.15e-3)
              for k in range(n_tracks)]
    vxy = rng.uniform(2e-3, size - 2e-3, size=(n_vias, 2))
    vnet = rng.integers(0, n_nets, n_vias)
    vias = [Via(nets[vnet[k]], (float(vxy[k, 0]), float(vxy[k, 1])), 0.45e-3, 0.2e-3, ("F.Cu", "B.Cu"))
            for k in range(n_vias)]
    pads, fps = [], []
    for k, n in enumerate(nets):
        x, y = 3e-3 + (k % 60) * 1.55e-3, 3e-3 + (k // 60) * 1.4e-3
        for j in (0, 1):
            pads.append(Pad(f"R{k + 1}", str(j + 1), n, ("F.Cu",), "rect", (x + j * 0.8e-3, y), (0.5e-3, 0.5e-3), 0.0))
        fps.append(Footprint(f"R{k + 1}", "10k", "R_0402", "F.Cu", (x + 0.4e-3, y), 0.0))
    ring = _rect_ring(1e-3, 1e-3, size - 1e-3, size - 1e-3)
    zones = [Zone("GND", "In1.Cu", [ring]), Zone("GND", "In6.Cu", [ring]),
             Zone("+1V0", "In3.Cu", [_rect_ring(10e-3, 10e-3, size - 10e-3, size - 10e-3)])]
    return Board("<synthetic-8layer>", "1" * 64, _rect_ring(0, 0, size, size), st, nets, pads, tracks, [], vias, zones,
                 fps, [])


# ---- plane-pair boards (PDN plane solver) ----------------------------------------------------------------------

def _hole_free(geom):
    """Rings of `geom` as fractured fill: holes are removed by cutting the polygon into slabs around each hole."""
    from shapely.geometry import box

    todo = [g for g in getattr(geom, "geoms", [geom])]
    rings = []
    while todo:
        g = todo.pop()
        if g.is_empty or g.area <= 0:
            continue
        if g.geom_type != "Polygon":
            todo.extend(getattr(g, "geoms", ()))
        elif not g.interiors:
            rings.append(list(g.exterior.coords)[:-1])
        else:
            hx0, _, hx1, _ = Polygon(g.interiors[0]).bounds
            X0, Y0, X1, Y1 = g.bounds
            for x0, x1 in ((X0 - 1, hx0), (hx0, hx1), (hx1, X1 + 1)):
                todo.append(g.intersection(box(x0, Y0 - 1, x1, Y1 + 1)))
    return rings


def plane_pair_board(*, a: float, b: float, d: float, eps_r: float = 4.3, tan_d: float = 0.02,
                     outline: list[tuple[float, float]] | None = None, holes: list[list[tuple[float, float]]] = (),
                     layers: int = 4, rail_layer: str = "In2.Cu", ref_layer: str = "In1.Cu",
                     parts: list[dict] = (), vias: list[Via] = (), t_cu: float = 35e-6) -> Board:
    """A rail (VDD) plane over a reference (GND) plane, d apart, on a 4 (F.Cu/In1/In2/B.Cu) or 6 (In1..In4) layer
    stack. Both planes fill `outline` (default the a x b rectangle at the origin) minus `holes`. `parts` are
    {"ref", "kind": "decap"|"load"|"vrm", "at": (x, y), "pins": [(dx, dy, net, via: bool)], "pkg"}, optionally
    "value" (the footprint value, default pkg), "layer" (the mounting side, "F.Cu" (default) or "B.Cu"; the pin
    offsets are used as given, not mirrored) and "pad" ((w, h), default 0.5 mm square): each pin is a rectangular pad
    of that size on that layer, with a through via in the pad (zero-length escape; 0.4 mm pad, 0.2 mm drill) when
    `via`. The board's nets are VDD, GND and any other net of a pin."""
    names = ["F.Cu", *(f"In{k}.Cu" for k in range(1, layers - 1)), "B.Cu"]
    copper = [CopperLayer(n, k, t_cu) for k, n in enumerate(names)]
    lo, hi = sorted((names.index(rail_layer), names.index(ref_layer)))
    gap = (d - t_cu * (hi - lo - 1)) / (hi - lo)
    diels = [Dielectric(gap if lo <= k < hi else 100e-6, eps_r if lo <= k < hi else 4.3, tan_d if lo <= k < hi
                        else 0.02) for k in range(layers - 1)]
    shape = Polygon(outline or [(0.0, 0.0), (a, 0.0), (a, b), (0.0, b)])
    for h in holes:
        shape = shape.difference(Polygon(h))
    fill = _hole_free(shape)
    zones = [Zone("VDD", rail_layer, fill), Zone("GND", ref_layer, fill)]
    pads, fps, all_vias = [], [], list(vias)
    for part in parts:
        x, y = part["at"]
        side = part.get("layer", "F.Cu")
        fps.append(Footprint(part["ref"], part.get("value", part.get("pkg", "")), part.get("pkg", ""), side, (x, y),
                             0.0))
        for n, (dx, dy, pnet, via) in enumerate(part["pins"], 1):
            pads.append(Pad(part["ref"], str(n), pnet, (side,), "rect", (x + dx, y + dy),
                            tuple(part.get("pad", (0.5e-3, 0.5e-3))), 0.0))
            if via:
                all_vias.append(Via(pnet, (x + dx, y + dy), 0.4e-3, 0.2e-3, ("F.Cu", "B.Cu")))
    board = board_with(pads=pads, vias=all_vias, zones=zones, footprints=fps,
                       nets=list(dict.fromkeys(["VDD", "GND", *(p.net for p in pads)])), stackup=Stackup(copper, diels))
    return replace(board, outline=[tuple(p) for p in shape.exterior.coords][:-1]) if shape.geom_type == "Polygon" \
        else board


def zero_ohm_link(ref: str, at: tuple[float, float], *, kind: str = "vrm", net: str = "VDD", other: str = "SW",
                  pad: tuple[float, float] = (0.8e-3, 0.95e-3), pitch: float = 1.65e-3) -> dict:
    """A plane_pair_board part: a 0R link (R_0603_1608Metric pads, a regulator's output link as Kria's R161) centred
    at `at`, pad 1 on `other` at -pitch / 2 along x, pad 2 on `net` at +pitch / 2, no vias: its rail pad lies on
    whatever copper of its layer is under it."""
    return {"ref": ref, "kind": kind, "at": at, "pkg": "Resistor_SMD:R_0603_1608Metric", "value": "0R", "pad": pad,
            "pins": [(-pitch / 2, 0.0, other, False), (pitch / 2, 0.0, net, False)]}


def six_layer_gnd_vdd_gnd(a: float = 0.05, b: float = 0.04, d: float = 0.2e-3, eps_r: float = 4.3,
                          stitch: list[tuple[float, float]] = (), parts: list[dict] = ()) -> Board:
    """GND In1, VDD In2, GND In3 (two cavities sharing the VDD plate); `stitch` are (x, y) GND through vias (after
    the parts' vias in board.vias); `parts` as plane_pair_board."""
    board = plane_pair_board(a=a, b=b, d=d, eps_r=eps_r, layers=6, parts=parts)
    fill = board.zones[0].filled
    st = board.stackup
    diels = list(st.dielectrics)
    diels[1] = Dielectric(d, eps_r, 0.02)  # In1-In2 (plane_pair_board sets it; In2-In3 follows)
    diels[2] = Dielectric(d, eps_r, 0.02)
    zones = [Zone("GND", "In1.Cu", fill), Zone("VDD", "In2.Cu", fill), Zone("GND", "In3.Cu", fill)]
    sv = [Via("GND", (x, y), 0.4e-3, 0.2e-3, ("F.Cu", "B.Cu")) for x, y in stitch]
    return replace(board, zones=zones, vias=[*board.vias, *sv], stackup=Stackup(st.copper, diels))


def six_layer_gnd_vdd_gnd_vdd_gnd(a: float = 0.05, b: float = 0.04, d: float = 0.2e-3, eps_r: float = 4.3,
                                  stitch: list[tuple[float, float]] = (), parts: list[dict] = ()) -> Board:
    """GND In1, VDD In2, GND In3, VDD In4, GND B.Cu, every gap from In1 down d (four cavities: the rail on two layers,
    each between two GND plates); `stitch` and `parts` as six_layer_gnd_vdd_gnd."""
    board = six_layer_gnd_vdd_gnd(a=a, b=b, d=d, eps_r=eps_r, stitch=stitch, parts=parts)
    fill = board.zones[0].filled
    st = board.stackup
    diels = [*st.dielectrics[:3], Dielectric(d, eps_r, 0.02), Dielectric(d, eps_r, 0.02)]  # In3-In4, In4-B.Cu
    zones = [*board.zones, Zone("VDD", "In4.Cu", fill), Zone("GND", "B.Cu", fill)]
    return replace(board, zones=zones, stackup=Stackup(st.copper, diels))


def fill_around(x0: float, y0: float, x1: float, y1: float, a: float = 0.05, b: float = 0.04
                ) -> list[list[tuple[float, float]]]:
    """Filled rings covering the a x b rectangle at the origin except the hole [x0, x1] x [y0, y1] (fractured, as
    KiCad fills: no hole ring), for a Zone's `filled`."""
    rect = [(0.0, 0.0, x0, b), (x1, 0.0, a, b), (x0, 0.0, x1, y0), (x0, y1, x1, b)]
    return [[(u0, v0), (u1, v0), (u1, v1), (u0, v1)] for u0, v0, u1, v1 in rect]


def split_gnd_board(a: float = 0.05, b: float = 0.04, d: float = 0.2e-3, parts: list[dict] = ()) -> Board:
    """VDD over x in [0, a]; GND only under the left 30 % and the right 30 % of it (a 40 % gap between: two islands,
    60 % overlap); `parts` as plane_pair_board."""
    board = plane_pair_board(a=a, b=b, d=d, parts=parts)
    gnd = [_rect_ring(0.0, 0.0, 0.3 * a, b), _rect_ring(0.7 * a, 0.0, a, b)]
    zones = [board.zones[0], Zone("GND", "In1.Cu", gnd)]
    return replace(board, zones=zones)


def rail_only_board(a: float = 0.05, b: float = 0.04) -> Board:
    """A VDD plane and no GND plane anywhere."""
    board = plane_pair_board(a=a, b=b, d=0.2e-3)
    return replace(board, zones=[board.zones[0]])


# ---- plane shapes of validation cases 3 and 4b: rectangles, the joints between them, two port positions (mm) ----

PLANE_SHAPES: dict[str, tuple[tuple[tuple[float, float, float, float], ...], tuple[tuple[int, int], ...],
                              tuple[tuple[float, float], ...]]] = {
    # an 80 x 60 mm L, arms 25 mm wide; a port near the end of each arm
    "L": (((0, 0, 80, 25), (0, 25, 25, 60)), ((0, 1),), ((68, 12), (12, 50))),
    # an 80 x 20 mm bar on a 20 x 35 mm stem; a port in the stem (off its centre line), one in the bar's right arm
    "T": (((0, 35, 80, 55), (30, 0, 50, 35)), ((0, 1),), ((38, 8), (72, 47))),
    # a 70 x 40 mm rectangle with a 10 x 25 mm notch from the top edge (a 15 mm neck); a port on each side of it
    "notched": (((0, 0, 30, 40), (30, 0, 40, 15), (40, 0, 70, 40)), ((0, 1), (1, 2)), ((12, 28), (58, 30))),
}


def plane_shape(name: str) -> tuple[list[tuple[float, float, float, float]], list[tuple[int, int]],
                                    list[tuple[float, float]]]:
    """PLANE_SHAPES[name] in metres: (rectangles (x0, y0, x1, y1), joints, port positions)."""
    rects, joints, ports = PLANE_SHAPES[name]
    return ([tuple(v * 1e-3 for v in r) for r in rects], list(joints), [(x * 1e-3, y * 1e-3) for x, y in ports])


def shape_board(name: str, *, d: float, eps_r: float = 4.3, tan_d: float = 0.02, net: str = "VDD",
                t_cu: float = 35e-6) -> Board:
    """plane_pair_board (VDD In2 over GND In1) on the union of plane_shape(name)'s rectangles, with a one-pin part
    P1, P2 at each port position: a 0.5 mm pad of `net` on F.Cu with a through via in it (0.2 mm drill)."""
    from shapely.geometry import box
    from shapely.ops import unary_union

    rects, _, ports = plane_shape(name)
    shape = unary_union([box(*r) for r in rects]).simplify(0)
    parts = [{"ref": f"P{k + 1}", "kind": "decap", "at": xy, "pins": [(0.0, 0.0, net, True)], "pkg": ""}
             for k, xy in enumerate(ports)]
    return plane_pair_board(a=0.0, b=0.0, d=d, eps_r=eps_r, tan_d=tan_d, outline=list(shape.exterior.coords)[:-1],
                            parts=parts, t_cu=t_cu)


# ---- PDN plane-model performance boards (spec §9) ---------------------------------------------------------------

_DECAP_PKGS = (("100nF", "Capacitor_SMD:C_0201_0603Metric", 0.6e-3, 0.3e-3),  # (value, lib_id, pad pitch, pad side)
               ("1uF", "Capacitor_SMD:C_0402_1005Metric", 1.0e-3, 0.5e-3),
               ("10uF", "Capacitor_SMD:C_0603_1608Metric", 1.6e-3, 0.8e-3),
               ("47uF", "Capacitor_SMD:C_0805_2012Metric", 2.0e-3, 1.0e-3))


def pdn_8layer_board(*, bga: tuple[int, int] = (10, 10), pitch: float = 1.0e-3, n_decaps: int = 60,
                     n_stitch: int = 400, seed: int = 0):
    """An 8-layer 100 x 80 mm board for the plane model's time budget (spec §9): F.Cu | GND In1 | sig In2 | VDD In3 |
    GND In4 | sig In5 | GND In6 | B.Cu (dielectrics 0.1, 0.2, 0.2, 0.1, 0.2, 0.2, 0.1 mm), so the VDD plane (90 x 70
    mm less a 25 x 20 mm corner notch) forms two cavities, In1/In3 (In2 between, ignored) and In3/In4, tied by every
    GND through via. Parts: U1, a bga[0] x bga[1] ball BGA at `pitch` on F.Cu at the centre (VDD/GND checkerboard, a
    through via in every ball pad); U2, the VRM (3 x 3 VDD and 3 x 3 GND via-in-pad pins, 1.2 mm pitch) at (14, 14)
    mm; U5, a second load (2 x 2 VDD + 2 x 2 GND pins) at (82, 45) mm; n_decaps two-pad decaps (_DECAP_PKGS: 0201 on
    B.Cu under U1, 0402 around it on F.Cu, 0603 further out, 0805 next to U2), a through via in each pad; n_stitch
    GND through vias on a jittered grid over the VDD plane, away from the parts. Deterministic for a given seed. Returns (board, RailSpec
    of VDD 0.9 V, source U2, sinks U1 20 A and U5 2 A, sign-off port U1, f_max 100 MHz, VRM 0.5 mOhm / 1 nH)."""
    import numpy as np

    from emsolver.project import RailSpec

    names = ["F.Cu", *[f"In{k}.Cu" for k in range(1, 7)], "B.Cu"]
    st = Stackup([CopperLayer(n, i, 35e-6 if i in (0, 7) else 17e-6) for i, n in enumerate(names)],
                 [Dielectric(t, 4.2 if t > 0.15e-3 else 3.9, 0.02)
                  for t in (0.1e-3, 0.2e-3, 0.2e-3, 0.1e-3, 0.2e-3, 0.2e-3, 0.1e-3)])
    rng = np.random.default_rng(seed)
    a, b = 100e-3, 80e-3
    gnd = _rect_ring(0.5e-3, 0.5e-3, a - 0.5e-3, b - 0.5e-3)
    vdd = [(5e-3, 5e-3), (95e-3, 5e-3), (95e-3, 55e-3), (70e-3, 55e-3), (70e-3, 75e-3), (5e-3, 75e-3)]
    zones = [Zone("GND", "In1.Cu", [gnd]), Zone("VDD", "In3.Cu", [vdd]), Zone("GND", "In4.Cu", [gnd]),
             Zone("GND", "In6.Cu", [gnd])]
    pads, vias, fps = [], [], []

    def pin(ref, num, net, xy, side, size, via=True):
        pads.append(Pad(ref, num, net, (side,), "rect", xy, (size, size), 0.0))
        if via:
            vias.append(Via(net, xy, 0.45e-3, 0.2e-3, ("F.Cu", "B.Cu")))

    cx, cy = 45e-3, 40e-3
    nx, ny = bga
    fps.append(Footprint("U1", "FPGA", "Package_BGA:BGA", "F.Cu", (cx, cy), 0.0))
    for i in range(nx):
        for j in range(ny):
            xy = (cx + (i - (nx - 1) / 2) * pitch, cy + (j - (ny - 1) / 2) * pitch)
            pin("U1", f"{i}_{j}", "VDD" if (i + j) % 2 == 0 else "GND", xy, "F.Cu", 0.4 * pitch)
    fps.append(Footprint("U2", "VRM", "Package_DFN_QFN:QFN", "F.Cu", (14e-3, 14e-3), 0.0))
    for i in range(3):
        for j in range(3):
            pin("U2", f"V{i}{j}", "VDD", (11e-3 + i * 1.2e-3, 12.8e-3 + j * 1.2e-3), "F.Cu", 0.6e-3)
            pin("U2", f"G{i}{j}", "GND", (15.4e-3 + i * 1.2e-3, 12.8e-3 + j * 1.2e-3), "F.Cu", 0.6e-3)
    fps.append(Footprint("U5", "ASIC", "Package_DFN_QFN:QFN", "F.Cu", (82e-3, 45e-3), 0.0))
    for k, (dx, dy) in enumerate(((-1, -1), (1, 1), (-1, 1), (1, -1))):
        pin("U5", str(k + 1), "VDD" if k < 2 else "GND", (82e-3 + dx * 0.6e-3, 45e-3 + dy * 0.6e-3), "F.Cu", 0.5e-3)
    half_x, half_y = (nx + 1) / 2 * pitch, (ny + 1) / 2 * pitch
    # 0201 sites: the channels between four balls (a ball centre + half a pitch each way), spread over the field
    sites = [(cx + (i - (nx - 2) / 2) * pitch, cy + (j - (ny - 2) / 2) * pitch) for j in range(0, ny - 1, 2)
             for i in range(0, nx - 1, 2)]
    n0201, n0402, n0805 = round(0.4 * n_decaps), round(0.35 * n_decaps), round(0.05 * n_decaps)
    n0603 = n_decaps - n0201 - n0402 - n0805
    step = max(1, len(sites) // max(n0201, 1))
    plan = [(0, "B.Cu", sites[(k * step) % len(sites)]) for k in range(n0201)]
    for k in range(n0402):  # a ring around U1 on F.Cu
        ang, r = 2 * math.pi * k / n0402, max(half_x, half_y) + 3e-3 + 2e-3 * (k % 3)
        plan.append((1, "F.Cu", (cx + r * math.cos(ang), cy + r * math.sin(ang))))
    plan += [(2, "F.Cu", None)] * n0603 + [(3, "F.Cu", (14e-3 + 3e-3 * k, 20e-3)) for k in range(n0805)]
    for k, (kind, side, at) in enumerate(plan):
        value, lib, p, s = _DECAP_PKGS[kind]
        while at is None:  # scattered bulk caps: anywhere on the plane clear of the other vias
            cand = (float(rng.uniform(10e-3, 90e-3)), float(rng.uniform(10e-3, 50e-3)))
            if min(math.hypot(cand[0] - v.center[0], cand[1] - v.center[1]) for v in vias) > 2.5e-3:
                at = cand
        ref = f"C{k + 1}"
        fps.append(Footprint(ref, value, lib, side, at, 0.0))
        pin(ref, "1", "VDD", (at[0] - p / 2, at[1]), side, s)
        pin(ref, "2", "GND", (at[0] + p / 2, at[1]), side, s)
    taken = np.array([v.center for v in vias])
    inside = Polygon(vdd).buffer(-1.5e-3)
    n_grid = 1.3 * n_stitch  # the notch and the parts take some grid points
    g = math.ceil(math.sqrt(n_grid * 90 / 70))
    rows = math.ceil(n_grid / g)
    grid = [(5e-3 + (i + 0.5) * 90e-3 / g, 5e-3 + (j + 0.5) * 70e-3 / rows) for i in range(g) for j in range(rows)]
    stitched = 0
    for x, y in grid:
        if stitched >= n_stitch:
            break
        x, y = x + float(rng.uniform(-1e-3, 1e-3)), y + float(rng.uniform(-1e-3, 1e-3))
        if not inside.contains(Point(x, y)):
            continue
        if np.hypot(*(taken - (x, y)).T).min() < 1.2e-3:
            continue
        vias.append(Via("GND", (x, y), 0.45e-3, 0.2e-3, ("F.Cu", "B.Cu")))
        taken = np.vstack([taken, (x, y)])
        stitched += 1
    xy = np.array([v.center for v in vias])
    gap = np.hypot(*(xy[:, None] - xy[None]).transpose(2, 0, 1)) + np.eye(len(xy))
    assert gap.min() > 0.5e-3, "pdn_8layer_board: two vias closer than 0.5 mm"
    board = board_with(pads=pads, vias=vias, zones=zones, footprints=fps, nets=["VDD", "GND"], stackup=st)
    board = replace(board, source_path="<synthetic-pdn-8layer>", outline=_rect_ring(0.0, 0.0, a, b))
    spec = RailSpec(net="VDD", voltage=0.9, source_ref="U2", sinks=[("U1", 20.0), ("U5", 2.0)], ref_net="GND",
                    load_step_a=10.0, fmax_hz=100e6, port_ref="U1", vrm=(0.5e-3, 1e-9, "user"))
    return board, spec


# ---- a regulator fed through a trace, end to end (copper-path plan Tasks 5 and 6; ruling P2) ----------------------

E2E_A, E2E_B = 40.0, 30.0  # mm, the plane pair
E2E_DECAPS = {"C1": (31, 10), "C2": (31, 20), "C3": (37, 10), "C4": (37, 20), "C5": (37, 13), "C6": (37, 17)}
E2E_ENTRY = (28.4, 15.0)  # the trace's via into the VDD plate (the trace runs 20 mm from R1's pad edge at x 8.4)
E2E_TP = (28.4, 16.4)  # the DC solve's GND test point beside the entry
E2E_LOAD = (34.0, 14.5)  # U1's VDD pad and via
# each port's rail via into the cavity, mm (R1's: its trace's entry): where Check 2's analytic plane takes its current
E2E_VIAS = {"R1": E2E_ENTRY, "U1": E2E_LOAD, **{ref: (x - 0.5, y) for ref, (x, y) in E2E_DECAPS.items()}}
E2E_DRILL = 0.3  # mm, every via's


def trace_fed_vrm_board(test_point: bool = False, parts=()) -> Board:
    """The end-to-end board of validation/test_path_cases.py (its module docstring): F.Cu | 0.2 | In1 GND | 0.2 | In2
    VDD | 0.2 | B.Cu, the planes 40 x 30 mm with a 0.8 mm antipad round every via of the other net; R1 (0R link, VDD
    pad 0.8 x 0.95 mm at (8, 15), SW pad beside it), its 0.5 mm trace to the via at E2E_ENTRY (F.Cu-In2); U1 (load) at
    (34, 15) and the six decaps (0402, 0.6 x 0.5 mm pads 1 mm apart) with a via in each pad (VDD F.Cu-In2, GND
    F.Cu-In1). test_point: TP1, a GND pad with a via to In1 at E2E_TP, for the DC solve of the GND plate only. parts:
    more F.Cu parts, each (ref, pads [(number, net, x, y, w, h)], tracks [(net, (x0, y0), (x1, y1), w)], vias [(net,
    x, y)]) in mm, their vias as the others (the planes' antipads cut round them too). Shared with the plane run's tests
    (engine/tests/test_plane_run.py), which run it through run_pdn_plane."""
    import shapely
    from emsolver.model import Track
    from emsolver.pdn.plane.validated import _fractured
    from shapely.geometry import box

    mm = 1e-3
    copper = [CopperLayer(n, k, 35e-6) for k, n in enumerate(("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"))]
    stack = Stackup(copper, [Dielectric(0.2 * mm, 4.3, 0.02) for _ in range(3)])
    pads, vias, fps = [], [], []

    def part(ref: str, items) -> None:
        ps = [Pad(ref, num, net, ("F.Cu",), "rect", (x * mm, y * mm), (w * mm, h * mm), 0.0)
              for num, net, x, y, w, h in items]
        pads.extend(ps)
        fps.append(Footprint(ref, "", "", "F.Cu", (sum(p.center[0] for p in ps) / len(ps),
                                                   sum(p.center[1] for p in ps) / len(ps)), 0.0))

    def via(net: str, x: float, y: float) -> None:
        vias.append(Via(net, (x * mm, y * mm), 0.6 * mm, E2E_DRILL * mm,
                        ("F.Cu", "In2.Cu" if net == "VDD" else "In1.Cu")))

    part("R1", [("1", "SW", 6.35, 15, 0.8, 0.95), ("2", "VDD", 8, 15, 0.8, 0.95)])
    via("VDD", *E2E_ENTRY)
    part("U1", [("1", "VDD", *E2E_LOAD, 0.6, 0.6), ("2", "GND", 34, 15.5, 0.6, 0.6)])
    via("VDD", *E2E_LOAD)
    via("GND", 34, 15.5)
    for ref, (x, y) in E2E_DECAPS.items():
        part(ref, [("1", "VDD", x - 0.5, y, 0.6, 0.5), ("2", "GND", x + 0.5, y, 0.6, 0.5)])
        via("VDD", x - 0.5, y)
        via("GND", x + 0.5, y)
    if test_point:
        part("TP1", [("1", "GND", *E2E_TP, 0.6, 0.6)])
        via("GND", *E2E_TP)
    tracks = [Track("F.Cu", "VDD", (8 * mm, 15 * mm), (E2E_ENTRY[0] * mm, E2E_ENTRY[1] * mm), 0.5 * mm)]
    for ref, items, runs, holes in parts:
        part(ref, items)
        tracks += [Track("F.Cu", net, (a[0] * mm, a[1] * mm), (b[0] * mm, b[1] * mm), w * mm) for net, a, b, w in runs]
        for net, x, y in holes:
            via(net, x, y)
    plane = box(0, 0, E2E_A * mm, E2E_B * mm)
    zones = [Zone(net, layer, _fractured(plane.difference(shapely.union_all(
        [Point(v.center).buffer(0.4 * mm, quad_segs=16) for v in vias if v.net != net]))))
             for net, layer in (("GND", "In1.Cu"), ("VDD", "In2.Cu"))]
    outline = [(0.0, 0.0), (E2E_A * mm, 0.0), (E2E_A * mm, E2E_B * mm), (0.0, E2E_B * mm)]
    return Board("<trace-fed regulator>", "0" * 64, outline, stack, ["VDD", "GND", "SW"], pads, tracks, [], vias,
                 zones, fps, [])
