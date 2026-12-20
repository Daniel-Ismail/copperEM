"""openEMS/CSX XML for one full-wave run (spec §6.1, §6.2, §6.4). CopperEM writes this file itself and runs the
`openEMS` executable on it; openEMS and CSXCAD are never imported (§6.1).

The format is the one openEMS's own Python LumpedPort and CSXCAD write, as read by openEMS v0.37.0 (openems.cpp:
ParseFDTDSetup, Parse_XML_FDTDSetup) and CSXCAD v0.7.0 (ContinuousStructure::ReadFromXML, CSRectGrid, the
CSProp*::ReadFromXML and CSPrim*::ReadFromXML readers): checked against those sources, and confirmed by running the
executable on a file written here (tests/test_fullwave_csx.py, -m openems).

    <openEMS>
      <FDTD NumberOfTimesteps endCriteria> <Excitation Type="0" f0 fc/> <BoundaryCond xmin=.. zmax="MUR"/> </FDTD>
      <ContinuousStructure CoordSystem="0">
        <Properties> DebyeMaterial, Metal, LumpedElement, Excitation, ProbeBox ... each with <Primitives> </Properties>
        <RectilinearGrid DeltaUnit="0.001"> <XLines>..</XLines> <YLines/> <ZLines/> </RectilinearGrid>
      </ContinuousStructure>
    </openEMS>

- Units: DeltaUnit = DELTA_UNIT (1e-3): every coordinate is in mm, rounded to 1e-6 mm (1 nm). Grid lines and every
  coordinate snapped to them go through the same formatting, so a box face written on a line is that line to the bit.
- Excitation: a Gaussian pulse over 0..f_top (f0 = fc = f_top / 2: openEMS's f_max = f0 + fc). End criterion
  10 ** (end_db / 10) (energy, -50 dB -> 1e-5); NumberOfTimesteps = max_steps bounds the run (default 1e9, as
  openEMS's own Python default).
- Boundaries: MUR (first-order absorbing) on all six sides, behind the mesh's air margin (mesh.py). A plane pair
  radiates little; MUR is cheaper than PML and needs no extra cells.
- Copper (FwModel.metals, vias, straps): Metal (PEC), priority 100 (straps 110). Layers of copper are LinPoly
  extrusions from their bottom to their top face, vias and strap posts boxes, straps zero-thickness polygons. CSXCAD
  polygons are single rings, so a polygon with holes (a plane with antipads) is cut into hole-free pieces at the
  holes, whose union is the polygon. Copper is lossless (no conductor loss in the full-wave run; the 2D model has the
  skin-effect plate loss).
- Dielectrics: a DebyeMaterial (priority 10) per stack dielectric over the board outline. The 2D model's dielectric
  has a constant eps_r and tan_d at every frequency (physics.py: Y' = j w eps0 eps_r (1 - j tan_d) / d). openEMS
  v0.37 has multi-pole Debye materials (CSXCAD CSPropDebyeMaterial, read as EpsilonDelta_k / EpsilonRelaxTime_k,
  k = 1..N; openEMS Operator_Ext_DebyeMaterial):
      eps(f) = Epsilon + sum_k EpsilonDelta_k / (1 + j 2 pi f EpsilonRelaxTime_k)
  debye_fit fits that to eps_r (1 - j tan_d) over [f_lo, f_top] (write_xml's f_lo, default f_top / 100: the
  full-wave result's own f_lo, spec §6.5, is a few / (simulated time); Task 18 passes it): POLES_PER_DECADE poles
  log-spaced from POLE_MARGIN_DECADES below f_lo to as far above f_top, their weights by non-negative least squares
  on the relative error of eps'' = eps_r tan_d (the loss the 2D model's shunt conductance has), and Epsilon (eps_inf)
  so that eps' = eps_r exactly at the band's geometric middle. A causal material with a constant loss cannot keep a
  constant eps' (Kramers-Kronig): eps' falls by about (2 / pi) eps_r tan_d per neper of frequency, so across the band
  it runs from about eps_r (1 + tan_d ln(f_top / f_lo) / pi) at f_lo to eps_r (1 - ...) at f_top: +-2.9 % for
  tan_d = 0.02 over two decades (+-0.29 % for 0.002), against the 2D model's constant eps_r; tan_d itself is within
  +-3 % (eps'' within +-0.1 %) of the target there. No pole has a conductivity, so there is no DC leakage. A pole is
  only used by openEMS when its relaxation time is at least 3 time steps (else it is skipped, with a warning): the
  fastest, at f_top 10^POLE_MARGIN_DECADES, has 1 / (2 pi f_top 3.2), 50 ps at f_top = 1 GHz, against ~0.05-0.1 ps.
  The inner copper layers' own thickness is filled (where there is no copper) with the mean (eps_r, tan_d) of the two
  dielectrics around it (the resin), fitted the same way; the outer layers' with air. A layer inside a rail/reference
  plane pair is not such a gap: the model fills it with the pair's own dielectric (geometry._fill_pairs: the 2D
  cavity's series-average eps_r and thickness-weighted tan_d), a dielectric here like the others. Background: air.
  openEMS runs the Debye update on one thread (Engine_Ext_DebyeMaterial has no threaded update): 7 poles on a fifth
  of the demo's cells take it from 73 to 25.5 MC/s on 4 threads. write_xml's debye="cavity" fits only the dielectrics
  inside the rail/reference cavities (FwModel.cavities, the 2D model's dielectrics) and makes every other dielectric
  and resin a plain lossless Material of its eps_r: the 2D model has no loss outside its cavities either (the
  mounting branches are lossless inductances). debye="all" (the default) fits every one.
- Ports, as openEMS's LumpedPort(R = r_t, exc_dir = axis): every port a LumpedElement (R = r_t, Caps = 1) over its box
  `port_resist_<i>`; the excited port `excite` also an Excitation `port_excite_<i>` (E-field soft source, Type 0) over
  the box with its axis component -direction (direction = sign(stop - start) on the axis: the stop side, the rail strap,
  is driven positive); every port a voltage probe `port_ut_<i>` (Type 0, Weight -1) along the axis through the box
  (on the grid line nearest its centre) and a current probe `port_it_<i>` (Type 1, NormDir axis, Weight direction)
  across the box at mid-gap. openEMS writes each probe to a file of that name. i is the port's index in
  FwModel.ports (the 2D model's order). Every box is snapped to the mesh lines first.
"""

from __future__ import annotations

import itertools
import math
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from scipy.optimize import nnls
from shapely.geometry import Polygon, box

from ..plane.cavities import _polygons
from . import FullwaveError
from .geometry import FwModel
from .mesh import FwMesh

DELTA_UNIT = 1e-3  # m per drawing unit: coordinates in mm
MAX_STEPS = 1_000_000_000  # default NumberOfTimesteps (the end criterion stops the run)
PRIO_DIELECTRIC = 10
PRIO_METAL = 100
PRIO_STRAP = 110  # above the pads a pad-plane strap lies on: openEMS then counts it as used (else it warns)
F_LO_RATIO = 100  # write_xml's default f_lo: f_top / F_LO_RATIO
POLES_PER_DECADE = 2  # Debye poles per decade of frequency (log-spaced)
POLE_MARGIN_DECADES = 0.5  # the poles reach this far below f_lo and above f_top
_FIT_POINTS_PER_DECADE = 20  # samples of the band for the least-squares fit
DEBYE_VARIANTS = ("all", "cavity")  # write_xml's debye: Debye fits on every dielectric, or on the cavities' only


def _mm(v: float) -> str:
    return repr(round(float(v) / DELTA_UNIT, 6) + 0.0)


def _num(v: float) -> str:
    return repr(float(v))


def _snap(v: float, lines: np.ndarray) -> float:
    return float(lines[int(np.argmin(np.abs(lines - v)))])


def _hole_free(geom) -> list[Polygon]:
    """The polygons of `geom` cut into pieces without holes: each polygon with holes is split at the x of its middle
    hole's centroid (the line crosses that hole, and the pieces hold fewer holes), recursively. The pieces' union is
    the polygon."""
    out: list[Polygon] = []
    todo = list(_polygons(geom).geoms)
    while todo:
        p = todo.pop()
        if not p.interiors:
            out.append(p)
            continue
        xs = sorted(Polygon(r).centroid.x for r in p.interiors)
        cut = xs[len(xs) // 2]
        x0, y0, x1, y1 = p.bounds
        halves = (box(x0 - 1, y0 - 1, cut, y1 + 1), box(cut, y0 - 1, x1 + 1, y1 + 1))
        todo.extend(q for half in reversed(halves) for q in reversed(_polygons(p.intersection(half)).geoms))
    return out


def _vertices(el: ET.Element, poly: Polygon) -> None:
    for x, y in list(poly.exterior.coords)[:-1]:
        ET.SubElement(el, "Vertex", X1=_mm(x), X2=_mm(y))


def _extrusion(parent: ET.Element, geom, z0: float, z1: float, priority: int) -> None:
    """Hole-free pieces of `geom` from z0 to z1 (z0 == z1: a sheet)."""
    for poly in _hole_free(geom):
        if z1 > z0:
            e, top = float(_mm(z0)), float(_mm(z1))
            length = top - e
            while e + length < top:  # CSXCAD's top face (Elevation + Length) on the z1 line, not one ulp below it
                length = math.nextafter(length, math.inf)
            el = ET.SubElement(parent, "LinPoly", Priority=str(priority), NormDir="2", Elevation=repr(e),
                               Length=repr(length))
        else:
            el = ET.SubElement(parent, "Polygon", Priority=str(priority), NormDir="2", Elevation=_mm(z0))
        _vertices(el, poly)


def _box(parent: ET.Element, a, b, priority: int = 0) -> None:
    el = ET.SubElement(parent, "Box", Priority=str(priority))
    ET.SubElement(el, "P1", X=_mm(a[0]), Y=_mm(a[1]), Z=_mm(a[2]))
    ET.SubElement(el, "P2", X=_mm(b[0]), Y=_mm(b[1]), Z=_mm(b[2]))


def _prop(props: ET.Element, tag: str, **attrs) -> ET.Element:
    el = ET.SubElement(props, tag, **attrs)
    return el


def debye_eps(eps_inf: float, poles: list[tuple[float, float]], f) -> np.ndarray:
    """eps(f) of a Debye material as openEMS has it: eps_inf + sum d_eps / (1 + j 2 pi f tau), poles (d_eps, tau)."""
    w = 2 * np.pi * np.atleast_1d(np.asarray(f, dtype=float))
    return eps_inf + sum((d / (1 + 1j * w * tau) for d, tau in poles), np.zeros(w.shape, dtype=complex))


def debye_fit(eps_r: float, tan_d: float, f_lo: float, f_top: float) -> tuple[float, list[tuple[float, float]]]:
    """(eps_inf, [(d_eps, tau), ...]) of the Debye material that has eps_r (1 - j tan_d) over [f_lo, f_top]: the
    poles log-spaced, the weights by least squares on eps'', eps_inf for eps' = eps_r at sqrt(f_lo f_top) (module
    docstring). Poles of zero weight are left out; none at all for tan_d = 0. Raises FullwaveError when the fit needs
    eps_inf below 1 (a loss too large for eps_r over that band)."""
    if not 0 < f_lo < f_top:
        raise FullwaveError(f"bad full-wave band: f_lo {f_lo} Hz, f_top {f_top} Hz")
    if tan_d <= 0:
        return eps_r, []
    lo, hi = math.log10(f_lo) - POLE_MARGIN_DECADES, math.log10(f_top) + POLE_MARGIN_DECADES
    f_k = np.logspace(lo, hi, math.ceil((hi - lo) * POLES_PER_DECADE - 1e-9) + 1)
    n = max(50, math.ceil(math.log10(f_top / f_lo) * _FIT_POINTS_PER_DECADE) + 1)
    x = np.logspace(math.log10(f_lo), math.log10(f_top), n)[:, None] / f_k[None, :]
    weights, _ = nnls(x / (1 + x**2), np.ones(n))  # eps'' of unit poles over eps_r tan_d: relative least squares
    d_eps = weights * eps_r * tan_d
    keep = d_eps > 0
    d_eps, f_k = d_eps[keep], f_k[keep]
    x_mid = math.sqrt(f_lo * f_top) / f_k
    eps_inf = eps_r - float(np.sum(d_eps / (1 + x_mid**2)))
    if eps_inf < 1:
        raise FullwaveError(f"a dielectric of eps_r {eps_r} and tan_d {tan_d} over {f_lo:.3g}-{f_top:.3g} Hz needs a "
                            f"Debye eps_inf of {eps_inf:.3g}, below 1: narrow the band")
    return eps_inf, [(float(d), float(1 / (2 * math.pi * fk))) for d, fk in zip(d_eps, f_k)]


def _material(props: ET.Element, name: str, fit: tuple[float, list[tuple[float, float]]]) -> ET.Element:
    eps_inf, poles = fit
    el = _prop(props, "DebyeMaterial", Name=name, Isotropy="1")
    attrs = {"Epsilon": _num(eps_inf)}
    for k, (d_eps, tau) in enumerate(poles, 1):
        attrs[f"EpsilonDelta_{k}"] = _num(d_eps)
        attrs[f"EpsilonRelaxTime_{k}"] = _num(tau)
    ET.SubElement(el, "Property", **attrs)
    return ET.SubElement(el, "Primitives")


def _plain(props: ET.Element, name: str, eps_r: float) -> ET.Element:
    el = _prop(props, "Material", Name=name, Isotropy="1")
    ET.SubElement(el, "Property", Epsilon=_num(eps_r))
    return ET.SubElement(el, "Primitives")


def _in_cavity(z0: float, z1: float, spans: list[tuple[float, float]]) -> bool:
    return any(z0 >= lo - 1e-12 and z1 <= hi + 1e-12 for lo, hi in spans)


def _metal(props: ET.Element, name: str) -> ET.Element:
    return ET.SubElement(_prop(props, "Metal", Name=name), "Primitives")


def materials(m: FwModel, f_top: float, f_lo: float | None = None, debye: str = "all"
              ) -> list[tuple[str, float, float, float, tuple[float, list[tuple[float, float]]] | None]]:
    """(name, z0, z1, eps_r, fit) of every stack slab as write_xml writes it, in z order: each dielectric
    ("dielectric_<k>") and the resin in each inner copper layer's thickness ("resin_<k>", the mean of its two
    neighbours); fit (eps_inf, [(d_eps, tau), ...]) for a DebyeMaterial (debye_fit over [f_lo, f_top]), None for a
    plain Material of eps_r (debye="cavity", outside FwModel.cavities). f_lo None: f_top / F_LO_RATIO."""
    if debye not in DEBYE_VARIANTS:
        raise FullwaveError(f"unknown debye variant {debye!r}: one of {', '.join(DEBYE_VARIANTS)}")
    f_lo = f_top / F_LO_RATIO if f_lo is None else f_lo
    fits: dict[tuple[float, float], tuple[float, list[tuple[float, float]]]] = {}

    def entry(name: str, z0: float, z1: float, eps_r: float, tan_d: float):
        if debye == "all" or _in_cavity(z0, z1, m.cavities):
            if (eps_r, tan_d) not in fits:
                fits[(eps_r, tan_d)] = debye_fit(eps_r, tan_d, f_lo, f_top)
            return name, z0, z1, eps_r, fits[(eps_r, tan_d)]
        return name, z0, z1, eps_r, None

    diel = sorted(m.dielectrics)
    out = [entry(f"dielectric_{k}", z0, z1, eps_r, tan_d) for k, (z0, z1, eps_r, tan_d) in enumerate(diel)]
    for k, (lo, hi) in enumerate(itertools.pairwise(diel)):  # an inner copper layer's own thickness: resin
        if hi[0] > lo[1]:
            out.append(entry(f"resin_{k}", lo[1], hi[0], (lo[2] + hi[2]) / 2, (lo[3] + hi[3]) / 2))
    return out


def write_xml(path: Path, m: FwModel, mesh: FwMesh, excite: int, r_t: float, f_top: float, end_db: float = -50,
              *, max_steps: int = MAX_STEPS, f_lo: float | None = None, debye: str = "all") -> None:
    """Write the openEMS XML of `m` on `mesh` with port `excite` (index in m.ports) driven and every port terminated
    in r_t (ohm), a Gaussian pulse up to f_top (Hz), ending at end_db, the dielectrics fitted to their eps_r and tan_d
    over [f_lo, f_top] (f_lo default f_top / F_LO_RATIO; pass the run's own f_lo, spec §6.5), every one or only the
    cavities' (debye, DEBYE_VARIANTS) (module docstring)."""
    if not 0 <= excite < len(m.ports):
        raise FullwaveError(f"cannot excite port {excite}: the model has {len(m.ports)} ports")
    f_lo = f_top / F_LO_RATIO if f_lo is None else f_lo
    if not r_t > 0 or not f_top > 0 or not max_steps >= 1 or not 0 < f_lo < f_top:
        raise FullwaveError(f"bad run settings: R_t {r_t} ohm, f_lo {f_lo} Hz, f_top {f_top} Hz, {max_steps} time "
                            "steps")
    lines = (np.asarray(mesh.x), np.asarray(mesh.y), np.asarray(mesh.z))

    def snap3(p):
        return tuple(_snap(v, lines[k]) for k, v in enumerate(p))

    root = ET.Element("openEMS")
    fdtd = ET.SubElement(root, "FDTD", NumberOfTimesteps=str(int(max_steps)), endCriteria=_num(10 ** (end_db / 10)))
    ET.SubElement(fdtd, "Excitation", Type="0", f0=_num(f_top / 2), fc=_num(f_top / 2))
    ET.SubElement(fdtd, "BoundaryCond", xmin="MUR", xmax="MUR", ymin="MUR", ymax="MUR", zmin="MUR", zmax="MUR")
    cs = ET.SubElement(root, "ContinuousStructure", CoordSystem="0")
    props = ET.SubElement(cs, "Properties")

    for name, z0, z1, eps_r, fit in materials(m, f_top, f_lo, debye):
        prims = _material(props, name, fit) if fit is not None else _plain(props, name, eps_r)
        _extrusion(prims, m.outline, _snap(z0, lines[2]), _snap(z1, lines[2]), PRIO_DIELECTRIC)
    for layer, geom, z0, z1 in m.metals:
        _extrusion(_metal(props, f"metal_{layer}"), geom, _snap(z0, lines[2]), _snap(z1, lines[2]), PRIO_METAL)
    if m.vias:
        prims = _metal(props, "vias")
        for x, y, s, z0, z1 in m.vias:
            _box(prims, snap3((x - s / 2, y - s / 2, z0)), snap3((x + s / 2, y + s / 2, z1)), PRIO_METAL)
    for name, geom, z in m.straps:
        z = _snap(z, lines[2])
        _extrusion(_metal(props, f"strap_{name}"), geom, z, z, PRIO_STRAP)

    for i, (name, (x0, y0, z0, x1, y1, z1), axis) in enumerate(m.ports):
        start, stop = snap3((x0, y0, z0)), snap3((x1, y1, z1))
        if start[axis] == stop[axis]:
            raise FullwaveError(f"port {name} has no length on the mesh: its straps are closer than a mesh cell")
        direction = math.copysign(1.0, stop[axis] - start[axis])
        _box(ET.SubElement(_prop(props, "LumpedElement", Name=f"port_resist_{i}", Direction=str(axis), Caps="1",
                                 R=_num(r_t)), "Primitives"), start, stop)
        if i == excite:
            vec = ",".join(_num(-direction if k == axis else 0.0) for k in range(3))
            _box(ET.SubElement(_prop(props, "Excitation", Name=f"port_excite_{i}", Number="0", Enabled="1", Type="0",
                                     Excite=vec, Delay="0"), "Primitives"), start, stop)
        u0, u1 = list(start), list(stop)
        for k in range(3):
            if k != axis:  # through the box, on the grid line nearest its centre
                lo, hi = sorted((start[k], stop[k]))
                inside = lines[k][(lines[k] >= lo) & (lines[k] <= hi)]
                u0[k] = u1[k] = _snap((lo + hi) / 2, inside)
        _box(ET.SubElement(_prop(props, "ProbeBox", Name=f"port_ut_{i}", Type="0", Weight="-1"), "Primitives"),
             u0, u1)
        i0, i1 = list(start), list(stop)
        i0[axis] = i1[axis] = (start[axis] + stop[axis]) / 2
        _box(ET.SubElement(_prop(props, "ProbeBox", Name=f"port_it_{i}", Type="1", Weight=_num(direction),
                                 NormDir=str(axis)), "Primitives"), i0, i1)

    grid = ET.SubElement(cs, "RectilinearGrid", DeltaUnit=_num(DELTA_UNIT), CoordSystem="0")
    for tag, v in zip(("XLines", "YLines", "ZLines"), lines):
        ET.SubElement(grid, tag).text = ",".join(_mm(x) for x in v)
    ET.indent(root, space=" ")
    ET.ElementTree(root).write(Path(path), encoding="UTF-8", xml_declaration=True)
