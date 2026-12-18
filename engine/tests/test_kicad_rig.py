"""Unit tests for the KiCad rig's lifecycle and cleanup, without Docker (tools/kicad-rig/rig.py)."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RIG_PATH = ROOT / "tools" / "kicad-rig" / "rig.py"


def _load_rig():
    spec = importlib.util.spec_from_file_location("kicad_rig_unit", RIG_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _board(tmp_path: Path) -> Path:
    board = tmp_path / "demo.kicad_pcb"
    board.write_text("(kicad_pcb)\n")
    return board


def test_stop_does_not_remove_a_container_it_did_not_start(monkeypatch, tmp_path):
    rig_mod = _load_rig()
    calls: list[tuple] = []

    def fake_run(*cmd, **kw):
        calls.append(cmd)
        if cmd[:2] == ("docker", "run") and "--name" in cmd:
            raise subprocess.CalledProcessError(125, cmd, stderr="Conflict. The container name is already in use")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(rig_mod, "_run", fake_run)
    monkeypatch.setattr(rig_mod.KicadRig, "_start_x", lambda self: None)
    with pytest.raises(subprocess.CalledProcessError), rig_mod.KicadRig(_board(tmp_path)):
        pass
    assert not [c for c in calls if c[:2] == ("docker", "rm")]


def test_stop_runs_every_step_when_one_fails(monkeypatch, tmp_path):
    rig_mod = _load_rig()

    def fake_run(*cmd, **kw):
        if cmd[:3] == ("docker", "rm", "-f"):
            raise subprocess.TimeoutExpired(cmd, 120)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    class FakeXvfb:
        terminated = False

        def terminate(self):
            self.terminated = True

        def wait(self, timeout):
            return 0

        def kill(self):
            pass

    monkeypatch.setattr(rig_mod, "_run", fake_run)
    rig = rig_mod.KicadRig(_board(tmp_path))
    rig._started = True
    xvfb = FakeXvfb()
    rig._xvfb = xvfb
    tmp = rig._tmp
    rig.stop()
    assert xvfb.terminated
    assert not tmp.exists()


def test_enter_failure_keeps_the_original_error(monkeypatch, tmp_path):
    rig_mod = _load_rig()

    def boom(self):
        raise RuntimeError("boom")

    def fake_run(*cmd, **kw):
        raise FileNotFoundError(2, "No such file or directory: 'docker'")

    monkeypatch.setattr(rig_mod.KicadRig, "_start_x", boom)
    monkeypatch.setattr(rig_mod, "_run", fake_run)
    with pytest.raises(RuntimeError, match="boom"), rig_mod.KicadRig(_board(tmp_path)):
        pass


def _start_with_fake_docker(monkeypatch, tmp_path, **kw):
    rig_mod = _load_rig()
    calls: list[tuple] = []

    def fake_run(*cmd, **k):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(rig_mod, "_run", fake_run)
    monkeypatch.setattr(rig_mod.KicadRig, "_wait_ready", lambda self: None)
    rig = rig_mod.KicadRig(_board(tmp_path), **kw)
    rig._start_kicad()
    run = next(c for c in calls if c[:2] == ("docker", "run") and "--name" in c)
    return rig, run


def test_docker_command_umask_wrapper_and_mounts(monkeypatch, tmp_path):
    """KiCad runs as uid 1000 and the host user may be another one (the CI runner is 1001): pcbnew starts with umask 000 so the
    API socket, lock files and saved boards are writable by the host, and every mount is the one the tests rely on."""
    rig, run = _start_with_fake_docker(monkeypatch, tmp_path)
    img = run.index(rig.image)
    assert run[img - 2:img] == ("--entrypoint", "sh")  # options come before the image
    assert run[img + 1:] == ("-c", 'umask 000; exec pcbnew "$0"', rig.board_in_kicad)
    assert run[run.index("--user") + 1] == "1000:1000"
    vols = [run[i + 1] for i, a in enumerate(run) if a == "-v"]
    assert f"{rig._ipc}:/tmp/kicad" in vols
    assert f"{rig.board.parent}:/work" in vols
    assert f"{rig.home / '.config'}:/home/kicad/.config" in vols
    assert "/tmp/.X11-unix:/tmp/.X11-unix" in vols


def test_docker_command_documents_and_extra_mounts(monkeypatch, tmp_path):
    extra = tmp_path / "stub"
    extra.mkdir()
    rig, run = _start_with_fake_docker(monkeypatch, tmp_path, documents=True, mounts=((extra, "/stub"),))
    vols = [run[i + 1] for i, a in enumerate(run) if a == "-v"]
    assert f"{rig.documents_dir}:/home/kicad/.local/share/kicad" in vols
    assert f"{extra}:/stub" in vols


def test_host_dirs_are_writable_by_uid_1000_whatever_the_host_umask(monkeypatch, tmp_path):
    import os
    import stat

    old = os.umask(0o077)  # a strict host umask must not leak into what the container user needs
    try:
        board = _board(tmp_path)
        board.chmod(0o600)
        rig, _ = _start_with_fake_docker(monkeypatch, tmp_path, documents=True)
    finally:
        os.umask(old)
    dirs = [rig._tmp, rig._ipc, rig.home, rig.home / ".config", rig.home / ".config" / "kicad",
            rig.home / ".config" / "kicad" / "10.0", rig.board.parent, rig.home / ".local", rig.home / ".local" / "share",
            rig.documents_dir, rig.documents_dir / "10.0", rig.plugins_dir]
    for d in dirs:
        assert stat.S_IMODE(d.stat().st_mode) == 0o777, d
    for f in (rig.board, rig.home / ".config" / "kicad" / "10.0" / "kicad_common.json"):
        assert stat.S_IMODE(f.stat().st_mode) & 0o666 == 0o666, f
    rig.stop()


def test_restart_does_not_chmod_what_kicad_rewrote_as_another_user(monkeypatch, tmp_path):
    """CI runs the rig as uid 1001 and KiCad as uid 1000. KiCad replaces kicad_common.json while it runs, so on a restart
    that file is not the runner's, and chmod on it is EPERM (root never sees this). The restart must not need it."""
    import errno
    import json
    import os
    import stat

    rig, _ = _start_with_fake_docker(monkeypatch, tmp_path, documents=True)
    cfg = rig.home / ".config" / "kicad" / "10.0" / "kicad_common.json"
    # KiCad (umask 000) writes its settings to a new file and renames it over the old one, and leaves a board lock
    new = cfg.with_name("kicad_common.json.kicad")
    new.write_text('{"api": {"enable_server": true}, "window": {"x": 10}}')
    new.chmod(0o666)
    os.replace(new, cfg)
    lock = rig.board.parent / f"~{rig.board.name}.lck"
    lock.write_text("pcbnew")
    lock.chmod(0o666)
    foreign = {(str(p), p.stat().st_ino) for p in (cfg, lock)}  # owned by uid 1000: path + inode, as the kernel sees it
    real_chmod = os.chmod

    def chmod(path, mode, *a, **kw):
        if (str(path), os.stat(path).st_ino) in foreign:
            raise PermissionError(errno.EPERM, "Operation not permitted", str(path))
        return real_chmod(path, mode, *a, **kw)

    monkeypatch.setattr(os, "chmod", chmod)
    rig.restart()
    assert json.loads(cfg.read_text()) == {"api": {"enable_server": True}}
    assert stat.S_IMODE(cfg.stat().st_mode) & 0o666 == 0o666
    assert not lock.exists()
    rig.stop()
