"""Real KiCad 10 for tests: pcbnew in Docker on a private Xvfb, with the API socket in a temp dir.

Dev/test tooling only (never bundled). Needs docker, Xvfb, xdotool and ImageMagick `import` on the
host, and `kicad-python` for the readiness check. Stops only what it started.
"""

from __future__ import annotations

import itertools
import json
import os
import re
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
CONTAINER_HOME = "/home/kicad"
# KiCad's API token is a KIID (a uuid): saved logs mask anything shaped like one (board item uuids too, which is fine).
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def _share(path: Path, mode: int) -> None:
    """Give `path` at least `mode`, so KiCad (uid 1000) can use it whatever the host umask. chmod only when bits are
    missing: a path KiCad created runs under umask 000 and has them, and is not the runner's to chmod (EPERM)."""
    if path.stat().st_mode & mode != mode:
        path.chmod(mode)


def _free_display() -> int:
    for n in range(200, 400):
        if not Path(f"/tmp/.X11-unix/X{n}").exists() and not Path(f"/tmp/.X{n}-lock").exists():
            return n
    raise RuntimeError("no free X display number between :200 and :399")


def _run(*cmd: str, check: bool = True, timeout: float = 120.0, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=check, capture_output=True, text=True, timeout=timeout, **kw)


class KicadRig:
    """Context manager: `with KicadRig(board) as rig:`; KiCad has `board` open and its API ready.

    `same_path`: the board's folder is mounted at its own host path, so KiCad's board path is the host path (the app compares
    the two to know it is linked to the board it has open); otherwise it is mounted at /work.
    `documents`: KiCad's documents folder `~/.local/share/kicad` is the host folder `rig.home/.local/share/kicad`, so an add-on
    written to `rig.plugins_dir` before the rig starts is the add-on KiCad loads.
    `mounts`: more (host folder, container path) bind mounts.
    """

    def __init__(self, board: Path, image: str | None = None, *, same_path: bool = False, documents: bool = False,
                 mounts: tuple[tuple[Path, str], ...] = ()):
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
        self._documents = documents
        self._mounts = tuple((Path(h), c) for h, c in mounts)
        # where KiCad sees the board, and (with `documents`) the host folder that is KiCad's user plugins folder
        self.board_dir_in_kicad = str(self.board.parent) if same_path else "/work"
        self.board_in_kicad = f"{self.board_dir_in_kicad}/{self.board.name}"
        self.documents_dir = self.home / ".local" / "share" / "kicad"
        self.plugins_dir = self.documents_dir / "10.0" / "plugins"
        self._started = False  # True only once `docker run` for self.name has succeeded

    # --- lifecycle -------------------------------------------------------------------------
    def __enter__(self):
        try:
            self._start_x()
            self._start_kicad()
        except BaseException:
            self._dump_failed_start()
            self.stop()
            raise
        return self

    def _dump_failed_start(self) -> None:
        """A start that failed (KiCad never ready, the wizard not dismissed, ...) leaves what the screen and KiCad showed in
        `KICAD_RIG_ARTIFACTS`, when that names a folder (the CI job's artifact)."""
        folder = os.environ.get("KICAD_RIG_ARTIFACTS")
        if not folder or not self.display:
            return
        try:
            self.dump(Path(folder), f"{self.name}-start-failed")
        except Exception as e:  # noqa: BLE001  best effort: the start's own error is the one raised
            self._warn("dump after a failed start", e)

    def __exit__(self, *exc) -> None:
        self.stop()

    def _start_x(self) -> None:
        n = _free_display()
        # -noreset: by default Xvfb resets when its last client disconnects. restart() kills KiCad (the only client), and
        # a pcbnew started during that reset dies with "Unable to initialize GTK+, is DISPLAY set properly?".
        self._xvfb = subprocess.Popen(
            ["Xvfb", f":{n}", "-screen", "0", "1600x1000x24", "-nolisten", "tcp", "-noreset"],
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
        self._ipc.mkdir(exist_ok=True)
        for d in (self.home, self.home / ".config", self.home / ".config" / "kicad", cfg, self._ipc):
            _share(d, 0o777)
        # A new file renamed over the old one: after a run, KiCad (uid 1000) has replaced kicad_common.json with its own,
        # which a non-root runner can neither chmod nor be sure to write; the folder is the rig's, so the rename is allowed.
        fresh = cfg / ".kicad_common.json.rig"
        fresh.write_text(json.dumps({"api": {"enable_server": True}}))
        fresh.chmod(0o666)
        os.replace(fresh, cfg / "kicad_common.json")
        board_dir = self.board.parent
        _share(board_dir, 0o777)
        _share(self.board, 0o666)
        for lock in board_dir.glob("~*.lck"):
            lock.unlink()
        (self._ipc / "api.sock").unlink(missing_ok=True)
        extra: list[str] = []
        if self._documents:
            # KiCad (uid 1000) writes its own folders here: every level the rig creates is world-writable
            self.plugins_dir.mkdir(parents=True, exist_ok=True)
            for d in (self.home / ".local", self.home / ".local" / "share", self.documents_dir, self.documents_dir / "10.0",
                      self.plugins_dir):
                _share(d, 0o777)
            extra += ["-v", f"{self.documents_dir}:{CONTAINER_HOME}/.local/share/kicad"]
        for host, inside in self._mounts:
            extra += ["-v", f"{host}:{inside}"]
        _run(
            "docker", "run", "-d", "--name", self.name, "--user", "1000:1000",
            "-e", f"DISPLAY={self.display}", "-e", f"HOME={CONTAINER_HOME}",
            "-v", "/tmp/.X11-unix:/tmp/.X11-unix",
            "-v", f"{self._ipc}:/tmp/kicad",
            "-v", f"{board_dir}:{self.board_dir_in_kicad}",
            "-v", f"{self.home / '.config'}:{CONTAINER_HOME}/.config",
            *extra,
            # KiCad runs as uid 1000 and the host user may be another (the CI runner is 1001): umask 000 makes the API socket,
            # lock files, saved boards and anything else KiCad creates in a mounted folder writable by the host (connecting to a
            # unix socket needs write permission on it, and nng does not chmod it).
            "--entrypoint", "sh", self.image, "-c", 'umask 000; exec pcbnew "$0"', self.board_in_kicad,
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

    def xdotool(self, *args: str) -> subprocess.CompletedProcess:
        """xdotool on the rig's display (not checked: the caller reads returncode/stdout)."""
        return self._x("xdotool", *args)

    def logs(self) -> str:
        """KiCad's stdout and stderr so far (`docker logs`), with anything shaped like a uuid (the API token) masked."""
        r = _run("docker", "logs", self.name, check=False, timeout=CLEANUP_TIMEOUT_S)
        return _UUID.sub("<uuid>", r.stdout + r.stderr)

    def dump(self, folder: Path, tag: str) -> None:
        """Best effort, for debugging a CI run: `<tag>-screen.png` and `<tag>-kicad.log` (masked) in `folder`."""
        folder.mkdir(parents=True, exist_ok=True)
        steps = (("screen", lambda: self.screenshot(folder / f"{tag}-screen.png")),
                 ("log", lambda: (folder / f"{tag}-kicad.log").write_text(self.logs(), encoding="utf-8")))
        for what, step in steps:
            try:
                step()
            except (OSError, subprocess.SubprocessError) as e:
                self._warn(f"dump {what}", e)
