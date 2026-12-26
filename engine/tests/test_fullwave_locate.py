"""openEMS locator: explicit path > EMSOLVER_OPENEMS > remembered setting > built-in > PATH, each checked by running it."""

from __future__ import annotations

import json
import os
import re
import sys

import pytest
from fake_exe import make_exe

from emsolver.pdn.fullwave import FullwaveError
from emsolver.pdn.fullwave.locate import OpenEms, bundled_path, is_bundled, locate_openems, remember_openems, settings_dir

_REAL = os.environ.get("EMSOLVER_OPENEMS")  # read before the fixture clears it


def _fake(path, version="0.0.36", body=None):
    """A program at `path` (make_exe: openEMS.exe on Windows; the path made is returned) running the Python `body`; by
    default the banner copied from the real binary (" | openEMS 64bit -- version v0.37.0") inside its box, exit 255."""
    text = body if body is not None else (
        "import sys\nprint(' ----------------------------------------------')\n"
        "print(' | openEMS 64bit -- version v%s')\n"
        "print(' | (C) 2010-2026 Thorsten Liebig <thorsten.liebig@gmx.de>  GPL license')\n"
        "sys.exit(255)\n" % version
    )
    return make_exe(path, text)


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.delenv("EMSOLVER_OPENEMS", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "cfg"))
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
    made = _fake(tmp_path / "bin" / "openEMS", "0.0.37")
    rel = f"bin/{made.name}"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EMSOLVER_OPENEMS", rel)
    found = locate_openems()
    assert found is not None and found.path.is_absolute() and found.path == made
    assert locate_openems(rel).path.is_absolute()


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


def _installed(tmp_path, monkeypatch):
    """An installed application: the frozen engine in <app>/engine and, beside it, an openEMS in <app>/openems."""
    app = tmp_path / "app"
    for d in ("engine", "openems"):
        (app / d).mkdir(parents=True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(app / "engine" / "emsolver"))
    return app / "openems" / "openEMS"


def test_an_installed_engine_uses_the_openems_beside_it(tmp_path, monkeypatch):
    """Nothing to set up; a person's own choice comes first, what happens to be on PATH does not, and the built-in one
    takes over when the choice is gone."""
    mine = _fake(tmp_path / "mine", "0.36.0")
    (tmp_path / "bin").mkdir()
    _fake(tmp_path / "bin" / "openEMS", "0.35.0")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    ours = _fake(tmp_path / "made", "0.37.0")  # made before sys.executable is changed: the fake runs with this Python
    place = _installed(tmp_path, monkeypatch)
    ours = ours.rename(place.with_name(place.name + (".exe" if sys.platform == "win32" else "")))
    found = locate_openems()
    assert found is not None and found.path == bundled_path() == ours and is_bundled(found)
    remember_openems(mine)
    found = locate_openems()
    assert found is not None and found.path == mine and not is_bundled(found)
    mine.unlink()
    assert locate_openems().path == ours
    remember_openems(None)
    assert "openems_path" not in json.loads((settings_dir() / "settings.json").read_text())


def test_an_engine_run_from_source_has_no_built_in_openems(tmp_path):
    assert bundled_path() is None and not is_bundled(OpenEms(tmp_path / "x", "v0.37.0"))
    remember_openems(None)  # nothing stored: nothing written
    assert not (settings_dir() / "settings.json").exists()


def test_missing_returns_none(tmp_path, monkeypatch):
    assert locate_openems() is None
    assert locate_openems(str(tmp_path / "nope")) is None
    monkeypatch.setenv("EMSOLVER_OPENEMS", str(tmp_path / "nope"))
    assert locate_openems() is None


def test_not_executable_returns_none(tmp_path):
    p = _fake(tmp_path / "x")
    if sys.platform == "win32":  # no execute bit there: a file that is no program (the launcher's bytes gone)
        p.write_bytes(b"not a program\n")
    else:
        p.chmod(0o644)
    assert locate_openems(str(p)) is None


def test_not_an_openems_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr("emsolver.pdn.fullwave.locate.PROBE_TIMEOUT", 0.5)
    p = _fake(tmp_path / "x", body="print('hello')\n")
    assert locate_openems(str(p)) is None
    hang = _fake(tmp_path / "h", body="while True:\n    pass\n")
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
    p = _fake(tmp_path / "x", body=f"import sys\nprint({line!r})\nsys.exit(127)\n")
    assert locate_openems(str(p)) is None


def test_loader_error_binary_returns_none(tmp_path):
    p = _fake(
        tmp_path / "openEMS",
        body=("import sys\nprint('x/openEMS: error while loading shared libraries: libCSXCAD.so.0', file=sys.stderr)\n"
              "sys.exit(127)\n"),
    )
    assert locate_openems(str(p)) is None


def test_echo_openems_returns_none(tmp_path):
    p = _fake(tmp_path / "x", body="print('openEMS')\n")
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


def test_the_selftest_covers_the_built_in_openems_only_where_there_is_one(tmp_path, monkeypatch):
    from emsolver import selftest

    assert "openems" not in selftest._checks()
    place = _installed(tmp_path, monkeypatch)
    assert "openems" not in selftest._checks()  # the engine alone, as build_sidecar.py tests it
    (place.parent / "COPYING.txt").write_text("GPL")
    assert "openems" in selftest._checks()  # the program itself gone (an antivirus): the check is there, and fails
    with pytest.raises(selftest.SelfTestError, match="missing or does not start"):
        selftest.check_openems()


@pytest.mark.openems
def test_selftest_simulates_a_metal_box():
    from emsolver import selftest

    selftest.check_openems(_REAL)


@pytest.mark.openems
def test_real_openems_is_found():
    """Only with a built openEMS (CI job `openems`; locally EMSOLVER_OPENEMS=tools/openems/dist/bin/openEMS)."""
    found = locate_openems(_REAL)
    assert found is not None, "no working openEMS: set EMSOLVER_OPENEMS or put it on PATH"
    assert re.fullmatch(r"v\d+\.\d+\.\d+", found.version), found.version
