"""The frozen engine: builds the PyInstaller sidecar and talks to it over stdio (slow; run with -m sidecar)."""
import importlib.util
import json
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import emsolver

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "examples" / "demo" / "demo.kicad_pcb"
RAIL = {"net": "+0V85_CORE", "voltage": 0.85, "source": {"ref": "U3"},
        "sinks": [{"ref": "U1", "current_a": 9.0}, {"ref": "U5", "current_a": 2.5}], "budget_pct": 3.0,
        "load_step_a": 3.0, "vrm": {"r_ohm": 0.5e-3, "l_h": 0.8e-9}}

spec = importlib.util.spec_from_file_location("build_sidecar", ROOT / "engine" / "packaging" / "build_sidecar.py")
bs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bs)

pytestmark = pytest.mark.sidecar


@pytest.fixture(scope="module")
def sidecar(tmp_path_factory):
    out = tmp_path_factory.mktemp("sidecar")
    done = subprocess.run([sys.executable, str(ROOT / "engine" / "packaging" / "build_sidecar.py"), "--out", str(out)],
                          capture_output=True, text=True, timeout=1800)
    assert done.returncode == 0, done.stderr[-3000:]
    path = Path(done.stdout.strip().splitlines()[-1])
    assert path.parent == out / "engine" and path.is_file()
    return path


def test_frozen_engine_selftest_passes(sidecar):
    """pyamg never runs on the demo (every solve is a direct spsolve), so the self-test is what proves it is frozen in."""
    done = subprocess.run([str(sidecar), "selftest"], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr[-2000:]
    r = json.loads(done.stdout.strip().splitlines()[-1])
    assert r["ok"] is True and all(c["ok"] for c in r["checks"].values()), r
    assert set(r["checks"]) == {"pyamg", "scipy", "shapely", "kipy", "pynng", "zstandard"}
    assert all(r["versions"][k] for k in ("python", "numpy", "scipy", "shapely", "pyamg", "kicad-python", "pynng", "zstandard"))


def test_build_wrote_a_manifest_that_matches_the_tree(sidecar):
    m = json.loads((sidecar.parents[1] / "engine.manifest.json").read_text())
    assert m["tree_sha256"] == bs.tree_hash(sidecar.parent)
    assert m["source_sha256"] == bs.source_hash() and m["constraints_sha256"] == bs.constraints_hash()
    deps = {k.lower(): v for k, v in m["dependencies"].items()}
    assert deps["pyamg"] and deps["pyinstaller"]


def test_the_lgpl_libraries_are_separate_replaceable_files(sidecar):
    """R55: GEOS is one shared library each for libgeos and libgeos_c, once, and the engine really loads that file."""
    libs = [p for p in sidecar.parent.rglob("*") if p.is_file() and p.name.startswith(("libgeos", "geos"))]
    assert len(libs) == 2 and all(p.parent.name.lower() == "shapely.libs" and not p.is_symlink() for p in libs), libs
    moved = libs[0].with_name("moved.bak")
    libs[0].rename(moved)
    try:
        done = subprocess.run([str(sidecar), "selftest"], capture_output=True, text=True, timeout=120)
        assert done.returncode != 0, "the engine runs without the GEOS in shapely.libs, so replacing it would do nothing"
    finally:
        moved.rename(libs[0])


class Rpc:
    """A frozen `serve` process; every read has a deadline and the process is killed if the test ends or hangs."""

    def __init__(self, path: Path):
        self.p = subprocess.Popen([str(path), "serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self.n = 0
        self.lines: queue.Queue = queue.Queue()
        threading.Thread(target=lambda: [self.lines.put(line) for line in self.p.stdout], daemon=True).start()

    def call(self, method, timeout=180, **params):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n")
        self.p.stdin.flush()
        end = time.monotonic() + timeout
        while True:
            try:
                line = self.lines.get(timeout=max(0.1, end - time.monotonic()))
            except queue.Empty:
                raise TimeoutError(f"{method}: no reply within {timeout} s") from None
            msg = json.loads(line)
            if msg.get("id") == self.n:
                assert "error" not in msg, msg
                return msg["result"]

    def close(self) -> int | None:
        """Ends the engine we started: closing stdin is the clean exit; kill only if it is still running at the deadline."""
        try:
            self.p.stdin.close()
        except OSError:
            pass
        try:
            return self.p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()
            return None


def test_frozen_engine_solves_the_demo(sidecar):
    rpc = Rpc(sidecar)
    try:
        assert rpc.call("engine.version")["version"] == emsolver.__version__
        board = rpc.call("board.open", path=str(DEMO))
        assert board["board_id"]
        job = rpc.call("dc.run", board_id=board["board_id"], rail=RAIL)["job_id"]
        assert rpc.call("dc.result", job_id=job)["converged"] is True
        assert rpc.call("pdn.run", board_id=board["board_id"], rail=RAIL)  # shapely + scipy.linalg paths too
    finally:
        code = rpc.close()  # a failure above is not masked: no assert in this block
    assert code == 0, "the frozen engine did not exit cleanly on stdin EOF"


def test_frozen_link_answers_status_and_exits_on_eof(sidecar):
    """`emsolver link` in the frozen binary: link.status reports state off with no KiCad, and stdin EOF ends it."""
    p = subprocess.Popen([str(sidecar), "link"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        out, _ = p.communicate('{"jsonrpc":"2.0","id":1,"method":"link.status"}\n', timeout=60)
    finally:
        p.kill()
    reply = json.loads(out.strip().splitlines()[0])
    assert reply["result"]["state"] == "off", reply
    assert p.returncode == 0
