import math
import re
from dataclasses import replace

import numpy as np
import pytest

from emsolver.findings import dc_findings, eng, pdn_findings, via_current_limit
from emsolver.pdn.elements import Decap, Vrm, z_decap, z_vrm
from emsolver.pdn.cavity import CavityPlane, plane_capacitance, z_cavity
from emsolver.pdn.run import PdnResult, _first_violation, _refine_peaks, _sweep, _z_total, legacy_z_of
from emsolver.project import RailSpec

SEV = ["fail", "warn", "info"]


def test_eng_formatting():
    assert eng(0.03554778, "V") == "35.5 mV"
    assert eng(0.0255, "V") == "25.5 mV"
    assert eng(0.0085, "Ω") == "8.50 mΩ"
    assert eng(990043.5, "Hz") == "990 kHz"
    assert eng(1.79, "A") == "1.79 A"
    assert eng(999.6e3, "Hz") == "1.00 MHz"
    assert eng(2.2e-5, "F") == "22.0 µF"
    assert eng(0.0, "A") == "0 A"


def test_demo_dc_fails_drop_at_u1(demo_board, demo_spec, demo_dc):
    f = dc_findings(demo_board, demo_spec, demo_dc)
    drop = [x for x in f if x.rule == "DC-DROP"]
    assert len(drop) == 1 and drop[0].severity == "fail" and drop[0].net == "+0V85_CORE"
    assert drop[0].value.endswith("mV") and drop[0].limit == "25.5 mV"
    u1 = [p for p in demo_board.pads if p.ref == "U1"]
    xs = [p.center[0] * 1e3 for p in u1]
    ys = [p.center[1] * 1e3 for p in u1]
    assert min(xs) <= drop[0].at_mm[0] <= max(xs) and min(ys) <= drop[0].at_mm[1] <= max(ys)
    assert drop[0].why and drop[0].fix and drop[0].layer in ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")
    assert "U1" in drop[0].why and "35.5 mV" in drop[0].why
    assert drop[0].layer in drop[0].fix and "via " in drop[0].fix and "mm" in drop[0].fix


def test_demo_via_current_findings(demo_board, demo_spec, demo_dc):
    vias = [x for x in dc_findings(demo_board, demo_spec, demo_dc) if x.rule == "VIA-CURRENT"]
    assert vias and all(x.severity == "warn" and x.at_mm for x in vias)
    assert {x.limit for x in vias} == {"1.80 A"}  # all demo vias are 0.3 mm: 1.795 A
    assert len({x.title for x in vias}) == len(vias)  # one per via
    over = {v.name for v in demo_dc.solution.vias if v.connected and abs(v.current) > via_current_limit(0.3e-3)}
    assert len(vias) == len(over)


def test_via_current_limit_ipc2221():
    assert via_current_limit(0.3e-3) == pytest.approx(1.79, abs=0.02)


def _runs(f, over):
    """(first, last) frequency of every run of consecutive True values in over."""
    idx = np.flatnonzero(over)
    if not idx.size:
        return []
    return [(float(f[g[0]]), float(f[g[-1]])) for g in np.split(idx, np.flatnonzero(np.diff(idx) != 1) + 1)]


def _solved_intervals(r):
    """(lo, hi, f_worst, z_worst) of every run over the target on the result's grid up to f_max, with
    f_max itself (M2) as the last point."""
    band = r.f <= r.f_max
    f, z = np.append(r.f[band], r.f_max), np.append(r.z[band], r.markers["M2"][1])
    out = []
    for lo, hi in _runs(f, z > r.z_target):
        m = (f >= lo) & (f <= hi)
        i = int(np.argmax(z[m]))
        out.append((lo, hi, float(f[m][i]), float(z[m][i])))
    return out


def test_demo_pdn_one_target_finding_per_interval(demo_spec, demo_pdn):
    f = pdn_findings(demo_spec, demo_pdn)
    t = [x for x in f if x.rule == "PDN-TARGET"]
    ivs = _solved_intervals(demo_pdn)
    # 0.841-1.12 MHz, 4.10-17.3 MHz, 20.5-100 MHz; the last one peaks at f_max itself, which PDN-FMAX reports
    assert len(ivs) == 3 and ivs[-1][2] == demo_pdn.f_max
    assert len(t) == 2 and [x.f_hz for x in t] == [iv[2] for iv in ivs[:2]]
    low, mid = t
    assert low.f_hz == pytest.approx(990e3, rel=0.02) and low.value == "13.9 mΩ"
    assert low.title == "|Z| exceeds target from 841 kHz to 1.12 MHz"
    assert mid.f_hz == pytest.approx(12.1e6, rel=0.02) and ivs[1][3] == pytest.approx(0.0886, rel=0.02)
    assert mid.value == eng(ivs[1][3], "Ω") and mid.limit == "8.50 mΩ" and mid.severity == "fail"
    assert ivs[1][0] == pytest.approx(4.10e6, rel=0.01) and ivs[1][1] == pytest.approx(17.3e6, rel=0.01)
    assert mid.title == "|Z| exceeds target from 4.10 to 17.3 MHz"
    assert "4.10 to 17.3 MHz" in mid.why and mid.value in mid.why and "12.1 MHz" in mid.why
    # PDN-FMAX keeps reporting f_max, once, and names where its interval starts
    fm = [x for x in f if x.rule == "PDN-FMAX"]
    assert len(fm) == 1 and fm[0].f_hz == demo_pdn.f_max and "from 20.5 MHz" in fm[0].why
    assert all(x.f_hz < demo_pdn.f_max for x in t)
    # frequency order within PDN-TARGET, ids after the fail -> warn -> info sort
    assert [(x.id, x.rule) for x in f if x.id.startswith("PDN")] == [
        ("PDN-001", "PDN-TARGET"), ("PDN-002", "PDN-TARGET"), ("PDN-003", "PDN-FMAX")]
    assert demo_pdn.markers["M1"] == (low.f_hz, pytest.approx(0.0139, rel=0.01))  # unchanged: the first band


def test_demo_pdn_target_below_1mhz_points_at_bulk_and_vrm(demo_spec, demo_pdn):
    t = [x for x in pdn_findings(demo_spec, demo_pdn) if x.rule == "PDN-TARGET" and x.f_hz < 1e6]
    assert len(t) == 1 and "bulk" in t[0].fix.lower() and t[0].limit == "8.50 mΩ"
    assert t[0].value == "13.9 mΩ"
    assert "bandwidth" in t[0].fix.lower() and "resistance" not in t[0].fix.lower()


def test_demo_pdn_mid_interval_gets_no_count(demo_spec, demo_pdn):
    t = _target_at(demo_spec, demo_pdn, 12.1e6)
    group = "C30 group 100nF 0201"  # series resonance 21.5 MHz, nearest to 12.1 MHz
    clears, removes, _, _ = _counts(demo_pdn, group, t.f_hz)
    assert clears == [] and removes == []  # every count moves the anti-resonance below 4.10 MHz
    assert not re.search(r"Add \d+ more", t.fix), t.fix
    assert f"Adding more of {group}" in t.fix and "does not remove this interval without creating new" in t.fix
    assert "another value" in t.fix and "ESR" in t.fix  # 12.1 MHz is an anti-resonance
    assert "This check rests on unconfirmed esr, esl, derate values for C30 group 100nF 0201" in t.fix
    assert "lowest worst point" not in t.fix and "does not clear the band" not in t.fix


def test_demo_pdn_fmax_names_mounting_and_spreading(demo_spec, demo_pdn):
    t = [x for x in pdn_findings(demo_spec, demo_pdn) if x.rule == "PDN-FMAX"]
    assert len(t) == 1
    fix, f = t[0].fix, demo_pdn.f_max
    w = 2 * math.pi * f
    zc = complex(z_cavity(demo_pdn.plane, np.array([f]))[0])
    zl = complex(_z_total(np.array([f]), demo_pdn.decaps, demo_pdn.vrm, demo_pdn.plane)[0]) - zc
    # both parts, with numbers: the lumped (mounting) term is the larger one on the demo
    assert eng(abs(zl), "Ω") == "59.9 mΩ" and "59.9 mΩ" in fix and eng(zl.imag / w, "H") in fix
    assert "41.8 mΩ" in fix and "66.5 pH" in fix and "13.5 pH" in fix
    for lever in ("closer", "via-in-pad", "shorter, wider", "lower-ESL", "thinner dielectric", "mounting surface",
                  "via pairs", "both must come down"):
        assert lever in fix, lever
    assert "C30 group 100nF 0201" in fix  # the group that carries most of the current there
    assert "more of" not in fix and not re.search(r"\d+ more", fix) and "no capacitor count" not in fix
    assert "41.8 mΩ" in t[0].why and "spreading" in t[0].why
    assert "rests on" not in fix  # no count is given
    assert "4 × 550 pH ESL including mounting (unconfirmed)" in fix  # the demo's C30 ESL is a default


def test_demo_pdn_other_findings(demo_spec, demo_pdn):
    f = pdn_findings(demo_spec, demo_pdn)
    rules = [x.rule for x in f]
    assert rules.count("PDN-FMAX") == 1 and "PDN-CAVITY" not in rules  # first mode 786 MHz > f_max
    m = [x for x in f if x.rule == "MODEL-UNCONFIRMED"]
    assert len(m) == 2 and all(x.severity == "warn" for x in m)
    assert any("C10" in x.title and "esl" in x.why for x in m)
    assert any("C30" in x.title and "derate" in x.why for x in m)


def _synthetic(m1, decaps, markers_extra=None):
    """PdnResult with a stub curve: under the 10 mΩ target everywhere except at m1 = (f, |Z|), if given."""
    zt = 0.01
    f = np.logspace(5, 9, 321)
    z = np.full(f.size, zt / 2)
    if m1:
        f = np.union1d(f, [m1[0]])
        z = np.where(f == m1[0], m1[1], zt / 2)
    markers = {"M1": m1, "M2": None, "M3": None, **(markers_extra or {})}
    return PdnResult(f, z, z, z, zt, 1e8, markers, [], [], decaps=decaps, vrm=Vrm(1e-3, 1e-9, "user"))


def _run(decaps, vrm, plane, z_target, f_max):
    """PdnResult as run_pdn builds it (grid, peak refinement, markers), without a board."""
    f = np.logspace(5, 9, 321)
    z_of = legacy_z_of(decaps, vrm, plane)
    f, zc, _ = _refine_peaks(f, *_sweep(f, z_of), z_of)
    z = np.abs(zc)
    m1 = _first_violation(f, z, z_target, f_max)
    m2 = (f_max, float(abs(_z_total(np.array([f_max]), decaps, vrm, plane)[0])))
    return PdnResult(f, z, z, z, z_target, f_max, {"M1": m1, "M2": m2, "M3": None}, [], [], zc, plane, "GND",
                     list(decaps), vrm)


def _decap(name, n, srf_hz):
    esl = 1e-9
    c = 1 / ((2 * math.pi * srf_hz) ** 2 * esl)
    return Decap(name, n, c, 0.01, esl, 1.0, "user", True, ("C1",))


def _part(name, n, c, esl, esr, derate=1.0):
    return Decap(name, n, c, esr, esl, derate, "user", True, ("C1",))


DEMO_PLANE = CavityPlane(a=0.093, b=0.034, d=7.5e-05, eps_r=4.2, tan_d=0.02, port=(0.069, 0.011), port_w=0.002,
                         area=0.00301, t_cu=1.7e-05)
DEMO_VRM = Vrm(0.0005, 8e-10, "user")


def _grown(decaps, name, k):
    return [replace(d, n=d.n + k) if d.name == name else d for d in decaps]


def _dense(r, decaps):
    """|Z| on the result's grid plus a dense one (5000 points per decade) and f_max."""
    f = np.unique(np.concatenate([r.f, np.logspace(5, 9, 20001), [r.f_max]]))
    return f, np.abs(_z_total(f, decaps, r.vrm, r.plane))


def _band_worst(r, decaps):
    f, z = _dense(r, decaps)
    band = f <= r.f_max
    i = int(np.argmax(z[band]))
    return float(f[band][i]), float(z[band][i])


def _target(spec, r):
    return [x for x in pdn_findings(spec, r) if x.rule == "PDN-TARGET"][0]


def _target_at(spec, r, f):
    """The PDN-TARGET finding whose worst point is f (within 2 %)."""
    t = [x for x in pdn_findings(spec, r) if x.rule == "PDN-TARGET"]
    near = [x for x in t if x.f_hz == pytest.approx(f, rel=0.02)]
    assert len(near) == 1, [(x.f_hz, x.title) for x in t]
    return near[0]


def _sweep_k(r, name, ks, f):
    """|Z| on f with k more parts of group `name`, one row per k: the lumped admittances plus k parts,
    in series with the spreading term."""
    y = 1 / z_vrm(r.vrm, f) + sum(1 / z_decap(d, f) for d in r.decaps)
    zc = 0
    if r.plane is not None:
        y = y + 2j * np.pi * f * plane_capacitance(r.plane)
        zc = z_cavity(r.plane, f)
    one = replace(next(d for d in r.decaps if d.name == name), n=1)
    return np.abs(1 / (y + np.asarray(ks, dtype=float)[:, None] / z_decap(one, f)) + zc)


def _counts(r, name, f_worst, cap=100):
    """On a dense grid (1000 points per decade, plus the result's grid and f_max): the counts k in
    1..cap that meet the target over the whole band, and those whose violations are a subset of today's
    and leave none in today's interval around f_worst."""
    f = np.unique(np.concatenate([r.f, np.logspace(5, 9, 4001), [r.f_max]]))
    f = f[f <= r.f_max]
    over = _sweep_k(r, name, range(cap + 1), f) > r.z_target
    lo, hi = next((a, b) for a, b in _runs(f, over[0]) if a <= f_worst <= b)
    inside = (f >= lo) & (f <= hi)
    clears = [k for k in range(1, cap + 1) if not over[k].any()]
    removes = [k for k in range(1, cap + 1) if not (over[k] & (~over[0] | inside)).any()]
    return clears, removes, f, over


SPEC = RailSpec("N", 1.0, "U1", [("U2", 1.0)])
# no plane: M1 = 4.62 MHz between the bulk and MID resonances; MID (7.96 MHz) is nearest
MID_CASE = ([_part("BULK 100uF", 4, 100e-6, 1.0e-9, 5e-3), _part("MID 1uF", 3, 1e-6, 0.4e-9, 8e-3)],
            Vrm(1e-3, 20e-9, "user"), 0.01, 3e7)


def test_mid_band_count_clears_the_whole_band_without_plane():
    decaps, vrm, zt, f_max = MID_CASE
    r = _run(decaps, vrm, None, zt, f_max)
    assert 1e6 < r.markers["M1"][0] < 50e6
    t = _target(SPEC, r)
    m = re.search(r"Add (\d+) more of MID 1uF", t.fix)
    assert m, t.fix
    k = int(m.group(1))
    f, z = _dense(r, _grown(decaps, "MID 1uF", k))
    assert _first_violation(f, z, zt, f_max) is None
    f, z = _dense(r, _grown(decaps, "MID 1uF", k - 1))
    assert _first_violation(f, z, zt, f_max) is not None
    assert "over the whole band up to 30.0 MHz" in t.fix
    fw, zw = _band_worst(r, _grown(decaps, "MID 1uF", k))
    m = re.search(r"worst ([\d.]+) mΩ at ([\d.]+) MHz", t.fix)
    assert m, t.fix
    assert eng(zw, "Ω") == f"{m.group(1)} mΩ" and float(m.group(2)) * 1e6 == pytest.approx(fw, rel=0.01)
    assert "rests on" not in t.fix  # confirmed models


def test_mid_band_fix_names_unconfirmed_values():
    decaps, vrm, zt, f_max = MID_CASE
    decaps = [decaps[0], replace(decaps[1], confirmed=False, unconfirmed_fields=("esl",))]
    t = _target(SPEC, _run(decaps, vrm, None, zt, f_max))
    assert "more of MID 1uF" in t.fix and "This count rests on unconfirmed esl values for MID 1uF" in t.fix


def _anti_resonance_case(small_esl=0.30e-9, plane=DEMO_PLANE, confirmed=True, f_max=1e8):
    """Reviewer's case: demo plane and VRM, 2 x 22 uF + 4 x 100 nF; |Z| is over the target around the
    13.1 MHz anti-resonance."""
    bulk = Decap("BULK 22uF", 2, 22e-6, 0.003, 0.9e-9, 0.45, "user", True, ("C10",))
    small = Decap("SMALL 100nF", 4, 100e-9, 0.02, small_esl, 1.0, "user", confirmed, ("C30",),
                  () if confirmed else ("esl",))
    decaps = [bulk, small]
    return _run(decaps, DEMO_VRM, plane, 0.0085, f_max), decaps


def test_anti_resonance_count_checked_over_the_whole_band():
    r, decaps = _anti_resonance_case()
    t = _target_at(SPEC, r, 13.1e6)
    assert float(t.value.split()[0]) * 1e-3 == pytest.approx(0.103, rel=0.01)
    clears, removes, _, _ = _counts(r, "SMALL 100nF", t.f_hz)
    assert clears == [] and removes == []
    assert not re.search(r"Add \d+ more", t.fix), t.fix  # 8 more met 13.1 MHz but moved the peak to 8.28 MHz
    assert "Adding more of SMALL 100nF" in t.fix and "does not remove this interval without creating new" in t.fix
    assert "lowest worst point" not in t.fix and "(now " not in t.fix
    # levers that remain: another value, damping, and spreading (|Z_cavity| there is 64 % of the target)
    zc = float(abs(z_cavity(r.plane, np.array([t.f_hz]))[0]))
    assert "another value" in t.fix and "ESR" in t.fix
    assert eng(zc, "Ω") in t.fix and f"{zc / r.z_target * 100:.0f} % of the target" in t.fix
    assert "via pairs" in t.fix and "no capacitor count" not in t.fix and "rests on" not in t.fix


def test_check_without_count_names_unconfirmed_values_as_a_check():
    r, _ = _anti_resonance_case(confirmed=False)
    t = _target_at(SPEC, r, 13.1e6)
    assert "This check rests on unconfirmed esl values for SMALL 100nF" in t.fix and "This count" not in t.fix


MID_PLANE_CASE = (MID_CASE[0], MID_CASE[1], DEMO_PLANE, MID_CASE[2], 1e8)  # MID_CASE on the demo plane up to 100 MHz


def test_count_removes_the_interval_without_new_violations():
    decaps, vrm, plane, zt, f_max = MID_PLANE_CASE
    r = _run(decaps, vrm, plane, zt, f_max)
    lo_iv = _solved_intervals(r)[0]  # 3.55-5.31 MHz; then 12.6-100 MHz, which spreading holds over the target
    t = _target_at(SPEC, r, lo_iv[2])
    assert t.title == "|Z| exceeds target from 3.55 to 5.31 MHz"
    clears, removes, f, over = _counts(r, "MID 1uF", t.f_hz)
    assert clears == [] and removes[0] == 9  # 1-8 more push |Z| over the target below 3.52 MHz
    m = re.search(r"Add (\d+) more of MID 1uF \(3 fitted[^)]*\): with (\d+) parts the model removes the "
                  r"3\.55 to 5\.31 MHz violation without creating new ones; (.+?) stays over the target "
                  r"\(see its finding\)\.", t.fix)
    assert m, t.fix
    assert int(m.group(1)) == 9 and int(m.group(2)) == 12
    # what is left is the upper interval's top, a subset of today's: 17.6-100 MHz on the dense grid
    (left_lo, left_hi), = _runs(f, over[9])
    assert left_lo == pytest.approx(17.6e6, rel=0.005) and left_hi == f_max
    a, b = m.group(3).removesuffix(" MHz").split(" to ")
    assert float(b) * 1e6 == f_max and left_lo <= float(a) * 1.0005e6 <= left_lo * 10 ** (1 / 80) * 1.0005
    assert "rests on" not in t.fix


def test_count_sees_a_new_violation_narrower_than_a_grid_step():
    # 1 more of 1 uF removes 4.47-4.73 MHz on the result's grid, but widens the 891 kHz-1.03 MHz interval
    # down to 869 kHz, less than one grid step (2.9 %) below its first point
    bulk = Decap("BULK 22uF", 2, 22e-6, 0.003, 0.9e-9, 0.45, "user", True, ("C10",))
    small = Decap("SMALL 1uF", 4, 1e-6, 0.02, 0.2e-9, 1.0, "user", True, ("C30",))
    r = _run([bulk, small], Vrm(0.0005, 8e-10, "user"), replace(DEMO_PLANE, d=4e-5), 0.012, 1e8)
    t = _target_at(SPEC, r, 4.56e6)
    assert t.title == "|Z| exceeds target from 4.47 to 4.73 MHz"
    clears, removes, f, over = _counts(r, "SMALL 1uF", t.f_hz)
    (lo, hi), = _runs(f, over[1] & ~over[0])
    assert 0.86e6 < lo < hi < 0.891e6 and hi / lo < 10 ** (1 / 80)
    m = re.search(r"Add (\d+) more of SMALL 1uF .* removes the 4\.47 to 4\.73 MHz violation without creating new ones",
                  t.fix)
    assert m, t.fix
    assert clears == [] and int(m.group(1)) == removes[0] == 62


def test_no_count_when_every_count_creates_new_violations():
    # 4 x 22 uF + 8 x 100 nF, VRM 200 pH: the counts of 100 nF that clear 7.29-18.3 MHz push |Z| over the
    # target below it and below 24.4 MHz
    bulk = Decap("BULK 22uF", 4, 22e-6, 0.003, 0.9e-9, 0.45, "user", True, ("C10",))
    small = Decap("SMALL 100nF", 8, 100e-9, 0.02, 0.30e-9, 1.0, "user", True, ("C30",))
    r = _run([bulk, small], Vrm(0.0005, 2e-10, "user"), DEMO_PLANE, 0.0085, 1e8)
    t = _target_at(SPEC, r, 14.6e6)
    assert t.title == "|Z| exceeds target from 7.29 to 18.3 MHz"
    clears, removes, f, over = _counts(r, "SMALL 100nF", t.f_hz)
    assert clears == [] and removes == []
    gone = [k for k in range(1, 101) if not (over[k] & (f >= 7.1e6) & (f <= 18.8e6)).any()]
    assert gone and all((over[k] & ~over[0] & (f > 20e6) & (f < 24.3e6)).any() for k in gone)
    assert not re.search(r"Add \d+ more", t.fix) and not re.search(r"(?<!1 to )\b\d+ more", t.fix), t.fix
    assert "with each count from 1 to 100 more" in t.fix  # the counts checked, not a suggestion
    assert ("Adding more of SMALL 100nF (8 fitted, series resonance 29.1 MHz, nearest to 14.6 MHz) alone does not "
            "remove this interval without creating new violations") in t.fix
    assert "another value" in t.fix and "ESR" in t.fix and "Other levers" in t.fix


def test_interval_up_to_fmax_with_an_inner_peak_points_to_fmax():
    plane = replace(DEMO_PLANE, d=1e-3)  # |Z_cavity| around the 12.8 MHz peak is over the target
    r, _ = _anti_resonance_case(plane=plane, f_max=2e7)
    ivs = _solved_intervals(r)
    assert ivs[-1][1] == r.f_max and ivs[-1][2] < r.f_max  # reaches f_max, worst point below it
    t = _target_at(SPEC, r, ivs[-1][2])
    assert t.title == f"|Z| exceeds target from {eng(ivs[-1][0], 'Hz').removesuffix(' MHz')} to 20.0 MHz"
    assert "PDN-FMAX" in t.why and "20.0 MHz" in t.why
    fm = [x for x in pdn_findings(SPEC, r) if x.rule == "PDN-FMAX"]
    assert len(fm) == 1 and fm[0].f_hz == r.f_max
    zc = float(abs(z_cavity(plane, np.array([t.f_hz]))[0]))
    assert zc >= r.z_target
    assert "no capacitor count" not in t.fix and "does not remove this interval" in t.fix
    assert eng(zc, "Ω") in t.fix and "at or over the target" in t.fix and "thinner dielectric" in t.fix
    assert "PDN-FMAX" in t.fix


def test_count_fallback_names_only_what_exists():
    one = _part("MID 1uF", 2, 1e-6, 0.4e-9, 8e-3)
    r = _run([one], Vrm(1e-3, 20e-9, "user"), None, 5e-4, 4e7)  # f_max in the mid band
    t = [x for x in pdn_findings(SPEC, r) if x.rule == "PDN-FMAX"][0]
    assert "does not remove this interval without creating new" in t.fix and not re.search(r"Add \d+ more", t.fix)
    assert "spreading" not in t.fix and "other group" not in t.fix and "only brings" not in t.fix
    assert "rests on" not in t.fix and "PDN-FMAX" not in t.fix
    assert "peak" not in t.fix  # f is the band edge f_max, where |Z| rises: nothing to damp there
    assert "mounting inductance" in t.fix  # the capacitors are inductive at 40 MHz


def test_high_band_fix_is_about_inductance():
    r = _synthetic((8e7, 0.02), [_decap("HI", 8, 3e8)])
    t = _target(SPEC, r)
    assert "inductance" in t.fix.lower() and "via-in-pad" in t.fix and "pH" in t.fix
    assert "more of" not in t.fix and "no plane" in t.fix.lower()


def test_high_band_fix_gives_both_parts_and_no_count():
    mid = _part("MID 100nF 0201", 10, 100e-9, 0.30e-9, 0.02)
    hi = _part("HI 1nF 0402", 2, 1e-9, 0.5e-9, 0.05)  # series resonance 225 MHz: still capacitive at 80 MHz
    plane = replace(DEMO_PLANE, d=3e-5)
    r = _run([mid, hi], DEMO_VRM, plane, 0.02, 8e7)  # |Z| rises through 80 MHz: PDN-FMAX there
    t = [x for x in pdn_findings(SPEC, r) if x.rule == "PDN-FMAX"][0]
    assert not re.search(r"\d+ more", t.fix), t.fix
    zc = float(abs(z_cavity(plane, np.array([8e7]))[0]))
    assert eng(zc, "Ω") in t.fix and eng(r.z_target / (2 * math.pi * 8e7), "H") in t.fix
    assert "via-in-pad" in t.fix and "thinner dielectric" in t.fix and "via pairs" in t.fix
    # 26.2 pH + 26.6 pH: neither alone is over the 39.8 pH allowed, together they are
    assert "Neither part alone is over 39.8 pH, but together they are" in t.fix and "both must" not in t.fix


def test_high_band_fix_says_when_the_named_group_is_capacitive():
    hi = _decap("HI", 8, 3e8)
    t = _target(SPEC, _synthetic((8e7, 0.02), [hi]))
    assert "HI carries the largest share" in t.fix
    assert "below its series resonance (300 MHz), so capacitive here" in t.fix


def test_no_plane_fmax_why_checks_the_resonances():
    decaps = [_decap("MID", 4, 1e7), _decap("HI", 2, 3e8)]
    r = _run(decaps, Vrm(1e-3, 1e-9, "user"), None, 1e-3, 1e8)
    t = [x for x in pdn_findings(SPEC, r) if x.rule == "PDN-FMAX"][0]
    assert "past their resonances" not in t.why
    assert "MID (series resonance 10.0 MHz) is past its series resonance at 100 MHz (inductive)" in t.why
    assert "HI (series resonance 300 MHz) has not reached its series resonance (capacitive)" in t.why


def test_cavity_finding_when_mode_inside_band():
    r = _synthetic(None, [], {"M3": (5e7, 0.05)})
    c = [x for x in pdn_findings(SPEC, r) if x.rule == "PDN-CAVITY"]
    assert len(c) == 1 and c[0].severity == "warn" and c[0].f_hz == 5e7 and c[0].value == "50.0 mΩ"


def test_cavity_fix_does_not_short_the_rail():
    r = _synthetic(None, [], {"M3": (5e7, 0.05)})
    c = [x for x in pdn_findings(SPEC, r) if x.rule == "PDN-CAVITY"][0]
    assert "stitch N" not in c.fix and "N to" not in c.fix
    assert "via pairs" in c.fix and "damped" in c.fix and "antinode" in c.fix


def test_cavity_fix_moves_the_mode_only_with_plane_size():
    r = replace(_synthetic(None, [], {"M3": (5e7, 0.05)}), plane=DEMO_PLANE)
    c = [x for x in pdn_findings(SPEC, r) if x.rule == "PDN-CAVITY"][0]
    sentences = re.split(r"(?<=[.;:])\s+", c.fix)
    for s in sentences:  # the mode frequency c / (2 max(a, b) sqrt(eps_r)) does not depend on the thickness
        if "thinner" in s:
            assert not any(w in s.lower() for w in ("above", "move", "shift", "raise", "higher")), s
    move = [s for s in sentences if "above 100 MHz" in s]
    assert move and all("smaller" in s or "split" in s for s in move)
    longest = 299792458.0 / (2 * r.f_max * math.sqrt(DEMO_PLANE.eps_r))
    assert f"{longest * 1e3:.0f} mm" in c.fix


def test_findings_sorted_fail_first(demo_board, demo_spec, demo_dc, demo_pdn):
    for f in (dc_findings(demo_board, demo_spec, demo_dc), pdn_findings(demo_spec, demo_pdn)):
        sev = [x.severity for x in f]
        assert sev == sorted(sev, key=SEV.index)
        assert len({x.id for x in f}) == len(f)
    assert dc_findings(demo_board, demo_spec, demo_dc)[0].id == "IR-001"


# ---- GND return in the budget ------------------------------------------------------------------
def _strips(rail_r, return_r, gnd_in_budget=True):
    from cases import rail_and_return_strips

    from emsolver.dc import run_dc
    from emsolver.dc.return_net import run_return
    from emsolver.pipeline import rail_of
    b = rail_and_return_strips(rail_r, return_r)
    spec = RailSpec(net="VDD", voltage=1.0, source_ref="J1", sinks=[("U1", 1.0)], ref_net="GND", budget_pct=3.0,
                    gnd_in_budget=gnd_in_budget)
    dc = run_dc(b, rail_of(spec), budget_v=0.03)
    ret, why = run_return(b, spec)
    assert why is None
    return b, spec, dc, ret


def test_gnd_rise_finding_names_both_parts():
    b, spec, dc, ret = _strips(0.025, 0.010)
    f = [x for x in dc_findings(b, spec, dc, ret) if x.rule == "GND-RISE"]
    assert len(f) == 1
    f = f[0]
    assert f.severity == "fail" and f.id.startswith("IR-") and "U1" in f.title and f.net == "GND"
    rail, rise = dc.solution.load_drops["U1"], ret.load_rise_v["U1"]
    assert eng(rail, "V") in f.why and eng(rise, "V") in f.why and eng(rail + rise, "V") in f.why
    assert f.value == eng(rail + rise, "V") and f.limit == "30.0 mV"
    assert f.fix == ("Add GND vias near U1 / widen the GND path / move the load's GND pins onto the plane.")
    assert f.at_mm is not None


def test_no_gnd_rise_finding_with_the_switch_off_or_without_a_return():
    b, spec, dc, ret = _strips(0.025, 0.010, gnd_in_budget=False)
    assert not [x for x in dc_findings(b, spec, dc, ret) if x.rule == "GND-RISE"]
    on = replace(spec, gnd_in_budget=True)
    assert not [x for x in dc_findings(b, on, dc, None) if x.rule == "GND-RISE"]
    assert dc_findings(b, spec, dc, ret) == dc_findings(b, spec, dc)  # switch off: today's findings


def test_no_gnd_rise_finding_when_the_rail_alone_fails():
    b, spec, dc, ret = _strips(0.035, 0.010)  # DC-DROP already reports it
    rules = [x.rule for x in dc_findings(b, spec, dc, ret)]
    assert "DC-DROP" in rules and "GND-RISE" not in rules


def test_dc_band_on_the_total_with_the_return_in_the_budget():
    """Final review I1: with gnd_in_budget the copper-tolerance check runs on rail drop + GND rise (both scale as
    1/t): 2.0 % + 0.8 % passes 3 % at nominal copper but not at -10 % copper."""
    b, spec, dc, ret = _strips(0.020, 0.008)
    assert dc.band[1] < dc.budget_v  # the rail drop alone is well inside the budget, even at worst copper
    total = dc.solution.load_drops["U1"] + ret.load_rise_v["U1"]
    f = [x for x in dc_findings(b, spec, dc, ret) if x.rule == "DC-BAND"]
    assert len(f) == 1
    f = f[0]
    assert f.severity == "warn" and "U1" in f.title
    assert eng(dc.solution.load_drops["U1"], "V") in f.why and eng(ret.load_rise_v["U1"], "V") in f.why
    assert "GND rise" in f.why and f.value == eng(total / 0.9, "V") and f.limit == "30.0 mV"
    off = replace(spec, gnd_in_budget=False)  # switch off: today's findings, no band warning on the rail alone
    assert not [x for x in dc_findings(b, off, dc, ret) if x.rule == "DC-BAND"]


def test_no_dc_band_when_the_total_already_fails():
    b, spec, dc, ret = _strips(0.025, 0.010)  # GND-RISE reports it
    rules = [x.rule for x in dc_findings(b, spec, dc, ret)]
    assert "GND-RISE" in rules and "DC-BAND" not in rules


def test_band_note_on_the_total_with_the_return_in_the_budget():
    from emsolver.findings import band_note, load_totals
    _, spec, dc, ret = _strips(0.020, 0.008)
    assert not any("tolerance band" in str(w) for w in dc.warnings)
    n = band_note(spec, dc, load_totals(spec, dc, ret))
    assert n is not None and "rail drop + GND rise" in str(n) and "fab copper" in str(n)
    assert band_note(spec, dc, None) is None
    _, spec, dc, ret = _strips(0.010, 0.004)  # 1.4 %: far from the band
    assert band_note(spec, dc, load_totals(spec, dc, ret)) is None


def test_budget_helpers():
    from emsolver.findings import budget_passed, load_totals
    b, spec, dc, ret = _strips(0.025, 0.010)
    tot = load_totals(spec, dc, ret)
    assert tot == {"U1": dc.solution.load_drops["U1"] + ret.load_rise_v["U1"]}
    assert budget_passed(dc, "rail", None) is True and budget_passed(dc, "rail+return", tot) is False
    assert budget_passed(dc, "rail+return", None) is None
    assert budget_passed(replace(dc, passed=False), "rail+return", None) is False  # the rise only adds
    assert load_totals(replace(spec, gnd_in_budget=False), dc, ret) is None and load_totals(spec, dc, None) is None


# ---- split ESL findings: DECAP-LOOP-HIGH, PLANE-NOT-ADJACENT (switch computed_mount_l) -------------------------
def _mount(ref, group, l, dominant="escape length", error=None):
    return {"ref": ref, "group": group, "mount_h": None if error else l, "surface_h": None if error else 0.7 * l,
            "via_h": None if error else 0.3 * l, "dominant": None if error else dominant, "formula": "L = ...; Novak",
            "path_mm": {"rail": [[10.0, 20.0, 0.0], [11.0, 20.0, 0.0]], "ret": [[12.0, 20.0, 0.0]]}, "error": error,
            "used_in_pdn": error is None}


def test_decap_loop_high_finding(demo_spec, demo_pdn):
    spec = replace(demo_spec, computed_mount_l=True)
    g = "C30 group 100nF 0201"
    mounts = [_mount("C30", g, 0.3e-9), _mount("C31", g, 0.5e-9), _mount("C32", g, 0.7e-9, "via count"),
              _mount("C33", g, 0.1e-9, error="not locally connected: no via"),  # a fallback is not the best
              _mount("C10", "C10 group 22uF 0603", 0.9e-9)]  # a group of 1 never triggers
    r = replace(demo_pdn, mounts=mounts)
    f = [x for x in pdn_findings(spec, r) if x.rule == "DECAP-LOOP-HIGH"]
    assert len(f) == 1
    f = f[0]
    assert f.severity == "warn" and "C32" in f.title and f.id.startswith("PDN-")
    assert "via count" in f.why and "C30" in f.why and eng(0.7e-9, "H") in f.why and eng(0.3e-9, "H") in f.why
    assert "add a second via" in f.fix
    assert f.value == eng(0.7e-9, "H") and f.limit == f"2 × {eng(0.3e-9, 'H')}"
    assert f.at_mm == (10.0, 20.0) and f.net == spec.net
    # the other dominant parts get their own fix
    for dom, text in (("escape length", "move the via into or next to the pad"),
                      ("depth", "mount on the side nearer the plane pair")):
        mounts[2] = _mount("C32", g, 0.7e-9, dom)
        f = [x for x in pdn_findings(spec, replace(demo_pdn, mounts=mounts)) if x.rule == "DECAP-LOOP-HIGH"]
        assert text in f[0].fix
    # with the switch off there are no mounts and no such finding
    assert not [x for x in pdn_findings(demo_spec, r) if x.rule == "DECAP-LOOP-HIGH"]


def test_decap_loop_high_skips_parts_not_used_in_the_pdn(demo_spec, demo_pdn):
    """A group whose total ESL the project gives (esl_h) does not use its computed mounts: no DECAP-LOOP-HIGH."""
    spec = replace(demo_spec, computed_mount_l=True)
    g = "C30 group 100nF 0201"
    mounts = [dict(_mount("C30", g, 0.3e-9), used_in_pdn=False), dict(_mount("C32", g, 0.9e-9), used_in_pdn=False)]
    assert not [x for x in pdn_findings(spec, replace(demo_pdn, mounts=mounts)) if x.rule == "DECAP-LOOP-HIGH"]


def test_plane_not_adjacent_finding(demo_spec, demo_pdn):
    spec = replace(demo_spec, computed_mount_l=True)
    assert not [x for x in pdn_findings(spec, demo_pdn) if x.rule == "PLANE-NOT-ADJACENT"]  # In2/In1: adjacent
    r = replace(demo_pdn, plane_layers=("In2.Cu", "F.Cu"), plane_adjacent=False)
    f = [x for x in pdn_findings(spec, r) if x.rule == "PLANE-NOT-ADJACENT"]
    assert len(f) == 1
    f = f[0]
    assert f.severity == "warn" and f.id.startswith("PDN-") and f.net == spec.net
    assert "In2.Cu" in f.why and "F.Cu" in f.why and eng(r.plane.d, "m") in f.why
    assert f.fix and f.value == eng(r.plane.d, "m")
    assert not [x for x in pdn_findings(demo_spec, r) if x.rule == "PLANE-NOT-ADJACENT"]  # switch off: as today


def test_plane_not_adjacent_on_a_board_with_the_reference_two_layers_away():
    from emsolver.pdn import detect_decaps, run_pdn
    from emsolver.pdn.run import plane_layers

    from pathlib import Path

    from emsolver.io.kicad import load_kicad_pcb

    b = load_kicad_pcb(Path(__file__).resolve().parents[2] / "examples" / "demo" / "demo.kicad_pcb")
    zones = [replace(z, layer="F.Cu") if z.net == "GND" and z.layer == "In1.Cu" else z for z in b.zones]
    b = replace(b, zones=zones)
    assert plane_layers(b, "+0V85_CORE", "GND") == ("In2.Cu", "F.Cu")
    r = run_pdn(b, "+0V85_CORE", "GND", "U1", detect_decaps(b, "+0V85_CORE"), Vrm(1e-3, 1e-9, "user"), 0.85, 0.03,
                3.0, 1e8)
    assert r.plane_adjacent is False and r.plane.d == pytest.approx(b.stackup.z_between("In2.Cu", "F.Cu"))


def test_zone_fill_finding_for_the_rail_net_only(demo_board, demo_spec, demo_dc):
    from emsolver.notes import UNVALIDATED, Note

    def fills(warnings):
        b = replace(demo_board, warnings=list(demo_board.warnings) + warnings)
        return [f for f in dc_findings(b, demo_spec, demo_dc) if f.rule == "ZONE-FILL"]

    own = [f for f in fills([]) if f.net == demo_spec.net]
    assert own == []
    stale = Note("zone +0V85_CORE/In2.Cu overlaps GND copper by 2.70 mm²", UNVALIDATED, demo_spec.net, "ZONE-STALE",
                 "In2.Cu", (20.0, 20.0))
    other = Note("zone DDR_DQ0/F.Cu overlaps GND copper by 1.00 mm²", UNVALIDATED, "DDR_DQ0", "ZONE-STALE", "F.Cu",
                 (1.0, 2.0))
    got = fills([stale, other])
    ours = [f for f in got if f.net == demo_spec.net and f.layer == "In2.Cu"]
    assert len(ours) == 1 and not [f for f in got if f.net == "DDR_DQ0"]
    f = ours[0]
    assert f.id.startswith("FILL-") and f.severity == "warn" and f.at_mm == (20.0, 20.0)
    assert f.title == "Zone fill of +0V85_CORE on In2.Cu is stale"
    assert f.fix == "Refill zones in KiCad (B), save, and solve again." and "fill stored in the board file" in f.why
    # I1: a stale fill is one a refill would change in any of the three detected ways
    assert ("overlaps another net's copper, reaches past its zone outline or lies inside a keepout area" in f.why)
    # the reference net counts too; an unfilled zone has no position
    gnd = Note("zone GND/B.Cu has no fill", UNVALIDATED, demo_spec.ref_net, "ZONE-UNFILLED", "B.Cu")
    g = [f for f in fills([gnd]) if f.layer == "B.Cu"]
    assert g[0].title == "Zone fill of GND on B.Cu is missing" and g[0].at_mm is None


def test_via_current_finding_names_its_via(demo_board, demo_spec, demo_dc):
    vias = [x for x in dc_findings(demo_board, demo_spec, demo_dc) if x.rule == "VIA-CURRENT"]
    assert vias and all(len(x.vias) == 1 and x.parts == () for x in vias)
    assert all(x.title.startswith(x.vias[0] + " ") for x in vias)


def test_dc_drop_finding_names_sink_and_nearby_vias(demo_board, demo_spec, demo_dc):
    f = [x for x in dc_findings(demo_board, demo_spec, demo_dc) if x.rule == "DC-DROP"][0]
    assert f.parts == ("U1",)
    s = demo_dc.solution
    conn = [v for v in s.vias if v.connected]
    top = max(conn, key=lambda v: abs(v.current)).name
    assert 1 <= len(f.vias) <= 9 and len(set(f.vias)) == len(f.vias) and top in f.vias
    pos = {v.name: (v.x * 1e3, v.y * 1e3) for v in conn}
    near = [n for n in f.vias if n != top or math.hypot(pos[n][0] - f.at_mm[0], pos[n][1] - f.at_mm[1]) <= 2.0]
    assert near  # nearest first: distances from the finding's hotspot do not decrease
    from emsolver.findings import _hotspot
    h = _hotspot(demo_dc)
    d = [math.hypot(pos[n][0] - h[1], pos[n][1] - h[2]) for n in f.vias[:-1] if n != top]
    assert d == sorted(d) and all(x <= 2.0 for x in d)
    assert all(n in pos for n in f.vias)


def test_model_unconfirmed_names_group_refs(demo_pdn, demo_spec):
    fs = [x for x in pdn_findings(demo_spec, demo_pdn) if x.rule == "MODEL-UNCONFIRMED"]
    groups = [d for d in demo_pdn.decaps if not d.confirmed]
    assert len(fs) == len(groups)
    for f, d in zip(fs, groups):
        assert f.parts == tuple(d.refs) and f.vias == ()


def test_pdn_target_names_the_groups_its_fix_names(demo_pdn, demo_spec):
    fs = [x for x in pdn_findings(demo_spec, demo_pdn) if x.rule in ("PDN-TARGET", "PDN-FMAX")]
    assert fs
    for f in fs:
        want = tuple(dict.fromkeys(r for d in demo_pdn.decaps if d.name in f.fix for r in d.refs))
        assert f.parts == want
    assert any(f.parts for f in fs)
    assert all(f.parts == () for f in pdn_findings(demo_spec, demo_pdn) if f.rule == "PDN-CAVITY")


# ---- the plane model (model "2d"): findings through the port matrix, never z_cavity ---------------------------------
MM = 1e-3


def _cap(ref, x, y, value="100n"):  # 0402-like on F.Cu: VDD pad left, GND pad right, a via in each pad
    return {"ref": ref, "kind": "decap", "at": (x * MM, y * MM), "pkg": "Capacitor_SMD:C_0402_1005Metric",
            "value": value, "pins": [(-0.5 * MM, 0.0, "VDD", True), (0.5 * MM, 0.0, "GND", True)]}


def _bga(ref, x, y):  # 3 x 3 pins at 1 mm pitch, VDD/GND checkerboard, a via in each pad
    pins = [((i - 1) * MM, (j - 1) * MM, "VDD" if (i + j) % 2 == 0 else "GND", True)
            for i in range(3) for j in range(3)]
    return {"ref": ref, "kind": "load", "at": (x * MM, y * MM), "pkg": "BGA", "pins": pins}


def _qfn(ref, x, y):  # two VDD pins left, two GND pins right, a via in each pad
    pins = [(-MM, -0.5 * MM, "VDD", True), (-MM, 0.5 * MM, "VDD", True), (MM, -0.5 * MM, "GND", True),
            (MM, 0.5 * MM, "GND", True)]
    return {"ref": ref, "kind": "vrm", "at": (x * MM, y * MM), "pkg": "QFN", "pins": pins}


# a 60 x 6 mm strip, 0.5 mm between the planes: U1 at one end with C1-C3 next to it, C4 at the far end (its loop to
# U1 is ~7x the near caps'), a 10 uF part C5 near the VRM U5
STRIP_SPEC = RailSpec("VDD", 1.0, "U5", [("U1", 1.0)], port_ref="U1", load_step_a=1.0)
STRIP_DECAPS = [Decap("C1 group 100n 0402", 4, 100e-9, 0.02, 0.5e-9, 0.9, "datasheet", True, ("C1", "C2", "C3", "C4")),
                Decap("C5 group 10u 0402", 1, 10e-6, 0.005, 0.5e-9, 0.9, "datasheet", True, ("C5",))]
STRIP_VRM = Vrm(1e-3, 1e-9, "user")


def _strip_board(a=60.0, b=6.0, d=0.5):
    from cases import plane_pair_board

    parts = [_bga("U1", 4, b / 2), _cap("C1", 8, b / 2 - 1.5), _cap("C2", 8, b / 2 + 1.5), _cap("C3", 9.5, b / 2),
             _cap("C4", a - 4, b / 2), _cap("C5", a - 12, b / 2, "10u"), _qfn("U5", a - 8, b / 2)]
    return plane_pair_board(a=a * MM, b=b * MM, d=d * MM, parts=parts)


def _strip(z_target, f_max=50e6, **board):
    from emsolver.pdn.plane.run import run_pdn_plane

    return run_pdn_plane(_strip_board(**board), STRIP_SPEC, STRIP_DECAPS, STRIP_VRM, z_target, f_max)


@pytest.fixture(scope="module")
def strip():
    from emsolver.pdn.plane import run as pr

    pr.clear_cache()
    r = _strip(0.05)
    assert r.model == "2d"
    yield r
    pr.clear_cache()


def test_far_cap_finding_text(strip):
    rows = {e["ref"]: e for e in strip.effectiveness}
    far = [x for x in pdn_findings(STRIP_SPEC, strip) if x.rule == "DECAP-FAR"]
    assert sorted(x.parts for x in far) == [("C4",), ("C5",)]  # C1-C3 sit next to U1
    f = next(x for x in far if x.parts == ("C4",))
    near = sorted((e for e in strip.effectiveness if e["ref"] != "C4"), key=lambda e: e["dist_mm"])[:3]
    assert [e["ref"] for e in near] == ["C1", "C2", "C3"]
    median = float(np.median([e["l_eff_h"] for e in near]))
    c4 = rows["C4"]
    ratio = c4["l_eff_h"] / median
    assert ratio >= 3
    head = (f"C4 is {c4['dist_mm']:.0f} mm from U1: its loop to U1 is {eng(c4['l_eff_h'], 'H')}, {ratio:.0f}× the "
            f"nearest caps.")
    assert head == f"C4 is 52 mm from U1: its loop to U1 is {eng(c4['l_eff_h'], 'H')}, {ratio:.0f}× the nearest caps."
    assert f.why.startswith(head) and f.fix == "Move it closer or add vias at U1."
    assert f.severity == "warn" and f.id.startswith("PDN-") and f.net == "VDD" and f.layer is None
    assert f.value == eng(c4["l_eff_h"], "H") and f.limit == f"3 × {eng(median, 'H')}"
    port = next(p for p in strip.ports if p["ref"] == "C4")
    assert f.at_mm == pytest.approx(tuple(port["xy_mm"]))
    # just under 3 x the nearest caps' median: no finding
    under = [dict(e, l_eff_h=2.99 * median) if e["ref"] in ("C4", "C5") else e for e in strip.effectiveness]
    assert not [x for x in pdn_findings(STRIP_SPEC, replace(strip, effectiveness=under)) if x.rule == "DECAP-FAR"]
    # a legacy result never has one
    assert not [x for x in pdn_findings(STRIP_SPEC, replace(strip, model="cavity", effectiveness=[]))
                if x.rule == "DECAP-FAR"]


def test_2d_findings_with_a_part_with_no_conductive_path(strip):
    """A row with l_eff_h None (network.effectiveness: no conductive path to the load in the plane model, capacitive
    coupling only) has no loop to compare or to add parts next to: DECAP-FAR neither flags it nor counts it among the
    nearest caps, the HF fix's loop range leaves it out, and a group whose parts all have none gets no count (the fix
    says why)."""
    no_c4 = replace(strip, effectiveness=[dict(e, l_eff_h=None) if e["ref"] == "C4" else e
                                          for e in strip.effectiveness])
    assert [x.parts for x in pdn_findings(STRIP_SPEC, no_c4) if x.rule == "DECAP-FAR"] == [("C5",)]
    # C1, one of the three nearest caps, with none: C5's median is over C2, C3 and the next nearest with a loop
    no_c1 = replace(strip, effectiveness=[dict(e, l_eff_h=None) if e["ref"] == "C1" else e
                                          for e in strip.effectiveness])
    rows = {e["ref"]: e for e in strip.effectiveness}
    far = {x.parts: x for x in pdn_findings(STRIP_SPEC, no_c1) if x.rule == "DECAP-FAR"}
    near = sorted((e for e in strip.effectiveness if e["ref"] not in ("C1", "C4")), key=lambda e: e["dist_mm"])[:3]
    assert [e["ref"] for e in near] == ["C2", "C3", "C5"]  # C4's nearest caps with a loop
    median = float(np.median([rows[ref]["l_eff_h"] for ref in ("C2", "C3", "C5")]))
    assert far[("C4",)].limit == f"3 × {eng(median, 'H')}"
    # no row with a loop: no DECAP-FAR, and the count of a group is not computed, saying why
    none = replace(strip, effectiveness=[dict(e, l_eff_h=None) for e in strip.effectiveness])
    fs = pdn_findings(STRIP_SPEC, none)
    assert not [x for x in fs if x.rule == "DECAP-FAR"]
    why = "none of its parts has a conductive path to U1 in the plane model (see the warnings)"
    assert any(why in x.fix for x in fs if x.rule in ("PDN-TARGET", "PDN-FMAX")), [x.fix for x in fs]
    # the HF fix's range of loops (test_2d_hf_fix_names_the_board_part_and_the_loops): without the lowest loop it
    # starts at the next lowest; with no loop at all it is left out
    hf = _strip(0.02, f_max=100e6)
    best = min(hf.effectiveness, key=lambda e: e["l_eff_h"])["ref"]
    no_best = replace(hf, effectiveness=[dict(e, l_eff_h=None) if e["ref"] == best else e for e in hf.effectiveness])
    lo = min((e for e in no_best.effectiveness if e["l_eff_h"] is not None), key=lambda e: e["l_eff_h"])
    assert lo["ref"] != best
    fm = next(x for x in pdn_findings(STRIP_SPEC, no_best) if x.rule == "PDN-FMAX")
    assert f"The capacitors' loops to U1 run from {eng(lo['l_eff_h'], 'H')} ({lo['ref']}," in fm.fix
    none = replace(hf, effectiveness=[dict(e, l_eff_h=None) for e in hf.effectiveness])
    fm = next(x for x in pdn_findings(STRIP_SPEC, none) if x.rule == "PDN-FMAX")
    assert "The capacitors' loops to U1" not in fm.fix and "via-in-pad" in fm.fix


def _loop_resonance(r, ref):
    """(f, |Z| of the rail's sign-off curve near it) of decap `ref`: 1 / (2 pi sqrt((l_eff + body ESL) C derate)), the
    worst |Z| within half an octave of it."""
    e = next(x for x in r.effectiveness if x["ref"] == ref)
    d = next(g for g in r.decaps if ref in g.refs)
    f = 1 / (2 * math.pi * math.sqrt((e["l_eff_h"] + d.esl_body) * d.c * d.derate))
    near = (r.f >= f / 2 ** 0.5) & (r.f <= f * 2 ** 0.5) & (r.f <= r.f_max)
    return f, float(r.z[near].max())


def test_far_cap_finding_only_where_its_place_matters(strip):
    """Final review I3 (M14.2): a part far from the load is flagged only where its loop decides what it does, its
    loop resonance (l_eff + body ESL with its C) within half an octave of where the rail's |Z| is over the target or
    within 3 dB of it. With a 0.1 Ohm target the 10 uF C5 beside the VRM (its loop resonates near 0.7 MHz, where |Z| is
    under half the target) is not flagged; the 100 nF C4 at the far end (near 7 MHz, where the rail is over the
    target) is, and its why names that frequency."""
    r = replace(strip, z_target=0.1)
    f5, z5 = _loop_resonance(r, "C5")
    f4, z4 = _loop_resonance(r, "C4")
    assert 0.5e6 < f5 < 1e6 and z5 < 0.5 * r.z_target  # the bulk part: the rail is well under the target there
    assert 5e6 < f4 < 10e6 and z4 > r.z_target  # the far 100 nF part: over it
    far = [x for x in pdn_findings(STRIP_SPEC, r) if x.rule == "DECAP-FAR"]
    assert [x.parts for x in far] == [("C4",)]
    assert f"its loop resonates with its 100 nF at {eng(f4, 'Hz')}, where |Z| reaches {eng(z4, 'Ω')}" in far[0].why
    # its loop is as high against the nearest caps either way: only where it resonates differs
    rows = {e["ref"]: e for e in strip.effectiveness}
    near = sorted((e for e in strip.effectiveness if e["ref"] != "C5"), key=lambda e: e["dist_mm"])[:3]
    assert rows["C5"]["l_eff_h"] >= 3 * float(np.median([e["l_eff_h"] for e in near]))
    # the rail comfortably under its target everywhere: nothing is flagged
    assert not [x for x in pdn_findings(STRIP_SPEC, replace(strip, z_target=10.0)) if x.rule == "DECAP-FAR"]


def _z_at_port(curve, r, f, port, k):
    """|Z_in| at the load on f with k more parts of the group at port index `port` (independently of findings.py)."""
    from emsolver.pdn.plane.network import z_elements, z_in

    zb = curve.zb(f, 1.0)
    z_el = z_elements(f, curve.ports, r.decaps, r.vrm)
    d = next(g for g in r.decaps if curve.ports[port].ref in g.refs)
    per_port = d.n / len(d.refs)  # parts at each of the group's ports
    z_el[:, port] = z_el[:, port] * per_port / (per_port + k)
    return np.abs(z_in(zb, z_el, curve.load))


# a 1-50 MHz interval that more 100 nF parts next to U1 remove (tuned on the strip). C1 and C2 are mirror twins about
# U1's axis: the group's best part is one of them, and which one is the mesh's tie-break (C1 on the swept run, C2 on
# the direct-solve run once the plane grew by its fringing extension, Task 20d)
ADD_TARGET, ADD_FMAX, ADD_D, ADD_BEST = 0.08, 50e6, 0.1, ("C1", "C2")
# the same strip with |Z_in| over the target at f_max too (PDN-FMAX); retuned from 0.08 when the decaps' mounting L
# lost the doubled surface loop (R20.5): |Z_in| at 50 MHz went from over 80 to 75.4 mOhm
FMAX_TARGET = 0.07


def test_add_parts_uses_best_port():
    from emsolver.findings import _GrownPlane
    from emsolver.pdn.plane import run as pr

    r = _strip(ADD_TARGET, f_max=ADD_FMAX, d=ADD_D)
    curve = pr.curve_for(r, "U1")
    assert curve is not None
    group = STRIP_DECAPS[0]
    rows = [e for e in r.effectiveness if e["ref"] in group.refs]
    best = min(rows, key=lambda e: e["l_eff_h"])["ref"]
    assert best in ADD_BEST
    fs = [x for x in pdn_findings(STRIP_SPEC, r) if x.rule in ("PDN-TARGET", "PDN-FMAX") and group.name in x.fix]
    m = [re.search(rf"Add (\d+) more of {group.name} \([^)]*\) next to {best}, its part with the lowest loop to U1 "
                   rf"\(([\d.]+ [pn]H)\): with (\d+) parts", x.fix) for x in fs]
    m = [x for x in m if x]
    assert len(m) == 1, [x.fix for x in fs]
    k = int(m[0].group(1))
    assert m[0].group(2) == eng(min(e["l_eff_h"] for e in rows), "H") and int(m[0].group(3)) == group.n + k
    # the count holds at the best port, on the result's grid, independently computed
    band = r.f <= r.f_max
    p_best = next(i for i, p in enumerate(curve.ports) if p.ref == best)
    p_far = next(i for i, p in enumerate(curve.ports) if p.ref == "C4")
    assert np.all(_z_at_port(curve, r, r.f[band], p_best, k) <= r.z_target)
    assert np.any(_z_at_port(curve, r, r.f[band], p_far, k) > r.z_target)  # the same parts at C4 would not do
    # the grown curve is the network's Z_in with the parts at the best port (k = 0: the result's own curve)
    g = _GrownPlane(r, group, curve, p_best)
    for kk in (0, 1, 3):
        assert np.allclose(g.z(kk), _z_at_port(curve, r, g.f, p_best, kk), rtol=1e-9, atol=0)
    on_grid = np.isin(g.f, r.f)
    assert np.allclose(g.z(0)[on_grid], r.z[np.isin(r.f, g.f)], rtol=1e-9, atol=0)


def test_2d_findings_never_call_z_cavity(strip, monkeypatch):
    import emsolver.findings as fmod

    def no(*a, **k):
        raise AssertionError("z_cavity/_z_total on the plane model's path")

    monkeypatch.setattr(fmod, "z_cavity", no)
    monkeypatch.setattr(fmod, "_z_total", no)
    monkeypatch.setattr(fmod, "plane_capacitance", no)
    fs = pdn_findings(STRIP_SPEC, strip)
    rules = [x.rule for x in fs]
    assert "PDN-TARGET" in rules and "PDN-FMAX" in rules and "DECAP-FAR" in rules
    fm = next(x for x in fs if x.rule == "PDN-FMAX")
    assert "U1" in fm.why and "plane model" in fm.why


def test_2d_hf_fix_names_the_board_part_and_the_loops(strip):
    r = _strip(0.02, f_max=100e6)
    fm = next(x for x in pdn_findings(STRIP_SPEC, r) if x.rule == "PDN-FMAX")
    w = 2 * math.pi * 1e8
    assert f"allows ≤ {eng(0.02 / w, 'H')} in total at 100 MHz" in fm.fix
    zin = r.z_complex[np.flatnonzero(r.f == 1e8)[0]]
    assert f"|Z_in| at U1 is {eng(abs(zin), 'Ω')}" in fm.fix
    lo = min(e["l_eff_h"] for e in r.effectiveness)
    hi = max(e["l_eff_h"] for e in r.effectiveness)
    assert eng(lo, "H") in fm.fix and eng(hi, "H") in fm.fix and "via-in-pad" in fm.fix and "via pairs" in fm.fix
    assert "ESL including mounting" not in fm.fix and "body ESL" in fm.fix
    from emsolver.pdn.plane import run as pr

    zs = _board_alone(pr.curve_for(r, "U1"), r, 1e8)
    assert (f"The board alone between the capacitors and U1 (Z_in with every element shorted): {eng(abs(zs), 'Ω')} "
            f"(≈ {eng(zs.imag / w, 'H')})") in fm.fix
    assert "in series" not in fm.fix


def _board_alone(curve, r, f):
    """The board alone between the elements and the load at f: Z_in with every element shorted (a near-zero impedance
    in place of each finite one), through network.z_in on the run's cached Z_board (independently of findings.py)."""
    from emsolver.pdn.plane.network import z_elements, z_in

    fa = np.array([float(f)])
    z_el = z_elements(fa, curve.ports, r.decaps, r.vrm)
    return complex(z_in(curve.zb(fa, 1.0), np.where(np.isfinite(z_el), 1e-12 + 0j, z_el), curve.load)[0])


def test_2d_board_alone_is_z_in_with_the_elements_shorted(strip):
    """The spreading lever and the PDN-FMAX split give the board alone, Z_in with every element shorted, not Z_in less
    the elements in parallel (about |Z_in| itself at an anti-resonance)."""
    from emsolver.pdn.plane import run as pr

    curve = pr.curve_for(strip, "U1")
    fs = pdn_findings(STRIP_SPEC, strip)
    # M1, the 4.30 MHz anti-resonance at 1.02 ohm: the board alone gives about a quarter of the target: no lever on it
    m1 = strip.markers["M1"][0]
    t = next(x for x in fs if x.rule == "PDN-TARGET" and x.f_hz == m1)
    assert abs(_board_alone(curve, strip, m1)) < 0.5 * strip.z_target < strip.markers["M1"][1]
    assert "reduce the board" not in t.fix and "alone (every capacitor" not in t.fix
    # f_max: the board alone is over the target, so the lever names it, with its value; the split gives the same value
    fm = next(x for x in fs if x.rule == "PDN-FMAX")
    zs, w = _board_alone(curve, strip, strip.f_max), 2 * math.pi * strip.f_max
    assert abs(zs) >= strip.z_target
    assert (f"reduce the board between the capacitors and U1 (their pads and vias, the plane spreading), which alone "
            f"(every capacitor and the VRM shorted) gives {eng(abs(zs), 'Ω')} at 50.0 MHz (at or over the target)"
            ) in fm.fix
    assert (f"the board alone between the capacitors and U1 (their pads and vias, the plane spreading: Z_in with every "
            f"element shorted) {eng(abs(zs), 'Ω')} (≈ {eng(zs.imag / w, 'H')}); they are two limits of Z_in, not terms "
            f"in series.") in fm.why
    assert "in series with it" not in fm.why


def test_2d_board_alone_on_the_reviewed_case():
    """The case of the review (d 0.1 mm, 50 MHz; 80 mOhm then, 70 mOhm since R20.5 lowered the mounting L): Z_in less
    the elements against the board alone, at M1 and at 50 MHz."""
    from emsolver.pdn.plane import run as pr

    r = _strip(FMAX_TARGET, f_max=ADD_FMAX, d=ADD_D)
    curve = pr.curve_for(r, "U1")
    fs = pdn_findings(STRIP_SPEC, r)
    m1 = r.markers["M1"][0]
    t = next(x for x in fs if x.rule == "PDN-TARGET" and x.f_hz == m1)
    assert abs(_board_alone(curve, r, m1)) < 0.2 * r.z_target and "reduce the board" not in t.fix
    fm = next(x for x in fs if x.rule == "PDN-FMAX")
    zs, w = _board_alone(curve, r, r.f_max), 2 * math.pi * r.f_max
    assert f"Z_in with every element shorted) {eng(abs(zs), 'Ω')} (≈ {eng(zs.imag / w, 'H')})" in fm.why
    # not Z_in less the elements in parallel (with the plane capacitance), which the split gave before
    from emsolver.constants import EPS0
    from emsolver.pdn.plane.network import z_elements

    fa = np.array([r.f_max])
    z_el = z_elements(fa, curve.ports, r.decaps, r.vrm)[0]
    c_plane = sum(EPS0 * c["eps_r"] * c["area"] / c["d"] for c in r.cavities)
    rest = curve(fa, 1.0, 1.0, 1.0)[0] - 1 / (np.sum(1 / z_el[np.isfinite(z_el)]) + 1j * w * c_plane)
    assert eng(abs(rest), "Ω") != eng(abs(zs), "Ω") and eng(abs(rest), "Ω") not in fm.why


def test_2d_findings_without_the_cache(strip, monkeypatch):
    from collections import OrderedDict

    from emsolver.pdn.plane import run as pr

    monkeypatch.setattr(pr, "_CACHE", OrderedDict())  # the entry evicted
    assert pr.curve_for(strip, "U1") is None
    fs = pdn_findings(STRIP_SPEC, strip)  # never raises
    counted = [x for x in fs if x.rule in ("PDN-TARGET", "PDN-FMAX") and 1e6 <= x.f_hz <= 50e6]
    assert counted and all(not re.search(r"Add \d+ more", x.fix) and "not computed" in x.fix for x in counted)
    assert [x.parts for x in fs if x.rule == "DECAP-FAR"]  # from the result's effectiveness rows alone
    # the board alone needs Z_board: not computed, and said so (no number, no lever on it)
    fm = next(x for x in fs if x.rule == "PDN-FMAX")
    assert ("the board alone between the capacitors and U1 is not computed: the plane model's port matrix of this run "
            "is no longer cached") in fm.why
    assert all("reduce the board" not in x.fix for x in counted)


def test_2d_findings_after_a_direct_solve_sign_off_run_no_plane_solve(monkeypatch):
    """A run whose sign-off mesh is swept with direct solves (field model None: here its modal model is not passive):
    the findings use only the Z_board values the run evaluated, never a direct solve, and their count is on the
    sweep's frequencies (and says so)."""
    from collections import OrderedDict
    from types import SimpleNamespace

    from emsolver.pdn.plane import run as pr

    monkeypatch.setattr(pr, "_CACHE", OrderedDict())  # an entry of its own (the other tests' entries kept)
    with monkeypatch.context() as m:
        m.setattr(pr, "build_modal", lambda *a, **k: SimpleNamespace(ok=False, notes=["not passive (test)"]))
        r = pr.run_pdn_plane(_strip_board(d=ADD_D), STRIP_SPEC, STRIP_DECAPS, STRIP_VRM, FMAX_TARGET, ADD_FMAX,
                             f=np.logspace(5, 9, 81))
    assert r.model == "2d" and r.quality.modes == 0
    curve = pr.curve_for(r, "U1")
    assert curve is not None and curve.grid_only
    between = np.sqrt(r.f[10] * r.f[11])  # not a frequency the run evaluated
    with pytest.raises(LookupError):
        curve.zb(np.array([between]), 1.0)

    def no(*a, **k):
        raise AssertionError("a plane solve in the findings")

    monkeypatch.setattr(pr, "z_vias_direct", no)
    monkeypatch.setattr(pr._Field, "z_vias", no)
    fs = pdn_findings(STRIP_SPEC, r)  # no plane solve, never raises
    rules = [x.rule for x in fs]
    assert "PDN-TARGET" in rules and "PDN-FMAX" in rules and "DECAP-FAR" in rules
    group = STRIP_DECAPS[0]
    best = min((e for e in r.effectiveness if e["ref"] in group.refs), key=lambda e: e["l_eff_h"])["ref"]
    assert best in ADD_BEST
    fm = next(x for x in fs if x.rule == "PDN-FMAX")
    mk = re.search(rf"Add (\d+) more of {group.name} \([^)]*\) next to {best}, .*? This count is checked at the "
                   rf"sweep's frequencies only: this run's plane model was swept with direct solves, and the findings "
                   rf"run no plane solve between them\.", fm.fix)
    assert mk, fm.fix
    k = int(mk.group(1))
    band = np.append(r.f[r.f <= r.f_max], r.f_max)
    p_best = next(i for i, p in enumerate(curve.ports) if p.ref == best)
    assert np.all(_z_at_port(curve, r, band, p_best, k) <= r.z_target)  # on the run's own Z_board values
    assert np.any(_z_at_port(curve, r, band, p_best, k - 1) > r.z_target)
    zs = _board_alone(curve, r, r.f_max)  # f_max: evaluated by the run (M2)
    assert f"Z_in with every element shorted) {eng(abs(zs), 'Ω')}" in fm.why


def test_curve_for_refuses_another_model(strip):
    from emsolver.pdn.plane import run as pr

    r = strip
    assert pr.curve_for(r, "U1") is not None
    assert pr.curve_for(r, "C4") is None and pr.curve_for(r, "X9") is None  # not its sign-off port; not a port
    assert pr.curve_for(replace(r, model="cavity"), "U1") is None
    assert pr.curve_for(replace(r, z_complex=r.z_complex * 1.01), "U1") is None  # not this cache entry's curve


def test_2d_cavity_finding_uses_the_plane_models_cavity():
    r = _strip(1.0, f_max=1e9, a=120.0)  # first mode of a 120 mm strip ~ 0.6 GHz
    m3 = r.markers["M3"]
    assert m3 is not None and m3[0] < r.f_max
    c = [x for x in pdn_findings(STRIP_SPEC, r) if x.rule == "PDN-CAVITY"]
    assert len(c) == 1 and c[0].f_hz == m3[0] and "(120 x 6 mm plane)" in c[0].why
    cav = r.cavities[0]
    longest = 299792458.0 / (2 * r.f_max * math.sqrt(cav["eps_r"]))
    assert f"{longest * 1e3:.0f} mm at εr {cav['eps_r']:.1f}" in c[0].fix
