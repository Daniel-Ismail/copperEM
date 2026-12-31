"""Impedance and delay of the project's signals, from the board's copper: what is there, without a verdict (judge.py)."""

from __future__ import annotations

import itertools
import math
import os
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from dataclasses import dataclass, field, replace

import numpy as np
import shapely
from shapely.geometry import Point
from shapely.ops import unary_union

from ..constants import C0
from ..geometry import _shapes, pad_polygon
from ..model import Board, Pt, Stackup
from ..notes import CAUTION, INFO, Note, concerns
from .cuts import CUT_M, Cutter, Ref, reference_nets
from .field import Section, Solved, solve_section
from .paths import Graph, Path, net_graph, polyline_length
from .spec import SiError, SiSpec

SAMPLE_M = 0.25e-3  # longest piece of a trace with one cross-section
MIN_PIECE_M = 20e-6
FAR_REF = 2.0  # a reference this many times farther than usual is not the trace's reference any more
HOME_SHARE = 0.1  # the usual distance is the smallest that at least this share of the net's length on the layer has
HOLE_M = 0.5e-3  # copper this near beside the trace: a hole the trace only grazes, not a break
OWN_HOLE_M = 0.5e-3  # past the net's own pad or via: its antipad
RETURN_VIA_M = 2e-3
FOLD_H = 3.0  # a net's own parallel track within this many plane distances slows nothing: it couples
FOLD_MIN_M = 1e-3
PARALLEL = 0.95  # |cos| of the angle between two tracks that run together
PAIR_H = 6.0  # the halves of a pair farther apart than this many plane distances no longer couple
THICKNESS_VAR, WIDTH_VAR, EPS_VAR = 0.10, 0.10, 0.05  # ordinary variation in a fab, each its own


@dataclass(frozen=True)
class Piece:
    """A short straight stretch of a trace with one cross-section."""
    net: str
    layer: str
    a: Pt
    b: Pt
    width: float
    length: float
    edge: int  # of the signal's graph
    in_pad: bool = False  # inside one of the net's own pads or vias, or the hole a plane has around them: no trace
    # impedance of its own
    section: int = -1  # index into SiResult.sections, -1 for none
    own: int = 0  # which of the section's signals this trace is
    z_single: float | None = None  # ohm
    z_diff: float | None = None  # ohm, for a pair's half (uncoupled: twice its single-ended value)
    delay: float = 0.0  # s of the whole piece
    coupled: bool = False
    refs: tuple[Ref, ...] = ()
    broken: bool = False
    beside: tuple[str, float] | None = None  # the nearest other signal within a trace width: (net, gap)
    folded: bool = False


@dataclass(frozen=True)
class Break:
    """A stretch without its reference plane."""
    net: str
    layer: str
    at: Pt
    length: float


@dataclass(frozen=True)
class PlaneChange:
    net: str
    at: Pt
    before: Ref
    after: Ref
    why: str


@dataclass(frozen=True)
class Travel:
    """One pin-to-pin path with its delay."""
    path: Path
    delay: float  # s, package included
    package: float  # s of it inside packages
    die_length: float  # m of package length KiCad has on its two pads; not in path.length
    by_layer: dict[str, float]  # m on each layer
    via_length: float


@dataclass
class Signal:
    """One net, or several joined by series parts."""
    nets: tuple[str, ...]
    graph: Graph
    pieces: list[Piece]
    travels: list[Travel]  # from the start pad to every other part's pad, the longest first
    breaks: list[Break]
    changes: list[PlaneChange]
    unreached: list[tuple[str, str]]  # (pad, why)

    def travel(self, start: str, end: str) -> Travel | None:
        """The shortest path between these parts; "" takes the default start and the farthest end."""
        return self.between.get((start, end)) if start or end else (self.travels[0] if self.travels else None)

    between: dict[tuple[str, str], Travel | None] = field(default_factory=dict)


@dataclass
class SiResult:
    spec: SiSpec
    signals: list[Signal]
    sections: list[Section]
    solved: list[Solved]
    spread: dict[tuple[str, str], float]  # (net, layer) -> relative fab variation of the impedance (1 sigma of the sum)
    refs: list[str]
    layer_delay: dict[str, float]  # s/m, the length-weighted mean on each layer
    warnings: list[Note]
    live: bool = False

    def signal(self, net: str) -> Signal | None:
        return next((s for s in self.signals if net in s.nets), None)

    def line(self, p: Piece):
        """The impedance and delay per metre of a piece's own trace."""
        return self.solved[p.section].single(p.own)


def check_si(board: Board, spec: SiSpec) -> None:
    """Every name must be on the board."""
    if not spec.targets and not spec.groups:
        raise SiError("there is no impedance target and no matching group yet: add one first")
    known = set(board.nets)
    for n in spec.nets():
        if n not in known:
            raise SiError(f"net {n} is not on the board: take it out of the signal integrity set-up or rename it")
    refs = {f.ref for f in board.footprints} | {p.ref for p in board.pads}
    for g in spec.groups:
        for r in (g.start, g.end):
            if r and r not in refs:
                raise SiError(f"matching group {g.name}: part {r} is not on the board")
    for ref in spec.series:
        nets = [p.net for p in board.pads if p.ref == ref]
        if len(nets) != 2 or nets[0] == nets[1] or not all(nets):
            raise SiError(f"series part {ref} must be on the board with two pads on two different nets")


def _chains(board: Board, spec: SiSpec) -> list[tuple[str, ...]]:
    """The nets of the set-up, those joined by series parts together, in the order first named."""
    group = {n: [n] for n in board.nets}
    for ref in spec.series:
        a, b = (p.net for p in board.pads if p.ref == ref)
        if group[a] is not group[b]:
            group[a] += group[b]
            for n in group[b]:
                group[n] = group[a]
    out, seen = [], set()
    for n in spec.nets():
        if n not in seen:
            out.append(tuple(group[n]))
            seen.update(group[n])
    return out


def run_si(board: Board, spec: SiSpec, overrides: dict | None = None, netclasses: dict | None = None,
           progress: Callable[[dict], None] | None = None) -> SiResult:
    check_si(board, spec)
    report = progress or (lambda p: None)
    refs = reference_nets(board, overrides, netclasses)
    bad = [n for n in spec.nets() if n in refs]
    if bad:
        raise SiError(f"{bad[0]} is a ground or supply net: it cannot be a signal here")
    report({"step": "copper", "done": 0, "total": 1})
    cutter = Cutter(board, refs, spec.etch_um * 1e-6, spec.mask_eps_r)
    tracks = _TrackIndex(board, set(refs))
    chains = _chains(board, spec)
    chain = {n: c for c in chains for n in c}
    mate: dict[str, set[str]] = {}  # a net -> the nets of its pair's other half, those behind series parts too
    for x in (*spec.targets, *spec.groups):
        for m in x.members():
            for a, b in (m, m[::-1]) if len(m) == 2 else ():
                for n in chain[a]:
                    mate.setdefault(n, set()).update(chain[b])
    signals, wanted = [], {}  # section -> index
    samples: dict[tuple[str, str], tuple] = {}  # (net, layer) -> its most common cut, for the fab variation
    for k, nets in enumerate(chains):
        graph = net_graph(board, list(nets), spec.series)
        pieces, cuts = _pieces(board, cutter, tracks, graph, nets, mate, wanted)
        signals.append(Signal(nets, graph, pieces, [], [], [], []))
        for p, c in zip(pieces, cuts):
            if p.section >= 0 and not p.broken:
                samples.setdefault((p.net, p.layer), Counter())[p.section, p.coupled] += p.length
                samples.setdefault(("cut", p.section, p.coupled), (p, c))
        report({"step": "cuts", "done": k + 1, "total": len(chains)})
    sections = list(wanted)
    solved = _parallel(solve_section, sections, "fields", report)
    spread = _spreads(cutter, samples, report)
    speeds = _speeds(signals, solved)
    for sig in signals:
        _finish(board, sig, solved, speeds, spec, refs)
    warnings = _warnings(board, spec, cutter, solved)
    return SiResult(spec, signals, sections, solved, spread, refs, speeds, warnings, board.live)


def _parallel(work, items: list, step: str, report) -> list:
    """work(item) of each, on threads: the factorizations run without the interpreter lock. A call to `report` that raises
    stops it (cancel)."""
    out = []
    with ThreadPoolExecutor(min(8, os.cpu_count() or 1)) as pool:
        try:
            for k, got in enumerate(pool.map(work, items), start=1):
                out.append(got)
                if k % 10 == 0 or k == len(items):
                    report({"step": step, "done": k, "total": len(items)})
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    return out


# ---- pieces ----------------------------------------------------------------------------------------------------------

class _TrackIndex:
    """Every signal track of the board by layer, to find what runs beside a trace."""

    def __init__(self, board: Board, refs: set[str]):
        self.layers = {}
        for c in board.stackup.copper:
            ts = [t for t in board.tracks if t.layer == c.name and t.net and t.net not in refs
                  and math.dist(t.start, t.end) > 1e-6]
            a, b = np.array([t.start for t in ts]).reshape(-1, 2), np.array([t.end for t in ts]).reshape(-1, 2)
            tree = shapely.STRtree(shapely.linestrings(np.stack([a, b], axis=1))) if ts else None
            self.layers[c.name] = (ts, a, b, tree)

    def beside(self, layer: str, p: np.ndarray, d: np.ndarray, reach: np.ndarray) -> list[list[tuple[str, float, float]]]:
        """For each point p with direction d: the tracks that cross its normal within `reach` and run along with it:
        (net, offset along the normal, width)."""
        ts, a, b, tree = self.layers[layer]
        out: list[list[tuple[str, float, float]]] = [[] for _ in range(len(p))]
        if tree is None or not len(p):
            return out
        n = np.stack([-d[:, 1], d[:, 0]], axis=1)
        ends = np.stack([p - reach[:, None] * n, p + reach[:, None] * n], axis=1)
        i, k = tree.query(shapely.linestrings(ends), predicate="intersects")
        e = b[k] - a[k]
        ln = np.hypot(e[:, 0], e[:, 1])
        cos = np.abs(e[:, 0] * d[i, 0] + e[:, 1] * d[i, 1]) / ln
        cross = n[i, 0] * e[:, 1] - n[i, 1] * e[:, 0]
        rel = a[k] - p[i]
        with np.errstate(divide="ignore", invalid="ignore"):
            off = (rel[:, 0] * e[:, 1] - rel[:, 1] * e[:, 0]) / cross
        for j, q, c, o in zip(i.tolist(), k.tolist(), cos.tolist(), off.tolist()):
            if c >= PARALLEL and math.isfinite(o):
                out[j].append((ts[q].net, o, ts[q].width))
        return out


def _pieces(board, cutter: Cutter, tracks: _TrackIndex, g: Graph, nets, mate, wanted) -> tuple[list[Piece], list]:
    """The signal's tracks in pieces with their sections (added to `wanted`), and each piece's cut."""
    raw = []  # (edge, net, layer index, a, b, width)
    st = board.stackup
    for e, (_, _, s) in enumerate(g.edges):
        if s.kind != "track":
            continue
        i = st.index(s.layer)
        pts = _chords(s.pts)
        raw += [(e, s.net, i, a, b, s.width) for a, b in itertools.pairwise(pts) if math.dist(a, b) > 1e-9]
    by_layer: dict[int, list] = {}
    for r in raw:
        by_layer.setdefault(r[2], []).append(r)
    out, cuts = [], []
    own = _own_copper(board, nets)
    discs = [(p.center, max(p.size) / 2) for p in g.pads]
    discs += [(v.center, v.diameter / 2) for n in nets for v in _shapes(board).vias.get(n, ())]
    for i, rows in sorted(by_layer.items()):
        layer = st.copper[i].name
        a = np.array([r[3] for r in rows])
        b = np.array([r[4] for r in rows])
        ln = np.hypot(*(b - a).T)
        d = (b - a) / ln[:, None]
        # cut each chord where the copper above or below it begins or ends, so that no gap falls between two samples
        marks = [set() for _ in rows]
        for j in cutter.facing(i):
            for m, got in zip(marks, cutter.layers[j].along(a, d, np.zeros(len(a)), ln)):
                m.update(v for s0, s1, _ in got for v in (s0, s1))
        where, lens, k_of = [], [], []
        for k, m in enumerate(marks):
            stops = [0.0]
            for v in sorted(m):
                if MIN_PIECE_M < v - stops[-1] and ln[k] - v > MIN_PIECE_M:
                    stops.append(v)
            stops.append(float(ln[k]))
            for u, v in itertools.pairwise(stops):
                n = max(1, math.ceil((v - u) / SAMPLE_M))
                for q in range(n):
                    where.append(u + (v - u) * (q + 0.5) / n)
                    lens.append((v - u) / n)
                    k_of.append(k)
        k_of, where, lens = np.array(k_of), np.array(where), np.array(lens)
        p, dd = a[k_of] + where[:, None] * d[k_of], d[k_of]
        normal = np.stack([-dd[:, 1], dd[:, 0]], axis=1)
        across = cutter.cuts(i, p, normal)
        inside = shapely.intersects_xy(own[layer], p[:, 0], p[:, 1]) if layer in own else np.zeros(len(p), bool)
        refs = [tuple(cutter.refs_at(i, [lay[q] for lay in across])) for q in range(len(p))]
        near = np.array([min((r.distance for r in rr), default=math.inf) for rr in refs])
        widths = np.array([rows[k][5] for k in k_of])
        limit = _limits(near, lens, [rows[k][1] for k in k_of])
        broken = ~(near <= limit * (1 + 1e-9))
        inside |= broken & _close_to(p, discs)
        broken &= ~inside
        for q in np.flatnonzero(broken):  # a hole the trace only grazes
            broken[q] = not (limit[q] > 0 and _copper_beside(cutter, i, p[q], dd[q], widths[q], limit[q]))
        usual = np.where(np.isfinite(near), near, 0.5e-3)
        reach = np.minimum(np.maximum.reduce([PAIR_H * usual, FOLD_H * usual, widths]) + 2 * widths, CUT_M / 2)
        side = tracks.beside(layer, p, dd, reach)
        for q in range(len(p)):
            e, net, _, _, _, w = rows[k_of[q]]
            half = lens[q] / 2 * dd[q]
            piece = Piece(net, layer, tuple((p[q] - half).tolist()), tuple((p[q] + half).tolist()), w, float(lens[q]), e,
                          bool(inside[q]), refs=refs[q], broken=bool(broken[q]))
            cut = [lay[q] for lay in across]
            if not piece.in_pad:
                partner, beside, folded = _company(side[q], net, w, mate.get(net, set()), float(usual[q]))
                piece = replace(piece, coupled=partner is not None, beside=beside, folded=folded)
                if any(cut):
                    s, own_k = cutter.section(i, cut, w, partner)
                    if s.refs:
                        piece = replace(piece, section=wanted.setdefault(s, len(wanted)), own=own_k)
                cut = (i, cut, w, partner)
            out.append(piece)
            cuts.append(cut)
    return out, cuts


def _company(side, net: str, w: float, mate: set[str], h: float):
    """(the pair's other half (offset, width) or None, the nearest other signal within a trace width (net, gap) or None,
    whether the net runs beside itself)."""
    partner, beside, folded = None, None, False
    for other, off, width in side:
        gap = abs(off) - (w + width) / 2
        if other == net:
            if 1e-6 < gap < FOLD_H * h:
                folded = True
        elif other in mate:
            if 1e-6 < gap <= PAIR_H * h and (partner is None or abs(off) < abs(partner[0])):
                partner = (round(off, 7), width)
        elif gap < w and (beside is None or gap < beside[1]):
            beside = (other, max(gap, 0.0))
    if partner:  # copper behind the pair's other half is that half's neighbour, or this one's across it
        beside = beside if beside and beside[1] < abs(partner[0]) else None
    return partner, beside, folded


def _chords(pts) -> list[Pt]:
    """An arc's many short chords joined into ones of about SAMPLE_M; a straight track as it is."""
    if len(pts) == 2:
        return list(pts)
    n = max(1, math.ceil(polyline_length(pts) / SAMPLE_M))
    pick = [round(k * (len(pts) - 1) / n) for k in range(n + 1)]
    return [pts[k] for k in dict.fromkeys(pick)]


def _own_copper(board: Board, nets) -> dict[str, object]:
    """The nets' own pads and via discs per layer."""
    out: dict[str, list] = {}
    for p in board.pads:
        if p.net in nets:
            for lay in p.layers:
                out.setdefault(lay, []).append(pad_polygon(p))
    names = [c.name for c in board.stackup.copper]
    for n in nets:
        for v in _shapes(board).vias.get(n, ()):
            i, j = sorted((names.index(v.layers[0]), names.index(v.layers[1])))
            for lay in names[i:j + 1]:
                out.setdefault(lay, []).append(Point(v.center).buffer(v.diameter / 2))
    got = {k: unary_union(v) for k, v in out.items()}
    for g in got.values():
        shapely.prepare(g)
    return got


# ---- fab variation ---------------------------------------------------------------------------------------------------

def _spreads(cutter: Cutter, samples, report) -> dict[tuple[str, str], float]:
    """Relative change of the impedance under ordinary fab variation, on the commonest section of each net and layer: the
    dielectrics' thickness, the trace's width and the dielectric constant, one after the other, as a root sum of squares."""
    thin = copy(cutter)
    st = cutter.stack
    thin.set_stack(replace(st, dielectrics=[replace(d, thickness=d.thickness * (1 - THICKNESS_VAR)) for d in st.dielectrics]))
    top = {key: count.most_common(1)[0][0] for key, count in samples.items() if isinstance(count, Counter)}

    def spread(which: tuple[int, bool]) -> float:
        _, (i, cut, w, partner) = samples["cut", *which]
        base, _ = cutter.section(i, cut, w, partner)
        dw = WIDTH_VAR * w / 2
        wide = replace(base, signals=tuple(replace(r, x0=r.x0 - dw, x1=r.x1 + dw) for r in base.signals))
        more = replace(base, slabs=tuple((a, b, e * (1 + EPS_VAR)) for a, b, e in base.slabs))
        flat, _ = thin.section(i, cut, w, partner)
        # copper at the edge of the window can drop out of the thinner section's; with none left it says nothing
        z = [_z(solve_section(s, 1), which[1]) for s in (base, wide, more, *((flat,) if flat.refs else ()))]
        return math.sqrt(sum((v / z[0] - 1) ** 2 for v in z[1:]))
    cases = list(dict.fromkeys(top.values()))
    got = dict(zip(cases, _parallel(spread, cases, "spread", report)))
    return {key: got[which] for key, which in top.items()}


def _z(s: Solved, coupled: bool) -> float:
    return s.differential().z0 if coupled else s.single(0).z0


# ---- delay, breaks, plane changes ------------------------------------------------------------------------------------

def _speeds(signals: list[Signal], solved: list[Solved]) -> dict[str, float]:
    total: dict[str, list[float]] = {}
    for s in signals:
        for p in s.pieces:
            if p.section >= 0:
                t = total.setdefault(p.layer, [0.0, 0.0])
                t[0] += p.length
                t[1] += p.length * _own(solved[p.section], p).delay
    return {k: b / a for k, (a, b) in total.items()}


def _own(s: Solved, p: Piece):
    """What one half of a coupled pair sees: half of the pair's impedance, at the pair's speed."""
    if not p.coupled:
        return s.single(p.own)
    d = s.differential()
    return replace(d, z0=d.z0 / 2)


def _layer_eps(st: Stackup, i: int) -> float:
    """A first guess for a layer where no trace could be calculated."""
    if i == 0 or i == len(st.copper) - 1:
        return (st.dielectrics[0 if i == 0 else -1].eps_r + 1) / 2 if st.dielectrics else 1.0
    return (st.dielectrics[i - 1].eps_r + st.dielectrics[i].eps_r) / 2


def _via_eps(st: Stackup, a: str, b: str) -> float:
    i, j = sorted((st.index(a), st.index(b)))
    d = st.dielectrics[i:j]
    return sum(x.thickness * x.eps_r for x in d) / sum(x.thickness for x in d)


def _finish(board: Board, sig: Signal, solved, speeds, spec: SiSpec, refs) -> None:
    st, _g = board.stackup, sig.graph
    per_m = {c.name: speeds.get(c.name, math.sqrt(_layer_eps(st, c.index)) / C0) for c in st.copper}
    done = []
    for p in sig.pieces:
        if p.section < 0:
            done.append(replace(p, delay=p.length * per_m[p.layer]))
            continue
        own, s = _own(solved[p.section], p), solved[p.section]
        z = s.single(p.own).z0
        done.append(replace(p, delay=p.length * own.delay, z_single=z, z_diff=own.z0 * 2 if p.coupled else 2 * z))
    sig.pieces[:] = done
    sig.breaks[:] = _breaks(done)
    edge_delay: dict[int, float] = {}
    for p in sig.pieces:
        edge_delay[p.edge] = edge_delay.get(p.edge, 0.0) + p.delay
    _travels(board, sig, spec, per_m, edge_delay)
    sig.changes[:] = _changes(board, sig, refs)


def _limits(near: np.ndarray, lens: np.ndarray, nets: list[str]) -> np.ndarray:
    """How far a trace's reference may be, per piece of one layer: FAR_REF times the net's usual distance there."""
    out = np.zeros(len(near))
    names = np.array(nets)
    for n in dict.fromkeys(nets):
        k = names == n
        has = k & np.isfinite(near)
        if has.any():
            at = np.round(near[has], 7)
            out[k] = FAR_REF * min(d for d in np.unique(at) if lens[has][at == d].sum() >= HOME_SHARE * lens[has].sum())
    return out


def _close_to(p: np.ndarray, discs) -> np.ndarray:
    out = np.zeros(len(p), bool)
    for c, r in discs:
        out |= np.hypot(p[:, 0] - c[0], p[:, 1] - c[1]) <= r + OWN_HOLE_M
    return out


def _copper_beside(cutter: Cutter, i: int, p: np.ndarray, d: np.ndarray, width: float, limit: float) -> bool:
    n, reach = np.array([[-d[1], d[0]]]), np.array([width / 2 + HOLE_M])
    return any(cutter.layers[j].along(p[None, :], n, -reach, reach)[0]
               for j in cutter.facing(i) if cutter.gap(i, j) <= limit * (1 + 1e-9))


def stretches(pieces: list[Piece]) -> list[list[Piece]]:
    """These pieces (some of a signal's, in its order) in runs that touch each other, across the joints of tracks too."""
    runs: list[list[Piece]] = []
    ends: list[list[Pt]] = []
    for p in pieces:
        if runs and runs[-1][-1].edge == p.edge and math.dist(runs[-1][-1].b, p.a) < 1e-7:
            runs[-1].append(p)
            ends[-1][1] = p.b
        else:
            runs.append([p])
            ends.append([p.a, p.b])
    k = 0
    while k < len(runs):
        m = next((j for j in range(k + 1, len(runs)) if (runs[j][0].net, runs[j][0].layer) == (runs[k][0].net, runs[k][0].layer)
                  and any(math.dist(p, q) < 1e-6 for p in ends[k] for q in ends[j])), None)
        if m is None:
            k += 1
            continue
        runs[k] += runs.pop(m)
        ends[k] += ends.pop(m)
    return runs


def middle(run: list[Piece]) -> Pt:
    """A place on the stretch, near its middle."""
    if len({p.edge for p in run}) == 1:
        a, b = run[0].a, run[-1].b
        return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    at = [((p.a[0] + p.b[0]) / 2, (p.a[1] + p.b[1]) / 2) for p in run]
    c = (sum(x for x, _ in at) / len(at), sum(y for _, y in at) / len(at))
    return min(at, key=lambda q: math.dist(q, c))


def _breaks(pieces: list[Piece]) -> list[Break]:
    """Each stretch without its reference plane, once."""
    return [Break(r[0].net, r[0].layer, middle(r), sum(p.length for p in r)) for r in stretches([p for p in pieces if p.broken])]


def _travels(board: Board, sig: Signal, spec: SiSpec, per_m, edge_delay) -> None:
    g, st = sig.graph, board.stackup
    ends = [i for i, p in enumerate(g.pads) if p.ref not in spec.series]
    if not ends:
        return
    size = Counter(p.ref for p in board.pads)

    def travel(a: int, b: int) -> Travel | None:
        path = g.path(a, b, st)
        if path is None:
            return None
        delay, by_layer, via = 0.0, {}, 0.0
        for e, s in zip(path.edges, path.steps):
            if s.kind == "via":
                delay += s.length * math.sqrt(_via_eps(st, s.layer, s.layer2)) / C0
                via += s.length
            elif s.kind == "track":
                delay += edge_delay.get(e, s.length * per_m[s.layer])
            elif s.kind == "pad":
                delay += s.length * per_m[s.layer]
            if s.kind in ("track", "pad"):
                by_layer[s.layer] = by_layer.get(s.layer, 0.0) + s.length
        inside = sum(p.die_delay or p.die_length * per_m[p.layers[0]] for p in (path.start, path.end))
        return Travel(path, delay + inside, inside, path.start.die_length + path.end.die_length, by_layer, via)

    def shortest(sa: list[int], sb: list[int]) -> Travel | None:
        got = [t for a in sa for b in sb if a != b and (t := travel(a, b)) is not None]
        return min(got, key=lambda t: (t.path.length, t.path.start.number, t.path.end.number), default=None)

    by_ref: dict[str, list[int]] = {}
    for i in ends:
        by_ref.setdefault(g.pads[i].ref, []).append(i)
    joined = {r: set().union(*(g.reached(i) for i in pads)) for r, pads in by_ref.items()}
    # start at the part that reaches the most others, then at the one with the most pins (the controller of a bus)
    first = min(by_ref, key=lambda r: (-sum(any(i in joined[r] for i in q) for q in by_ref.values()), -size[r], r))
    sig.travels[:] = sorted((t for r, pads in by_ref.items() if r != first
                             and (t := shortest(by_ref[first], pads)) is not None), key=lambda t: -t.path.length)
    for grp in spec.groups:
        if not any(n in sig.nets for m in grp.members() for n in m) or not (grp.start or grp.end):
            continue
        a, b = grp.start, grp.end
        if a and b:
            sig.between[a, b] = shortest(by_ref.get(a, []), by_ref.get(b, []))
        else:  # one end given: the farthest part from it
            one = by_ref.get(a or b, [])
            far = [t for r, pads in by_ref.items() if r != (a or b) and (t := shortest(one, pads)) is not None]
            sig.between[a, b] = max(far, key=lambda t: t.path.length, default=None)
    zones = {z.net for z in board.zones if z.filled}
    for i in range(len(g.pads)):
        p = g.pads[i]
        if i not in joined[first]:
            why = "is joined only through a copper pour" if p.net in zones else "is not joined by a track"
            sig.unreached.append((f"{p.ref}.{p.number}", why))


def _changes(board: Board, sig: Signal, refs) -> list[PlaneChange]:
    """Vias on the paths where the signal's reference changes and the return current has no short way across."""
    st, out, seen = board.stackup, [], set()
    by_edge: dict[int, list[Piece]] = {}
    for p in sig.pieces:
        if not p.in_pad and not p.broken and p.refs:
            by_edge.setdefault(p.edge, []).append(p)
    barrels = [(v.net, v.center, *sorted((st.index(v.layers[0]), st.index(v.layers[1])))) for v in board.vias if v.net in refs]
    barrels += [(p.net, p.center, st.index(p.layers[0]), st.index(p.layers[-1])) for p in board.pads
                if p.net in refs and p.drill > 0 and len(p.layers) > 1]

    def close(p: Piece) -> list[Ref]:
        h = min(r.distance for r in p.refs)
        return [r for r in p.refs if r.distance <= FAR_REF * h]
    for t in sig.travels:
        before, vias = None, []
        for e, s in zip(t.path.edges, t.path.steps):
            if s.kind == "via":
                vias.append(s)
                continue
            if s.kind != "track" or e not in by_edge:
                continue
            ps = by_edge[e]
            forward = math.dist(ps[0].a, s.pts[0]) <= math.dist(ps[-1].b, s.pts[0])
            here = close(ps[0] if forward else ps[-1])
            if vias and before:
                at = vias[-1].pts[0]
                key = (round(at[0], 6), round(at[1], 6))
                if key not in seen:
                    seen.add(key)
                    if (c := _change(sig, at, before, here, barrels, st)) is not None:
                        out.append(c)
            before, vias = close(ps[-1] if forward else ps[0]), []
    return out


def _change(sig, at, before: list[Ref], after: list[Ref], barrels, st) -> PlaneChange | None:
    if {(r.net, r.layer) for r in before} & {(r.net, r.layer) for r in after}:
        return None
    a, b = min(before, key=lambda r: r.distance), min(after, key=lambda r: r.distance)
    for p in before:
        for q in after:
            if p.net != q.net:
                continue
            lo, hi = sorted((st.index(p.layer), st.index(q.layer)))
            if any(n == p.net and i <= lo and hi <= j and math.dist(c, at) <= RETURN_VIA_M for n, c, i, j in barrels):
                return None
            a, b = p, q
    net = sig.nets[0]
    if a.net == b.net:
        return PlaneChange(net, at, a, b, f"no {a.net} via within {RETURN_VIA_M * 1e3:g} mm joins {a.layer} and {b.layer}")
    return PlaneChange(net, at, a, b, f"its reference changes from {a.net} to {b.net}, so the return current must cross "
                                      "through capacitors")


def _warnings(board: Board, spec: SiSpec, cutter: Cutter, solved) -> list[Note]:
    nets = set(spec.nets())
    out = [w for w in board.warnings if concerns(w, nets)]
    st = board.stackup
    masks = [m for m in (st.mask_top, st.mask_bottom) if m]
    if not st.assumed and not masks:
        out.append(Note("the stackup has no solder mask: outer traces are calculated bare, which reads about 1 to 3 ohm high "
                        "if the board is coated", CAUTION))
    if spec.mask_eps_r is None and any(m.assumed for m in masks):
        out.append(Note(f"the solder mask's dielectric constant is not in the board file: {masks[0].eps_r:g} assumed, KiCad's "
                        "default", CAUTION))
    if not spec.etch_um:
        out.append(Note("traces are taken as rectangular: no etch difference was entered", INFO))
    return out
