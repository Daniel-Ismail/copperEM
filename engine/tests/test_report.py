import re
import struct
import zlib
from dataclasses import replace
from html import escape

import numpy as np
import pytest

from emsolver.findings import eng
from emsolver.report import png_rgba, render_report, turbo, verdict

NOW = "2026-12-12T00:00:00Z"


def test_png_rgba_is_a_valid_png():
    a = np.zeros((3, 5, 4), np.uint8)
    a[..., 0] = 255
    a[..., 3] = 255
    b = png_rgba(a)
    assert b[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", b[16:24]) == (5, 3)
    # IDAT decodes to 3 rows of filter byte + 5 RGBA pixels
    i = b.index(b"IDAT")
    n = struct.unpack(">I", b[i - 4:i])[0]
    raw = zlib.decompress(b[i + 4:i + 4 + n])
    assert len(raw) == 3 * (1 + 5 * 4) and raw[1:5] == bytes([255, 0, 0, 255])


def test_turbo_matches_the_published_ends():
    lo, hi = turbo(np.array([0.0, 1.0]))
    assert tuple(lo) == (35, 23, 27) and tuple(hi) == (144, 13, 0)  # Turbo (0) and (1), 8 bit


def test_demo_report_fails_and_names_everything(demo_board, demo_spec, demo_dc, demo_pdn):
    html = render_report(demo_board, "demo", demo_spec, demo_dc, demo_pdn, NOW)
    assert "FAIL" in html and demo_board.sha256 in html and "converged" in html.lower()
    for d in demo_pdn.decaps:
        assert d.name in html
    assert html.count("data:image/png;base64,") == 4 and "pending confirmation" in html.lower()
    assert "@page" in html and "A4" in html and "<svg" in html and NOW in html
    assert "http://" not in html.replace("http://www.w3.org/2000/svg", "") and "https://" not in html


def test_report_is_deterministic(demo_board, demo_spec, demo_dc, demo_pdn):
    a = render_report(demo_board, "demo", demo_spec, demo_dc, demo_pdn, NOW)
    b = render_report(demo_board, "demo", demo_spec, demo_dc, demo_pdn, NOW)
    assert a == b


def test_report_escapes_board_strings(demo_board, demo_spec, demo_dc, demo_pdn):
    evil = "<script>alert(1)</script>&\"'"
    board = replace(demo_board, source_path=f"/x/{evil}.kicad_pcb", warnings=[*demo_board.warnings, evil])
    html = render_report(board, evil, demo_spec, demo_dc, demo_pdn, NOW)
    assert "<script>" not in html and "&lt;script&gt;" in html


def test_report_carries_a_restrictive_csp_and_uses_nothing_it_forbids(demo_board, demo_spec, demo_dc, demo_pdn):
    html = render_report(demo_board, "demo", demo_spec, demo_dc, demo_pdn, NOW)
    m = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">', html)
    assert m, "the report needs a CSP meta tag"
    policy = {d.split()[0]: d.split()[1:] for d in m.group(1).split(";") if d.strip()}
    assert policy["default-src"] == ["'none'"]
    assert policy["style-src"] == ["'unsafe-inline'"] and policy["img-src"] == ["data:"]
    assert "script-src" not in policy  # so default-src 'none' blocks every script
    assert m.start() < html.index("<style>")  # the policy precedes any content it governs
    # what the report loads: inline styles, data: images, same-document fragments; no scripts, links or remote URLs
    assert not re.search(r"<script|<link|<iframe|<object|<embed|@import", html)
    assert not re.search(r'(?:src|href)="(?!data:image/png;base64,|#)', html)
    assert "url(http" not in html


def _verdict(board, spec, dc, pdn, status):
    from emsolver.findings import dc_findings, pdn_findings
    return verdict(dc_findings(board, spec, dc) + pdn_findings(spec, pdn), dc, pdn, status, class_confirmed=True)


def test_demo_verdict_is_fail(demo_board, demo_spec, demo_dc, demo_pdn):
    word, reason = _verdict(demo_board, demo_spec, demo_dc, demo_pdn, "validated")
    assert word == "FAIL" and reason


def test_verdict_never_passes_with_anything_unconfirmed_or_unvalidated(demo_board, demo_spec, demo_dc, demo_pdn):
    # a clean DC and PDN result: the only thing left to block PASS is confirmation / validation
    pdn = replace(demo_pdn, z=np.full_like(demo_pdn.z, 1e-4), z_lo=np.full_like(demo_pdn.z, 1e-4),
                  z_hi=np.full_like(demo_pdn.z, 1e-4), markers={"M1": None, "M2": (demo_pdn.f_max, 1e-4), "M3": None},
                  unconfirmed=[], decaps=[replace(d, confirmed=True, unconfirmed_fields=()) for d in demo_pdn.decaps])
    dc = replace(demo_dc, passed=True)
    assert verdict([], dc, pdn, "validated", class_confirmed=True) == ("PASS", verdict([], dc, pdn, "validated", class_confirmed=True)[1])
    w, why = verdict([], dc, pdn, "unvalidated: input: default stackup", class_confirmed=True)
    assert w == "NOT SIGNED OFF" and "unvalidated" in why.lower()
    w, why = verdict([], dc, replace(pdn, unconfirmed=["C30 group"]), "validated", class_confirmed=True)
    assert w == "NOT SIGNED OFF" and "pending confirmation" in why.lower()
    w, why = verdict([], replace(dc, passed=None), pdn, "validated", class_confirmed=True)
    assert w == "NOT SIGNED OFF"
    w, _ = verdict([], replace(dc, passed=False), pdn, "validated", class_confirmed=True)
    assert w == "FAIL"


def _clean(demo_board, demo_dc, demo_pdn):
    """The demo with every check passing and nothing pending or unvalidated: only what a test changes can block PASS."""
    pdn = replace(demo_pdn, z=np.full_like(demo_pdn.z, 1e-4), z_lo=np.full_like(demo_pdn.z, 1e-4),
                  z_hi=np.full_like(demo_pdn.z, 1e-4), markers={"M1": None, "M2": (demo_pdn.f_max, 1e-4), "M3": None},
                  unconfirmed=[], decaps=[replace(d, confirmed=True, unconfirmed_fields=()) for d in demo_pdn.decaps],
                  warnings=[])
    return replace(demo_board, warnings=[]), replace(demo_dc, passed=True, warnings=[]), pdn


def _warn(rule="VIA-CURRENT"):
    from emsolver.findings import Finding
    return Finding("VIA-001", "warn", rule, "t", "w", "f", "N", None, None, None, "2.00 A", "1.80 A")


def test_verdict_is_not_signed_off_while_the_rail_net_class_is_unconfirmed(demo_board, demo_dc, demo_pdn):
    """R65: the report applies the app's rule (R27): an automatically classified rail net blocks PASS."""
    _, dc, pdn = _clean(demo_board, demo_dc, demo_pdn)
    w, why = verdict([], dc, pdn, "validated", class_confirmed=False)
    assert w == "NOT SIGNED OFF" and "net class not confirmed" in why
    assert verdict([], dc, pdn, "validated", class_confirmed=True)[0] == "PASS"


def test_report_checks_the_rail_net_class_against_the_project_overrides(demo_board, demo_spec, demo_dc, demo_pdn,
                                                                       monkeypatch):
    import emsolver.report as rep
    board, dc, pdn = _clean(demo_board, demo_dc, demo_pdn)
    monkeypatch.setattr(rep, "dc_findings", lambda *a: [])
    monkeypatch.setattr(rep, "pdn_findings", lambda *a: [])
    monkeypatch.setattr(rep, "validation_status", lambda *a: "validated")
    assert rep.assess(board, demo_spec, dc, pdn, {})[2] == "NOT SIGNED OFF"
    assert rep.assess(board, demo_spec, dc, pdn, {demo_spec.net: "power"})[2] == "PASS"
    html = render_report(board, "demo", demo_spec, dc, pdn, NOW, {})
    assert "NOT SIGNED OFF" in html and "net class not confirmed" in html
    assert "classified automatically" in html and "pending confirmation" in html
    html = render_report(board, "demo", demo_spec, dc, pdn, NOW, {demo_spec.net: "power"})
    assert '<div class="word">PASS</div>' in html and "confirmed by the user" in html


def test_a_pass_with_warn_findings_reads_pass_and_the_warning_count(demo_board, demo_spec, demo_dc, demo_pdn,
                                                                    monkeypatch):
    """R65: PASS next to VIA-CURRENT / DC-BAND warnings reads `PASS · N warnings` (as the app's status does)."""
    import emsolver.report as rep
    from emsolver.report import verdict_label
    info = replace(_warn(), severity="info")
    assert verdict_label("PASS", [_warn(), _warn("DC-BAND"), info]) == "PASS · 2 warnings"
    assert verdict_label("PASS", [_warn()]) == "PASS · 1 warning"
    assert verdict_label("PASS", [info]) == "PASS"
    assert verdict_label("NOT SIGNED OFF", [_warn()]) == "NOT SIGNED OFF" and verdict_label("FAIL", [_warn()]) == "FAIL"
    board, dc, pdn = _clean(demo_board, demo_dc, demo_pdn)
    monkeypatch.setattr(rep, "dc_findings", lambda *a: [_warn(), _warn("DC-BAND")])
    monkeypatch.setattr(rep, "pdn_findings", lambda *a: [])
    monkeypatch.setattr(rep, "validation_status", lambda *a: "validated")
    html = render_report(board, "demo", demo_spec, dc, pdn, NOW, {demo_spec.net: "power"})
    assert '<div class="verdict PASS"><div class="word">PASS · 2 warnings</div>' in html
    assert ": PASS · 2 warnings</title>" in html


# ---- GND return in the budget ------------------------------------------------------------------
def test_switch_on_return_missing_not_signed_off(demo_board, demo_dc, demo_pdn):
    _, dc, pdn = _clean(demo_board, demo_dc, demo_pdn)
    err = "U5 has no pad on net 'GND': the return path cannot be solved"
    w, why = verdict([], dc, pdn, "validated", class_confirmed=True, budget_mode="rail+return", return_error=err)
    assert w == "NOT SIGNED OFF" and f"GND return not solved: {err}" in why
    # switch off: the return does not matter
    assert verdict([], dc, pdn, "validated", class_confirmed=True, budget_mode="rail", return_error=err)[0] == "PASS"
    # switch on, return solved, total within budget: PASS; over budget: FAIL naming the GND rise
    ok = {"U1": dc.budget_v * 0.9}
    assert verdict([], dc, pdn, "validated", class_confirmed=True, budget_mode="rail+return", load_total_v=ok)[0] == "PASS"
    w, why = verdict([], dc, pdn, "validated", class_confirmed=True, budget_mode="rail+return",
                     load_total_v={"U1": dc.budget_v * 1.1})
    assert w == "FAIL" and "GND rise" in why


@pytest.fixture(scope="module")
def u1_on(demo_board, demo_spec):
    """The demo rail with U1 alone (its return solves) and the GND switch on."""
    from emsolver.dc import run_dc
    from emsolver.dc.return_net import run_return
    from emsolver.pipeline import rail_of
    spec = replace(demo_spec, sinks=[("U1", 9.0)], gnd_in_budget=True)
    dc = run_dc(demo_board, rail_of(spec), budget_v=spec.voltage * spec.budget_pct / 100)
    ret, why = run_return(demo_board, spec)
    assert why is None
    return spec, dc, ret


def test_assess_with_the_switch_on_and_no_return_is_not_signed_off(demo_board, demo_spec, demo_dc, demo_pdn,
                                                                    monkeypatch):
    import emsolver.report as rep
    board, dc, pdn = _clean(demo_board, demo_dc, demo_pdn)
    monkeypatch.setattr(rep, "dc_findings", lambda *a: [])
    monkeypatch.setattr(rep, "pdn_findings", lambda *a: [])
    monkeypatch.setattr(rep, "validation_status", lambda *a: "validated")
    spec = replace(demo_spec, gnd_in_budget=True)
    ov = {spec.net: "power"}
    assert rep.assess(board, demo_spec, dc, pdn, ov)[2] == "PASS"
    _, _, word, why = rep.assess(board, spec, dc, pdn, ov)  # never a silent fallback to the rail drop
    assert word == "NOT SIGNED OFF" and "GND return not solved" in why
    _, _, word, why = rep.assess(board, spec, dc, pdn, ov, return_error="U5 has no pad on net 'GND'")
    assert word == "NOT SIGNED OFF" and "GND return not solved: U5 has no pad on net 'GND'" in why
    html = render_report(board, "demo", spec, dc, pdn, NOW, ov, return_error="U5 has no pad on net 'GND'")
    assert "NOT SIGNED OFF" in html and "GND return not solved" in html


def test_report_drop_table_has_gnd_rise_and_total(demo_board, demo_pdn, u1_on):
    spec, dc, ret = u1_on
    html = render_report(demo_board, "demo", spec, dc, demo_pdn, NOW, {}, ret=ret)
    assert "<th>GND rise</th>" in html and "<th>Total</th>" in html
    assert "Budget mode: rail drop + GND rise of this rail's own return" in html
    rail, rise = dc.solution.load_drops["U1"], ret.load_rise_v["U1"]
    assert eng(rise, "V") in html and eng(rail + rise, "V") in html
    off = render_report(demo_board, "demo", replace(spec, gnd_in_budget=False), dc, demo_pdn, NOW, {}, ret=ret)
    assert "Budget mode: rail drop only" in off and "<th>Total</th>" in off
    assert eng(rail + rise, "V") not in off  # the rise is not added with the switch off


def test_report_band_note_on_the_total(demo_pdn):
    """Final review I1: the report's DC warnings carry the copper-tolerance note of rail drop + GND rise."""
    from test_findings import _strips
    b, spec, dc, ret = _strips(0.020, 0.008)
    html = render_report(b, "strips", spec, dc, demo_pdn, NOW, {}, ret=ret)
    assert "tolerance band of rail drop + GND rise" in html
    off = render_report(b, "strips", replace(spec, gnd_in_budget=False), dc, demo_pdn, NOW, {}, ret=ret)
    assert "tolerance band of rail drop + GND rise" not in off


def test_report_verdict_uses_the_total(demo_board, demo_pdn, u1_on):
    from emsolver.report import assess
    spec, dc, ret = u1_on
    findings, _, word, why = assess(demo_board, spec, dc, demo_pdn, {}, ret=ret)
    assert word == "FAIL" and "GND rise" in why


def test_switch_on_unconverged_return_is_not_signed_off(demo_board, demo_spec, demo_dc, demo_pdn, monkeypatch):
    """Return solved within budget but its mesh not converged: the report verdict is NOT SIGNED OFF, naming it."""
    import emsolver.report as rep
    from emsolver.dc.return_net import ReturnResult
    board, dc, pdn = _clean(demo_board, demo_dc, demo_pdn)
    dc = replace(dc, budget_v=1.0)  # rail drop + rise well within the budget
    monkeypatch.setattr(rep, "dc_findings", lambda *a: [])
    monkeypatch.setattr(rep, "pdn_findings", lambda *a: [])
    spec = replace(demo_spec, gnd_in_budget=True)
    zero = {ref: 0.0 for ref, _ in spec.sinks}
    ok = ReturnResult(spec.ref_net, replace(dc, converged=True, warnings=[]), zero, {})
    assert rep.assess(board, spec, dc, pdn, {spec.net: "power"}, ret=ok)[2] == "PASS"
    bad = ReturnResult(spec.ref_net, replace(dc, converged=False, delta=0.05, warnings=[]), zero, {})
    _, _, word, why = rep.assess(board, spec, dc, pdn, {spec.net: "power"}, ret=bad)
    assert word == "NOT SIGNED OFF" and f"DC {spec.ref_net} return not converged" in why


def test_report_shows_the_fine_grid_check(demo_board, demo_pdn, u1_on):
    """A drop settled by the fine-grid check shows the whole net's change as well as the check's, rail and return."""
    from emsolver.dc.local import LocalCheck
    spec, dc, ret = u1_on
    assert "ine-grid check" not in render_report(demo_board, "demo", spec, dc, demo_pdn, NOW, {}, ret=ret)
    dc = replace(dc, delta=0.0031, local=LocalCheck(0.0031, 0.002, 0.0011, 0.0, 0.0, 0.0444, 25e-6, ("U3", "U1")))
    html = render_report(demo_board, "demo", spec, dc, demo_pdn, NOW, {}, ret=replace(ret, dc=dc))
    assert html.count("4.44 %") == 2 and html.count("0.31 %") == 2 and html.count("around the pads of U3, U1") == 2


def test_report_shows_body_and_mount_l_with_the_switch_on(demo_board, demo_spec, demo_dc, demo_pdn):
    from emsolver.pipeline import run_rail

    spec = replace(demo_spec, computed_mount_l=True)
    _, pdn = run_rail(demo_board, spec)
    html = render_report(demo_board, "demo", spec, demo_dc, pdn, NOW)
    assert "body ESL" in html and "mount L" in html and "Computed mounting L" in html
    assert "confirmed (validation cases pass)" in html and "Novak" in html and "spreading" in html
    g = {d.name: d for d in pdn.decaps}["C30 group 100nF 0201"]
    assert eng(g.esl_body, "H") in html and eng(g.mounts[0], "H") in html
    off = render_report(demo_board, "demo", demo_spec, demo_dc, demo_pdn, NOW)
    assert "body ESL" not in off and "Computed mounting L" not in off


def test_live_pass_is_not_signed_off(demo_board, demo_dc, demo_pdn):
    _, dc, pdn = _clean(demo_board, demo_dc, demo_pdn)
    assert verdict([], dc, pdn, "validated", class_confirmed=True)[0] == "PASS"
    w, why = verdict([], dc, pdn, "validated", class_confirmed=True, live=True)
    assert w == "NOT SIGNED OFF" and "Checks pass, but solved live from KiCad (board not saved)" in why
    w, why = verdict([], dc, pdn, "validated", class_confirmed=False, live=True)
    assert w == "NOT SIGNED OFF" and why.count("solved live from KiCad (board not saved)") == 1
    assert "net class not confirmed" in why


def test_live_fail_stays_fail(demo_board, demo_dc, demo_pdn):
    _, dc, pdn = _clean(demo_board, demo_dc, demo_pdn)
    assert verdict([], replace(dc, passed=False), pdn, "validated", class_confirmed=True, live=True)[0] == "FAIL"


def test_rail_with_a_relief_port_is_not_signed_off(demo_board, demo_dc, demo_pdn):
    """Ruling R8.7: a rail whose port model holds a port in the relief form (a PdnResult.ports row with "relief": a
    mixed port whose pads of its island's net reach their plate only through a thermal relief, paths.find_reliefs) is
    never PASS: NOT SIGNED OFF, the reason naming the port, the form and the 2D model's measured miss on its FastHenry
    cases (paths.relief_miss); a FAIL stays FAIL. The same rail with the port on ordinary path copper passes."""
    from emsolver.pdn.plane.paths import relief_miss

    _, dc, pdn = _clean(demo_board, demo_dc, demo_pdn)
    row = {"name": "J1", "kind": "load", "ref": "J1", "xy_mm": [0.0, 0.0], "layer": "F.Cu", "n_vias": 5,
           "connection": "path", "path_mm": 0.2, "path_r_ohm": 1e-4, "path_l_h": 1.7e-11, "entries": ["E0"],
           "shared_with": []}
    assert verdict([], dc, replace(pdn, ports=[row]), "validated", class_confirmed=True)[0] == "PASS"
    relief = replace(pdn, ports=[row, {**row, "name": "C9", "ref": "C9", "kind": "decap"}, {**row, "relief": ["C59"]}])
    w, why = verdict([], dc, relief, "validated", class_confirmed=True)
    assert w == "NOT SIGNED OFF"
    assert why == (f"Checks pass, but J1 reaches its plate through a thermal relief, a form the 2D model reads low "
                   f"against FastHenry ({relief_miss()}).")
    assert "path_mixed_rail_spokes" in relief_miss() and "path_mixed_rail_spokes_far" in relief_miss()
    assert verdict([], replace(dc, passed=False), relief, "validated", class_confirmed=True)[0] == "FAIL"
    over = replace(relief, markers={**relief.markers, "M1": (5e7, 0.07)})
    assert verdict([], dc, over, "validated", class_confirmed=True)[0] == "FAIL"


def test_plate_pad_row_and_verdict(demo_board, demo_dc, demo_pdn):
    """The plate-pad form (a PdnResult.ports row with "plate_pads": a part with no body strip whose pad lies on its
    plate, paths.find_plate_pads) is never PASS: NOT SIGNED OFF, the reason naming the parts
    (results.plate_pad_held, once each) and the 2D model's miss on the form's FastHenry cases (paths.plate_pad_miss),
    after the relief form's reason; a FAIL stays FAIL. validation_status is not validated, naming the net and the
    parts; pdn_hold_reasons holds the verdict's words. The same rail with no such row passes."""
    from emsolver.pdn.plane.paths import plate_pad_miss, relief_miss
    from emsolver.report import pdn_hold_reasons
    from emsolver.results import plate_pad_held, validation_status

    assert plate_pad_held(["U1"]) == plate_pad_held(["U1", "U1"]) == "U1 has a pad on its plate"
    assert plate_pad_held(["U1", "J2", "U1"]) == "U1, J2 have pads on their plates"
    _, dc, pdn = _clean(demo_board, demo_dc, demo_pdn)
    row = {"name": "U1", "kind": "load", "ref": "U1", "xy_mm": [0.0, 0.0], "layer": "F.Cu", "n_vias": 4,
           "connection": "vias"}
    assert verdict([], dc, replace(pdn, ports=[row]), "validated", class_confirmed=True)[0] == "PASS"
    assert validation_status({}, {"VDD": replace(pdn, ports=[row])}) == "validated"
    held = replace(pdn, ports=[{**row, "plate_pads": ["1"]}, {**row, "name": "C9", "ref": "C9", "kind": "decap"},
                               {**row, "name": "J2", "ref": "J2", "plate_pads": ["3", "4"]}])
    words = ("U1, J2 have pads on their plates, a form the 2D model reads low against "
             f"FastHenry ({plate_pad_miss()})")
    w, why = verdict([], dc, held, "validated", class_confirmed=True)
    assert (w, why) == ("NOT SIGNED OFF", f"Checks pass, but {words}.")
    assert pdn_hold_reasons(held, "validated") == [words]
    assert validation_status({}, {"VDD": held}) == "unvalidated: PDN VDD: U1, J2 have pads on their plates"
    one = replace(pdn, ports=[{**row, "plate_pads": ["1"]}])
    one_words = ("U1 has a pad on its plate, a form the 2D model reads low against FastHenry "
                 f"({plate_pad_miss()})")
    assert verdict([], dc, one, "validated", class_confirmed=True)[1] == f"Checks pass, but {one_words}."
    both = replace(pdn, ports=[{**row, "name": "J1", "ref": "J1", "relief": ["C59"]}, {**row, "plate_pads": ["1"]}])
    relief_words = ("J1 reaches its plate through a thermal relief, a form the 2D model reads low against FastHenry "
                    f"({relief_miss()})")
    assert pdn_hold_reasons(both, "validated") == [relief_words, one_words]
    assert validation_status({}, {"VDD": both}) == ("unvalidated: PDN VDD: J1 reaches its plate through a thermal "
                                                    "relief; PDN VDD: U1 has a pad on its plate")
    assert verdict([], replace(dc, passed=False), held, "validated", class_confirmed=True)[0] == "FAIL"
    over = replace(held, markers={**held.markers, "M1": (5e7, 0.07)})
    assert verdict([], dc, over, "validated", class_confirmed=True)[0] == "FAIL"


def test_corrected_port_is_not_held(demo_board, demo_dc, demo_pdn):
    """Spec §7, Flags: a port whose pad on its plate the local field solve corrected (local "corrected") holds the
    rail for neither form (verdict, pdn_hold_reasons); one not corrected (local its reason) holds as before, in the
    same words."""
    from emsolver.pdn.plane.paths import plate_pad_miss, relief_miss
    from emsolver.report import pdn_hold_reasons

    _, dc, pdn = _clean(demo_board, demo_dc, demo_pdn)
    row = {"name": "U1", "kind": "load", "ref": "U1", "xy_mm": [0.0, 0.0], "layer": "F.Cu", "n_vias": 4,
           "connection": "vias"}
    fixed = {"local": "corrected", "local_h": 6.2e-11}
    done = replace(pdn, ports=[{**row, "plate_pads": ["1"], **fixed},
                               {**row, "name": "J1", "ref": "J1", "relief": ["C59"], **fixed}])
    assert verdict([], dc, done, "validated", class_confirmed=True)[0] == "PASS"
    assert pdn_hold_reasons(done, "validated") == []
    left = {"local": "not corrected: the local correction has not passed its FastHenry validation for multi-pin parts",
            "local_h": 0.0}
    held = replace(pdn, ports=[{**row, "plate_pads": ["1"], **left},
                               {**row, "name": "J1", "ref": "J1", "relief": ["C59"], **left}])
    relief_words = ("J1 reaches its plate through a thermal relief, a form the 2D model reads low against FastHenry "
                    f"({relief_miss()})")
    plate_words = f"U1 has a pad on its plate, a form the 2D model reads low against FastHenry ({plate_pad_miss()})"
    assert verdict([], dc, held, "validated", class_confirmed=True) == (
        "NOT SIGNED OFF", f"Checks pass, but {relief_words}; {plate_words}.")
    assert pdn_hold_reasons(held, "validated") == [relief_words, plate_words]


def test_pdn_hold_reasons_are_the_verdicts_words(demo_board, demo_spec, demo_dc, demo_pdn):
    """Ruling R10.3: report.pdn_hold_reasons gives the reasons that hold a rail's PDN result from a sign-off in
    verdict's own words and order (the pdn wire sends them as `hold`, so the app cannot drift from the report): a live
    board, a port in the relief form, unconfirmed models, a status that is not validated; none for a clean result. The
    rail net's class is not among them (the user confirms it in the app). verdict's NOT SIGNED OFF reason is these with
    the DC check's after the relief one and the class's last; pdn_held is whether there is one or the class is not
    confirmed."""
    from emsolver.pdn.plane.paths import relief_miss
    from emsolver.report import LIVE_REASON, PENDING, pdn_held, pdn_hold_reasons

    board, dc, pdn = _clean(demo_board, demo_dc, demo_pdn)
    assert pdn_hold_reasons(pdn, "validated") == []
    row = {"name": "J1", "kind": "load", "ref": "J1", "xy_mm": [0.0, 0.0], "layer": "F.Cu", "n_vias": 5,
           "connection": "vias", "relief": ["C59"]}
    relief = replace(pdn, ports=[row])
    words = ("J1 reaches its plate through a thermal relief, a form the 2D model reads low against FastHenry "
             f"({relief_miss()})")
    assert pdn_hold_reasons(relief, "validated") == [words]
    held = replace(relief, unconfirmed=["C1 group"])
    want = [LIVE_REASON, words, f"{PENDING}: C1 group", "unvalidated: x"]
    assert pdn_hold_reasons(held, "unvalidated: x", live=True) == want
    word, why = verdict([], replace(dc, passed=None), held, "unvalidated: x", class_confirmed=False, live=True)
    assert word == "NOT SIGNED OFF"
    assert why == "Checks pass, but " + "; ".join([*want[:2], "the DC budget was not evaluated", *want[2:],
                                                   "net class not confirmed (classified automatically)"]) + "."
    confirmed = {demo_spec.net: "power"}
    assert not pdn_held(board, demo_spec, pdn, confirmed) and pdn_held(board, demo_spec, pdn)
    assert pdn_held(board, demo_spec, relief, confirmed)


def test_report_names_live_source(demo_board, demo_spec, demo_dc, demo_pdn, monkeypatch):
    import emsolver.report as rep
    board, dc, pdn = _clean(demo_board, demo_dc, demo_pdn)
    monkeypatch.setattr(rep, "dc_findings", lambda *a: [])
    monkeypatch.setattr(rep, "pdn_findings", lambda *a: [])
    monkeypatch.setattr(rep, "validation_status", lambda *a: "validated")
    ov = {demo_spec.net: "power"}
    html = render_report(board, "demo", demo_spec, dc, pdn, NOW, ov)
    assert "KiCad board file" in html and "LIVE from KiCad" not in html and '<div class="word">PASS</div>' in html
    live = replace(board, live=True, source_path="/tmp/abc123.kicad_pcb.zst")
    html = render_report(live, "demo", demo_spec, dc, pdn, NOW, ov)
    assert "LIVE from KiCad (unsaved edits possible), snapshot abc123.kicad_pcb.zst" in html
    assert '<div class="word">NOT SIGNED OFF</div>' in html and "solved live from KiCad (board not saved)" in html


def _section(html: str, name: str) -> str:
    return html.split(f"<h2>{name}</h2>", 1)[1].split("<h2>", 1)[0]


def test_report_plane_section(demo_board, demo_spec_2d, demo_dc, demo_pdn, demo_pdn_2d):
    r = demo_pdn_2d
    html = render_report(demo_board, "demo", demo_spec_2d, demo_dc, r, NOW)
    assert html.count("<h2>Plane model</h2>") == 1
    sec = _section(html, "Plane model")
    assert r.cavities
    for c in r.cavities:  # cavities with layers, d, εr, area
        assert f"{c['upper']}/{c['lower']}" in sec and f"{c['rail_layer']} / {c['ref_layer']}" in sec
        assert eng(c["d"], "m") in sec and f"{c['eps_r']:.2f}" in sec and f"{c['area'] * 1e6:.1f} mm²" in sec
    kinds = [p["kind"] for p in r.ports]
    assert (f"{len(r.ports)} in the port matrix ({kinds.count('decap')} decaps, {kinds.count('load')} load, "
            f"{kinds.count('vrm')} VRM); sign-off port U1") in sec
    q = r.quality
    assert f"h = {eng(q.h2, 'm')}" in sec and f"{q.unknowns} unknowns" in sec
    assert (f"h = {eng(q.h, 'm')} against {eng(q.h2, 'm')} (ρ = {q.rho:.3g}): Δ|Z_in| {q.delta * 100:.2f} %, "
            f"peak shift {q.peak_shift * 100:.3f} %: converged") in sec
    assert f"{q.modes} modes, worst difference from the direct solves {q.guard_err * 100:.2g} %" in sec
    ok, why = r.validated
    assert ("confirmed (validation cases pass)" if ok else "pending confirmation") in sec and escape(why) in sec
    # the decap table: every port's row, lowest loop first
    m1 = r.markers["M1"]
    # final review I1: ΔZ is the change of the band's worst |Z|; N1: the share in A/A, as the app shows it (R9.8)
    assert f"Share at {eng(m1[0], 'Hz')} (A/A)" in sec and "Change of the worst |Z| in band if removed" in sec
    assert f"the change of the worst |Z_in| in the band (up to f_max, {eng(r.f_max, 'Hz')})" in sec
    assert "ΔZ if removed (M1)" not in sec and "at M1 with the part removed" not in sec
    rows = sorted(r.effectiveness, key=lambda e: e["l_eff_h"])
    at = [sec.index(f">{e['ref']}</td>") for e in rows]
    assert at == sorted(at)
    for e in rows:
        share = f"{e['share']:.1f}" if e["share"] >= 10 else f"{e['share']:.2f}"
        assert f"{e['dist_mm']:.1f} mm" in sec and eng(e["l_eff_h"], "H") in sec and f">{share}</td>" in sec
        assert eng(e["dz_removed_ohm"], "Ω") in sec
    assert not any(f"{e['share'] * 100:.1f} %" in sec for e in rows)
    # the decap groups list the ESL the plane model attaches (the body's; the mounting is the board's)
    src = _section(html, "Model sources")
    assert "body ESL" in src and all(eng(d.esl_body, "H") in src for d in r.decaps if d.esl_body is not None)
    # the legacy model's report has no such section, and its model sources are as before
    legacy = render_report(demo_board, "demo", demo_spec_2d, demo_dc, demo_pdn, NOW)
    assert "<h2>Plane model</h2>" not in legacy and "body ESL" not in _section(legacy, "Model sources")


def test_report_plane_port_table(demo_board, demo_spec_2d, demo_dc, demo_pdn_2d):
    """The plane model's port table (copper-path plan Task 6): one row per port of the port matrix with its kind and
    its Connection to the planes ("vias", "on its pad", "path"); a path port's length, R and L in the report's number
    formats (eng), "-" for the others."""
    r = demo_pdn_2d
    rows = [dict(p) for p in r.ports]
    rows[0] = {**rows[0], "connection": "path", "path_mm": 20.47, "path_r_ohm": 0.02, "path_l_h": 5.3e-9,
               "entries": ["V0"], "shared_with": ["C11"]}
    rows[1] = {**rows[1], "connection": "on_plate"}
    sec = _section(render_report(demo_board, "demo", demo_spec_2d, demo_dc, replace(r, ports=rows), NOW),
                   "Plane model")
    table = sec[sec.index("<th>Connection</th>") - 200:]
    assert "<th>Port</th>" in table and "<th>Path</th>" in table and "<th>Path R</th>" in table
    assert "<th>Path L</th>" in table
    path = table[table.index(f">{rows[0]['name']}</td>"):].split("</tr>", 1)[0]
    assert ">path</td>" in path and "20.5 mm" in path and eng(0.02, "Ω") in path and eng(5.3e-9, "H") in path
    assert "shared with C11" in path
    plate = table[table.index(f">{rows[1]['name']}</td>"):].split("</tr>", 1)[0]
    assert ">on its pad</td>" in plate and plate.count(">-</td>") == 3
    for p in rows[2:]:
        row = table[table.index(f">{p['name']}</td>"):].split("</tr>", 1)[0]
        assert ">vias</td>" in row and row.count(">-</td>") == 3


def test_report_plane_section_not_converged_and_unvalidated(demo_board, demo_spec_2d, demo_dc, demo_pdn_2d):
    r = demo_pdn_2d
    bad = replace(r, quality=replace(r.quality, converged=False), validated=(False, "case 3: off by 9 %"),
                  markers={**r.markers, "M1": None},
                  effectiveness=[dict(e, dz_removed_ohm=None) for e in r.effectiveness])
    sec = _section(render_report(demo_board, "demo", demo_spec_2d, demo_dc, bad, NOW), "Plane model")
    assert "NOT CONVERGED" in sec and "pending confirmation" in sec and "case 3: off by 9 %" in sec
    assert f"Share at {eng(r.f_max, 'Hz')}" in sec and '">-</td>' in sec  # no M1: the cursor is f_max


def test_report_local_gate_reason(demo_board, demo_spec_2d, demo_dc, demo_pdn_2d, monkeypatch):
    """Ruling R8.1: a rail with ports of the local correction set (rows with `local`) gets a "Local field solve
    validation" line in the plane model section, each kind's recorded gate in plain words with its own reason where it
    has not passed (the rows and warnings give only the plain words); a number the gate could not measure (inf in the
    record) reads "not computed", never "+inf %". A rail with no such port has no such line."""
    from emsolver.pdn.plane.local import correct
    from emsolver.report import local_gate_reason

    r = demo_pdn_2d
    assert not any("local" in p for p in r.ports)  # the demo has no port in the set
    assert "Local field solve validation" not in _section(
        render_report(demo_board, "demo", demo_spec_2d, demo_dc, r, NOW), "Plane model")
    gates = {"multi_pin": (False, "path_mixed_rail_spokes_far: corrected 2D +inf % vs FastHenry, tolerance 15 %"),
             "two_pad": (True, "")}
    monkeypatch.setattr(correct, "local_validated", gates.__getitem__)
    rows = [dict(p) for p in r.ports]
    rows[0] = {**rows[0], "local_h": 0.0,
               "local": "not corrected: the local correction has not passed its FastHenry validation for multi-pin parts"}
    sec = _section(render_report(demo_board, "demo", demo_spec_2d, demo_dc, replace(r, ports=rows), NOW),
                   "Plane model")
    line = sec[sec.index("<th>Local field solve validation</th>"):].split("</tr>", 1)[0]
    assert line == ("<th>Local field solve validation</th><td>multi-pin parts: not passed, so not corrected "
                    "(path_mixed_rail_spokes_far: corrected 2D vs FastHenry not computed, tolerance 15 %); two-pad "
                    "parts: passed (every FastHenry case within its tolerance)</td>")
    assert "inf" not in sec
    # every form of an unmeasured number in local_validated's reasons
    assert local_gate_reason("a: field solve -inf % vs FastHenry, tolerance 5 %") == (
        "a: field solve vs FastHenry not computed, tolerance 5 %")
    assert local_gate_reason("a: ΔL moves inf % of L_2D(W) under h_W to h_W / 2, tolerance 3 %") == (
        "a: ΔL's change under h_W to h_W / 2 not computed, tolerance 3 %")
    assert local_gate_reason("mean |error| nan % over the 9 two_pad cases, tolerance 8 %") == (
        "mean |error| not computed over the 9 two_pad cases, tolerance 8 %")
    kept = "local_kria_c115: a required case of the two_pad correction is not recorded"
    assert local_gate_reason(kept) == kept
    assert local_gate_reason("a: corrected 2D +12.5 % vs FastHenry, tolerance 15 %") == (
        "a: corrected 2D +12.5 % vs FastHenry, tolerance 15 %")


def test_report_local_gate_reason_of_the_shipped_record(demo_board, demo_spec_2d, demo_dc, demo_pdn_2d):
    """The shipped local_cases.json (both kinds recorded False, Task 7): the report's line gives both kinds not passed,
    with their own reasons, and no "inf"."""
    from emsolver.pdn.plane.local import correct

    rows = [dict(p) for p in demo_pdn_2d.ports]
    rows[0] = {**rows[0], "local_h": 0.0, "local": "not corrected: x"}
    sec = _section(render_report(demo_board, "demo", demo_spec_2d, demo_dc, replace(demo_pdn_2d, ports=rows), NOW),
                   "Plane model")
    line = sec[sec.index("<th>Local field solve validation</th>"):].split("</tr>", 1)[0]
    assert "multi-pin parts: not passed, so not corrected (" in line and "two-pad parts: not passed" in line
    assert escape(correct.local_validated("two_pad")[1]) in line
    assert "not computed" in line and "inf" not in line


def test_report_decap_table_with_no_conductive_path(demo_board, demo_spec_2d, demo_dc, demo_pdn_2d):
    """A row with l_eff_h None (network.effectiveness: no conductive path to the load in the plane model) reads "-" in
    the L_eff column, its title says why, and it sorts after every part with a loop; the text says what "-" means."""
    r = demo_pdn_2d
    first = min(r.effectiveness, key=lambda e: e["l_eff_h"])["ref"]
    bad = replace(r, effectiveness=[dict(e, l_eff_h=None) if e["ref"] == first else e for e in r.effectiveness])
    sec = _section(render_report(demo_board, "demo", demo_spec_2d, demo_dc, bad, NOW), "Plane model")
    rows = sorted((e for e in bad.effectiveness if e["l_eff_h"] is not None), key=lambda e: e["l_eff_h"])
    at = [sec.index(f">{e['ref']}</td>") for e in rows]
    assert at == sorted(at) and sec.index(f">{first}</td>") > at[-1]  # last
    row = sec[sec.index(f">{first}</td>"):].split("</tr>", 1)[0]
    assert '<td class="n"><span title="no conductive path to the load in the plane model">-</span></td>' in row
    assert ("L_eff -: the part has no conductive path to U1 in the plane model (it couples to it only through the "
            "plane capacitance)") in sec


def _fw_dict(r, mode="full", stale=False, passed=False, used=None):
    """A PdnResult.fullwave record as run_pdn_plane writes it: the full-wave set the curve from 20 MHz to 200 MHz."""
    n = len(r.f)
    lo, hi = int(np.searchsorted(r.f, 20e6)), int(np.searchsorted(r.f, 200e6))
    used = (mode == "full" and not stale) if used is None else used
    src = ["2d"] * lo + ["fullwave"] * (hi - lo) + ["2d"] * (n - hi) if used else None
    cmp = None if stale else {
        "peaks": [[3.61e8, 3.55e8, -0.0166]], "max_db": 2.6, "at_hz": 1.2e8, "passed": passed, "band": [2e7, 1e9],
        "worst": "Z_in at U1", "peak_tol": 0.03, "db_tol": 2.0,
        "causes": ["edge fringing on a small plane (about 2.1 % capacitance)", "mounting closed forms (...)",
                   "conductor loss (the full-wave copper is lossless)", "mesh"]}
    return {"key": "ab" * 32, "mode": mode, "stale": stale, "used": used, "f_lo": 2e7, "f_top": 1e9, "r_t": 0.5,
            "ports": ["C10", "U1"], "runs": 2 if mode == "full" else 1, "cells": 4_100_000, "rung_down": True,
            "validated": [True, "full-wave cases 6 pass"], "comparison": cmp, "source": src, "notes": []}


def test_report_fullwave_section_names_the_sources(demo_board, demo_spec_2d, demo_dc, demo_pdn_2d):
    """Spec §7.2, §7.3: with a full-wave result the report has a Full-wave check section (mode, runs, mesh, f_lo, the
    comparison and its verdict, the causes) and names which engine set each part of the sign-off curve."""
    r = replace(demo_pdn_2d, fullwave=_fw_dict(demo_pdn_2d))
    html = render_report(demo_board, "demo", demo_spec_2d, demo_dc, r, NOW)
    assert html.count("<h2>Full-wave check</h2>") == 1
    sec = _section(html, "Full-wave check")
    lo, hi = int(np.searchsorted(r.f, 20e6)), int(np.searchsorted(r.f, 200e6))
    assert "full check" in sec and "2 runs" in sec and "4,100,000 cells" in sec and eng(2e7, "Hz") in sec
    assert "DISAGREE" in sec and "2.6 dB" in sec and eng(1.2e8, "Hz") in sec and "-1.66 %" in sec
    assert sec.index("edge fringing") < sec.index("mounting closed forms") < sec.index("mesh")
    parts = [f"2D plane model {eng(r.f[0], 'Hz')} – {eng(r.f[lo - 1], 'Hz')}",
             f"full-wave {eng(r.f[lo], 'Hz')} – {eng(r.f[hi - 1], 'Hz')}",
             f"2D plane model {eng(r.f[hi], 'Hz')} – {eng(r.f[-1], 'Hz')}"]
    at = [sec.index(escape(p)) for p in parts]
    assert at == sorted(at)
    assert "<h2>Full-wave check</h2>" not in render_report(demo_board, "demo", demo_spec_2d, demo_dc, demo_pdn_2d, NOW)


def test_report_fullwave_lists_the_2d_agreement_per_preset(demo_board, demo_spec_2d, demo_dc, demo_pdn_2d,
                                                          monkeypatch):
    """R20.15: the 2D model's agreement with full-wave (validation case 7) is a known limit, listed per preset in the
    full-wave section, one line per case: resonance, |Z|, within / outside the limits."""
    from emsolver import report as rep

    def rows(preset):
        slot = {"case": "7_slot", "passed": False, "resonance_pct": -3.37, "max_db": 1.43, "peak_tol": 0.03,
                "db_tol": 2.0, "unpartnered": False}
        return [{**slot, "case": "7_lshape", "passed": True, "resonance_pct": -1.71, "max_db": 1.04}, slot]

    monkeypatch.setattr(rep, "fullwave_agreement", rows)
    r = replace(demo_pdn_2d, fullwave=_fw_dict(demo_pdn_2d))
    sec = _section(render_report(demo_board, "demo", demo_spec_2d, demo_dc, r, NOW), "Full-wave check")
    order = [sec.index(f"{p}: 2D vs full-wave on the slotted plane") for p in ("fine", "standard", "fast")]
    assert order == sorted(order)
    for preset in ("fast", "standard", "fine"):
        assert f"{preset}: 2D vs full-wave on the slotted plane: resonance -3.4 %, |Z| 1.43 dB, outside the 3 % / 2 dB limits" in sec
        assert f"{preset}: 2D vs full-wave on the L-shaped plane: resonance -1.7 %, |Z| 1.04 dB, within the 3 % / 2 dB limits" in sec


def test_report_fullwave_quick_and_stale(demo_board, demo_spec_2d, demo_dc, demo_pdn_2d):
    """A quick check only: the 2D model signs off, the report says so and to run the full check; a stale result is
    shown as stale and not used."""
    quick = _section(render_report(demo_board, "demo", demo_spec_2d, demo_dc,
                                   replace(demo_pdn_2d, fullwave=_fw_dict(demo_pdn_2d, mode="quick")), NOW),
                     "Full-wave check")
    assert "quick check" in quick and "2D plane model signs off" in quick and "full check" in quick
    stale = _section(render_report(demo_board, "demo", demo_spec_2d, demo_dc,
                                   replace(demo_pdn_2d, fullwave=_fw_dict(demo_pdn_2d, stale=True)), NOW),
                     "Full-wave check")
    assert "STALE" in stale and "not used" in stale and "DISAGREE" not in stale
