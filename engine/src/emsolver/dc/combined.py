"""Combined GND rise of several rails that return through the same reference net (information only).

Every rail's return is a linear network driven by current injections (its loads in, its source out), so the
returns of all rails together are the sum of the rails' returns. Each solve, though, holds its own source's
reference pads at 0 V: rises taken from different 0 V references do not add. The potentials are therefore summed in
one common gauge, Phi = sum of the rails' rises (each resampled by bilinear interpolation onto the finest grid among
the inputs), and a load of rail k reports Phi at its pads minus the mean Phi over rail k's own source pads. With one
shared source that is the plain sum of the rises. Caveat: each solve ties its own source's pads together (one
equipotential terminal), so the superposition is exact only while a source's reference pads are local (one part,
close together); pads of one source spread far apart are shorted in every solve.

The current density adds by its signed components (the solver's own face currents, terminal-edge correction
included, DcSolution.jx / jy), resampled the same way; |J| is taken after the sum. Via segment currents add the same
way (signed, in the physical return direction), segment by segment (via name and layer pair). Nothing here enters a rail's
budget or verdict (a rail's budget uses only its own return).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from ..model import Board
from .grid import LayerGrid
from .network import ViaSegment, _pad_cells
from .return_net import ReturnResult


@dataclass
class Combined:
    load_rise_v: dict[str, float]  # per load ref of every included rail: worst combined rise above its own rail's source, V
    grids: list[LayerGrid]  # the finest grid among the inputs, one per layer
    j: list[np.ndarray]  # per layer (ny, nx): |current per unit copper width| of the combined return, A/m
    included: list[str]  # the rails (keys of the input) that were combined, in input order
    rise: list[np.ndarray]  # per layer (ny, nx): combined rise above `ref_part`'s source pads, V; NaN off copper
    ref_part: str  # the first included rail's source: the 0 V of `rise`
    # per via segment found in every included return: the sum of their currents (A, physical return direction);
    # connected if any return has it connected
    vias: list[ViaSegment] = field(default_factory=list)

    @property
    def grid(self) -> LayerGrid:
        return self.grids[0]


def compact(res: ReturnResult) -> ReturnResult:
    """`res` with only what combine_returns reads: node potentials, node index, grid geometry, jx / jy, and the
    terminals (net, source, loads) and via segment results (small). The |J| map and cell coverage / face arrays are
    dropped; node ids
    are stored as int32 and v / jx / jy as float32 (about half the bytes: relative error ~1e-7, far below the
    3-4 digits shown; a return's source is 0 V, so v is the rise itself, not a small difference of large values)."""
    s = res.dc.solution
    grids = [LayerGrid(g.layer, g.x0, g.y0, g.h, g.nx, g.ny, np.zeros((0, 0), np.float32)) for g in s.grids]
    f32 = [np.asarray(a, np.float32) for a in (*s.jx, *s.jy)]
    sol = replace(s, grids=grids, j=[], via_currents=np.zeros(0), warnings=[],
                  v=np.asarray(s.v, np.float32), node_index=np.asarray(s.node_index, np.int32),
                  jx=f32[:len(s.jx)], jy=f32[len(s.jx):])
    return replace(res, dc=replace(res.dc, solution=sol, warnings=[], history=[]))


def _maps(res: ReturnResult) -> list[tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """Per layer (rise above the solve's own source, jx, jy), each (ny, nx); NaN where there is no node."""
    s = res.dc.solution
    out = []
    for li, idx in enumerate(s.node_index):
        ok = idx >= 0
        rise = np.full(idx.shape, np.nan)
        rise[ok] = s.v_source - s.v[idx[ok]]
        jx, jy = (np.where(ok, c[li], np.nan) for c in (s.jx, s.jy))
        out.append((rise, jx, jy))
    return out


def _resample(src: np.ndarray, sg: LayerGrid, dg: LayerGrid) -> np.ndarray:
    """Bilinear interpolation of `src` (on grid `sg`, NaN = no value) at the cell centres of `dg`. A corner without
    a value is left out and the weights of the others renormalised; NaN where none of the four has one."""
    if sg.h == dg.h and sg.nx == dg.nx and sg.ny == dg.ny and sg.x0 == dg.x0 and sg.y0 == dg.y0:
        return src
    cx, cy = dg.centers()
    fx = np.clip((cx - sg.x0) / sg.h - 0.5, 0.0, sg.nx - 1.0)
    fy = np.clip((cy - sg.y0) / sg.h - 0.5, 0.0, sg.ny - 1.0)
    i0 = np.minimum(np.floor(fx).astype(int), max(sg.nx - 2, 0))
    j0 = np.minimum(np.floor(fy).astype(int), max(sg.ny - 2, 0))
    i1, j1 = np.minimum(i0 + 1, sg.nx - 1), np.minimum(j0 + 1, sg.ny - 1)
    tx, ty = (fx - i0)[None, :], (fy - j0)[:, None]
    num = np.zeros((dg.ny, dg.nx))
    den = np.zeros((dg.ny, dg.nx))
    for jj, ii, w in ((j0, i0, (1 - ty) * (1 - tx)), (j0, i1, (1 - ty) * tx),
                      (j1, i0, ty * (1 - tx)), (j1, i1, ty * tx)):
        val = src[jj[:, None], ii[None, :]]
        ok = np.isfinite(val)
        num += np.where(ok, val * w, 0.0)
        den += np.where(ok, w, 0.0)
    return np.divide(num, den, out=np.full(num.shape, np.nan), where=den > 0)


def _pad_mean(board: Board, net: str, ref: str, layers: list[str], grids: list[LayerGrid], node_index: np.ndarray,
              flat: np.ndarray, per_pad: bool) -> list[float]:
    """Mean of `flat` over the cells of `ref`'s pads on `net`: one value per pad (per_pad) or one over all of them."""
    cells = [_pad_cells(p, layers, grids, node_index) for p in board.pads if p.ref == ref and p.net == net]
    groups = cells if per_pad else ([np.concatenate(cells)] if cells else [])
    out = []
    for ids in groups:
        vals = flat[ids]
        vals = vals[np.isfinite(vals)]
        if len(vals):
            out.append(float(vals.mean()))
    return out


def combine_returns(results: dict[str, ReturnResult], board: Board) -> Combined:
    """Combined rise of the returns in `results` (rail name -> its return; all on the same reference net).

    Reference convention: a load of rail k reports the summed potential at its pads minus the mean summed potential
    over rail k's own source pads on the reference net (its own VRM's GND); `rise` is referred to the first rail's
    source (`ref_part`). Raises ValueError for no input, returns on different nets, or a source without a pad on the
    combined grid."""
    if not results:
        raise ValueError("no return results to combine")
    if len({r.net for r in results.values()}) != 1:
        raise ValueError("returns on different reference nets cannot be combined")
    net = next(iter(results.values())).net
    finest = min(results.values(), key=lambda r: r.dc.solution.h)
    fs = finest.dc.solution
    sums = {g.layer: [np.zeros((g.ny, g.nx)) for _ in range(3)] for g in fs.grids}  # phi, jx, jy
    for r in results.values():
        for g, maps in zip(r.dc.solution.grids, _maps(r)):
            dst = next((d for d in fs.grids if d.layer == g.layer), None)
            if dst is not None:
                for acc, m in zip(sums[g.layer], maps):
                    acc += np.nan_to_num(_resample(m, g, dst))
    off = [fs.node_index[li] < 0 for li in range(len(fs.grids))]  # no node of the finest solve: no value
    phi = [np.where(o, np.nan, sums[g.layer][0]) for g, o in zip(fs.grids, off)]
    j = [np.where(o, 0.0, np.hypot(sums[g.layer][1], sums[g.layer][2])) for g, o in zip(fs.grids, off)]

    flat = np.full(len(fs.v), np.nan)
    for li in range(len(fs.grids)):
        ok = ~off[li]
        flat[fs.node_index[li][ok]] = phi[li][ok]
    layers = [g.layer for g in fs.grids]
    src0: dict[str, float] = {}
    for name, r in results.items():
        m = _pad_mean(board, net, r.source_ref, layers, fs.grids, fs.node_index, flat, per_pad=False)
        if not m:
            raise ValueError(f"rail {name}: source {r.source_ref or '?'} has no pad on {net!r} on the combined grid")
        src0[name] = m[0]
    loads: dict[str, float] = {}
    for name, r in results.items():
        for ref in r.load_rise_v:
            pads = _pad_mean(board, net, ref, layers, fs.grids, fs.node_index, flat, per_pad=True)
            if pads:  # a load with no pad on the net has no rise to report
                loads[ref] = max(loads.get(ref, -np.inf), max(pads) - src0[name])
    first = next(iter(results))
    rise = [p - src0[first] for p in phi]
    return Combined(loads, fs.grids, j, list(results), rise, results[first].source_ref, _sum_vias(results))


def _sum_vias(results: dict[str, ReturnResult]) -> list[ViaSegment]:
    """Per via segment (name, from, to) found in every return of `results`: the summed current, in the first
    return's segment order. A segment missing from any return is left out: its sum would not be known."""
    per = [{(v.name, v.from_layer, v.to_layer): v for v in r.dc.solution.vias} for r in results.values()]
    out = []
    for key, v in per[0].items():
        parts = [p.get(key) for p in per]
        if all(x is not None for x in parts):
            out.append(replace(v, current=float(sum(x.current for x in parts)), connected=any(x.connected for x in parts)))
    return out
