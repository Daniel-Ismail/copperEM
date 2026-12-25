"""Write engine/src/emsolver/pdn/local_cases.json: the local gate's rows (plate-field-solve plan Task 7; design
2026-12-23-plate-field-solve §8.3 to §8.6), each case of validation/local_harness.py CASES scored by local_harness.row,
the record the engine's gate reads (local.correct.local_validated, its envelope local.correct.envelope):

    python3 validation/make_local_cases.py                   # every row, then the record (the held-out decks' one scoring)
    python3 validation/make_local_cases.py --dry-run NAME...  # rows of cases not held out, no record (timing, checks)

The record: schema (local.correct.SCHEMA), version (local.correct.local_version(): the local package's stamp, which
the gate holds the rows to), tolerances (local.correct.TOLERANCES), the scoring's configuration (the run's fringing,
the decks' h and frequency), rows (local_harness.CASES' order) and envelope (envelope: per kind, the copper layer
counts and cavity separations of its rows' windows, each the smallest and largest).

Resumable (the machine may restart): each row is written to ROWS_DIR/<case>.json (a dry run's to DRY_DIR) as it is
done, with the key it was computed under (the stamp, the harness's and this file's sha256, the run's fringing); a rerun
takes a row whose key is the current one and computes the rest. Each row's wall time and the process's peak RSS are
logged, not recorded.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import local_harness as harness
from emsolver.pdn.plane import cavities as plane_cavities
from emsolver.pdn.plane.local import correct
from emsolver.pdn.plane.validated import F_FASTHENRY, H_FASTHENRY

ROOT = Path(__file__).resolve().parents[1]
JSON_PATH = ROOT / "engine" / "src" / "emsolver" / "pdn" / correct.LOCAL_CASES_FILE
ROWS_DIR = ROOT / "out" / "local_cases" / "rows"
DRY_DIR = ROOT / "out" / "local_cases" / "dry"


def _key() -> dict:
    """What a cached row was computed under: a row is reused only under the same."""
    here = Path(__file__).resolve().parent
    code = hashlib.sha256()
    for name in ("local_harness.py", "make_local_cases.py"):
        code.update((here / name).read_bytes())
    return {"version": correct.local_version(), "code": code.hexdigest(), "fringing": plane_cavities.FRINGING}


def _ph(v: float | None) -> str:
    return "-" if v is None else f"{v * 1e12:.2f}"


def _pc(v: float | None) -> str:
    return "-" if v is None else f"{100 * v:+.2f} %"


def _peak_mb() -> int:
    try:
        import resource  # Unix only: imported here so that Windows can import this file
    except ImportError as e:
        raise RuntimeError("FastHenry recording runs on Linux or macOS only") from e
    return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024)


def rows(names: list[str] | None = None, cache: Path | None = ROWS_DIR, log=print) -> list[dict]:
    """The rows of `names` (None: every case of local_harness.CASES), in that order: each read from `cache` where it
    holds the row under the current key, else computed (local_harness.row) and written there (None: no cache)."""
    key = _key()
    out = []
    for name in harness.CASES if names is None else names:
        path = None if cache is None else cache / f"{name}.json"
        if path is not None and path.is_file():
            got = json.loads(path.read_text())
            if got.get("key") == key:
                log(f"{name}: cached ({got['seconds']:.0f} s when computed)")
                out.append(got["row"])
                continue
        t0 = time.time()
        log(f"{name}: scoring ({harness.CASES[name]}{', held out' if harness.held_out(name) else ''})")
        r = harness.row(name)
        seconds = time.time() - t0
        log(f"{name}: {seconds:.0f} s, peak RSS {_peak_mb()} MB; FastHenry {_ph(r['fasthenry_h'])} pH, field "
            f"{_ph(r['field_h'])} ({_pc(r['field_error'])}), 2D {_ph(r['l2d_h'])}, dL {_ph(r['dl_h'])}, corrected "
            f"{_ph(r['corrected_h'])} pH ({_pc(r['error'])}); conv "
            + ", ".join(f"{k} {_pc(v)}" for k, v in r["conv"].items())
            + "".join(f"; FAILED {what}: {why}" for what, why in r["failures"].items()))
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"key": key, "seconds": seconds, "peak_mb": _peak_mb(), "row": r}, indent=1))
            tmp.replace(path)
        out.append(r)
    return out


def envelope(rows: list[dict]) -> dict:
    """Per kind with rows (local.correct.KINDS' order): {"layers": [min, max], "d_m": [min, max]} over its rows' windows
    (each row's layers and d_m: the envelope's own measures, local.correct.envelope; a row whose window was refused
    has none)."""
    out = {}
    for kind in correct.KINDS:
        mine = [r for r in rows if r["kind"] == kind and r["layers"] is not None]  # a row whose W was refused: none
        if mine:
            layers = [r["layers"] for r in mine]
            seps = [d for r in mine for d in r["d_m"]]
            out[kind] = {"layers": [min(layers), max(layers)], "d_m": [min(seps), max(seps)]}
    return out


def record(rows: list[dict]) -> dict:
    """local_cases.json's content for `rows` (module docstring)."""
    return {"schema": correct.SCHEMA, "version": correct.local_version(), "tolerances": dict(correct.TOLERANCES),
            "fringing": plane_cavities.FRINGING, "h_deck_m": H_FASTHENRY, "f_hz": F_FASTHENRY,
            "rows": rows, "envelope": envelope(rows)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", nargs="+", metavar="NAME", help="score these cases (none held out) and write no record")
    a = ap.parse_args(argv)
    t0 = time.time()
    if a.dry_run:
        unknown = [n for n in a.dry_run if n not in harness.CASES]
        held = [n for n in a.dry_run if harness.held_out(n)]
        if unknown or held:
            print(f"refused: unknown {unknown}, held out {held} (a held-out deck is scored once, by the full run)",
                  file=sys.stderr)
            return 2
        rows(a.dry_run, DRY_DIR, log=lambda s: print(s, flush=True))
        print(f"dry run done in {time.time() - t0:.0f} s, peak RSS {_peak_mb()} MB", flush=True)
        return 0
    got = rows(log=lambda s: print(s, flush=True))
    JSON_PATH.write_text(json.dumps(record(got), indent=1) + "\n")
    print(f"{JSON_PATH.relative_to(ROOT)} written in {time.time() - t0:.0f} s, peak RSS {_peak_mb()} MB", flush=True)
    for kind in correct.KINDS:
        correct.clear_cache()
        print(f"{kind}: {correct.local_validated(kind)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
