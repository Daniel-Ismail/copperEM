import dataclasses
import io
import json
import math
from pathlib import Path

import numpy as np
import pytest
from emsolver import rpc
from emsolver.constants import C0, EPS0
from emsolver.io.kicad import load_kicad_pcb
from emsolver.pdn import (
    CavityPlane,
    Decap,
    Vrm,
    decap_detect,
    detect_decaps,
    parse_value,
    plane_capacitance,
    run_pdn,
    z_cavity,
    z_decap,
)
from emsolver.pdn.decap_detect import (
    ESL_BY_PKG,
    MOUNTING_L,
    decaps_with_mounting,
    mount_dicts,
)
from emsolver.pdn.plane.run import GUARD_TOL
from emsolver.pdn.run import PEAK_RTOL, find_plane
from emsolver.pipeline import apply_decap_overrides
from emsolver.project import load_project
from golden import RECAPTURE, Tol, assert_same_numbers, write_golden

ROOT = Path(__file__).resolve().parents[2]
DEMO_B = load_kicad_pcb(ROOT / "examples" / "demo" / "demo.kicad_pcb")
p_center_off_axis = CavityPlane(0.093, 0.034, 75e-6, 4.2, 0.02, (0.2 * 0.093, 0.3 * 0.034), 4e-3)


def test_series_resonance_and_esr():  # validation case: exact
    d = Decap("c", 1, 100e-9, 0.03, 0.5e-9, 1.0, "user", True)
    f0 = 1 / (2 * math.pi * math.sqrt(100e-9 * 0.5e-9))
    assert abs(z_decap(d, np.array([f0]))[0]) == pytest.approx(0.03, rel=1e-9)


def test_bank_of_n_divides_impedance():
    one = Decap("c", 1, 1e-6, 0.01, 0.6e-9, 1.0, "user", True)
    four = Decap("c", 4, 1e-6, 0.01, 0.6e-9, 1.0, "user", True)
    f = np.logspace(5, 9, 11)
    assert np.allclose(z_decap(four, f), z_decap(one, f) / 4, rtol=1e-12)


def test_plane_capacitance():  # validation case 4a, 1 %
    assert plane_capacitance(p_center_off_axis) == pytest.approx(EPS0 * 4.2 * 0.093 * 0.034 / 75e-6, rel=1e-2)


def test_first_cavity_resonance():  # validation case 4b, 2 %
    f = np.linspace(600e6, 1000e6, 4001)
    z = np.abs(z_cavity(p_center_off_axis, f))
    assert f[np.argmax(z)] == pytest.approx(C0 / (2 * 0.093 * math.sqrt(4.2)), rel=2e-2)


def test_cavity_is_inductive_below_first_mode():
    f = np.array([10e6, 20e6])
    z = z_cavity(p_center_off_axis, f)
    assert np.all(z.imag > 0) and z[1].imag / z[0].imag == pytest.approx(2.0, rel=0.02)


def test_value_parsing():
    vals = [parse_value(s) for s in ["100nF", "22uF", "4u7", "1µF", "0.1uF/16V", "10p", "2.2uF 25V"]]
    assert vals == pytest.approx([100e-9, 22e-6, 4.7e-6, 1e-6, 0.1e-6, 10e-12, 2.2e-6])
    assert parse_value("DNP") is None


def test_value_parsing_of_library_style_values():
    """Libraries that name the part in its value, as C_<value>_<package> (Antmicro's, the Kria K26 devboard's)."""
    vals = [parse_value(s) for s in ["C_100n_0402", "C_47u_0805", "C_4u7_0402", "C_10n_0402", "C_470n_0402", "C_1u", "C_10u_25V_0603"]]
    assert vals == pytest.approx([100e-9, 47e-6, 4.7e-6, 10e-9, 470e-9, 1e-6, 10e-6])
    for s in ["C_0402", "C_", "R_10k_0402", "L_2u2_6.1A_XEL4030", "C_DNP_0402"]:
        assert parse_value(s) is None, s


def test_detect_decaps_groups_demo():
    groups = {d.name: d for d in detect_decaps(DEMO_B, "+0V85_CORE")}
    assert set(groups) == {"C30 group 100nF 0201", "C10 group 22uF 0603"}
    g = groups["C30 group 100nF 0201"]
    assert g.n == 4 and g.c == pytest.approx(100e-9) and g.esl == pytest.approx(0.25e-9 + 0.3e-9)
    assert g.source == "default" and not g.confirmed


def test_find_plane_demo():
    p, warn = find_plane(DEMO_B, "+0V85_CORE", "GND", "U1")
    assert (p.a, p.b) == pytest.approx((93e-3, 34e-3), rel=1e-6)
    assert p.d == pytest.approx(75e-6) and p.eps_r == pytest.approx(4.2)
    assert not any("irregular" in w for w in warn)


def test_target_and_band():
    r = run_pdn(DEMO_B, "+0V85_CORE", "GND", "U1", detect_decaps(DEMO_B, "+0V85_CORE"), Vrm(0.6e-3, 15e-9, "user"),
                0.85, 0.03, 3.0, 1e8)
    assert r.z_target == pytest.approx(0.85 * 0.03 / 3.0)
    assert np.all(r.z_lo <= r.z + 1e-15) and np.all(r.z <= r.z_hi + 1e-15)
    assert set(r.unconfirmed) == {"C30 group 100nF 0201", "C10 group 22uF 0603"}
    assert r.markers["M2"][0] == pytest.approx(1e8)
    assert r.markers["M3"][0] == pytest.approx(C0 / (2 * 93e-3 * math.sqrt(4.2)), rel=1e-6)
    m1 = r.markers["M1"]
    assert m1 is not None and m1[1] > r.z_target and m1[0] <= 1e8


def test_no_plane_warns_and_still_solves():
    r = run_pdn(DEMO_B, "SW_CORE", "GND", "U3", [], Vrm(1e-3, 10e-9, "user"), 0.85, 0.03, 1.0, 1e8)
    assert any("no plane" in w for w in r.warnings) and r.markers["M3"] is None
    assert np.isfinite(r.z).all()


def test_port_without_pad_on_net_is_a_setup_error():
    from emsolver.dc import DcSetupError

    with pytest.raises(DcSetupError, match=r"port U1 has no pad on net 'SW_CORE'"):
        run_pdn(DEMO_B, "SW_CORE", "GND", "U1", [], Vrm(1e-3, 10e-9, "user"), 0.85, 0.03, 1.0, 1e8)
    with pytest.raises(DcSetupError, match=r"net 'GDN' not found on the board; did you mean GND"):
        run_pdn(DEMO_B, "SW_CORE", "GDN", "U3", [], Vrm(1e-3, 10e-9, "user"), 0.85, 0.03, 1.0, 1e8)


def test_m1_is_the_worst_point_of_the_first_band_over_target():
    args = (DEMO_B, "+0V85_CORE", "GND", "U1", detect_decaps(DEMO_B, "+0V85_CORE"), Vrm(0.6e-3, 15e-9, "user"),
            0.85, 0.03, 3.0, 1e8)
    m1 = run_pdn(*args).markers["M1"]
    dense = run_pdn(*args, f=np.logspace(5, 9, 40001))  # reference: 10000 points per decade
    over = dense.z > dense.z_target
    i0 = int(np.argmax(over))
    i1 = i0 + int(np.argmin(over[i0:]))  # first point back under the target
    k = i0 + int(np.argmax(dense.z[i0:i1]))
    assert m1[0] == pytest.approx(dense.f[k], rel=1e-3) and m1[1] == pytest.approx(dense.z[k], rel=1e-4)
    assert m1[1] < dense.z[(dense.f <= 1e8)].max()  # not the worst point overall: the first band's


# ---- split ESL: body + computed mounting L (spec 6.4; switch computed_mount_l) ---------------------------------
PDN_GOLDEN = ROOT / "engine" / "tests" / "data" / "demo_pdn_switch_off.golden.json"  # the legacy model's
PDN_2D_GOLDEN = ROOT / "engine" / "tests" / "data" / "demo_pdn_2d.golden.json"  # the plane model's (plan Task 15)
# How the 2D golden compares, per field (golden.Tol; a field not named here is closed form: 1e-9 as every golden).
# Closed form, 1e-9: f, f_max, z_target, legacy_z, decaps, z_elem, mounts, ports, effectiveness.dist_mm, quality.h_mm
# and h2_mm. The plane model's numbers come from a modal sweep (ARPACK, seeded) and dense solves whose last digits
# follow the BLAS/LAPACK build and its thread count: probed against this golden, 4 BLAS threads moved dz_removed_ohm
# by 1.1e-7 relative and the rest by at most 1e-10, other ARPACK start vectors moved them by 1e-10 or less. So 1e-6
# relative, a thousand times what was seen and far below a change of the physics; dz_removed_ohm, a difference of two
# |Z| at M1 (its error follows |Z|, not itself), with a floor of 1e-6 of its field's largest value. markers are [f,
# |Z|] records: f and |Z| each have their own floor. The run's diagnostics are bounded or compared loosely: guard_err
# within the guard's tolerance (GUARD_TOL), delta to 1 %, peak_shift within 2 x PEAK_RTOL absolute (the refinement's
# frequency step: a peak landing one step over is noise, M15.11). Ints, bools and strings exactly.
PLANE_NUM = Tol(rtol=1e-6)
PDN_2D_TOL = {"z": PLANE_NUM, "z_lo": PLANE_NUM, "z_hi": PLANE_NUM, "share": PLANE_NUM, "other_loads": PLANE_NUM,
              "effectiveness": PLANE_NUM, "dist_mm": Tol(), "dz_removed_ohm": Tol(rtol=1e-6, floor=1e-6),
              "markers": Tol(rtol=1e-6, record=True), "f_hz": PLANE_NUM,  # findings: a marker's frequency
              "guard_err": Tol(at_most=GUARD_TOL), "delta": Tol(rtol=1e-2),
              "peak_shift": Tol(rtol=0.0, atol=2 * PEAK_RTOL)}
DEMO_P =load_project(ROOT / "examples" / "demo" / "demo.project.toml")
NET = "+0V85_CORE"


def _spec(**kw):
    return dataclasses.replace(DEMO_P.rails[0], **kw)


def _split(spec=None, board=DEMO_B):
    spec = spec or _spec(computed_mount_l=True)
    return decaps_with_mounting(board, spec, apply_decap_overrides(detect_decaps(board, NET), spec.decap_overrides))


def _esl_body_on_every_group(rail: dict) -> dict:
    """The rail with a body-ESL override (esl_body_h) on each detected group: ignored with the switch off."""
    ov = [dict(o, esl_body_h=0.2e-9) for o in rail.get("decap", [])]
    ov.append({"name": "C30 group 100nF 0201", "esl_body_h": 0.15e-9, "source": "datasheet"})
    return dict(rail, decap=ov)


@pytest.mark.parametrize("variant", ["as saved", "esl_body_h given"])
def test_switch_off_pdn_bit_identical(variant):
    """Golden captured from the engine at main (615ba81, recaptured when main was merged into view3d) for
    examples/demo (see the fixture's _source), on the legacy model (plane_model "cavity", whose switch this is: the
    plane model computes the mounting whatever it says). With the switch off a body-ESL override (esl_body_h) changes
    nothing."""
    golden = json.loads(PDN_GOLDEN.read_text())
    assert {"share", "z_elem"} <= set(golden)
    s = rpc.Server(io.StringIO())
    try:
        p = s.m_project_open({"path": str(ROOT / "examples" / "demo" / "demo.project.toml")})
        rail = dict(p["rails"][0], plane_model="cavity")
        assert "computed_mount_l" not in rail  # an old project: switch off
        if variant == "esl_body_h given":
            rail = _esl_body_on_every_group(rail)
        r = json.loads(json.dumps(s.m_pdn_run({"board_id": p["board"]["board_id"], "rail": rail}),
                                  default=rpc._json_default))
    finally:
        s.pool.shutdown(wait=True)
        s.job_pool.shutdown(wait=True)
        s.return_pool.shutdown(wait=True)
    for d in r["decaps"]:  # the split's wire fields are empty with the switch off
        assert d.pop("esl_body") is None and d.pop("mounts") == []
    assert r["mounts"] == []
    for k in golden:
        if not k.startswith("_"):
            assert_same_numbers(r[k], golden[k], k)


def test_pdn_run_2d_golden():
    """The demo rail as saved (plane_model absent: the plane model) via rpc pdn.run, against the golden recaptured on
    the plane model (plan Task 15; before/after in docs/superpowers/plans/2026-12-18-pdn-plane-solver-goldens.md),
    each field to its own tolerance (PDN_2D_TOL). quality.solve_s, a wall time, is left out.
    EMSOLVER_RECAPTURE_GOLDENS=1 writes it again (golden.RECAPTURE)."""
    s = rpc.Server(io.StringIO())
    try:
        p = s.m_project_open({"path": str(ROOT / "examples" / "demo" / "demo.project.toml")})
        rail = p["rails"][0]
        assert rail["plane_model"] == "2d" and p["plane_model_defaulted"] == ["+0V85_CORE"]
        r = json.loads(json.dumps(s.m_pdn_run({"board_id": p["board"]["board_id"], "rail": rail}),
                                  default=rpc._json_default))
    finally:
        s.pool.shutdown(wait=True)
        s.job_pool.shutdown(wait=True)
        s.return_pool.shutdown(wait=True)
    assert r["model"] == "2d" and r["quality"].pop("solve_s") > 0
    if RECAPTURE:
        write_golden(PDN_2D_GOLDEN, r, "engine on pdn-planes at plan Task 15 (rpc: PDN jobs, plane-model fields), "
                     "examples/demo/demo.project.toml rail 0 as saved (plane_model absent: \"2d\"), via rpc pdn.run; "
                     "quality.solve_s (a wall time) left out")
    golden = json.loads(PDN_2D_GOLDEN.read_text())
    assert set(golden) == set(r) | {"_source"}
    assert_same_numbers(r, {k: v for k, v in golden.items() if k != "_source"}, tol=PDN_2D_TOL)


# Each demo rail's verdict before the local correction existed: run at commit 16a14d1 (the base this work branched
# from) with that commit's own code, report.assess on run_rail's results.
DEMO_BASE_VERDICTS = {"demo": {"+0V85_CORE": "FAIL"}, "demo-kicad10": {"+0V85_CORE": "FAIL"}}


@pytest.mark.parametrize("demo", ["demo", "demo-kicad10"])
def test_demo_has_no_port_in_the_local_correction_set(demo):
    """Design 2026-12-23-plate-field-solve §9, §10 (plan Task 8): neither demo board has a port in the local
    correction's set (paths.local_ports with the two-pad switch on), so the correction can move nothing there: no row
    has `local`, no warning names the local field solve, and [pdn] local_two_pad off reads the same, bit for bit. The
    2D golden, captured before the correction existed, still holds (test_pdn_run_2d_golden). Each rail's verdict is
    DEMO_BASE_VERDICTS', with the switch on and off: none goes from FAIL or NOT SIGNED OFF to PASS."""
    from emsolver.pdn.plane import paths
    from emsolver.pdn.plane import run as pr
    from emsolver.pdn.plane.cavities import find_cavities
    from emsolver.pdn.plane.ports import find_ports
    from emsolver.pipeline import pdn_models, run_pdn_rail, run_rail
    from emsolver.report import assess

    project = load_project(ROOT / "examples" / demo / "demo.project.toml")
    board = load_kicad_pcb(project.board_path)
    assert {spec.net for spec in project.rails} == set(DEMO_BASE_VERDICTS[demo])
    for spec in project.rails:
        assert spec.plane_model == "2d" and spec.local_two_pad
        decaps, _, _, _ = pdn_models(board, spec)
        cavities, _ = find_cavities(board, spec.net, spec.ref_net)
        ports, stitches, notes = find_ports(board, spec, cavities, [ref for d in decaps for ref in d.refs])
        ports, *_ = pr._paths(board, spec, cavities, ports, stitches, notes)
        assert paths.local_ports(board, spec, cavities, ports, two_pad=True) == {}, spec.net
        dc, on = run_rail(board, spec)
        off = run_pdn_rail(board, dataclasses.replace(spec, local_two_pad=False))
        base = DEMO_BASE_VERDICTS[demo][spec.net]
        for r in (on, off):
            word = assess(board, spec, dc, r, project.overrides)[2]
            assert not (base in ("FAIL", "NOT SIGNED OFF") and word == "PASS"), (spec.net, base, word)
            assert word == base, (spec.net, base, word)
        assert on.model == "2d" and not any("local" in p for p in on.ports)
        assert not [w for w in on.warnings if "local field solve" in w]
        for k in ("f", "z", "z_lo", "z_hi"):
            assert np.array_equal(getattr(on, k), getattr(off, k)), k
        assert on.ports == off.ports and list(on.warnings) == list(off.warnings) and on.markers == off.markers


def _scaled(x, s):
    """x with every float in it times s."""
    if isinstance(x, dict):
        return {k: _scaled(v, s) for k, v in x.items()}
    if isinstance(x, list):
        return [_scaled(v, s) for v in x]
    return x * s if isinstance(x, float) else x


def _changed(golden: dict, where: tuple, rel: float) -> dict:
    """A copy of golden with the field (or the value) at `where` scaled by 1 + rel."""
    got = json.loads(json.dumps(golden))
    *outer, last = where
    box = got
    for k in outer:
        box = box[k]
    box[last] = _scaled(box[last], 1 + rel)
    assert got != golden  # it holds floats: it moved
    return got


@pytest.mark.parametrize("where,rel,passes", [
    # the plane model's numbers: another BLAS/ARPACK build's last digits pass, a change of the physics does not
    (("z",), 1e-7, True), (("z",), 1e-4, False), (("z_hi",), -1e-7, True), (("z_lo",), 1e-4, False),
    (("share",), 1e-7, True), (("share",), 1e-4, False), (("effectiveness", 0, "share"), 1e-7, True),
    (("effectiveness", 1, "l_eff_h"), 1e-7, True), (("effectiveness", 3, "dz_removed_ohm"), 1e-7, True),
    (("effectiveness", 0, "l_eff_h"), 1e-4, False), (("effectiveness", 2, "share"), 1e-4, False),
    (("effectiveness", 2, "dz_removed_ohm"), 1e-6, True), (("effectiveness", 2, "dz_removed_ohm"), 1e-3, False),
    (("markers",), 1e-7, True), (("markers", "M3", 0), 1e-4, False),
    (("markers", "M3", 1), 1e-4, False),  # M3's |Z| by its own floor, not by M3's frequency (1e-6 of it: 711 Ω)
    (("findings", 0, "f_hz"), 1e-7, True),
    # closed form: 1e-9, as every golden
    (("legacy_z",), 1e-7, False), (("f",), 1e-7, False), (("z_elem",), 1e-7, False), (("decaps",), 1e-7, False),
    (("mounts",), 1e-7, False), (("ports", 3, "at_mm"), 1e-7, False), (("effectiveness", 0, "dist_mm"), 1e-7, False),
    (("quality", "h_mm"), 1e-7, False),
    # the run's diagnostics: delta to 1 %, peak_shift within 2 x PEAK_RTOL (below), guard_err only bounded (below)
    (("quality", "delta"), 1e-3, True), (("quality", "delta"), 0.05, False), (("quality", "peak_shift"), 1e-3, True),
    (("quality", "guard_err"), 100.0, True),
])
def test_2d_golden_tolerances(where, rel, passes):
    """PDN_2D_TOL on the 2D golden itself, one field (or one value of it) scaled by 1 + rel."""
    want = json.loads(PDN_2D_GOLDEN.read_text())
    del want["_source"]
    got = _changed(want, where, rel)
    if passes:
        assert_same_numbers(got, want, tol=PDN_2D_TOL)
    else:
        with pytest.raises(AssertionError):
            assert_same_numbers(got, want, tol=PDN_2D_TOL)


@pytest.mark.parametrize("steps,passes", [(0.0, True), (1.5, True), (-1.5, True), (1.99, True), (2.5, False),
                                          (-2.5, False)])
def test_2d_golden_peak_shift_within_two_refinement_steps(steps, passes):
    """quality.peak_shift is compared with an absolute bound of 2 x PEAK_RTOL (M15.11): the golden-section refinement
    stops at a PEAK_RTOL frequency step, so a peak may land one step over on another BLAS build; more is a change."""
    want = json.loads(PDN_2D_GOLDEN.read_text())
    del want["_source"]
    got = json.loads(json.dumps(want))
    got["quality"]["peak_shift"] = want["quality"]["peak_shift"] + steps * PEAK_RTOL
    if passes:
        assert_same_numbers(got, want, tol=PDN_2D_TOL)
    else:
        with pytest.raises(AssertionError):
            assert_same_numbers(got, want, tol=PDN_2D_TOL)


@pytest.mark.parametrize("value,passes", [(0.0, True), (GUARD_TOL, True), (GUARD_TOL * 1.001, False),
                                          (float("nan"), False), (None, False)])
def test_2d_golden_guard_err_is_bounded(value, passes):
    """quality.guard_err is the guard's own measure: within GUARD_TOL whatever the golden holds."""
    want = json.loads(PDN_2D_GOLDEN.read_text())
    del want["_source"]
    got = json.loads(json.dumps(want))
    got["quality"]["guard_err"] = value
    if passes:
        assert_same_numbers(got, want, tol=PDN_2D_TOL)
    else:
        with pytest.raises(AssertionError):
            assert_same_numbers(got, want, tol=PDN_2D_TOL)


def test_switch_off_leaves_decaps_untouched():
    spec = _spec()
    decaps = apply_decap_overrides(detect_decaps(DEMO_B, NET), spec.decap_overrides)
    assert decaps_with_mounting(DEMO_B, spec, decaps) == (decaps, [], [])


def test_parallel_parts_equal_identical_when_same_l():
    f = np.logspace(5, 9, 41)
    old = Decap("c", 4, 100e-9, 0.02, 0.25e-9 + 0.3e-9, 0.9, "default", False)
    new = dataclasses.replace(old, esl_body=0.25e-9, mounts=(0.3e-9,) * 4)
    for es, ds in ((1.0, 1.0), (0.8, 1.1), (1.2, 0.8)):
        assert np.allclose(z_decap(new, f, es, ds), z_decap(old, f, es, ds), rtol=1e-12, atol=0)


def test_parallel_parts_with_different_l_are_summed_exactly():
    f = np.logspace(5, 9, 41)
    d = Decap("c", 2, 100e-9, 0.02, 0.0, 1.0, "default", False, ("C1", "C2"), esl_body=0.25e-9,
              mounts=(0.3e-9, 0.9e-9))
    one = [Decap("c", 1, 100e-9, 0.02, 0.25e-9 + m, 1.0, "default", False) for m in d.mounts]
    want = 1 / (1 / z_decap(one[0], f) + 1 / z_decap(one[1], f))
    assert np.allclose(z_decap(d, f), want, rtol=1e-12, atol=0)
    with pytest.raises(ValueError, match="mounts"):
        z_decap(dataclasses.replace(d, n=3), f)


def test_split_on_demo_uses_body_plus_computed_mount():
    decaps, mounts, warnings = _split()
    by = {d.name: d for d in decaps}
    g = by["C30 group 100nF 0201"]
    assert g.esl_body == ESL_BY_PKG["0201"] and len(g.mounts) == g.n == 4
    ms = {m["ref"]: m for m in mounts}
    assert set(ms) == {"C10", "C11", "C30", "C31", "C32", "C33"}
    assert g.mounts == tuple(ms[r]["mount_h"] for r in g.refs)
    assert all(m["error"] is None and m["used_in_pdn"] and 0 < m["mount_h"] < 2e-9 for m in mounts)
    assert all(m["group"] in by for m in mounts)
    c30 = ms["C30"]
    assert c30["mount_h"] == pytest.approx(c30["surface_h"] + c30["via_h"])
    assert c30["dominant"] in ("escape length", "via count", "depth") and "Novak" in c30["formula"]
    assert len(c30["path_mm"]["rail"]) >= 2 and len(c30["path_mm"]["ret"]) >= 2
    assert all(len(p) == 3 for p in c30["path_mm"]["rail"])
    # body is the package table (an unconfirmed default); mount confirmed while validation passes
    assert "esl" not in g.unconfirmed_fields and "esl_body" in g.unconfirmed_fields
    assert "mount" not in g.unconfirmed_fields and not g.confirmed
    c10 = by["C10 group 22uF 0603"]  # override gives only ESR and derate (confirmed): keeps the computed mount
    assert c10.unconfirmed_fields == ("esl_body",) and len(c10.mounts) == 2
    assert warnings == []


def test_split_effective_esl_is_the_parallel_value():
    decaps, _, _ = _split()
    for d in decaps:
        ls = [d.esl_body + m for m in d.mounts]
        assert d.esl == pytest.approx(len(ls) / sum(1 / x for x in ls), rel=1e-12)


def test_override_total_esl_wins():
    ov = [*DEMO_P.rails[0].decap_overrides,
          {"name": "C30 group 100nF 0201", "esl_h": 0.45e-9, "source": "datasheet"}]
    decaps, mounts, _ = _split(_spec(computed_mount_l=True, decap_overrides=ov))
    g = {d.name: d for d in decaps}["C30 group 100nF 0201"]
    assert g.mounts == () and g.esl == 0.45e-9 and "esl" not in g.unconfirmed_fields
    assert "mount" not in g.unconfirmed_fields and "esl_body" not in g.unconfirmed_fields
    c30 = [m for m in mounts if m["group"] == g.name]
    assert len(c30) == 4 and all(not m["used_in_pdn"] and m["mount_h"] > 0 for m in c30)  # shown for comparison
    assert all(m["used_in_pdn"] for m in mounts if m["group"] != g.name)


def test_mount_unconfirmed_when_validation_fails(monkeypatch):
    monkeypatch.setattr(decap_detect, "mount_l_validated", lambda: (False, "case x: model 412 pH vs reference 310 pH"))
    decaps, _, warnings = _split()
    assert all("mount" in d.unconfirmed_fields and not d.confirmed for d in decaps)
    assert any("412 pH" in w for w in warnings)


def _without_zones(board, net):
    return dataclasses.replace(board, zones=[z for z in board.zones if z.net != net])


def test_no_plane_pair_falls_back_with_warning():
    b = _without_zones(DEMO_B, NET)
    decaps, mounts, warnings = _split(board=b)
    assert all(m["error"] == "no plane pair for this rail" and m["mount_h"] is None and not m["used_in_pdn"]
               for m in mounts)
    assert all(d.mounts == (MOUNTING_L,) * d.n and "mount" in d.unconfirmed_fields for d in decaps)
    assert len(warnings) == 1 and "no plane pair" in warnings[0] and "300 pH" in warnings[0]
    # the flat default is today's total: the curve is unchanged
    f = np.logspace(5, 9, 41)
    for new, old in zip(decaps, apply_decap_overrides(detect_decaps(b, NET), DEMO_P.rails[0].decap_overrides)):
        assert np.allclose(z_decap(new, f), z_decap(old, f), rtol=1e-12, atol=0)


def test_coincident_rail_and_return_vias_fall_back(monkeypatch):
    real = decap_detect.mount_geometry

    def shorted(board, ref, *a):
        g, why = real(board, ref, *a)
        if ref != "C31":
            return g, why
        return dataclasses.replace(g, ret=dataclasses.replace(g.ret, targets_m=g.rail.targets_m[:1],
                                                               escapes_m=g.rail.escapes_m[:1],
                                                               vias=g.rail.vias[:1], holes=())), None

    monkeypatch.setattr(decap_detect, "mount_geometry", shorted)
    decaps, mounts, warnings = _split()
    m = {x["ref"]: x for x in mounts}["C31"]
    assert m["error"] == "rail and return vias coincide (short?)" and m["mount_h"] is None
    g = {d.name: d for d in decaps}["C30 group 100nF 0201"]
    assert g.mounts[g.refs.index("C31")] == MOUNTING_L and "mount" in g.unconfirmed_fields
    assert any("C31" in w and "coincide" in w for w in warnings)


def test_mount_dicts_without_the_switch():
    """view3d.scene computes the mounts for display regardless of the switch (ruling P3)."""
    ms = mount_dicts(DEMO_B, NET, "GND", detect_decaps(DEMO_B, NET))
    assert [m["ref"] for m in ms] == ["C10", "C11", "C30", "C31", "C32", "C33"]
    assert all(not m["used_in_pdn"] and m["mount_h"] > 0 for m in ms)


def test_pdn_run_reports_mounts_with_the_switch_on():
    decaps, mounts, warnings = _split()
    r = run_pdn(DEMO_B, NET, "GND", "U1", decaps, Vrm(0.5e-3, 0.8e-9, "user"), 0.85, 0.03, 3.0, 1e8,
                mounts=mounts, mount_warnings=warnings)
    assert r.mounts == mounts and r.mount_validated[0] is True
    assert r.plane_layers == ("In2.Cu", "In1.Cu") and r.plane_adjacent is True


# ---- body-ESL override esl_body_h (controller ruling R7) ----------------------------------------------------------
C30 = "C30 group 100nF 0201"


def _with(*extra):
    return _spec(computed_mount_l=True, decap_overrides=[*DEMO_P.rails[0].decap_overrides, *extra])


def test_body_override_and_validated_mounts_confirm_the_group():
    body = {"name": C30, "esl_body_h": 0.18e-9, "esr_ohm": 0.025, "derate": 0.9, "source": "datasheet"}
    c10 = {**DEMO_P.rails[0].decap_overrides[0], "esl_body_h": 0.35e-9}
    decaps, mounts, warnings = _split(_spec(computed_mount_l=True, decap_overrides=[c10, body]))
    by = {d.name: d for d in decaps}
    for name, b in ((C30, 0.18e-9), ("C10 group 22uF 0603", 0.35e-9)):
        g = by[name]
        assert g.esl_body == b and len(g.mounts) == g.n
        assert g.unconfirmed_fields == () and g.confirmed is True
    assert warnings == [] and all(m["used_in_pdn"] for m in mounts)
    r = run_pdn(DEMO_B, NET, "GND", "U1", decaps, Vrm(0.5e-3, 0.8e-9, "user"), 0.85, 0.03, 3.0, 1e8,
                mounts=mounts, mount_warnings=warnings)
    assert r.unconfirmed == []  # nothing pending


def test_body_override_with_an_unconfirmed_source_stays_pending():
    decaps, _, _ = _split(_with({"name": C30, "esl_body_h": 0.18e-9, "source": "ai_extracted", "confirmed": False}))
    g = {d.name: d for d in decaps}[C30]
    assert g.esl_body == 0.18e-9 and "esl_body" in g.unconfirmed_fields and not g.confirmed


def test_body_override_but_mount_validation_fails_leaves_mount_pending(monkeypatch):
    monkeypatch.setattr(decap_detect, "mount_l_validated", lambda: (False, "case x: model 412 pH vs reference 310 pH"))
    body = {"name": C30, "esl_body_h": 0.18e-9, "esr_ohm": 0.025, "derate": 0.9, "source": "datasheet"}
    decaps, _, _ = _split(_with(body))
    g = {d.name: d for d in decaps}[C30]
    assert g.unconfirmed_fields == ("mount",) and not g.confirmed


def test_total_esl_wins_over_body_override():
    decaps, mounts, _ = _split(_with({"name": C30, "esl_h": 0.45e-9, "esl_body_h": 0.18e-9, "source": "datasheet"}))
    g = {d.name: d for d in decaps}[C30]
    assert g.esl == 0.45e-9 and g.mounts == () and g.esl_body is None
    assert all(not m["used_in_pdn"] for m in mounts if m["group"] == C30)


def test_count_override_marks_records_as_the_group_mean():
    decaps, mounts, warnings = _split(_with({"name": C30, "n": 6}))
    g = {d.name: d for d in decaps}[C30]
    assert g.n == 6 and len(set(g.mounts)) == 1
    mine = [m for m in mounts if m["group"] == C30]
    assert len(mine) == 4 and all(m["used_in_pdn"] is True and m["mean_of_group"] is True for m in mine)
    assert all("mean_of_group" not in m for m in mounts if m["group"] != C30)
    assert any("mean mounting L" in w for w in warnings)


def test_overlapping_barrels_coincide():
    """Rail and return barrels that overlap (centres closer than r_a + r_b) are a short, not a tiny loop."""
    from types import SimpleNamespace as NS

    r = 0.15e-3
    g = NS(rail=NS(targets_m=((0.0, 0.0, r),)), ret=NS(targets_m=((1.5 * r, 0.0, r),)))
    assert decap_detect._coincide(g)
    g.ret.targets_m = ((2.1 * r, 0.0, r),)
    assert not decap_detect._coincide(g)
