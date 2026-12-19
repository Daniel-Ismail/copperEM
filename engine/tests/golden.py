"""Compare a result with a golden captured from main (see its _source) on another machine.

The same code gives slightly different floats on another CPU/OS/numpy build: np.logspace differs in the
last ulp, and the iterative DC solve (AMG-preconditioned CG) sums in a different order, which moved band_v
by 1.3e-12 relative and turned a via current of exactly 0 A into 2e-15 A on GitHub's Windows runner.

So floats are compared to 1e-9 relative, with an absolute floor of 1e-9 times the largest value of the
same field anywhere in the golden (e.g. the largest via current_a for any via current). That is 32 pV on
a 32 mV drop and ~1 nA next to amp-level via currents: six or more orders below displayed precision,
while a real change of the physics or of the switch-off path shows up far above it. Each field is scaled
by itself, so a small quantity is never hidden behind a large one. Everything else (keys, lengths,
strings, ints, None, bools) must match exactly.

A golden changes only on purpose: a test that offers a recapture writes its golden (write_golden) when run with
EMSOLVER_RECAPTURE_GOLDENS=1, and the change is listed with its reason (the plane model's: plan Task 15,
docs/superpowers/plans/2026-12-18-pdn-plane-solver-goldens.md). The legacy model's goldens offer none.
"""
import json
import math
import os
from pathlib import Path

RTOL = 1e-9
# A deliberate recapture: tests that offer one (the goldens of the plane model, plan Task 15) write their golden from
# the code under test instead of comparing with it. Never set in CI: a golden must not follow the code silently.
RECAPTURE = os.environ.get("EMSOLVER_RECAPTURE_GOLDENS") == "1"


def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _field_scales(want, field="$", out=None):
    """Largest |float| per field name (the last dict key on the path; list indices don't count)."""
    out = {} if out is None else out
    if isinstance(want, dict):
        for k, v in want.items():
            _field_scales(v, k, out)
    elif isinstance(want, list):
        for v in want:
            _field_scales(v, field, out)
    elif isinstance(want, float) and math.isfinite(want):
        out[field] = max(out.get(field, 0.0), abs(want))
    return out


def assert_same_numbers(got, want, path="$", _field="$", _scales=None):
    scales = _field_scales(want, _field) if _scales is None else _scales
    if isinstance(want, float) or (isinstance(got, float) and _is_num(want)):
        assert _is_num(got), f"{path}: {got!r} != {want!r}"
        if math.isnan(want):
            assert math.isnan(got), f"{path}: {got!r} != nan"
        else:
            floor = RTOL * scales.get(_field, 0.0)
            assert math.isclose(got, want, rel_tol=RTOL, abs_tol=floor), f"{path}: {got!r} != {want!r}"
    elif isinstance(want, dict):
        assert isinstance(got, dict) and set(got) == set(want), f"{path}: keys {sorted(got)} != {sorted(want)}"
        for k in want:
            assert_same_numbers(got[k], want[k], f"{path}.{k}", k, scales)
    elif isinstance(want, list):
        assert isinstance(got, list) and len(got) == len(want), f"{path}: length {len(got)} != {len(want)}"
        for i, (g, w) in enumerate(zip(got, want)):
            assert_same_numbers(g, w, f"{path}[{i}]", _field, scales)
    else:
        assert got == want and type(got) is type(want), f"{path}: {got!r} != {want!r}"


def write_golden(path: Path, data: dict, source: str) -> None:
    """Write `data` as the golden at `path` with its `_source` (what produced it), in the format of every golden in
    tests/data (indent 1, sorted keys, a final newline), for a deliberate recapture (RECAPTURE)."""
    path.write_text(json.dumps({**data, "_source": source}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
