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
from emsolver.pdn.run import find_plane
from emsolver.pipeline import apply_decap_overrides
from emsolver.project import load_project
from golden import RECAPTURE, assert_same_numbers, write_golden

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
DEMO_P = load_project(ROOT / "examples" / "demo" / "demo.project.toml")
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
    the plane model (plan Task 15; before/after in docs/superpowers/plans/2026-12-18-pdn-plane-solver-goldens.md).
    quality.solve_s, a wall time, is left out. EMSOLVER_RECAPTURE_GOLDENS=1 writes it again (golden.RECAPTURE)."""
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
    for k in r:
        assert_same_numbers(r[k], golden[k], k)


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
