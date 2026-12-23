"""Fake executables for the full-wave tests, the same on POSIX and Windows: make_exe writes a program that runs a
Python source with this interpreter (a `#!` script on POSIX; Windows starts no script through a `#!` line, so there a
console launcher .exe), and alive says whether a process is still running without ever signalling it."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path


def make_exe(path: Path, source: str) -> Path:
    """An executable that runs the Python `source` with sys.executable and its own arguments as sys.argv[1:].
    POSIX: `path` itself, a script with a `#!{sys.executable}` first line. Windows: the launcher
    `path.with_name(path.name + ".exe")` (openEMS -> openEMS.exe), built by distlib (a test-only Windows dependency):
    it puts its python child in a job object, so killing the launcher, or taskkill /T, ends the python too. Returns
    the path of the executable written."""
    if sys.platform != "win32":
        path.write_text(f"#!{sys.executable}\n{source}")
        path.chmod(0o755)
        return path
    from distlib.scripts import ScriptMaker, enquote_executable

    exe = path.with_name(path.name + ".exe")
    with tempfile.TemporaryDirectory() as scratch:
        script = Path(scratch) / path.name
        script.write_text("#!python\n" + source)  # distlib rewrites only a `#!python` first line
        maker = ScriptMaker(scratch, str(path.parent), add_launchers=True, dry_run=False)
        maker.executable = enquote_executable(sys.executable)  # quoted when the path has a space
        maker.variants = {""}
        maker.clobber = True
        made = maker.make(script.name)
    produced = [Path(m) for m in made if m.lower().endswith(".exe")]
    assert produced, made
    if produced[0] != exe:
        produced[0].replace(exe)
    return exe


def alive(pid: int) -> bool:
    """Whether process `pid` is running. POSIX: signal 0, a zombie (killed, not yet reaped by its parent) counting as
    dead. Windows: os.kill would terminate the process there, so ask for its exit code (STILL_ACTIVE, 259); a pid that
    cannot be opened is dead."""
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        try:
            return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
        except OSError:
            return True
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
    finally:
        kernel32.CloseHandle(handle)
