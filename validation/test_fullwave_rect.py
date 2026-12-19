"""Validation case 6 (spec §8): openEMS's full check of a 20 x 20 mm plane pair against the analytic cavity.

The board: two 20 x 20 mm PEC plates (35 um, as the full-wave models copper), 0.2 mm of FR-4 (eps_r 4.3, tan_d 0.02)
between them and air around, and two ports P1 at (5, 6) mm and P2 at (14, 13) mm: vertical lumped ports across the
cavity, PORT_W square, each with PORT_CELLS mesh cells across it (the production mesh, mesh.build_mesh, plus those
lines), so its current sheet is resolved as the analytic port's uniform current square. Ports in the plate, not on
pads: the pad and via loop above a cavity is the 2D model's mounting closed forms and case 7's matter; here the
full-wave engine itself (the XML, the Debye fit, the run, the post-processing, z_full_runs, compare) is checked.

The full check (both ports excited in turn, each terminated in R_T) runs through runner.run_excitations, f_top F_TOP,
f_lo F_LO (5 / t_end, spec §6.5), and gives Z = V I^-1 (compare.fw_result). The reference is the analytic modal sum
of validation/segmentation.py's RectModel with the same ports (uniform current squares, voltage averaged over them),
PEC plates (Z' = j w mu0 d) and the same dielectric the full-wave sees: the Debye fit csx.write_xml writes
(csx.debye_fit over [F_LO, F_TOP], debye_eps), not a constant eps_r. compare() checks the terminated responses with
the same R_T on the other port (spec §6.4), each port excited, over [F_LO, 3 F_MAX]: the resonances within PEAK_TOL
(2 %) and |Z| within DB_TOL (1 dB) off them (the off-peak rule of compare.py).

Fringing. The full-wave has the fringing field at the plates' edges; the analytic cavity has none: the full-wave's
plane capacitance (from Z21 at F_LO) is 1.8 % higher, which moves the terminated responses' first resonance (the
ports' inductance with the plane capacitance) about 1 % down, and with the mesh's own share that takes it past 2 %.
The verdict is therefore against the analytic cavity on the effective dimensions of the published edge extension of
Hammerstad (E. O. Hammerstad, "Equations for microstrip circuit design", Proc. 5th European Microwave Conference,
1975, pp. 268-272; as given in C. A. Balanis, "Antenna Theory", 3rd ed., Wiley 2005, eqs. 14-1 and 14-2, for the
cavity model of a patch): dL = 0.412 h (e_reff + 0.3) (W / h + 0.264) / ((e_reff - 0.258) (W / h + 0.8)), e_reff =
(eps_r + 1) / 2 + (eps_r - 1) / 2 (1 + 12 h / W)^-1/2, h = d, each side W = 20 mm: dL = 0.094 mm per edge, the plates
20.19 mm, their area 1.88 % larger (the full-wave's measured 1.8 %). The ports keep their place on the plate. The raw
comparison (the plates as drawn) is recorded beside it. Neither threshold is loosened.

F_MAX sets the band's top, 3 F_MAX = 4.5 GHz: 10 % below F_TOP, where the mesh (lambda / 20 at F_TOP) and the
pulse are at their limits and the (1, 1) mode just above F_TOP (5.1 GHz) has no partner in the full-wave band.

The verdict goes to engine/src/emsolver/pdn/fullwave/fw_cases.json (record_case), which fullwave_validated() reads: the
record is written whether the case passes or not. The runs are cached by their key (FwCache): a rerun with the same
model, mesh, settings and openEMS is served from the cache. A run from scratch takes about 25 min on 4 cores (README).
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from emsolver.constants import C0, EPS0, MU0
from emsolver.pdn.fullwave import mesh as fm
from emsolver.pdn.fullwave.cache import FwCache
from emsolver.pdn.fullwave.compare import compare, fw_result
from emsolver.pdn.fullwave.csx import debye_eps, debye_fit
from emsolver.pdn.fullwave.geometry import MIN_SPACE_M, FwModel
from emsolver.pdn.fullwave.locate import locate_openems
from emsolver.pdn.fullwave.runner import FwSettings, run_excitations
from emsolver.pdn.plane.validated import fw_cases_path
from segmentation import Material, RectModel
from shapely.geometry import MultiPolygon, box

pytestmark = pytest.mark.openems

MM = 1e-3
A = B = 20 * MM
D = 0.2 * MM
T_CU = 35e-6
EPS_R, TAN_D = 4.3, 0.02
PORTS = ((5 * MM, 6 * MM), (14 * MM, 13 * MM))
PORT_W = 1.0 * MM
PORT_CELLS = 5
F_TOP = 5e9
F_LO = 3e8
F_MAX = 1.5e9
R_T = 1.0
PEAK_TOL = 0.02  # spec §8 case 6
DB_TOL = 1.0
GRID = 400  # fw_result's stored grid over [F_LO, F_TOP] (compare evaluates the runs at its own frequencies)


def record_case(name: str, entry: dict) -> None:
    """Write case `name` into the full-wave validation record (fw_cases_path(), package data), keeping the other
    cases; atomic (a temp file, then os.replace)."""
    path = Path(str(fw_cases_path()))
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc.get("cases"), dict):
            raise TypeError("no cases")
    except (OSError, ValueError, TypeError, AttributeError):
        doc = {"cases": {}}
    doc["cases"][name] = entry
    doc["about"] = ("validation cases 6 (validation/test_fullwave_rect.py) and 7 (validation/test_fullwave_vs_2d.py) "
                    "as the openems job last ran them; read by emsolver.pdn.plane.validated.fullwave_validated")
    fd, tmp = tempfile.mkstemp(prefix="fw_cases.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def verdict(cmps: list, **extra) -> dict:
    """The record of a case from its comparisons (one per excited load): every one must pass; peaks of all, the worst
    |Z| difference of all."""
    worst = max(cmps, key=lambda c: c.max_db)

    def num(x):
        return float(x) if math.isfinite(x) else None

    return {"passed": all(c.passed for c in cmps), "peaks": [[num(a), num(b), num(r)] for c in cmps
                                                             for a, b, r in c.peaks],
            "max_db": float(worst.max_db), "at_hz": float(worst.at_hz), "worst": worst.worst,
            "peak_tol": worst.peak_tol, "db_tol": worst.db_tol, "band": [float(x) for x in worst.band], **extra}


def hammerstad_dl(w: float, h: float, eps_r: float) -> float:
    """Hammerstad's (1975) edge extension of a patch of width w at height h over its ground (module docstring)."""
    e = (eps_r + 1) / 2 + (eps_r - 1) / 2 / math.sqrt(1 + 12 * h / w)
    return 0.412 * h * (e + 0.3) * (w / h + 0.264) / ((e - 0.258) * (w / h + 0.8))


def case_model() -> tuple[FwModel, fm.FwMesh]:
    """The plane pair and its two ports as a FwModel, and its mesh (module docstring)."""
    z1, z2 = T_CU, T_CU + D
    plate = MultiPolygon([box(0.0, 0.0, A, B)])
    ports = [(f"P{k + 1}", (x - PORT_W / 2, y - PORT_W / 2, z1, x + PORT_W / 2, y + PORT_W / 2, z2), 2)
             for k, (x, y) in enumerate(PORTS)]
    m = FwModel([("B.Cu", plate, 0.0, z1), ("F.Cu", plate, z2, z2 + T_CU)], [], [(z1, z2, EPS_R, TAN_D)], ports, [],
                None, [], plate, {}, MIN_SPACE_M, [(z1, z2)])
    base = fm.build_mesh(m, F_TOP)
    h = C0 / (F_TOP * math.sqrt(EPS_R)) / fm.LAMBDA_DIV

    def with_ports(lines, k):
        extra = [float(v) for _, b, _ in ports for v in np.linspace(b[k], b[k + 3], PORT_CELLS + 1)]
        merged = fm._merge(list(lines) + extra, MIN_SPACE_M)
        return fm._graded(merged, lambda lo, hi: np.full(lo.shape, h), MIN_SPACE_M)

    return m, fm.FwMesh(with_ports(base.x, 0), with_ports(base.y, 1), base.z)


def analytic(dl: float):
    """Z (F, 2, 2) of the analytic cavity, its plates dl larger on every edge (the ports where they are on the
    plate), PEC, the full-wave's Debye dielectric."""
    ports = [(x + dl, y + dl) for x, y in PORTS]
    boxes = [[x - PORT_W / 2, x + PORT_W / 2, y - PORT_W / 2, y + PORT_W / 2] for x, y in ports]
    model = RectModel(A + 2 * dl, B + 2 * dl, boxes, Material(D, EPS_R, TAN_D, full_zs=True), f_top=F_TOP)
    eps_inf, poles = debye_fit(EPS_R, TAN_D, F_LO, F_TOP)

    def z(f):
        f = np.asarray(f, dtype=float)
        w = 2 * np.pi * f
        return model.z_at(1j * w * MU0 * D, w**2 * MU0 * EPS0 * debye_eps(eps_inf, poles, f))

    return z


def test_fullwave_rect_against_the_analytic_cavity(tmp_path):
    exe = locate_openems()
    if exe is None:
        pytest.skip("openEMS not found (EMSOLVER_OPENEMS or PATH; tools/openems/build.sh)")
    m, mesh = case_model()
    s = FwSettings(r_t=R_T, f_top=F_TOP, f_lo=F_LO)
    cache = FwCache()
    key = FwCache.key(m, mesh, s.r_t, s.f_top, f_lo=s.f_lo, debye=s.debye, end_db=s.end_db, version=exe.version)
    cached = all(cache.get(key, k) is not None for k in range(2))
    t0 = time.perf_counter()
    runs = run_excitations(exe, m, mesh, s, [0, 1], cache=cache, threads=os.cpu_count() or 1,
                           progress=lambda _: None, cancel=threading.Event(), workroot=tmp_path)
    wall = time.perf_counter() - t0
    fw = fw_result(runs, key=key, mode="full", f=np.geomspace(F_LO, F_TOP, GRID), r_t=R_T, f_top=F_TOP, strap_l={},
                   cells=mesh.cells)
    dl = hammerstad_dl(A, D, EPS_R)
    raw = [compare(fw, analytic(0.0), R_T, k, F_MAX, peak_tol=PEAK_TOL, db_tol=DB_TOL) for k in range(2)]
    eff = [compare(fw, analytic(dl), R_T, k, F_MAX, peak_tol=PEAK_TOL, db_tol=DB_TOL) for k in range(2)]
    w = 2 * np.pi * F_LO
    c_of = {name: float(-1 / (w * z(np.array([F_LO]))[0, 1, 0].imag))
            for name, z in (("fullwave", fw.at), ("analytic", analytic(0.0)), ("effective", analytic(dl)))}
    entry = verdict(eff, openems=exe.version, reference=(
        "analytic cavity (validation/segmentation.py RectModel, PEC, the Debye fit), the plates on the effective "
        f"dimensions of Hammerstad's edge extension (1975; Balanis, Antenna Theory, eqs. 14-1, 14-2): "
        f"{dl * 1e3:.4f} mm per edge"), raw=verdict(raw), plane_c_pf={k: v * 1e12 for k, v in c_of.items()},
        cells=mesh.cells, runs=len(runs), f_lo=fw.f_lo, f_top=F_TOP, r_t=R_T, rung_down=fw.rung_down,
        steps=[r.steps for r in runs], dt=runs[0].dt, wall_s=wall, from_cache=cached)
    record_case("6", entry)
    print(json.dumps(entry, indent=1))
    assert fw.rung_down and fw.f_lo <= F_LO * 1.001
    assert entry["passed"], entry
