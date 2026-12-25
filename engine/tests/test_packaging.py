"""The sidecar manifest (R57): hashes the release check compares against the tree."""
import importlib.util
import json
from pathlib import Path

import tomllib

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


class _Dist:
    def __init__(self, name: str, version: str):
        self.metadata, self.version = {"Name": name}, version


def test_manifest_records_hashes_and_installed_versions(tmp_path, monkeypatch):
    # The build environment is faked: the engine-test CI job installs engine[dev] without PyInstaller, and the
    # manifest must record whatever the build environment holds, sorted by name, not what this test host holds.
    installed = [_Dist("scipy", "1.16.3"), _Dist("pyinstaller", "6.17.0"), _Dist("numpy", "2.3.5"),
                 _Dist("Shapely", "2.1.2"), _Dist("pyamg", "5.3.0")]
    monkeypatch.setattr(bs.metadata, "distributions", lambda: iter(installed))
    fixture(tmp_path)
    (tmp_path / "engine_out" / "engine").mkdir(parents=True)
    (tmp_path / "engine_out" / "engine" / "emsolver").write_bytes(b"binary")
    m = bs.write_manifest(tmp_path / "engine_out", "x86_64-unknown-linux-gnu", tmp_path)
    assert m == tmp_path / "engine_out" / "engine.manifest.json"
    d = json.loads(m.read_text())
    assert d["source_sha256"] == SRC_SHA and d["constraints_sha256"] == CONSTRAINTS_SHA
    assert d["triple"] == "x86_64-unknown-linux-gnu" and d["tree_sha256"] == bs.tree_hash(tmp_path / "engine_out" / "engine")
    assert list(d["dependencies"].items()) == [("numpy", "2.3.5"), ("pyamg", "5.3.0"), ("pyinstaller", "6.17.0"),
                                               ("scipy", "1.16.3"), ("Shapely", "2.1.2")]
    assert d["python"].count(".") == 2


def test_tree_hash_matches_the_app_side(tmp_path):
    """The digest dev-sidecar.mjs computes (app/src/devSidecar.test.ts has the same fixture and value)."""
    (tmp_path / "_internal").mkdir()
    (tmp_path / "_internal" / "lib.so").write_bytes(b"lib")
    assert bs.tree_hash(tmp_path) == "b43d6c55fd47d27d04d9e0e633dc962aef438e6f8cd92da185be938567221eef"
    (tmp_path / "_internal" / "lib.so").write_bytes(b"other")
    assert bs.tree_hash(tmp_path) != "b43d6c55fd47d27d04d9e0e633dc962aef438e6f8cd92da185be938567221eef"


def test_the_engine_is_a_folder_without_readline():
    args = bs.pyinstaller_args(Path("/tmp/w"))
    assert "--onedir" in args and "--onefile" not in args  # R55: the LGPL libraries stay replaceable files
    excluded = [args[i + 1] for i, a in enumerate(args) if a == "--exclude-module"]
    assert "readline" in excluded  # GPL-3.0


def test_pyinstaller_ships_the_package_data_files():
    """Files the engine reads with importlib.resources (mount_l_cases.json, plane_cases.json) go into the frozen
    sidecar."""
    import os

    args = bs.pyinstaller_args(Path("/tmp/work"))
    added = [args[i + 1] for i, a in enumerate(args) if a == "--add-data"]
    assert added == [f"{bs.SRC / src}{os.pathsep}{dest}" for src, dest in bs.DATA]
    for src, dest in bs.DATA:
        assert (bs.SRC / src).is_file()
        assert Path(src).parent.as_posix() == dest  # same place inside the bundle as in the package


def test_packaging_ships_the_local_sources():
    """The local solver's gate stamps its sources (correct.local_version reads each LOCAL_SOURCES file with
    importlib.resources): the frozen sidecar holds them as data, where a frozen module's source is not, or the gate
    fails closed there. Its recorded rows (local_cases.json, correct.load_local_cases) are package data too, in the
    sidecar and in the wheel (pyproject's package-data), or the gate fails closed on a missing record."""
    from emsolver.pdn.plane.local import LOCAL_SOURCES
    from emsolver.pdn.plane.local.correct import LOCAL_CASES_FILE

    for name in LOCAL_SOURCES:
        assert (f"emsolver/pdn/plane/local/{name}", "emsolver/pdn/plane/local") in bs.DATA, name
    assert (f"emsolver/pdn/{LOCAL_CASES_FILE}", "emsolver/pdn") in bs.DATA
    with open(ROOT / "engine" / "pyproject.toml", "rb") as f:
        package_data = tomllib.load(f)["tool"]["setuptools"]["package-data"]
    assert LOCAL_CASES_FILE in package_data["emsolver.pdn"]


def test_constraints_pin_kicad_python_closure():
    """Every distribution in kicad-python's closure (markers evaluated for this interpreter) has an exact pin."""
    spec = importlib.util.spec_from_file_location("py_notices", ROOT / "engine" / "packaging" / "py_notices.py")
    pn = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pn)
    pins = {}
    for line in (ROOT / "engine" / "packaging" / "sidecar-constraints.txt").read_text().splitlines():
        line = line.split("#")[0].split(";")[0].strip()
        if "==" in line:
            n, v = line.split("==")
            pins[n.strip().lower().replace("_", "-")] = v.strip()
    closure = pn.closure(["kicad-python"])
    assert {"kicad-python", "protobuf", "pynng", "cffi", "pycparser", "sniffio", "zstandard", "jsonschema"} <= set(closure)
    missing = {n for n in closure if n not in pins}
    assert not missing, f"unpinned: {sorted(missing)}"
    # Every pin satisfies what the closure requires of it (markers evaluated as `closure` does). The test jobs install
    # without the constraints, so comparing pins with installed versions would go red on any upstream release; exact
    # versions are enforced where they matter: pip -c in the build jobs, and the release check against the manifest.
    from packaging.requirements import Requirement
    for n, dist in closure.items():
        for text in dist.requires or []:
            req = Requirement(text)
            if req.marker is not None and not req.marker.evaluate({"extra": ""}):
                continue
            dep = req.name.lower().replace("_", "-")
            assert req.specifier.contains(pins[dep], prereleases=True), f"{dep}=={pins[dep]} breaks {n}: {text}"
    assert pins["kicad-python"] == "0.9.3"


def test_pyinstaller_args_freeze_the_link_dependencies():
    args = bs.pyinstaller_args(Path("/tmp/w"))
    joined = " ".join(args)
    for mod in ("kipy", "pynng"):
        assert f"--collect-all {mod}" in joined
    assert "--hidden-import pynng._nng" in joined or "--collect-all pynng" in joined
