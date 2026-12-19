"""openEMS/CSX XML writer (spec §6.1, §6.2): the structure openEMS's own LumpedPort produces, read back with
xml.etree; and, with a built openEMS (-m openems), a real run of a one-port case the writer produced.

openEMS is never imported: the writer is CopperEM's own code, the format was checked against openEMS's and CSXCAD's
XML readers (see csx.py) and is confirmed here by the executable itself."""

from __future__ import annotations

import itertools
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
from emsolver.pdn.fullwave.csx import DELTA_UNIT, F_LO_RATIO, POLES_PER_DECADE, debye_fit, write_xml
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
    # the stack (Debye materials, no conductivity: test_dielectrics_are_debye_fits) and the copper
    assert not props.findall("Material")
    mats = props.findall("DebyeMaterial")
    assert {e.get("Name") for e in mats} == {"dielectric_0", "dielectric_1", "dielectric_2", "resin_0", "resin_1"}
    assert all(e.find("Property").get("Kappa") is None and e.find("Property").get("EpsilonDelta_1") for e in mats)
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


def _eps_openems(prop, f):
    """eps(f) of a DebyeMaterial's Property element as openEMS has it (CSPropDebyeMaterial reads EpsilonDelta_k and
    EpsilonRelaxTime_k for k = 1, 2, ... while present; Operator_Ext_DebyeMaterial adds each pole as a branch of
    capacitance eps0 EpsilonDelta_k relaxing with EpsilonRelaxTime_k): Epsilon + sum_k d_k / (1 + j 2 pi f tau_k).
    Returns (eps, number of poles)."""
    eps = np.full(np.shape(f), float(prop.get("Epsilon")), dtype=complex)
    k = 1
    while prop.get(f"EpsilonDelta_{k}") is not None:
        d, tau = float(prop.get(f"EpsilonDelta_{k}")), float(prop.get(f"EpsilonRelaxTime_{k}"))
        assert d > 0 and tau > 0
        eps += d / (1 + 2j * np.pi * f * tau)
        k += 1
    assert prop.get(f"EpsilonRelaxTime_{k}") is None and prop.get("Kappa") is None  # no DC leakage
    return eps, k - 1


def _targets(m):
    """{material name: (eps_r, tan_d)} as the writer names them: each stack dielectric (in z order), and the resin
    in each inner copper layer's thickness (the mean of the two dielectrics around it)."""
    diel = sorted(m.dielectrics)
    out = {f"dielectric_{k}": (e, t) for k, (_, _, e, t) in enumerate(diel)}
    out.update({f"resin_{k}": ((lo[2] + hi[2]) / 2, (lo[3] + hi[3]) / 2) for k, (lo, hi) in
                enumerate(itertools.pairwise(diel)) if hi[0] > lo[1]})
    return out


@pytest.mark.parametrize(("tan_d", "f_top", "ratio"), [(0.02, 1e9, 100), (0.02, 3e9, 100), (0.002, 1e9, 100),
                                                       (0.002, 3e9, 100), (0.02, 1e9, 4)])
def test_dielectrics_are_debye_fits(tmp_path, tan_d, f_top, ratio):
    """Every dielectric is a multi-pole Debye material with the 2D model's eps_r (1 - j tan_d) (physics.y_shunt) over
    [f_lo, f_top], as openEMS evaluates it from the XML: tan_d within +-10 % (eps'', the loss, within +-1 %), and eps'
    exactly eps_r at the band's geometric middle. Across the band eps' drifts: a causal material with a constant loss
    cannot keep eps' constant (Kramers-Kronig), eps' falls about (2 / pi) eps_r tan_d per neper of frequency, so
    within +-tan_d ln(f_top / f_lo) / pi of eps_r: +-0.29 % for tan_d = 0.002 over two decades, inside +-1 %; +-2.9 %
    for tan_d = 0.02 over two decades, which no causal fit can bring inside +-1 % (eps' within +-1 % for tan_d 0.02
    holds over a band of 4:1, the last case). No conductivity: no DC leakage."""
    f_lo = f_top / ratio
    board = plane_pair_board(a=20 * MM, b=16 * MM, d=0.2 * MM, tan_d=tan_d,
                             parts=[{"ref": "U1", "kind": "load", "at": (10 * MM, 8 * MM), "pkg": "0402",
                                     "pins": [(-0.5 * MM, 0.0, "VDD", True), (0.5 * MM, 0.0, "GND", True)]}])
    spec = RailSpec("VDD", 1.0, "", [("U1", 1.0)], port_ref="U1")
    cavities, _ = find_cavities(board, spec.net, spec.ref_net)
    ports, _, _ = find_ports(board, spec, cavities, [])
    m = build_fw_model(board, spec, ports)
    write_xml(tmp_path / "sim.xml", m, build_mesh(m, f_top), 0, 0.5, f_top, f_lo=f_lo)
    props = ET.parse(tmp_path / "sim.xml").getroot().find("ContinuousStructure/Properties")
    mats = {e.get("Name"): e.find("Property") for e in props.findall("DebyeMaterial")}
    targets = _targets(m)
    assert set(mats) == set(targets) and not props.findall("Material")
    assert tan_d in {t for _, t in targets.values()}
    f = np.logspace(math.log10(f_lo), math.log10(f_top), 2001)
    f_mid = math.sqrt(f_lo * f_top)
    for name, (eps_r, td) in targets.items():
        eps, n = _eps_openems(mats[name], f)
        assert n >= POLES_PER_DECADE * math.log10(f_top / f_lo)  # poles beyond both band edges
        tan_fit = -eps.imag / eps.real
        assert np.max(np.abs(tan_fit / td - 1)) <= 0.10, name
        assert np.max(np.abs(-eps.imag / (eps_r * td) - 1)) <= 0.01, name
        assert _eps_openems(mats[name], np.array([f_mid]))[0][0].real == pytest.approx(eps_r, rel=1e-9)
        drift = np.max(np.abs(eps.real / eps_r - 1))
        kk = td * math.log(f_top / f_lo) / math.pi
        assert drift <= 1.05 * kk, (name, drift, kk)
        if kk <= 0.0095:
            assert drift <= 0.01, (name, drift)
        assert eps.real[0] > eps_r > eps.real[-1]  # falling with frequency, as a causal loss makes it


def test_write_xml_f_lo(tmp_path):
    """f_lo defaults to f_top / F_LO_RATIO (100); a passed f_lo moves the fitted band; f_lo outside (0, f_top) is an
    error."""
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    eps_r, tan_d = min(m.dielectrics)[2:]

    def poles(path):
        prop = next(e.find("Property") for e in ET.parse(path).getroot().iter("DebyeMaterial")
                    if e.get("Name") == "dielectric_0")
        out, k = [float(prop.get("Epsilon"))], 1
        while prop.get(f"EpsilonDelta_{k}") is not None:
            out += [float(prop.get(f"EpsilonDelta_{k}")), float(prop.get(f"EpsilonRelaxTime_{k}"))]
            k += 1
        return out

    def flat(fit):
        return [fit[0], *(v for pole in fit[1] for v in pole)]

    write_xml(tmp_path / "a.xml", m, mesh, 0, 0.5, F_TOP)
    assert F_LO_RATIO == 100
    assert poles(tmp_path / "a.xml") == pytest.approx(flat(debye_fit(eps_r, tan_d, F_TOP / 100, F_TOP)), rel=1e-12)
    write_xml(tmp_path / "b.xml", m, mesh, 0, 0.5, F_TOP, f_lo=15e6)
    assert poles(tmp_path / "b.xml") == pytest.approx(flat(debye_fit(eps_r, tan_d, 15e6, F_TOP)), rel=1e-12)
    for bad in (0.0, F_TOP, 2 * F_TOP):
        with pytest.raises(FullwaveError, match="f_lo"):
            write_xml(tmp_path / "c.xml", m, mesh, 0, 0.5, F_TOP, f_lo=bad)


def test_debye_fit_lossless_and_unfittable():
    """tan_d = 0 is a plain eps_r (no pole); a loss too large for eps_r over the band would need eps_inf < 1: an
    error, not an unstable material."""
    assert debye_fit(4.3, 0.0, 1e7, 1e9) == (4.3, [])
    with pytest.raises(FullwaveError, match="below 1"):
        debye_fit(1.2, 0.3, 1e5, 1e9)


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
    run = subprocess.run([str(found.path.resolve()), "sim.xml", "-v"], cwd=tmp_path, capture_output=True, text=True,
                         errors="replace", timeout=600, stdin=subprocess.DEVNULL, check=False)
    out = run.stdout + run.stderr
    assert run.returncode == 0, out[-3000:]
    for bad in ("skipping", "disabled", "Error", "unknown", "Unused"):
        assert bad not in out, out[-3000:]
    # the dielectrics' Debye poles are all in use (-v lists the extension; a pole too fast for the time step would be
    # skipped with a warning)
    n_poles = max(_eps_openems(e.find("Property"), np.array([1e9]))[1]
                  for e in ET.parse(tmp_path / "sim.xml").getroot().iter("DebyeMaterial"))
    debye = re.search(r"Debye Dispersive Material Extension ---\s+Debye poles N\s*:\s*(\d+)\s+Active cells\s*:\s*"
                      r"(\d+)", out)
    assert debye and int(debye.group(1)) == n_poles >= 5 and int(debye.group(2)) > 0, out[:6000]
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



def test_debye_on_cavity_dielectrics_only(tmp_path):
    """debye="cavity": only the dielectrics between the rail and reference plates (FwModel.cavities, the 2D model's
    cavities) are Debye fits; every other dielectric and resin is a plain Material of the same eps_r, lossless (the 2D
    model has no loss outside its cavities either). openEMS runs its Debye update on one thread only, so this cuts the
    run time where most of the stack is outside the cavities. Any other variant is an error."""
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    write_xml(tmp_path / "sim.xml", m, mesh, 0, 0.5, F_TOP, debye="cavity")
    props = ET.parse(tmp_path / "sim.xml").getroot().find("ContinuousStructure/Properties")
    targets = _targets(m)
    (z_lo, z_hi), = m.cavities
    inside = {f"dielectric_{k}" for k, (z0, z1, _, _) in enumerate(sorted(m.dielectrics))
              if z0 >= z_lo - 1e-12 and z1 <= z_hi + 1e-12}
    assert inside == {"dielectric_1"}  # In1-In2; the resin in In1's and In2's own thickness is outside the span
    debye = {e.get("Name") for e in props.findall("DebyeMaterial")}
    plain = {e.get("Name"): e.find("Property") for e in props.findall("Material")}
    assert debye == inside and set(plain) == set(targets) - inside
    for name, prop in plain.items():
        assert float(prop.get("Epsilon")) == pytest.approx(targets[name][0], rel=1e-12)
        assert prop.get("Kappa") is None
    write_xml(tmp_path / "all.xml", m, mesh, 0, 0.5, F_TOP)  # the default: Debye everywhere
    props = ET.parse(tmp_path / "all.xml").getroot().find("ContinuousStructure/Properties")
    assert {e.get("Name") for e in props.findall("DebyeMaterial")} == set(targets) and not props.findall("Material")
    with pytest.raises(FullwaveError, match="debye"):
        write_xml(tmp_path / "bad.xml", m, mesh, 0, 0.5, F_TOP, debye="outer")
