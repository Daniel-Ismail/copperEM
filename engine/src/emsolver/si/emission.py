"""What one trace radiates by itself: its loop with the reference plane, and the detours of its return current around breaks
in that plane. A screening estimate to rank traces, never a forecast of a laboratory result: cables, connectors, chips, power
planes and the enclosure are not in it, and cables often radiate most.

Trace over a plane: a wave travels along it once, to a matched end. Its current, the image below the plane, the currents down
at both ends and the polarisation of the dielectric give, for a height h far below the wavelength, the far field

    |E| = eta k^2 h I |S| g / (2 pi r),  S = integral of exp(-j (n - u) k x) over the length,  u = sin(theta) cos(phi),
    g^2 = (cos(phi) - sin(theta) / n)^2 + (cos(theta) sin(phi))^2

(k = 2 pi f / c, n = sqrt(eps_eff)), here its largest value over all directions. A detour around a hole is a flat loop. All
parts add up as if in phase, and the ground of the test site doubles the field. A trace between two planes counts as
shielded.

The signal is a trapezoid: harmonic m of a swing V at f0 is at most 2 V / (m pi) * min(1, 1 / (pi m f0 t_r)), and the current
is that over the impedance. A line that is not matched resonates and can radiate more.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import linemerge, substring, unary_union

from ..constants import C0, MU0
from ..model import Board, Pt
from .cuts import Cutter, Ref
from .run import Break, Piece, SiResult, Signal, stretches
from .spec import SiError

ETA = MU0 * C0
SITE = 2.0  # the reflection from the ground of the test site
# CISPR 32 class B: (from, to in Hz, dBuV/m, distance in m). Quasi-peak below 1 GHz, average above; both equal the plain
# value for a steady clock.
LIMITS = ((30e6, 230e6, 30.0, 10.0), (230e6, 1e9, 37.0, 10.0), (1e9, 3e9, 50.0, 3.0), (3e9, 6e9, 54.0, 3.0))
BANDWIDTH = ((1e9, 120e3), (math.inf, 1e6))  # of the receiver, up to this frequency
CLOSE_DB = 20.0  # an estimate this near under the limit rules nothing out: a line that is not matched carries several times
# the current of a matched one where it resonates (driver 10 ohm, line 50 ohm, open end: 14 dB)
SHIELD_H = 2.0  # a plane shields when it reaches this many distances past the trace on both sides
LINES = 400  # harmonics calculated at most, spread over the range
EDGE_M = 20e-6


@dataclass(frozen=True)
class Detour:
    """The return current's way around one break. area None: there is none in that plane, or it is not known."""
    at: Pt
    area: float | None  # m2, between the trace and the shorter way around the hole
    why: str = ""


@dataclass(frozen=True)
class Antenna:
    """What makes a signal radiate, without any electrical value."""
    exposed: float  # m with a plane on one side only
    shielded: float  # m between two planes
    area: float  # m2, the exposed length times its height over the plane
    detours: tuple[Detour, ...]
    n: float  # sqrt(eps_eff)
    z: float | None  # ohm, of one wire
    pitch: float | None  # m between the middles of a pair's halves; None: a single trace
    skew: float = 0.0  # s between the halves

    @property
    def closed(self) -> bool:
        return all(d.area is not None for d in self.detours)


@dataclass(frozen=True)
class Level:
    f: float
    field: float  # dBuV/m at `distance`
    limit: float
    distance: float
    detour_share: float  # 0..1 of the field from the detours around breaks

    @property
    def over(self) -> float:
        return self.field - self.limit


def antenna(board: Board, res: SiResult, nets: tuple[str, ...], cutter: Cutter, skew: float | None) -> Antenna:
    signals = list({id(s): s for n in nets for s in [res.signal(n)] if s}.values())
    # of a pair one half stands for both
    main = signals[0]
    ps = [p for p in main.pieces if not p.in_pad and not p.broken and p.refs]
    between = _between(cutter, ps)
    shielded, out = ([p for p, s in zip(ps, between) if s is want] for want in (True, False))
    line = [(p, res.line(p)) for p in main.pieces if p.section >= 0 and not p.broken and not p.in_pad]
    total = sum(p.length for p, _ in line)
    pitch = None
    if len(nets) == 2:
        mids = [(p.length, abs(_mid(s[1]) - _mid(s[0]))) for p, _ in line if p.coupled for s in [res.sections[p.section].signals]]
        ln = sum(w for w, _ in mids)
        pitch = sum(w * d for w, d in mids) / ln if ln else math.inf
    return Antenna(
        sum(p.length for p in out), sum(p.length for p in shielded),
        sum(p.length * min(r.distance for r in p.refs) for p in out),
        tuple(_detour(board, cutter, s, b, run) for s in signals for b, run in _runs(s)),
        sum(p.length * x.delay for p, x in line) / total * C0 if total else 1.0,
        sum(p.length * (p.z_diff / 2 if len(nets) == 2 else p.z_single) for p, _ in line) / total if total else None,
        pitch, abs(skew or 0.0))


def _mid(r) -> float:
    return (r.x0 + r.x1) / 2


def _between(cutter: Cutter, ps: list[Piece]) -> list[bool]:
    """Whether each piece runs between two planes that both reach past it on both sides."""
    at: dict[int, list[tuple[int, tuple[float, float]]]] = {}  # layer -> (piece, a point that must be over its copper)
    for k, p in enumerate(ps):
        d = (p.b[0] - p.a[0]) / p.length, (p.b[1] - p.a[1]) / p.length
        for r in p.refs:
            off = p.width / 2 + SHIELD_H * r.distance
            for s in (-off, off):
                at.setdefault(cutter.names.index(r.layer), []).append(
                    (k, ((p.a[0] + p.b[0]) / 2 - s * d[1], (p.a[1] + p.b[1]) / 2 + s * d[0])))
    good = [len({cutter.names.index(r.layer) < cutter.names.index(p.layer) for r in p.refs}) == 2 for p in ps]
    for j, pts in at.items():
        for (k, _), net in zip(pts, cutter.layers[j].net_at(np.array([x for _, x in pts]))):
            good[k] = good[k] and bool(net >= 0)
    return good


def _runs(s: Signal) -> list[tuple[Break, list[Piece]]]:
    """Each break with its pieces (run._breaks makes one of each stretch, in this order)."""
    return list(zip(s.breaks, stretches([p for p in s.pieces if p.broken])))


# ---- the way around a hole --------------------------------------------------------------------------------------------

def _detour(board: Board, cutter: Cutter, s: Signal, b: Break, run: list[Piece]) -> Detour:
    line = linemerge([LineString([p.a, p.b]) for p in run]) if len(run) > 1 else LineString([run[0].a, run[0].b])
    if line.geom_type != "LineString":
        line = max(line.geoms, key=lambda g: g.length)
    whole = [p for p in s.pieces if p.net == b.net and p.layer == b.layer and p.refs and not p.broken and not p.in_pad]
    if not whole:
        return Detour(b.at, None, "there is no plane beside the break either")
    mids = shapely.points([((p.a[0] + p.b[0]) / 2, (p.a[1] + p.b[1]) / 2) for p in whole])
    ends: list[Ref] = []
    for end in (line.coords[0], line.coords[-1]):
        near = whole[int(np.argmin(shapely.distance(mids, Point(end))))]
        ends.append(min(near.refs, key=lambda r: r.distance))
    if (ends[0].net, ends[0].layer) != (ends[1].net, ends[1].layer):
        return Detour(b.at, None, f"the plane is {ends[0].net} on {ends[0].layer} before the break and {ends[1].net} on "
                                  f"{ends[1].layer} after it")
    lay = cutter.layers[cutter.names.index(ends[0].layer)]
    plane = unary_union([g for g, n in zip(lay.polys, lay.nets) if n == ends[0].net])
    edge = Polygon(board.outline).buffer(0) if len(board.outline) > 2 else plane.envelope
    return Detour(b.at, *_around(edge, plane, line, ends[0]))


def _around(edge, plane, line: LineString, ref: Ref) -> tuple[float | None, str]:
    """The area between the trace and the shorter way around the hole it crosses."""
    holes = [g for g in shapely.get_parts(edge.difference(plane)) if g.geom_type == "Polygon" and g.intersects(line)]
    if not holes:
        return None, f"the hole in {ref.net} on {ref.layer} was not found"
    ring = LineString(max(holes, key=lambda g: g.intersection(line).length).exterior.coords)
    xy = np.array(line.coords)
    for far in (1e-6, 2e-3, 10e-3):  # a break that ends at a pad stops inside the hole: go on straight to its edge
        u, w = ((q - p) / max(np.hypot(*(q - p)), 1e-12) for p, q in ((xy[1], xy[0]), (xy[-2], xy[-1])))
        full = LineString([xy[0] + far * u, *xy, xy[-1] + far * w])
        met = [p for p in shapely.get_parts(ring.intersection(full)) if p.geom_type == "Point"]
        if len(met) >= 2:
            break
    else:
        return None, f"the edges of the hole in {ref.net} on {ref.layer} were not found"
    met.sort(key=full.project)
    s0, s1 = ring.project(met[0]), ring.project(met[-1])
    a, c = sorted((s0, s1))
    way = list(substring(full, full.project(met[0]), full.project(met[-1])).coords)
    one = list(substring(ring, a, c).coords)
    two = list(substring(ring, c, ring.length).coords) + list(substring(ring, 0, a).coords)[1:]
    rim = edge.boundary.buffer(EDGE_M)
    areas = []
    for arc in (one, two):
        if len(arc) < 2 or LineString(arc).intersection(rim).length > EDGE_M:
            continue  # along the board's edge there is no copper
        back = way if math.dist(arc[-1], way[0]) <= math.dist(arc[-1], way[-1]) else way[::-1]
        areas.append(Polygon([*arc, *back]).buffer(0).area)
    if not areas:
        return None, f"{ref.net} on {ref.layer} has no way around the break"
    return min(areas), ""


# ---- the field -------------------------------------------------------------------------------------------------------

_T, _P = np.meshgrid(np.linspace(0, math.pi / 2, 31), np.linspace(0, math.pi, 61), indexing="ij")
_U = np.sin(_T) * np.cos(_P)


def trace_field(f: np.ndarray, length: float, area: float, n: float, r) -> np.ndarray:
    """V/m per ampere of a trace over a plane in free space, in its strongest direction. area: length times height."""
    k = 2 * math.pi * np.asarray(f, float) / C0
    g = np.sqrt((np.cos(_P) - np.sin(_T) / n) ** 2 + (np.cos(_T) * np.sin(_P)) ** 2)
    x = k[:, None, None] * length * (n - _U) / 2
    with np.errstate(divide="ignore", invalid="ignore"):
        s = np.where(x > math.pi / 2, 1 / x, np.sinc(x / math.pi))  # the envelope: a lobe never falls between two angles
    return ETA * k ** 2 * area / (2 * math.pi * r) * (s * g).max(axis=(1, 2))


def loop_field(f: np.ndarray, area: float, r) -> np.ndarray:
    """V/m per ampere of a flat loop in free space, as a round one of this area with the same current all around."""
    ka = 2 * math.pi * np.asarray(f, float) / C0 * math.sqrt(area / math.pi)
    return ETA / r * np.minimum(ka ** 2 / 4, 0.291 * ka)  # its largest J1 is 0.582


def harmonics(f0: float) -> np.ndarray:
    """The numbers of the harmonics between 30 MHz and 6 GHz; of many, a spread with those at the steps of the limit."""
    lo, hi = math.ceil(LIMITS[0][0] / f0 - 1e-9), math.floor(LIMITS[-1][1] / f0 + 1e-9)
    if hi < max(lo, 1):
        return np.zeros(0, int)
    lo = max(lo, 1)
    if hi - lo < LINES:
        return np.arange(lo, hi + 1)
    steps = [math.floor(b / f0 + 1e-9) for _, b, _, _ in LIMITS]
    return np.unique(np.concatenate([np.geomspace(lo, hi, LINES).round().astype(int), np.array(steps)]))


def emission(a: Antenna, swing: float, rise: float, f0: float) -> list[Level]:
    """The estimate at the signal's harmonics. swing: V, of a pair on each wire; rise: s, 0 to 100 %; f0: Hz."""
    for v, what in ((swing, "voltage swing"), (rise, "rise time"), (f0, "frequency")):
        if not (math.isfinite(v) and v > 0):
            raise SiError(f"the {what} must be larger than 0")
    if rise > 1 / f0 / 2 * (1 + 1e-9):
        raise SiError("the rise time is longer than half a period of this frequency: check both values")
    if a.z is None or not a.closed:
        return []
    m = harmonics(f0)
    f = m * f0
    r, limit, rbw = np.zeros(len(f)), np.zeros(len(f)), np.zeros(len(f))
    for lo, hi, db, dist in reversed(LIMITS):
        r[f <= hi * (1 + 1e-9)], limit[f <= hi * (1 + 1e-9)] = dist, db
    for hi, width in reversed(BANDWIDTH):
        rbw[f <= hi] = width
    current = 2 * swing / (m * math.pi) * np.minimum(1, 1 / (math.pi * f * rise)) / a.z
    current = current * np.maximum(1, rbw / f0)  # the harmonics the receiver sees at once
    if a.pitch is not None:  # what the halves of a pair leave: their distance and their difference in time
        k = 2 * math.pi * f / C0
        current = current * np.minimum(2, k * a.pitch + 2 * math.pi * f * a.skew)
    line = trace_field(f, a.exposed, a.area, a.n, r) if a.area > 0 else np.zeros(len(f))
    gaps = sum((loop_field(f, d.area, r) for d in a.detours), np.zeros(len(f)))
    both = SITE * current * (line + gaps)
    with np.errstate(divide="ignore"):
        db = 20 * np.log10(both / 1e-6)
    return [Level(*map(float, x)) for x in zip(f, db, limit, r, np.divide(gaps, line + gaps, where=line + gaps > 0,
                                                                          out=np.zeros(len(f))))]
