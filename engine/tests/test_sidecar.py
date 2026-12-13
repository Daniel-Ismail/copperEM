"""The frozen engine: builds the PyInstaller sidecar and talks to it over stdio (slow; run with -m sidecar)."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "examples" / "demo" / "demo.kicad_pcb"
RAIL = {"net": "+0V85_CORE", "voltage": 0.85, "source": {"ref": "U3"},
        "sinks": [{"ref": "U1", "current_a": 9.0}, {"ref": "U5", "current_a": 2.5}], "budget_pct": 3.0,
        "load_step_a": 3.0, "vrm": {"r_ohm": 0.5e-3, "l_h": 0.8e-9}}

pytestmark = pytest.mark.sidecar


@pytest.fixture(scope="module")
def sidecar(tmp_path_factory):
    out = tmp_path_factory.mktemp("sidecar")
    done = subprocess.run([sys.executable, str(ROOT / "engine" / "packaging" / "build_sidecar.py"), "--out", str(out)],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-3000:]
    path = Path(done.stdout.strip().splitlines()[-1])
    assert path.parent == out and path.is_file()
    return path


def test_frozen_engine_solves_the_demo(sidecar):
    p = subprocess.Popen([str(sidecar), "serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
    n = 0

    def call(method, **params):
        nonlocal n
        n += 1
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": method, "params": params}) + "\n")
        p.stdin.flush()
        while True:
            msg = json.loads(p.stdout.readline())
            if msg.get("id") == n:
                assert "error" not in msg, msg
                return msg["result"]

    try:
        assert call("engine.version")["version"] == "0.1.0"
        board = call("board.open", path=str(DEMO))
        assert board["board_id"]
        job = call("dc.run", board_id=board["board_id"], rail=RAIL)["job_id"]
        assert call("dc.result", job_id=job)["converged"] is True
        pdn = call("pdn.run", board_id=board["board_id"], rail=RAIL)  # shapely + scipy.linalg paths too
        assert pdn
    finally:
        p.stdin.close()
        assert p.wait(timeout=30) == 0
