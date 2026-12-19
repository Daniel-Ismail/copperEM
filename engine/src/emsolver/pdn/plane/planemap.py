"""Plane voltage maps from the plane model (spec §5.5): one per cavity, the field view of the Z(f) curve's cursor.

What is mapped: per 1 A into the sign-off port (spec.port_ref) at f with the elements attached (the plane model's decap
groups, run._element_decaps, and the VRM), each cavity's voltage V(rail plate) - V(reference plate) over its real
outline, |V| in ohm.
1. The rail's cache entry (run.plane_entry: run_pdn_plane's, else built as it builds it) and the mesh the last run
   signed off on (run.signoff_mesh: the first pair's finer mesh before any run). Where run_pdn_plane gives the legacy
   model (no cavity, or the sign-off port not in Z_board) the map is the legacy one (pdn.planemap.plane_map),
   as the curve is.
2. The port currents: the via-level Z at f from the mesh's field model (its modal model, or direct solves where the run
   swept with them), lifted to Z_board (network.z_board); 1 A into the load, I_E = -(Z_EE + Z_el)^-1 Z_EL at the
   ports with an element, the other loads open (network.port_currents). The load's voltage is then Z_in, the curve's
   value at f (z_port_ohm).
3. Each port's current split over its branches as Z_board's network splits it, summed per via column
   (network.column_currents), and one direct solve of the planes at f with those column currents
   (direct.v_cells_direct): every cell's cavity voltage.
4. Raster per cavity, as the legacy map's: n cells of side h_map = max(a, b) / n across the cavity's bounding box
   (a x b, from its lower-left corner), grid_shape cells; a raster cell's centre takes the voltage of the mesh cell
   it lies in (nearest cell, no interpolation: a mesh cell is h, typically 0.25-1 mm), within the cavity's part it lies
   in (where one lattice cell holds copper of two parts, the one with more copper in it); a centre on copper whose
   mesh cell has no unknown (an edge sliver) takes the nearest unknown of the cavity. NaN outside the cavity's copper
   (Cavity.poly: the overlap of the two plates, other nets' holes included).
ports_mm: the kept ports with a via column in that cavity (their current enters the planes there), (name, x_mm,
y_mm) at Port.xy.

Units: SI inside; the maps' coordinates in mm (PlaneMap), |V| in ohm (V per A).
"""

from __future__ import annotations

import math

import numpy as np
import shapely
from scipy.spatial import cKDTree

from ...dc.grid import grid_shape
from ...model import Board
from ...project import RailSpec
from ..elements import Decap, Vrm
from ..planemap import PlaneMap, plane_map
from . import run
from .direct import v_cells_direct
from .mesh import PlaneSystem
from .network import column_currents, port_columns, port_currents, z_board, z_elements
from .threads import capped

MM = 1e3


def plane_maps(board: Board, spec: RailSpec, decaps: list[Decap], vrm: Vrm, f_hz: float, n: int = 96
               ) -> list[PlaneMap]:
    """One PlaneMap per cavity (cavity order) at f_hz (Hz, > 0), n raster cells across each cavity's longer side:
    |V| per 1 A into the sign-off port with the elements attached, NaN outside the cavity's copper (module docstring).
    The legacy map (one) where the plane model gives the legacy curve."""
    if not (math.isfinite(f_hz) and f_hz > 0):
        raise ValueError(f"plane map: frequency must be > 0 Hz, got {f_hz!r}")
    if n < 1:
        raise ValueError(f"plane map: n must be at least 1, got {n!r}")
    plane = run.plane_entry(board, spec, decaps)
    fld = run.signoff_mesh(plane, spec.port_ref)
    if fld is None:
        return [plane_map(board, spec, decaps, vrm, f_hz, n)]
    with capped(), plane.lock:  # the run's guard may change the mesh's field model: one at a time
        fld = run.signoff_mesh(plane, spec.port_ref)
        kept, _ = run._kept(fld, plane)
        ports = [plane.ports[i] for i in kept]
        load = next(k for k, p in enumerate(ports) if p.ref == spec.port_ref)
        cols = port_columns(fld.sys)
        f = np.array([float(f_hz)])
        zv = fld.z_vias(f, 1.0)
        zb, _, _ = z_board(zv, f, plane.ports, plane.branches, cols)
        z_el = z_elements(f, ports, run._element_decaps(board, spec, decaps), vrm)
        i_port = port_currents(zb, z_el, load)[0]
        i_cols, v_port = column_currents(zv[0], float(f_hz), plane.ports, plane.branches, cols, i_port)
        v_cells, _ = v_cells_direct(fld.sys, float(f_hz), i_cols, dl=fld.dl)
        sys = fld.sys
    port_mm = (ports[load].xy[0] * MM, ports[load].xy[1] * MM)
    z_port = float(abs(v_port[load]))
    maps = []
    for c in sys.cavities:
        on = [p for p in ports if any(nd.cavity == c.index and (nd.key, nd.cavity) in cols for nd in p.nodes)]
        x0, y0, z, h, nx, ny = _raster(sys, c.index, np.abs(v_cells), n)
        maps.append(PlaneMap(x0 * MM, y0 * MM, h * MM, nx, ny, z, port_mm, z_port, f"{c.upper}/{c.lower}",
                             [(p.name, p.xy[0] * MM, p.xy[1] * MM) for p in on]))
    return maps


def _raster(sys: PlaneSystem, k: int, values: np.ndarray, n: int
            ) -> tuple[float, float, np.ndarray, float, int, int]:
    """(x0, y0, z, h, nx, ny): cavity k's map of the per-unknown `values` (module docstring, step 4); z float32
    (ny, nx)."""
    cav = sys.cavities[k]
    minx, miny, maxx, maxy = cav.poly.bounds
    h = max(maxx - minx, maxy - miny) / n
    nx, ny = grid_shape((0.0, 0.0, maxx - minx, maxy - miny), h)
    x, y = np.meshgrid(minx + (np.arange(nx) + 0.5) * h, miny + (np.arange(ny) + 0.5) * h)
    inside = shapely.contains_xy(cav.poly, x, y)
    z = np.full((ny, nx), np.nan, dtype=np.float32)
    unk = _sample(sys, k, x[inside], y[inside])
    got = unk >= 0
    vals = np.full(len(unk), np.nan)
    vals[got] = values[unk[got]]
    z[inside] = vals
    return minx, miny, z, h, nx, ny


def _sample(sys: PlaneSystem, k: int, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """The unknown of cavity k whose mesh cell holds each point (x, y): of the part with the most copper in that cell
    where two parts share it; the nearest unknown's cell centre where the cell has none; -1 where the cavity has no
    unknown at all."""
    best = np.full(len(x), -1, dtype=np.int64)
    cover = np.full(len(x), -1.0)
    centres, ids = [], []
    for p in np.flatnonzero(sys.part_cavity == k):
        g, idx = sys.grids[p], sys.node_index[p]
        i = np.floor((x - g.x0) / g.h).astype(np.int64)
        j = np.floor((y - g.y0) / g.h).astype(np.int64)
        ok = (i >= 0) & (i < g.nx) & (j >= 0) & (j < g.ny)
        u = np.full(len(x), -1, dtype=np.int64)
        u[ok] = idx[j[ok], i[ok]]
        cov = np.full(len(x), -1.0)
        has = u >= 0
        cov[has] = g.coverage[j[has], i[has]]
        better = cov > cover
        best[better], cover[better] = u[better], cov[better]
        jj, ii = np.nonzero(idx >= 0)
        centres.append(np.c_[g.x0 + (ii + 0.5) * g.h, g.y0 + (jj + 0.5) * g.h])
        ids.append(idx[jj, ii])
    miss = best < 0
    if miss.any() and centres:
        tree = cKDTree(np.concatenate(centres))
        best[miss] = np.concatenate(ids)[tree.query(np.c_[x[miss], y[miss]])[1]]
    return best
