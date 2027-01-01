"""Crosstalk into one signal from the traces that run beside it, over it or under it: a screening value, per neighbour.

Method: at each piece of the trace the cross-section with its neighbours is solved (field.py), which gives the mutual
capacitance and inductance per metre. From them, for a small coupling and lines matched at both ends (the usual weak-coupling
theory), as a share of the neighbour's voltage swing:

* near end: k_b = (C_m Z_v + L_m / Z_a) / (2 (t_v + t_a)), reached when the edge is shorter than the way there and back along
  the coupled length, and in proportion to that length for a slower edge;
* far end: the integral of (C_m Z_v - L_m / Z_a) / 2 along the trace, divided by the edge's rise time. 0 between two planes.

Every value is an upper bound of this theory: the couplings along the trace are added as if they met. Nothing is judged: how
much noise a receiver takes is not on the board.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from ..model import Board, Pt
from .cuts import CUT_M, Cutter
from .field import Solved, solve_section
from .run import Piece, SiResult, _parallel, _TrackIndex
from .suggest import pairs_of

REACH_H = 5.0  # a neighbour farther from the trace than this many plane distances couples below about 1 %
REACH_MAX_M = 3e-3
MOST = 6  # neighbours in one cross-section, the nearest; a place with more is counted in Crosstalk.crowded
ROUND = 0.05  # offsets are rounded to about this share of the distance, so that a slanted neighbour is a few sections
FAR_MAX = 0.5  # the far end never takes more: the whole edge in one of the two modes


@dataclass
class Neighbour:
    """A net, or a pair known by its names, that couples into the signal."""
    nets: tuple[str, ...]
    layers: list[str]
    near: float = 0.0  # share of the neighbour's swing (of a pair: on each wire), with an edge of any speed
    near_area: float = 0.0  # s: the near end of a slower edge is this / rise time
    far: float = 0.0  # s, signed: the far end is this / rise time
    length: float = 0.0  # m of the signal beside it
    gap: float = math.inf  # m, the smallest to the neighbour's copper, across the trace; 0: over or under it
    at: Pt = (0.0, 0.0)  # where the coupling is largest
    pieces: list[int] = field(default_factory=list)  # of the signal's pieces, in the order of SiResult

    def near_at(self, rise: float | None) -> float:
        return self.near if not rise else min(self.near, self.near_area / rise)

    def far_at(self, rise: float) -> float:
        return min(FAR_MAX, abs(self.far) / rise)

    @property
    def full_rise(self) -> float:
        """s: an edge at least this fast reaches `near`."""
        return self.near_area / self.near if self.near else 0.0


@dataclass
class Crosstalk:
    neighbours: list[Neighbour]  # the strongest first, for an edge slow enough to see the whole length
    left_out: float  # m of the signal without a plane, where the coupling is larger and is not calculated
    rough: bool  # a cross-section has not settled
    crowded: float = 0.0  # m of the signal with more neighbours in reach than were calculated


@dataclass(frozen=True)
class _Cut:
    """One piece with its neighbours: the section, and what each of its signals is."""
    piece: int
    section: int
    nets: tuple[str, ...]  # of the signals after the trace; the pair's other half among them
    sign: float  # of the trace in the signal's voltage: -1 for the second half of a pair


def couplings(s: Solved, v: int, a: int) -> tuple[float, float]:
    """(near end, far end in s per m) of signal a on signal v, per volt of a's swing."""
    ind, c = s.inductance(), s.c
    zv, za = (math.sqrt(ind[k, k] / c[k, k]) for k in (v, a))
    tv, ta = (math.sqrt(ind[k, k] * c[k, k]) for k in (v, a))
    cap, mag = -c[v, a] * zv, ind[v, a] / za
    return (cap + mag) / (2 * (tv + ta)), (cap - mag) / 2


def crosstalk(board: Board, res: SiResult, nets: tuple[str, ...], cutter: Cutter, tracks: _TrackIndex,
              progress: Callable[[dict], None] | None = None) -> Crosstalk:
    """nets: the signal that is disturbed, one net or a pair. Its pieces are those of SiResult's signals, in order."""
    signals = list({id(s): s for n in nets for s in [res.signal(n)] if s}.values())
    pieces = [p for s in signals for p in s.pieces]
    own = {n for s in signals for n in s.nets}
    second = set(res.signal(nets[1]).nets) if len(nets) == 2 else set()
    mates = {n: (second if n not in second else own - second) for n in own} if second else {}
    wanted: dict = {}
    cuts: list[_Cut] = []
    use = [k for k, p in enumerate(pieces) if not p.in_pad and not p.broken and p.section >= 0]
    left = sum(p.length for p in pieces if not p.in_pad and (p.broken or p.section < 0))
    gaps: dict[tuple[int, str], tuple[float, str]] = {}  # (piece, net) -> (gap, layer)
    # the signals of the board in pairs by their names: the halves of a pair disturb with opposite signs
    pair = {n: p for p in pairs_of([n for n in board.nets if n and n not in own]) for n in p}
    crowded: set[int] = set()
    for i, name in enumerate(cutter.names):
        here = [k for k in use if pieces[k].layer == name]
        if here:
            _cut(board, cutter, tracks, i, here, pieces, own, second, mates, pair, wanted, cuts, gaps, crowded)
    solved = _parallel(lambda s: solve_section(s, 1), list(wanted), "neighbours", progress or (lambda p: None))
    found: dict[tuple[str, ...], Neighbour] = {}
    for c in cuts:
        p, s = pieces[c.piece], solved[c.section]
        v = [(0, c.sign)] + [(k, -c.sign) for k, n in enumerate(c.nets, start=1) if n in mates.get(p.net, ())]
        got: dict[tuple[str, ...], list[float]] = {}
        for k, n in enumerate(c.nets, start=1):
            if n in own:
                continue
            who = pair.get(n, (n,))
            sign = -1.0 if who[-1] == n and len(who) == 2 else 1.0
            sums = got.setdefault(who, [0.0, 0.0])
            for j, w in v:
                near, far = couplings(s, j, k)
                sums[0] += w * sign * near
                sums[1] += w * sign * far
        for who, (near, far) in got.items():
            x = found.setdefault(who, Neighbour(who, []))
            x.near_area += abs(near) * 2 * p.delay
            x.far += far * p.length
            x.length += p.length
            x.pieces.append(c.piece)
            for n in who:
                if (c.piece, n) in gaps:
                    gap, layer = gaps[c.piece, n]
                    x.gap = min(x.gap, gap)
                    if layer not in x.layers:
                        x.layers.append(layer)
            if abs(near) > x.near:
                x.near, x.at = abs(near), ((p.a[0] + p.b[0]) / 2, (p.a[1] + p.b[1]) / 2)
    return Crosstalk(sorted(found.values(), key=lambda x: (-x.near_area, x.nets)), left,
                     any(not math.isfinite(s.delta) or s.delta > 0.1 for s in solved),
                     sum(pieces[k].length for k in crowded))


def _cut(board: Board, cutter: Cutter, tracks: _TrackIndex, i: int, here: list[int], pieces: list[Piece], own, second, mates, pair,
         wanted: dict, cuts: list[_Cut], gaps: dict, crowded: set[int]) -> None:
    """The sections of these pieces, all on layer i, that have a neighbour."""
    a, b = (np.array([getattr(pieces[k], e) for k in here]) for e in "ab")
    p, d = (a + b) / 2, (b - a) / np.hypot(*(b - a).T)[:, None]
    normal = np.stack([-d[:, 1], d[:, 0]], axis=1)
    width = np.array([pieces[k].width for k in here])
    h = np.array([min((r.distance for r in pieces[k].refs), default=0.5e-3) for k in here])
    reach = np.minimum(REACH_H * h, REACH_MAX_M)
    wide = np.minimum(2 * reach + 4 * width, CUT_M * 0.8)  # room for the pair's other half in between
    found = [[(i, *t) for t in row] for row in tracks.beside(cutter.names[i], p, d, wide)]
    for order in cutter.outward(i):
        open_ = np.ones(len(here), bool)
        for j in order:
            open_ &= cutter.layers[j].net_at(p) < 0
            k = np.flatnonzero(open_)
            if not len(k):
                break
            for q, row in zip(k.tolist(), tracks.beside(cutter.names[j], p[k], d[k], wide[k])):
                found[q] += [(j, *t) for t in row]
    todo = []
    for q, k in enumerate(here):
        net, half = pieces[k].net, width[q] / 2
        mate = min((t for t in found[q] if t[0] == i and t[1] in mates.get(net, ()) and abs(t[2]) > half),
                   key=lambda t: abs(t[2]), default=None) if pieces[k].coupled else None
        if mate and net in second:
            continue  # the first half's section has both
        lo, hi = -half, half
        if mate:
            lo, hi = min(lo, mate[2] - mate[3] / 2), max(hi, mate[2] + mate[3] / 2)
        near = [(gap, abs(off), j, other, off, w) for j, other, off, w in found[q] if other not in own
                for gap in [max(off - w / 2 - hi, lo - off - w / 2, 0.0)] if j != i or gap >= 1e-6]
        nets = {t[3] for t in near if t[0] <= reach[q]}
        # with one half of a pair comes the other, which takes back part of the noise
        near = sorted(t for t in near if t[0] <= reach[q] or (t[0] <= 2 * reach[q] and nets & set(pair.get(t[3], ()))))
        if nets:
            todo.append((q, k, mate, near[:MOST]))
            if len(near) > MOST:
                crowded.add(k)
    if not todo:
        return
    at = [t[0] for t in todo]
    across = cutter.cuts(i, p[at], normal[at])
    for m, (q, k, mate, near) in enumerate(todo):
        others = [mate] if mate else []
        for gap, _, j, other, off, w in near:
            step = 2.0 ** math.floor(math.log2(max(ROUND * max(gap, h[q] / 2), 1e-6)))
            edge = math.copysign(w / 2, off)
            others.append((j, other, round((off - edge) / step) * step + edge, w))
            g = gaps.get((k, other))
            if g is None or gap < g[0]:
                gaps[k, other] = gap, cutter.names[j]
        s, kept = cutter.section_among(i, [lay[m] for lay in across], float(width[q]), [(o[0], o[2], o[3]) for o in others])
        names = tuple(others[n][1] for n in kept)
        if s.refs and any(n not in own for n in names):
            cuts.append(_Cut(k, wanted.setdefault(s, len(wanted)), names, -1.0 if pieces[k].net in second else 1.0))
