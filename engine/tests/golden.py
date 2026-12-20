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

A golden of a field solve (the plane model's) compares per field instead (`tol`: {field: Tol}): its closed-form
fields as above, its solver's numbers to their own tolerance (a modal sweep and dense solves carry the BLAS/LAPACK
build's and thread count's last digits further than 1e-9), its diagnostics bounded (Tol.at_most) or loosely. A
number takes the Tol of the innermost key on its path that `tol` names (the default Tol() when none), and with `tol`
a field is the whole key path (share.VRM and z_elem.VRM are two fields), a record's positions (Tol.record: a
marker's [f, |Z|]) each a field of its own. Without `tol` (the legacy goldens) a field is the last dict key, as above.

A golden changes only on purpose: a test that offers a recapture writes its golden (write_golden) when run with
EMSOLVER_RECAPTURE_GOLDENS=1, and the change is listed with its reason (the plane model's: plan Task 15,
docs/superpowers/plans/2026-12-18-pdn-plane-solver-goldens.md). The legacy model's goldens offer none.
"""
import json
import math
import os
from dataclasses import dataclass
from pathlib import Path

RTOL = 1e-9
# A deliberate recapture: tests that offer one (the goldens of the plane model, plan Task 15) write their golden from
# the code under test instead of comparing with it. Never set in CI: a golden must not follow the code silently.
RECAPTURE = os.environ.get("EMSOLVER_RECAPTURE_GOLDENS") == "1"


@dataclass(frozen=True)
class Tol:
    """How the numbers of one field compare (assert_same_numbers' `tol`): within rtol of the golden's value, or within
    floor times the largest |value| of the same field in the golden, or within atol of it (an absolute bound, in the
    field's own unit). at_most: a diagnostic that is only bounded (a finite number at most at_most), not compared
    with the golden. record: the lists under the field are records whose positions are fields of their own (a
    marker's [f, |Z|]: f and |Z| each with its own floor)."""
    rtol: float = RTOL
    floor: float = RTOL
    at_most: float | None = None
    record: bool = False
    atol: float = 0.0


def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _rule(keys: tuple, tol: dict[str, Tol] | None) -> Tol:
    """The Tol of the innermost key on the path that tol names, else the default."""
    for k in reversed(keys):
        if tol and k in tol:
            return tol[k]
    return Tol()


def _field(keys: tuple, pos: int | None, root: str, tol: dict[str, Tol] | None):
    """The field a number belongs to: without tol the last dict key on its path (root when none), with tol the whole
    key path, plus its position in a record (Tol.record)."""
    if tol is None:
        return keys[-1] if keys else root
    return keys + ((pos,) if pos is not None and _rule(keys, tol).record else ())


def _field_scales(want, keys, pos, root, tol, out):
    """Largest |float| per field (_field)."""
    if isinstance(want, dict):
        for k, v in want.items():
            _field_scales(v, keys + (k,), None, root, tol, out)
    elif isinstance(want, list):
        for i, v in enumerate(want):
            _field_scales(v, keys, i, root, tol, out)
    elif isinstance(want, float) and math.isfinite(want):
        f = _field(keys, pos, root, tol)
        out[f] = max(out.get(f, 0.0), abs(want))
    return out


def assert_same_numbers(got, want, path="$", _field_name="$", *, tol: dict[str, Tol] | None = None):
    """got equals the golden want: floats within their field's tolerance (module docstring; `tol` per field), the rest
    exactly. path names the compared value in a failure; _field_name is its field without tol."""
    scales = _field_scales(want, (), None, _field_name, tol, {})
    _compare(got, want, path, (), None, _field_name, tol, scales)


def _compare(got, want, path, keys, pos, root, tol, scales):
    if isinstance(want, float) or (isinstance(got, float) and _is_num(want)):
        rule = _rule(keys, tol)
        if rule.at_most is not None:
            assert _is_num(got) and math.isfinite(got) and got <= rule.at_most, \
                f"{path}: {got!r} is not a number <= {rule.at_most!r} (golden {want!r})"
            return
        assert _is_num(got), f"{path}: {got!r} != {want!r}"
        if math.isnan(want):
            assert math.isnan(got), f"{path}: {got!r} != nan"
        else:
            floor = max(rule.floor * scales.get(_field(keys, pos, root, tol), 0.0), rule.atol)
            assert math.isclose(got, want, rel_tol=rule.rtol, abs_tol=floor), f"{path}: {got!r} != {want!r}"
    elif isinstance(want, dict):
        assert isinstance(got, dict) and set(got) == set(want), f"{path}: keys {sorted(got)} != {sorted(want)}"
        for k in want:
            _compare(got[k], want[k], f"{path}.{k}", keys + (k,), None, root, tol, scales)
    elif isinstance(want, list):
        assert isinstance(got, list) and len(got) == len(want), f"{path}: length {len(got)} != {len(want)}"
        for i, (g, w) in enumerate(zip(got, want)):
            _compare(g, w, f"{path}[{i}]", keys, i, root, tol, scales)
    else:
        assert got == want and type(got) is type(want), f"{path}: {got!r} != {want!r}"


def write_golden(path: Path, data: dict, source: str) -> None:
    """Write `data` as the golden at `path` with its `_source` (what produced it), in the format of every golden in
    tests/data (indent 1, sorted keys, a final newline), for a deliberate recapture (RECAPTURE)."""
    path.write_text(json.dumps({**data, "_source": source}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
