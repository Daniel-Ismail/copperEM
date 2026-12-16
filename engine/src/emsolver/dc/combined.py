"""Combined GND rise of several rails that return through the same reference net (information only).

Every rail's return is a linear network, so the rise of all rails together is the sum of the rails' rises. The
sum is taken on potentials (resampled by bilinear interpolation onto the finest grid among the inputs), and the
current density is recomputed from the summed potential: summing |J| would ignore the direction of the currents.
Nothing here enters a rail's budget or verdict (a rail's budget uses only its own return).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..model import Board
from .grid import LayerGrid
from .network import MIN_FACE, _pad_cells, rho_at
from .return_net import ReturnResult


@dataclass
class Combined:
    load_rise_v: dict[str, float]  # per load ref of every included rail: worst combined rise at its pads, V
    grids: list[LayerGrid]  # the finest grid among the inputs, one per layer
    j: list[np.ndarray]  # per layer (ny, nx): current per unit copper width of the combined return, A/m
    included: list[str]  # the rails (keys of the input) that were combined, in input order

    @property
    def grid(self) -> LayerGrid:
        return self.grids[0]


def _rise_maps(res: ReturnResult) -> dict[str, np.ndarray]:
    """Per layer (ny, nx) rise above the source's 0 V, V; NaN where there is no node or no live copper."""
    s = res.dc.solution
    out = {}
    for g, idx in zip(s.grids, s.node_index):
        m = np.full(idx.shape, np.nan)
        ok = idx >= 0
        m[ok] = s.v_source - s.v[idx[ok]]
        out[g.layer] = m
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


def _current_density(g: LayerGrid, rise: np.ndarray, sigma_t: float) -> np.ndarray:
    """|J| (A/m) per cell from the potential, as network.solve_dc_once does it: the link current is
    sigma t L_face (u_a - u_b) / h, a cell takes the flux-weighted mean over its faces. (The solver's extra
    conductance correction at terminal edges is not part of this: J next to a pad edge can differ slightly.)"""
    ny, nx = rise.shape
    jxy = []
    for face, (a_sl, b_sl) in ((g.fx, ((slice(None), slice(None, -1)), (slice(None), slice(1, None)))),
                               (g.fy, ((slice(None, -1), slice(None)), (slice(1, None), slice(None))))):
        ua, ub = rise[a_sl], rise[b_sl]
        m = np.isfinite(ua) & np.isfinite(ub) & (face >= MIN_FACE)
        f = np.where(m, face.astype(np.float64), 0.0)
        cur = np.where(m, sigma_t * f * (np.where(m, ua, 0.0) - np.where(m, ub, 0.0)), 0.0)
        length = f * g.h
        i_sum, l_sum = np.zeros((ny, nx)), np.zeros((ny, nx))
        for sl in (a_sl, b_sl):
            i_sum[sl] += cur
            l_sum[sl] += length
        jxy.append(np.divide(i_sum, l_sum, out=np.zeros_like(i_sum), where=l_sum > 0))
    jm = np.hypot(*jxy)
    jm[~np.isfinite(rise)] = 0.0
    return jm


def combine_returns(results: dict[str, ReturnResult], board: Board, temp_c: float = 20.0) -> Combined:
    """Combined rise of the returns in `results` (rail name -> its return; all on the same reference net).
    Raises ValueError for no input or for returns on different nets."""
    if not results:
        raise ValueError("no return results to combine")
    if len({r.net for r in results.values()}) != 1:
        raise ValueError("returns on different reference nets cannot be combined")
    net = next(iter(results.values())).net
    finest = min(results.values(), key=lambda r: r.dc.solution.h)
    fs = finest.dc.solution
    rise = {g.layer: np.zeros((g.ny, g.nx)) for g in fs.grids}
    maps = {name: _rise_maps(r) for name, r in results.items()}
    for name, r in results.items():
        for g in r.dc.solution.grids:
            dst = next((d for d in fs.grids if d.layer == g.layer), None)
            if dst is not None:
                rise[g.layer] += np.nan_to_num(_resample(maps[name][g.layer], g, dst))
    own = _rise_maps(finest)
    for layer in rise:  # no node of the finest solve (or a dropped island) stays without a value
        rise[layer][~np.isfinite(own[layer])] = np.nan
    rho = rho_at(temp_c)
    j = [_current_density(g, rise[g.layer], board.stackup.layer(g.layer).thickness / rho) for g in fs.grids]

    flat = np.full(len(fs.v), np.nan)
    for li, g in enumerate(fs.grids):
        idx = fs.node_index[li]
        ok = idx >= 0
        flat[idx[ok]] = rise[g.layer][ok]
    layers = [g.layer for g in fs.grids]
    pad_rise: dict[tuple[str, str], float] = {}
    for p in board.pads:
        if p.net != net:
            continue
        ids = _pad_cells(p, layers, fs.grids, fs.node_index)
        vals = flat[ids]
        vals = vals[np.isfinite(vals)]
        if len(vals):
            pad_rise[(p.ref, p.number)] = float(vals.mean())
    refs = dict.fromkeys(ref for r in results.values() for ref in r.load_rise_v)
    loads = {}
    for ref in refs:
        rises = [v for (r, _), v in pad_rise.items() if r == ref]
        if rises:  # a load with no pad on the net has no rise to report
            loads[ref] = max(rises)
    return Combined(loads, fs.grids, j, list(results))
