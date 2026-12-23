"""tools/release/check_version.py: one version in every file, and the release tag must be it."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("check_version", ROOT / "tools" / "release" / "check_version.py")
cv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cv)


def test_every_file_has_the_same_version():
    assert len(set(cv.versions().values())) == 1, cv.versions()


def test_the_tag_must_be_the_version(capsys):
    version = cv.versions()["app/package.json"]
    assert cv.main([f"v{version}"]) == 0
    assert capsys.readouterr().out.strip() == version
    assert cv.main(["v99.0.0"]) == 1 and cv.main([version]) == 1


def test_a_file_left_behind_fails(monkeypatch, capsys):
    monkeypatch.setattr(cv, "versions", lambda: {"a": "1.0.0", "b": "1.1.0"})
    assert cv.main([]) == 1
    assert "1.1.0  b" in capsys.readouterr().err
