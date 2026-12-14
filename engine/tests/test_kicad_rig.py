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
