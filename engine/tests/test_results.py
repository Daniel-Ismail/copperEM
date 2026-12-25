"""validation_status: "validated" only when no unvalidated-level condition applies (I5)."""

import dataclasses
import json
from pathlib import Path

import pytest
from cases import strip_board

from emsolver.dc import network, run_dc
from emsolver.io.kicad import load_kicad_pcb
from emsolver.pdn import Decap, Vrm, detect_decaps, run_pdn
from emsolver.pipeline import apply_decap_overrides
from emsolver.project import load_project
from emsolver.results import validation_status

ROOT = Path(__file__).resolve().parents[2]
DEMO_B = load_kicad_pcb(ROOT / "examples" / "demo" / "demo.kicad_pcb")
DATA = Path(__file__).parent / "data"


def _severity(warnings, fragment):
    return next(w for w in warnings if fragment in w).severity


@pytest.fixture(scope="module")
def strip_dc():
    return run_dc(*strip_board(20e-3, 1e-3, 35e-6))


def test_clean_converged_run_is_validated(strip_dc):
    assert strip_dc.converged and not strip_dc.warnings
    assert validation_status({"N": strip_dc}, {}) == "validated"


def test_default_stackup_is_unvalidated(strip_dc):
    b = load_kicad_pcb(DATA / "xform_ref.kicad_pcb")  # KiCad 7 board without a stackup section
    assert _severity(b.warnings, "no stackup") == "unvalidated"
    assert "no stackup in file" in validation_status({"N": strip_dc}, {}, b.warnings)


def test_unfilled_zone_counts_only_on_a_solved_net(strip_dc):
    assert _severity(DEMO_B.warnings, "has no fill") == "unvalidated"  # zone GND/B.Cu
    assert validation_status({"N": strip_dc}, {}, DEMO_B.warnings) == "validated"
    # the PDN of +0V85_CORE uses GND (its ref_net) for the cavity: GND is a solved net there
    decaps = [Decap("C", 4, 100e-9, 0.02, 0.5e-9, 1.0, "user", True)]
    pdn = run_pdn(DEMO_B, "+0V85_CORE", "GND", "U1", decaps, Vrm(1e-3, 1e-9, "user"), 0.85, 0.5, 0.1, 1e6)
    assert "zone GND/B.Cu has no fill" in validation_status({}, {"+0V85_CORE": pdn}, DEMO_B.warnings)


def test_cell_cap_is_unvalidated(monkeypatch):
    monkeypatch.setattr(network, "MAX_CELLS_PER_LAYER", 1500)
    res = run_dc(*strip_board(20e-3, 1e-3, 35e-6))
    assert _severity(res.warnings, "cell size raised") == "unvalidated"
    assert "cell size raised" in validation_status({"N": res}, {})


def test_not_converged_is_unvalidated(strip_dc):
    from dataclasses import replace
    bad = replace(strip_dc, converged=False, warnings=[])  # even with its warning lost
    assert "DC N not converged" in validation_status({"N": bad}, {})


KICAD_APPROX = """(kicad_pcb (version 20240108) (generator "pcbnew")
  (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
  (setup (stackup (layer "F.Cu" (type "copper") (thickness 0.035))
    (layer "dielectric 1" (type "core") (thickness 1.5) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
    (layer "B.Cu" (type "copper") (thickness 0.035))))
  (net 0 "") (net 1 "VIN")
  (footprint "R:R_0402" (layer "F.Cu") (at 10 10)
    (property "Reference" "R1" (at 0 0 0) (layer "F.SilkS"))
    (pad "1" thru_hole circle (at 0 0) (size 0.8 0.8) (drill 0.4) (layers "*.Cu") (net 1 "VIN")
      (padstack (mode front_inner_back) (layer "Inner" (shape circle) (size 0.6 0.6)))))
  (via (at 5 0) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (backdrill (size 0.4) (layers "B.Cu" "F.Cu")) (net 1))
)"""


def test_padstack_and_backdrill_approximations_are_unvalidated(tmp_path, strip_dc):
    f = tmp_path / "approx.kicad_pcb"
    f.write_text(KICAD_APPROX)
    b = load_kicad_pcb(f)
    assert not any("stackup" in w for w in b.warnings)
    for fragment in ("padstack", "backdrill"):
        assert _severity(b.warnings, fragment) == "unvalidated"
        assert fragment in validation_status({"N": strip_dc}, {}, b.warnings)


def test_island_and_budget_band_warnings_are_cautions():
    from cases import strip_board_with_island
    res = run_dc(*strip_board_with_island(), budget_v=0.0103)
    assert _severity(res.warnings, "island") == "caution"
    assert _severity(res.warnings, "tolerance band") == "caution"


def test_partial_decap_override_confirms_only_given_fields():
    spec = load_project(ROOT / "examples" / "demo" / "demo.project.toml").rails[0]
    detected = detect_decaps(DEMO_B, "+0V85_CORE")
    c10 = {d.name: d for d in apply_decap_overrides(detected, spec.decap_overrides)}["C10 group 22uF 0603"]
    assert c10.esr == 0.003 and c10.derate == 0.45  # the user's fields ...
    assert not c10.confirmed and c10.unconfirmed_fields == ("esl",)  # ... but the ESL is still the default
    full = apply_decap_overrides(detected, [{**spec.decap_overrides[0], "esl_h": 0.7e-9}])
    assert {d.name: d for d in full}["C10 group 22uF 0603"].confirmed


def test_manifest_warnings_carry_severity(tmp_path):
    from emsolver.cli import main
    main(["run", str(ROOT / "examples" / "demo" / "demo.project.toml"), "-o", str(tmp_path)])
    m = json.loads((tmp_path / "manifest.json").read_text())
    assert {"text": DEMO_B.warnings[0], "severity": "unvalidated", "net": "GND", "code": "ZONE-UNFILLED"} in m["warnings"]
    assert all(set(w) >= {"text", "severity"} for w in m["rails"]["+0V85_CORE"]["dc"]["warnings"])


def test_via_currents_saved_and_max_is_from_connected_vias(tmp_path):
    import numpy as np
    from emsolver.cli import main
    main(["run", str(ROOT / "examples" / "demo" / "demo.project.toml"), "-o", str(tmp_path)])
    m = json.loads((tmp_path / "manifest.json").read_text())
    z = np.load(tmp_path / "results.npz")
    key = "+0V85_CORE/dc/vias/"
    cur = z[key + "current_a"]
    assert len(cur) == len(z[key + "x_m"]) == len(z[key + "from_layer"]) == len(z[key + "name"]) > 0
    assert set(z[key + "from_layer"]) <= {"F.Cu", "In2.Cu"} and z[key + "connected"].all()
    assert m["rails"]["+0V85_CORE"]["dc"]["via_current_max_a"] == pytest.approx(float(np.abs(cur).max()))
    assert np.abs(cur).max() > 1.0  # the VRM vias carry the 11.5 A load current between them


def test_manifest_plane_fields(tmp_path, demo_board, demo_dc, demo_pdn, demo_pdn_2d):
    from emsolver.results import save_results

    project = load_project(ROOT / "examples" / "demo" / "demo.project.toml")
    net = project.rails[0].net
    m = json.loads(save_results(tmp_path / "2d", project, demo_board, {net: demo_dc}, {net: demo_pdn_2d}).read_text())
    e = m["rails"][net]["pdn"]
    q = demo_pdn_2d.quality
    assert e["plane_model"] == "2d" and e["h_m"] == q.h2 and e["converged"] is q.converged
    assert e["plane_validated"] == list(demo_pdn_2d.validated) and e["fullwave"] is None
    # each port of the port matrix and how it reaches the planes (copper-path plan Task 6); a path port's fields
    assert [(p["name"], p["kind"], p["connection"]) for p in e["ports"]] == [
        (p["name"], p["kind"], p["connection"]) for p in demo_pdn_2d.ports]
    path = {**demo_pdn_2d.ports[0], "connection": "path", "path_mm": 20.47, "path_r_ohm": 0.02, "path_l_h": 5.3e-9,
            "entries": ["V0"], "shared_with": []}
    two = dataclasses.replace(demo_pdn_2d, ports=[path, *demo_pdn_2d.ports[1:]])
    m = json.loads(save_results(tmp_path / "path", project, demo_board, {net: demo_dc}, {net: two}).read_text())
    got = m["rails"][net]["pdn"]["ports"][0]
    assert got == {"name": path["name"], "kind": "decap", "ref": path["ref"], "connection": "path", "path_mm": 20.47,
                   "path_r_ohm": 0.02, "path_l_h": 5.3e-9, "entries": ["V0"], "shared_with": []}
    # a port in the relief form (ruling R10.3): its relief pads, and the manifest's status holds on it
    held = dataclasses.replace(demo_pdn_2d, ports=[{**demo_pdn_2d.ports[0], "relief": ["1"]}, *demo_pdn_2d.ports[1:]])
    m = json.loads(save_results(tmp_path / "relief", project, demo_board, {net: demo_dc}, {net: held}).read_text())
    assert m["rails"][net]["pdn"]["ports"][0]["relief"] == ["1"]
    assert all("relief" not in p for p in m["rails"][net]["pdn"]["ports"][1:])
    ref = demo_pdn_2d.ports[0]["ref"]
    assert f"PDN {net}: {ref} reaches its plate through a thermal relief" in m["validation_status"]
    # a legacy-model rail's entry has none of them: its manifest is as before
    m = json.loads(save_results(tmp_path / "cav", project, demo_board, {net: demo_dc}, {net: demo_pdn}).read_text())
    e = m["rails"][net]["pdn"]
    assert not {"plane_model", "h_m", "converged", "plane_validated", "fullwave", "ports"} & set(e)


def test_relief_port_holds_validation(demo_pdn_2d):
    """Ruling R10.3: a PDN result with a port in the relief form (a PdnResult.ports row with "relief") is not
    validated: the reason names the net and the parts, once however many of their ports hold relief pads."""
    rows = [dict(p) for p in demo_pdn_2d.ports]
    clean = dataclasses.replace(demo_pdn_2d, ports=rows, unconfirmed=[], warnings=[])
    assert validation_status({}, {"VDD": clean}) == "validated"
    held = dataclasses.replace(clean, ports=[{**rows[0], "relief": ["1"]}, {**rows[1], "relief": ["2"]}, *rows[2:]])
    refs = ", ".join(dict.fromkeys(r["ref"] for r in rows[:2]))
    verb = "reaches its plate" if len({r["ref"] for r in rows[:2]}) == 1 else "reach their plates"
    assert validation_status({}, {"VDD": held}) == f"unvalidated: PDN VDD: {refs} {verb} through a thermal relief"


def test_plate_pad_port_holds_validation(tmp_path, demo_board, demo_dc, demo_pdn_2d):
    """A PDN result with a port in the plate-pad form (a PdnResult.ports row with "plate_pads",
    paths.find_plate_pads) is not validated: the reason names the net and the parts once each (plate_pad_held), after
    the relief form's. The manifest's ports rows carry "plate_pads" only where it is set (PORT_FIELDS)."""
    from emsolver.results import PORT_FIELDS, plate_pad_held, save_results

    project = load_project(ROOT / "examples" / "demo" / "demo.project.toml")
    net = project.rails[0].net
    rows = [dict(p) for p in demo_pdn_2d.ports]
    clean = dataclasses.replace(demo_pdn_2d, ports=rows, unconfirmed=[], warnings=[])
    assert "plate_pads" in PORT_FIELDS and validation_status({}, {"VDD": clean}) == "validated"
    refs = list(dict.fromkeys(r["ref"] for r in rows[:2]))
    held = dataclasses.replace(clean, ports=[{**rows[0], "plate_pads": ["1"]}, {**rows[1], "plate_pads": ["2"]},
                                             *rows[2:]])
    assert validation_status({}, {"VDD": held}) == f"unvalidated: PDN VDD: {plate_pad_held(refs)}"
    both = dataclasses.replace(held, ports=[{**held.ports[0], "relief": ["3"]}, *held.ports[1:]])
    assert validation_status({}, {"VDD": both}) == (f"unvalidated: PDN VDD: {rows[0]['ref']} reaches its plate "
                                                    f"through a thermal relief; PDN VDD: {plate_pad_held(refs)}")
    m = json.loads(save_results(tmp_path / "plate", project, demo_board, {net: demo_dc}, {net: held}).read_text())
    got = m["rails"][net]["pdn"]["ports"]
    assert [p.get("plate_pads") for p in got[:2]] == [["1"], ["2"]] and all("plate_pads" not in p for p in got[2:])
    assert f"PDN {net}: {plate_pad_held(refs)}" in m["validation_status"]


def test_corrected_port_holds_nothing(tmp_path, demo_board, demo_dc, demo_pdn_2d):
    """Spec §7, Flags: a port whose pad on its plate the local field solve corrected (a row with local "corrected")
    holds the rail for neither form, its relief and plate_pads kept as classification; a row not corrected (its
    local the reason) holds as before. The manifest's ports rows carry local_h and local where set (PORT_FIELDS)."""
    from emsolver.results import PORT_FIELDS, plate_pad_held, save_results

    project = load_project(ROOT / "examples" / "demo" / "demo.project.toml")
    net = project.rails[0].net
    rows = [dict(p) for p in demo_pdn_2d.ports]
    clean = dataclasses.replace(demo_pdn_2d, ports=rows, unconfirmed=[], warnings=[])
    assert {"local_h", "local"} <= set(PORT_FIELDS)
    fixed = {"local": "corrected", "local_h": 6.2e-11}
    done = dataclasses.replace(clean, ports=[{**rows[0], "relief": ["1"], **fixed},
                                             {**rows[1], "plate_pads": ["2"], **fixed}, *rows[2:]])
    assert validation_status({}, {"VDD": done}) == "validated"
    left = {"local": "not corrected: the local correction has not passed its FastHenry validation for multi-pin parts",
            "local_h": 0.0}
    held = dataclasses.replace(clean, ports=[{**rows[0], "relief": ["1"], **left},
                                             {**rows[1], "plate_pads": ["2"], **left}, *rows[2:]])
    assert validation_status({}, {"VDD": held}) == (
        f"unvalidated: PDN VDD: {rows[0]['ref']} reaches its plate through a thermal relief; "
        f"PDN VDD: {plate_pad_held([rows[1]['ref']])}")
    m = json.loads(save_results(tmp_path / "local", project, demo_board, {net: demo_dc}, {net: done}).read_text())
    got = m["rails"][net]["pdn"]["ports"]
    assert [(p.get("local"), p.get("local_h")) for p in got[:2]] == [("corrected", 6.2e-11)] * 2
    assert got[0]["relief"] == ["1"] and got[1]["plate_pads"] == ["2"]
    assert all("local" not in p and "local_h" not in p for p in got[2:])


def test_manifest_fullwave_entry(tmp_path, demo_board, demo_dc, demo_pdn_2d):
    """Spec §6.6, §10: the manifest records the full-wave check's hash and verdict: mode, stale, whether it set the
    sign-off curve (and which engine did where, as frequency ranges), f_lo, the comparison (pass/flag, peaks, worst
    |Z| difference, causes) and the full-wave validation state."""
    import dataclasses

    from emsolver.results import save_results
    from test_report import _fw_dict

    project = load_project(ROOT / "examples" / "demo" / "demo.project.toml")
    net = project.rails[0].net
    r = dataclasses.replace(demo_pdn_2d, fullwave=_fw_dict(demo_pdn_2d))
    m = json.loads(save_results(tmp_path / "fw", project, demo_board, {net: demo_dc}, {net: r}).read_text())
    e = m["rails"][net]["pdn"]["fullwave"]
    fw = r.fullwave
    assert e["key"] == fw["key"] and e["mode"] == "full" and e["stale"] is False and e["used"] is True
    assert e["f_lo_hz"] == 2e7 and e["f_top_hz"] == 1e9 and e["validated"] == [True, "full-wave cases 6 pass"]
    c = e["comparison"]
    assert c["passed"] is False and c["max_db"] == 2.6 and c["at_hz"] == 1.2e8
    assert c["peaks"] == fw["comparison"]["peaks"]
    assert c["causes"] == fw["comparison"]["causes"] and c["compared"] is True and c["reason"] == ""
    kinds = [s[0] for s in e["sources"]]
    assert kinds == ["2d", "fullwave", "2d"] and e["sources"][0][1] == float(r.f[0])
    assert "source" not in e and "notes" not in e
