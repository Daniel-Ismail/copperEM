"""Compare a result with a golden captured from main (365c56b) on another machine.

The same code gives slightly different floats on another CPU/OS/numpy build: np.logspace differs in the
last ulp, and the iterative DC solve (AMG-preconditioned CG) sums in a different order, which moved band_v
by 1.3e-12 relative on GitHub's Windows runner. Floats are therefore compared to 1e-9 relative: 32 pV on
a 32 mV drop, six orders below the displayed precision, while any real change of the physics or the
switch-off path shows up far above it. Everything else (keys, lengths, strings, ints, None, bools) must
match exactly.
"""
import math

RTOL = 1e-9


def assert_same_numbers(got, want, path="$"):
    if isinstance(want, float) or (isinstance(got, float) and isinstance(want, int) and not isinstance(want, bool)):
        assert isinstance(got, (int, float)) and not isinstance(got, bool), f"{path}: {got!r} != {want!r}"
        if math.isnan(want):
            assert math.isnan(got), f"{path}: {got!r} != nan"
        else:
            assert math.isclose(got, want, rel_tol=RTOL, abs_tol=0.0), f"{path}: {got!r} != {want!r}"
    elif isinstance(want, dict):
        assert isinstance(got, dict) and set(got) == set(want), f"{path}: keys {sorted(got)} != {sorted(want)}"
        for k in want:
            assert_same_numbers(got[k], want[k], f"{path}.{k}")
    elif isinstance(want, list):
        assert isinstance(got, list) and len(got) == len(want), f"{path}: length {len(got)} != {len(want)}"
        for i, (g, w) in enumerate(zip(got, want)):
            assert_same_numbers(g, w, f"{path}[{i}]")
    else:
        assert got == want and type(got) is type(want), f"{path}: {got!r} != {want!r}"
