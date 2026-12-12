import math
import re
from dataclasses import replace

import numpy as np
import pytest

from emsolver.findings import dc_findings, eng, pdn_findings, via_current_limit
from emsolver.pdn.elements import Decap, Vrm
from emsolver.pdn.cavity import CavityPlane, z_cavity
from emsolver.pdn.run import PdnResult, _z_total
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


def test_demo_pdn_fmax_says_no_capacitor_count_can_meet_it(demo_spec, demo_pdn):
    t = [x for x in pdn_findings(demo_spec, demo_pdn) if x.rule == "PDN-FMAX"]
    assert len(t) == 1
    fix = t[0].fix
    assert "more of" not in fix and "no capacitor count can meet it" in fix
    assert "41.8 mΩ" in fix and "dielectric" in fix and "spreading" in fix
    assert "41.8 mΩ" in t[0].why and "spreading" in t[0].why
    assert "nothing lower" not in t[0].why
    assert "unconfirmed" not in fix  # no count is given, so nothing rests on unconfirmed values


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


def _decap(name, n, srf_hz):
    esl = 1e-9
    c = 1 / ((2 * math.pi * srf_hz) ** 2 * esl)
    return Decap(name, n, c, 0.01, esl, 1.0, "user", True, ("C1",))


def _z_at(r, f, decaps):
    return float(abs(_z_total(np.array([f]), decaps, r.vrm, r.plane)[0]))


def _plane(d=1e-3):
    return CavityPlane(0.05, 0.05, d, 4.3, 0.02, (0.025, 0.025), 1e-3)


def _grown(decaps, name, k):
    return [replace(d, n=d.n + k) if d.name == name else d for d in decaps]


def test_mid_band_fix_is_model_checked_without_plane():
    spec = RailSpec("N", 1.0, "U1", [("U2", 1.0)])
    decaps = [_decap("LOW", 2, 1e6), _decap("MID", 4, 1.05e7), _decap("HI", 8, 3e8)]
    f = 1e7
    r = _synthetic((f, 0.0), decaps)
    z0 = _z_at(r, f, decaps)
    r = replace(r, z_target=z0 / 2, markers={"M1": (f, z0), "M2": None, "M3": None})
    t = [x for x in pdn_findings(spec, r) if x.rule == "PDN-TARGET"][0]
    m = re.search(r"Add (\d+) more of MID", t.fix)
    assert m, t.fix
    k = int(m.group(1))
    assert _z_at(r, f, _grown(decaps, "MID", k)) <= r.z_target < _z_at(r, f, _grown(decaps, "MID", k - 1))
    assert eng(_z_at(r, f, _grown(decaps, "MID", k)), "Ω") in t.fix


def test_mid_band_fix_names_unconfirmed_values():
    spec = RailSpec("N", 1.0, "U1", [("U2", 1.0)])
    d = replace(_decap("MID", 4, 1.05e7), confirmed=False, unconfirmed_fields=("esl",))
    r = _synthetic((1e7, 0.0), [d])
    z0 = _z_at(r, 1e7, [d])
    r = replace(r, z_target=z0 / 2, markers={"M1": (1e7, z0), "M2": None, "M3": None})
    t = [x for x in pdn_findings(spec, r) if x.rule == "PDN-TARGET"][0]
    assert "more of MID" in t.fix and "unconfirmed" in t.fix and "esl" in t.fix


def test_mid_band_with_plane_spreading_above_target_gets_no_count():
    spec = RailSpec("N", 1.0, "U1", [("U2", 1.0)])
    decaps = [_decap("MID", 4, 1.05e7)]
    plane = _plane(d=2e-3)
    f = 2e7
    zc = float(abs(z_cavity(plane, np.array([f]))[0]))
    r = _synthetic((f, 0.0), decaps)
    r = replace(r, plane=plane, z_target=zc * 0.9, markers={"M1": (f, 3 * zc), "M2": None, "M3": None})
    t = [x for x in pdn_findings(spec, r) if x.rule == "PDN-TARGET"][0]
    assert "no capacitor count can meet it" in t.fix and "more of" not in t.fix
    assert eng(zc, "Ω") in t.fix and "dielectric" in t.fix


def test_high_band_fix_is_about_inductance():
    spec = RailSpec("N", 1.0, "U1", [("U2", 1.0)])
    r = _synthetic((8e7, 0.02), [_decap("HI", 8, 3e8)])
    t = [x for x in pdn_findings(spec, r) if x.rule == "PDN-TARGET"][0]
    assert "inductance" in t.fix.lower() and "via-in-pad" in t.fix


def test_cavity_finding_when_mode_inside_band():
    spec = RailSpec("N", 1.0, "U1", [("U2", 1.0)])
    r = _synthetic(None, [], {"M3": (5e7, 0.05)})
    c = [x for x in pdn_findings(spec, r) if x.rule == "PDN-CAVITY"]
    assert len(c) == 1 and c[0].severity == "warn" and c[0].f_hz == 5e7 and c[0].value == "50.0 mΩ"


def test_cavity_fix_does_not_short_the_rail():
    spec = RailSpec("N", 1.0, "U1", [("U2", 1.0)])
    r = _synthetic(None, [], {"M3": (5e7, 0.05)})
    c = [x for x in pdn_findings(spec, r) if x.rule == "PDN-CAVITY"][0]
    assert "stitch N" not in c.fix and "N to" not in c.fix
    assert "via pairs" in c.fix and "damped" in c.fix and "antinode" in c.fix


def test_findings_sorted_fail_first(demo_board, demo_spec, demo_dc, demo_pdn):
    for f in (dc_findings(demo_board, demo_spec, demo_dc), pdn_findings(demo_spec, demo_pdn)):
        sev = [x.severity for x in f]
        assert sev == sorted(sev, key=SEV.index)
        assert len({x.id for x in f}) == len(f)
    assert dc_findings(demo_board, demo_spec, demo_dc)[0].id == "IR-001"
