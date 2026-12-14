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


def _dist(tmp_path, name, **fields):
    """A fake installed distribution (a .dist-info directory) on a private path."""
    d = tmp_path / f"{name}-1.0.dist-info"
    d.mkdir()
    lines = ["Metadata-Version: 2.4", f"Name: {name}", "Version: 1.0"]
    lines += [f"{k}: {v}" for k, v in fields.items() if k != "Classifier"]
    lines += [f"Classifier: {c}" for c in fields.get("Classifier", [])]
    (d / "METADATA").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return tmp_path


def _check_fake(tmp_path, monkeypatch, name, **fields):
    from importlib import metadata

    mod = _load()
    path = _dist(tmp_path, name, **fields)
    real = metadata.distribution
    monkeypatch.setattr(mod.metadata, "distribution", lambda n: metadata.PathDistribution(next(path.glob(f"{n}-*.dist-info"))) if list(path.glob(f"{n}-*.dist-info")) else real(n))
    return mod, mod.check([name])


def test_licence_check_passes_for_the_sidecar_closure():
    mod = _load()
    assert mod.check() == []
    names = {p["name"] for p in mod.collect()}
    assert {"kicad-python", "pynng", "protobuf", "zstandard", "jsonschema", "cffi"} <= names


def test_licence_check_flags_gpl(tmp_path, monkeypatch):
    mod, bad = _check_fake(tmp_path, monkeypatch, "gplthing", **{"License-Expression": "GPL-3.0-only"})
    assert bad == [("gplthing", "1.0", "GPL-3.0-only")]


def test_licence_check_flags_unknown_and_missing(tmp_path, monkeypatch):
    mod, bad = _check_fake(tmp_path, monkeypatch, "weird", **{"License": "Something Bespoke"})
    assert [b[0] for b in bad] == ["weird"]
    mod, bad = _check_fake(tmp_path, monkeypatch, "nolicence")
    assert [b[0] for b in bad] == ["nolicence"]


def test_spdx_or_needs_one_branch_and_needs_all(tmp_path, monkeypatch):
    mod = _load()
    allowed = mod.load_allowlist()["allowed"]
    assert mod.spdx_ok("MIT OR GPL-3.0-only", allowed)
    assert not mod.spdx_ok("MIT AND GPL-3.0-only", allowed)
    assert mod.spdx_ok("(MIT OR Apache-2.0) AND ISC", allowed)
    assert mod.spdx_ok("Apache-2.0 WITH LLVM-exception", allowed)
    assert not mod.spdx_ok("", allowed) and not mod.spdx_ok("unknown", allowed) and not mod.spdx_ok("MIT OR (", allowed)
    assert mod.spdx_ok("PSF-2.0", mod.load_allowlist()["allowed"] + mod.load_allowlist()["python_extra"])


def test_legacy_licence_names_map(tmp_path, monkeypatch):
    mod, bad = _check_fake(tmp_path, monkeypatch, "legacy", Classifier=["License :: OSI Approved :: MIT License"])
    assert bad == []
    mod, bad = _check_fake(tmp_path, monkeypatch, "legacy2", Classifier=["License :: OSI Approved :: GNU General Public License v3 (GPLv3)"])
    assert [b[0] for b in bad] == ["legacy2"]


MIT_C = "License :: OSI Approved :: MIT License"
APACHE_C = "License :: OSI Approved :: Apache Software License"
GPL_C = "License :: OSI Approved :: GNU General Public License v3 (GPLv3)"


def test_without_a_licence_expression_every_licence_classifier_must_be_allowed(tmp_path, monkeypatch):
    # classifiers are not alternatives: MIT next to GPL does not make the package MIT
    mod, bad = _check_fake(tmp_path, monkeypatch, "mitgpl", Classifier=[MIT_C, GPL_C])
    assert [b[0] for b in bad] == ["mitgpl"] and "GNU General Public License" in bad[0][2]
    mod, bad = _check_fake(tmp_path, monkeypatch, "gplmit", Classifier=[GPL_C, MIT_C])
    assert [b[0] for b in bad] == ["gplmit"]
    mod, bad = _check_fake(tmp_path, monkeypatch, "mitapache", Classifier=[MIT_C, APACHE_C, "Programming Language :: Python"])
    assert bad == []


def test_a_short_licence_field_does_not_hide_a_disallowed_classifier(tmp_path, monkeypatch):
    mod, bad = _check_fake(tmp_path, monkeypatch, "fieldmit", License="MIT", Classifier=[MIT_C, GPL_C])
    assert [b[0] for b in bad] == ["fieldmit"]
    mod, bad = _check_fake(tmp_path, monkeypatch, "fieldor", License="MIT OR Apache-2.0", Classifier=[MIT_C, APACHE_C])
    assert bad == []
    # a License-Expression is the package's own SPDX statement: its OR is honoured and classifiers are not consulted
    mod, bad = _check_fake(tmp_path, monkeypatch, "exprdual", **{"License-Expression": "MIT OR GPL-3.0-only", "Classifier": [MIT_C, GPL_C]})
    assert bad == []


def test_known_exception_is_listed_with_its_reason():
    allow = _load().load_allowlist()
    ex = {e["name"]: e for e in allow["exceptions"]}
    assert "shapely" in ex and "GEOS" in ex["shapely"]["reason"] and "R55" in ex["shapely"]["reason"]


def test_allowlist_json_is_what_notices_mjs_accepts():
    import json
    allow = json.loads((ROOT / "app" / "scripts" / "licence-allow.json").read_text(encoding="utf-8"))
    assert "MIT" in allow["allowed"] and "GPL-3.0-only" not in allow["allowed"]
