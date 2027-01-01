"""Command line: emsolver run | classify | validate | serve | link."""

from __future__ import annotations

import os

# The plane model's solves are many small dense ones: BLAS threads only contend there (pdn/plane/threads.py). Capped
# for the engine process before numpy is loaded (this module is the entry of the CLI, the sidecar and -m emsolver);
# an environment that sets them wins.
for _var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_var, "1")

import argparse  # noqa: E402
import re  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from pathlib import Path  # noqa: E402

from . import __version__  # noqa: E402
from .classify import classify  # noqa: E402
from .dc import DcSetupError  # noqa: E402
from .io.kicad import KicadFormatError, load_kicad_pcb  # noqa: E402
from .dc.return_net import run_return  # noqa: E402
from .findings import budget_mode, budget_passed, load_totals  # noqa: E402
from .pipeline import run_pdn_rail, run_power_tree, run_rail  # noqa: E402
from .io.kicad_pro import net_classes  # noqa: E402
from .project import ProjectError, load_project  # noqa: E402
from .report import pdn_held, render_report  # noqa: E402
from .notes import severity_of  # noqa: E402
from .results import save_results, validation_status  # noqa: E402
from .si.judge import judge  # noqa: E402
from .si.report import PS, overall, render_si_report, save_signals  # noqa: E402
from .si.run import run_si  # noqa: E402
from .si.spec import SiError  # noqa: E402

SETUP_ERRORS = (DcSetupError, SiError, KicadFormatError, ProjectError, FileNotFoundError)


def _fmt_mv(v: float) -> str:
    return f"{v * 1e3:.1f} mV" if v < float("inf") else "a supply that collapses"


def cmd_run(args) -> int:
    """Exit codes: 0 every check passes and the result is validated; 1 a design check fails;
    2 setup or input error; 3 every check passes but the result is not validated (mesh not
    converged, unconfirmed models, cell cap, input assumptions: see validation_status)."""
    t0 = time.perf_counter()
    try:
        project = load_project(args.project)
        board = load_kicad_pcb(project.board_path)
        cls = classify(board, project.overrides)
        dc, pdn, ret = {}, {}, {}
        specs = {spec.net: spec for spec in project.rails}
        solved = {}
        if project.tree is not None:
            res, solved = run_power_tree(board, project.tree, project.rails, project.overrides, jumpers=project.jumpers)
            specs.update(solved)
            for c in res.converters:
                print(f"{c.ref} ({c.out_net}): {c.v_in:.3g} V in, {c.i_in:.3g} A in, {c.i_out:.3g} A out, at full load")
        for spec in project.rails:
            if spec.net in solved:
                dc[spec.net], r = res.rails[spec.net]
                ret[spec.net] = (r, None)
                pdn[spec.net] = run_pdn_rail(board, spec)
                continue
            dc[spec.net], pdn[spec.net] = run_rail(board, spec)
            if spec.gnd_in_budget:  # the rail's own GND return is in its budget
                ret[spec.net] = _run_return(board, spec)
        signals = None
        if project.si is not None:
            signals = run_si(board, project.si, project.overrides, net_classes(project.board_path, board.nets), _steps())
    except SETUP_ERRORS as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    out = Path(args.output) if args.output else project.path.parent / "results"
    if project.rails or signals is None:
        save_results(out, project, board, dc, pdn, cls)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for spec in project.rails:
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", spec.net)
        r, err = ret.get(spec.net, (None, None))
        html = render_report(board, project.path.name, specs[spec.net], dc[spec.net], pdn[spec.net], now, project.overrides,
                             ret=r, return_error=err)
        (out / f"report-{name}.html").write_text(html, encoding="utf-8")
    failed, not_evaluated = False, []
    for net in dc:
        d, p = dc[net], pdn[net]
        worst = max(d.solution.load_drops, key=d.solution.load_drops.get) if d.solution.load_drops else "-"
        r, err = ret.get(net, (None, None))
        totals = load_totals(specs[net], d, r)
        passed = budget_passed(d, budget_mode(specs[net]), totals)
        verdict = "PASS" if passed else "FAIL" if passed is False else f"NOT EVALUATED (GND return not solved: {err})"
        if passed is None and specs[net].gnd_in_budget:
            not_evaluated.append(f"{net}: GND return not solved: {err}")
        failed |= passed is False
        if d.tree is not None:
            w = d.tree.worst
            conv = f"converged, delta {d.delta * 100:.1f} %" if d.converged else "NOT CONVERGED"
            print(f"{net}  DC   power tree: worst case {_fmt_mv(w.total_v)} at {w.ref}, budget {_fmt_mv(d.budget_v)}: "
                  f"{verdict}  [{conv}]")
        elif totals:
            ref = max(totals, key=totals.get)
            verdict += f"; with GND rise {_fmt_mv(totals[ref])} at {ref}"
        conv = f"converged, delta {d.delta * 100:.1f} %" if d.converged else "NOT CONVERGED"
        if d.tree is None:
            print(f"{net}  DC   worst drop {_fmt_mv(d.solution.max_drop)} at {worst} "
                  f"(band {_fmt_mv(d.band[0])} to {_fmt_mv(d.band[1])}), budget {_fmt_mv(d.budget_v)}: {verdict}  [{conv}]")
        m1, m3 = p.markers["M1"], p.markers["M3"]
        if m1 is None:  # within the target; PASS only for a PDN result that can be signed off, whatever the DC check
            word = "NOT SIGNED OFF" if pdn_held(board, specs[net], p, project.overrides) else "PASS"
            pv = f"{word}: |Z| <= {p.z_target * 1e3:.2f} mOhm up to {p.f_max / 1e6:.0f} MHz"
        else:
            failed = True
            pv = (f"FAIL: |Z| = {m1[1] * 1e3:.2f} mOhm at {m1[0] / 1e6:.3g} MHz exceeds Z_target "
                  f"{p.z_target * 1e3:.2f} mOhm")
        print(f"{' ' * len(net)}  PDN  {pv}" + (f"; first plane mode {m3[0] / 1e6:.0f} MHz" if m3 else ""))
        if p.unconfirmed:
            fields = {d.name: d.unconfirmed_fields for d in p.decaps}
            names = [f"{n} ({', '.join(fields[n])})" if fields.get(n) else n for n in p.unconfirmed]
            print(f"{' ' * len(net)}       unconfirmed models: {', '.join(names)}")
    word = "PASS"
    if signals is not None:
        word = _signals(out, project, board, signals, now)
        failed |= word == "FAIL"
    for w in board.warnings:
        print(f"warning [{severity_of(w)}]: {w}", file=sys.stderr)
    for net in dc:
        for kind, ws in (("DC", dc[net].warnings), ("PDN", pdn[net].warnings)):
            for w in ws:
                print(f"warning [{severity_of(w)}]: {net} {kind}: {w}", file=sys.stderr)
    # A solved return in the budget counts for validation like the rail: its mesh convergence and its
    # unvalidated warnings (keyed per rail: two rails may share one reference net).
    returns = {}
    for net, (r, _) in ret.items():
        if r is not None:
            returns[f"{r.net} return ({net})"] = r.dc
            for w in r.dc.warnings:  # already worded "GND return: ..."
                print(f"warning [{severity_of(w)}]: {net} DC: {w}", file=sys.stderr)
    status = validation_status({**dc, **returns}, pdn, board.warnings) if dc or signals is None else "validated"
    print(f"results: {out}", file=sys.stderr)
    print(f"time: {time.perf_counter() - t0:.1f} s", file=sys.stderr)
    if failed:
        return 1
    if not_evaluated:
        print(f"DC budget not evaluated ({'; '.join(not_evaluated)}): not sign-off grade", file=sys.stderr)
        return 3
    if status != "validated":
        print(f"not validated ({status.removeprefix('unvalidated: ')}): not sign-off grade", file=sys.stderr)
        return 3
    if word != "PASS":
        print("signals not signed off: not sign-off grade", file=sys.stderr)
        return 3
    return 0


def _steps():
    """Progress of a signal integrity run on stderr, one line per tenth."""
    last = {}

    def show(p: dict) -> None:
        tenth = 10 * p["done"] // max(p["total"], 1)
        if last.get(p["step"]) != tenth:
            last[p["step"]] = tenth
            print(f"signals: {p['step']} {p['done']} of {p['total']}", file=sys.stderr)
    return show


def _signals(out: Path, project, board, res, now: str) -> str:
    """Judge, print and write the signal integrity results; the verdict's word."""
    v = judge(board, res)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report-signals.html").write_text(render_si_report(board, project.path.name, res, v, now), encoding="utf-8")
    save_signals(out / "signals.json", board, res, v)
    for c in v.checks:
        name = " / ".join(c.nets) if c.kind == "impedance" else c.label
        if c.kind == "impedance":
            got = f"{c.z_min:.1f} to {c.z_max:.1f} Ohm" if c.z_min is not None else "no value"
        else:
            got = "no value" if c.spread is None else f"spread {c.spread * PS:.2f} ps" if c.unit == "ps" else f"spread {c.spread * 1e3:.3f} mm"
        why = "; ".join(c.held)
        print(f"{name}  SI  {got}: {'NOT SIGNED OFF' if c.status == 'held' else c.status.upper()}" + (f" ({why})" if why else ""))
    for f in v.findings:
        if f.severity != "info":
            print(f"signals [{f.severity}]: {f.title}", file=sys.stderr)
    return overall(v)[0]


def _run_return(board, spec) -> tuple:
    """run_return as the RPC DC job runs it: any failure is the reason the return was not solved, never a crash
    that loses the rails already solved."""
    try:
        return run_return(board, spec)
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def cmd_classify(args) -> int:
    try:
        board = load_kicad_pcb(args.board)
    except SETUP_ERRORS as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    for net, c in sorted(classify(board).items()):
        print(f"{net:24s} {c.cls:11s} rule {c.rule}  {c.reason}")
    return 0


def cmd_validate(args) -> int:
    root = Path(__file__).resolve().parents[3] / "validation"
    if not root.is_dir():
        print("error: validation suite not found (run from a source checkout)", file=sys.stderr)
        return 2
    import pytest

    return int(pytest.main([str(root), "-q"]))


def cmd_serve(args) -> int:
    from .jsonrpc import use_utf8_stdio
    from .rpc import serve

    use_utf8_stdio()
    return serve(sys.stdin, sys.stdout)


def cmd_link(args) -> int:
    from .link.kipy_port import KipyPort
    from .jsonrpc import use_utf8_stdio
    from .link.server import run

    use_utf8_stdio()
    return run(sys.stdin, sys.stdout, KipyPort())


def cmd_selftest(args) -> int:
    from . import selftest

    return selftest.main()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="emsolver", description="PCB DC IR-drop and PDN impedance engine")
    ap.add_argument("--version", action="version", version=f"emsolver {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="{run,classify,validate,serve,link}")
    r = sub.add_parser("run", help="solve every rail in a project file")
    r.add_argument("project")
    r.add_argument("-o", "--output", help="output folder (default: results/ next to the project)")
    r.set_defaults(fn=cmd_run)
    c = sub.add_parser("classify", help="classify the nets of a board")
    c.add_argument("board")
    c.set_defaults(fn=cmd_classify)
    v = sub.add_parser("validate", help="run the validation suite")
    v.set_defaults(fn=cmd_validate)
    s = sub.add_parser("serve", help="JSON-RPC over stdio (for the desktop app and KiCad bridge)")
    s.set_defaults(fn=cmd_serve)
    k = sub.add_parser("link", help="JSON-RPC over stdio to a running KiCad 10 (for the desktop app)")
    k.set_defaults(fn=cmd_link)
    t = sub.add_parser("selftest")  # hidden: no help= entry; used by the frozen-binary test
    t.set_defaults(fn=cmd_selftest)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
