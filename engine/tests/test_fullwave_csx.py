"""openEMS/CSX XML writer (spec §6.1, §6.2): the structure openEMS's own LumpedPort produces, read back with
xml.etree; and, with a built openEMS (-m openems), a real run of a one-port case the writer produced.

openEMS is never imported: the writer is CopperEM's own code, the format was checked against openEMS's and CSXCAD's
XML readers (see csx.py) and is confirmed here by the executable itself."""

from __future__ import annotations

import math
import re
import subprocess
import xml.etree.ElementTree as ET

import numpy as np
import pytest
from cases import plane_pair_board
from shapely.geometry import Polygon
from shapely.ops import unary_union
from test_fullwave_geometry import _board, _model

from emsolver.constants import EPS0
from emsolver.pdn.fullwave import FullwaveError
from emsolver.pdn.fullwave.csx import DELTA_UNIT, write_xml
from emsolver.pdn.fullwave.geometry import build_fw_model
from emsolver.pdn.fullwave.locate import locate_openems
from emsolver.pdn.fullwave.mesh import build_mesh
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.ports import find_ports
from emsolver.project import RailSpec

MM = 1e-3
F_TOP = 3e9


def _write(tmp_path, excite=1, r_t=0.5, end_db=-50.0, **kw):
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    path = tmp_path / "sim.xml"
    write_xml(path, m, mesh, excite, r_t, F_TOP, end_db, **kw)
    return m, mesh, path, ET.parse(path).getroot()


def _box(prim):
    p1, p2 = prim.find("P1"), prim.find("P2")
    return (tuple(float(p1.get(k)) for k in "XYZ"), tuple(float(p2.get(k)) for k in "XYZ"))


def _lines(root, axis):
    text = root.find(f"ContinuousStructure/RectilinearGrid/{axis}Lines").text
    return np.array([float(v) for v in text.split(",")])


def test_xml_has_ports_probes_excitation(tmp_path):
    m, mesh, _, root = _write(tmp_path)
    assert DELTA_UNIT == 1e-3 and root.tag == "openEMS"
    fdtd = root.find("FDTD")
    assert float(fdtd.get("endCriteria")) == pytest.approx(1e-5)  # 10 ** (-50 / 10)
    assert int(float(fdtd.get("NumberOfTimesteps"))) > 0
    exc = fdtd.find("Excitation")
    assert exc.get("Type") == "0"  # Gaussian pulse
    f0, fc = float(exc.get("f0")), float(exc.get("fc"))
    assert f0 == pytest.approx(F_TOP / 2) and f0 + fc == pytest.approx(F_TOP)
    bc = fdtd.find("BoundaryCond")
    assert {bc.get(k) for k in ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax")} == {"MUR"}

    cs = root.find("ContinuousStructure")
    grid = cs.find("RectilinearGrid")
    assert float(grid.get("DeltaUnit")) == 1e-3
    for axis, lines in (("X", mesh.x), ("Y", mesh.y), ("Z", mesh.z)):
        assert np.allclose(_lines(root, axis), lines / DELTA_UNIT, rtol=0, atol=1e-6)
    props = cs.find("Properties")
    n = len(m.ports)
    assert n == 3
    lumped = {e.get("Name"): e for e in props.findall("LumpedElement")}
    assert set(lumped) == {f"port_resist_{i}" for i in range(n)}
    probes = {e.get("Name"): e for e in props.findall("ProbeBox")}
    assert set(probes) == {f"port_{k}_{i}" for i in range(n) for k in ("ut", "it")}
    excites = props.findall("Excitation")
    assert [e.get("Name") for e in excites] == ["port_excite_1"]  # only the excited port drives; the others are R_t
    for i, (name, box, axis) in enumerate(m.ports):
        le = lumped[f"port_resist_{i}"]
        assert float(le.get("R")) == 0.5 and int(le.get("Direction")) == axis and le.get("Caps") == "1"
        (s, e) = _box(le.find("Primitives/Box"))
        assert s[axis] != e[axis]  # spans the gap between the straps
        direction = math.copysign(1.0, e[axis] - s[axis])
        ut = probes[f"port_ut_{i}"]
        assert ut.get("Type") == "0" and float(ut.get("Weight")) == -1
        us, ue = _box(ut.find("Primitives/Box"))
        assert (us[axis], ue[axis]) == (s[axis], e[axis])  # along the port, inside it (on the grid line nearest its
        assert all(us[k] == ue[k] and min(s[k], e[k]) <= us[k] <= max(s[k], e[k])  # centre: openEMS would snap there)
                   for k in range(3) if k != axis)
        it = probes[f"port_it_{i}"]
        assert it.get("Type") == "1" and int(it.get("NormDir")) == axis and float(it.get("Weight")) == direction
        is_, ie = _box(it.find("Primitives/Box"))
        assert is_[axis] == ie[axis] == pytest.approx((s[axis] + e[axis]) / 2)  # across the port at mid-gap
        assert all((is_[k], ie[k]) == (s[k], e[k]) for k in range(3) if k != axis)
        if i == 1:
            ex = excites[0]
            vec = [float(v) for v in ex.get("Excite").split(",")]
            # as LumpedPort: E against the port direction, so the stop (rail) side is driven positive
            assert vec == [(-direction if k == axis else 0.0) for k in range(3)]
            assert ex.get("Type") == "0" and _box(ex.find("Primitives/Box")) == (s, e)
    # the stack and the copper
    mats = props.findall("Material")
    eps = sorted({float(e.find("Property").get("Epsilon")) for e in mats})
    assert 4.3 in eps
    kappa = [float(e.find("Property").get("Kappa")) for e in mats]
    assert all(k > 0 for k in kappa)  # tan d = 0.02 as a conductivity at the band centre
    metals = props.findall("Metal")
    assert metals and all(len(e.find("Primitives")) > 0 for e in metals)


def test_lumped_and_probe_boxes_on_mesh_lines(tmp_path):
    """Every box (vias, straps' ports, probes) is written on grid lines, the same text as the grid: openEMS then
    snaps nothing and the voltage probe runs exactly across the port."""
    _, _, _, root = _write(tmp_path)
    lines = {k: set(_lines(root, k)) for k in "XYZ"}
    props = root.find("ContinuousStructure/Properties")
    boxes = [b for tag in ("LumpedElement", "Excitation", "Metal") for e in props.findall(tag)
             for b in e.findall("Primitives/Box")]
    boxes += [b for e in props.findall("ProbeBox") if e.get("Name").startswith("port_ut") for b in
              e.findall("Primitives/Box")]
    assert boxes
    for b in boxes:
        for p in _box(b):
            assert all(v in lines[k] for v, k in zip(p, "XYZ")), p


def test_polygons_hole_free_and_cover_the_copper(tmp_path):
    """CSXCAD polygons are single rings: a plane with antipads is written as hole-free pieces whose union is the
    plane."""
    m, _, _, root = _write(tmp_path)
    props = root.find("ContinuousStructure/Properties")
    plane = next(g for name, g, _, _ in m.metals if name == "In1.Cu")
    metal = next(e for e in props.findall("Metal") if e.get("Name") == "metal_In1.Cu")
    pieces = []
    for prim in metal.find("Primitives"):
        assert prim.tag in ("LinPoly", "Polygon") and prim.get("NormDir") == "2"
        ring = [(float(v.get("X1")) * DELTA_UNIT, float(v.get("X2")) * DELTA_UNIT) for v in prim.findall("Vertex")]
        poly = Polygon(ring)
        assert poly.is_valid and not poly.interiors
        pieces.append(poly)
    union = unary_union(pieces)
    assert union.symmetric_difference(plane).area < 1e-12 * plane.area + 1e-14


def test_write_xml_rejects_bad_excite(tmp_path):
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    with pytest.raises(FullwaveError, match="excite"):
        write_xml(tmp_path / "x.xml", m, mesh, 3, 0.5, F_TOP)


def _one_port_case(tmp_path, end_db=-20.0, max_steps=30_000):
    """A 6 x 6 mm GND/VDD pair 0.2 mm apart with one two-pad load in the middle (via in each pad)."""
    mm = MM
    part = {"ref": "U1", "kind": "load", "at": (3 * mm, 3 * mm), "pkg": "0402",
            "pins": [(-0.5 * mm, 0.0, "VDD", True), (0.5 * mm, 0.0, "GND", True)]}
    board = plane_pair_board(a=6 * mm, b=6 * mm, d=0.2 * mm, parts=[part])
    spec = RailSpec("VDD", 1.0, "", [("U1", 1.0)], port_ref="U1")
    cavities, _ = find_cavities(board, spec.net, spec.ref_net)
    ports, _, _ = find_ports(board, spec, cavities, [])
    assert [p.name for p in ports] == ["U1"]
    m = build_fw_model(board, spec, ports)
    mesh = build_mesh(m, 5e9)
    write_xml(tmp_path / "sim.xml", m, mesh, 0, 1.0, 5e9, end_db, max_steps=max_steps)
    return m, mesh


def _probe_file(path):
    rows = []
    header = []
    for line in path.read_text().splitlines():
        if line.startswith("%"):
            header.append(line)
        elif line.strip():
            rows.append([float(v) for v in line.split()])
    return header, np.array(rows)


@pytest.mark.openems
def test_openems_runs_one_port_case(tmp_path):
    """openEMS parses the XML, runs it, and writes the port's voltage and current probes, with the lumped element,
    the excitation, both probes and every primitive accepted (no "skipping", "disabled" or "Unused" warning). And the
    probes mean what the writer says (V(rail) - V(ref), the current into the rail): Z = U / I of the 6 x 6 mm pair is
    capacitive at 2 GHz, at most 1 / (w C) of the bare plates (their fringing and the via inductance only lower it),
    and inductive at 4.5 GHz, past the series resonance of the plates with the vias (~3.3 GHz). A short between the
    nets, an open port or a flipped sign fails it. (2 GHz is above this short run's f_lo, a few / 2 ns.)"""
    found = locate_openems()
    if found is None:
        pytest.skip("no openEMS: set EMSOLVER_OPENEMS or put openEMS on PATH (tools/openems/build.sh)")
    _, mesh = _one_port_case(tmp_path)
    run = subprocess.run([str(found.path.resolve()), "sim.xml"], cwd=tmp_path, capture_output=True, text=True,
                         errors="replace", timeout=600, stdin=subprocess.DEVNULL, check=False)
    out = run.stdout + run.stderr
    assert run.returncode == 0, out[-3000:]
    for bad in ("skipping", "disabled", "Error", "unknown", "Unused"):
        assert bad not in out, out[-3000:]
    cells = re.search(r"FDTD simulation size: (\d+)x(\d+)x(\d+)", out)
    assert cells and tuple(int(v) for v in cells.groups()) == (len(mesh.x), len(mesh.y), len(mesh.z))
    series = {}
    for name, col in (("port_ut_0", "voltage"), ("port_it_0", "current")):
        header, data = _probe_file(tmp_path / name)
        assert header[-1].split()[1:] == ["t/s", col]
        assert data.shape[0] > 10 and data.shape[1] == 2 and np.all(np.isfinite(data))
        assert np.max(np.abs(data[:, 1])) > 0  # the port is driven and the probe sees it
        series[col] = data

    def z(f):
        u, i = (np.sum(d[:, 1] * np.exp(-2j * np.pi * f * d[:, 0])) for d in (series["voltage"], series["current"]))
        return u / i

    c_plates = EPS0 * 4.3 * (6 * MM) ** 2 / (0.2 * MM)
    z2, z45 = z(2e9), z(4.5e9)
    assert z2.imag < 0 and abs(z2) <= 1 / (2 * np.pi * 2e9 * c_plates), z2
    assert z45.imag > 0, z45

