"""The from-cache record (EMSOLVER_RECORD_FROM_CACHE=1) writes only over a matching full-wave record: it may update the
2D side and the verdict of an existing entry, and fails (nothing written) when the cached runs differ from the entry's
full-wave side or when there is no entry. No simulation."""

from __future__ import annotations

import json

import pytest
import test_fullwave_rect as rect

OLD = {"passed": False, "peaks": [[1.0e9, 1.1e9, 0.09]], "max_db": 3.0, "steps": [100, 120], "cells": [3, 4, 5],
       "dt": 1e-12, "f_lo": 3e8, "rung_down": True, "ports": ["P1", "P2"], "wall_s": 99.0, "from_cache": False}


@pytest.fixture
def record(tmp_path, monkeypatch):
    path = tmp_path / "fw_cases.json"
    monkeypatch.setattr(rect, "fw_cases_path", lambda: path)
    monkeypatch.setenv(rect.RECORD_ENV, "1")
    monkeypatch.setenv(rect.FROM_CACHE_ENV, "1")
    return path


def seed(path, old=OLD):
    path.write_text(json.dumps({"cases": {"7": old}}), encoding="utf-8")


def new(**kw):
    return {**OLD, "peaks": [[1.02e9, 1.1e9, 0.07]], "passed": True, "wall_s": 0.1, "from_cache": True, **kw}


def test_matching_cache_rewrites_the_2d_side_and_keeps_the_timed_run(record):
    seed(record)
    rect.record_case("7", new())
    got = json.loads(record.read_text())["cases"]["7"]
    assert got["passed"] is True and got["peaks"][0][0] == 1.02e9
    assert got["wall_s"] == 99.0 and got["from_cache"] is False
    assert "original timed run" in json.loads(record.read_text())["about"]


@pytest.mark.parametrize("change", [{"steps": [100, 121]}, {"cells": [3, 4, 6]}, {"dt": 1.1e-12}, {"f_lo": 2e8},
                                    {"rung_down": False}, {"ports": ["P1", "P3"]},
                                    {"peaks": [[1.0e9, 1.1e9 * (1 + 1e-6), 0.09]]}, {"peaks": []}])
def test_mismatched_cache_fails_and_writes_nothing(record, change):
    seed(record)
    before = record.read_text()
    with pytest.raises(pytest.fail.Exception, match="not the ones the record holds"):
        rect.record_case("7", new(**change))
    assert record.read_text() == before


def test_missing_old_entry_fails(record):
    with pytest.raises(pytest.fail.Exception, match="no existing entry"):
        rect.record_case("7", new())
    assert not record.exists()
    seed(record, None)
    record.write_text(json.dumps({"cases": {"6": OLD}}))
    with pytest.raises(pytest.fail.Exception, match="no existing entry"):
        rect.record_case("7", new())
