import importlib.util
import json
import math
from dataclasses import replace
from pathlib import Path

import pytest

from emsolver.classify import classify
from emsolver.geometry import copper
from emsolver.io.kicad import load_kicad_pcb

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "examples" / "demo" / "demo.kicad_pcb"
DATA = Path(__file__).parent / "data"

_spec = importlib.util.spec_from_file_location("make_demo", ROOT / "examples" / "demo" / "make_demo.py")
make_demo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(make_demo)

B = load_kicad_pcb(DEMO)


def pad(board, ref, num):
    return next(p for p in board.pads if p.ref == ref and p.number == num)


def shoelace(ring):
    return 0.5 * abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1])))


def test_stackup():
    assert [c.name for c in B.stackup.copper] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert B.stackup.copper[2].thickness == pytest.approx(17e-6)
    assert B.stackup.dielectrics[1].eps_r == pytest.approx(4.2)
    assert B.stackup.z_between("In1.Cu", "In2.Cu") == pytest.approx(75e-6)
    # F.Cu -> B.Cu: 100 + 75 + 100 um dielectric plus the 17 + 17 um inner copper it passes through
    assert B.stackup.z_between("F.Cu", "B.Cu") == pytest.approx(275e-6 + 34e-6)


def test_nets_and_zones():
    assert "+0V85_CORE" in B.nets and "" not in B.nets
    z = [z for z in B.zones if z.net == "+0V85_CORE" and z.layer == "In2.Cu"][0]
    assert shoelace(z.filled[0]) == pytest.approx(make_demo.EXPECTED_PLANE_AREA_M2, rel=1e-9)


def test_outline_is_board_rectangle():
    xs = [p[0] for p in B.outline]
    ys = [p[1] for p in B.outline]
    assert (min(xs), max(xs), min(ys), max(ys)) == pytest.approx((0, 0.1, 0, 0.04))


def test_unfilled_zone_warns():
    assert any("refill" in w for w in B.warnings)


def test_unknown_token_ignored():
    assert not any("future_token" in w and "error" in w.lower() for w in B.warnings)


def test_rotated_and_flipped_pad_positions():
    p = pad(B, "U1", "A1")
    assert p.center == pytest.approx(make_demo.U1_PAD1_EXPECTED, abs=1e-9)
    q = pad(B, "U5", "1")
    assert q.center == pytest.approx(make_demo.U5_PAD1_EXPECTED, abs=1e-9) and q.layers == ("B.Cu",)


def test_vias_tracks_arcs_footprints():
    assert len(B.vias) == make_demo.N_VIAS
    assert all(v.layers == ("F.Cu", "B.Cu") for v in B.vias)
    assert B.vias[0].drill == pytest.approx(0.3e-3)
    assert len(B.arcs) == 1 and B.arcs[0].net == "USB_D_P"
    fp = next(f for f in B.footprints if f.ref == "C30")
    assert fp.value == "100nF" and "0201" in fp.lib_id
    assert pad(B, "U3", "3").pin_function == "SW"


def test_sha256_and_source():
    import hashlib
    assert B.sha256 == hashlib.sha256(DEMO.read_bytes()).hexdigest()


def test_kicad7_footprint_transforms_match_pcbnew():
    """Pad centres must match what KiCad's own pcbnew computed (Review Focus 4)."""
    ref = json.loads((DATA / "xform_ref.expected.json").read_text())["pads"]
    b = load_kicad_pcb(DATA / "xform_ref.kicad_pcb")
    assert any("stackup" in w for w in b.warnings)  # KiCad 7 board without a stackup section
    assert len(b.pads) == len(ref)
    for p in b.pads:
        e = ref[f"{p.ref}.{p.number}"]
        assert p.center == pytest.approx((e["center_mm"][0] * 1e-3, e["center_mm"][1] * 1e-3), abs=1e-9)
        assert math.cos(math.radians(p.angle_deg - e["angle_deg"])) == pytest.approx(1.0, abs=1e-12)
        assert list(p.layers) == e["layers"]


KICAD10_SNIPPET = """(kicad_pcb (version 20250901) (generator "pcbnew") (generator_version "10.0")
  (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
  (footprint "R:R_0402" (layer "F.Cu") (at 10 10)
    (property "Reference" "R1" (at 0 0 0) (layer "F.SilkS"))
    (property "Value" "0R" (at 0 0 0) (layer "F.Fab"))
    (pad "1" smd rect (at -0.5 0) (size 0.5 0.5) (layers "F.Cu") (net "VIN"))
    (pad "2" thru_hole circle (at 0.5 0) (size 0.8 0.8) (drill 0.4) (layers "*.Cu") (net "VOUT")))
  (segment (start 0 0) (end 5 0) (width 0.2) (layer "F.Cu") (net "VIN"))
  (via (at 5 0) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "VIN"))
)"""


def test_kicad10_nets_by_name(tmp_path):
    f = tmp_path / "k10.kicad_pcb"
    f.write_text(KICAD10_SNIPPET)
    b = load_kicad_pcb(f)
    assert set(b.nets) == {"VIN", "VOUT"}
    assert b.tracks[0].net == "VIN" and b.vias[0].net == "VIN"
    p2 = next(p for p in b.pads if p.number == "2")
    assert p2.layers == ("F.Cu", "B.Cu") and p2.drill == pytest.approx(0.4e-3)
    assert next(f for f in b.footprints if f.ref == "R1").value == "0R"


def test_truncated_file_is_a_format_error(tmp_path):
    from emsolver.io.kicad import KicadFormatError
    f = tmp_path / "cut.kicad_pcb"
    f.write_text(DEMO.read_text()[:5000])
    with pytest.raises(KicadFormatError, match="not a readable KiCad board"):
        load_kicad_pcb(f)


# How a zone joins its net's pads, as KiCad writes it. The two PS_1V2 zones are Kria's (examples/kria-k26, KiCad 7):
# `(connect_pads (clearance 0.1))` is a thermal relief (KiCad's default, no word written), `(connect_pads yes ...)`
# solid; `no` (none) and `thru_hole_only` (reliefs for plated through-hole pads) are KiCad's other two words. The
# relief's gap and spoke width are the zone fill's thermal_gap and thermal_bridge_width. A pad's or its footprint's
# `(zone_connect N)` overrides the zone's (0 none, 1 thermal, 2 solid, 3 reliefs for plated through-hole pads); the
# pad's own wins.
PAD_CONNECT = """(kicad_pcb (version 20221018) (generator pcbnew)
  (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
  (net 0 "") (net 1 "GND") (net 18 "PS_1V2")
  (footprint "R:R_0402" (layer "F.Cu") (at 140 96.6) (zone_connect 3)
    (fp_text reference "R156" (at 0 0) (layer "F.SilkS"))
    (pad "1" smd rect (at -0.5 0) (size 0.6 0.8) (layers "F.Cu") (net 18 "PS_1V2") (zone_connect 2))
    (pad "2" smd rect (at 0.5 0) (size 0.6 0.8) (layers "F.Cu") (net 18 "PS_1V2"))
    (pad "3" thru_hole circle (at 1.5 0) (size 0.8 0.8) (drill 0.4) (layers "*.Cu") (net 1 "GND") (zone_connect 0))
    (pad "4" smd rect (at 2.5 0) (size 0.6 0.8) (layers "F.Cu") (net 1 "GND") (zone_connect 1)))
  (footprint "R:R_0402" (layer "F.Cu") (at 120 96.6)
    (fp_text reference "R157" (at 0 0) (layer "F.SilkS"))
    (pad "1" smd rect (at -0.5 0) (size 0.6 0.8) (layers "F.Cu") (net 18 "PS_1V2")))
  (zone (net 18) (net_name "PS_1V2") (layer "F.Cu") (tstamp 00000000-0000-0000-0000-0000628f3d20) (hatch edge 0.508)
    (connect_pads (clearance 0.1))
    (min_thickness 0.1) (filled_areas_thickness no)
    (fill yes (thermal_gap 0.254) (thermal_bridge_width 0.254) (smoothing fillet) (radius 0.127))
    (polygon (pts (xy 133.2 96.5) (xy 155.1 96.5) (xy 155.1 98.18) (xy 129.57 98.18) (xy 129.57 95.1) (xy 131.8 95.1)))
    (filled_polygon (layer "F.Cu") (pts (xy 133.2 96.5) (xy 155.1 96.5) (xy 155.1 98.18) (xy 129.57 98.18))))
  (zone (net 18) (net_name "PS_1V2") (layer "F.Cu") (tstamp 00000000-0000-0000-0000-0000628f3cb1) (hatch edge 0.508)
    (priority 2)
    (connect_pads yes (clearance 0.254))
    (min_thickness 0.254) (filled_areas_thickness no)
    (fill yes (thermal_gap 0.508) (thermal_bridge_width 0.508) (smoothing fillet) (radius 0.127))
    (polygon (pts (xy 163.7 113.8) (xy 164.9 115) (xy 165.58 115) (xy 165.58 116)))
    (filled_polygon (layer "F.Cu") (pts (xy 163.7 113.8) (xy 164.9 115) (xy 165.58 115) (xy 165.58 116))))
  (zone (net 1) (net_name "GND") (layer "B.Cu") (hatch edge 0.508)
    (connect_pads no (clearance 0.2))
    (fill yes (thermal_gap 0.3) (thermal_bridge_width 0.4))
    (polygon (pts (xy 0 0) (xy 10 0) (xy 10 10) (xy 0 10)))
    (filled_polygon (layer "B.Cu") (pts (xy 0 0) (xy 10 0) (xy 10 10) (xy 0 10))))
  (zone (net 1) (net_name "GND") (layer "B.Cu") (hatch edge 0.508)
    (connect_pads thru_hole_only (clearance 0.2))
    (fill yes)
    (polygon (pts (xy 20 0) (xy 30 0) (xy 30 10) (xy 20 10)))
    (filled_polygon (layer "B.Cu") (pts (xy 20 0) (xy 30 0) (xy 30 10) (xy 20 10))))
)"""


def test_zone_and_pad_connection_modes(tmp_path):
    """The KiCad 7 forms (PAD_CONNECT): each zone of a net on a layer keeps its pad connection beside its outline
    (Zone.connects, one per Zone.outlines entry, in file order), with the relief's gap and spoke width (0 where the
    file gives none); each pad keeps its own override, else its footprint's (Pad.zone_connect, "" where neither has
    one). ZoneConnect.for_pad resolves KiCad's rule: the pad's override first, "thermal_tht" a relief for a pad with
    a drill and solid for an SMD pad."""
    from emsolver.model import ZoneConnect
    f = tmp_path / "connect.kicad_pcb"
    f.write_text(PAD_CONNECT)
    b = load_kicad_pcb(f)
    zones = {(z.net, z.layer): z for z in b.zones}
    rail, gnd = zones[("PS_1V2", "F.Cu")], zones[("GND", "B.Cu")]
    assert len(rail.outlines) == 2 and rail.connects == [ZoneConnect("thermal", 0.254e-3, 0.254e-3),
                                                         ZoneConnect("solid", 0.508e-3, 0.508e-3)]
    assert len(gnd.outlines) == 2 and gnd.connects == [ZoneConnect("none", 0.3e-3, 0.4e-3),
                                                       ZoneConnect("thermal_tht", 0.0, 0.0)]
    got = {f"{p.ref}.{p.number}": p.zone_connect for p in b.pads}
    assert got == {"R156.1": "solid", "R156.2": "thermal_tht", "R156.3": "none", "R156.4": "thermal", "R157.1": ""}
    pads = {f"{p.ref}.{p.number}": p for p in b.pads}
    thermal, tht = rail.connects[0], gnd.connects[1]
    assert [thermal.for_pad(pads[k]) for k in ("R156.1", "R156.2", "R156.3", "R156.4", "R157.1")] == [
        "solid", "solid", "none", "thermal", "thermal"]
    assert [tht.for_pad(pads[k]) for k in ("R156.3", "R157.1")] == ["none", "solid"]
    assert ZoneConnect("thermal_tht").for_pad(replace(pads["R157.1"], drill=0.4e-3)) == "thermal"


def test_kicad10_zone_connection_is_read():
    """KiCad 10's multi-line form (examples/demo-kicad10, written by pcbnew 10): `(connect_pads (clearance 0.3))` with
    no word is a thermal relief, its fill's `(thermal_gap 0.5)` and `(thermal_bridge_width 0.5)` the relief's gap and
    spokes; a board built in code has no connection (Zone.connects empty, Pad.zone_connect "")."""
    from emsolver.model import Zone, ZoneConnect
    b = load_kicad_pcb(ROOT / "examples" / "demo-kicad10" / "demo.kicad_pcb")
    assert b.zones and all(z.connects == [ZoneConnect("thermal", 0.5e-3, 0.5e-3)] * len(z.outlines) for z in b.zones)
    assert all(p.zone_connect == "" for p in b.pads)
    assert Zone("GND", "F.Cu", []).connects == [] and B.pads[0].zone_connect == ""


CUSTOM_PAD ="""(kicad_pcb (version 20240108) (generator "pcbnew")
  (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
  (net 0 "") (net 1 "VOUT")
  (footprint "Pkg:PowerPAK" (layer "F.Cu") (at 10 10)
    (property "Reference" "Q1" (at 0 0 0) (layer "F.SilkS"))
    (property "Value" "MOS" (at 0 0 0) (layer "F.Fab"))
    (pad "5" smd custom {at} (size 0.5 0.5) (layers "F.Cu" "F.Paste" "F.Mask") (net 1 "VOUT")
      (options (clearance outline) (anchor {anchor}))
      (primitives {prims}))))
"""
POWERPAK = "(gr_poly (pts (xy -2 -1.5) (xy 2 -1.5) (xy 2 1.5) (xy -2 1.5)) (width 0) (fill yes))"


def _custom_board(tmp_path, prims=POWERPAK, at="(at 0 0)", anchor="rect"):
    f = tmp_path / "custom.kicad_pcb"
    f.write_text(CUSTOM_PAD.format(prims=prims, at=at, anchor=anchor))
    return load_kicad_pcb(f)


def test_custom_pad_polygon_primitive(tmp_path):
    # /tmp/rev/custom.kicad_pcb from the review: a 4 x 3 mm pad stored as a 0.5 mm anchor + polygon
    from emsolver.geometry import pad_polygon
    b = _custom_board(tmp_path)
    assert pad_polygon(b.pads[0]).area == pytest.approx(12e-6, rel=1e-9)
    assert pad_polygon(b.pads[0]).bounds == pytest.approx((8e-3, 8.5e-3, 12e-3, 11.5e-3), abs=1e-12)
    assert not any("custom pad" in w for w in b.warnings)


def test_custom_pad_rotated_with_lines_circles_rects_and_arcs(tmp_path):
    from emsolver.geometry import pad_polygon
    prims = ("(gr_rect (start 0 0) (end 2 1) (width 0) (fill yes))"
             " (gr_line (start -3 0) (end -1 0) (width 0.4))"
             " (gr_circle (center 0 3) (end 0.5 3) (width 0) (fill yes))"
             " (gr_arc (start 0 -2) (mid 1 -3) (end 2 -2) (width 0.2))")
    p = _custom_board(tmp_path, prims, at="(at 0 0 90)", anchor="circle").pads[0]
    poly = pad_polygon(p)
    # rect 2 mm^2, line 2 x 0.4 + round caps, disc r 0.5, anchor disc r 0.25 (a quarter of it
    # inside the rect), arc of radius 1 over a half turn stroked 0.2 wide plus caps
    expected = 2 + (0.8 + math.pi * 0.04) + math.pi * 0.25 + 0.75 * math.pi * 0.0625 + (math.pi * 0.2 + math.pi * 0.01)
    assert poly.area * 1e6 == pytest.approx(expected, rel=1e-2)
    # KiCad +90 deg (y down) turns local +x into screen -y and local +y into screen +x
    minx, miny, maxx, maxy = (v * 1e3 for v in poly.bounds)
    assert (minx, maxx) == pytest.approx((6.9, 13.5), abs=1e-3)  # arc top (local y -3.1) .. disc (local y 3.5)
    assert (miny, maxy) == pytest.approx((7.9, 13.2), abs=1e-3)  # arc end cap (local x 2.1) .. line end (local x -3.2)


def test_unsupported_custom_primitive_warns_unvalidated(tmp_path):
    b = _custom_board(tmp_path, POWERPAK + " (gr_curve (pts (xy 0 0) (xy 1 1) (xy 2 1) (xy 3 0)) (width 0.2))")
    w = next(w for w in b.warnings if "custom pad" in w)
    assert "Q1.5" in w and "gr_curve" in w and w.severity == "unvalidated" and w.net == "VOUT"
    from cases import strip_board
    from emsolver.dc import run_dc
    from emsolver.results import validation_status
    dc = run_dc(*strip_board(20e-3, 1e-3, 35e-6))
    assert "gr_curve" in validation_status({"VOUT": dc}, {}, b.warnings)


ITEMS = """(kicad_pcb (version 20240108) (generator "pcbnew")
  (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
  (net 0 "") (net 1 "VOUT")
  (footprint "R:R_0603" (layer "F.Cu") (at 10 10)
    (property "Reference" "R1" (at 0 0 0) (layer "F.SilkS"))
    (pad "1" smd rect (at -0.8 0) {pad_size} (layers "F.Cu") (net 1 "VOUT")))
  (segment (start 0 0) (end 5 0) {seg_width} {seg_layer} (net 1))
  (via (at 5 0) (size 0.6) {via_drill} (layers "F.Cu" "B.Cu") (net 1))
  (zone (net 1) (net_name "VOUT") (layer "F.Cu")
    (filled_polygon (layer "F.Cu") {zone_pts})))
"""
_OK = {"pad_size": "(size 1 1)", "seg_width": "(width 0.25)", "seg_layer": '(layer "F.Cu")', "via_drill": "(drill 0.3)",
       "zone_pts": "(pts (xy 0 0) (xy 4 0) (xy 4 4))"}


@pytest.mark.parametrize("field,text,match", [
    ("seg_layer", "", r"segment #1: missing \(layer"),
    ("seg_width", "", r"segment #1: missing \(width"),
    ("seg_width", "(width)", r"segment #1: missing \(width"),
    ("pad_size", "", r"pad R1\.1: missing \(size"),
    ("pad_size", "(size 1)", r"pad R1\.1: missing \(size"),
    ("via_drill", "", r"via #1: missing \(drill"),
    ("zone_pts", "", r"zone VOUT/F\.Cu: missing \(pts"),
    ("zone_pts", "(pts (xy 0) (xy 4 0) (xy 4 4))", r"zone VOUT/F\.Cu: malformed"),
])
def test_missing_sub_token_is_a_format_error_naming_the_item(tmp_path, field, text, match):
    from emsolver.io.kicad import KicadFormatError
    f = tmp_path / "items.kicad_pcb"
    f.write_text(ITEMS.format(**{**_OK, field: text}))
    with pytest.raises(KicadFormatError, match=match):
        load_kicad_pcb(f)


def test_items_template_loads(tmp_path):
    f = tmp_path / "items.kicad_pcb"
    f.write_text(ITEMS.format(**_OK))
    b = load_kicad_pcb(f)
    assert len(b.tracks) == len(b.vias) == len(b.zones) == 1 and b.pads[0].size == pytest.approx((1e-3, 1e-3))


K10_DEMO = ROOT / "examples" / "demo-kicad10" / "demo.kicad_pcb"


def _all_items(board):
    return [*board.footprints, *board.pads, *board.tracks, *board.arcs, *board.vias]


def test_uuids_are_read_from_a_kicad10_board():
    b = load_kicad_pcb(K10_DEMO)
    items = _all_items(b)
    assert b.pads and b.tracks and b.vias and b.footprints
    assert all(len(i.uuid) == 36 and i.uuid == i.uuid.lower() for i in items)
    assert len({i.uuid for i in items}) == len(items)


def test_boards_without_uuids_read_empty_strings():
    assert all(i.uuid == "" for i in _all_items(B))


def test_tstamp_is_the_uuid_of_older_files_and_only_direct_children_count(tmp_path):
    text = K10_DEMO.read_text()
    f = tmp_path / "t.kicad_pcb"
    # rename the board-level segments' uuid to tstamp (older file format)
    lines = text.split("\n")
    out, in_seg = [], False
    for ln in lines:
        if ln.startswith("\t(segment"):
            in_seg = True
        if in_seg and ln.strip().startswith('(uuid "'):
            ln = ln.replace("(uuid ", "(tstamp ")
            in_seg = False
        out.append(ln)
    f.write_text("\n".join(out))
    old, new = load_kicad_pcb(f), load_kicad_pcb(K10_DEMO)
    assert [t.uuid for t in old.tracks] == [t.uuid for t in new.tracks] and old.tracks[0].uuid
    # a footprint's uuid is its own direct child, not that of a pad or text inside it
    first = text.index("\t(footprint")
    direct = [ln for ln in text[first:].split("\n")[:400] if ln.startswith('\t\t(uuid "')][0]
    assert new.footprints[0].uuid == direct.split('"')[1]


def _zst(tmp_path, text, name="snap.kicad_pcb.zst"):
    import zstandard
    f = tmp_path / name
    f.write_bytes(zstandard.ZstdCompressor().compress(text.encode("utf-8")))
    return f


def test_zst_board_loads_with_text_hash(tmp_path):
    import hashlib
    text = DEMO.read_bytes().decode("utf-8")  # as stored: read_text would turn a CRLF checkout (Windows) into LF
    b = load_kicad_pcb(_zst(tmp_path, text))
    assert b.sha256 == hashlib.sha256(text.encode("utf-8")).hexdigest() == B.sha256
    assert b.nets == B.nets and len(b.pads) == len(B.pads) and b.live is False


def test_corrupt_or_oversized_zst_is_a_format_error(tmp_path, monkeypatch):
    from emsolver.io import kicad
    bad = tmp_path / "bad.kicad_pcb.zst"
    bad.write_bytes(b"\x28\xb5\x2f\xfd not really zstd")
    with pytest.raises(kicad.KicadFormatError, match="bad.kicad_pcb.zst"):
        load_kicad_pcb(bad)
    monkeypatch.setattr(kicad, "MAX_BOARD_BYTES", 100)
    with pytest.raises(kicad.KicadFormatError, match="too large"):
        load_kicad_pcb(_zst(tmp_path, DEMO.read_text(encoding="utf-8")))


def test_teardrops_are_copper_but_no_pour(tmp_path):
    """KiCad stores a teardrop as a zone with `(attr (teardrop ...))`. Its copper counts, but it makes no pour of a trace."""
    def zone(net, x, size, attr=""):
        pts = f"(pts (xy {x} 0) (xy {x + size} 0) (xy {x + size} {size}) (xy {x} {size}))"
        return (f'(zone (net "{net}") (layer "F.Cu") {attr} (connect_pads yes (clearance 0)) (fill yes) '
                f'(polygon {pts}) (filled_polygon (layer "F.Cu") {pts}))')
    tear = "(attr (teardrop (type padvia)))"
    f = tmp_path / "teardrops.kicad_pcb"
    f.write_text('(kicad_pcb (version 20260206) (layers (0 "F.Cu" signal) (2 "B.Cu" signal)) '
                 + zone("SIG", 0, 10, tear) + zone("GND", 20, 1, tear) + zone("GND", 30, 5) + zone("GND", 40, 2, tear) + ")")
    b = load_kicad_pcb(f)
    by = {z.net: z for z in b.zones}
    assert by["SIG"].pours == [] and len(by["SIG"].filled) == 1
    assert by["GND"].teardrops == {0, 2} and [shoelace(r) for r in by["GND"].pours] == pytest.approx([25e-6])
    assert replace(by["GND"], net="G2").teardrops == {0, 2}
    assert copper(b, "F.Cu", "SIG").area == pytest.approx(100e-6)  # still conducts
    assert classify(b)["SIG"].cls == "low_speed"  # 100 mm2 of teardrop is no plane
