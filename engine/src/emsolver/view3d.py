"""The focused 3D scene of one rail (spec 5.1): the rail's and its reference net's copper, via barrels and decaps in a
board region, with the solved currents of a kept DC job, as one compact payload for the app's 3D tab (view3d.scene).

Nothing here is invented for display: outlines are the nets' copper (geometry.net_copper) clipped to the region and
simplified within a stated tolerance, current density is the solver's |J| cropped and block-averaged, via currents and
limits are the DC job's and findings.segment_limits_a's, mounting loops are decap_detect's records. Without a DC job
the geometry comes alone and every current is null.
"""

from __future__ import annotations

import json
import math
import threading
from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise

import numpy as np
from shapely.geometry import MultiPolygon, box

from .findings import scene_findings, via_current_limit
from .geometry import _as_multi, net_copper, pad_polygon
from .model import Board
from .pdn.decap_detect import _natural, detect_decaps
from .project import RailSpec
from .rpc import _b64, _json_default, _rings_mm

SCENE_CAP_BYTES = 25_000_000  # encoded result above this: refused (rpc SCENE_TOO_LARGE)
J_CELLS_MAX = 512  # a J grid is block-averaged to at most this many cells per axis
TOL_MAX_M = 0.05e-3  # simplification tolerance: never coarser than this ...
TOL_PER_DIAG = 1 / 4000  # ... and at most this fraction of the region's diagonal
DECIMALS = 6  # mm values rounded to 1 nm
MM = 1e3


def _r(x: float) -> float:
    return round(float(x), DECIMALS)


def simplify_tol(region_m: tuple[float, float, float, float]) -> float:
    """Simplification tolerance (m) for a region: min(0.05 mm, region diagonal / 4000)."""
    x0, y0, x1, y1 = region_m
    return min(TOL_MAX_M, math.hypot(x1 - x0, y1 - y0) * TOL_PER_DIAG)


def block_mean(a: np.ndarray, k: int) -> np.ndarray:
    """Mean of each k x k block of `a` over its finite cells (NaN = no copper is left out, not counted as 0); NaN where a
    block has none. Edge blocks that `a` does not fill average the cells they have."""
    ny, nx = a.shape
    a = np.pad(a, ((0, -ny % k), (0, -nx % k)), constant_values=np.nan)
    b = a.reshape(a.shape[0] // k, k, a.shape[1] // k, k)
    fin = np.isfinite(b)
    s = np.where(fin, b, 0.0).sum(axis=(1, 3))
    cnt = fin.sum(axis=(1, 3))
    out = np.full(s.shape, np.nan)
    np.divide(s, cnt, out=out, where=cnt > 0)
    return out


def encoded_size(scene: dict) -> int:
    """Set scene["bytes"] to the length of the scene's UTF-8 JSON encoding as the server sends it (allow_nan=False),
    the bytes field included, and return it."""
    scene["bytes"] = 0
    base = len(json.dumps(scene, allow_nan=False, default=_json_default).encode("utf-8")) - 1  # without the "0"
    n = base + 1
    for digits in range(1, 20):
        if len(str(base + digits)) == digits:
            n = base + digits
            break
    scene["bytes"] = n
    return n


_COPPER_KEY = "_emsolver_view3d_copper"
_copper_lock = threading.Lock()
_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="view3d")  # the two nets' copper unions run in parallel


def _net_copper(board: Board, net: str) -> dict:
    """geometry.net_copper of `net`, cached on the board (frozen, never changed once built: the cache stays valid and
    goes with the board, as geometry's shape index): a new region of the same rail costs only the clipping."""
    cache = board.__dict__.get(_COPPER_KEY)
    if cache is None:
        with _copper_lock:
            cache = board.__dict__.setdefault(_COPPER_KEY, {})
    got = cache.get(net)
    if got is None:
        got = net_copper(board, net) if net in board.nets else {}
        with _copper_lock:
            got = cache.setdefault(net, got)
    return got


def _bounds(geoms) -> tuple[float, float, float, float] | None:
    bs = [g.bounds for g in geoms if not g.is_empty]
    if not bs:
        return None
    return min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)


def _clip(g, area, tol: float) -> MultiPolygon:
    """`g` cut to the region box, then simplified (topology kept); polygons only."""
    if not g.intersects(area):
        return MultiPolygon()
    c = _as_multi(g.intersection(area))
    return c if c.is_empty else _as_multi(c.simplify(tol, preserve_topology=True))


def _whole_blocks(lo: int, hi: int, n: int, k: int) -> tuple[int, int]:
    """Cell range [lo, hi) of an axis of n cells widened to a whole number of k-cell blocks where the grid has the
    cells: first past hi, then before lo. Short only when the grid itself is narrower than the blocks."""
    d = -(hi - lo) % k
    up = min(d, n - hi)
    down = min(d - up, lo)
    return lo - down, hi + up


def _j_block(sol, layer: str, region_m) -> dict | None:
    """|J| of `layer` in the solution, cropped to the cells that overlap the region, cells without copper NaN, block-
    averaged to at most J_CELLS_MAX cells per axis; A/mm, base64 float32 (ny, nx). A partial edge block takes the
    neighbouring cells of the solve grid, so the coarse grid ends on cropped data; it runs past the solve grid's edge
    only where that grid is not a whole number of blocks across (no copper there: the grid covers the net's copper).
    None without a solve of the layer."""
    if sol is None:
        return None
    li = next((i for i, g in enumerate(sol.grids) if g.layer == layer), None)
    if li is None:
        return None
    g = sol.grids[li]
    x0, y0, x1, y1 = region_m
    i0 = max(0, math.floor((x0 - g.x0) / g.h + 1e-9))
    i1 = min(g.nx, math.ceil((x1 - g.x0) / g.h - 1e-9))
    j0 = max(0, math.floor((y0 - g.y0) / g.h + 1e-9))
    j1 = min(g.ny, math.ceil((y1 - g.y0) / g.h - 1e-9))
    if i0 >= i1 or j0 >= j1:
        return None
    k = max(1, math.ceil(max(i1 - i0, j1 - j0) / J_CELLS_MAX))
    i0, i1 = _whole_blocks(i0, i1, g.nx, k)  # same block count: still at most J_CELLS_MAX
    j0, j1 = _whole_blocks(j0, j1, g.ny, k)
    a = np.where(sol.node_index[li][j0:j1, i0:i1] >= 0, sol.j[li][j0:j1, i0:i1], np.nan)
    out = block_mean(a, k)
    return {"grid": {"x0_mm": (g.x0 + i0 * g.h) * MM, "y0_mm": (g.y0 + j0 * g.h) * MM, "h_mm": g.h * k * MM,
                     "nx": int(out.shape[1]), "ny": int(out.shape[0])},
            "a_per_mm": _b64(out * 1e-3)}


def _barrels(board: Board, nets: tuple[str, str]):
    """(name, net, centre, drill, layers in stackup order) of every via (board order) and plated hole (pad order) of
    the nets, named as dc.result names them."""
    st = board.stackup
    out = []
    for k, v in enumerate(board.vias):
        if v.net in nets:
            lo, hi = sorted((st.index(v.layers[0]), st.index(v.layers[1])))
            out.append((f"via {k}", v.net, v.center, v.drill, [c.name for c in st.copper[lo:hi + 1]]))
    for p in board.pads:
        if p.net in nets and p.drill > 0 and len(p.layers) >= 2:
            out.append((f"pad {p.ref}.{p.number}", p.net, p.center, p.drill, [c.name for c in st.copper
                                                                              if c.name in p.layers]))
    return out


def _vias(board: Board, spec: RailSpec, copper: dict, sols: dict, region_m):
    """The scene's vias in the region, and the rail's and the return's solved segments among them (for findings).
    With a solve of the via's net its segments are the solver's (current in A, the return's in the physical return
    direction, connected as the solve has it); otherwise one segment per pair of consecutive layers of its span where
    the net has copper, current and connected null. limit_a is the barrel's IPC-2221 limit (findings.segment_limits_a)."""
    st = board.stackup
    x0, y0, x1, y1 = region_m
    by_name: dict[str, dict[str, list]] = {}
    for net, sol in sols.items():
        by_name[net] = {}
        for s in (sol.vias if sol is not None else []):
            by_name[net].setdefault(s.name, []).append(s)
    out, solved = [], {spec.net: [], spec.ref_net: []}
    for name, net, (x, y), drill, span in _barrels(board, (spec.net, spec.ref_net)):
        if not (x0 <= x <= x1 and y0 <= y <= y1):
            continue
        lim = via_current_limit(drill)
        segs = by_name[net].get(name)
        if segs:
            solved[net] += segs
            parts = [(s.from_layer, s.to_layer, float(s.current), bool(s.connected)) for s in segs]
        else:
            layers = [layer for layer in span if layer in copper[net]]
            parts = [(a, b, None, None) for a, b in pairwise(layers)]
        out.append({"name": name, "net": net, "at_mm": [_r(x * MM), _r(y * MM)], "drill_mm": _r(drill * MM),
                    "segments": [{"from": a, "to": b, "z0_mm": _r(st.z_mid(a) * MM), "z1_mm": _r(st.z_mid(b) * MM),
                                  "current_a": cur, "connected": conn, "limit_a": lim}
                                 for a, b, cur, conn in parts]})
    return out, solved[spec.net], solved[spec.ref_net]


def group_best_h(mounts: list[dict]) -> dict[str, float | None]:
    """The lowest mount_h of each group among its parts with no error (the whole rail's records), None for a group
    with none: what the app grades each decap loop against (ruling R10)."""
    best: dict[str, float | None] = {}
    for m in mounts:
        cur = best.setdefault(m["group"], None)
        if m["error"] is None and m["mount_h"] is not None and (cur is None or m["mount_h"] < cur):
            best[m["group"]] = m["mount_h"]
    return best


def _decaps(board: Board, spec: RailSpec, mounts: list[dict] | None, area) -> list[dict]:
    """The rail's decaps (detect_decaps) with a pad in the region, in natural ref order: pad outlines (mm) and the
    part's mounting record (decap_detect.mount_dicts; null without records) with `group_best_h` (group_best_h over
    every record of the rail, not only the region's)."""
    nets = (spec.net, spec.ref_net)
    by_ref = {m["ref"]: m for m in mounts or []}
    best = group_best_h(mounts or [])
    refs = sorted({r for d in detect_decaps(board, spec.net, spec.ref_net) for r in d.refs}, key=_natural)
    out = []
    for ref in refs:
        pads = sorted((p for p in board.pads if p.ref == ref and p.net in nets), key=lambda p: _natural(p.number))
        polys = [pad_polygon(p) for p in pads]
        if not any(g.intersects(area) for g in polys):
            continue
        out.append({"ref": ref, "pads": [{"number": p.number, "net": p.net, "layers": list(p.layers),
                                          "rings": [[[_r(x * MM), _r(y * MM)] for x, y in part.exterior.coords[:-1]]
                                                    for part in getattr(g, "geoms", [g]) if not part.is_empty]}
                                         for p, g in zip(pads, polys)],
                    "mount": ({**by_ref[ref], "group_best_h": best[by_ref[ref]["group"]]}
                              if ref in by_ref else None)})
    return out


def build_scene(board: Board, spec: RailSpec, dc, ret, mounts: list[dict] | None,
                region_m: tuple[float, float, float, float] | None) -> dict:
    """The view3d.scene payload (docs/rpc.md) of `spec`'s rail and reference net in `region_m` (x0, y0, x1, y1 in m;
    None: the bounding box of the rail's copper). dc / ret: the DcResult and ReturnResult of a kept DC job, or None
    (currents null). mounts: the rail's mount records (decap_detect.mount_dicts), or None. dc_status, stale_keys
    and bytes are left for the caller (encoded_size sets bytes)."""
    st = board.stackup
    nets = (spec.net, spec.ref_net)
    scene = {
        "stackup": {"copper": [{"name": c.name, "z_top_mm": _r(st.z_top(c.name) * MM), "thickness_mm": _r(c.thickness * MM)}
                               for c in st.copper],
                    "dielectrics": [{"thickness_mm": _r(d.thickness * MM), "material": d.material or None,
                                     "eps_r": d.eps_r} for d in st.dielectrics]},
        "region_mm": None, "layers": [], "vias": [], "decaps": [], "findings": [], "empty_reason": None,
        "dc_status": None, "stale_keys": {"dc_job_id": None}, "bytes": 0}
    copper = dict(zip(nets, _POOL.map(lambda n: _net_copper(board, n), nets)))
    if region_m is None:
        region_m = _bounds(copper[spec.net].values())
        if region_m is None:
            scene["empty_reason"] = f"{spec.net} has no copper on the board"
            return scene
    scene["region_mm"] = [_r(v * MM) for v in region_m]
    area, tol = box(*region_m), simplify_tol(region_m)
    clipped = {n: {layer: c for layer, c in ((layer, _clip(g, area, tol)) for layer, g in copper[n].items())
                   if not c.is_empty} for n in nets}
    if not clipped[spec.net]:
        x0, y0, x1, y1 = scene["region_mm"]
        scene["empty_reason"] = (f"no {spec.net} copper in the region ({x0:g}, {y0:g}) to ({x1:g}, {y1:g}) mm: pick a "
                                 f"region over the rail's copper")
        return scene
    sols = {spec.net: dc.solution if dc is not None else None,
            spec.ref_net: ret.dc.solution if ret is not None and ret.net == spec.ref_net else None}
    for c in st.copper:
        entry = {}
        for n in nets:
            g = clipped[n].get(c.name)
            if g is not None:
                entry[n] = {"rings": _rings_mm({n: g}, DECIMALS)[n], "j": _j_block(sols[n], c.name, region_m)}
        if entry:
            scene["layers"].append({"name": c.name, "nets": entry})
    scene["vias"], rail_segs, ret_segs = _vias(board, spec, copper, sols, region_m)
    scene["decaps"] = _decaps(board, spec, mounts, area)
    scene["findings"] = [f.to_dict() for f in scene_findings(board, spec, rail_segs, ret_segs)]
    return scene
