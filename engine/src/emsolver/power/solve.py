"""Solve a power tree: every supply net and the one ground all their currents share.

Unit solves. Copper is linear, so each net is solved once per part on it with 1 A at that part's pads (one matrix set-up per
net). Every operating point is then a sum of those columns, and no field is solved again for another load combination.

Currents. A linear regulator takes I_in = I_out + I_q, a switching one I_in = V_out I_out / (eff V_in) + I_q, with V_in
between its input pads and its own 0 V reference. Its ground pads carry I_in - I_out into the ground plane (negative in a
buck: current comes out of the plane there). The supply's ground pads are the 0 V of the ground solve and take the rest.

What a load loses = drop of the supply copper and series parts since the last converter, less the drop up to that converter's
sense point, plus the ground at the load above the converter's 0 V reference.

Worst case. A load's loss is linear in the currents, but a switching regulator's I_in is not linear in its I_out. Each
regulator therefore gets a range [d_lo, d_hi] of I_in/I_out that holds for every load combination (from the range of its
V_in, which comes from the same bound: repeated until it stops widening). With that, the loss per ampere of each load has a
sign, and the worst case takes the load's highest current where it adds and its lowest where it takes away. It is a bound: at
or above the loss of any load combination. A ground *below* the reference helps the load; it is reported and not counted.

Mesh. The same currents on two meshes; per load |change of the supply part| + |change of the ground part| must stay within
CONVERGENCE_TOL of the load's loss, so that changes of opposite sign cannot hide each other."""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace

import numpy as np

from ..dc.loading import copper_share
from ..dc.network import DcSetupError, DcSolution, Rail, Terminal, solve_dc_once
from ..dc.return_net import ReturnResult
from ..dc.run import CONVERGENCE_TOL, CU_THICKNESS_TOL, MIN_REFINEMENT, DcResult, auto_h
from ..geometry import net_copper
from ..model import Board
from ..notes import CAUTION, INFO, UNVALIDATED, Note, severity_of
from ..project import RailSpec
from .tree import Converter, Link, PowerTree, TreeError, changed_parts, check_tree, in_use, missing, sense_net

MAX_ROUNDS = 500  # of the range of I_in/I_out; not settled by then: the supply cannot carry the power
SETTLED = 1e-9
MESH_SHARE = 0.25  # refine a net again when its change is over this share of the tolerance of a load that misses it
_CAPACITOR = re.compile(r"^C\d")


class TreeCollapse(TreeError):
    """The supply path cannot carry the power: there is no operating point, so there are no voltages to report."""


@dataclass(frozen=True)
class LoadOutcome:
    """The worst case of one load; the parts add up to total_v (ground_v only when positive)."""
    ref: str
    total_v: float  # what is counted against the budget
    copper_v: float  # supply copper since the last converter (less the part inside its sense loop)
    links_v: float  # series parts, a diode's forward voltage included
    ground_v: float  # ground at the load above the converter's 0 V reference; negative: below it (not counted)
    offset_v: float  # the rail's nominal voltage less the voltage its feeder is set to
    above_v: float  # highest voltage at the load above the rail's nominal, V (0 when it never is)
    thin_copper_v: float  # total_v with copper CU_THICKNESS_TOL thinner
    delta: float  # mesh check: relative change (nan: not checked)
    calculated: bool  # a converter input: its current is calculated, not typed
    at_min: tuple[str, ...] = ()  # "U3 (net)": loads at their lowest current in this worst case

    def ok(self, budget_v: float) -> bool:
        return self.total_v <= budget_v and self.above_v <= budget_v


@dataclass(frozen=True)
class RailOutcome:
    """What the tree says about one rail; carried by its DcResult (DcResult.tree)."""
    net: str
    feeder: str
    set_v: float  # the voltage its feeder is set to
    reference: str  # the part whose ground pads are this rail's 0 V
    budget_v: float
    loads: dict[str, LoadOutcome]
    nets: tuple[str, ...] = ()  # every net the result depends on, the ground included
    ignored: tuple[str, ...] = ()  # the parts the user said draw nothing that matters
    problems: tuple[str, ...] = ()  # e.g. a regulator without enough input voltage: the rail fails

    @property
    def passed(self) -> bool:
        return not self.problems and all(x.ok(self.budget_v) for x in self.loads.values())

    @property
    def worst(self) -> LoadOutcome:
        return max(self.loads.values(), key=lambda x: x.total_v)


@dataclass(frozen=True)
class ConverterPoint:
    """One converter with every load at its highest current and the lowest efficiency."""
    ref: str
    kind: str
    out_net: str
    v_in: float
    i_in: float
    i_out: float
    ground_a: float  # current out of its ground pads into the plane (negative: into the part)
    loss_w: float
    v_in_min: float  # range over all load combinations
    v_in_max: float


@dataclass
class TreeResult:
    tree: PowerTree
    temp_c: float
    supply_a: float
    converters: list[ConverterPoint]
    links: list[dict]  # {"ref", "to_net", "i", "drop_v"} at full load
    rails: dict[str, tuple[DcResult, ReturnResult]]  # by net; DcResult.tree is the RailOutcome
    nets: dict[str, DcSolution]  # full-load solution of every power net
    ground: DcSolution  # potentials relative to the supply's ground pads
    h: dict[str, float]
    currents: dict[str, dict[str, float]] = field(default_factory=dict)  # net -> part -> A at full load
    warnings: list[str] = field(default_factory=list)  # of the whole tree
    solved: dict[str, Rail] = field(default_factory=dict)  # every net as its full-load map was solved (the ground's included)


@dataclass(frozen=True)
class _Drain:
    net: str
    ref: str
    region: int  # index into regions: 0 the supply's, k + 1 converter k's
    lo: float  # current range of a load
    hi: float
    converter: int | None = None  # the converter whose input this is


@dataclass
class _Unit:
    """One net's unit solves: v[row, col] is the drop at pad `row` for 1 A at part `col`."""
    h: float
    rows: dict[str, np.ndarray]  # part -> row indices
    pads: list[str]  # "U1.3" per row
    cols: dict[str, int]
    v: np.ndarray

    def at(self, row_ref: str, col_ref: str) -> np.ndarray:
        """Per pad of row_ref. The net's own feeder has no row and no column: 0."""
        rows, col = self.rows.get(row_ref), self.cols.get(col_ref)
        if rows is None:
            return np.zeros(1)
        return np.zeros(len(rows)) if col is None else self.v[rows, col]


class _Model:
    """The tree's connections and currents, without the copper."""

    def __init__(self, board: Board, tree: PowerTree, rails: list[RailSpec]):
        self.tree, self.convs = tree, tree.converters
        self.nets = tree.nets()
        self.rails = {r.net: r for r in rails if r.net in self.nets}
        self.region_of: dict[str, int] = {}
        self.path: dict[str, list[tuple[str, Link | None]]] = {}  # net -> (net, link out of it) from the region's feeder on
        for net in self.nets:
            f = tree.feeder(net)
            if isinstance(f, Link):
                self.region_of[net] = self.region_of[f.from_net]
                self.path[net] = [*self.path[f.from_net][:-1], (f.from_net, f), (net, None)]
            else:
                self.region_of[net] = self.convs.index(f) + 1 if isinstance(f, Converter) else 0
                self.path[net] = [(net, None)]
        self.sense = [sense_net(board, tree, c) for c in self.convs]
        self.set_v = [tree.supply.voltage, *(c.voltage for c in self.convs)]
        self.sign = [1.0 if v >= 0 else -1.0 for v in self.set_v]
        self.drains: list[_Drain] = []
        self.replaced: list[str] = []
        calculated = {(c.in_net, c.input_part) for c in self.convs} | {(k.from_net, k.ref) for k in tree.links}
        for net, r in self.rails.items():
            for ref, amps in r.sinks:
                if (net, ref) in calculated:
                    if amps:
                        self.replaced.append(f"{ref} on {net}")
                    continue
                if ref == tree.feeder_ref(net):
                    raise TreeError(f"{ref} feeds {net!r} and is also entered as a load on it: remove the load")
                self.drains.append(_Drain(net, ref, self.region_of[net], min(r.sink_min.get(ref, 0.0), amps), amps))
        for k, c in enumerate(self.convs):
            self.drains.append(_Drain(c.in_net, c.input_part, self.region_of[c.in_net], 0.0, 0.0, k))
        self.input_drain = {d.converter: i for i, d in enumerate(self.drains) if d.converter is not None}
        # converters, each after the one that feeds it
        depth: dict[int, int] = {0: 0}
        order = sorted(range(len(self.convs)), key=lambda k: self.nets.index(self.convs[k].out_net))
        for k in order:
            depth[k + 1] = depth[self.region_of[self.convs[k].in_net]] + 1
        self.order = sorted(order, key=lambda k: depth[k + 1])
        on_ground = {p.ref for p in board.pads if p.net == tree.ground}
        for d in self.drains:
            if d.converter is None and d.ref not in on_ground:
                raise TreeError(f"{d.ref} (load on {d.net}) has no pad on {tree.ground!r}: its return current cannot be "
                                "followed. Enter the part its current goes on to, or remove the load")
            if d.converter is None and _CAPACITOR.match(d.ref):
                raise TreeError(f"{d.ref} is a capacitor and draws no direct current: remove the load on {d.net}")

    def label(self, i: int) -> str:
        d = self.drains[i]
        return f"{d.ref} ({d.net})"

    def terminals(self, net: str) -> list[Terminal]:
        """The parts of a power net besides its feeder: links joined over their pads, loads an equal share per pad."""
        feeder = self.tree.feeder_ref(net)
        tied = {k.ref for k in self.tree.links if k.from_net == net}
        refs = [d.ref for d in self.drains if d.net == net] + sorted(tied)
        refs += [c.sense_ref for c, n in zip(self.convs, self.sense) if n == net]
        return [Terminal(r, 0.0, tied=r in tied) for r in dict.fromkeys(refs) if r != feeder]

    def ground_terminals(self) -> list[Terminal]:
        tied = {c.return_part for c in self.convs}
        refs = [*(d.ref for d in self.drains if d.converter is None), *(c.return_part for c in self.convs),
                *(c.reference_part for c in self.convs)]
        return [Terminal(r, 0.0, tied=r in tied) for r in dict.fromkeys(refs) if r != self.tree.supply.ref]

    # ---- currents --------------------------------------------------------------------------------------------------
    def currents(self, leaf: np.ndarray, ratio: np.ndarray, iq: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(current of every drain, output current of every region) from the loads' currents, I_in/I_out and I_q."""
        i = leaf.copy()
        out = np.zeros(len(self.set_v))
        for k in reversed(self.order):
            out[k + 1] = sum(i[j] for j, d in enumerate(self.drains) if d.region == k + 1)
            i[self.input_drain[k]] = ratio[k] * out[k + 1] + iq[k]
        out[0] = sum(i[j] for j, d in enumerate(self.drains) if d.region == 0)
        return i, out

    def injected(self, i: np.ndarray) -> dict[str, float]:
        """Current each part puts into the ground plane."""
        amps: dict[str, float] = {}
        for d, cur in zip(self.drains, i):
            for ref, s in self.ground_of(d):
                amps[ref] = amps.get(ref, 0.0) + s * cur
        return amps

    def ground_of(self, d: _Drain) -> list[tuple[str, float]]:
        """Where 1 A of drain d enters (+) and leaves (-) the ground plane."""
        s = self.sign[d.region]
        entry = d.ref if d.converter is None else self.convs[d.converter].return_part
        back = [] if d.region == 0 else [(self.convs[d.region - 1].return_part, -s)]
        return [(entry, s), *back]


class _Copper:
    """The model on one set of unit solves: loss per ampere at any pad."""

    def __init__(self, m: _Model, power: dict[str, _Unit], ground: _Unit, scale: float = 1.0):
        self.m, self.power, self.ground, self.scale = m, power, ground, scale

    def supply_part(self, net: str, ref: str) -> tuple[np.ndarray, np.ndarray, float]:
        """(copper, links, forward voltage): the loss between the region's feeder and each pad of `ref` on `net`, V per
        ampere of each drain (pads, drains), (drains,), and the diodes' constant part."""
        m = self.m
        path = m.path[net]
        copper = np.zeros((len(self.power[net].rows.get(ref, [0])), len(m.drains)))
        links = np.zeros(len(m.drains))
        for j, d in enumerate(m.drains):
            if d.region != m.region_of[net]:
                continue
            for (n, out), (dn, d_out) in zip(path, m.path[d.net]):
                if n != dn:
                    break
                drop = self.power[n].at(out.ref if out else ref, d_out.ref if d_out else d.ref)
                copper[:, j] += self.scale * (drop.mean() if out else drop)  # a series part's pads are joined: all equal
                if out is None or out is not d_out:
                    break
                links[j] += out.r_ohm
        return copper, links, sum(k.vf_v or 0.0 for _, k in path if k and k.kind == "diode")

    def ground_part(self, ref: str, region: int) -> np.ndarray:
        """The ground at each pad of `ref` above the 0 V reference of `region`, V per ampere of each drain, signed so
        that a positive value takes voltage from the load."""
        m, g = self.m, self.ground
        s = m.sign[region]
        out = np.zeros((len(g.rows.get(ref, [0])), len(m.drains)))
        base = None if region == 0 else m.convs[region - 1].reference_part
        for j, d in enumerate(m.drains):
            for at, amps in m.ground_of(d):
                out[:, j] += s * self.scale * amps * (g.at(ref, at) - (0.0 if base is None else g.at(base, at).mean()))
        return out

    def loss(self, net: str, ref: str, ground_ref: str) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
        """(copper, links, ground, constant) of `ref`, the sense point's loss taken off."""
        region = self.m.region_of[net]
        copper, links, vf = self.supply_part(net, ref)
        if region and self.m.sense[region - 1]:
            c = self.m.convs[region - 1]
            sc, sl, sv = self.supply_part(self.m.sense[region - 1], c.sense_ref)
            copper, links, vf = copper - sc.mean(axis=0), links - sl, vf - sv
        return copper, links, self.ground_part(ground_ref, region), vf


def _bound(m: _Model, w: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> tuple[np.ndarray, Callable[[int], np.ndarray]]:
    """The highest w @ i over every load combination, per row of w (rows, drains), with I_in/I_out of converter k anywhere
    in [lo[k], hi[k]] and its I_q anywhere from 0 up; and a function row -> the currents i of that case."""
    chain = np.zeros((len(m.set_v), len(w)))  # per region: what 1 A more of its current costs through its converter
    ratio = np.zeros((len(m.convs), len(w)))
    iq = np.zeros((len(m.convs), len(w)))
    total = np.zeros(len(w))
    for k in m.order:
        j = m.input_drain[k]
        gain = w[:, j] + chain[m.drains[j].region]
        ratio[k] = np.where(gain > 0, hi[k], lo[k])
        iq[k] = np.where(gain > 0, m.convs[k].iq_a, 0.0)
        chain[k + 1] = ratio[k] * gain
        total += iq[k] * gain
    leaf = np.zeros((len(m.drains), len(w)))
    for j, d in enumerate(m.drains):
        if d.converter is None:
            gain = w[:, j] + chain[d.region]
            leaf[j] = np.where(gain > 0, d.hi, d.lo)
            total += leaf[j] * gain
    return total, lambda row: m.currents(leaf[:, row], ratio[:, row], iq[:, row])[0]


class _Case:
    """One copper (mesh and thickness) with the converter ranges that hold on it."""

    def __init__(self, copper: _Copper):
        self.copper, self.m = copper, copper.m
        m = self.m
        self.inputs = [copper.loss(c.in_net, c.input_part, c.reference_part) for c in m.convs]
        self.sense = [copper.supply_part(n, c.sense_ref) if n else None for c, n in zip(m.convs, m.sense)]
        self.v_lo, self.v_hi, self.lo, self.hi = self._ranges()

    def _source_v(self, k: int) -> float:
        return abs(self.m.set_v[self.m.region_of[self.m.convs[k].in_net]])

    def _ranges(self):
        m, n = self.m, len(self.m.convs)
        v0 = np.array([self._source_v(k) for k in range(n)])
        v_lo, v_hi = v0.copy(), v0.copy()
        out_hi = np.array([abs(c.voltage) for c in m.convs])
        lo, hi = self._ratios(v_lo, v_hi, out_hi)
        for _ in range(MAX_ROUNDS):
            new_lo, new_hi, new_out = v_lo.copy(), v_hi.copy(), out_hi.copy()
            for k in range(n):
                copper, links, ground, vf = self.inputs[k]
                w = _pairs(copper + links, ground)
                new_lo[k] = min(v_lo[k], v0[k] - max(vf, 0.0) - _bound(m, w, lo, hi)[0].max())
                new_hi[k] = max(v_hi[k], v0[k] - min(vf, 0.0) + _bound(m, -w, lo, hi)[0].max())
                if self.sense[k] is not None:
                    sc, sl, sv = self.sense[k]
                    new_out[k] = max(out_hi[k], abs(m.convs[k].voltage) + sv + _bound(m, sc + sl, lo, hi)[0].max())
                if new_lo[k] <= 0:
                    self._collapse(k)
            settled = np.allclose(new_lo, v_lo, rtol=SETTLED, atol=0) and np.allclose(new_hi, v_hi, rtol=SETTLED, atol=0) \
                and np.allclose(new_out, out_hi, rtol=SETTLED, atol=0)
            step = v_lo - new_lo
            v_lo, v_hi, out_hi = new_lo, new_hi, new_out
            lo, hi = self._ratios(v_lo, v_hi, out_hi)
            if settled:
                self.out_hi = out_hi  # the highest voltage each converter must make at its output pads
                return v_lo, v_hi, lo, hi
        self._collapse(int(np.argmax(step / v0)))

    def _ratios(self, v_lo, v_hi, out_hi):
        lo, hi = np.ones(len(self.m.convs)), np.ones(len(self.m.convs))
        for k, c in enumerate(self.m.convs):
            if c.kind != "ldo":
                lo[k], hi[k] = abs(c.voltage) / (c.eff_max * v_hi[k]), out_hi[k] / (c.eff_min * v_lo[k])
        return lo, hi

    def _collapse(self, k: int):
        c = self.m.convs[k]
        raise TreeCollapse(f"the supply path to {c.ref} ({c.in_net}) is too resistive for the power its loads ask for: its "
                           "input voltage would collapse, so there is no operating point to report. Lower the load "
                           "currents or the resistance in front of it, and check the values entered")

    def full_load(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(drain currents, region currents, converter input voltages) with every load at its highest current."""
        m = self.m
        leaf, iq = np.array([d.hi for d in m.drains]), np.array([c.iq_a for c in m.convs])
        v = np.array([self._source_v(k) for k in range(len(m.convs))])
        linear = np.array([c.kind == "ldo" for c in m.convs], dtype=bool)
        eff = np.array([c.eff_min or 1.0 for c in m.convs])
        out_v = np.array([abs(c.voltage) for c in m.convs], dtype=float)
        for _ in range(MAX_ROUNDS):
            i, out = m.currents(leaf, np.where(linear, 1.0, out_v / (eff * v)), iq)
            for k, s in enumerate(self.sense):  # with a remote sense point the output pads sit above the set voltage
                if s is not None:
                    out_v[k] = abs(m.convs[k].voltage) + float((s[0].mean(axis=0) + s[1]) @ i) + s[2]
            new = np.array([self._source_v(k) - vf - float((c.mean(axis=0) + s + g.mean(axis=0)) @ i)
                            for k, (c, s, g, vf) in enumerate(self.inputs)])
            if (new <= 0).any():
                self._collapse(int(np.argmin(new)))
            if np.allclose(new, v, rtol=1e-12, atol=0):
                return i, out, new
            v = new
        self._collapse(int(np.argmin(v)))

    def loads(self) -> list[tuple[str, str, str, bool]]:
        """(net, part, part whose ground pads it returns through, calculated) of every load of every rail."""
        m = self.m
        return [(d.net, d.ref, d.ref if d.converter is None else m.convs[d.converter].return_part, d.converter is not None)
                for d in m.drains if d.net in m.rails]

    def worst_all(self) -> tuple[dict, dict]:
        """({(net, part): its worst case}, {(net, part): the part it returns through}). Two converters can take their input
        at one part and return through two: the worse one counts."""
        worst, through = {}, {}
        for net, ref, gr, _ in self.loads():
            x = self.worst(net, ref, gr)
            was = worst.get((net, ref), x)
            above = max(x["above"], was["above"])
            if (net, ref) not in worst or x["total"] > was["total"]:
                worst[net, ref], through[net, ref] = x, gr
            worst[net, ref]["above"] = above
        return worst, through

    def worst(self, net: str, ref: str, ground_ref: str) -> dict:
        """The worst case of one load: its loss, the parts of it, the currents and the pads it is at."""
        m, r = self.m, self.m.rails[net]
        region = m.region_of[net]
        offset = abs(r.voltage) - abs(m.set_v[region])
        copper, links, ground, vf = self.copper.loss(net, ref, ground_ref)
        supply = copper + links
        both = _pairs(supply, ground)
        with_g, at_g = _bound(m, both, self.lo, self.hi)
        alone, at_a = _bound(m, supply, self.lo, self.hi)  # a ground below the reference is not counted
        k, a = int(np.argmax(with_g)), int(np.argmax(alone))
        i = at_g(k) if with_g[k] >= alone[a] else at_a(a)
        p = k // len(ground) if with_g[k] >= alone[a] else a
        q = int(np.argmax(ground @ i))
        below = float(_bound(m, -both, self.lo, self.hi)[0].max()) - offset - min(vf, 0.0)
        # a diode inside the sense loop lifts a load in front of it, but by nothing certain at light load: not credited
        vf = max(vf, 0.0)
        return {"i": i, "p": p, "q": q, "copper": float(copper[p] @ i), "links": float(links @ i) + vf,
                "ground": float(ground[q] @ i), "offset": offset, "above": max(0.0, below),
                "total": max(float(with_g[k]), float(alone[a])) + vf + offset}


def _pairs(supply: np.ndarray, ground: np.ndarray) -> np.ndarray:
    """Every supply pad with every ground pad (equal rows once), rows in the order supply pad, ground pad."""
    return (supply[:, None, :] + ground[None, :, :]).reshape(-1, supply.shape[1])


# ---- copper --------------------------------------------------------------------------------------------------------

def _unit(board: Board, net: str, source: str, sinks: list[Terminal], h: float, temp_c: float, cu: dict,
          columns: list[dict[str, float]] | None = None, amps: dict[str, float] | None = None) -> tuple[_Unit, DcSolution]:
    """Unit solves of one net (or the given columns), and the solution for the currents `amps`."""
    amps = amps or {}
    rail = Rail(net, Terminal(source, voltage=0.0), [replace(t, current=amps.get(t.ref, 0.0)) for t in sinks], temp_c)
    names = [t.ref for t in sinks]
    try:
        s = solve_dc_once(board, rail, h, net_cu=cu, merge=True,
                          columns=[{r: 1.0} for r in names] if columns is None else columns)
    except TreeError:
        raise
    except DcSetupError as e:
        raise TreeError(f"{net}: {e}") from e
    rows: dict[str, list[int]] = {}
    for k, (ref, _) in enumerate(s.pad_rows):
        rows.setdefault(ref, []).append(k)
    return _Unit(s.h, {r: np.array(k) for r, k in rows.items()}, [f"{r}.{n}" for r, n in s.pad_rows],
                 {r: k for k, r in enumerate(names)}, s.column_drops), s


def run_tree(board: Board, tree: PowerTree, rails: list[RailSpec], progress: Callable[[dict], None] | None = None,
             open_parts: list[str] | None = None, h_scale: float = 1.0) -> TreeResult:
    """Solve the tree and sign each of its rails off at its worst load combination. rails: the project's; those on a net of
    the tree take part. open_parts: what detection found that is neither entered nor ignored (power.detect.open_parts)."""
    check_tree(board, tree)
    whole = tree
    tree, idle = in_use(tree, rails)
    gaps = missing(tree)
    if gaps:
        raise TreeError("values are missing: " + "; ".join(gaps))
    for r in rails:
        if r.net in tree.nets() and r.ref_net != tree.ground:
            raise TreeError(f"rail {r.net!r} returns on {r.ref_net!r}, but the tree's ground is {tree.ground!r}")
    m = _Model(board, tree, rails)
    if not m.rails:
        raise TreeError("no rail of the project is on a net of the tree: add a rail with its loads first")
    if not any(d.hi > 0 for d in m.drains):
        raise TreeError("every load current is 0 A: give each load its current")
    temp = max(r.temp_c for r in m.rails.values())
    g, step, steps = tree.ground, 0, 4

    def tell(text: str) -> None:
        nonlocal step
        step += 1
        if progress:
            progress({"step": step, "steps": steps, "text": text})

    cu = {n: net_copper(board, n) for n in (*m.nets, g)}
    source = {**{n: tree.feeder_ref(n) for n in m.nets}, g: tree.supply.ref}
    sinks = {**{n: m.terminals(n) for n in m.nets}, g: m.ground_terminals()}
    h0 = {n: auto_h(board, n, cu[n]) * h_scale for n in cu}

    def solve(nets: list[str], h: dict[str, float], columns=None, amps: dict[str, dict] | None = None):
        def one(n):
            return n, _unit(board, n, source[n], sinks[n], h[n], temp, cu[n], columns, (amps or {}).get(n))
        with ThreadPoolExecutor(2) as pool:  # the ground, the largest net, beside the others
            return dict(pool.map(one, sorted(nets, key=lambda n: n != g)))

    tell("Solving the supply nets and the ground, coarse mesh")
    coarse = {n: u for n, (u, _) in solve(list(cu), h0).items()}
    tell("Solving again on a mesh twice as fine")
    fine = {n: u for n, (u, _) in solve(list(cu), {n: coarse[n].h / 2 for n in cu}).items()}
    capped = {n for n in cu if coarse[n].h / fine[n].h < MIN_REFINEMENT}

    case = _Case(_copper(m, fine, g))
    worst, ground_ref = case.worst_all()
    before = _copper(m, coarse, g)
    change = {key: _change(before, case.copper, key, ground_ref[key], x) for key, x in worst.items()}
    full, region_a, v_in = case.full_load()

    # a third mesh where a load misses the tolerance: unit solves again on the (small) supply nets, on the ground only the
    # worst cases of the loads that miss it
    missed = {key for key, (s, q) in change.items() if s + q > CONVERGENCE_TOL * worst[key]["total"]}
    share = {key: MESH_SHARE * CONVERGENCE_TOL * abs(worst[key]["total"]) for key in missed}
    on_path = {n for key in missed if change[key][0] > share[key] for n in _region_nets(m, key[0])}
    again = [n for n in m.nets if n in on_path and n not in capped]
    again_g = {key for key in missed if change[key][1] > share[key]} if g not in capped else set()
    tell("Refining where the mesh still matters")
    if again:
        for n, (u, _) in solve(again, {n: fine[n].h / 2 for n in again}).items():
            if fine[n].h / u.h < MIN_REFINEMENT:
                capped.add(n)
            coarse[n], fine[n] = fine[n], u
        case, before = _Case(_copper(m, fine, g)), _copper(m, coarse, g)
        worst, ground_ref = case.worst_all()
        change = {key: _change(before, case.copper, key, ground_ref[key], x) for key, x in worst.items()}
        full, region_a, v_in = case.full_load()
    amps = {n: _net_amps(m, n, full) for n in m.nets} | {g: m.injected(full)}
    final: dict[str, DcSolution] = {}
    if again_g:
        cases: list[np.ndarray] = []
        of: dict[tuple[str, str], int] = {}
        for key in sorted(again_g):
            i = worst[key]["i"]
            k = next((k for k, c in enumerate(cases) if np.allclose(c, i, rtol=1e-3, atol=1e-6)), None)
            if k is None:
                k = len(cases)
                cases.append(i)
            of[key] = k
        got, sol = solve([g], {g: fine[g].h / 2}, [m.injected(i) for i in cases], amps)[g]
        final[g] = sol
        if fine[g].h / got.h < MIN_REFINEMENT:
            capped.add(g)
        for key in again_g:
            x, i = worst[key], cases[of[key]]
            region = m.region_of[key[0]]
            rise = m.sign[region] * _rise(m, got, of[key], ground_ref[key], region)
            was = case.copper.ground_part(ground_ref[key], region) @ i
            change[key] = (change[key][0], float(np.max(np.abs(rise - was))))
            # the bound was taken on the mesh before; the finer ground's own extra is added to it, never taken off
            more = max(0.0, max(0.0, float(rise.max())) - max(0.0, float(was.max())))
            x["total"] += more
            x["ground"] += more
            x["above"] += max(0.0, max(0.0, -float(rise.min())) - max(0.0, -float(was.min())))
    tell("Solving the maps at full load")
    rest = [n for n in cu if n not in final]
    for n, (_, s) in solve(rest, {n: fine[n].h for n in rest}, [], amps).items():
        final[n] = s
    final = {n: replace(s, loading=copper_share(board, s, cu[n])) for n, s in final.items()}

    try:
        thin = _Case(_copper(m, fine, g, 1 / (1 - CU_THICKNESS_TOL)))
    except TreeCollapse:
        thin = None  # passes only with nominal copper: said in the rails' notes
    res = _result(m, case, thin, worst, change, ground_ref, capped, full, region_a, v_in, final, temp, open_parts or [], whole,
                   [c for c in idle if c.ref not in whole.ignored], [x.ref for x in changed_parts(board, tree)])
    res.solved = {n: Rail(n, Terminal(source[n], voltage=0.0), [replace(t, current=amps[n].get(t.ref, 0.0)) for t in sinks[n]], temp)
                  for n in cu}
    return res


def _copper(m: _Model, units: dict[str, _Unit], g: str, scale: float = 1.0) -> _Copper:
    return _Copper(m, {n: units[n] for n in m.nets}, units[g], scale)


def _region_nets(m: _Model, net: str) -> set[str]:
    """The nets whose copper is in the loss of a load on `net`."""
    region = m.region_of[net]
    sense = m.sense[region - 1] if region else None
    return {n for n, _ in m.path[net]} | ({n for n, _ in m.path[sense]} if sense else set())


def _change(before: _Copper, after: _Copper, key: tuple[str, str], ground_ref: str, x: dict) -> tuple[float, float]:
    """(|change of the supply part|, |change of the ground part|) of a load's worst case between two meshes."""
    a, b = before.loss(*key, ground_ref), after.loss(*key, ground_ref)
    return (abs(float((b[0][x["p"]] - a[0][x["p"]]) @ x["i"])), abs(float((b[2][x["q"]] - a[2][x["q"]]) @ x["i"])))


def _rise(m: _Model, u: _Unit, col: int, ref: str, region: int) -> np.ndarray:
    """Ground at each pad of `ref` above the 0 V reference of `region`, V, in column `col` of u."""
    def at(r):
        return u.v[u.rows[r], col] if r in u.rows else np.zeros(1)
    return at(ref) - (0.0 if region == 0 else at(m.convs[region - 1].reference_part).mean())


def _net_amps(m: _Model, net: str, i: np.ndarray) -> dict[str, float]:
    """The current each part draws from `net`: its loads, and through each link everything behind it."""
    out: dict[str, float] = {}
    for d, cur in zip(m.drains, i):
        for n, link in m.path[d.net]:
            if n == net:
                ref = link.ref if link else d.ref
                out[ref] = out.get(ref, 0.0) + cur
    return out


# ---- results ---------------------------------------------------------------------------------------------------------

def _problems(m: _Model, case: _Case) -> dict[int, list[str]]:
    """Per region, why its converter cannot hold the output at some load combination."""
    out: dict[int, list[str]] = {}
    for k, c in enumerate(m.convs):
        lo, hi, v = case.v_lo[k], case.v_hi[k], abs(c.voltage)
        pads = float(case.out_hi[k])  # above v when the sense point is behind copper or a series part
        if c.kind in ("ldo", "buck") and lo <= pads:
            what = f"{v:g} V" if pads < v * 1.001 else f"up to {pads:.3g} V at its pads ({v:g} V at the sense point)"
            out[k + 1] = [f"{c.ref} makes {what} from an input that can fall to {lo:.3g} V: it cannot hold its output"]
        elif c.kind == "boost" and hi >= v:
            out[k + 1] = [f"{c.ref} is a boost to {v:g} V, but its input can be {hi:.3g} V: it cannot hold its output"]
    for k in m.order:  # a converter behind one that fails is not held either
        up = m.region_of[m.convs[k].in_net]
        if up in out:
            out.setdefault(k + 1, []).append(f"{m.convs[k].ref} is fed by {m.convs[up - 1].ref}, which cannot hold its output")
    return out


def _result(m, case, thin, worst, change, ground_ref, capped, full, region_a, v_in, final, temp, open_parts, whole,
            idle, changed) -> TreeResult:
    tree, g = m.tree, m.tree.ground
    notes: list[Note] = []
    if open_parts:
        some = ", ".join(open_parts[:6]) + (f" and {len(open_parts) - 6} more" if len(open_parts) > 6 else "")
        notes.append(Note(f"power tree not complete: {some} not entered or marked as ignored; their current is missing from "
                          "the shared ground", UNVALIDATED))
    if changed:
        notes.append(Note(f"changed on the board since confirmed in the power tree: {', '.join(changed)}", UNVALIDATED))
    todo = [x.ref for x in (*tree.converters, *tree.links) if not x.confirmed]
    if todo:
        notes.append(Note(f"power tree not confirmed: {', '.join(todo)}", UNVALIDATED))
    for net, spec in m.rails.items():
        refs = [ref for ref, a in spec.sinks if ref in spec.assumed and a > 0 and f"{ref} on {net}" not in m.replaced]
        if refs:
            notes.append(Note(f"load currents of {net} not confirmed: {', '.join(refs)}", UNVALIDATED))
    if idle:
        notes.append(Note("no load current entered behind " + ", ".join(f"{c.ref} ({c.out_net})" for c in idle)
                          + ": solved at 0 A. Enter its loads, or mark it as ignored", UNVALIDATED))
    if m.replaced:
        notes.append(Note(f"calculated by the power tree, so the typed current is not used: {', '.join(m.replaced)}",
                          INFO))
    problems = _problems(m, case)
    thin_worst = thin.worst_all()[0] if thin else {}

    ground = final[g]
    pad_rise = ground.pad_drops
    vias = [replace(v, current=-v.current if v.current else 0.0) for v in ground.vias]
    ground = replace(ground, via_currents=-ground.via_currents + 0.0, vias=vias)
    results: dict[str, tuple[DcResult, ReturnResult]] = {}
    for net, spec in m.rails.items():
        keys = [k for k in worst if k[0] == net]
        if not keys:
            continue
        region = m.region_of[net]
        budget = spec.voltage * spec.budget_pct / 100
        loads = {}
        for key in keys:
            x, ref = worst[key], key[1]
            t = thin_worst[key]["total"] if thin else math.inf
            j = next(j for j, d in enumerate(m.drains) if (d.net, d.ref) == key)
            at_min = tuple(m.label(n) for n, d in enumerate(m.drains)
                           if d.converter is None and d.hi > d.lo and x["i"][n] == d.lo)
            loads[ref] = LoadOutcome(ref, x["total"], x["copper"], x["links"], x["ground"], x["offset"], x["above"],
                                     max(t, x["total"]), _relative(sum(change[key]), x["total"]),
                                     m.drains[j].converter is not None, at_min)
        rail_problems = tuple(problems.get(region, []))
        reference = tree.supply.ref if region == 0 else m.convs[region - 1].reference_part
        outcome = RailOutcome(net, tree.feeder_ref(net), abs(m.set_v[region]), reference, budget, loads,
                              (*m.nets, g), tuple(whole.ignored), rail_problems)
        used = _region_nets(m, net) | {g}
        warnings = list(notes)
        delta = max(x.delta for x in loads.values())
        converged = not used & capped and delta <= CONVERGENCE_TOL
        if used & capped:
            warnings.append(Note(f"refinement of {', '.join(sorted(used & capped))} stopped by the cell limit before "
                                 "convergence was shown; result is not sign-off grade", UNVALIDATED))
        elif not converged:
            bad = max(loads.values(), key=lambda x: x.delta)
            warnings.append(Note(f"mesh not converged: the total drop at {bad.ref} changed {bad.delta * 100:.1f} % at the "
                                 f"last refinement (limit {CONVERGENCE_TOL * 100:.0f} %); result is not sign-off grade",
                                 UNVALIDATED))
        w = outcome.worst
        if w.total_v <= budget < max(x.thin_copper_v for x in loads.values()):
            warnings.append(Note("the budget lies inside the copper-thickness tolerance band: pass depends on fab copper",
                                 CAUTION))
        sol = replace(final[net], v_source=outcome.set_v, v=final[net].v + outcome.set_v)
        warnings += [x for x in sol.warnings if x not in warnings]
        dc = DcResult(sol, converged, delta, sol.h, [(sol.h, sol.max_drop)], (w.total_v, max(x.thin_copper_v for x in
                      loads.values())), budget, outcome.passed, warnings, outcome)
        zero = 0.0 if region == 0 else float(np.mean([v for p, v in pad_rise.items()
                                                      if p.rsplit(".", 1)[0] == reference] or [0.0]))
        rise = {p: v - zero for p, v in pad_rise.items()}
        load_rise = {ref: max([v for p, v in rise.items() if p.rsplit(".", 1)[0] == gr], default=-zero)
                     for ref, gr in ((ref, ground_ref[(net, ref)]) for ref in loads)}
        gsol = replace(ground, v_source=-zero, load_drops=load_rise, max_drop=max(load_rise.values()),
                       pad_drops=rise)
        gdc = DcResult(gsol, converged, delta, gsol.h, [(gsol.h, gsol.max_drop)], (gsol.max_drop, gsol.max_drop), None, None,
                       [Note(f"{g} return: {x}", severity_of(x), getattr(x, "net", "")) for x in ground.warnings])
        results[net] = (dc, ReturnResult(g, gdc, load_rise, rise, reference))
    points = []
    for k, c in enumerate(m.convs):
        i_in, i_out = float(full[m.input_drain[k]]), float(region_a[k + 1])
        loss = v_in[k] * i_in - abs(c.voltage) * i_out
        points.append(ConverterPoint(c.ref, c.kind, c.out_net, float(v_in[k]), i_in, i_out, i_in - m.sign[k + 1] * i_out,
                                     float(loss), float(case.v_lo[k]), float(case.v_hi[k])))
    currents = {n: {r: float(a) for r, a in _net_amps(m, n, full).items()} for n in m.nets}
    links = [{"ref": k.ref, "to_net": k.to_net, "i": currents[k.from_net].get(k.ref, 0.0),
              "drop_v": currents[k.from_net].get(k.ref, 0.0) * k.r_ohm + (k.vf_v or 0.0)} for k in tree.links]
    return TreeResult(whole, temp, float(region_a[0]), points, links, results, {n: final[n] for n in m.nets}, ground,
                      {n: s.h for n, s in final.items()}, currents, notes)


def _relative(change: float, total: float) -> float:
    return change / abs(total) if total else (0.0 if change == 0 else math.inf)
