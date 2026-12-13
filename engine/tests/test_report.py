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
    return verdict(dc_findings(board, spec, dc) + pdn_findings(spec, pdn), dc, pdn, status)


def test_demo_verdict_is_fail(demo_board, demo_spec, demo_dc, demo_pdn):
    word, reason = _verdict(demo_board, demo_spec, demo_dc, demo_pdn, "validated")
    assert word == "FAIL" and reason


def test_verdict_never_passes_with_anything_unconfirmed_or_unvalidated(demo_board, demo_spec, demo_dc, demo_pdn):
    # a clean DC and PDN result: the only thing left to block PASS is confirmation / validation
    pdn = replace(demo_pdn, z=np.full_like(demo_pdn.z, 1e-4), z_lo=np.full_like(demo_pdn.z, 1e-4),
                  z_hi=np.full_like(demo_pdn.z, 1e-4), markers={"M1": None, "M2": (demo_pdn.f_max, 1e-4), "M3": None},
                  unconfirmed=[], decaps=[replace(d, confirmed=True, unconfirmed_fields=()) for d in demo_pdn.decaps])
    dc = replace(demo_dc, passed=True)
    assert verdict([], dc, pdn, "validated") == ("PASS", verdict([], dc, pdn, "validated")[1])
    w, why = verdict([], dc, pdn, "unvalidated: input: default stackup")
    assert w == "NOT SIGNED OFF" and "unvalidated" in why.lower()
    w, why = verdict([], dc, replace(pdn, unconfirmed=["C30 group"]), "validated")
    assert w == "NOT SIGNED OFF" and "pending confirmation" in why.lower()
    w, why = verdict([], replace(dc, passed=None), pdn, "validated")
    assert w == "NOT SIGNED OFF"
    w, _ = verdict([], replace(dc, passed=False), pdn, "validated")
    assert w == "FAIL"
