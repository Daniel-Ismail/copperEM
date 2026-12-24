"""Validation cases 5 and 5b (spec §8), the two-via pair cases (ruling R11.1), and the plane model's run-time gate
plane_model_validated() (pdn/plane/validated.py; rulings P5, R11.3).

Reference: FastHenry 3.0.1 3D solves at 100 MHz (tools/fasthenry: build, geometry, closure, mesh), the values in
engine/src/emsolver/pdn/mount_l_cases.json. The 2D side is the plane model's own chain on a board drawn like the
FastHenry geometry (validated.composite_board, bga_board): find_cavities, find_ports, port_branches (near closure),
build_system, z_vias_direct (full Z'), z_board; L = Im(Z_port) / w at 100 MHz.

Case 5, physical copper (ruling R20.5, the gate's): FastHenry on each footprint's copper as it is on the board
("phys_cases": the real pads and gap, round-ended escapes, via pads, barrels; make_cases.py inp_phys, independent of
the plane model's drawing), the six decap cases below tied ("<case>_phys_tied") and closed in the near plane
("<case>_phys_near", the branch network alone), and the demo's C10, C30, U1 and U3 closed in the near plane; then
validation case 7's 0402 and the via-in-pad term's fit set and held-out set (Task 20d fix round 1, ruling R20.11: the
term is empirical, each case pinned at its measured error); the 2D side validated.phys_l on phys_board, the same
copper as a board. Every case within 20 %.

R11.11's composite. The six decap cases (0402 pads 1.0 mm apart, 0.25 mm escapes, 0.3 mm drill, thin and thick stacks,
10 x 6 mm planes, 0.8 mm antipads) in their barrel-tied variant ("tied_cases", "<case>_tied", ruling R11.11): the far
closure drawn as for the BGA fields, the near plane's net (GND) via(s) continued through the cavity and tied to a solid
far plane at the barrel, the port at the top (across a cut at the middle of the body strip). The 2D side is the
decap's pad port with a zero-impedance short across the cavity at each GND via (a via node of the GND barrel's radius
at the JSON's derived "far_ties_xy", its column shorted: Z_vv - Z_vs Z_ss^-1 Z_sv), so the plane model's port L is
branch (pads, body, escapes, vias to the near plate) + the near plate's barrel segment + the cavity's loop from the
rail via to the GND via. Drawn as the plane model draws them (body and pad strips): no longer case 5's gate since
R20.5, still checked here, every case within 20 %. The spec-6.4 entries ("cases": the far closure a point contact on
the far plane, beside an antipad round the continued GND via) gate the closed-form mounting L only (test_mount_l.py).

Case 5b, multi-pin. A 2 x 2 and a 4 x 4 rail/GND checkerboard via-in-pad field ("multi_pin_cases": 1.0 mm pitch,
0.3 mm drill, thin stack, 10 x 10 mm planes), and the 2 x 2 with dogbone escapes (ruling R11.9: round 0.5 mm pads,
each escaping 0.5 mm diagonally on a 0.2 mm trace to its via), the rail pads tied and the GND pads tied (the port of a
multi-pin part, §4.2), every GND via shorted across the cavity at its barrel (FastHenry ties each to the far plane
there). The multi-pin branch network with its mutuals, and with the dogbone its escapes and pad runs; 20 %.

Pair cases (R11.1, the independent check of the close-pair proximity term of the near-field correction). A via pair in
a 10 x 10 mm plane pair, barrels r = 0.15 mm, s / r = 2.5 and 5 ("pair_cases"); the return via shorts both plates,
the port via comes up through an antipad in the near plate. 2D: two via nodes on the same 10 x 10 mm cavity,
z_vias_direct with the return column shorted, plus the near plate's barrel segment mu0 t / (2 pi) ln(r_antipad / r)
(the Port.plate_l formula). At s / r = 2.5 the antipad is 0.35 mm across, not 0.8 mm (make_cases.pair_geometry: the
return barrel would lie inside a 0.8 mm antipad). Every h of case 2's set {s/4, s/2, s, 2s} (<= 1 mm) within 5 %.
Measured: pair_5 +0.1 ... +0.4 %; pair_2p5 -8.9 ... -9.6 %, a miss, marked xfail (strict) with the numbers.

The gate (P5, R11.3): plane_model_validated() runs reduced versions of cases 1-5b, 8 and 9a against
engine/src/emsolver/pdn/plane_cases.json (written by validation/make_plane_cases.py from the references of this
suite) and the FastHenry values, cached per process, under 10 s; any failure or error is (False, "case <n>: ...").
"""

from __future__ import annotations

import importlib.util
import json
import math
import time
from pathlib import Path

import make_plane_cases
import numpy as np
import pytest

from emsolver.pdn import mounting
from emsolver.pdn.mounting import _in_pad_m, _pad_mount, load_cases
from emsolver.pdn.plane import validated
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.ports import find_ports
from emsolver.pdn.plane.validated import (
    bga_l,
    composite_l,
    pair_l,
    plane_model_validated,
)
from emsolver.project import RailSpec

DOC = load_cases()
DECAPS = {c["geometry"]["name"]: c for c in DOC[validated.TIED_SECTION]}
PHYS = {c["geometry"]["name"]: c for c in DOC[validated.PHYS_SECTION]}
D2_REQUIRED = tuple(f"{name}_tied" for name in mounting.REQUIRED_CASES)  # R11.11's own-drawing references
BGAS = {c["geometry"]["name"]: c for c in DOC["multi_pin_cases"]}
PAIRS = {c["geometry"]["name"]: c for c in DOC["pair_cases"]}
TOL_MOUNT = 0.20  # spec §8 cases 5, 5b
TOL_PAIR = 0.05  # ruling R11.1 (the thin-wire form would read +32 % at s / r = 2.5)
H, H2 = 1e-3, 0.5e-3  # auto_h on these boards (the 5 x barrel radius floor is under 1 mm), and h / 2
MAKE_CASES = Path(__file__).resolve().parents[1] / "tools" / "fasthenry" / "make_cases.py"


def _err(l_2d: float, case: dict) -> float:
    return l_2d / case["reference_h"] - 1


@pytest.mark.parametrize("name", sorted(PHYS))
def test_physical_copper_cases(name):
    """Case 5 (R20.5): every physical-copper FastHenry reference (the Task 11 footprints tied and closed in the near
    plane, the demo's C10, C30, U1 and U3 closed in the near plane) within 20 %; the tied ones at h and h / 2 (and
    h -> h / 2 < 3 %), the near ones are the branch network alone (no plane solve)."""
    case = PHYS[name]
    if case["geometry"]["closure"] == "tied":
        l_h, l_2d = validated.phys_l(case, H), validated.phys_l(case, H2)
        assert abs(l_h / l_2d - 1) < 0.03
    else:
        l_2d = validated.phys_l(case)
    assert abs(_err(l_2d, case)) <= TOL_MOUNT, (name, l_2d, case["reference_h"])


ESCAPED_TIED = ("short_escape_phys_tied", "long_escape_phys_tied", "short_escape_thick_phys_tied")
TOL_ESCAPE = 0.03  # the h -> h / 2 bound above: FastHenry's own copper, one via per pad (Task 20d item 1)


@pytest.mark.parametrize("name", ESCAPED_TIED)
def test_escaped_tied_cases_with_the_antipad_escape(name):
    """Task 20d item 1: an escaped via's run over its near-plate antipad returns on the plates beyond, not the near
    plate (ports.py, Port.plate_l). With it the single-via escaped tied cases read within 3 % of FastHenry (before:
    short_escape -6.1 %, long_escape -1.8 %, short_escape_thick -0.9 %)."""
    case = PHYS[name]
    l_2d = validated.phys_l(case, H)
    assert abs(_err(l_2d, case)) <= TOL_ESCAPE, (name, l_2d, case["reference_h"])


def test_two_vias_escaped_tied_case_closer():
    """Task 20d item 1 on the two-via footprint (two escapes per pad into two vias): -9.4 % before, the escape term
    on each via brings it inside 8 %; the rest is reported (task-20d-report.md)."""
    case = PHYS["two_vias_short_escape_phys_tied"]
    assert abs(_err(validated.phys_l(case, H), case)) <= 0.08


# Task 20d fix round 1 (ruling R20.11): the via-in-pad term (ports.py, Port.plate_l) is empirical, fitted on the
# cavity parts (tied less near) of the fit set below; the held-out cases were declared before the fit and never scored
# in it (validation/README.md, "The via-in-pad term"). A case run tied only shares case 7's near deck.
VIP_FIT = ("via_in_pad_phys", "via_in_pad_thick_phys", "case7_0402", "case7_0402_cavity0p4", "case7_0402_depth0p05",
           "case7_0402_depth0p2", "case7_0402_pads0p35")
VIP_HELD_OUT = ("case7_0402_antipad1p0", "case7_0402_cavity0p1", "case7_0402_drill0p3", "case7_0402_half_in_pad",
                "case7_0402_abutting", "via_in_pad_0603", "case7_0402_ramp", "via_tangent_0603")
VIP_TIED_ONLY = ("case7_0402_cavity0p4", "case7_0402_antipad1p0", "case7_0402_cavity0p1")  # near deck: case 7's own
TOL_CAVITY_PART = 0.03
PIN_SLACK = 0.01  # a regression pin: the measured error, + 1 point


def _vip_entries(name: str) -> list[str]:
    return [f"{name}_tied"] + ([] if name in VIP_TIED_ONLY else [f"{name}_near"])


def _closures(name: str) -> tuple[dict, dict]:
    return PHYS[f"{name}_tied"], PHYS["case7_0402_near" if name in VIP_TIED_ONLY else f"{name}_near"]


def _cavity_part_err(name: str) -> float:
    tied, near = _closures(name)
    part_2d = validated.phys_l(tied, H2) - validated.phys_l(near)
    return part_2d / (tied["reference_h"] - near["reference_h"]) - 1


# The measured errors (2D at h / 2, as case 5), each pinned to within 1 point. The fit set's cavity parts:
VIP_FIT_PART_ERR = {"via_in_pad_phys": -0.0162, "via_in_pad_thick_phys": 0.0117, "case7_0402": 0.0067,
                    "case7_0402_cavity0p4": 0.0093, "case7_0402_depth0p05": 0.0124, "case7_0402_depth0p2": -0.0080,
                    "case7_0402_pads0p35": -0.0034}


@pytest.mark.parametrize("name", VIP_FIT)
def test_via_in_pad_fit_set_cavity_part(name):
    """The fit set's cavity parts: each pinned at its error after the fit, and within 3 % (before Task 20d:
    via_in_pad -20.7 %, via_in_pad_thick -2.7 %, case7_0402 -12.6 %)."""
    err = _cavity_part_err(name)
    assert abs(err) <= min(TOL_CAVITY_PART, abs(VIP_FIT_PART_ERR[name]) + PIN_SLACK), (name, err)


# the tied totals that enter board Z (R20.11):
VIP_TIED_ERR = {"via_in_pad_phys_tied": 0.0497, "case7_0402_tied": -0.0064}


@pytest.mark.parametrize("name", sorted(VIP_TIED_ERR))
def test_via_in_pad_tied_totals_pinned(name):
    """via_in_pad and case 7's 0402 tied (FastHenry 375.4 pH; openEMS on case 7 reads 373.9): the fitted term enters
    board Z through these, so their totals are pinned too."""
    case = PHYS[name]
    err = _err(validated.phys_l(case, H2), case)
    assert abs(err) <= abs(VIP_TIED_ERR[name]) + PIN_SLACK, (name, err)


# the held-out cases: every phys entry (the near ones are the branch network alone: this term is not in them), and
# each cavity part. The final review's fix wave (I2, M20d.13) added two, declared before the escape width's hand-over
# at the tangency was chosen: case 7's 0402 with its vias in the strip term's ramp (e = 0.25 mm, r_pad < e < r_a) and
# an 0603 with each via's pad tangent to its pad (e = r_pad = 0.3 mm; before the hand-over -15.6 % tied, -24.5 %
# near). The hand-over moved half_in_pad (tied -6.55 %, near -10.69 % before) and abutting (-8.94 %, -13.57 %).
VIP_HELD_OUT_ERR = {"case7_0402_antipad1p0_tied": -0.0172, "case7_0402_cavity0p1_tied": -0.0223,
                    "case7_0402_drill0p3_tied": 0.0797, "case7_0402_drill0p3_near": 0.1483,
                    "case7_0402_half_in_pad_tied": -0.0590, "case7_0402_half_in_pad_near": -0.0945,
                    "case7_0402_abutting_tied": -0.0464, "case7_0402_abutting_near": -0.0569,
                    "via_in_pad_0603_tied": -0.0431, "via_in_pad_0603_near": -0.1101,
                    "case7_0402_ramp_tied": -0.0453, "case7_0402_ramp_near": -0.0499,
                    "via_tangent_0603_tied": -0.0580, "via_tangent_0603_near": -0.0670}
VIP_HELD_OUT_PART_ERR = {"case7_0402_antipad1p0": -0.0132, "case7_0402_cavity0p1": -0.0223,
                         "case7_0402_drill0p3": 0.0223, "case7_0402_half_in_pad": -0.0202,
                         "case7_0402_abutting": -0.0339, "via_in_pad_0603": 0.0115, "case7_0402_ramp": -0.0395,
                         "via_tangent_0603": -0.0469}


@pytest.mark.parametrize("name", sorted(VIP_HELD_OUT_ERR))
def test_via_in_pad_held_out_cases(name):
    """The held-out cases (never scored in the fit): each pinned at its measured error and inside case 5's 20 %."""
    case = PHYS[name]
    l_2d = validated.phys_l(case, H2) if case["geometry"]["closure"] == "tied" else validated.phys_l(case)
    err = _err(l_2d, case)
    assert abs(err) <= min(TOL_MOUNT, abs(VIP_HELD_OUT_ERR[name]) + PIN_SLACK), (name, err)


@pytest.mark.parametrize("name", VIP_HELD_OUT)
def test_via_in_pad_held_out_cavity_parts(name):
    """The held-out cavity parts (tied less near; the near deck case 7's own where only the tied one is run)."""
    err = _cavity_part_err(name)
    assert abs(err) <= min(TOL_MOUNT, abs(VIP_HELD_OUT_PART_ERR[name]) + PIN_SLACK), (name, err)


def test_via_in_pad_sets_disjoint_and_pinned():
    """The two sets share no case, each is committed, and every held-out entry is pinned."""
    assert not set(VIP_FIT) & set(VIP_HELD_OUT)
    assert all(e in PHYS for name in VIP_FIT + VIP_HELD_OUT for e in _vip_entries(name))
    assert sorted(e for name in VIP_HELD_OUT for e in _vip_entries(name)) == sorted(VIP_HELD_OUT_ERR)
    assert sorted(VIP_FIT_PART_ERR) == sorted(VIP_FIT) and sorted(VIP_HELD_OUT_PART_ERR) == sorted(VIP_HELD_OUT)


def _plate_l_moved(x_mm: float) -> float:
    """Port.plate_l of case 7's 0402 rail via (tied) moved to x_mm (the pad is -0.75 .. -0.25 mm): in the pad, then
    out of it on a 0.25 mm track from the pad edge."""
    geo = json.loads(json.dumps(PHYS["case7_0402_tied"]["geometry"]))
    geo["vias"][0][1] = x_mm
    if x_mm < -0.75:
        geo["tracks"] = [["rail", -0.75, 0.0, x_mm, 0.0, 0.25]]
    board = validated.phys_board({"geometry": geo})
    cavities, _ = find_cavities(board, "VDD", "GND", fringing=False)
    ports, _, _ = find_ports(board, RailSpec("VDD", 1.0, "", []), cavities, ["C1"])
    (port,) = ports
    return port.plate_l[0]


def test_strip_term_continuous_on_the_case7_footprint():
    """Task 20d fix round 1, item 1: the via-in-pad term and the escape term are one function of the escape e. Case
    7's rail via moved in 50 um steps from its pad centre to 0.55 mm out of the pad (r_pad 0.2 mm, r_a 0.325 mm): no
    step of the near plate's port L above 5 pH."""
    pl = [_plate_l_moved(-0.5 - 0.05 * k) for k in range(17)]
    steps = np.abs(np.diff(pl))
    assert steps.max() <= 5e-12, steps


def _moved(name: str, x_mm: float) -> dict:
    """Case `name` (case 7's 0402) with its rail via moved to x_mm: in the pad, then out of it on a 0.25 mm track
    from the pad edge (as _plate_l_moved)."""
    case = json.loads(json.dumps(PHYS[name]))
    geo = case["geometry"]
    geo["vias"][0][1] = x_mm
    geo["tracks"] = [["rail", -0.75, 0.0, x_mm, 0.0, 0.25]] if x_mm < -0.75 else []
    return case


@pytest.mark.parametrize("name", ["case7_0402_tied", "case7_0402_near"])
def test_port_l_continuous_on_the_case7_footprint(name):
    """Final review I2 (M20d.15): the whole port L, not only the strip term, is continuous as case 7's rail via moves
    out of its pad in 50 um steps (centre to 0.55 mm out; its pad tangent to the pad at e = r_pad = 0.2 mm): the tied
    total at h = 1 mm and the near closure (the branch network alone). The loop grows by 6-15 pH per step, so a step
    shows as a 50 um change above both of its neighbours': none by more than 5 pH (before: the escape's width went
    from the pad's to the track's at the tangency, +26 pH above the neighbours)."""
    l = np.array([validated.phys_l(_moved(name, -0.5 - 0.05 * k), H) for k in range(17)])
    steps = np.diff(l)
    above = steps[1:-1] - np.maximum(steps[:-2], steps[2:])
    assert (steps >= -1e-18).all() and above.max() <= 5e-12, (steps * 1e12).round(2)


def test_physical_copper_cases_cover_the_footprints():
    """The physical-copper set (R20.5) is every Task 11 footprint tied and near, the demo's four, validation case 7's
    0402 tied and near (Task 20d), then the via-in-pad term's fit-set variants and its held-out cases (fix round 1),
    the gate's required ones among them."""
    spec_64 = [c["geometry"]["name"] for c in DOC["cases"]]
    want = [f"{n}_phys_{closure}" for closure in ("tied", "near") for n in spec_64]
    want += [f"demo_{ref}_near" for ref in ("C10", "C30", "U1", "U3")] + ["case7_0402_tied", "case7_0402_near"]
    variants = [n for n in VIP_FIT if n.startswith("case7_0402_")] + list(VIP_HELD_OUT)
    want += [e for name in variants for e in _vip_entries(name)]
    assert list(PHYS) == want
    assert set(validated.REQUIRED_PHYS) <= set(PHYS)


@pytest.mark.parametrize("name", D2_REQUIRED)
def test_composite_required_cases(name):
    """The required (tied) cases' plane-model port L within 20 % of FastHenry, at h and h / 2 (and h -> h / 2 < 3 %)."""
    case = DECAPS[name]
    assert case["geometry"]["vias_per_pad"] == 1
    l_h, l_h2 = composite_l(case, H), composite_l(case, H2)
    assert abs(l_h / l_h2 - 1) < 0.03
    assert abs(_err(l_h2, case)) <= TOL_MOUNT, (name, l_h2, case["reference_h"])


def test_composite_all_cases_reported():
    """All six (tied) decap cases are computed by the plane model (finite, > 0) and, reported here, each within 20 %."""
    assert set(D2_REQUIRED) <= set(DECAPS) and len(DECAPS) == 6
    rows = {name: _err(composite_l(case, H2), case) for name, case in DECAPS.items()}
    assert all(math.isfinite(e) and e > -1 for e in rows.values()), rows
    assert max(abs(e) for e in rows.values()) <= TOL_MOUNT, rows


def test_tied_cases_are_the_decap_cases():
    """Each tied case (R11.11) is a spec-6.4 decap case's geometry with only its name and closure changed, and the 2D
    harness shorts the cavity at that case's GND via(s): far_ties_xy (make_cases.py's frame) on composite_board's GND
    via centres."""
    spec_64 = {c["geometry"]["name"]: c for c in DOC["cases"]}
    assert [f"{name}_tied" for name in spec_64] == list(DECAPS)
    for name, case in spec_64.items():
        tied = DECAPS[f"{name}_tied"]["geometry"]
        assert tied["closure"] == "tied"
        assert {k: v for k, v in tied.items() if k not in ("name", "closure")} == \
            {k: v for k, v in case["geometry"].items() if k != "name"}
        board = validated.composite_board(tied)
        gnd = sorted(v.center for v in board.vias if v.net == "GND")
        ties = sorted((validated.DECAP_CENTRE[0] + x * 1e-3, validated.DECAP_CENTRE[1] + y * 1e-3)
                      for x, y in DECAPS[f"{name}_tied"]["derived"]["far_ties_xy"])
        assert len(ties) == len(gnd) == case["geometry"]["vias_per_pad"]
        np.testing.assert_allclose(ties, gnd, rtol=0, atol=1e-12)


def test_composite_l_refuses_a_point_contact_case():
    """composite_l draws the barrel-tied closure only: a spec-6.4 entry (far_contact_xy) is refused, not compared."""
    with pytest.raises(ValueError, match="not a barrel-tied case"):
        composite_l(DOC["cases"][0], H)


@pytest.mark.parametrize("name", validated.REQUIRED_BGAS)
def test_bga_fields(name):
    """The multi-pin port's L (rail pads tied, GND pads tied) within 20 % of FastHenry at h and h / 2."""
    case = BGAS[name]
    n = case["geometry"]["n"]
    assert len(case["derived"]["vias"]) == n * n
    l_h, l_h2 = bga_l(case, H), bga_l(case, H2)
    assert abs(l_h / l_h2 - 1) < 0.03
    assert abs(_err(l_h2, case)) <= TOL_MOUNT, (name, l_h2, case["reference_h"])


def test_dogbone_has_escapes_and_pad_runs():
    """bga_2x2_dogbone's board (R11.9) puts the branch network's escape and pad-run terms in its L: every pad reaches
    one via, its own, over a 0.5 mm escape at the 0.2 mm trace width after a 0.25 mm run in the pad."""
    case = BGAS["bga_2x2_dogbone"]
    board = validated.bga_board(case)
    assert len(board.pads) == len(board.vias) == len(board.tracks) == 4
    for pad, via in zip(board.pads, board.vias):
        m, why = _pad_mount(board, pad, pad, "F.Cu", "In2.Cu" if pad.net == "VDD" else "In1.Cu", group_max=None)
        assert m is not None, why
        assert [board.vias[k] for k in m.vias] == [via]
        assert m.escape_m == pytest.approx(0.5e-3, rel=1e-3) and m.escape_width_m == pytest.approx(0.2e-3)
        assert _in_pad_m(m) == pytest.approx(0.25e-3, rel=1e-3)


def _make_cases():
    spec = importlib.util.spec_from_file_location("fasthenry_make_cases", MAKE_CASES)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_fasthenry_cases_json_no_drift():
    """mount_l_cases.json holds every case tools/fasthenry/make_cases.py defines, with its geometry and the "derived"
    entries (the far-closure contact, the tied cases' far-plane ties, the BGA pads and vias, the pair geometry)
    make_cases.py computes now (the harnesses here and in the gate read them), and the committed FastHenry inputs are
    what it writes now: the spec-6.4 cases' inputs and entries unchanged by the tied variants (R11.11). A deck in
    make_cases.PENDING (defined, its input committed, its FastHenry reference not recorded yet: plate-field-solve
    plan Task 2) has no entry yet, but its committed input is checked all the same; so does a deck in
    make_cases.SUPERSEDED (ruling R4.17: replaced by a conforming deck, never run, its definition and input kept)."""
    mc = _make_cases()
    pending = set(mc.PENDING) | {name for name, _ in mc.SUPERSEDED}
    assert pending <= {c["name"] for _, defs in mc.SECTIONS for c in defs}
    for key, defs in mc.SECTIONS:
        shipped = {c["geometry"]["name"]: c for c in DOC.get(key, [])}
        assert list(shipped) == [c["name"] for c in defs if c["name"] not in pending], key
        for c in defs:
            inp = f"tools/fasthenry/cases/{c['name']}.inp"
            assert (MAKE_CASES.parents[2] / inp).read_text() == mc.case_inp(mc.full(c), mc.MESH_MM, None), c["name"]
            if c["name"] in pending:
                continue
            entry = shipped[c["name"]]
            assert entry["geometry"] == mc._plain(mc.full(c))
            assert entry["derived"] == mc._plain(mc.derived(mc.full(c)))
            assert entry["inp"] == inp


DEMO_NET = {"+0V85_CORE": "rail", "GND": "ret"}


def test_demo_footprints_are_the_demo_copper():
    """make_cases.py's DEMO_FOOTPRINTS (the FastHenry physical-copper drawing of the demo's C10, C30, U1, U3) are the
    demo board's copper: the part's rail and GND pads, and every rail and GND track and via on F.Cu in the case's
    window, as listed; an "other" pad is one of the part's pads on another net."""
    from emsolver.io.kicad import load_kicad_pcb

    mc = _make_cases()
    board = load_kicad_pcb(MAKE_CASES.parents[2] / "examples" / "demo" / "demo.kicad_pcb")
    mm = lambda xy: [round(v * 1e3, 6) for v in xy]
    for ref, fp in mc.DEMO_FOOTPRINTS.items():
        x0, y0, x1, y1 = fp["window_mm"]

        def inside(xy, x0=x0, y0=y0, x1=x1, y1=y1):
            return x0 <= xy[0] <= x1 and y0 <= xy[1] <= y1

        pads = sorted([DEMO_NET[p.net], p.shape, *mm(p.center), *mm(p.size), p.roundrect_ratio]
                      for p in board.pads if p.ref == ref and p.net in DEMO_NET)
        assert pads == sorted(p for p in fp["pads"] if p[0] != "other"), ref
        others = [["other", p.shape, *mm(p.center), *mm(p.size), p.roundrect_ratio]
                  for p in board.pads if p.ref == ref and p.net not in DEMO_NET]
        assert all(p in others for p in fp["pads"] if p[0] == "other"), ref
        tracks = sorted([DEMO_NET[t.net], *mm(t.start), *mm(t.end), round(t.width * 1e3, 6)] for t in board.tracks
                        if t.layer == "F.Cu" and t.net in DEMO_NET and (inside(mm(t.start)) or inside(mm(t.end))))
        assert tracks == sorted(fp["tracks"]), ref
        vias = sorted([DEMO_NET[v.net], *mm(v.center), round(v.drill * 1e3, 6), round(v.diameter * 1e3, 6)]
                      for v in board.vias if v.net in DEMO_NET and inside(mm(v.center)))
        assert vias == sorted(fp["vias"]), ref


# A measured miss, reported, the tolerance kept: at s / r = 2.5 the plane model reads 8.9-9.6 % below FastHenry
# (30.50-30.74 pH against 33.75 pH), and FastHenry's own barrel discretisation is not converged there (8 -> 32 strips
# per barrel: +5 to +8 % on a 2.5 mm plane, tools/fasthenry/README.md), which widens the gap. strict: the mark has to
# come off when the case passes.
PAIR_2P5_MISS = pytest.mark.xfail(strict=True, reason="R11.1 pair_2p5: 2D 9-10 % below FastHenry (5 % allowed)")


@pytest.mark.parametrize("name", [pytest.param("pair_2p5", marks=PAIR_2P5_MISS), "pair_5"])
def test_via_pair_vs_fasthenry(name):
    """The plane model's via-pair loop (lattice + near-field correction, its proximity term) plus the near plate's
    barrel segment within 5 % of FastHenry at every h of case 2's set (R11.1)."""
    case = PAIRS[name]
    s = case["derived"]["s_mm"] * 1e-3
    assert s / (case["derived"]["r_mm"] * 1e-3) == pytest.approx(case["geometry"]["s_over_r"])
    errors = {h: _err(pair_l(case, h), case) for h in sorted({min(x, 1e-3) for x in (s / 4, s / 2, s, 2 * s)})}
    assert max(abs(e) for e in errors.values()) <= TOL_PAIR, (name, errors, case["reference_h"])


def test_plane_model_validated_true():
    """The gate passes on the shipped model and references, and runs in under 10 s in a fresh cache (P5)."""
    plane_model_validated.cache_clear()
    t0 = time.perf_counter()
    ok, why = plane_model_validated()
    elapsed = time.perf_counter() - t0
    assert ok and why.startswith("cases 1, 2, 3, 4, 4b, 5, 5b, 8, 9a within"), why  # 9 is paths_validated's (R5.3)
    assert elapsed < 10.0, elapsed
    t1 = time.perf_counter()
    assert plane_model_validated() == (ok, why)  # cached per process
    assert time.perf_counter() - t1 < 0.01


def test_gate_fails_closed_on_exception(monkeypatch):
    """Any case raising makes the gate (False, "case <name>: ...") naming the case, never an exception."""
    def boom(_refs):
        raise RuntimeError("solver blew up")

    monkeypatch.setitem(validated.CASES, "3", boom)
    plane_model_validated.cache_clear()
    try:
        ok, why = plane_model_validated()
    finally:
        monkeypatch.undo()
        plane_model_validated.cache_clear()
    assert not ok and why.startswith("case 3:") and "RuntimeError" in why and "solver blew up" in why


def test_gate_fails_closed_on_a_missed_tolerance(monkeypatch):
    """A case outside its tolerance makes the gate False with the case named and the numbers."""
    monkeypatch.setitem(validated.CASES, "5b", lambda _refs: (0.25, "bga_4x4: 2D 14.6 pH vs reference 11.7 pH"))
    plane_model_validated.cache_clear()
    try:
        ok, why = plane_model_validated()
    finally:
        monkeypatch.undo()
        plane_model_validated.cache_clear()
    assert not ok and why.startswith("case 5b:") and "25" in why and "20 %" in why


def test_gate_tolerances_fixed_in_code():
    """The gate's tolerances equal this suite's (spec §8; case 9 the copper-path plan's, test_path_cases.py): the
    reduced cases use no looser one; the FastHenry cases it requires."""
    assert validated.TOL == {"1": 0.01, "2": 0.03, "3": 0.02, "4": 0.03, "4b": 0.15, "5": 0.20, "5b": 0.20,
                             "8": 0.01, "9": 0.15, "9a": 0.15}
    assert validated.TOL_MEAN == {"9": 0.08}  # case 9's mean |error|, as test_path_cases.py's TOL_MEAN
    assert validated.REQUIRED_PATHS == (  # Task 5 step 3, controller addition 5 and ruling R8.9 (the mixed port)
        *(f"path_strip_w{w}_h{h}" for w in ("0.2", "0.5", "2") for h in ("0.1", "0.2", "0.4")), "path_pour_4via",
        "path_two_decaps", "path_bridge_split_plane", "path_both_nets", "path_mixed_gnd_trace")
    assert validated.REQUIRED_PHYS == (*(f"{name}_phys_{closure}" for closure in ("tied", "near")
                                         for name in mounting.REQUIRED_CASES),
                                       "demo_C10_near", "demo_C30_near", "demo_U1_near", "demo_U3_near")  # R20.5
    assert validated.REQUIRED_BGAS == ("bga_2x2", "bga_4x4", "bga_2x2_dogbone")  # R11.9: escapes and pad runs gated


def test_plane_cases_json_no_drift():
    """plane_cases.json (the gate's references) is what make_plane_cases.py computes now from this suite's references,
    for the gate's geometry (R11.3); the generator also checks the gate's hand-made cases 3 and 4 against the suite's
    boards and every gate frequency against the references' resonances."""
    fresh = make_plane_cases.references()["cases"]
    shipped = json.loads(make_plane_cases.JSON_PATH.read_text())["cases"]
    assert fresh.keys() == shipped.keys() == {"1", "3", "4", "4b", "8"}
    for name, entry in fresh.items():
        assert json.loads(json.dumps(entry["geometry"])) == shipped[name]["geometry"] == \
            json.loads(json.dumps(validated.CASE_GEOMETRY[name]))
        assert entry.keys() == shipped[name].keys()
        for key, val in entry.items():
            if key != "geometry":
                np.testing.assert_allclose(np.array(val, dtype=float), np.array(shipped[name][key], dtype=float),
                                           rtol=1e-9, atol=0, err_msg=f"case {name} {key}")
