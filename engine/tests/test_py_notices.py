import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load():
    spec = importlib.util.spec_from_file_location("py_notices", ROOT / "engine" / "packaging" / "py_notices.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["py_notices"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_notices_cover_the_frozen_packages_with_licence_text():
    pkgs = {p["name"]: p for p in _load().collect()}
    assert {"numpy", "scipy", "shapely", "pyamg"} <= set(pkgs)
    for name in ("numpy", "scipy", "shapely", "pyamg"):
        p = pkgs[name]
        assert p["version"] and p["license"], name
        assert any(len(t["text"]) > 200 for t in p["texts"]), f"{name} has no licence text"
    assert "pyinstaller" not in pkgs  # a build tool, reported separately
