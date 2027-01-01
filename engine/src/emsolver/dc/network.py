"""Resistive network for one rail: rasterised copper per layer, in-plane links, via links,
terminal handling and the sparse solve.

Model (see docs/superpowers/specs/2026-12-12-em-solver-design.md):
* one node per grid cell that has copper on one of its faces or coverage >= MIN_COVERAGE, on a
  grid shared by all layers; a cell that holds two pieces of copper with a gap between them has a
  node for each (dc/pieces.py), so a gap narrower than a cell still separates them;
* link conductance between adjacent cells from the copper on their shared face (cut-cell finite
  volumes): G = sigma * t * L_face / h. For a straight track at any angle theta the x-links give
  cos^2(theta) and the y-links sin^2(theta) of the track's conductance per length, so the
  network carries the exact 1 / (sigma t w) per unit length; a coverage-weighted link (used
  before) made 45-degree tracks up to 2.2x too resistive. Full cells give the usual sigma * t;
* the source terminal's pad cells are held at the source voltage (Dirichlet);
* every sink pad is one equipotential node (a soldered lead shorts its pad) and a sink's
  current is shared equally by its pads on the net;
* copper not connected to the source is dropped with a warning; a sink on it is an error.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field

import numpy as np
import scipy.sparse as sp
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import splu, spsolve
import shapely
from shapely import contains_xy

from ..constants import ALPHA_CU, RHO_CU_20
from ..geometry import net_copper, pad_polygon
from ..model import Board, Pad
from ..notes import CAUTION, UNVALIDATED, Note
from .grid import LayerGrid, grid_shape, rasterize
from .pieces import Split, split_cells, split_links
from .vias import via_attachments

MAX_CELLS_PER_LAYER = 2_000_000
MIN_COVERAGE = 0.05  # a cell with no copper face is a node only above this coverage (isolated copper)
MIN_FACE = 1e-3  # face copper below this fraction of h is ignored (corner slivers; conditioning)
DIRECT_SOLVE_MAX = 200_000
ITERATIVE_RTOL = 1e-8  # relative residual; drops come out accurate to ~1e-9, far below model error


class DcSetupError(ValueError):
    """The rail cannot be solved as described (bad net, terminal or connectivity)."""


@dataclass(frozen=True)
class Terminal:
    ref: str
    current: float | None = None  # sinks: current drawn, A
    voltage: float | None = None  # source: regulated voltage, V
    tied: bool = False  # sinks: the part joins its pads (a converter's ground pads), instead of an equal share per pad


@dataclass(frozen=True)
class Rail:
    net: str
    source: Terminal
    sinks: list[Terminal]
    temp_c: float = 20.0


@dataclass(frozen=True)
class ViaSegment:
    """Current in one barrel segment of a via or plated hole, between two layers it connects."""
    name: str  # "via <k>" (index into board.vias) or "pad <ref>.<number>" (plated hole)
    x: float  # m
    y: float
    net: str
    from_layer: str  # upper layer (stackup order)
    to_layer: str
    current: float  # A, positive from from_layer to to_layer; 0 on copper not connected to the source
    connected: bool  # False: the segment sits on a floating island (no current can flow)
    uuid: str = ""  # KiCad uuid of the via or pad this segment belongs to


@dataclass
class DcSolution:
    grids: list[LayerGrid]
    v: np.ndarray  # potential per raw node, V (NaN on dropped islands)
    node_index: np.ndarray  # (n_layers, ny, nx) raw node id or -1
    j: list[np.ndarray]  # per layer (ny, nx): current per unit copper width, A/m
    via_currents: np.ndarray  # A, one entry per via barrel segment (same order as `vias`)
    max_drop: float  # worst sink-pad drop, V
    load_drops: dict[str, float]  # per sink ref: worst pad drop, V
    warnings: list[str]
    h: float
    v_source: float = 0.0
    pad_drops: dict[str, float] = field(default_factory=dict)  # "U1.A1" -> V
    iterations: int = 0  # CG iterations (0 = direct solve)
    i_source: float = 0.0  # current delivered by the source, A (from the solved potentials)
    vias: list[ViaSegment] = field(default_factory=list)
    # per layer (ny, nx): the signed x / y components behind `j` (j = hypot(jx, jy)), A/m, in the direction of
    # falling potential; superposition of several solves adds these, not `j`
    jx: list[np.ndarray] = field(default_factory=list)
    jy: list[np.ndarray] = field(default_factory=list)
    # with `columns` given to solve_dc_once: the sink pads (ref, number) and their drop in each column, V (rows, columns)
    pad_rows: list[tuple[str, str]] = field(default_factory=list)
    column_drops: np.ndarray | None = None
    network: Network | None = None  # with `keep` given to solve_dc_once
    # per layer: (share of the copper's current limit, copper width in m), dc.loading.copper_share; None: not computed
    loading: list[tuple[np.ndarray, np.ndarray]] | None = None

    @property
    def via_current_max(self) -> float:
        """Largest |current| in any via segment connected to the source, A (0 if there is none)."""
        cur = [abs(v.current) for v in self.vias if v.connected]
        return max(cur) if cur else 0.0

    def drop_map(self, layer_index: int) -> np.ndarray:
        """(ny, nx) drop from the source voltage, V; NaN where there is no copper."""
        idx = self.node_index[layer_index]
        out = np.full(idx.shape, np.nan)
        m = idx >= 0
        out[m] = self.v_source - self.v[idx[m]]
        return out


_X_LINKS = ((slice(None), slice(None, -1)), (slice(None), slice(1, None)))  # (j, i) - (j, i + 1)
_Y_LINKS = ((slice(None, -1), slice(None)), (slice(1, None), slice(None)))  # (j, i) - (j + 1, i)


def node_mask(g: LayerGrid) -> np.ndarray:
    """(ny, nx) the cells of one layer's grid that are nodes of the cut-cell network: coverage >= MIN_COVERAGE, or
    copper (>= MIN_FACE) on one of the cell's faces. Shared with pdn/plane/paths.py."""
    m = g.coverage >= MIN_COVERAGE
    # every cell with copper on a face is a node: a thin track crossing a cell corner leaves
    # only a sliver in the corner cells, and dropping them would break the track
    fx, fy = g.fx >= MIN_FACE, g.fy >= MIN_FACE
    m[:, :-1] |= fx
    m[:, 1:] |= fx
    m[:-1, :] |= fy
    m[1:, :] |= fy
    return m


def inplane_links(grids: list[LayerGrid], node_index: np.ndarray
                  ) -> list[tuple[int, np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
    """The in-plane links of the cut-cell network, per layer its x-links then its y-links (_X_LINKS, _Y_LINKS):
    (layer index, mask over the faces, raw node ids a, b of each link's two cells, its face copper / h as float64).
    A link joins two node cells whose shared face holds copper >= MIN_FACE. Shared with pdn/plane/paths.py."""
    out = []
    for li, g in enumerate(grids):
        idx = node_index[li]
        for (a_sl, b_sl), face in ((_X_LINKS, g.fx), (_Y_LINKS, g.fy)):
            ia, ib = idx[a_sl], idx[b_sl]
            m = (ia >= 0) & (ib >= 0) & (face >= MIN_FACE)
            out.append((li, m, ia[m], ib[m], face[m].astype(np.float64)))
    return out


def rho_at(temp_c: float) -> float:
    return RHO_CU_20 * (1.0 + ALPHA_CU * (temp_c - 20.0))


def choose_sub(board: Board, net: str, h: float) -> int:
    """Scanlines per cell row: at most half the thinnest track or pad apart, and at least 16
    (coverage of a partial row is quantised to 1/sub; 16 keeps that under 3 % of one row)."""
    widths = [t.width for t in board.tracks if t.net == net] + [a.width for a in board.arcs if a.net == net]
    widths += [min(p.size) for p in board.pads if p.net == net]
    w_min = min(widths) if widths else h
    return int(min(64, max(16, math.ceil(2 * h / max(w_min, 1e-9)))))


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
        # pad thinner than a cell: take every copper cell the pad overlaps
        boxes = shapely.box(g.x0 + ii * g.h, g.y0 + jj * g.h, g.x0 + (ii + 1) * g.h, g.y0 + (jj + 1) * g.h)
        over = (ids >= 0) & (shapely.area(shapely.intersection(boxes, poly)) > 0.01 * g.h * g.h)
        if over.any():
            out.append(ids[over])
            continue
        # pad far smaller than a cell: the copper node nearest to the pad centre within reach
        jj, ii = np.mgrid[max(0, j0 - 1) : min(g.ny, j1 + 2), max(0, i0 - 1) : min(g.nx, i1 + 2)]
        ids = node_index[li, jj, ii]
        ok = ids >= 0
        if ok.any():
            d2 = ((g.x0 + (ii + 0.5) * g.h - pad.center[0]) ** 2 + (g.y0 + (jj + 0.5) * g.h - pad.center[1]) ** 2)
            d2 = np.where(ok, d2, np.inf)
            out.append(np.array([ids.flat[int(np.argmin(d2))]]))
    return np.unique(np.concatenate(out)) if out else np.zeros(0, dtype=np.int64)


@dataclass
class Network:
    """The reduced resistive network of one rail at one cell size (assemble), before any load case is solved."""
    layers: list[str]
    grids: list[LayerGrid]
    h: float
    node_index: np.ndarray  # (n_layers, ny, nx) raw node id or -1
    sigma: float  # S/m
    a: np.ndarray  # raw node ids of each link's ends, and its conductance
    b: np.ndarray
    gl: np.ndarray
    link_masks: list[np.ndarray]
    face_of: np.ndarray  # per in-plane link: the cell face it crosses, counted through link_masks
    split: Split  # the cells that hold several pieces of copper
    n_inplane: int  # the first links are in-plane, then the via attachments' extra links, then the barrels
    n_extra: int
    barrel_info: list[tuple[str, float, float, str, str, str]]
    uniq: np.ndarray  # reduced node -> group id
    inv: np.ndarray  # raw node -> reduced node
    L: sp.csr_matrix  # Laplacian over the reduced nodes
    s_red: int  # the source's reduced node
    live: np.ndarray  # per reduced node: connected to the source
    sink_groups: list[tuple[str, str, int, float]]  # (ref, pad number, group id, current)
    warnings: list[str]
    amg: object | None = None  # the multigrid hierarchy over `unknowns`, once an iterative solve has built it

    @property
    def unknowns(self) -> np.ndarray:
        """The reduced nodes to solve for: live, and not the source."""
        return np.flatnonzero(self.live & (np.arange(len(self.uniq)) != self.s_red))


def assemble(board: Board, rail: Rail, h: float, sigma_scale: float = 1.0, net_cu: dict | None = None,
             merge: bool = False, bounds: tuple[float, float, float, float] | None = None) -> Network:
    """The network of `rail` at cell size h (m); arguments as solve_dc_once. bounds: the grid's extent, when it is not
    the copper's own (a window of the board, dc/local.py)."""
    warnings: list[str] = []
    net = rail.net
    net_cu = net_copper(board, net) if net_cu is None else net_cu
    layers = list(net_cu)
    if not layers:
        raise DcSetupError(f"net {net!r} has no copper on any layer")
    polys = [net_cu[layer] for layer in layers]
    xs = [p.bounds for p in polys if not p.is_empty]
    if bounds is None:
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
        warnings.append(Note(f"cell size raised from {h0 * 1e3:.4g} mm to {h * 1e3:.4g} mm to stay under "
                             f"{MAX_CELLS_PER_LAYER:,} cells per layer", UNVALIDATED))
    sub = choose_sub(board, net, h)
    grids = [rasterize(p, bounds, h, sub, layer) for p, layer in zip(polys, layers)]

    rho = rho_at(rail.temp_c)
    sigma = sigma_scale / rho
    node_index = np.full((len(layers), ny, nx), -1, dtype=np.int64)
    n = 0
    for li, g in enumerate(grids):
        m = node_mask(g)
        cnt = int(m.sum())
        node_index[li][m] = np.arange(n, n + cnt)
        n += cnt
    if n == 0:
        raise DcSetupError(f"net {net!r}: copper is thinner than the grid can resolve at h = {h * 1e3:.3g} mm")
    cov_flat = np.zeros(n)
    for li, g in enumerate(grids):
        m = node_index[li] >= 0
        cov_flat[node_index[li][m]] = g.coverage[m]

    # in-plane links: G = sigma t L_face / h, per layer x-links then y-links (link_masks keeps the order)
    la, lb, lg = [], [], []
    link_masks = []
    for li, m, ia, ib, face in inplane_links(grids, node_index):
        t = board.stackup.layer(layers[li]).thickness
        link_masks.append(m)
        la.append(ia)
        lb.append(ib)
        lg.append(sigma * t * face)
    x_link = np.concatenate([np.full(len(x), k % 2 == 0) for k, x in enumerate(la)])
    split = split_cells(polys, grids, node_index, MIN_FACE)
    pa, pb, pg, face_of = split_links(split, np.concatenate(la), np.concatenate(lb), np.concatenate(lg), x_link)
    la, lb, lg = [pa], [pb], [pg]
    n_inplane = len(pa)
    n = len(split.cell_of)  # the extra pieces follow the cells
    att = via_attachments(board, net, layers, grids, node_index, n, sigma, rho / sigma_scale, split=split)
    n += att.n_aux  # then the aux nodes (Peaceman via attachments)
    cov_flat = np.concatenate([cov_flat[split.cell_of] * split.share, np.zeros(att.n_aux)])
    for links in (att.extra, att.barrel):
        if links:
            ea, eb, eg = zip(*links)
            la.append(np.array(ea, np.int64))
            lb.append(np.array(eb, np.int64))
            lg.append(np.array(eg, np.float64))
    n_extra = len(att.extra)
    a = np.concatenate(la)
    b = np.concatenate(lb)
    gl = np.concatenate(lg)

    # terminals -> groups
    group = np.arange(n, dtype=np.int64)  # raw node -> group id (n + k for terminal and disc groups)
    cell_pad = np.full(n, -1, dtype=np.int64)  # raw node -> index into term_polys
    term_polys: list = []

    def under(pad: Pad) -> np.ndarray:
        poly = pad_polygon(pad)
        cells = _pad_cells(pad, layers, grids, node_index)
        return np.unique(np.array([split.node_at(c, poly) for c in cells.tolist()], dtype=np.int64))

    def _mark(pad: Pad, cells: np.ndarray) -> None:
        term_polys.append(pad_polygon(pad))
        cell_pad[cells] = len(term_polys) - 1

    src_pads = _terminal_pads(board, rail, rail.source)
    if not src_pads:
        raise DcSetupError(f"source {rail.source.ref} has no pad on net {net!r}")
    src_lists = []
    for p in src_pads:
        cells = under(p)
        _mark(p, cells)
        src_lists.append(cells)
    src_cells = np.unique(np.concatenate(src_lists))
    if len(src_cells) == 0:
        raise DcSetupError(f"source {rail.source.ref}: no pad touches copper of {net!r} on the solve grid")
    S = n
    group[src_cells] = S
    owner: dict[int, str] = {S: f"source {rail.source.ref}"}  # terminal group id -> terminal name

    # union-find over group ids >= n: pads of one terminal that share cells, and via discs
    parent: dict[int, int] = {}

    def find(x: int) -> int:
        root = x
        while (up := parent.get(root, root)) != root:
            root = up
        while x != root:  # point the whole chain at the root: a pad over a via field joins hundreds of discs
            parent[x], x = root, parent[x]
        return root

    def roots(cells: np.ndarray) -> set[int]:
        """The groups the raw nodes `cells` belong to already."""
        return {find(int(g)) for g in np.unique(group[cells]) if g >= n}

    sink_groups: list[tuple[str, str, int, float]] = []  # (ref, pad number, group id, current)
    next_id = n + 1
    joined: set[tuple[str, ...]] = set()  # merge: the terminals joined
    for t in rail.sinks:
        first = None  # a tied terminal's first pad group
        pads = _terminal_pads(board, rail, t)
        if not pads:
            raise DcSetupError(f"sink {t.ref} has no pad on net {net!r}")
        per_pad = (t.current or 0.0) / len(pads)
        for p in pads:
            cells = under(p)
            if len(cells) == 0:
                raise DcSetupError(f"sink {t.ref} pad {p.number}: no copper of {net!r} under it on the solve grid")
            gid = next_id
            next_id += 1
            owner[gid] = f"sink {t.ref}"
            if t.tied and first is not None:
                parent[find(first)] = gid
            first = gid
            for other in sorted(roots(cells) - {gid}):
                if owner[other] != owner[gid] and merge:
                    joined.add((owner[other], owner[gid]))
                elif owner[other] != owner[gid]:
                    raise DcSetupError(
                        f"sink {t.ref} pad {p.number} overlaps the copper of {owner[other]} on the solve grid "
                        f"(h = {h * 1e3:.4g} mm): the two terminals cannot be told apart at this cell size")
                parent[other] = gid  # pads of the same part that share cells: one equipotential group
            group[cells] = gid
            _mark(p, cells)
            sink_groups.append((t.ref, p.number, gid, per_pad))

    # via discs: equipotential; a disc touching a terminal (via in pad) joins that terminal
    for cells, circle in att.discs:
        gid = next_id
        next_id += 1
        joins = roots(cells)
        terms = sorted(r for r in joins if r in owner)
        names = sorted({owner[r] for r in terms})
        if len(names) > 1 and merge:
            joined.add(tuple(names))
        elif len(names) > 1:
            x, y = circle.centroid.x, circle.centroid.y
            raise DcSetupError(f"via at ({x * 1e3:.3f}, {y * 1e3:.3f}) mm joins {names[0]} and {names[1]}: "
                               "the barrel would short two terminals")
        for other in joins:
            parent[other] = gid
        if terms:  # the disc becomes part of the terminal (keeps the terminal's name)
            owner[gid] = names[0]
        fresh = cells[cell_pad[cells] < 0]
        group[cells] = gid
        if len(fresh):
            term_polys.append(circle)
            cell_pad[fresh] = len(term_polys) - 1
    if parent:
        ids = np.unique(group[group >= n])
        roots = np.array([find(int(g)) for g in ids], dtype=group.dtype)
        hi = group >= n
        group[hi] = roots[np.searchsorted(ids, group[hi])]
        sink_groups = [(ref, num, find(gid), cur) for ref, num, gid, cur in sink_groups]
    S = find(S)

    _terminal_edge_correction(a[:n_inplane], b[:n_inplane], gl, group, n, cell_pad, term_polys, grids, node_index, h,
                              split.cell_of)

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
    s_red = _reduced(uniq, S)
    live = comp == comp[s_red]
    for ref, num, gid, _ in sink_groups:
        if not live[_reduced(uniq, gid)]:
            # an unfilled zone is the usual cause: say so (the importer's note carries the net)
            unfilled = [str(w) for w in board.warnings if getattr(w, "net", None) == net and "has no fill" in w]
            raise DcSetupError(f"sink {ref} pad {num} is on copper of {net!r} not connected to source {rail.source.ref}"
                               + "".join(f"; {w}" for w in unfilled))
    if not live.all():
        dead_raw = ~live[inv]
        area = float(cov_flat[dead_raw].sum() * h * h)
        n_isl = len(np.unique(comp[~live]))
        warnings.append(Note(f"{n_isl} copper island(s) of {net} not connected to the source were ignored "
                             f"({area * 1e6:.3g} mm^2)", CAUTION))

    if joined:
        some = ", ".join(sorted(" and ".join(j) for j in joined)[:3])
        warnings.append(Note(f"parts whose pads share copper on {net} were solved as one point: {some}"
                             + (f" and {len(joined) - 3} more" if len(joined) > 3 else ""), CAUTION))

    return Network(layers, grids, h, node_index, sigma, a, b, gl, link_masks, face_of, split, n_inplane, n_extra, att.barrel_info, uniq,
                   inv, L, s_red, live, sink_groups, warnings)


def solve_dc_once(board: Board, rail: Rail, h: float, sigma_scale: float = 1.0,
                  guess: DcSolution | None = None, net_cu: dict | None = None,
                  columns: list[dict[str, float]] | None = None, merge: bool = False, keep: bool = False) -> DcSolution:
    """One DC solve of `rail` at cell size h (m). sigma_scale multiplies copper conductivity.
    guess: a solution of the same rail on another grid, used only as the iterative solver's start.
    net_cu: geometry.net_copper(board, rail.net), if the caller already built it.
    columns: more load cases on the same network, each the currents (A, by sink ref; one left out draws nothing), solved
    with one matrix set-up; their drops at every sink pad are DcSolution.column_drops.
    merge: two terminals that share a cell or a via are joined, with a caution, instead of refused: for a net every part of
    the board is on (the ground), where the parts really share that copper.
    keep: leave the network on the solution (DcSolution.network), for more load cases on it."""
    net = assemble(board, rail, h, sigma_scale, net_cu, merge)
    layers, grids, h, node_index, warnings = net.layers, net.grids, net.h, net.node_index, net.warnings
    a, b, gl, link_masks, n_inplane, n_extra = net.a, net.b, net.gl, net.link_masks, net.n_inplane, net.n_extra
    uniq, inv, L, s_red, sink_groups = net.uniq, net.inv, net.L, net.s_red, net.sink_groups
    ny, nx = node_index.shape[1:]
    m_red = len(uniq)

    # solve for the live, non-source groups
    v_s = rail.source.voltage if rail.source.voltage is not None else 0.0
    unk = net.unknowns
    rhs = np.zeros(m_red)
    for _, _, gid, cur in sink_groups:
        rhs[_reduced(uniq, gid)] -= cur
    u_red = np.full(m_red, np.nan)  # potential relative to the source (solved with source = 0 V)
    u_red[s_red] = 0.0
    iterations = 0
    pad_rows, column_drops = [], None
    if columns is not None:
        pad_rows = [(ref, num) for ref, num, _, _ in sink_groups]
        rows = np.array([_reduced(uniq, gid) for _, _, gid, _ in sink_groups], dtype=np.int64)
        n_pads: dict[str, int] = {}
        for ref, _ in pad_rows:
            n_pads[ref] = n_pads.get(ref, 0) + 1
        column_drops = np.zeros((len(rows), len(columns)))
        if len(unk) and columns:
            solve = spd_solver(L[unk][:, unk].tocsr())
            for k, col in enumerate(columns):
                b_col = np.zeros(m_red)
                for (ref, _), row in zip(pad_rows, rows):
                    b_col[row] -= col.get(ref, 0.0) / n_pads[ref]
                x = np.zeros(m_red)
                x[unk] = solve(b_col[unk])
                column_drops[:, k] = -x[rows]
    if len(unk):
        x0 = _guess_vector(guess, layers, grids, node_index, inv, m_red, net.split.cell_of)[unk] if guess is not None else None
        u_red[unk], iterations, net.amg = _solve_spd(L[unk][:, unk].tocsr(), rhs[unk], x0)
    v_red = v_s + u_red
    v = v_red[inv]
    # current delivered by the source, from the solved potentials (a conservation check)
    i_source = float(np.ravel(L[[s_red]] @ np.nan_to_num(u_red))[0])

    # drops
    pad_drops: dict[str, float] = {}
    load_drops: dict[str, float] = {}
    for ref, num, gid, _ in sink_groups:
        d = float(-u_red[_reduced(uniq, gid)])
        pad_drops[f"{ref}.{num}"] = d
        load_drops[ref] = max(load_drops.get(ref, -math.inf), d)
    max_drop = max(load_drops.values()) if load_drops else 0.0

    # current per unit copper width on each layer (A/m): on every face the normal component is
    # I_face / L_face; a cell takes the flux-weighted mean over its two x faces and two y faces
    u = u_red[inv]
    i_link = gl * (u[a] - u[b])
    i_face = np.bincount(net.face_of, i_link[:n_inplane], minlength=sum(int(m.sum()) for m in link_masks))
    j_maps, jx_maps, jy_maps = [], [], []
    off_l = 0
    for li, g in enumerate(grids):
        jxy = []
        for k, ((a_sl, b_sl), face) in enumerate(((_X_LINKS, g.fx), (_Y_LINKS, g.fy))):
            m = link_masks[2 * li + k]
            cnt = int(m.sum())
            cur = np.zeros(m.shape)
            cur[m] = i_face[off_l:off_l + cnt]
            off_l += cnt
            length = np.where(m, face.astype(np.float64) * h, 0.0)
            i_sum, l_sum = np.zeros((ny, nx)), np.zeros((ny, nx))
            for sl in (a_sl, b_sl):
                i_sum[sl] += cur
                l_sum[sl] += length
            jxy.append(np.divide(i_sum, l_sum, out=np.zeros_like(i_sum), where=l_sum > 0))
        jm = np.hypot(*jxy)
        off_node = node_index[li] < 0
        jm[off_node] = 0.0
        for comp in jxy:
            comp[off_node] = 0.0
        j_maps.append(jm)
        jx_maps.append(jxy[0])
        jy_maps.append(jxy[1])
    i_via = i_link[n_inplane + n_extra:]
    via_live = np.isfinite(i_via)  # NaN: both ends on a dropped island
    via_currents = np.where(via_live, i_via, 0.0)
    vias = [ViaSegment(name, x, y, rail.net, fl, tl, float(c), bool(ok), uid)
            for (name, x, y, fl, tl, uid), c, ok in zip(net.barrel_info, via_currents, via_live)]

    return DcSolution(grids, v, node_index, j_maps, via_currents, max_drop, load_drops, warnings, h, v_s, pad_drops,
                      iterations, i_source, vias, jx_maps, jy_maps, pad_rows, column_drops, network=net if keep else None)


def _reduced(uniq: np.ndarray, gid: int) -> int:
    """Position of group id `gid` in the sorted reduced-node list; it must be there exactly."""
    k = int(np.searchsorted(uniq, gid))
    if k >= len(uniq) or uniq[k] != gid:
        raise RuntimeError(f"internal error: terminal group {gid} is missing from the reduced network")
    return k


def _terminal_edge_correction(a, b, g, group, n, cell_pad, term_polys, grids, node_index, h, cell_of) -> None:
    """Boundary correction for links leaving a terminal (in place on g).

    A terminal pad is an equipotential region, but its potential lives at the centres of the
    cells inside it. The part of a link that still lies inside the pad carries no voltage drop,
    so the resistive length is h - d, not h (d = length of the link inside the pad). Without
    this, every terminal looks about half a cell smaller than it is: a first-order bias of a
    few percent on spreading resistance (validation annulus case)."""
    ta = (group[a] >= n) & (cell_pad[a] >= 0)
    tb = (group[b] >= n) & (cell_pad[b] >= 0)
    edge = np.flatnonzero(ta ^ tb)
    if len(edge) == 0:
        return
    t_node = np.where(ta[edge], a[edge], b[edge])
    o_node = np.where(ta[edge], b[edge], a[edge])
    li, iy, ix = np.unravel_index(np.flatnonzero(node_index.ravel() >= 0), node_index.shape)
    # node ids are assigned densely in raw-major order, so the k-th cell that is a node has id k
    t_node, o_node, t_pad = cell_of[t_node], cell_of[o_node], cell_pad[t_node]
    g0 = grids[0]
    cx = g0.x0 + (ix + 0.5) * h
    cy = g0.y0 + (iy + 0.5) * h
    lines = shapely.linestrings(np.stack([np.stack([cx[t_node], cy[t_node]], 1),
                                          np.stack([cx[o_node], cy[o_node]], 1)], 1))
    polys = np.array(term_polys, dtype=object)[t_pad]
    d = shapely.length(shapely.intersection(lines, polys))
    g[edge] *= h / (h - np.minimum(d, 0.9 * h))


def _guess_vector(guess: DcSolution, layers, grids, node_index, inv, m_red, cell_of) -> np.ndarray:
    """Potentials (relative to the source) of `guess`, sampled at this grid's nodes, per reduced node.
    Bilinear between the coarse cell centres that are nodes; where none of the four is, 0."""
    n = len(inv)
    u0 = np.zeros(n)
    g_layers = [g.layer for g in guess.grids]
    for li, layer in enumerate(layers):
        if layer not in g_layers:
            continue
        gi = g_layers.index(layer)
        gg, drop = guess.grids[gi], guess.drop_map(gi)
        idx = node_index[li]
        jj, ii = np.nonzero(idx >= 0)
        fx = (grids[li].x0 + (ii + 0.5) * grids[li].h - gg.x0) / gg.h - 0.5  # in coarse cell-centre units
        fy = (grids[li].y0 + (jj + 0.5) * grids[li].h - gg.y0) / gg.h - 0.5
        i0, j0 = np.floor(fx).astype(np.int64), np.floor(fy).astype(np.int64)
        wx, wy = fx - i0, fy - j0
        ok = np.isfinite(drop)
        val, okf = np.where(ok, drop, 0.0).ravel(), ok.astype(np.float64).ravel()
        num, den = np.zeros(len(ii)), np.zeros(len(ii))
        for di, dj, w in ((0, 0, (1 - wx) * (1 - wy)), (1, 0, wx * (1 - wy)), (0, 1, (1 - wx) * wy), (1, 1, wx * wy)):
            k = np.clip(j0 + dj, 0, gg.ny - 1) * gg.nx + np.clip(i0 + di, 0, gg.nx - 1)
            num += w * val[k]
            den += w * okf[k]
        u0[idx[jj, ii]] = -np.divide(num, den, out=np.zeros_like(num), where=den > 1e-9)
    u0[:len(cell_of)] = u0[cell_of]
    cnt = np.bincount(inv, minlength=m_red)
    return np.bincount(inv, weights=u0, minlength=m_red) / np.maximum(cnt, 1)


_RNG_LOCK = threading.Lock()  # guards numpy's global RNG around the AMG setup in _solve_spd


def _amg(A: sp.csr_matrix):
    """The algebraic multigrid hierarchy of A (_solve_spd, spd_solver)."""
    import pyamg

    # pyamg draws random start vectors from numpy's global RNG (spectral radius estimates);
    # pin it so identical inputs give bit-identical results, then restore the caller's state.
    # The RNG is process-global and a DC job solves its rail and its return in two threads at
    # once: the lock keeps one thread's seed/restore from interleaving with the other's setup.
    with _RNG_LOCK:
        state = np.random.get_state()
        np.random.seed(0)
        try:
            # Classical (Ruge-Stuben) AMG: the matrix is an M-matrix from a 2-D Laplacian; on a
            # 1.3M-unknown two-plane board it sets up 2.5x faster than smoothed aggregation with the
            # same iteration count (benchmarked in Task 12). The second coarsening pass (every pair
            # of strongly connected fine points shares a coarse point) is what Ruge-Stuben
            # interpolation assumes: without it a perforated plane with vias needed 62-73 CG
            # iterations instead of 10-14 (realistic perf case, final review). Direct interpolation,
            # one forward Gauss-Seidel sweep before and one backward sweep after each coarse
            # correction (the adjoint pair keeps the V-cycle symmetric, as CG needs) and a 500-node
            # coarsest level cut that case's 1.4M-unknown solve from 5.6 s to 4.3 s.
            ml = pyamg.ruge_stuben_solver(
                A, CF=("RS", {"second_pass": True}), interpolation="direct", max_coarse=500,
                presmoother=("gauss_seidel", {"sweep": "forward"}),
                postsmoother=("gauss_seidel", {"sweep": "backward"}))
        finally:
            np.random.set_state(state)
    return ml


def spd_solver(A: sp.csr_matrix, rtol: float = ITERATIVE_RTOL, amg=None):
    """A function b -> x with A x = b, its set-up (LU, or the multigrid hierarchy, unless `amg` is it) made once for many
    b. It takes a start for the iterative solver too. Residual tolerance as _solve_spd unless given."""
    if A.shape[0] <= DIRECT_SOLVE_MAX:
        lu = splu(A.tocsc())
        return lambda b, x0=None: lu.solve(b)
    from scipy.sparse.linalg import cg

    M = (_amg(A) if amg is None else amg).aspreconditioner()

    def solve(b: np.ndarray, x0: np.ndarray | None = None) -> np.ndarray:
        if not b.any():
            return np.zeros_like(b)
        x, info = cg(A, b, x0=x0, rtol=rtol, maxiter=2000, M=M)
        if info != 0:
            raise RuntimeError(f"DC solve did not converge (cg info={info})")
        return x
    return solve


def _solve_spd(A: sp.csr_matrix, b: np.ndarray, x0: np.ndarray | None = None) -> tuple[np.ndarray, int, object]:
    """(x, CG iterations, the multigrid hierarchy); 0 and None for a direct solve."""
    if A.shape[0] <= DIRECT_SOLVE_MAX:
        return spsolve(A.tocsc(), b), 0, None
    from scipy.sparse.linalg import cg

    ml = _amg(A)
    count = [0]

    def _count(_):
        count[0] += 1

    x, info = cg(A, b, x0=x0, rtol=ITERATIVE_RTOL, maxiter=2000, M=ml.aspreconditioner(), callback=_count)
    if info != 0:
        raise RuntimeError(f"DC solve did not converge (cg info={info})")
    return x, count[0], ml
