"""The contents of the recorded windows whose bounds rest on a linear solve (validation/recorded_windows.json.zst),
and the match of a rebuilt window to them.

A window's digest (local.window.window_digest) hashes every number of it exactly. A window of a port with path islands
takes its bounds from the islands' edge entries, whose centres are weighted by solved currents (paths._entry_xyz): the
linear algebra library rounds those by the processor it runs on (OpenBLAS picks its kernels at run time), so the last
bit of a bound, about 1e-17 m, and with it the digest, differ from one machine to another. local_cases.json was
recorded with the AVX-512 kernels; OPENBLAS_CORETYPE=Haswell shows the others' digests.

So for the cases of CASES the window's contents are kept beside its digest, and `digest` gives a rebuilt window the
recorded digest where it holds the same contents: the same structure, names and counts, every number within TOL. The
contents are evidence, not a second record: each entry hashes to the digest it stands for (load checks it), so none
can be there that local_cases.json was not scored on. A window that differs by more keeps its own digest and fails the
drift test, as does any window of another case.

    OPENBLAS_CORETYPE=SkylakeX python3 validation/recorded_windows.py    # write the file (a machine with AVX-512)
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import fields
from pathlib import Path

import numpy as np
import shapely
import zstandard
from emsolver.model import Board
from emsolver.pdn.plane.local import correct, peec, window

FILE = Path(__file__).with_suffix(".json.zst")
CASES = ("local_kria_j_som240_1",)
TOL = 1e-12  # m (m^2 for an area): five orders above the rounding, seven below the finest grid pitch (25 um)


def contents(wboard: Board, wspec: window.WindowSpec) -> list:
    """What window_digest hashes, as plain JSON values."""
    return window._plain([window._board_part(wboard),
                          [(f.name, getattr(wspec, f.name)) for f in fields(wspec) if f.name != "port"]])


def _hash(c: list) -> str:
    return hashlib.sha256(json.dumps(c, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _wkb(s) -> shapely.Geometry | None:
    """The geometry a string of contents holds (_plain writes one as little-endian WKB in hex), else None."""
    if not (isinstance(s, str) and len(s) >= 18 and s.startswith("01")):
        return None
    try:
        return shapely.from_wkb(s)
    except (shapely.errors.GEOSException, ValueError):
        return None


def same(a, b) -> bool:
    """a and b (contents) alike: the same structure and strings, every number and coordinate within TOL."""
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if type(a) is float and type(b) is float:
        return math.isclose(a, b, rel_tol=0.0, abs_tol=TOL)
    if type(a) is type(b) and a == b:
        return True
    ga, gb = _wkb(a), _wkb(b)
    if ga is None or gb is None or len(a) != len(b):
        return False
    # equal topology (types, rings and their point counts) is equal WKB once the coordinates are zeroed
    za, zb = (shapely.to_wkb(shapely.transform(g, np.zeros_like), hex=True, byte_order=1) for g in (ga, gb))
    return za == zb and bool(np.all(np.abs(shapely.get_coordinates(ga) - shapely.get_coordinates(gb)) <= TOL))


def load() -> dict[str, dict[str, list]]:
    """{case: {digest: contents}}, each entry checked against its digest."""
    got = json.loads(zstandard.ZstdDecompressor().decompress(FILE.read_bytes()))
    for case, entries in got.items():
        for d, c in entries.items():
            if _hash(c) != d:
                raise ValueError(f"{FILE.name}: {case}: the contents kept for {d} do not hash to it")
    return got


def digest(wboard: Board, wspec: window.WindowSpec, known: dict[str, list]) -> str:
    """The window's digest, or the recorded one of `known` ({digest: contents}) whose contents it holds (same)."""
    c = contents(wboard, wspec)
    d = _hash(c)
    return d if d in known else next((k for k, want in known.items() if same(c, want)), d)


def main() -> None:
    import local_harness as harness

    solved: dict[str, dict[str, list]] = {}
    for case in CASES:
        row = next(r for r in correct.load_local_cases()["rows"] if r["case"] == case)
        l_h = {(s["digest"], s["g_m"]): s["l_h"] for s in row["field_solves"]}
        kept = solved[case] = {}

        def field_l(wb, ws, g=None, **_kw):
            c = contents(wb, ws)
            d = _hash(c)
            if (d, g) not in l_h:
                raise SystemExit(f"{case}: this machine rebuilds a window that is not the record's ({d}): run it with "
                                 "the AVX-512 kernels (module docstring)")
            kept[d] = c
            return l_h[d, g]

        real, peec.field_l = peec.field_l, field_l
        try:
            correct.clear_cache()
            harness.row(case)
        finally:
            peec.field_l = real
        if set(kept) != {d for d, _ in l_h}:
            raise SystemExit(f"{case}: {len(kept)} windows rebuilt, the record has {len({d for d, _ in l_h})}")
    FILE.write_bytes(zstandard.ZstdCompressor(level=19).compress(json.dumps(solved, separators=(",", ":")).encode()))
    print(f"{FILE.name}: {', '.join(f'{c}: {len(k)} windows' for c, k in solved.items())}, {FILE.stat().st_size} bytes")


if __name__ == "__main__":
    main()
