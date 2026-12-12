"""Generate the demo board examples/demo/demo.kicad_pcb (KiCad 9 file format).

A 100 x 40 mm, 4-layer board with a +0V85_CORE plane on In2.Cu (the mockup's plane),
a GND plane on In1.Cu, a VRM (U3), a rotated BGA-like load (U1), a load flipped to
B.Cu (U5), 0201 and 0603 decaps, through vias with antipads, signal tracks, one arc,
an unfilled zone (must trigger the "refill" warning) and an unknown token.

The module-level constants (EXPECTED_PLANE_AREA_M2, U1_PAD1_EXPECTED, ...) are computed
from the same numbers that are written, and the tests import them.

Run:  python examples/demo/make_demo.py
"""

from __future__ import annotations

import math
from pathlib import Path

from shapely.geometry import Point, Polygon, box
from shapely.ops import unary_union

OUT = Path(__file__).with_name("demo.kicad_pcb")
VIA_D, VIA_DRILL, ANTIPAD_D = 0.6, 0.3, 1.0  # mm


def kicad_rotate(x: float, y: float, angle_deg: float) -> tuple[float, float]:
    """KiCad's RotatePoint convention (y down; positive angle is CCW on screen)."""
    a = math.radians(angle_deg)
    return x * math.cos(a) + y * math.sin(a), y * math.cos(a) - x * math.sin(a)


def r6(v: float) -> float:
    return round(v, 6)


def fmt(v: float) -> str:
    s = f"{r6(v):.6f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


NETS = ["", "GND", "+0V85_CORE", "SW_CORE", "DDR_DQ0", "DDR_DQ1", "DDR_DQ2", "DDR_DQ3", "USB_D_P", "USB_D_N"]
NET = {n: i for i, n in enumerate(NETS)}

footprints: list[str] = []
pads_world: dict[str, tuple[float, float]] = {}
vias: list[tuple[float, float, str]] = []
tracks: list[tuple[tuple[float, float], tuple[float, float], float, str, str]] = []


def footprint(ref, value, lib, layer, at, angle, pads):
    """pads: (number, kind, shape, local x, local y, w, h, net, extra), local coords as stored."""
    side = "B" if layer == "B.Cu" else "F"
    lines = [f'  (footprint "{lib}" (layer "{layer}") (at {fmt(at[0])} {fmt(at[1])} {fmt(angle)})',
             f'    (property "Reference" "{ref}" (at 0 -2 {fmt(angle)}) (layer "{side}.SilkS"))',
             f'    (property "Value" "{value}" (at 0 2 {fmt(angle)}) (layer "{side}.Fab"))']
    for num, kind, shape, lx, ly, w, h, net, extra in pads:
        dx, dy = kicad_rotate(lx, ly, angle)
        wx, wy = r6(at[0] + dx), r6(at[1] + dy)
        pads_world[f"{ref}.{num}"] = (wx, wy)
        if kind == "smd":
            lay = f'"{side}.Cu" "{side}.Paste" "{side}.Mask"'
            drill = ""
        else:
            lay = '"*.Cu" "*.Mask"'
            drill = f" (drill {fmt(extra.pop('drill'))})"
        rr = " (roundrect_rratio 0.25)" if shape == "roundrect" else ""
        pf = f' (pinfunction "{extra["pinfunction"]}")' if "pinfunction" in extra else ""
        lines.append(f'    (pad "{num}" {kind} {shape} (at {fmt(lx)} {fmt(ly)} {fmt(angle)}) (size {fmt(w)} {fmt(h)})'
                     f'{drill} (layers {lay}){rr} (net {NET[net]} "{net}"){pf})')
    lines.append("  )")
    footprints.append("\n".join(lines))


def track(a, b, w, layer, net):
    tracks.append(((r6(a[0]), r6(a[1])), (r6(b[0]), r6(b[1])), w, layer, net))


# --- U3: VRM (F.Cu, 0 deg). Pad 1 = VOUT source, pad 2 = GND, pad 3 = SW.
U3 = (12.0, 20.0)
footprint("U3", "TPS54620", "Package_SON:VSON-14_3.5x4.5mm", "F.Cu", U3, 0,
          [("1", "smd", "rect", -1.6, 0, 2.4, 3.0, "+0V85_CORE", {}),
           ("2", "smd", "rect", 1.6, 0, 2.4, 3.0, "GND", {}),
           ("3", "smd", "rect", 0, -2.6, 1.0, 0.8, "SW_CORE", {"pinfunction": "SW"})])
for dx in (-2.1, -1.1):
    for dy in (-1.0, 0.0, 1.0):
        vias.append((U3[0] + dx, U3[1] + dy, "+0V85_CORE"))
for dx in (1.1, 2.1):
    for dy in (-1.0, 0.0, 1.0):
        vias.append((U3[0] + dx, U3[1] + dy, "GND"))
track((U3[0], U3[1] - 2.6), (U3[0] + 6, U3[1] - 2.6), 1.0, "F.Cu", "SW_CORE")

# --- U1: BGA-like load (F.Cu, rotated 90 deg). 3x3 power balls, pitch 1.0, 4 vias between.
U1, U1_ANG = (72.0, 14.0), 90
u1_pads = []
for i, row in enumerate("ABC"):
    for j in range(3):
        u1_pads.append((f"{row}{j + 1}", "smd", "circle", (j - 1) * 1.0, (i - 1) * 1.0, 0.5, 0.5, "+0V85_CORE", {}))
u1_pads += [("D1", "smd", "circle", -1.0, 2.0, 0.5, 0.5, "GND", {}),
            ("D3", "smd", "circle", 1.0, 2.0, 0.5, 0.5, "GND", {})]
sig = ["DDR_DQ0", "DDR_DQ1", "DDR_DQ2", "DDR_DQ3", "USB_D_P", "USB_D_N"]
for k, net in enumerate(sig):
    u1_pads.append((f"E{k + 1}", "smd", "circle", -2.5 + k * 1.0, -2.0, 0.4, 0.4, net, {}))
footprint("U1", "SoC", "Package_BGA:BGA-36_6x6mm", "F.Cu", U1, U1_ANG, u1_pads)
for vx in (-0.5, 0.5):
    for vy in (-0.5, 0.5):
        wx, wy = kicad_rotate(vx, vy, U1_ANG)
        v = (U1[0] + wx, U1[1] + wy)
        vias.append((v[0], v[1], "+0V85_CORE"))
        for px in (vx - 0.5, vx + 0.5):
            for py in (vy - 0.5, vy + 0.5):
                qx, qy = kicad_rotate(px, py, U1_ANG)
                track(v, (U1[0] + qx, U1[1] + qy), 0.2, "F.Cu", "+0V85_CORE")
for num in ("D1", "D3"):
    p = pads_world[f"U1.{num}"]
    vias.append((p[0] + 0.0, p[1] + 0.9, "GND"))
    track(p, (p[0], p[1] + 0.9), 0.25, "F.Cu", "GND")
for k, net in enumerate(sig[:4]):
    p = pads_world[f"U1.E{k + 1}"]
    track(p, (p[0] + 12.0, p[1]), 0.1, "F.Cu", net)

# --- U5: second load, flipped to B.Cu (stored the way KiCad stores a flipped footprint:
# B.* layers and mirrored local y), rotated 180 deg.
U5 = (80.0, 30.0)
footprint("U5", "PHY", "Package_DFN_QFN:DFN-6_2x2mm", "B.Cu", U5, 180,
          [("1", "smd", "rect", -0.65, 0.5, 0.6, 0.8, "+0V85_CORE", {}),
           ("2", "smd", "rect", 0.65, 0.5, 0.6, 0.8, "+0V85_CORE", {}),
           ("3", "smd", "rect", 0.0, -0.6, 1.6, 0.4, "GND", {})])
for num in ("1", "2"):
    p = pads_world[f"U5.{num}"]
    vias.append((p[0], p[1] - 1.2, "+0V85_CORE"))
    track(p, (p[0], p[1] - 1.2), 0.4, "B.Cu", "+0V85_CORE")

# --- Decaps: 4 x 100nF 0201 near U1, 2 x 22uF 0603 near U3. Each pad gets its own via.
caps = [("C30", 66.0, 10.0), ("C31", 66.0, 12.0), ("C32", 66.0, 16.0), ("C33", 66.0, 18.0)]
for ref, x, y in caps:
    footprint(ref, "100nF", "Capacitor_SMD:C_0201_0603Metric", "F.Cu", (x, y), 0,
              [("1", "smd", "roundrect", -0.32, 0, 0.46, 0.4, "+0V85_CORE", {}),
               ("2", "smd", "roundrect", 0.32, 0, 0.46, 0.4, "GND", {})])
    vias.append((x - 0.32, y - 0.6, "+0V85_CORE"))
    track((x - 0.32, y), (x - 0.32, y - 0.6), 0.2, "F.Cu", "+0V85_CORE")
    vias.append((x + 0.32, y + 0.6, "GND"))
    track((x + 0.32, y), (x + 0.32, y + 0.6), 0.2, "F.Cu", "GND")
for ref, x, y in [("C10", 18.0, 15.0), ("C11", 18.0, 25.0)]:
    footprint(ref, "22uF", "Capacitor_SMD:C_0603_1608Metric", "F.Cu", (x, y), 0,
              [("1", "smd", "roundrect", -0.775, 0, 0.9, 0.95, "+0V85_CORE", {}),
               ("2", "smd", "roundrect", 0.775, 0, 0.9, 0.95, "GND", {})])
    vias.append((x - 0.775, y + 1.0, "+0V85_CORE"))
    track((x - 0.775, y), (x - 0.775, y + 1.0), 0.3, "F.Cu", "+0V85_CORE")
    vias.append((x + 0.775, y + 1.0, "GND"))
    track((x + 0.775, y), (x + 0.775, y + 1.0), 0.3, "F.Cu", "GND")

vias = [(r6(x), r6(y), n) for x, y, n in vias]


def fractured(poly: Polygon) -> Polygon:
    """Turn holes into notches with 0.1 um slits to the top edge, like KiCad's fractured fills."""
    if poly.geom_type == "MultiPolygon":  # drop islands, like KiCad's island removal
        poly = max(poly.geoms, key=lambda g: g.area)
    if not poly.interiors:
        return poly
    slits = []
    top = poly.bounds[1] - 1.0
    for ring in poly.interiors:
        x = min(ring.coords, key=lambda c: (c[1], c[0]))
        slits.append(box(x[0] - 5e-5, top, x[0] + 5e-5, x[1] + 1e-3))
    out = poly.difference(unary_union(slits))
    assert out.geom_type == "Polygon" and not out.interiors, out.geom_type
    return out


def antipads(net_keep: str) -> list:
    return [Point(x, y).buffer(ANTIPAD_D / 2, quad_segs=8) for x, y, n in vias if n != net_keep]


# +0V85_CORE plane on In2.Cu: 93 x 34 mm with a notch (the mockup's plane shape).
PLANE_OUTLINE = [(3, 3), (96, 3), (96, 37), (60, 37), (60, 30), (40, 30), (40, 37), (3, 37)]
plane = fractured(Polygon(PLANE_OUTLINE).difference(unary_union(antipads("+0V85_CORE"))))
gnd = fractured(box(1, 1, 99, 39).difference(unary_union(antipads("GND"))))


def ring_pts(poly: Polygon) -> list[tuple[float, float]]:
    return [(r6(x), r6(y)) for x, y in list(poly.exterior.coords)[:-1]]


def shoelace(ring):
    return 0.5 * abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1])))


PLANE_RING = ring_pts(plane)
GND_RING = ring_pts(gnd)
EXPECTED_PLANE_AREA_M2 = shoelace([(x * 1e-3, y * 1e-3) for x, y in PLANE_RING])
U1_PAD1_EXPECTED = tuple(v * 1e-3 for v in pads_world["U1.A1"])
U5_PAD1_EXPECTED = tuple(v * 1e-3 for v in pads_world["U5.1"])
N_VIAS = len(vias)


def zone(net, layer, outline, fill_ring):
    pts = " ".join(f"(xy {fmt(x)} {fmt(y)})" for x, y in outline)
    s = (f'  (zone (net {NET[net]}) (net_name "{net}") (layer "{layer}") (hatch edge 0.5)\n'
         f'    (connect_pads (clearance 0.3)) (min_thickness 0.2) (filled_areas_thickness no)\n'
         f'    (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))\n'
         f'    (polygon (pts {pts}))')
    if fill_ring is not None:
        fp = " ".join(f"(xy {fmt(x)} {fmt(y)})" for x, y in fill_ring)
        s += f'\n    (filled_polygon (layer "{layer}") (pts {fp}))'
    return s + "\n  )"


def build() -> str:
    out = ['(kicad_pcb (version 20241229) (generator "pcbnew") (generator_version "9.0")',
           "  (general (thickness 0.444) (legacy_teardrops no))",
           '  (paper "A4")',
           '  (layers (0 "F.Cu" signal) (4 "In1.Cu" power) (6 "In2.Cu" power) (2 "B.Cu" signal)'
           ' (1 "F.Mask" user) (3 "B.Mask" user) (5 "F.SilkS" user "F.Silkscreen") (7 "B.SilkS" user "B.Silkscreen")'
           ' (13 "F.Paste" user) (15 "B.Paste" user) (25 "Edge.Cuts" user) (35 "F.Fab" user) (33 "B.Fab" user))',
           "  (setup",
           "    (stackup",
           '      (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))',
           '      (layer "F.Cu" (type "copper") (thickness 0.035))',
           '      (layer "dielectric 1" (type "prepreg") (thickness 0.1) (material "FR4") (epsilon_r 3.9) (loss_tangent 0.02))',
           '      (layer "In1.Cu" (type "copper") (thickness 0.017))',
           '      (layer "dielectric 2" (type "core") (thickness 0.075) (material "FR4") (epsilon_r 4.2) (loss_tangent 0.02))',
           '      (layer "In2.Cu" (type "copper") (thickness 0.017))',
           '      (layer "dielectric 3" (type "prepreg") (thickness 0.1) (material "FR4") (epsilon_r 3.9) (loss_tangent 0.02))',
           '      (layer "B.Cu" (type "copper") (thickness 0.035))',
           '      (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))',
           '      (copper_finish "ENIG") (dielectric_constraints no))',
           "    (pad_to_mask_clearance 0)",
           "    (future_token 1))"]
    out += [f'  (net {i} "{n}")' for i, n in enumerate(NETS)]
    out += footprints
    out.append('  (gr_rect (start 0 0) (end 100 40) (stroke (width 0.05) (type default)) (fill none) (layer "Edge.Cuts"))')
    for (a, b, w, layer, net) in tracks:
        out.append(f'  (segment (start {fmt(a[0])} {fmt(a[1])}) (end {fmt(b[0])} {fmt(b[1])}) (width {fmt(w)})'
                   f' (layer "{layer}") (net {NET[net]}))')
    # USB pair: straight runs plus one arc on USB_D_P.
    pp, pn = pads_world["U1.E5"], pads_world["U1.E6"]
    out.append(f'  (segment (start {fmt(pp[0])} {fmt(pp[1])}) (end {fmt(pp[0] + 6)} {fmt(pp[1])}) (width 0.15) (layer "F.Cu") (net {NET["USB_D_P"]}))')
    out.append(f'  (arc (start {fmt(pp[0] + 6)} {fmt(pp[1])}) (mid {fmt(pp[0] + 6 + 1.414214)} {fmt(pp[1] - 0.585786)})'
               f' (end {fmt(pp[0] + 8)} {fmt(pp[1] - 2)}) (width 0.15) (layer "F.Cu") (net {NET["USB_D_P"]}))')
    out.append(f'  (segment (start {fmt(pn[0])} {fmt(pn[1])}) (end {fmt(pn[0] + 6)} {fmt(pn[1])}) (width 0.15) (layer "F.Cu") (net {NET["USB_D_N"]}))')
    for x, y, n in vias:
        out.append(f'  (via (at {fmt(x)} {fmt(y)}) (size {fmt(VIA_D)}) (drill {fmt(VIA_DRILL)}) (layers "F.Cu" "B.Cu") (net {NET[n]}))')
    out.append(zone("+0V85_CORE", "In2.Cu", PLANE_OUTLINE, PLANE_RING))
    out.append(zone("GND", "In1.Cu", [(1, 1), (99, 1), (99, 39), (1, 39)], GND_RING))
    out.append(zone("GND", "B.Cu", [(60, 33), (99, 33), (99, 39), (60, 39)], None))  # never filled
    out.append(")")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    OUT.write_text(build())
    print(f"wrote {OUT} ({N_VIAS} vias, plane {EXPECTED_PLANE_AREA_M2 * 1e6:.1f} mm^2)")
