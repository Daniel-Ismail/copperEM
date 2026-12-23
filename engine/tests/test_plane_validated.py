"""plane_model_validated() and paths_validated() fail closed (pdn/plane/validated.py): an unreadable reference file,
references for another geometry or not finite, a missing required FastHenry case, a case that raises or misses its
tolerance all give (False, "case <n>: ...") or name the file. plane_model_validated runs cases 1-8 and 9a (every
run), paths_validated case 9 alone (a run with path islands or bridges; ruling R5.3). The cases themselves are stubbed
here (they run for real in validation/test_plane_mount.py and validation/test_plane_paths.py); the file and the
FastHenry cases are the shipped ones unless a test changes them."""

from __future__ import annotations

import copy
import json
import math

import pytest
from emsolver.pdn import mounting
from emsolver.pdn.plane import validated
from emsolver.pdn.plane.validated import (
    CASE_ORDER,
    PATH_CASE_ORDER,
    paths_validated,
    plane_model_validated,
)


def _clear() -> None:
    plane_model_validated.cache_clear()
    paths_validated.cache_clear()


@pytest.fixture
def stubbed(monkeypatch):
    """Every case of both gates stubbed to pass (error 0), the gates' caches cleared before and after."""
    for name in (*CASE_ORDER, *PATH_CASE_ORDER):
        monkeypatch.setitem(validated.CASES, name, lambda _refs: (0.0, "stub"))
    _clear()
    yield monkeypatch
    monkeypatch.undo()
    _clear()


def test_stubbed_cases_pass(stubbed):
    ok, why = plane_model_validated()
    assert ok and why.startswith("cases 1, 2, 3, 4, 4b, 5, 5b, 8, 9a within tolerance")
    ok, why = paths_validated()
    assert ok and why.startswith("case 9 within tolerance")


def test_the_gate_splits_cases_1_to_8_from_case_9():
    """Ruling R5.3: plane_model_validated (every run) holds cases 1-8 and 9a (the pad on its plate, which a run uses
    with or without path islands); case 9, the copper-path cases, is paths_validated's alone (a run waits on it only
    when it has path islands or bridges)."""
    assert CASE_ORDER == ("1", "2", "3", "4", "4b", "5", "5b", "8", "9a")
    assert PATH_CASE_ORDER == ("9",)
    assert set(validated.CASES) == {*CASE_ORDER, *PATH_CASE_ORDER}


def test_plane_gate_does_not_run_case_9(stubbed):
    """A failing (or raising) case 9 leaves plane_model_validated True: it never runs case 9; paths_validated fails."""
    calls = []

    def boom(_refs):
        calls.append(1)
        raise RuntimeError("path case blew up")

    stubbed.setitem(validated.CASES, "9", boom)
    ok, why = plane_model_validated()
    assert ok and why.split(" within")[0] == "cases 1, 2, 3, 4, 4b, 5, 5b, 8, 9a" and not calls
    ok, why = paths_validated()
    assert not ok and why == "case 9: not computable (RuntimeError: path case blew up)" and calls == [1]


def test_path_gate_runs_case_9_alone(stubbed):
    """paths_validated runs case 9 and nothing else: cases 1-8 raising, or plane_cases.json unreadable (cases 1-8's
    references), leave it True while plane_model_validated fails."""
    def boom(_refs):
        raise RuntimeError("plane case blew up")

    for name in CASE_ORDER:
        stubbed.setitem(validated.CASES, name, boom)
    stubbed.setattr(validated, "CASES_FILE", "no_such_plane_cases.json")
    assert not plane_model_validated()[0]
    ok, why = paths_validated()
    assert ok and why.startswith("case 9 within tolerance"), why


def test_path_gate_cached_per_process(stubbed):
    """paths_validated computes case 9 once per process (functools.cache, as plane_model_validated)."""
    calls = []
    stubbed.setitem(validated.CASES, "9", lambda _refs: (calls.append(1), (0.01, "row"))[1])
    first = paths_validated()
    assert first[0] and paths_validated() == first and calls == [1]


def test_shipped_references_are_for_the_gate_geometry():
    refs = validated.load_references()
    assert set(refs) == {"1", "3", "4", "4b", "8"}
    parsed = {name: validated._parse(entry) for name, entry in refs.items()}
    assert parsed["1"]["z"].shape == (len(validated.CASE_GEOMETRY["1"]["f"]), 2)
    assert parsed["3"]["z"].shape == (len(validated.CASE_GEOMETRY["3"]["f"]), 3)
    assert parsed["8"]["corner"].shape == (len(validated.CASE_GEOMETRY["8"]["f"]),)
    assert parsed["4b"]["r_dc"].shape == () and parsed["4b"]["r_dc"] > 0


def test_missing_file(stubbed):
    stubbed.setattr(validated, "CASES_FILE", "no_such_plane_cases.json")
    ok, why = plane_model_validated()
    assert not ok and "unreadable" in why and "no_such_plane_cases.json" in why


def test_references_for_another_geometry(stubbed):
    stubbed.setitem(validated.CASE_GEOMETRY, "4", {**validated.CASE_GEOMETRY["4"], "d": 0.3e-3})
    ok, why = plane_model_validated()
    assert not ok and "case 4: the references are for another geometry" in why


def test_reference_not_finite(stubbed):
    real = validated.load_references()

    def bad():
        refs = copy.deepcopy(real)
        refs["8"]["nominal"][2][0] = math.nan
        return refs

    stubbed.setattr(validated, "load_references", bad)
    ok, why = plane_model_validated()
    assert not ok and why.startswith("case 8: not computable") and "not finite" in why


def test_a_case_without_its_reference(stubbed):
    real = validated.load_references()
    stubbed.setattr(validated, "load_references", lambda: {k: v for k, v in real.items() if k != "3"})
    ok, why = plane_model_validated()
    assert not ok and why.startswith("case 3: not computable") and "no reference" in why


def test_required_fasthenry_case_missing(stubbed):
    doc = copy.deepcopy(mounting.load_cases())
    phys = validated.PHYS_SECTION
    doc[phys] = [c for c in doc[phys] if c["geometry"]["name"] != "short_escape_phys_tied"]
    stubbed.setattr(validated, "load_cases", lambda: doc)
    stubbed.setitem(validated.CASES, "5", validated.case_5)
    ok, why = plane_model_validated()
    assert not ok and why == "case 5: required FastHenry case(s) missing: short_escape_phys_tied"


def test_required_path_case_missing(stubbed):
    """Case 9 (the copper-path cases) fails closed without one of REQUIRED_PATHS in "path_cases"."""
    doc = copy.deepcopy(mounting.load_cases())
    sec = validated.PATH_SECTION
    doc[sec] = [c for c in doc[sec] if c["geometry"]["name"] != "path_pour_4via"]
    stubbed.setattr(validated, "load_cases", lambda: doc)
    stubbed.setitem(validated.CASES, "9", validated.case_9)
    ok, why = paths_validated()
    assert not ok and why == "case 9: required FastHenry case(s) missing: path_pour_4via"


def test_case_9a_gates_the_pad_on_its_plate_in_every_run(stubbed):
    """Case 9a: the on_plate form (rule A: a pad lying on its own plate, as every Kria K26 regulator's port does) is
    in plane_model_validated, the gate every plane run waits on, not only in the suite: path_on_plate_gnd_vias
    from "path_cases" within 15 %. Without that case the gate fails closed; a row 16 % off fails it; paths_validated
    does not run it."""
    assert validated.ON_PLATE_PATHS == ("path_on_plate_gnd_vias",) and validated.TOL["9a"] == 0.15
    doc = copy.deepcopy(mounting.load_cases())
    sec = validated.PATH_SECTION
    doc[sec] = [c for c in doc[sec] if c["geometry"]["name"] != "path_on_plate_gnd_vias"]
    stubbed.setattr(validated, "load_cases", lambda: doc)
    stubbed.setitem(validated.CASES, "9a", validated.case_9a)
    ok, why = plane_model_validated()
    assert not ok and why == "case 9a: required FastHenry case(s) missing: path_on_plate_gnd_vias", why
    assert paths_validated()[0]
    _clear()
    stubbed.setattr(validated, "path_rows", lambda case, _h: [(0.16, f"{case['geometry']['name']} C1", 1.0, 1.0)])
    stubbed.setattr(validated, "load_cases", mounting.load_cases)
    ok, why = plane_model_validated()
    assert not ok and why.startswith("case 9a: path_on_plate_gnd_vias C1") and "16.00 %, tolerance 15 %" in why, why


def test_case_9_outside_its_tolerance_fails(stubbed):
    """Case 9's tolerance is 15 % (TOL["9"]): a path case 16 % off fails the path gate, naming it."""
    stubbed.setitem(validated.CASES, "9", lambda _refs: (0.16, "path_pour_4via R1: 2D 1772.5 pH vs FastHenry 1528.0"))
    ok, why = paths_validated()
    assert validated.TOL["9"] == 0.15 and not ok and why.startswith("case 9: path_pour_4via R1") and "16.00 %" in why


def _path_rows(stubbed, err: float) -> None:
    """Case 9 for real on stubbed path rows: each required path case one row `err` off."""
    stubbed.setattr(validated, "path_rows", lambda case, _h: [(err, f"{case['geometry']['name']} R1", 1.0, 1.0)])
    stubbed.setitem(validated.CASES, "9", validated.case_9)


def test_case_9_holds_the_suites_mean(stubbed):
    """Case 9 holds the suite's mean |error| too (TOL_MEAN["9"], 8 %, validation/test_plane_paths.py's), over the rows
    of REQUIRED_PATHS: every row 10 % off (each within the 15 % band) fails the path gate, naming the mean; 7 %
    passes; a row past the band fails as itself."""
    assert validated.TOL_MEAN == {"9": 0.08}
    _path_rows(stubbed, 0.10)
    ok, why = paths_validated()
    n = len(validated.REQUIRED_PATHS)
    want = f"case 9: mean |error| 10.00 % over the {n} rows of the required path cases, tolerance 8 %"
    assert not ok and why == want, why
    _clear()
    _path_rows(stubbed, 0.07)
    ok, why = paths_validated()
    assert ok and why.startswith("case 9 within tolerance") and "(7.00 %, tolerance 15 %)" in why, why
    _clear()
    _path_rows(stubbed, 0.16)  # a row past the band fails on itself, before the mean
    ok, why = paths_validated()
    assert not ok and why.startswith("case 9: path_") and why.endswith("(16.00 %, tolerance 15 %)"), why


def test_case_9_nan_fails(stubbed):
    stubbed.setitem(validated.CASES, "9", lambda _refs: (math.nan, "path_strip_w2_h0.1 R1: 2D nan pH"))
    ok, why = paths_validated()
    assert not ok and why == "case 9: path_strip_w2_h0.1 R1: 2D nan pH"


def test_case_5_reads_the_physical_copper_section_only(stubbed):
    """Case 5 compares against the physical-copper references (R20.5): without that section it fails closed, whatever
    the spec-6.4 "cases" (the mounting L's) and R11.11's "tied_cases" (the model's own strips) hold."""
    doc = copy.deepcopy(mounting.load_cases())
    del doc[validated.PHYS_SECTION]
    stubbed.setattr(validated, "load_cases", lambda: doc)
    stubbed.setitem(validated.CASES, "5", validated.case_5)
    ok, why = plane_model_validated()
    assert not ok and why.startswith("case 5: not computable (KeyError")


def test_fasthenry_reference_not_positive(stubbed):
    doc = copy.deepcopy(mounting.load_cases())
    doc["multi_pin_cases"][0]["reference_h"] = 0.0
    stubbed.setattr(validated, "load_cases", lambda: doc)
    stubbed.setitem(validated.CASES, "5b", validated.case_5b)
    ok, why = plane_model_validated()
    assert not ok and why.startswith("case 5b: bga_2x2: FastHenry reference 0.0 is not finite and > 0")


def test_first_failure_in_case_order(stubbed):
    stubbed.setitem(validated.CASES, "4", lambda _refs: (0.031, "|Z21| at 760 MHz: 2D 0.41 ohm vs reference 0.40"))
    stubbed.setitem(validated.CASES, "8", lambda _refs: (math.nan, "|Z_in| at 1 GHz: 2D nan"))
    ok, why = plane_model_validated()
    assert not ok and why == "case 4: |Z21| at 760 MHz: 2D 0.41 ohm vs reference 0.40 (3.10 %, tolerance 3 %)"


def test_nan_error_fails(stubbed):
    stubbed.setitem(validated.CASES, "2", lambda _refs: (math.nan, "s / r = 5: 2D nan pH"))
    ok, why = plane_model_validated()
    assert not ok and why.startswith("case 2: s / r = 5: 2D nan pH")


def test_exception_names_the_case(stubbed):
    def boom(_refs):
        raise ZeroDivisionError("float division by zero")

    stubbed.setitem(validated.CASES, "1", boom)
    ok, why = plane_model_validated()
    assert not ok and why == "case 1: not computable (ZeroDivisionError: float division by zero)"


def test_worst_row_counts_nan_as_worst():
    err, what = validated._worst([(0.01, "a"), (math.nan, "b"), (0.5, "c")])
    assert math.isnan(err) and what == "b"
    assert validated._worst([(0.01, "a"), (0.02, "b")]) == (0.02, "b")


# ---- fullwave_validated(): validation case 6 (and 7) as the openEMS job records them --------------------------------

def _fw_record(tmp_path, monkeypatch, doc):
    path = tmp_path / "fw_cases.json"
    if doc is not None:
        path.write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(validated, "fw_cases_path", lambda: path)


def _case(passed=True, **kw):
    return {"passed": passed, "peaks": [[3.5e9, 3.48e9, -0.006]], "max_db": 0.4, "at_hz": 1.2e9, "peak_tol": 0.02,
            "db_tol": 1.0, "openems": "v0.37.0", **kw}


def test_fullwave_validated_reads_the_recorded_cases(tmp_path, monkeypatch):
    """Spec §8 (R20.15): full-wave results are "validated" only while case 6 passes (the openEMS full check against
    the analytic cavity), on Fine as on every other preset; case 7 (the 2D model's agreement with full-wave) is
    recorded beside it but does not gate. fullwave_validated() reads the record the openems validation job writes
    (engine/src/emsolver/pdn/fullwave/fw_cases.json)."""
    _fw_record(tmp_path, monkeypatch, {"cases": {"6": _case(), "7_lshape": _case(max_db=1.1),
                                                 "7_slot": _case(max_db=1.4)}})
    ok, why = validated.fullwave_validated()
    assert ok and why.startswith("full-wave case 6 passes") and "openEMS v0.37.0" in why
    assert validated.FW_REQUIRED == ("6",)


def test_fullwave_validated_ignores_case_7(tmp_path, monkeypatch):
    """Case 6 passed with 7_slot failed (or 7_lshape failed, or neither recorded): validated; the case 7 verdict
    stays in the record for fullwave_agreement."""
    for sevens in ({"7_slot": _case(False, max_db=2.6, db_tol=2.0)}, {"7_lshape": _case(False)},
                   {"7_lshape": _case(False), "7_slot": _case(False)}, {}):
        _fw_record(tmp_path, monkeypatch, {"cases": {"6": _case(), **sevens}})
        ok, why = validated.fullwave_validated()
        assert ok and "case 6 passes" in why and "7_" not in why, why


@pytest.mark.parametrize(("doc", "reason"), [
    (None, "no full-wave validation record"),
    ("{not json", "unreadable"),
    ({"cases": {"7_lshape": _case(), "7_slot": _case()}}, "case 6: not recorded"),
    ({"cases": {"6": _case(False, why="|Z| 1.6 dB at 2.1 GHz"), "7_lshape": _case(), "7_slot": _case()}},
     "case 6: failed (|Z| 1.6 dB at 2.1 GHz)"),
    ({"cases": {"6": _case(passed="yes"), "7_lshape": _case(), "7_slot": _case()}}, "case 6: failed"),
    ({"cases": []}, "unreadable"),
])
def test_fullwave_validated_fails_closed(tmp_path, monkeypatch, doc, reason):
    """Fail closed on case 6: the record absent, unparsable, without case 6, or with case 6 not passed (passed must be
    the JSON true) gives (False, reason)."""
    _fw_record(tmp_path, monkeypatch, doc)
    ok, why = validated.fullwave_validated()
    assert not ok and reason in why, why


def test_fullwave_record_is_package_data():
    """The record lives next to the full-wave code (importlib.resources: the frozen sidecar ships it)."""
    path = validated.fw_cases_path()
    assert path.name == "fw_cases.json" and path.parent.name == "fullwave"


def test_fullwave_validated_failed_case_says_why_from_its_numbers(tmp_path, monkeypatch):
    """A failed case 6 without a "why" is described from its own numbers: the resonances past peak_tol (or with no
    partner) and |Z| past db_tol, so the UNVALIDATED note says what failed."""
    peaks = [[5.6e8, 5.72e8, 0.018], [2.07e9, 2.16e9, 0.043], [2.9e9, None, None]]
    _fw_record(tmp_path, monkeypatch, {"cases": {"6": _case(False, peaks=peaks, max_db=2.5, peak_tol=0.03,
                                                            db_tol=2.0)}})
    ok, why = validated.fullwave_validated()
    assert not ok and why.startswith("case 6: failed (")
    assert "2.07 GHz" in why and "+4.3 %" in why and "limit 3 %" in why and "1.8 %" not in why
    assert "2.9 GHz" in why and "no full-wave partner" in why
    assert "2.5 dB" in why and "limit 2 dB" in why


def _slot_peaks(r):
    return [[6.4e8, 6.4e8 * (1 + r), r]]


def test_fullwave_agreement_lists_case_7_per_preset(tmp_path, monkeypatch):
    """fullwave_agreement(preset): one row per recorded case 7 entry (7_lshape, 7_slot): its verdict, the worst
    resonance shift (the largest |difference|, signed, in %) and the worst |Z| difference, with the limits; its line
    reads "2D vs full-wave on <case>: resonance <x> %, |Z| <y> dB, within / outside the 3 % / 2 dB limits"."""
    lshape = _case(True, peaks=[[5.6e8, 5.7e8, -0.017], [2.0e9, 2.1e9, 0.0045]], max_db=1.04, peak_tol=0.03,
                   db_tol=2.0)
    slot = _case(False, peaks=_slot_peaks(-0.0337), max_db=1.43, peak_tol=0.03, db_tol=2.0)
    doc = {"cases": {"6": _case(), "7_lshape": lshape, "7_slot": slot},
           "presets": {"fast": {"cases": {"6": _case(), "7_lshape": lshape, "7_slot": slot}}, "standard": {"cases": {}}}}
    _fw_record(tmp_path, monkeypatch, doc)
    rows = validated.fullwave_agreement("fast")
    assert [r["case"] for r in rows] == ["7_lshape", "7_slot"]
    assert [r["passed"] for r in rows] == [True, False]
    assert rows[0]["resonance_pct"] == pytest.approx(-1.7) and rows[0]["max_db"] == pytest.approx(1.04)
    assert rows[1]["resonance_pct"] == pytest.approx(-3.37)
    assert validated.agreement_line(rows[0]) == ("2D vs full-wave on the L-shaped plane: resonance -1.7 %, |Z| 1.04 "
                                                 "dB, within the 3 % / 2 dB limits")
    assert validated.agreement_line(rows[1]) == ("2D vs full-wave on the slotted plane: resonance -3.4 %, |Z| 1.43 "
                                                 "dB, outside the 3 % / 2 dB limits")
    assert [r["case"] for r in validated.fullwave_agreement("fine")] == ["7_lshape", "7_slot"]
    assert validated.fullwave_agreement("standard") == []  # nothing recorded for it
    assert validated.fullwave_agreement("nope") == []


def test_fullwave_agreement_unpartnered_resonance_and_no_record(tmp_path, monkeypatch):
    """A resonance with no partner puts the case outside whatever its flag says in the line; an absent, unreadable or
    malformed record gives no rows (the agreement is informational: case 6 gates)."""
    c = _case(True, peaks=[[2.9e9, None, None]], max_db=0.5, peak_tol=0.03, db_tol=2.0)
    _fw_record(tmp_path, monkeypatch, {"cases": {"7_slot": c}})
    (row,) = validated.fullwave_agreement()
    assert "no partner" in validated.agreement_line(row)
    for doc in ("{not json", {"cases": []}, {"cases": {"7_slot": "x"}}):
        _fw_record(tmp_path, monkeypatch, doc)
        assert validated.fullwave_agreement() == []
    monkeypatch.setattr(validated, "fw_cases_path", lambda: tmp_path / "absent.json")
    assert validated.fullwave_agreement() == []


# ---- per preset (spec §6.7): each preset validated on its own, fail closed ------------------------------------------

def _presets_doc(**presets):
    fine = {"6": _case(), "7_lshape": _case(max_db=1.1), "7_slot": _case(max_db=1.4)}
    return {"cases": fine, "presets": {name: {"cases": cases} for name, cases in presets.items()}}


def test_fullwave_validated_per_preset(tmp_path, monkeypatch):
    """fullwave_validated(preset): Fine reads the record's "cases" (as before); Standard and Fast their own entry under
    "presets", each needing case 6 recorded and passed (spec §8, R20.15; case 7 does not gate). A preset that is not
    recorded, or misses case 6, or failed it, is not validated; the others are not affected."""
    good = {"6": _case(), "7_lshape": _case(max_db=1.2), "7_slot": _case(max_db=1.5)}
    _fw_record(tmp_path, monkeypatch, _presets_doc(standard=good,
                                                   fast={**good, "6": _case(False, max_db=2.6, db_tol=2.0)}))
    ok, why = validated.fullwave_validated()
    assert ok and why.startswith("full-wave case 6 passes")
    assert validated.fullwave_validated("fine") == (ok, why)
    ok, why = validated.fullwave_validated("standard")
    assert ok and why.startswith("full-wave case 6 passes on the standard mesh preset")
    ok, why = validated.fullwave_validated("fast")
    assert not ok and why.startswith("fast mesh preset: case 6: failed (") and "2.6 dB" in why


def test_fullwave_validated_per_preset_case_7_failure_does_not_gate(tmp_path, monkeypatch):
    """Case 6 passed and 7_slot failed on Fast: Fast stays validated (the app showed it UNVALIDATED before R20.15)."""
    good = {"6": _case(), "7_lshape": _case(), "7_slot": _case(False, peaks=_slot_peaks(-0.0337))}
    _fw_record(tmp_path, monkeypatch, _presets_doc(fast=good))
    assert validated.fullwave_validated("fast")[0]


@pytest.mark.parametrize(("presets", "reason"), [
    ({}, "standard mesh preset: not recorded"),
    ({"standard": {"7_lshape": _case(), "7_slot": _case()}}, "standard mesh preset: case 6: not recorded"),
    ({"standard": "nope"}, "unreadable"),
])
def test_fullwave_validated_per_preset_fails_closed(tmp_path, monkeypatch, presets, reason):
    _fw_record(tmp_path, monkeypatch, _presets_doc(**presets))
    ok, why = validated.fullwave_validated("standard")
    assert not ok and reason in why, why


def test_fullwave_validated_unknown_preset(tmp_path, monkeypatch):
    _fw_record(tmp_path, monkeypatch, _presets_doc())
    ok, why = validated.fullwave_validated("coarse")
    assert not ok and "unknown mesh preset 'coarse'" in why
