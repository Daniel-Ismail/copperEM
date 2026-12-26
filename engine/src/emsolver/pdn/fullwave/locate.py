"""Find the `openEMS` executable: explicit path > EMSOLVER_OPENEMS > remembered setting > the built-in one > PATH.

The installers and the portable version carry an openEMS of their own (tools/openems/bundle), in the folder `openems`
next to the engine's. It comes before PATH, so what is installed on the computer by chance does not change the results; a
person's own choice (the remembered setting) comes before it, and if that one is gone or broken the built-in one takes
over. A candidate counts only if it exists, is executable and prints an openEMS banner when run. openEMS is GPLv3 and is
only ever started as a child process here (spec 6.1)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

PROBE_TIMEOUT = 10.0
# The banner line printed with no arguments, e.g. " | openEMS 64bit -- version v0.37.0" (inside a box of - and | rows).
# Anchored to the start of the line: a loader error, a "command not found" or a help text that merely mentions openEMS
# does not match.
_BANNER = re.compile(r"^\W*openEMS\s+(?:32|64)bit\s*--\s*version\s+(\S+)")


@dataclass(frozen=True)
class OpenEms:
    path: Path
    version: str  # the version tag from the banner, e.g. "v0.37.0"


def bundled_path() -> Path | None:
    """Where the installed application has its own openEMS: `<app>/openems/openEMS[.exe]`, beside the frozen engine
    `<app>/engine/emsolver[.exe]`. None when the engine runs from its source."""
    if not getattr(sys, "frozen", False):
        return None
    name = "openEMS.exe" if sys.platform == "win32" else "openEMS"
    return Path(sys.executable).resolve().parent.parent / "openems" / name


def is_bundled(exe: OpenEms) -> bool:
    ours = bundled_path()
    try:
        return ours is not None and exe.path.samefile(ours)
    except OSError:
        return False


def settings_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "copperem"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "copperem"


def cache_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "copperem" / "cache"
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "copperem"


def _settings_file() -> Path:
    return settings_dir() / "settings.json"


def _read_settings() -> dict:
    try:
        data = json.loads(_settings_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def remember_openems(path: Path | None) -> None:
    """Store the path in settings.json (atomic write; other keys kept); None forgets the one stored."""
    data = _read_settings()
    if path is None:
        if "openems_path" not in data:
            return
        del data["openems_path"]
    else:
        data["openems_path"] = str(path)
    d = settings_dir()
    d.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="settings.", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, _settings_file())
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _probe(candidate: str | os.PathLike[str] | None) -> OpenEms | None:
    """Run the candidate and read its banner; None for anything that is not a working openEMS. Its path is made
    absolute (from the current directory): openEMS runs in its run's work directory, where a relative path would name
    nothing (EMSOLVER_OPENEMS=tools/openems/dist/bin/openEMS in the CI job)."""
    if not candidate:
        return None
    try:
        p = Path(candidate).expanduser().absolute()
        if not p.is_file() or not os.access(p, os.X_OK):
            return None
        # openEMS prints its banner and exits non-zero without arguments, so the exit code is not checked
        run = subprocess.run(
            [str(p)], capture_output=True, text=True, errors="replace", timeout=PROBE_TIMEOUT, stdin=subprocess.DEVNULL
        )
        for line in (run.stdout + "\n" + run.stderr).splitlines():
            m = _BANNER.match(line)
            if m:
                return OpenEms(path=p, version=m.group(1))
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return None


def locate_openems(path: str | None = None) -> OpenEms | None:
    """The first candidate in the order explicit path, EMSOLVER_OPENEMS, settings, built-in, PATH that works. Never
    raises."""
    try:
        if path:
            return _probe(path)
        env = os.environ.get("EMSOLVER_OPENEMS")
        if env:
            return _probe(env)
        remembered = _read_settings().get("openems_path")
        if isinstance(remembered, str) and remembered:
            found = _probe(remembered)
            if found:
                return found
        found = _probe(bundled_path())
        if found:
            return found
        for name in ("openEMS.exe", "openEMS") if sys.platform == "win32" else ("openEMS",):
            found = _probe(shutil.which(name))
            if found:
                return found
    except Exception:  # the locator must never take the engine down
        return None
    return None
