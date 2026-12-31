"""The signal integrity field solver against openEMS: a trace and a pair with their real thickness under solder mask.

No published formula covers a thick, coated trace, so the other field solver is the reference. A straight line along y over
a PEC plane, excited near one end, absorbed at both, half of it modelled: a magnetic wall through the middle of the trace,
or an electric wall through the middle of the gap of a pair driven oppositely. The impedance comes from the voltages at three
places and the currents between them (A. R. Djordjevic et al.; openEMS's own microstrip port): Z = sqrt(V dV / (I dI)), beta =
sqrt(-dV dI / (V I)). Read at F_READ, where the line is much narrower than the wavelength and its impedance is still the
quasi-static one.
"""

from __future__ import annotations

import subprocess
import xml.etree.ElementTree as ET

import numpy as np
import pytest

from emsolver.pdn.fullwave.locate import locate_openems
from emsolver.si.field import Coat, Rect, Section, solve_section

UM = 1e-6
C0 = 299792458.0
H, T, MASK, EPS, EPS_MASK = 200 * UM, 35 * UM, 25 * UM, 4.3, 3.5
LENGTH, SIDE, TOP = 14e-3, 1.6e-3, 1.6e-3
F_TOP, F_READ = 20e9, 3e9
TOL = 0.02


def _graded(points: list[float], fine: float, coarse: float, stop: float) -> np.ndarray:
    """Lines through `points` (ends included), `fine` apart at the inner ones and growing by 1.35 away from them."""
    out = [points[0]]
    for a, b in zip(points, points[1:]):
        ends = (a in points[1:-1] or a == points[0] and a != stop, b in points[1:-1])
        left, right, x0, x1, d0, d1 = [], [], a, b, fine if ends[0] else coarse, fine if ends[1] else coarse
        while x1 - x0 > d0 + d1:
            if d0 <= d1:
                x0 += d0
                left.append(x0)
                d0 = min(d0 * 1.35, coarse)
            else:
                x1 -= d1
                right.append(x1)
                d1 = min(d1 * 1.35, coarse)
        out += left
        if x1 - x0 > 1.3 * min(d0, d1):
            out.append((x0 + x1) / 2)
        out += right[::-1] + [b]
    return np.array(out)


def _box(parent, name: str, tag: str, a, b, priority: int = 0, **attrs):
    p = ET.SubElement(parent, tag, Name=name, **attrs)
    box = ET.SubElement(ET.SubElement(p, "Primitives"), "Box", Priority=str(priority))
    for k, v in (("P1", a), ("P2", b)):
        ET.SubElement(box, k, **{c: f"{x * 1e3:.9g}" for c, x in zip("XYZ", v)})
    return p


def _write(path, x0: float, x1: float, wall: str, fine: float) -> dict:
    """The model with the trace from x0 to x1 and `wall` at x = 0; returns the probe places."""
    xs = _graded(sorted({0.0, x0, x1, max(x0 - MASK, 0.0), x1 + MASK, SIDE}), fine, 90 * UM, SIDE)
    zs = _graded([0.0, H, H + MASK, H + T, H + T + MASK, TOP], fine, 90 * UM, TOP)
    ys = np.linspace(0, LENGTH, 71)
    root = ET.Element("openEMS")
    fdtd = ET.SubElement(root, "FDTD", NumberOfTimesteps="400000", endCriteria="1e-5")
    ET.SubElement(fdtd, "Excitation", Type="0", f0=f"{F_TOP / 2:g}", fc=f"{F_TOP / 2:g}")
    ET.SubElement(fdtd, "BoundaryCond", xmin=wall, xmax="MUR", ymin="PML_8", ymax="PML_8", zmin="PEC", zmax="MUR")
    cs = ET.SubElement(root, "ContinuousStructure", CoordSystem="0")
    props = ET.SubElement(cs, "Properties")

    def dielectric(name, a, b, eps, priority):
        p = _box(props, name, "Material", a, b, priority)
        ET.SubElement(p, "Property", Epsilon=f"{eps:g}")

    dielectric("board", (0, 0, 0), (SIDE, LENGTH, H), EPS, 1)
    dielectric("mask", (0, 0, H), (SIDE, LENGTH, H + MASK), EPS_MASK, 1)
    dielectric("mask_over", (max(x0 - MASK, 0), 0, H), (x1 + MASK, LENGTH, H + T + MASK), EPS_MASK, 2)
    _box(props, "trace", "Metal", (x0, 0, H), (x1, LENGTH, H + T), 10)
    src = ys[13]
    _box(props, "source", "Excitation", (x0, src, 0), (x1, src, H), 5, Number="0", Enabled="1", Type="0", Excite="0,0,1", Delay="0")
    xc = xs[np.argmin(abs(xs - (x0 + x1) / 2))]
    k = 36
    for i in range(3):
        _box(props, f"u{i}", "ProbeBox", (xc, ys[k + i], 0), (xc, ys[k + i], H), Type="0", Weight="-1")
    # the magnetic field sits half a cell off the lines, so the loop does too: midway between trace and mask surface
    lo, hi = (0.0 if x0 == 0 else x0 - MASK / 2), x1 + MASK / 2
    for i in range(2):
        y = (ys[k + i] + ys[k + i + 1]) / 2
        _box(props, f"i{i}", "ProbeBox", (lo, y, H - MASK / 2), (hi, y, H + T + MASK / 2), Type="1", Weight="1", NormDir="1")
    grid = ET.SubElement(cs, "RectilinearGrid", DeltaUnit="1e-3", CoordSystem="0")
    for tag, v in (("XLines", xs), ("YLines", ys), ("ZLines", zs)):
        ET.SubElement(grid, tag).text = ",".join(f"{q * 1e3:.9g}" for q in v)
    ET.ElementTree(root).write(path, encoding="UTF-8", xml_declaration=True)
    return {"dy": ys[1] - ys[0], "cells": len(xs) * len(ys) * len(zs)}


def _line(tmp_path, x0: float, x1: float, wall: str, fine: float = 5 * UM) -> tuple[float, float]:
    """(impedance to the plane of the whole trace, eps_eff) by openEMS."""
    m = _write(tmp_path / "line.xml", x0, x1, wall, fine)
    got = subprocess.run([locate_openems().path, "line.xml", "--numThreads=4"], cwd=tmp_path, capture_output=True, text=True)
    assert got.returncode == 0, got.stderr[-2000:] + got.stdout[-2000:]

    def at(name):
        t, v = np.loadtxt(tmp_path / name, comments="%", unpack=True)[:2]
        return np.sum(v * np.exp(-2j * np.pi * F_READ * t)) * (t[1] - t[0])

    u, i = [at(f"u{k}") for k in range(3)], [at(f"i{k}") for k in range(2)]
    v, dv, c, dc = u[1], (u[2] - u[0]) / (2 * m["dy"]), (i[0] + i[1]) / 2, (i[1] - i[0]) / m["dy"]
    z = abs(np.sqrt(v * dv / (c * dc)))
    beta = abs(np.sqrt(-dv * dc / (v * c)))
    return z, (beta * C0 / (2 * np.pi * F_READ)) ** 2


def _section(*spans) -> Section:
    signals = tuple(Rect(a, b, -T, 0.0) for a, b in spans)
    return Section(signals, (Rect(-SIDE, SIDE, H, H),), ((0.0, H, EPS),), (-SIDE, SIDE), (-(TOP - H), H),
                   (Coat(0.0, MASK, EPS_MASK, True),))


@pytest.mark.openems
def test_a_coated_trace(tmp_path):
    w = 180 * UM
    half, eps = _line(tmp_path, 0.0, w / 2, "PMC")
    ours = solve_section(_section((-w / 2, w / 2))).single()
    print(f"trace: ours {ours.z0:.2f} ohm, eps_eff {ours.eps_eff:.3f}; openEMS {half / 2:.2f} ohm, {eps:.3f}")
    assert half / 2 == pytest.approx(ours.z0, rel=TOL)  # half the trace carries half the current
    assert np.sqrt(eps) == pytest.approx(np.sqrt(ours.eps_eff), rel=TOL)


@pytest.mark.openems
def test_a_coated_pair(tmp_path):
    w, gap = 150 * UM, 150 * UM
    odd, eps = _line(tmp_path, gap / 2, gap / 2 + w, "PEC")
    ours = solve_section(_section((-gap / 2 - w, -gap / 2), (gap / 2, gap / 2 + w))).differential()
    print(f"pair: ours {ours.z0:.2f} ohm, eps_eff {ours.eps_eff:.3f}; openEMS {2 * odd:.2f} ohm, {eps:.3f}")
    assert 2 * odd == pytest.approx(ours.z0, rel=TOL)
    assert np.sqrt(eps) == pytest.approx(np.sqrt(ours.eps_eff), rel=TOL)
