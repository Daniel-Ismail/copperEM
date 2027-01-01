"""The [si] table: read, written back, refused."""

import pytest
from emsolver.project import ProjectError, load_project, project_to_dict, save_project
from emsolver.si.spec import SiError, si_from_dict, si_to_dict
from si_boards import MM  # noqa: F401  (the tests' path set-up)

SI = {"series": ["C1"], "etch_um": 18.0, "mask_eps_r": 3.5,
      "targets": [{"label": "Clocks", "kind": "diff", "ohm": 100.0, "tol_pct": 10.0, "rise_ps": 80.0, "skew_ps": 2.0,
                   "confirmed": True, "pairs": [["A_P", "A_N"]]},
                  {"label": "Bus", "kind": "single", "ohm": 50.0, "tol_pct": 10.0, "confirmed": False, "nets": ["D0", "D1"]}],
      "groups": [{"name": "DQ", "limit": 10.0, "unit": "ps", "start": "U1", "end": "U2", "reference": "D0", "confirmed": True,
                  "nets": ["D0", "D1"]}],
      "accepted": [{"net": "D0", "layer": "F.Cu", "x_mm": 1.5, "y_mm": -2.0, "length_mm": 1.0, "reason": "slow signal"}]}
RAIL = {"net": "V", "voltage": 1.0, "source": {"ref": "U1"}, "sinks": [{"ref": "U2", "current_a": 1.0}]}


def test_settings_survive_the_file(tmp_path):
    f = tmp_path / "p.toml"
    save_project(f, "b.kicad_pcb", [RAIL], {}, None, None, SI)
    assert f.read_text().startswith("version = 3\n")
    assert si_to_dict(load_project(f).si) == SI
    assert project_to_dict(load_project(f))["si"] == SI


def test_a_project_without_signals_is_written_as_before(tmp_path):
    a, b, c = (tmp_path / n for n in ("a.toml", "b.toml", "c.toml"))
    save_project(a, "b.kicad_pcb", [RAIL], {})
    save_project(b, "b.kicad_pcb", [RAIL], {}, None, None, None)
    save_project(c, "b.kicad_pcb", [RAIL], {}, None, None, {"targets": [], "groups": []})
    assert a.read_bytes() == b.read_bytes() == c.read_bytes() and a.read_text().startswith("version = 1\n")
    assert "si" not in project_to_dict(load_project(a))


def test_an_si_table_in_an_older_version_is_refused(tmp_path):
    f = tmp_path / "p.toml"
    save_project(f, "b.kicad_pcb", [RAIL], {}, None, None, SI)
    f.write_text(f.read_text().replace("version = 3", "version = 2"))
    with pytest.raises(ProjectError, match="version = 3"):
        load_project(f)


@pytest.mark.parametrize(("change", "text"), [
    (lambda d: d["targets"][0].pop("tol_pct"), "missing 'tol_pct'"),
    (lambda d: d["targets"][0].update(ohm=0), "'ohm' must be a number above 0"),
    (lambda d: d["targets"][0].update(ohm=float("nan")), "'ohm' must be a number"),
    (lambda d: d["targets"][0].update(ohm=True), "'ohm' must be a number"),
    (lambda d: d["targets"][0].update(tol_pct=100), "below 100"),
    (lambda d: d["targets"][0].update(pairs=[["A", "A"]]), "two different"),
    (lambda d: d["targets"][0].update(pairs=[]), "names no pair"),
    (lambda d: d["targets"][1].update(pairs=[["A", "B"]]), "takes 'nets'"),
    (lambda d: d["targets"][1].update(nets=["A_P"]), "A_P has two impedance targets"),
    (lambda d: d["targets"][1].update(label="Clocks"), "two impedance targets are called Clocks"),
    (lambda d: d["groups"][0].update(unit="mil"), "'unit'"),
    (lambda d: d["groups"][0].update(nets=["D0"]), "at least two signals"),
    (lambda d: d["groups"][0].update(reference="D9"), "D9 is not in the group"),
    (lambda d: d["accepted"][0].update(reason=" "), "write the reason"),
    (lambda d: d.update(mask_eps_r=0.5), "1 or more"),
    (lambda d: d.update(colour="red"), "unknown setting 'colour'"),
])
def test_wrong_settings_are_refused_with_the_reason(change, text):
    import copy

    d = copy.deepcopy(SI)
    change(d)
    with pytest.raises(SiError, match=text):
        si_from_dict(d)
