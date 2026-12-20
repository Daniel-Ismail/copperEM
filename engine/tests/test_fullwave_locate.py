"""openEMS locator: explicit path > EMSOLVER_OPENEMS > remembered setting > PATH, each checked by running it."""

from __future__ import annotations

import json
import os
import re
import stat
import sys

import pytest

from emsolver.pdn.fullwave import FullwaveError
from emsolver.pdn.fullwave.locate import OpenEms, locate_openems, remember_openems, settings_dir

_REAL = os.environ.get("EMSOLVER_OPENEMS")  # read before the fixture clears it
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="fake executables are shell scripts")


def _fake(path, version="0.0.36", body=None):
    # the banner copied from the real binary (" | openEMS 64bit -- version v0.37.0") inside its box, exit 255
    text = body if body is not None else (
        "#!/bin/sh\necho ' ----------------------------------------------'\n"
        "echo ' | openEMS 64bit -- version v%s'\n"
        "echo ' | (C) 2010-2026 Thorsten Liebig <thorsten.liebig@gmx.de>  GPL license'\n"
        "exit 255\n" % version
    )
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


def test_relative_path_made_absolute(tmp_path, monkeypatch):
    """A relative path (EMSOLVER_OPENEMS=tools/openems/dist/bin/openEMS, as the CI job sets it) is found from the
    current directory and returned absolute: openEMS runs with its run's work directory as its current directory, where
    the relative path would name nothing."""
    (tmp_path / "bin").mkdir()
    _fake(tmp_path / "bin" / "openEMS", "0.0.37")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EMSOLVER_OPENEMS", "bin/openEMS")
    found = locate_openems()
    assert found is not None and found.path.is_absolute() and found.path == tmp_path / "bin" / "openEMS"
    assert locate_openems("bin/openEMS").path.is_absolute()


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


@pytest.mark.parametrize(
    "line",
    [
        # a broken install: the loader names the binary and the missing library, exit 127
        "x/openEMS: error while loading shared libraries: libCSXCAD.so.0: cannot open shared object file",
        "openEMS: command not found",
        "usage: openEMS <FDTD_XML_FILE> [<options>...]",
        " Usage: openEMS <FDTD_XML_FILE> [<options>...]",
        "echo openEMS",
        " | (C) 2010-2026 openEMS is GPL licensed",
        " | openEMS 64bit -- version",  # banner without a version tag
    ],
)
def test_foreign_or_broken_binary_returns_none(tmp_path, line):
    p = _fake(tmp_path / "x", body="#!/bin/sh\necho '%s'\nexit 127\n" % line)
    assert locate_openems(str(p)) is None


def test_loader_error_binary_returns_none(tmp_path):
    p = _fake(
        tmp_path / "openEMS",
        body="#!/bin/sh\necho 'x/openEMS: error while loading shared libraries: libCSXCAD.so.0' >&2\nexit 127\n",
    )
    assert locate_openems(str(p)) is None


def test_echo_openems_returns_none(tmp_path):
    p = _fake(tmp_path / "x", body="#!/bin/sh\necho openEMS\nexit 0\n")
    assert locate_openems(str(p)) is None


def test_version_is_the_banner_tag(tmp_path):
    found = locate_openems(str(_fake(tmp_path / "x", "0.37.0")))
    assert found is not None and found.version == "v0.37.0"
    assert not re.search(r"\s", found.version)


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
    assert re.fullmatch(r"v\d+\.\d+\.\d+", found.version), found.version
