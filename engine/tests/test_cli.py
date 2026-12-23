import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from emsolver.cli import main
from emsolver.project import ProjectError, load_project

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "examples" / "demo" / "demo.kicad_pcb"
DEMO_PROJECT = ROOT / "examples" / "demo" / "demo.project.toml"
BAD_REFDES_PROJECT = Path(__file__).parent / "data" / "bad_refdes.project.toml"


def test_load_project():
    p = load_project(DEMO_PROJECT)
    assert p.board_path == DEMO and len(p.rails) == 1
    r = p.rails[0]
    assert r.net == "+0V85_CORE" and r.sinks == [("U1", 9.0), ("U5", 2.5)] and r.temp_c == 45.0
    assert r.vrm == (0.5e-3, 0.8e-9, "user") and r.decap_overrides[0]["name"] == "C10 group 22uF 0603"


def test_project_errors_name_the_field(tmp_path):
    f = tmp_path / "p.toml"
    f.write_text('version = 1\nboard = "x.kicad_pcb"\n[[rail]]\nnet = "A"\n')
    with pytest.raises(ProjectError, match=r"rail 1 \(A\): missing 'voltage'"):
        load_project(f)
    f.write_text('version = 2\nboard = "x.kicad_pcb"\n')
    with pytest.raises(ProjectError, match="version 2"):
        load_project(f)


def test_run_demo(tmp_path):
    rc = main(["run", str(DEMO_PROJECT), "-o", str(tmp_path)])
    m = json.loads((tmp_path / "manifest.json").read_text())
    assert rc in (0, 1)
    rail = m["rails"]["+0V85_CORE"]
    assert rail["dc"]["converged"] is True and rail["dc"]["max_drop_v"] > 0
    assert m["input_sha256"] == hashlib.sha256(DEMO.read_bytes()).hexdigest()
    assert "C30 group 100nF 0201" in rail["pdn"]["unconfirmed"]
    # the project gives C10's ESR and derating but not its ESL: the group stays unconfirmed (M4); the plane model
    # (the default) attaches the body ESL, the mounting being the branch network (R12.6)
    c10 = next(d for d in rail["pdn"]["decaps"] if d["name"] == "C10 group 22uF 0603")
    assert c10["unconfirmed_fields"] == ["esl_body"] and "C10 group 22uF 0603" in rail["pdn"]["unconfirmed"]
    assert m["validation_status"].startswith("unvalidated:")  # unconfirmed decap models
    assert (tmp_path / "results.npz").exists()


def test_manifest_deterministic(tmp_path):
    main(["run", str(DEMO_PROJECT), "-o", str(tmp_path / "a")])
    main(["run", str(DEMO_PROJECT), "-o", str(tmp_path / "b")])
    assert (tmp_path / "a" / "manifest.json").read_bytes() == (tmp_path / "b" / "manifest.json").read_bytes()


def test_setup_error_exit_code(tmp_path, capsys):
    assert main(["run", str(BAD_REFDES_PROJECT), "-o", str(tmp_path)]) == 2
    assert "U9 not found" in capsys.readouterr().err


def test_classify_command(capsys):
    assert main(["classify", str(DEMO)]) == 0
    out = capsys.readouterr().out
    assert "SW_CORE" in out and "switching" in out


def _passing_project(tmp_path, **extra) -> Path:
    """The demo rail with a loose DC budget and Z_target, so every design check passes."""
    text = DEMO_PROJECT.read_text().replace('board = "demo.kicad_pcb"', f'board = "{DEMO.as_posix()}"')
    text = (text.replace("budget_pct = 3.0", "budget_pct = 50.0").replace("ripple_pct = 3.0", "ripple_pct = 50.0")
            .replace("load_step_a = 3.0", "load_step_a = 0.1").replace("fmax_hz = 100e6", "fmax_hz = 1e6"))
    for k, v in extra.items():
        text = text.replace(f"{k} = ", f"{k} = {v}  # was ", 1)
    p = tmp_path / "pass.project.toml"
    p.write_text(text)
    return p


def test_exit_3_when_checks_pass_but_result_is_not_validated(tmp_path, capsys):
    rc = main(["run", str(_passing_project(tmp_path)), "-o", str(tmp_path / "out")])
    out, err = capsys.readouterr()
    assert "FAIL" not in out and rc == 3
    assert "not validated" in err and "unconfirmed" in err


def test_pdn_line_follows_the_verdict(tmp_path, capsys):
    """The PDN line never reads PASS for a rail the report does not sign off: within its target here, the demo rail is
    NOT SIGNED OFF (unconfirmed decap models, as a rail with a thermal-relief port is: report.verdict), so its PDN
    line says NOT SIGNED OFF, with the |Z| check it passed."""
    rc = main(["run", str(_passing_project(tmp_path)), "-o", str(tmp_path / "out")])
    out, _ = capsys.readouterr()
    html = next((tmp_path / "out").glob("report-*.html")).read_text(encoding="utf-8")
    assert rc == 3 and '<div class="word">NOT SIGNED OFF</div>' in html
    assert "PDN  PASS" not in out
    assert "PDN  NOT SIGNED OFF: |Z| <= " in out and " mOhm up to 1 MHz" in out


@pytest.mark.parametrize("relief, unconfirmed, word", [
    (True, False, "NOT SIGNED OFF"), (False, True, "NOT SIGNED OFF"), (False, False, "PASS"),
], ids=["relief-held", "unconfirmed-models", "clean"])
def test_pdn_line_of_a_rail_that_fails_dc(tmp_path, capsys, monkeypatch, relief, unconfirmed, word):
    """The PDN line gives the PDN part of the verdict: a DC failure turns it into neither PASS nor FAIL. A relief-held
    or unconfirmed result within its target reads NOT SIGNED OFF though the rail's verdict is FAIL (DC), and only a
    result with neither reads PASS."""
    from emsolver import cli
    load, run_rail = cli.load_kicad_pcb, cli.run_rail

    def rail(board, spec):
        dc, pdn = run_rail(board, spec)
        rows = [{**pdn.ports[0], "relief": ["1"]}, *pdn.ports[1:]] if relief else pdn.ports
        pending = pdn.unconfirmed if unconfirmed else []
        return dc, replace(pdn, ports=rows, unconfirmed=pending, warnings=[])

    monkeypatch.setattr(cli, "load_kicad_pcb", lambda p: replace(load(p), warnings=[]))
    monkeypatch.setattr(cli, "run_rail", rail)
    project = _passing_project(tmp_path, budget_pct=0.001)
    text = project.read_text().replace("[classify.overrides]", '[classify.overrides]\n"+0V85_CORE" = "power"')
    project.write_text(text)
    assert main(["run", str(project), "-o", str(tmp_path / "out")]) == 1
    out, _ = capsys.readouterr()
    assert ": FAIL" in out.split("PDN  ")[0]  # the DC line
    assert f"PDN  {word}: |Z| <= " in out


def test_every_warning_is_printed(tmp_path, capsys):
    main(["run", str(_passing_project(tmp_path)), "-o", str(tmp_path / "out")])
    err = capsys.readouterr().err
    assert "zone GND/B.Cu has no fill" in err  # board warning
    assert "warning" in err


def test_exit_1_wins_over_not_validated(tmp_path):
    assert main(["run", str(DEMO_PROJECT), "-o", str(tmp_path)]) == 1


@pytest.mark.parametrize("field,value,message", [
    ("ref_net", '"GDN"', "net 'GDN' not found on the board; did you mean GND"),
    ("port", '{ ref = "U11" }', "port U11 not found on the board; did you mean U1"),
])
def test_bad_ref_net_or_port_is_a_setup_error(tmp_path, capsys, field, value, message):
    text = DEMO_PROJECT.read_text().replace('board = "demo.kicad_pcb"', f'board = "{DEMO.as_posix()}"')
    text = text.replace(f"\n{field} = ", f"\n{field} = {value}\n# was ", 1)
    p = tmp_path / "typo.project.toml"
    p.write_text(text)
    assert main(["run", str(p), "-o", str(tmp_path / "out")]) == 2
    assert message in capsys.readouterr().err


def test_all_sink_currents_zero_is_a_project_error(tmp_path, capsys):
    text = DEMO_PROJECT.read_text().replace('board = "demo.kicad_pcb"', f'board = "{DEMO.as_posix()}"')
    text = text.replace("current_a = 9.0", "current_a = 0.0").replace("current_a = 2.5", "current_a = 0")
    text = text.replace("\nload_step_a = ", "\n# load_step_a = ")
    p = tmp_path / "zero.project.toml"
    p.write_text(text)
    with pytest.raises(ProjectError, match=r"rail 1 \(\+0V85_CORE\): every sink current is 0 A"):
        load_project(p)
    assert main(["run", str(p), "-o", str(tmp_path / "out")]) == 2
    assert "every sink current is 0 A" in capsys.readouterr().err
    p.write_text(DEMO_PROJECT.read_text().replace("\nload_step_a = 3.0", "\nload_step_a = 0.0"))
    with pytest.raises(ProjectError, match=r"rail 1 \(\+0V85_CORE\): 'load_step_a' must be > 0"):
        load_project(p)
    p.write_text(DEMO_PROJECT.read_text().replace("current_a = 2.5", "current_a = -2.5"))
    with pytest.raises(ProjectError, match=r"sink U5: 'current_a' must be >= 0"):
        load_project(p)


def test_run_writes_the_signoff_report(tmp_path):
    main(["run", str(DEMO_PROJECT), "-o", str(tmp_path)])
    html = (tmp_path / "report-_0V85_CORE.html").read_text(encoding="utf-8")
    assert "FAIL" in html and "EM Solver sign-off report" in html


def test_selftest_reports_versions_and_passes(capsys):
    rc = main(["selftest"])
    out = capsys.readouterr().out.strip().splitlines()
    assert rc == 0 and len(out) == 1
    r = json.loads(out[0])
    assert r["ok"] is True
    assert set(r["checks"]) == {"pyamg", "scipy", "shapely", "kipy", "pynng", "zstandard"} and all(c["ok"] for c in r["checks"].values())
    assert set(r["versions"]) == {"python", "numpy", "scipy", "shapely", "pyamg", "kicad-python", "pynng", "zstandard"}
    assert all(r["versions"].values())


def test_selftest_exits_non_zero_when_a_check_fails(capsys, monkeypatch):
    from emsolver import selftest

    def broken():
        raise RuntimeError("no amg")

    monkeypatch.setitem(selftest.CHECKS, "pyamg", broken)
    rc = main(["selftest"])
    r = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert rc == 1 and r["ok"] is False
    assert r["checks"]["pyamg"] == {"ok": False, "error": "RuntimeError: no amg"}
    assert r["checks"]["scipy"]["ok"] is True


def test_selftest_is_hidden_from_help(capsys):
    with pytest.raises(SystemExit):
        main(["--help"])
    assert "selftest" not in capsys.readouterr().out


def test_selftest_still_fails_a_wrong_result_under_python_dash_O(tmp_path):
    """`assert` statements vanish under -O / PYTHONOPTIMIZE / PyInstaller --optimize: the checks must raise explicitly."""
    import subprocess
    import sys

    code = (
        "import sys, numpy as np, shapely\n"
        "import scipy.sparse.linalg as la\n"
        "from shapely.geometry.base import BaseGeometry\n"
        "la.spsolve = lambda A, b: np.zeros(len(b))\n"           # a wrong solution
        "BaseGeometry.union = lambda self, other: self\n"        # a wrong area
        "from emsolver import selftest\n"
        "if __debug__: sys.exit(99)\n"
        "sys.exit(selftest.main())\n"
    )
    r = subprocess.run([sys.executable, "-O", "-c", code], capture_output=True, text=True, timeout=120)
    assert r.returncode == 1, (r.stdout, r.stderr)
    res = json.loads(r.stdout.strip().splitlines()[-1])
    assert res["ok"] is False
    assert res["checks"]["scipy"]["ok"] is False and res["checks"]["shapely"]["ok"] is False
    assert res["checks"]["pyamg"]["ok"] is True


def test_gnd_in_budget_without_a_solvable_return_is_never_a_pass(tmp_path, capsys):
    """The demo's U5 GND pad is on an unfilled zone: with the switch on the budget is not evaluated, named."""
    p = _passing_project(tmp_path)
    p.write_text(p.read_text().replace("temp_c = 45.0", "temp_c = 45.0\ngnd_in_budget = true", 1))
    rc = main(["run", str(p), "-o", str(tmp_path / "out")])
    out, err = capsys.readouterr()
    assert rc == 3 and "NOT EVALUATED (GND return not solved: " in out and "U5 pad 3" in out and "DC budget not evaluated" in err
    html = next((tmp_path / "out").glob("report-*.html")).read_text(encoding="utf-8")
    assert "NOT SIGNED OFF" in html and "GND return not solved" in html


def _gnd_on_project(tmp_path) -> Path:
    p = _passing_project(tmp_path)
    p.write_text(p.read_text().replace("temp_c = 45.0", "temp_c = 45.0\ngnd_in_budget = true", 1))
    return p


def _returns_only_status(monkeypatch):
    """validation_status judged on the GND returns alone: the demo's own unvalidated inputs (unconfirmed models) would
    otherwise give exit 3 whatever the return does."""
    import emsolver.cli as cli
    from emsolver.results import validation_status
    seen = {}

    def status(dc, pdn, board_warnings=()):
        seen.update(dc)
        return validation_status({k: v for k, v in dc.items() if " return (" in k}, {}, ())
    monkeypatch.setattr(cli, "validation_status", status)
    return seen


def test_gnd_in_budget_counts_the_return_convergence_for_the_exit_code(tmp_path, capsys, monkeypatch, demo_dc):
    """Switch on, return solved within budget: a converged return exits 0; a non-converged one exits 3 (not validated)
    and its warnings are printed, as the report's NOT SIGNED OFF says."""
    import emsolver.cli as cli
    from emsolver.dc.return_net import ReturnResult
    from emsolver.notes import UNVALIDATED, Note
    seen = _returns_only_status(monkeypatch)
    good = ReturnResult("GND", replace(demo_dc, converged=True, warnings=[]), {"U1": 0.0, "U5": 0.0}, {})
    monkeypatch.setattr(cli, "run_return", lambda board, spec: (good, None))
    assert main(["run", str(_gnd_on_project(tmp_path)), "-o", str(tmp_path / "ok")]) == 0
    assert "GND return (+0V85_CORE)" in seen
    capsys.readouterr()
    note = Note("GND return: mesh not converged: max GND rise changed 5.0 %", UNVALIDATED)
    bad = ReturnResult("GND", replace(demo_dc, converged=False, delta=0.05, warnings=[note]), {"U1": 0.0, "U5": 0.0}, {})
    monkeypatch.setattr(cli, "run_return", lambda board, spec: (bad, None))
    rc = main(["run", str(_gnd_on_project(tmp_path)), "-o", str(tmp_path / "bad")])
    out, err = capsys.readouterr()
    assert rc == 3 and "PASS" in out
    assert f"warning [{UNVALIDATED}]: +0V85_CORE DC: GND return: mesh not converged" in err
    assert "not validated (DC GND return (+0V85_CORE): GND return: mesh not converged" in err
    html = next((tmp_path / "bad").glob("report-*.html")).read_text(encoding="utf-8")
    assert "NOT SIGNED OFF" in html


def test_gnd_in_budget_return_crash_keeps_the_rail_results(tmp_path, capsys, monkeypatch):
    """Any exception from the return solve is the reason it was not solved, as in the RPC job: no crash, the rail
    results and reports are written and the budget is not evaluated (exit 3)."""
    import emsolver.cli as cli

    def boom(board, spec):
        raise RuntimeError("return exploded")
    monkeypatch.setattr(cli, "run_return", boom)
    rc = main(["run", str(_gnd_on_project(tmp_path)), "-o", str(tmp_path / "out")])
    out, err = capsys.readouterr()
    assert rc == 3 and "GND return not solved: RuntimeError: return exploded" in out
    assert (tmp_path / "out" / "manifest.json").exists()
    html = next((tmp_path / "out").glob("report-*.html")).read_text(encoding="utf-8")
    assert "NOT SIGNED OFF" in html and "RuntimeError: return exploded" in html


def test_selftest_imports_link_dependencies(capsys):
    from emsolver import selftest

    assert {"kipy", "pynng", "zstandard"} <= set(selftest.CHECKS)
    r = selftest.run()
    for k in ("kipy", "pynng", "zstandard"):
        assert r["checks"][k] == {"ok": True}, r
