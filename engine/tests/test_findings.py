import math
import re
from dataclasses import replace

import numpy as np
import pytest

from emsolver.findings import dc_findings, eng, pdn_findings, via_current_limit
from emsolver.pdn.elements import Decap, Vrm
from emsolver.pdn.cavity import CavityPlane, z_cavity
from emsolver.pdn.run import PdnResult, _first_violation, _refine_peaks, _sweep, _z_total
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


def test_demo_pdn_target_below_1mhz_points_at_bulk_and_vrm(demo_spec, demo_pdn):
    t = [x for x in pdn_findings(demo_spec, demo_pdn) if x.rule == "PDN-TARGET"]
    assert len(t) == 1 and t[0].f_hz < 1e6 and "bulk" in t[0].fix.lower() and t[0].limit == "8.50 mΩ"
    assert t[0].value == "13.9 mΩ"
    assert "bandwidth" in t[0].fix.lower() and "resistance" not in t[0].fix.lower()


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
    f = np.array([1e5, 1e9])
    z = np.array([1.0, 1.0])
    markers = {"M1": m1, "M2": None, "M3": None, **(markers_extra or {})}
    return PdnResult(f, z, z, z, 0.01, 1e8, markers, [], [], decaps=decaps, vrm=Vrm(1e-3, 1e-9, "user"))


def _run(decaps, vrm, plane, z_target, f_max, m1=None):
    """PdnResult as run_pdn builds it (grid, peak refinement, markers), without a board."""
    f = np.logspace(5, 9, 321)
    f, zc, _ = _refine_peaks(f, *_sweep(f, decaps, vrm, plane), decaps, vrm, plane)
    z = np.abs(zc)
    m1 = m1 or _first_violation(f, z, z_target, f_max)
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


def _anti_resonance_case(small_esl=0.30e-9, plane=DEMO_PLANE, confirmed=True):
    """Reviewer's case: demo plane and VRM, 2 x 22 uF + 4 x 100 nF; M1 = the 13.1 MHz anti-resonance."""
    bulk = Decap("BULK 22uF", 2, 22e-6, 0.003, 0.9e-9, 0.45, "user", True, ("C10",))
    small = Decap("SMALL 100nF", 4, 100e-9, 0.02, small_esl, 1.0, "user", confirmed, ("C30",),
                  () if confirmed else ("esl",))
    decaps = [bulk, small]
    r = _run(decaps, DEMO_VRM, plane, 0.0085, 1e8)
    mid = (r.f > 1e6) & (r.f < 50e6)
    i = int(np.argmax(r.z[mid]))
    m1 = (float(r.f[mid][i]), float(r.z[mid][i]))
    return replace(r, markers={**r.markers, "M1": m1}), decaps


def test_anti_resonance_count_checked_over_the_whole_band():
    r, decaps = _anti_resonance_case()
    f1, z1 = r.markers["M1"]
    assert f1 == pytest.approx(13.1e6, rel=0.01) and z1 == pytest.approx(0.103, rel=0.01)
    t = _target(SPEC, r)
    assert not re.search(r"Add \d+ more", t.fix), t.fix  # 8 more met 13.1 MHz but moved the peak to 8.28 MHz
    assert "Adding more of SMALL 100nF" in t.fix and "does not clear the band" in t.fix
    for k in range(1, 101):  # no count clears: |Z| at f_max alone stays over the target
        assert abs(_z_total(np.array([r.f_max]), _grown(decaps, "SMALL 100nF", k), r.vrm, r.plane)[0]) > r.z_target
    m = re.search(r"With (\d+) more \((\d+) parts\).*?worst point is ([\d.]+ mΩ) at ([\d.]+ [kM]?Hz)", t.fix)
    assert m, t.fix
    k = int(m.group(1))
    assert int(m.group(2)) == 4 + k
    fw, zw = _band_worst(r, _grown(decaps, "SMALL 100nF", k))
    assert m.group(3) == eng(zw, "Ω") and m.group(4) == eng(fw, "Hz")
    f0, z0 = _band_worst(r, decaps)
    assert f"(now {eng(z0, 'Ω')} at {eng(f0, 'Hz')})" in t.fix
    # levers that remain: another value, damping, and spreading (|Z_cavity| at M1 is 64 % of the target)
    zc = float(abs(z_cavity(r.plane, np.array([f1]))[0]))
    assert "another value" in t.fix and "ESR" in t.fix
    assert eng(zc, "Ω") in t.fix and f"{zc / r.z_target * 100:.0f} % of the target" in t.fix
    assert "via pairs" in t.fix and "no capacitor count" not in t.fix and "rests on" not in t.fix


def test_check_without_count_names_unconfirmed_values_as_a_check():
    r, _ = _anti_resonance_case(confirmed=False)
    t = _target(SPEC, r)
    assert "This check rests on unconfirmed esl values for SMALL 100nF" in t.fix and "This count" not in t.fix


def test_spreading_floor_only_sets_wording():
    plane = replace(DEMO_PLANE, d=1e-3)  # |Z_cavity| at M1 is over the target
    r, _ = _anti_resonance_case(plane=plane)
    f1 = r.markers["M1"][0]
    zc = float(abs(z_cavity(plane, np.array([f1]))[0]))
    assert zc >= r.z_target
    t = _target(SPEC, r)
    assert "no capacitor count" not in t.fix and "does not clear the band" in t.fix
    assert eng(zc, "Ω") in t.fix and "at or over the target" in t.fix and "thinner dielectric" in t.fix


def test_count_fallback_names_only_what_exists():
    one = _part("MID 1uF", 2, 1e-6, 0.4e-9, 8e-3)
    r = _run([one], Vrm(1e-3, 20e-9, "user"), None, 5e-4, 4e7)  # f_max in the mid band
    t = [x for x in pdn_findings(SPEC, r) if x.rule == "PDN-FMAX"][0]
    assert "does not clear the band" in t.fix and not re.search(r"Add \d+ more", t.fix)
    assert "spreading" not in t.fix and "other group" not in t.fix and "only brings" not in t.fix
    assert "rests on" not in t.fix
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
    z80 = float(abs(_z_total(np.array([8e7]), [mid, hi], DEMO_VRM, plane)[0]))
    r = _run([mid, hi], DEMO_VRM, plane, 0.02, 2e8, m1=(8e7, z80))
    t = _target(SPEC, r)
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
