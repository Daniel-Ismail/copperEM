"""Resistive network for one rail: rasterised copper per layer, in-plane links, via links,
terminal handling and the sparse solve.

Model (see docs/superpowers/specs/2026-12-12-em-solver-design.md):
* one node per grid cell with copper coverage >= MIN_COVERAGE, on a grid shared by all layers;
* link conductance between adjacent cells: sigma * t * 2 c1 c2 / (c1 + c2) (coverage-weighted);
* the source terminal's pad cells are held at the source voltage (Dirichlet);
* every sink pad is one equipotential node (a soldered lead shorts its pad) and a sink's
  current is shared equally by its pads on the net;
* copper not connected to the source is dropped with a warning; a sink on it is an error.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import scipy.sparse as sp
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import spsolve
from shapely import contains_xy

from ..constants import ALPHA_CU, RHO_CU_20
from ..geometry import copper, net_layers, pad_polygon
from ..model import Board, Pad
from .grid import LayerGrid, grid_shape, rasterize

MAX_CELLS_PER_LAYER = 2_000_000
MIN_COVERAGE = 0.05
DIRECT_SOLVE_MAX = 200_000


class DcSetupError(ValueError):
    """The rail cannot be solved as described (bad net, terminal or connectivity)."""


@dataclass(frozen=True)
class Terminal:
    ref: str
    current: float | None = None  # sinks: current drawn, A
    voltage: float | None = None  # source: regulated voltage, V


@dataclass(frozen=True)
class Rail:
    net: str
    source: Terminal
    sinks: list[Terminal]
    temp_c: float = 20.0


@dataclass
class DcSolution:
    grids: list[LayerGrid]
    v: np.ndarray  # potential per raw node, V (NaN on dropped islands)
    node_index: np.ndarray  # (n_layers, ny, nx) raw node id or -1
    j: list[np.ndarray]  # per layer (ny, nx): current per unit copper width, A/m
    via_currents: np.ndarray  # A, one entry per via link
    max_drop: float  # worst sink-pad drop, V
    load_drops: dict[str, float]  # per sink ref: worst pad drop, V
    warnings: list[str]
    h: float
    v_source: float = 0.0
    pad_drops: dict[str, float] = field(default_factory=dict)  # "U1.A1" -> V

    def drop_map(self, layer_index: int) -> np.ndarray:
        """(ny, nx) drop from the source voltage, V; NaN where there is no copper."""
        idx = self.node_index[layer_index]
        out = np.full(idx.shape, np.nan)
        m = idx >= 0
        out[m] = self.v_source - self.v[idx[m]]
        return out


def rho_at(temp_c: float) -> float:
    return RHO_CU_20 * (1.0 + ALPHA_CU * (temp_c - 20.0))


def choose_sub(board: Board, net: str, h: float) -> int:
    """Scanline count per cell: line spacing at most half the thinnest track or pad on the net."""
    widths = [t.width for t in board.tracks if t.net == net] + [a.width for a in board.arcs if a.net == net]
    widths += [min(p.size) for p in board.pads if p.net == net]
    w_min = min(widths) if widths else h
    return int(min(32, max(4, math.ceil(2 * h / max(w_min, 1e-9)))))


def _terminal_pads(board: Board, rail: Rail, t: Terminal) -> list[Pad]:
    return [p for p in board.pads if p.ref == t.ref and p.net == rail.net]


def _pad_cells(pad: Pad, layers: list[str], grids: list[LayerGrid], node_index: np.ndarray) -> np.ndarray:
    """Raw node ids under the pad on each of its layers (nearest node if the pad is smaller than a cell)."""
    poly = pad_polygon(pad)
    minx, miny, maxx, maxy = poly.bounds
    out = []
    for li, layer in enumerate(layers):
        if layer not in pad.layers:
            continue
        g = grids[li]
        i0 = max(0, int(math.floor((minx - g.x0) / g.h)))
        i1 = min(g.nx - 1, int(math.floor((maxx - g.x0) / g.h)))
        j0 = max(0, int(math.floor((miny - g.y0) / g.h)))
        j1 = min(g.ny - 1, int(math.floor((maxy - g.y0) / g.h)))
        if i1 < i0 or j1 < j0:
            continue
        jj, ii = np.mgrid[j0 : j1 + 1, i0 : i1 + 1]
        cx = g.x0 + (ii + 0.5) * g.h
        cy = g.y0 + (jj + 0.5) * g.h
        ids = node_index[li, jj, ii]
        inside = contains_xy(poly, cx, cy) & (ids >= 0)
        if inside.any():
            out.append(ids[inside])
            continue
        # pad smaller than a cell: take the copper node nearest to the pad centre within reach
        jj, ii = np.mgrid[max(0, j0 - 1) : min(g.ny, j1 + 2), max(0, i0 - 1) : min(g.nx, i1 + 2)]
        ids = node_index[li, jj, ii]
        ok = ids >= 0
        if ok.any():
            d2 = ((g.x0 + (ii + 0.5) * g.h - pad.center[0]) ** 2 + (g.y0 + (jj + 0.5) * g.h - pad.center[1]) ** 2)
            d2 = np.where(ok, d2, np.inf)
            out.append(np.array([ids.flat[int(np.argmin(d2))]]))
    return np.unique(np.concatenate(out)) if out else np.zeros(0, dtype=np.int64)


def _via_links(board: Board, net: str, layers: list[str], grids: list[LayerGrid], node_index: np.ndarray, rho: float):
    """(a, b, G) arrays of via barrel links. Filled in by dc.vias (Task 6)."""
    try:
        from .vias import via_links_arrays
    except ImportError:  # pragma: no cover
        return np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0)
    return via_links_arrays(board, net, layers, grids, node_index, rho)


def solve_dc_once(board: Board, rail: Rail, h: float, sigma_scale: float = 1.0) -> DcSolution:
    """One DC solve of `rail` at cell size h (m). sigma_scale multiplies copper conductivity."""
    warnings: list[str] = []
    net = rail.net
    layers = net_layers(board, net)
    if not layers:
        raise DcSetupError(f"net {net!r} has no copper on any layer")
    polys = [copper(board, layer, net) for layer in layers]
    xs = [p.bounds for p in polys if not p.is_empty]
    bounds = (min(b[0] for b in xs), min(b[1] for b in xs), max(b[2] for b in xs), max(b[3] for b in xs))

    nx, ny = grid_shape(bounds, h)
    if nx * ny > MAX_CELLS_PER_LAYER:
        h0 = h
        h = math.sqrt((bounds[2] - bounds[0]) * (bounds[3] - bounds[1]) / MAX_CELLS_PER_LAYER)
        while True:
            nx, ny = grid_shape(bounds, h)
            if nx * ny <= MAX_CELLS_PER_LAYER:
                break
            h *= 1.01
        warnings.append(f"cell size raised from {h0 * 1e3:.4g} mm to {h * 1e3:.4g} mm to stay under "
                        f"{MAX_CELLS_PER_LAYER:,} cells per layer")
    sub = choose_sub(board, net, h)
    grids = [rasterize(p, bounds, h, sub, layer) for p, layer in zip(polys, layers)]

    rho = rho_at(rail.temp_c)
    sigma = sigma_scale / rho
    node_index = np.full((len(layers), ny, nx), -1, dtype=np.int64)
    n = 0
    for li, g in enumerate(grids):
        m = g.coverage >= MIN_COVERAGE
        cnt = int(m.sum())
        node_index[li][m] = np.arange(n, n + cnt)
        n += cnt
    if n == 0:
        raise DcSetupError(f"net {net!r}: copper is thinner than the grid can resolve at h = {h * 1e3:.3g} mm")
    cov_flat = np.zeros(n)
    for li, g in enumerate(grids):
        m = node_index[li] >= 0
        cov_flat[node_index[li][m]] = g.coverage[m]

    # in-plane links
    la, lb, lg = [], [], []
    for li, g in enumerate(grids):
        t = board.stackup.layer(layers[li]).thickness
        idx, c = node_index[li], g.coverage.astype(np.float64)
        for a_sl, b_sl in (((slice(None), slice(None, -1)), (slice(None), slice(1, None))),
                           ((slice(None, -1), slice(None)), (slice(1, None), slice(None)))):
            ia, ib = idx[a_sl], idx[b_sl]
            m = (ia >= 0) & (ib >= 0)
            c1, c2 = c[a_sl][m], c[b_sl][m]
            la.append(ia[m])
            lb.append(ib[m])
            lg.append(sigma * t * 2 * c1 * c2 / (c1 + c2))
    va, vb, vg = _via_links(board, net, layers, grids, node_index, rho / sigma_scale)
    n_inplane = sum(len(x) for x in la)
    la.append(va)
    lb.append(vb)
    lg.append(vg)
    a = np.concatenate(la)
    b = np.concatenate(lb)
    gl = np.concatenate(lg)

    # terminals -> groups
    group = np.arange(n, dtype=np.int64)  # raw node -> group id (n + k for terminal groups)
    src_pads = _terminal_pads(board, rail, rail.source)
    if not src_pads:
        raise DcSetupError(f"source {rail.source.ref} has no pad on net {net!r}")
    src_cells = np.unique(np.concatenate([_pad_cells(p, layers, grids, node_index) for p in src_pads]))
    if len(src_cells) == 0:
        raise DcSetupError(f"source {rail.source.ref}: no pad touches copper of {net!r} on the solve grid")
    S = n
    group[src_cells] = S
    sink_groups: list[tuple[str, str, int, float]] = []  # (ref, pad number, group id, current)
    next_id = n + 1
    for t in rail.sinks:
        pads = _terminal_pads(board, rail, t)
        if not pads:
            raise DcSetupError(f"sink {t.ref} has no pad on net {net!r}")
        per_pad = (t.current or 0.0) / len(pads)
        for p in pads:
            cells = _pad_cells(p, layers, grids, node_index)
            if len(cells) == 0:
                raise DcSetupError(f"sink {t.ref} pad {p.number}: no copper of {net!r} under it on the solve grid")
            if np.any(group[cells] != cells):
                raise DcSetupError(f"sink {t.ref} pad {p.number} overlaps another terminal's copper")
            group[cells] = next_id
            sink_groups.append((t.ref, p.number, next_id, per_pad))
            next_id += 1

    # reduce: Laplacian over groups
    uniq, inv = np.unique(group, return_inverse=True)
    m_red = len(uniq)
    ra, rb = inv[a], inv[b]
    keep = ra != rb
    ra, rb, rg = ra[keep], rb[keep], gl[keep]
    off = sp.coo_matrix((np.concatenate([-rg, -rg]), (np.concatenate([ra, rb]), np.concatenate([rb, ra]))),
                        shape=(m_red, m_red)).tocsr()
    diag = -np.asarray(off.sum(axis=1)).ravel()
    L = (off + sp.diags(diag)).tocsr()

    # connectivity to the source
    adj = sp.coo_matrix((np.ones(len(ra)), (ra, rb)), shape=(m_red, m_red))
    _, comp = connected_components(adj, directed=False)
    s_red = int(np.searchsorted(uniq, S))
    live = comp == comp[s_red]
    for ref, num, gid, _ in sink_groups:
        if not live[np.searchsorted(uniq, gid)]:
            raise DcSetupError(f"sink {ref} pad {num} is on copper of {net!r} not connected to source {rail.source.ref}")
    if not live.all():
        dead_raw = ~live[inv]
        area = float(cov_flat[dead_raw].sum() * h * h)
        n_isl = len(np.unique(comp[~live]))
        warnings.append(f"{n_isl} copper island(s) of {net} not connected to the source were ignored "
                        f"({area * 1e6:.3g} mm^2)")

    # solve for the live, non-source groups
    v_s = rail.source.voltage if rail.source.voltage is not None else 0.0
    unk = np.flatnonzero(live & (np.arange(m_red) != s_red))
    rhs = np.zeros(m_red)
    for _, _, gid, cur in sink_groups:
        rhs[np.searchsorted(uniq, gid)] -= cur
    v_red = np.full(m_red, np.nan)
    v_red[s_red] = v_s
    if len(unk):
        A = L[unk][:, unk].tocsr()
        bvec = rhs[unk] - L[unk][:, [s_red]].toarray().ravel() * v_s
        v_red[unk] = _solve_spd(A, bvec)
    v = v_red[inv]

    # drops
    pad_drops: dict[str, float] = {}
    load_drops: dict[str, float] = {}
    for ref, num, gid, _ in sink_groups:
        d = float(v_s - v_red[np.searchsorted(uniq, gid)])
        pad_drops[f"{ref}.{num}"] = d
        load_drops[ref] = max(load_drops.get(ref, -math.inf), d)
    max_drop = max(load_drops.values()) if load_drops else 0.0

    # current per unit copper width on each layer (A/m), from in-plane link currents
    i_link = gl * (v[a] - v[b])
    j_maps = []
    off_l = 0
    for li, g in enumerate(grids):
        kx = np.zeros((ny, nx))
        ky = np.zeros((ny, nx))
        idx = node_index[li]
        for axis, acc in ((1, kx), (0, ky)):
            if axis == 1:
                a_sl, b_sl = (slice(None), slice(None, -1)), (slice(None), slice(1, None))
            else:
                a_sl, b_sl = (slice(None, -1), slice(None)), (slice(1, None), slice(None))
            m = (idx[a_sl] >= 0) & (idx[b_sl] >= 0)
            cnt = int(m.sum())
            cur = np.zeros(m.shape)
            cur[m] = i_link[off_l : off_l + cnt]
            off_l += cnt
            acc[a_sl] += 0.5 * cur
            acc[b_sl] += 0.5 * cur
        c = np.maximum(g.coverage.astype(np.float64), MIN_COVERAGE)
        jm = np.hypot(kx, ky) / (h * c)
        jm[idx < 0] = 0.0
        jm[np.isnan(jm)] = 0.0
        j_maps.append(jm)
    via_currents = i_link[n_inplane:] if len(i_link) > n_inplane else np.zeros(0)

    return DcSolution(grids, v, node_index, j_maps, via_currents, max_drop, load_drops, warnings, h, v_s, pad_drops)


def _solve_spd(A: sp.csr_matrix, b: np.ndarray) -> np.ndarray:
    if A.shape[0] <= DIRECT_SOLVE_MAX:
        return spsolve(A.tocsc(), b)
    import pyamg
    from scipy.sparse.linalg import cg

    ml = pyamg.smoothed_aggregation_solver(A, symmetry="symmetric")
    x, info = cg(A, b, rtol=1e-10, maxiter=2000, M=ml.aspreconditioner())
    if info != 0:
        raise RuntimeError(f"DC solve did not converge (cg info={info})")
    return x
