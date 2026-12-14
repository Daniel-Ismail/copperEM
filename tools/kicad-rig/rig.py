"""Real KiCad 10 for tests: pcbnew in Docker on a private Xvfb, with the API socket in a temp dir.

Dev/test tooling only (never bundled). Needs docker, Xvfb, xdotool and ImageMagick `import` on the
host, and `kicad-python` for the readiness check. Stops only what it started.
"""

from __future__ import annotations

import itertools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_COUNTER = itertools.count()  # two rigs in one test session need two container names
DEFAULT_IMAGE = "kicad/kicad:10.0.9@sha256:a76312572fee46b01e877c387935de542c5715d5c538ae7a6b3557663e92cc10"
READY_TIMEOUT_S = 120.0
CLEANUP_TIMEOUT_S = 30.0  # docker calls made during stop()/restart() cleanup


def _free_display() -> int:
    for n in range(200, 400):
        if not Path(f"/tmp/.X11-unix/X{n}").exists() and not Path(f"/tmp/.X{n}-lock").exists():
            return n
    raise RuntimeError("no free X display number between :200 and :399")


def _run(*cmd: str, check: bool = True, timeout: float = 120.0, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=check, capture_output=True, text=True, timeout=timeout, **kw)


class KicadRig:
    """Context manager: `with KicadRig(board) as rig:`; KiCad has `board` open and its API ready."""

    def __init__(self, board: Path, image: str | None = None):
        self.board = Path(board).resolve()
        self.image = image or os.environ.get("KICAD_IMAGE") or DEFAULT_IMAGE
        self.name = f"copperem-rig-{os.getpid()}-{next(_COUNTER)}"
        self._xvfb: subprocess.Popen | None = None
        self._tmp = Path(tempfile.mkdtemp(prefix="copperem-rig-"))
        self._tmp.chmod(0o777)
        self._ipc = self._tmp / "ipc"
        self.home = self._tmp / "home"
        self.display = ""
        self.socket = f"ipc://{self._ipc}/api.sock"
        self._started = False  # True only once `docker run` for self.name has succeeded

    # --- lifecycle -------------------------------------------------------------------------
    def __enter__(self):
        try:
            self._start_x()
            self._start_kicad()
        except BaseException:
            self.stop()
            raise
        return self

    def __exit__(self, *exc) -> None:
        self.stop()

    def _start_x(self) -> None:
        n = _free_display()
        self._xvfb = subprocess.Popen(
            ["Xvfb", f":{n}", "-screen", "0", "1600x1000x24", "-nolisten", "tcp"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.display = f":{n}"
        deadline = time.monotonic() + 15
        while not Path(f"/tmp/.X11-unix/X{n}").exists():
            if self._xvfb.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError(f"Xvfb did not start on {self.display}")
            time.sleep(0.1)

    def _start_kicad(self) -> None:
        self._started = False
        cfg = self.home / ".config" / "kicad" / "10.0"
        cfg.mkdir(parents=True, exist_ok=True)
        (cfg / "kicad_common.json").write_text(json.dumps({"api": {"enable_server": True}}))
        self._ipc.mkdir(exist_ok=True)
        for d in (self.home, self.home / ".config", self.home / ".config" / "kicad", cfg, self._ipc):
            d.chmod(0o777)
        (cfg / "kicad_common.json").chmod(0o666)
        board_dir = self.board.parent
        board_dir.chmod(0o777)
        self.board.chmod(0o666)
        for lock in board_dir.glob("~*.lck"):
            lock.unlink()
        (self._ipc / "api.sock").unlink(missing_ok=True)
        _run(
            "docker", "run", "-d", "--name", self.name, "--user", "1000:1000",
            "-e", f"DISPLAY={self.display}", "-e", "HOME=/home/kicad",
            "-v", "/tmp/.X11-unix:/tmp/.X11-unix",
            "-v", f"{self._ipc}:/tmp/kicad",
            "-v", f"{board_dir}:/work",
            "-v", f"{self.home / '.config'}:/home/kicad/.config",
            self.image, "pcbnew", f"/work/{self.board.name}",
        )  # fmt: skip
        # Only a container this rig created is ours to remove (a name clash or a stale container is not).
        self._started = True
        self._wait_ready()

    def _x(self, *cmd: str) -> subprocess.CompletedProcess:
        return _run(*cmd, check=False, env={**os.environ, "DISPLAY": self.display})

    def _press(self, title: str, *keys: str) -> bool:
        wins = self._x("xdotool", "search", "--name", title).stdout.split()
        if not wins:
            return False
        self._x("xdotool", "windowfocus", "--sync", wins[-1])
        self._x("xdotool", "key", "--window", wins[-1], *keys)
        return True

    def _dismiss_setup_wizard(self) -> None:
        """KiCad shows 'KiCad Setup' on every start and answers API calls with 'not ready' until it
        is cancelled (Escape) and the 'Are you sure?' confirmation answered Yes (its default, Return).
        Keyboard and window-relative, so it does not depend on screen size."""
        if self._press("^KiCad Setup$", "Escape"):
            time.sleep(0.7)
        self._press("^Confirmation$", "Return")

    def _wait_ready(self) -> None:
        from kipy import KiCad

        deadline = time.monotonic() + READY_TIMEOUT_S
        last = "no attempt"
        while time.monotonic() < deadline:
            state = _run("docker", "inspect", "-f", "{{.State.Running}}", self.name, check=False).stdout.strip()
            if state != "true":
                raise RuntimeError(f"KiCad container exited: {_run('docker', 'logs', '--tail', '30', self.name, check=False).stderr}")
            self._dismiss_setup_wizard()
            if (self._ipc / "api.sock").exists():
                try:
                    kc = KiCad(socket_path=self.socket, timeout_ms=3000)
                    kc.get_version()
                    kc.get_board()
                    return
                except Exception as e:  # noqa: BLE001  not ready yet: wizard, still loading
                    last = repr(e)
            time.sleep(1.0)
        raise TimeoutError(f"KiCad API not ready after {READY_TIMEOUT_S:.0f} s (last: {last})")

    def restart(self) -> None:
        """Stop KiCad and start it again on the same board (fresh process, wizard handled again)."""
        self._remove_container()
        self._start_kicad()

    def _warn(self, step: str, exc: BaseException) -> None:
        print(f"kicad-rig: cleanup step '{step}' failed: {exc!r}", file=sys.stderr)

    def _remove_container(self) -> None:
        if not self._started:
            return
        try:
            _run("docker", "rm", "-f", self.name, check=False, timeout=CLEANUP_TIMEOUT_S)
        except (OSError, subprocess.SubprocessError) as e:
            self._warn("docker rm", e)
        finally:
            self._started = False

    def stop(self) -> None:
        """Release everything this rig started. Each step runs even if an earlier one fails;
        cleanup failures are reported on stderr and never replace the caller's exception."""
        self._remove_container()
        if self._xvfb is not None:
            try:
                self._xvfb.terminate()
                try:
                    self._xvfb.wait(5)
                except subprocess.TimeoutExpired:
                    self._xvfb.kill()
            except OSError as e:
                self._warn("Xvfb", e)
            finally:
                self._xvfb = None
        try:
            # --pull never: cleanup must not fetch the image; a missing local image is only a warning.
            _run(
                "docker", "run", "--rm", "--pull", "never", "--user", "0",
                "-v", f"{self._tmp}:/t", "--entrypoint", "rm", self.image, "-rf", "/t/home", "/t/ipc",
                check=False, timeout=CLEANUP_TIMEOUT_S,
            )
        except (OSError, subprocess.SubprocessError) as e:
            self._warn("root-owned cleanup", e)
        try:
            shutil.rmtree(self._tmp, ignore_errors=True)
        except OSError as e:
            self._warn("temp dir", e)

    # --- helpers ---------------------------------------------------------------------------
    def exec(self, *cmd: str) -> str:
        """Run a command inside the KiCad container (e.g. kicad-cli) and return its stdout."""
        return _run("docker", "exec", self.name, *cmd).stdout

    def screenshot(self, path: Path) -> None:
        _run("import", "-display", self.display, "-window", "root", str(path))
