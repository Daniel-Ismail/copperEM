"""plane_model_validated() fails closed (pdn/plane/validated.py): an unreadable reference file, references for another
geometry or not finite, a missing required FastHenry case, a case that raises or misses its tolerance all give
(False, "case <n>: ...") or name the file. The cases themselves are stubbed here (they run for real in
validation/test_plane_mount.py); the file and the FastHenry cases are the shipped ones unless a test changes them."""

from __future__ import annotations

import copy
import json
import math

import pytest
from emsolver.pdn import mounting
from emsolver.pdn.plane import validated
from emsolver.pdn.plane.validated import CASE_ORDER, plane_model_validated


@pytest.fixture
def stubbed(monkeypatch):
    """Every case stubbed to pass (error 0), the gate's cache cleared before and after."""
    for name in CASE_ORDER:
        monkeypatch.setitem(validated.CASES, name, lambda _refs: (0.0, "stub"))
    plane_model_validated.cache_clear()
    yield monkeypatch
    monkeypatch.undo()
    plane_model_validated.cache_clear()


def test_stubbed_cases_pass(stubbed):
    ok, why = plane_model_validated()
    assert ok and why.startswith("cases 1, 2, 3, 4, 4b, 5, 5b, 8 within tolerance")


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
    """Spec §8 and §6.7: full-wave results are "validated" only while cases 6 and 7 pass, on Fine as on every other
    preset (Task 20a's review, Minor 3: Fine needed case 6 only); fullwave_validated() reads the record the openems
    validation job writes (engine/src/emsolver/pdn/fullwave/fw_cases.json): every case passed, cases 6, 7_lshape and
    7_slot among them."""
    _fw_record(tmp_path, monkeypatch, {"cases": {"6": _case(), "7_lshape": _case(max_db=1.1),
                                                 "7_slot": _case(max_db=1.4)}})
    ok, why = validated.fullwave_validated()
    assert ok and why.startswith("full-wave cases 6, 7_lshape, 7_slot pass") and "openEMS v0.37.0" in why


@pytest.mark.parametrize(("doc", "reason"), [
    (None, "no full-wave validation record"),
    ("{not json", "unreadable"),
    ({"cases": {"7_lshape": _case(), "7_slot": _case()}}, "case 6: not recorded"),
    ({"cases": {"6": _case(), "7_lshape": _case()}}, "case 7_slot: not recorded"),
    ({"cases": {"6": _case(), "7_slot": _case()}}, "case 7_lshape: not recorded"),
    ({"cases": {"6": _case(), "7_lshape": _case(), "7_slot": _case(False, why="|Z| 2.6 dB at 2.1 GHz")}},
     "case 7_slot: failed"),
    ({"cases": {"6": _case(passed="yes"), "7_lshape": _case(), "7_slot": _case()}}, "case 6: failed"),
    ({"cases": []}, "unreadable"),
])
def test_fullwave_validated_fails_closed(tmp_path, monkeypatch, doc, reason):
    """Fail closed: the record absent, unparsable, without case 6, 7_lshape or 7_slot, or with any case not passed
    (passed must be the JSON true) gives (False, reason)."""
    _fw_record(tmp_path, monkeypatch, doc)
    ok, why = validated.fullwave_validated()
    assert not ok and reason in why, why


def test_fullwave_record_is_package_data():
    """The record lives next to the full-wave code (importlib.resources: the frozen sidecar ships it)."""
    path = validated.fw_cases_path()
    assert path.name == "fw_cases.json" and path.parent.name == "fullwave"


def test_fullwave_validated_failed_case_says_why_from_its_numbers(tmp_path, monkeypatch):
    """A failed case without a "why" is described from its own numbers: the resonances past peak_tol (or with no
    partner) and |Z| past db_tol, so the UNVALIDATED note says what failed."""
    peaks = [[5.6e8, 5.72e8, 0.018], [2.07e9, 2.16e9, 0.043], [2.9e9, None, None]]
    _fw_record(tmp_path, monkeypatch, {"cases": {"6": _case(), "7_lshape": _case(False, peaks=peaks, max_db=2.5,
                                                                                    peak_tol=0.03, db_tol=2.0),
                                                 "7_slot": _case()}})
    ok, why = validated.fullwave_validated()
    assert not ok and why.startswith("case 7_lshape: failed (")
    assert "2.07 GHz" in why and "+4.3 %" in why and "limit 3 %" in why and "1.8 %" not in why
    assert "2.9 GHz" in why and "no full-wave partner" in why
    assert "2.5 dB" in why and "limit 2 dB" in why


# ---- per preset (spec §6.7): each preset validated on its own, fail closed ------------------------------------------

def _presets_doc(**presets):
    fine = {"6": _case(), "7_lshape": _case(max_db=1.1), "7_slot": _case(max_db=1.4)}
    return {"cases": fine, "presets": {name: {"cases": cases} for name, cases in presets.items()}}


def test_fullwave_validated_per_preset(tmp_path, monkeypatch):
    """fullwave_validated(preset): Fine reads the record's "cases" (as before); Standard and Fast their own entry under
    "presets", each needing cases 6, 7_lshape and 7_slot recorded and passed (§6.7: each preset validated on cases 6
    and 7). A preset that is not recorded, or misses a case, or failed one, is not validated; the others are not
    affected."""
    good = {"6": _case(), "7_lshape": _case(max_db=1.2), "7_slot": _case(max_db=1.5)}
    _fw_record(tmp_path, monkeypatch, _presets_doc(standard=good,
                                                   fast={**good, "7_lshape": _case(False, max_db=2.6, db_tol=2.0)}))
    ok, why = validated.fullwave_validated()
    assert ok and why.startswith("full-wave cases 6, 7_lshape, 7_slot pass")
    assert validated.fullwave_validated("fine") == (ok, why)
    ok, why = validated.fullwave_validated("standard")
    assert ok and why.startswith("full-wave cases 6, 7_lshape, 7_slot pass on the standard mesh preset")
    ok, why = validated.fullwave_validated("fast")
    assert not ok and why.startswith("fast mesh preset: case 7_lshape: failed (") and "2.6 dB" in why


@pytest.mark.parametrize(("presets", "reason"), [
    ({}, "standard mesh preset: not recorded"),
    ({"standard": {"6": _case(), "7_slot": _case()}}, "standard mesh preset: case 7_lshape: not recorded"),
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
