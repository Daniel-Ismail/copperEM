"""openEMS locator: explicit path > EMSOLVER_OPENEMS > remembered setting > PATH, each checked by running it."""

from __future__ import annotations

import json
import os
import stat
import sys

import pytest

from emsolver.pdn.fullwave import FullwaveError
from emsolver.pdn.fullwave.locate import OpenEms, locate_openems, remember_openems, settings_dir

_REAL = os.environ.get("EMSOLVER_OPENEMS")  # read before the fixture clears it
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="fake executables are shell scripts")


def _fake(path, version="0.0.36", body=None):
    text = body if body is not None else "#!/bin/sh\necho ' openEMS %s'\necho ' (C) 2010-2023'\nexit 255\n" % version
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.delenv("EMSOLVER_OPENEMS", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("PATH", str(tmp_path / "emptybin"))
    (tmp_path / "emptybin").mkdir()


def test_explicit_path_wins(tmp_path, monkeypatch):
    a = _fake(tmp_path / "a", "1.0.0")
    b = _fake(tmp_path / "b", "2.0.0")
    monkeypatch.setenv("EMSOLVER_OPENEMS", str(b))
    found = locate_openems(str(a))
    assert isinstance(found, OpenEms)
    assert found.path == a and found.version.endswith("1.0.0")


def test_env_var(tmp_path, monkeypatch):
    b = _fake(tmp_path / "b", "2.0.0")
    monkeypatch.setenv("EMSOLVER_OPENEMS", str(b))
    remember_openems(_fake(tmp_path / "c", "3.0.0"))
    found = locate_openems()
    assert found is not None and found.path == b and "2.0.0" in found.version


def test_remembered_setting(tmp_path):
    (settings_dir()).mkdir(parents=True)
    (settings_dir() / "settings.json").write_text(json.dumps({"other": 7}))
    c = _fake(tmp_path / "c", "3.0.0")
    remember_openems(c)
    data = json.loads((settings_dir() / "settings.json").read_text())
    assert data["other"] == 7 and data["openems_path"] == str(c)
    found = locate_openems()
    assert found is not None and found.path == c and "3.0.0" in found.version


def test_path_lookup(tmp_path, monkeypatch):
    d = tmp_path / "bin"
    d.mkdir()
    p = _fake(d / "openEMS", "4.0.0")
    monkeypatch.setenv("PATH", str(d))
    found = locate_openems()
    assert found is not None and found.path == p


def test_missing_returns_none(tmp_path, monkeypatch):
    assert locate_openems() is None
    assert locate_openems(str(tmp_path / "nope")) is None
    monkeypatch.setenv("EMSOLVER_OPENEMS", str(tmp_path / "nope"))
    assert locate_openems() is None


def test_not_executable_returns_none(tmp_path):
    p = _fake(tmp_path / "x")
    p.chmod(0o644)
    assert locate_openems(str(p)) is None


def test_not_an_openems_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr("emsolver.pdn.fullwave.locate.PROBE_TIMEOUT", 0.5)
    p = _fake(tmp_path / "x", body="#!/bin/sh\necho hello\n")
    assert locate_openems(str(p)) is None
    hang = _fake(tmp_path / "h", body="#!/bin/sh\nwhile :; do :; done\n")
    assert locate_openems(str(hang)) is None


def test_corrupt_settings_returns_none(tmp_path):
    settings_dir().mkdir(parents=True)
    (settings_dir() / "settings.json").write_text("{not json")
    assert locate_openems() is None


def test_fullwave_error_is_runtime_error():
    assert issubclass(FullwaveError, RuntimeError)


@pytest.mark.openems
def test_real_openems_is_found():
    """Only with a built openEMS (CI job `openems`; locally EMSOLVER_OPENEMS=tools/openems/dist/bin/openEMS)."""
    found = locate_openems(_REAL)
    assert found is not None, "no working openEMS: set EMSOLVER_OPENEMS or put it on PATH"
    assert "openEMS" in found.version
