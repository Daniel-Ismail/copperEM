"""Cross-sections cut out of the board: the real reference copper around a point of a trace, as a field.Section.

Reference copper is what a return current can use: ground, supply nets and any net with a plane-sized pour, except switch
nodes. Other signals are left out of the section (spec: they are ignored, with a warning when one is close).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from itertools import pairwise

import numpy as np
import shapely

from ..classify import PLANE_AREA_MIN_M2, _shoelace, classify
from ..geometry import copper
from ..model import Board
from .field import Coat, Rect, Section

GROUND = re.compile(r"(?i)(^|[^A-Z])([A-Z]{0,2}GND(A|D|P|S|E|Q|X|IO|RF|REF|ISO|PWR|SIG)?|GROUND|V?VSS[A-Z]?|EARTH|CHASSIS)([^A-Z]|$)|^0V$")
CUT_M = 5e-3  # half length of a cut
# The window goes this many plane distances past the trace: copper that reaches its edge counts as endless, copper outside it
# is left out. A plane that really ends right there, on both sides and with nothing near behind it, reads 0.5 % low.
WINDOW_H = 6.0
WINDOW_SHIELDED_H = 3.0  # the same between two planes and for a pair, whose field dies out faster: 0.1 %
WINDOW_MIN_M = 0.3e-3
# Copper edges are rounded, so that alike sections are solved once: to about this share of their distance from the trace
# near it, and more coarsely far away, where the charge on the copper has died out with the square of the distance.
STEP_SHARE = 0.06
STEP_SHARE_SHIELDED = 0.12
CLEAR_M = 20e-6  # least gap kept between a neighbouring signal and the reference copper beside it


def is_ground(net: str) -> bool:
    return bool(GROUND.search(net.rsplit("/", 1)[-1]))


def reference_nets(board: Board, overrides: dict | None = None, netclasses: dict | None = None) -> list[str]:
    cls = classify(board, overrides or {}, netclasses or {})
    area: dict[str, float] = {}
    for z in board.zones:
        area[z.net] = area.get(z.net, 0.0) + sum(_shoelace(r) for r in z.filled)
    return [n for n in board.nets if n and (is_ground(n) or (
        cls[n].cls != "switching" and area.get(n, 0.0) > 0
        and (cls[n].cls == "power" or area[n] > PLANE_AREA_MIN_M2)))]


@dataclass(frozen=True)
class Ref:
    """The reference copper straight above or below a trace."""
    net: str
    layer: str
    distance: float


class _Layer:
    """The reference copper of one layer: polygons for "is there copper here", their edges for "where does it end"."""

    def __init__(self, geoms: dict):
        polys, self.nets = [], []
        for net, g in geoms.items():
            for p in g.geoms:
                polys.append(p)
                self.nets.append(net)
        self.empty, self.polys = not polys, polys
        if self.empty:
            return
        shapely.prepare(polys)
        self.tree = shapely.STRtree(polys)
        rings = shapely.get_rings(np.array(polys, dtype=object))
        a, b = [], []
        for r in rings:
            xy = shapely.get_coordinates(r)
            a.append(xy[:-1])
            b.append(xy[1:])
        self.a, self.b = np.concatenate(a), np.concatenate(b)
        self.edges = shapely.STRtree(shapely.linestrings(np.stack([self.a, self.b], axis=1)))

    def net_at(self, pts: np.ndarray) -> np.ndarray:
        """Index into nets of the copper at each point, -1 for none."""
        out = np.full(len(pts), -1)
        if not self.empty and len(pts):
            i, k = self.tree.query(shapely.points(pts), predicate="intersects")
            out[i] = k
        return out

    def within(self, area) -> list:
        """The connected pieces of the copper inside this area: (index of the polygon, the piece)."""
        if self.empty:
            return []
        got = [(int(k), self.polys[k].intersection(area)) for k in self.tree.query(area, predicate="intersects")]
        return [(k, q) for k, g in got for q in shapely.get_parts(g) if q.area > 0]

    def along(self, p: np.ndarray, d: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> list[list[tuple[float, float, str]]]:
        """For each line p + s d, lo <= s <= hi: the stretches (s0, s1, net) of it on copper, in order."""
        n = len(p)
        if self.empty or n == 0:
            return [[] for _ in range(n)]
        ends = np.stack([p + lo[:, None] * d, p + hi[:, None] * d], axis=1)
        i, k = self.edges.query(shapely.linestrings(ends), predicate="intersects")
        ea, ed = self.a[k], self.b[k] - self.a[k]
        cross = d[i, 0] * ed[:, 1] - d[i, 1] * ed[:, 0]
        rel = ea - p[i]
        with np.errstate(divide="ignore", invalid="ignore"):
            s = (rel[:, 0] * ed[:, 1] - rel[:, 1] * ed[:, 0]) / cross
        ok = np.isfinite(s)
        cuts: list[list[float]] = [[lo[j], hi[j]] for j in range(n)]
        for j, v in zip(i[ok].tolist(), s[ok].tolist()):
            if lo[j] < v < hi[j]:
                cuts[j].append(v)
        row, a, b = [], [], []
        for j, c in enumerate(cuts):
            c.sort()
            for u, v in pairwise(c):
                if v - u > 1e-7:
                    row.append(j)
                    a.append(u)
                    b.append(v)
        row, a, b = np.array(row, int), np.array(a), np.array(b)
        at = self.net_at(p[row] + ((a + b) / 2)[:, None] * d[row])
        out: list[list[tuple[float, float, str]]] = [[] for _ in range(n)]
        for j, u, v, k in zip(row.tolist(), a.tolist(), b.tolist(), at.tolist()):
            if k < 0:
                continue
            net, got = self.nets[k], out[j]
            if got and got[-1][2] == net and u - got[-1][1] < 2e-6:
                got[-1] = (got[-1][0], v, net)
            else:
                got.append((u, v, net))
        return out


class Cutter:
    def __init__(self, board: Board, refs: list[str], etch: float = 0.0, mask_eps: float | None = None):
        self.board, self.etch, self.mask_eps = board, etch, mask_eps
        st = board.stackup
        self.names = [c.name for c in st.copper]
        self.layers = []
        for c in st.copper:
            geoms = {n: g for n in refs if not (g := copper(board, c.name, n)).is_empty}
            self.layers.append(_Layer(geoms))
        self.set_stack(st)

    def set_stack(self, st) -> None:
        """The heights and materials of the sections (the same copper over another stackup: the fab variation)."""
        self.stack = st
        self.z = [(st.z_top(c.name), st.z_top(c.name) + c.thickness) for c in st.copper]
        self.slabs = [(self.z[i][1], self.z[i + 1][0], d.eps_r) for i, d in enumerate(st.dielectrics)]
        for i in range(1, len(st.copper) - 1):  # beside inner copper: the prepreg that flowed around it
            up, down = st.dielectrics[i - 1], st.dielectrics[i]
            eps = up.eps_r if (up.kind, down.kind) == ("prepreg", "core") else \
                down.eps_r if (up.kind, down.kind) == ("core", "prepreg") else (up.eps_r + down.eps_r) / 2
            self.slabs.append((*self.z[i], eps))
        top, bottom = st.mask_top, st.mask_bottom
        self.coats = [Coat(self.z[0][1], top.thickness, self.mask_eps or top.eps_r, True) if top else None,
                      Coat(self.z[-1][0], bottom.thickness, self.mask_eps or bottom.eps_r, False) if bottom else None]

    def narrow_up(self, i: int) -> bool:
        """Etching eats from the side away from the laminate the copper came on: outside, or the prepreg side."""
        if i == 0:
            return True
        if i == len(self.names) - 1:
            return False
        return not (self.stack.dielectrics[i - 1].kind == "core" and self.stack.dielectrics[i].kind != "core")

    def outward(self, i: int) -> tuple[range, range]:
        """The layers above and below layer i, each from the nearest on."""
        return range(i - 1, -1, -1), range(i + 1, len(self.names))

    def gap(self, i: int, j: int) -> float:
        return self.stack.z_between(self.names[i], self.names[j])

    def cuts(self, i: int, p: np.ndarray, normal: np.ndarray) -> list[list[list[tuple[float, float, str]]]]:
        """Per layer, per point: the reference copper along the cut through the point."""
        far = np.full(len(p), CUT_M)
        return [lay.along(p, normal, -far, far) for lay in self.layers]

    def refs_at(self, i: int, across: list[list[tuple[float, float, str]]]) -> list[Ref]:
        """The first reference copper straight above and straight below a trace on layer i. across: the cut, per layer."""
        out = []
        for r in (range(i - 1, -1, -1), range(i + 1, len(self.names))):
            for j in r:
                hit = next((net for a, b, net in across[j] if a <= 0 <= b), None)
                if hit is not None:
                    out.append(Ref(hit, self.names[j], self.gap(i, j)))
                    break
        return out

    def section(self, i: int, across: list[list[tuple[float, float, str]]], width: float,
                partner: tuple[float, float] | None = None) -> tuple[Section, int]:
        """The section of a trace of this width at 0 on layer i. partner: (offset of its centre, width) of a pair's other
        half on the same layer. Also returns which of the section's signals is the trace at 0."""
        traces = [(-width / 2, width / 2)]
        if partner:
            traces.append((partner[0] - partner[1] / 2, partner[0] + partner[1] / 2))
        sec, flipped = _canonical(self._build(i, across, traces)[0])
        return sec, int(bool(partner) and (partner[0] < 0) != flipped)

    def section_among(self, i: int, across: list[list[tuple[float, float, str]]], width: float,
                      others: list[tuple[int, float, float]]) -> tuple[Section, list[int]]:
        """The section of a trace of this width at 0 on layer i among other signals: (layer, offset of its centre, width) of
        each. Signal 0 is the trace; also returns the indices of the others that are in the section, in its order. The
        flanks are upright: an etch difference is left out."""
        sec, kept = self._build(i, across, [(-width / 2, width / 2)], others)
        return replace(sec, etch=0.0), kept

    def _build(self, i: int, across, traces: list[tuple[float, float]], others=()) -> tuple[Section, list[int]]:
        """The section of these traces on layer i, and of other signals (layer, centre, width)."""
        hits = [r.distance for r in self.refs_at(i, across)]
        any_ = [self.gap(i, j) for j in range(len(self.names)) if j != i and across[j]]
        h = min(hits) if hits else min(any_, default=CUT_M)
        beside = [(j, c - w / 2, c + w / 2) for j, c, w in others]
        lo, hi = min(a for a, _ in [*traces, *(o[1:] for o in beside)]), max(b for _, b in [*traces, *(o[1:] for o in beside)])
        shielded = len(traces) > 1 or len(hits) == 2
        share = STEP_SHARE_SHIELDED if shielded else STEP_SHARE
        reach = min(max((WINDOW_SHIELDED_H if shielded else WINDOW_H) * h, WINDOW_MIN_M), CUT_M - max(-lo, hi))
        w0, w1 = lo - reach, hi + reach
        side = max(5e-3, 10 * h)
        x0, x1 = w0 - side, w1 + side

        def rounded(v: float, dz: float) -> float:
            if v <= w0:
                return x0
            if v >= w1:
                return x1
            edge = min((e for t in traces for e in t), key=lambda e: abs(v - e))
            r = math.hypot(dz, v - edge)
            step = max(1e-6, 2.0 ** math.floor(math.log2(max(share * max(r, r * r / max(dz, h)), 1e-7))))
            return edge + round((v - edge) / step) * step

        def rects(j: int) -> list[tuple[float, float]]:
            out: list[list[float]] = []
            for a, b, _ in across[j]:
                if b <= w0 or a >= w1:
                    continue
                if j == i and any(a < t1 + 2e-6 and b > t0 - 2e-6 for t0, t1 in traces):
                    continue  # on the trace's own layer: only copper that is clear of the traces
                a, b = rounded(a, self.gap(i, j)), rounded(b, self.gap(i, j))
                for k, u, v in beside:  # rounding must not join a pour to a neighbour
                    if k == j and a < v + CLEAR_M and b > u - CLEAR_M:
                        a, b = (v + CLEAR_M, b) if a + b > u + v else (a, u - CLEAR_M)
                if b - a < 10e-6:
                    continue
                if out and a - out[-1][1] < 5e-6:
                    out[-1][1] = max(b, out[-1][1])
                else:
                    out.append([a, b])
            return [(a, b) for a, b in out]

        refs = [Rect(a, b, *self.z[i]) for a, b in rects(i)]
        zlim, open_ = [0.0, 0.0], [False, False]
        for k, order in enumerate((range(i - 1, -1, -1), range(i + 1, len(self.names)))):
            for j in order:
                got = rects(j)
                if got and got[0][0] <= x0 and got[-1][1] >= x1 and len(got) == 1:
                    zlim[k] = self.z[j][1 - k]
                    refs.append(Rect(x0, x1, zlim[k], zlim[k]))  # a solid plane: nothing reaches past it
                    break
                refs += [Rect(a, b, *self.z[j]) for a, b in got]
            else:
                open_[k] = True
                zlim[k] = self.z[0][0] - side if k == 0 else self.z[-1][1] + side
        slabs = tuple(sorted((max(a, zlim[0]), min(b, zlim[1]), e) for a, b, e in self.slabs
                             if min(b, zlim[1]) - max(a, zlim[0]) > 1e-9))
        coats = tuple(c for c, o in zip(self.coats, open_) if c and o)
        signals = sorted((Rect(a, b, *self.z[i]) for a, b in traces), key=lambda r: r.x0)
        # a neighbour behind a solid plane is outside the section
        kept = [k for k, (j, _, _) in enumerate(beside) if zlim[0] < self.z[j][1] and self.z[j][0] < zlim[1]]
        signals += [Rect(beside[k][1], beside[k][2], *self.z[beside[k][0]]) for k in kept]
        return Section(tuple(signals), tuple(refs), slabs, (x0, x1), tuple(zlim), coats, self.etch, self.narrow_up(i)), kept


def _canonical(s: Section) -> tuple[Section, bool]:
    """The section or its mirror image, whichever sorts first, with x counted from the middle of the traces and rounded to
    0.1 um: alike cuts become equal, and are solved once. True: it is the mirror image."""
    mid = (s.signals[0].x0 + s.signals[-1].x1) / 2

    def moved(sign: int) -> Section:
        def rect(r: Rect) -> Rect:
            a, b = sorted((sign * (r.x0 - mid), sign * (r.x1 - mid)))
            return Rect(round(a, 7) + 0.0, round(b, 7) + 0.0, r.z0, r.z1)
        a, b = sorted((sign * (s.x[0] - mid), sign * (s.x[1] - mid)))
        key = lambda r: (r.z0, r.x0, r.x1, r.z1)
        return Section(tuple(sorted(map(rect, s.signals), key=lambda r: r.x0)), tuple(sorted(map(rect, s.refs), key=key)),
                       s.slabs, (round(a, 7), round(b, 7)), s.z, s.coats, s.etch, s.narrow_up)
    p, q = moved(1), moved(-1)
    def order(x: Section):
        return tuple((r.x0, r.x1, r.z0) for r in (*x.signals, *x.refs))
    return (q, True) if order(q) < order(p) else (p, False)
