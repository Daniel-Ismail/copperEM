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
pulse are at their limits and the (1, 1) mode just above F_TOP (5.1 GHz) has no partner in the full-wave band. F_TOP
is below 4.5 GHz x (1 + compare.MATCH), so rule 3 of the comparison judges |Z| up to F_TOP / 1.15 = 4.35 GHz, and
from F_LO x 1.15 = 345 MHz (the record's "judged").

Mesh presets (spec §6.7, presets.py): the case runs on each preset, the same thresholds. Fine is the case as
recorded before presets (its model, mesh and runs to the bound F_LO needs: stop_db None, so its cache keys are
unchanged), its entry the record's "cases"; Standard and Fast run the case's model with apply_preset (the plates as
sheets, the preset's min_space, the port cells kept as lines) and with the ring-down stop (runner.FwSettings'
default: each run cut where its ports are post.RINGDOWN_STOP_DB down, f_lo by post.f_lo_rule, at least F_LO), their
entries under "presets": {name: {"cases": ...}}. EMSOLVER_FW_PRESETS (a comma list, default every preset) picks the
presets a run covers (presets_to_run).

The record: engine/src/emsolver/pdn/fullwave/fw_cases.json, which fullwave_validated(preset) reads. Two modes:
- reproduce and check (the default; the openems CI job): the case runs (or takes its runs from the cache, FwCache:
  a rerun with the same model, mesh, settings and openEMS is served from it) and its entry must match the committed
  record's within the drift tolerances (check_reproduced); nothing is written.
- record (EMSOLVER_RECORD_FW_CASES=1, locally, in a source checkout): the runs are made afresh (the cache is not
  read, so wall_s is the real run time and from_cache false; the runs are still put in the cache), and the entry is
  written into the record (record_case), whether the case passes or not.
- record from the cache (EMSOLVER_RECORD_FW_CASES=1 and EMSOLVER_RECORD_FROM_CACHE=1): for a case whose full-wave runs
  are unchanged and only the 2D side moved (R20.15, case 7). Every run must be a cache hit (a miss fails the test before
  any simulation starts); the entry is written with the wall_s and from_cache of its last fresh run.
Drift tolerances (openEMS steps in single precision, and CI builds its own openEMS with tools/openems/build.sh: another
compiler or CPU may change the last bits of a run): resonance frequencies DRIFT_F_REL (0.1 %) relative, their
differences DRIFT_REL_DIFF (0.1 % points), |Z| differences DRIFT_DB (0.05 dB), plane capacitances DRIFT_C_REL (0.1 %),
the sign-off's full-wave share DRIFT_SHARE; every other number (mesh cells, steps, dt, f_lo, band, R_t, thresholds) to
1e-6 relative or exactly, and every flag and text (passed, ports, causes, the reference) exactly. Not checked: wall_s,
from_cache, and where the worst |Z| difference lies (at_hz, worst), which can jump between two near-equal maxima.
These are well inside the thresholds' margins (2-3 %, 1-2 dB) and well below what a change to the model, mesh or
post-processing moves (the mesh refinement of Task 19's fix moved the L's resonance by 2 % points).
Recorded afresh, case 6 takes about 24 min on 4 cores and case 7 about 45 min per board (README).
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
from emsolver.pdn.cavity import CavityPlane, z_cavity
from emsolver.pdn.fullwave import mesh as fm
from emsolver.pdn.fullwave.cache import FwCache
from emsolver.pdn.fullwave.compare import compare, fw_result, hammerstad_dl
from emsolver.pdn.fullwave.csx import debye_eps, debye_fit
from emsolver.pdn.fullwave.geometry import MIN_SPACE_M, FwModel, apply_preset
from emsolver.pdn.fullwave.locate import locate_openems
from emsolver.pdn.fullwave.presets import PRESET_NAMES, get_preset
from emsolver.pdn.fullwave.runner import FwSettings, run_excitations
from emsolver.pdn.plane.validated import fw_cases_path
from segmentation import Material, RectModel
from shapely.geometry import MultiPolygon, box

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


RECORD_ENV = "EMSOLVER_RECORD_FW_CASES"  # "1": record the cases (module docstring), else reproduce and check
FROM_CACHE_ENV = "EMSOLVER_RECORD_FROM_CACHE"  # "1" with the record flag: record from cached runs only (no simulation)
PRESETS_ENV = "EMSOLVER_FW_PRESETS"  # the mesh presets to run, a comma list (module docstring); default: all
DRIFT_F_REL = 1e-3
DRIFT_REL_DIFF = 1e-3
DRIFT_DB = 0.05
DRIFT_C_REL = 1e-3
DRIFT_SHARE = 0.02
DRIFT_OTHER_REL = 1e-6
_NOT_CHECKED = frozenset({"wall_s", "from_cache", "at_hz", "worst"})


def recording() -> bool:
    """Whether this run records the cases (EMSOLVER_RECORD_FW_CASES=1) rather than reproducing and checking them."""
    return os.environ.get(RECORD_ENV) == "1"


def from_cache_only() -> bool:
    """Whether a recording (recording()) takes its runs from the cache only (EMSOLVER_RECORD_FROM_CACHE=1), for a
    case whose full-wave runs are unchanged and only the 2D side moved (R20.15): a run that is not cached stops the
    test (require_cached) instead of simulating, and the recorded wall_s and from_cache are those of the entry's last
    fresh run (record_case keeps them)."""
    return recording() and os.environ.get(FROM_CACHE_ENV) == "1"


def require_cached(cached: bool) -> None:
    """Fail before any simulation when recording from the cache and a run of the case is not cached."""
    if from_cache_only() and not cached:
        pytest.fail(f"{FROM_CACHE_ENV}=1: a run of this case is not in the cache; no simulation is started")


def presets_to_run() -> tuple[str, ...]:
    """The mesh presets this run covers: EMSOLVER_FW_PRESETS (a comma list of presets.PRESET_NAMES), else all."""
    raw = os.environ.get(PRESETS_ENV, "").strip()
    if not raw:
        return PRESET_NAMES
    names = tuple(n.strip() for n in raw.split(",") if n.strip())
    for n in names:
        get_preset(n)  # an unknown name is an error, not a silent skip
    return names


def preset_params() -> list:
    """pytest parameters, one per preset, those not in presets_to_run() skipped."""
    run = presets_to_run()
    return [pytest.param(n, marks=() if n in run else pytest.mark.skip(reason=f"{PRESETS_ENV} leaves out {n}"))
            for n in PRESET_NAMES]


def preset_settings(preset: str, **kw) -> FwSettings:
    """The check's settings on a preset: Fine runs to its bound (no ring-down stop: the record and the cache keys of
    the runs before presets), Standard and Fast with the ring-down stop (runner.FwSettings' default)."""
    return FwSettings(**kw, stop_db=None) if preset == "fine" else FwSettings(**kw)


class FreshCache(FwCache):
    """The run cache for recording: never read (every run is made, so its wall time is real), still written."""

    def get(self, key, k):
        return None


def run_cache() -> FwCache:
    """FreshCache when recording afresh, else the default run cache (also when recording from it: from_cache_only)."""
    return FreshCache() if recording() and not from_cache_only() else FwCache()


def _drift(path: str, got, want, tol: tuple[str, float]) -> list[str]:
    """The differences between a fresh entry and the committed one, beyond the drift tolerances (module docstring)."""
    kind, t = tol
    if isinstance(want, dict) and isinstance(got, dict):
        out = [f"{path}: keys {sorted(set(got) ^ set(want))} differ"] if set(got) != set(want) else []
        for k in sorted(set(got) & set(want) - _NOT_CHECKED):
            sub = {"peaks": ("peaks", 0.0), "max_db": ("abs", DRIFT_DB), "plane_c_pf": ("rel", DRIFT_C_REL),
                   "signoff_fullwave_share": ("abs", DRIFT_SHARE)}.get(k, tol)
            out += _drift(f"{path}.{k}", got[k], want[k], sub)
        return out
    if isinstance(want, list) and isinstance(got, list):
        if len(got) != len(want):
            return [f"{path}: {len(got)} entries, the record {len(want)}"]
        if kind == "peaks" and all(isinstance(x, list) and len(x) == 3 for x in want):  # [f_2d, f_fw, rel] each
            return [m for g, w in zip(got, want) for m in (*_drift(path, g[0], w[0], ("rel", DRIFT_F_REL)),
                                                           *_drift(path, g[1], w[1], ("rel", DRIFT_F_REL)),
                                                           *_drift(path, g[2], w[2], ("abs", DRIFT_REL_DIFF)))]
        return [m for k, (g, w) in enumerate(zip(got, want)) for m in _drift(f"{path}[{k}]", g, w, tol)]
    if isinstance(want, bool) or isinstance(got, bool) or not isinstance(want, (int, float)) \
            or not isinstance(got, (int, float)):
        return [] if got == want else [f"{path}: {got!r}, the record {want!r}"]
    if kind == "abs":
        ok = abs(got - want) <= t
    else:
        ok = math.isclose(got, want, rel_tol=t if kind == "rel" else DRIFT_OTHER_REL, abs_tol=0.0)
    return [] if ok else [f"{path}: {got!r}, the record {want!r} ({kind} tolerance {t if kind != 'peaks' else ''})"]


def _cases_of(doc: dict, preset: str) -> dict | None:
    """The record's cases of a preset: Fine's are "cases", the others' "presets": {name: {"cases": ...}}."""
    if preset == "fine":
        return doc.get("cases")
    return ((doc.get("presets") or {}).get(preset) or {}).get("cases")


def check_reproduced(name: str, entry: dict, preset: str = "fine") -> None:
    """Assert that this run's entry of case `name` on `preset` matches the committed record's within the drift
    tolerances (module docstring): the record is reproduced by the code and the openEMS it runs."""
    try:
        doc = json.loads(Path(str(fw_cases_path())).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise AssertionError(f"no readable full-wave record ({e}): record the cases locally with {RECORD_ENV}=1")
    want = (_cases_of(doc, preset) or {}).get(name)
    assert want is not None, (f"case {name} ({preset} mesh preset) is not in the record: record it locally with "
                              f"{RECORD_ENV}=1")
    got = json.loads(json.dumps(entry))
    diffs = _drift(name, got, want, ("other", DRIFT_OTHER_REL))
    assert not diffs, (f"case {name} ({preset} mesh preset) does not reproduce the committed record (re-record "
                       f"locally with {RECORD_ENV}=1 if the change is meant):\n" + "\n".join(diffs))


def settle(name: str, entry: dict, cached: bool, preset: str = "fine") -> None:
    """Record the case (recording(): a fresh run only) or check that it reproduces the committed record."""
    if recording():
        if not from_cache_only():
            assert not cached and entry["from_cache"] is False
        record_case(name, entry, preset)
    check_reproduced(name, entry, preset)


_FW_SIDE_EXACT = ("steps", "cells", "ports", "rung_down")
_FW_SIDE_FLOAT = ("dt", "f_lo")
_FW_SIDE_REL = 1e-9


def fullwave_side_mismatches(entry: dict, old: dict | None) -> list[str]:
    """What differs between a case entry made from cached runs and the existing entry's full-wave side (steps, cells,
    dt, f_lo, rung_down, ports, the full-wave peak frequencies within 1e-9 relative); a from-cache record may update
    only the 2D side and the verdict of a matching full-wave record, so any difference, or no old entry, is a
    problem (the strings returned)."""
    if not isinstance(old, dict):
        return ["there is no existing entry for this case: a record from cached runs only updates one"]
    out = [f"{k}: cached runs {entry.get(k)!r}, the record {old.get(k)!r}" for k in _FW_SIDE_EXACT
           if entry.get(k) != old.get(k)]

    def close(a, b):
        return a is not None and b is not None and math.isclose(a, b, rel_tol=_FW_SIDE_REL, abs_tol=0.0)

    out += [f"{k}: cached runs {entry.get(k)!r}, the record {old.get(k)!r}" for k in _FW_SIDE_FLOAT
            if not close(entry.get(k), old.get(k))]
    got = [p[1] for p in entry.get("peaks", [])]
    want = [p[1] for p in old.get("peaks", [])]
    if len(got) != len(want) or not all(close(a, b) for a, b in zip(got, want)):
        out.append(f"full-wave peak frequencies: cached runs {got!r}, the record {want!r}")
    return out


def record_case(name: str, entry: dict, preset: str = "fine") -> None:
    """Write case `name` of `preset` into the full-wave validation record (fw_cases_path(), package data), keeping
    the other cases and presets; atomic (a temp file, then os.replace). Only when recording
    (EMSOLVER_RECORD_FW_CASES=1), from a source checkout: fw_cases_path() is the package's own file, so in an
    installed (non-editable) package this would write into site-packages; the openems CI job never records, it
    reproduces and checks (check_reproduced)."""
    path = Path(str(fw_cases_path()))
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc.get("cases"), dict):
            raise TypeError("no cases")
    except (OSError, ValueError, TypeError, AttributeError):
        doc = {"cases": {}}
    cases = doc["cases"] if preset == "fine" else doc.setdefault("presets", {}).setdefault(preset, {}).setdefault(
        "cases", {})
    if from_cache_only():  # the runs must be the recorded ones (their full-wave side matches): keep their time
        bad = fullwave_side_mismatches(entry, cases.get(name))
        if bad:
            pytest.fail(f"case {name} ({preset} mesh preset): {FROM_CACHE_ENV}=1 cannot write this entry, the cached "
                        "runs are not the ones the record holds (record afresh with "
                        f"{RECORD_ENV}=1 without {FROM_CACHE_ENV}):\n" + "\n".join(bad))
        entry = {**entry, **{k: cases[name][k] for k in ("wall_s", "from_cache") if k in cases[name]}}
    cases[name] = entry
    doc["about"] = ("validation cases 6 (validation/test_fullwave_rect.py) and 7 (validation/test_fullwave_vs_2d.py) "
                    f"as last recorded ({RECORD_ENV}=1; an entry's wall_s and from_cache are those of its original timed run, "
                    f"also where the 2D side was later re-recorded from the cached runs, {FROM_CACHE_ENV}=1): the "
                    "fine mesh preset's under \"cases\", the "
                    "others' under \"presets\" (spec §6.7); the openems CI job reproduces and checks them; read by "
                    "emsolver.pdn.plane.validated.fullwave_validated(preset)")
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
    |Z| difference of all; band the nominal [f_lo, 3 f_max], judged where |Z| was judged (rule 3)."""
    worst = max(cmps, key=lambda c: c.max_db)

    def num(x):
        return float(x) if math.isfinite(x) else None

    return {"passed": all(c.passed for c in cmps), "peaks": [[num(a), num(b), num(r)] for c in cmps
                                                             for a, b, r in c.peaks],
            "max_db": float(worst.max_db), "at_hz": float(worst.at_hz), "worst": worst.worst,
            "peak_tol": worst.peak_tol, "db_tol": worst.db_tol, "band": [float(x) for x in worst.band],
            "judged": [max(float(c.judged[0]) for c in cmps), min(float(c.judged[1]) for c in cmps)], **extra}


def case_model(preset: str = "fine") -> tuple[FwModel, fm.FwMesh]:
    """The plane pair and its two ports as a FwModel on the mesh preset (apply_preset; module docstring), and its
    mesh: build_mesh and PORT_CELLS cells across each port (on Standard and Fast those lines kept exactly)."""
    z1, z2 = T_CU, T_CU + D
    plate = MultiPolygon([box(0.0, 0.0, A, B)])
    ports = [(f"P{k + 1}", (x - PORT_W / 2, y - PORT_W / 2, z1, x + PORT_W / 2, y + PORT_W / 2, z2), 2)
             for k, (x, y) in enumerate(PORTS)]
    m = FwModel([("B.Cu", plate, 0.0, z1), ("F.Cu", plate, z2, z2 + T_CU)], [], [(z1, z2, EPS_R, TAN_D)], ports, [],
                None, [], plate, {}, MIN_SPACE_M, [(z1, z2)])
    m = apply_preset(m, preset)
    base = fm.build_mesh(m, F_TOP)
    h = C0 / (F_TOP * math.sqrt(EPS_R)) / fm.LAMBDA_DIV
    pin = get_preset(preset).pin_ports

    def with_ports(lines, k):
        extra = [float(v) for _, b, _ in m.ports for v in np.linspace(b[k], b[k + 3], PORT_CELLS + 1)]
        merged = fm._merge(list(lines) + extra, m.min_space, extra if pin else ())
        return fm._graded(merged, lambda lo, hi: np.full(lo.shape, h), m.min_space)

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


@pytest.mark.openems
@pytest.mark.parametrize("preset", preset_params())
def test_fullwave_rect_against_the_analytic_cavity(preset, tmp_path):
    exe = locate_openems()
    if exe is None:
        pytest.skip("openEMS not found (EMSOLVER_OPENEMS or PATH; tools/openems/build.sh)")
    m, mesh = case_model(preset)
    s = preset_settings(preset, r_t=R_T, f_top=F_TOP, f_lo=F_LO)
    cache = run_cache()
    key = FwCache.key(m, mesh, s.r_t, s.f_top, f_lo=s.f_lo, debye=s.debye, end_db=s.end_db, version=exe.version,
                      stop_db=s.stop_db)
    cached = all(cache.get(key, k) is not None for k in range(2))
    t0 = time.perf_counter()
    runs = run_excitations(exe, m, mesh, s, [0, 1], cache=cache, threads=os.cpu_count() or 1,
                           progress=lambda _: None, cancel=threading.Event(), workroot=tmp_path,
                           time_limit_s=None)  # the record is of the mesh, not of the time limit
    wall = time.perf_counter() - t0
    fw = fw_result(runs, key=key, mode="full", f=np.geomspace(F_LO, F_TOP, GRID), r_t=R_T, f_top=F_TOP, strap_l={},
                   cells=mesh.cells, preset=preset)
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
        steps=[r.steps for r in runs], dt=runs[0].dt, wall_s=wall, from_cache=cached,
        **({} if preset == "fine" else {"ended": [r.ended for r in runs]}))
    print(json.dumps(entry, indent=1))
    settle("6", entry, cached, preset)
    if preset == "fine":
        assert fw.rung_down and fw.f_lo <= F_LO * 1.001
    else:  # stopped on the ring-down, trusted from the ring-down rule's f_lo (at least F_LO, the fit's band)
        assert fw.rung_down and all(r.ended == "ringdown" for r in runs), [r.ended for r in runs]
    assert entry["passed"], entry


def test_case6_reference_against_cavity_py():
    """Case 6's reference is segmentation.py's RectModel (the two-port, the (0, 0) term, any eps(f)), not
    cavity.z_cavity (one port's self-Z, constant eps_r, no (0, 0) term): the two agree. At constant eps_r, with
    RectModel's (0, 0) term taken out, each port's self-Z on a 400-point grid over [F_LO, 3 F_MAX] (4.5 GHz): within
    0.05 % up to 3 GHz and 0.6 % up to 4.5 GHz (measured 0.04 % and 0.39 %: the two truncate the modal sum
    differently near the (1, 0) mode at 3.64 GHz and above)."""
    f = np.geomspace(F_LO, 3 * F_MAX, 400)
    mat = Material(D, EPS_R, TAN_D, full_zs=True)
    for x, y in PORTS:
        z_cav = z_cavity(CavityPlane(A, B, D, EPS_R, TAN_D, (x, y), PORT_W), f, full_zs=True)
        model = RectModel(A, B, [[x - PORT_W / 2, x + PORT_W / 2, y - PORT_W / 2, y + PORT_W / 2]], mat, f_top=F_TOP)
        z_rect = model.z(f)[:, 0, 0] - mat.mode00(f, A * B)
        rel = np.abs(z_cav - z_rect) / np.abs(z_rect)
        assert rel[f <= 3e9].max() <= 5e-4, (x, y, rel[f <= 3e9].max())
        assert rel.max() <= 6e-3, (x, y, rel.max())
