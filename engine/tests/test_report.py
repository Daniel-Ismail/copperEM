import re
import struct
import zlib
from dataclasses import replace

import numpy as np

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
