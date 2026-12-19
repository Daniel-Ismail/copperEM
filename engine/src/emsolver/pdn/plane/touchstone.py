"""Touchstone 1.1 files of the plane model's port matrix Z_board (spec §5.5): a cross-check in ADS or any circuit
simulator.

Written (write_touchstone): `<name>.s<P>p`, `!` comment lines first (what the file holds, then one
`! port <i> <name> <kind> <x_mm> <y_mm> <layer>` line per port, i from 1 in Z_board's order), the option line
`# Hz Z RI R 1` (frequencies in Hz, Z parameters as real and imaginary parts, normalised to 1 ohm: the values are
ohms), then one point per frequency, every number with 15 significant digits (spec §5.4: at 100 kHz Z_board is
hundreds of ohms while Z_in is milliohms, so the elements attached to the file must not lose the spreading in rounding).
Data layout, Touchstone 1.1: one port, `f Z11`; two ports, one line `f Z11 Z21 Z12 Z22` (the standard's exception);
three or more, row by row (`Z_i1 .. Z_iP`), each row starting a new line and wrapped at 4 complex pairs a line, the
first line of a point starting with its frequency.

Read (read_touchstone): those files and Touchstone 1.1 Z-parameter files from other tools: the port count from the
`.s<P>p` extension, the option line's frequency unit (Hz, kHz, MHz, GHz), format (RI, MA: magnitude and angle in
degrees, DB: 20 log10 of the magnitude and angle in degrees) and reference R (each value times R), its defaults
(GHz, MA, R 50) where it leaves one out; `!` starts a comment anywhere on a line; the data are read as a stream of
1 + 2 P^2 numbers per point, so any line wrapping reads; a two-port file's noise block (a point whose frequency is not
above the one before) ends the data. Port names come from `! port` lines, else "1" .. "P".

Units: Hz, ohm; port positions in mm (as PdnResult.ports' xy_mm).
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np

PAIRS_PER_LINE = 4  # Touchstone 1.1: at most 4 complex pairs per data line for 3 and more ports
_FREQ_UNITS = {"hz": 1.0, "khz": 1e3, "mhz": 1e6, "ghz": 1e9}
_FORMATS = ("ri", "ma", "db")
_EXT = re.compile(r"\.s(\d+)p", re.IGNORECASE)


def _num(x: float) -> str:
    return f"{x:.14e}"  # 15 significant digits


def _ports_of(path: Path) -> int | None:
    m = _EXT.fullmatch(path.suffix)
    return int(m.group(1)) if m and int(m.group(1)) > 0 else None


def _order(p: int) -> list[tuple[int, int]]:
    """(row, column) of each value of a point, in file order: column-major for two ports (the standard's exception),
    else row-major."""
    if p == 2:
        return [(0, 0), (1, 0), (0, 1), (1, 1)]
    return [(i, j) for i in range(p) for j in range(p)]


def write_touchstone(path: Path, f: np.ndarray, zb: np.ndarray, ports: list[dict]) -> None:
    """Write Z_board (F, P, P) ohm at the frequencies f (F,) Hz, increasing, with its ports (PdnResult.ports' dicts:
    name, kind, xy_mm, layer; Z_board's order) to path, a `.s<P>p` file (module docstring). ValueError when the
    extension, the shapes or the frequencies do not fit."""
    path = Path(path)
    f = np.asarray(f, dtype=np.float64)
    zb = np.asarray(zb, dtype=np.complex128)
    if zb.ndim != 3 or zb.shape[1] != zb.shape[2] or zb.shape[0] != len(f) or f.ndim != 1:
        raise ValueError(f"touchstone: Z_board must be (F, P, P) with F = {len(f)} frequencies, got {zb.shape}")
    p = zb.shape[1]
    if p < 1:
        raise ValueError("touchstone: no port to write")
    if len(ports) != p:
        raise ValueError(f"touchstone: Z_board has {p} ports, {len(ports)} port records given")
    if _ports_of(path) != p:
        raise ValueError(f"touchstone: a {p}-port file must be named *.s{p}p, got {path.name!r}")
    if not (np.isfinite(f).all() and (f > 0).all() and (np.diff(f) > 0).all()):
        raise ValueError("touchstone: frequencies must be finite, > 0 Hz and increasing")
    if not np.isfinite(zb).all():
        raise ValueError("touchstone: Z_board has a value that is not finite")
    lines = [f"! Z_board of the plane model: {p} ports at the components' pads, Z in ohm, frequency in Hz",
             "! ports, one line each: port <i> <name> <kind> <x_mm> <y_mm> <layer>"]
    for i, q in enumerate(ports, 1):
        x, y = q["xy_mm"]
        lines.append(f"! port {i} {q['name']} {q['kind']} {float(x):.4f} {float(y):.4f} {q['layer']}")
    lines.append("# Hz Z RI R 1")
    order = _order(p)
    per_line = len(order) if p <= 2 else PAIRS_PER_LINE
    for x, z in zip(f, zb):
        pairs = [f"{_num(z[i, j].real)} {_num(z[i, j].imag)}" for i, j in order]
        rows = [pairs] if p <= 2 else [pairs[i * p:(i + 1) * p] for i in range(p)]
        first = True
        for row in rows:
            for a in range(0, len(row), per_line):
                head = _num(x) if first else " " * len(_num(x))
                lines.append(f"{head} {' '.join(row[a:a + per_line])}")
                first = False
    path.write_text("\n".join(lines) + "\n")


def _option(line: str) -> tuple[float, str, float]:
    """(Hz per frequency unit, format, R) of an option line (module docstring: Touchstone's defaults)."""
    unit, fmt, r, param = 1e9, "ma", 50.0, "s"
    toks = line[1:].split()
    k = 0
    while k < len(toks):
        t = toks[k].lower()
        if t in _FREQ_UNITS:
            unit = _FREQ_UNITS[t]
        elif t in _FORMATS:
            fmt = t
        elif t in ("s", "y", "z", "h", "g"):
            param = t
        elif t == "r" and k + 1 < len(toks):
            r = float(toks[k + 1])
            k += 1
        else:
            raise ValueError(f"touchstone: option line {line.strip()!r}: unknown field {toks[k]!r}")
        k += 1
    if param != "z":
        raise ValueError(f"touchstone: only Z parameters are read, the option line {line.strip()!r} has "
                         f"{param.upper()}")
    return unit, fmt, r


def _values(a: np.ndarray, b: np.ndarray, fmt: str) -> np.ndarray:
    if fmt == "ri":
        return a + 1j * b
    mag = a if fmt == "ma" else 10.0 ** (a / 20.0)
    return mag * np.exp(1j * np.radians(b))


def read_touchstone(path: Path) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """(f (F,) Hz, Z (F, P, P) complex ohm, port names) of a Touchstone 1.1 Z-parameter file (module docstring).
    ValueError when it is not one."""
    path = Path(path)
    p = _ports_of(path)
    if p is None:
        raise ValueError(f"touchstone: the port count comes from a .sNp extension, got {path.name!r}")
    names: dict[int, str] = {}
    option: tuple[float, str, float] | None = None
    nums: list[float] = []
    for raw in path.read_text().splitlines():
        line, _, comment = raw.partition("!")
        toks = comment.split()
        if not line.strip() and len(toks) >= 7 and toks[0] == "port" and toks[1].isdigit():
            names[int(toks[1])] = " ".join(toks[2:-4])
        if not line.strip():
            continue
        if line.lstrip().startswith("#"):
            if option is None:  # Touchstone: a second option line is ignored
                option = _option(line.strip())
            continue
        nums.extend(float(t) for t in line.split())
    unit, fmt, r = option or _option("#")
    n = 1 + 2 * p * p
    data = np.asarray(nums, dtype=np.float64)
    if p == 2:  # the noise block: from the first point whose frequency is not above the one before
        k = n
        while k + n <= len(data) and data[k] > data[k - n]:
            k += n
        if k < len(data) and data[k] <= data[k - n]:
            data = data[:k]
    if not len(data) or len(data) % n:
        raise ValueError(f"touchstone: {len(data)} values do not make whole points of {n} values ({p} ports)")
    pts = data.reshape(-1, n)
    z = np.empty((len(pts), p, p), dtype=np.complex128)
    v = _values(pts[:, 1::2], pts[:, 2::2], fmt) * r
    for k, (i, j) in enumerate(_order(p)):
        z[:, i, j] = v[:, k]
    out_names = [names.get(i, str(i)) for i in range(1, p + 1)]
    return pts[:, 0] * unit, z, out_names
