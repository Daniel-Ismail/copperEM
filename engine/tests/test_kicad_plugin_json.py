"""The KiCad add-on's plugin.json (app/kicad-plugin) against KiCad's API plugin schema.

The schema is `api.v1.schema.json` copied verbatim from the kicad-python 0.9.3 wheel into app/kicad-plugin/schema/. The app
installs the shipped plugin.json on Linux and a Windows variant whose entrypoint is the launcher's `.exe` (the rule of
`kicad::plugin_json` in app/src-tauri/src/kicad.rs, which a Rust test holds equal to the shipped file): both are checked.
"""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest
from jsonschema import Draft7Validator

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "app" / "kicad-plugin"
SCHEMA = PLUGIN / "schema" / "api.v1.schema.json"
ICONS = ["icons/light-24.png", "icons/light-48.png", "icons/dark-24.png", "icons/dark-48.png"]


def _shipped() -> dict:
    return json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))


def windows_variant(doc: dict) -> dict:
    """The plugin.json written on Windows: every action's entrypoint is the launcher's `.exe`."""
    d = copy.deepcopy(doc)
    for action in d["actions"]:
        action["entrypoint"] = action["entrypoint"] + ".exe"
    return d


def _schema_errors(doc: dict) -> list[str]:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    Draft7Validator.check_schema(schema)
    return [f"{list(e.path)}: {e.message}" for e in Draft7Validator(schema).iter_errors(doc)]


def test_plugin_json_matches_kicad_schema():
    shipped = _shipped()
    assert _schema_errors(shipped) == []
    win = windows_variant(shipped)
    assert win["actions"][0]["entrypoint"] == "copperem-kicad.exe"
    assert _schema_errors(win) == []
    # the check has teeth: KiCad's schema rejects a plugin without a runtime and an unknown scope
    broken = copy.deepcopy(shipped)
    del broken["runtime"]
    broken["actions"][0]["scopes"] = ["board"]
    assert len(_schema_errors(broken)) == 2


def test_schema_is_the_kicad_python_copy():
    kipy = pytest.importorskip("kipy")
    wheel = Path(kipy.__file__).parent / "packaging" / "schemas" / "api.v1.schema.json"
    assert SCHEMA.read_bytes() == wheel.read_bytes()


def test_plugin_json_identifiers_and_copy():
    p = _shipped()
    assert p["$schema"] == "https://go.kicad.org/api/schemas/v1"
    assert p["identifier"] == "dev.copperem.kicad"
    assert p["name"] == "CopperEM"
    assert p["description"] == "Open the board in CopperEM and link the two (cross-probe, solve live board)."
    assert p["runtime"] == {"type": "exec"}
    assert p["actions"] == [
        {
            "identifier": "open",
            "name": "Open in CopperEM",
            "description": "Open this board in CopperEM and link the two",
            "show-button": True,
            "scopes": ["pcb"],
            "entrypoint": "copperem-kicad",
            "icons-light": ["icons/light-24.png", "icons/light-48.png"],
            "icons-dark": ["icons/dark-24.png", "icons/dark-48.png"],
        }
    ]


@pytest.mark.parametrize("variant", ["linux", "windows"])
def test_installed_folder_passes_kicad_pythons_own_validator(tmp_path, variant):
    """An add-on folder as the app installs it (plugin.json, icons, launcher) passes kipy.packaging.validate_plugin:
    the schema, a relative entrypoint that exists in the folder, and every icon file."""
    from kipy.packaging.validate import validate_plugin

    doc = _shipped() if variant == "linux" else windows_variant(_shipped())
    folder = tmp_path / "dev.copperem.kicad"
    (folder / "icons").mkdir(parents=True)
    (folder / "plugin.json").write_text(json.dumps(doc), encoding="utf-8")
    for icon in ICONS:
        shutil.copyfile(PLUGIN / icon, folder / icon)
    launcher = folder / doc["actions"][0]["entrypoint"]
    launcher.write_bytes(b"launcher")
    launcher.chmod(0o755)
    report = validate_plugin(folder)
    assert [m.message for m in report.errors] == []
    assert not Path(doc["actions"][0]["entrypoint"]).is_absolute()


def test_icons_are_png_at_24_and_48_px():
    for icon in ICONS:
        data = (PLUGIN / icon).read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n", icon
        width = int.from_bytes(data[16:20], "big")
        height = int.from_bytes(data[20:24], "big")
        size = 24 if icon.endswith("-24.png") else 48
        assert (width, height) == (size, size), icon
