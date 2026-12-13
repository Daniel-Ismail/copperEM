"""The sidecar manifest (R57): hashes the release check compares against the tree."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("build_sidecar", ROOT / "engine" / "packaging" / "build_sidecar.py")
bs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bs)

# The same fixture and digests as app/src/devSidecar.test.ts: the two implementations must agree.
SRC_SHA = "8d0af646a178ede48f801a92e2032614c02b2b11686261f8a7b7eb78629e1085"
CONSTRAINTS_SHA = "52067b38f485e99270078a6abc810ac9b4b064db1b7b0d5e25d59b74b02a5ef9"


def fixture(root: Path) -> None:
    (root / "engine" / "src" / "pkg" / "sub").mkdir(parents=True)
    (root / "engine" / "src" / "pkg" / "__pycache__").mkdir()
    (root / "engine" / "packaging").mkdir(parents=True)
    (root / "engine" / "src" / "pkg" / "a.py").write_bytes(b"a = 1\n")
    (root / "engine" / "src" / "pkg" / "sub" / "b.py").write_bytes(b"b = 2\n")
    (root / "engine" / "src" / "pkg" / "__pycache__" / "a.pyc").write_bytes(b"junk")
    (root / "engine" / "packaging" / "sidecar-constraints.txt").write_bytes(b"numpy==1.0\n")


def test_hashes_match_the_documented_algorithm(tmp_path):
    fixture(tmp_path)
    assert bs.source_hash(tmp_path) == SRC_SHA  # sorted paths, "<posix path>\0<bytes>\0", no __pycache__
    assert bs.constraints_hash(tmp_path) == CONSTRAINTS_SHA


def test_source_hash_changes_with_content_and_ignores_bytecode(tmp_path):
    fixture(tmp_path)
    (tmp_path / "engine" / "src" / "pkg" / "__pycache__" / "a.pyc").write_bytes(b"other")
    assert bs.source_hash(tmp_path) == SRC_SHA
    (tmp_path / "engine" / "src" / "pkg" / "a.py").write_bytes(b"a = 2\n")
    assert bs.source_hash(tmp_path) != SRC_SHA


def test_manifest_records_hashes_and_installed_versions(tmp_path):
    fixture(tmp_path)
    binary = tmp_path / "emsolver-x86_64-unknown-linux-gnu"
    binary.write_bytes(b"binary")
    m = bs.write_manifest(binary, "x86_64-unknown-linux-gnu", tmp_path)
    assert m == binary.with_name("emsolver-x86_64-unknown-linux-gnu.manifest.json")
    d = json.loads(m.read_text())
    assert d["source_sha256"] == SRC_SHA and d["constraints_sha256"] == CONSTRAINTS_SHA
    assert d["triple"] == "x86_64-unknown-linux-gnu" and d["binary_sha256"]
    assert {"numpy", "scipy", "shapely", "pyamg", "pyinstaller"} <= set(d["dependencies"])
    assert d["python"].count(".") == 2
