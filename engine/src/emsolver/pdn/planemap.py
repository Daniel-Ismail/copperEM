"""Where the PDN current goes and what the plane does at one frequency (the PDN tab's cursor panel).

current_shares: the port current enters the lumped node (through the cavity spreading term, in
series) and splits between the VRM, each decap group and the plane capacitance in proportion to
their admittances. plane_map: |V| over the plane per 1 A into the port, from the same model as
run_pdn (lumped node plus cavity modes) on the rectangular approximation of the plane.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from shapely import contains_xy
from shapely.geometry import Polygon

from ..dc.grid import grid_shape
from ..dc.network import DcSetupError
from ..model import Board
from ..project import RailSpec
from .cavity import CavityPlane, plane_capacitance, transfer_map
from .elements import Decap, Vrm, z_decap, z_vrm
from .run import _y_lumped, find_plane, find_plane_zone

MM = 1e3


@dataclass
class PlaneMap:
    x0_mm: float  # min corner of the grid (= the plane's), board coordinates
    y0_mm: float
    h_mm: float  # square cell side: max(a, b) / n
    nx: int
    ny: int
    z_ohm: np.ndarray  # float32 (ny, nx): |V| per 1 A into the port at cell centres; NaN outside the plane copper
    port_mm: tuple[float, float]
    z_port_ohm: float  # |V| at the port itself: |Z(f)| of run_pdn


def element_impedances(f: np.ndarray, decaps: list[Decap], vrm: Vrm, plane: CavityPlane | None) -> dict[str, np.ndarray]:
    """Complex impedance of each element alone: "VRM", each decap group by name (its n parts in
    parallel), "Plane C" (only with a plane)."""
    f = np.asarray(f, dtype=np.float64)
    z = {"VRM": z_vrm(vrm, f)}
    z.update({d.name: z_decap(d, f) for d in decaps})
    if plane is not None:
        z["Plane C"] = 1.0 / (2j * np.pi * f * plane_capacitance(plane))
    return z


def current_shares(f: np.ndarray, decaps: list[Decap], vrm: Vrm, plane: CavityPlane | None) -> dict[str, np.ndarray]:
    """Complex share of the port current taken by each element (keys as element_impedances); they sum to 1."""
    y = {k: 1.0 / z for k, z in element_impedances(f, decaps, vrm, plane).items()}
    total = sum(y.values())
    return {k: v / total for k, v in y.items()}


def _plane_copper(board: Board, net: str) -> list[Polygon]:
    """The net's zone fills on its plane layer, one polygon per fill ring (fractured: no holes)."""
    layer = find_plane_zone(board, net).layer
    polys = [Polygon(r) for z in board.zones if z.net == net and z.layer == layer for r in z.filled]
    return [q if q.is_valid else q.buffer(0) for q in polys]


def plane_map(board: Board, spec: RailSpec, decaps: list[Decap], vrm: Vrm, f: float, n: int = 96) -> PlaneMap:
    """|V(r)| per 1 A into the port: 1 / Y_lumped(f) + transfer_map(port -> r, obs_w = cell size)
    on an n-cell grid across the plane's longer side. Raises DcSetupError if the rail has no plane pair."""
    plane, _ = find_plane(board, spec.net, spec.ref_net, spec.port_ref)
    if plane is None:
        raise DcSetupError(f"no plane pair for {spec.net}/{spec.ref_net}")
    h = max(plane.a, plane.b) / n
    nx, ny = grid_shape((0.0, 0.0, plane.a, plane.b), h)
    xs, ys = (np.arange(nx) + 0.5) * h, (np.arange(ny) + 0.5) * h
    z_lumped = complex(1.0 / _y_lumped(np.array([f], dtype=np.float64), decaps, vrm, plane)[0])
    v = z_lumped + transfer_map(plane, f, xs, ys, obs_w=h)
    v_port = z_lumped + transfer_map(plane, f, np.array([plane.port[0]]), np.array([plane.port[1]]),
                                     obs_w=plane.port_w)[0, 0]
    ox, oy = plane.origin
    bx, by = np.meshgrid(xs + ox, ys + oy)
    inside = np.zeros((ny, nx), dtype=bool)
    for poly in _plane_copper(board, spec.net):
        inside |= contains_xy(poly, bx, by)
    z = np.where(inside, np.abs(v), np.nan).astype(np.float32)
    return PlaneMap(ox * MM, oy * MM, h * MM, nx, ny, z, ((ox + plane.port[0]) * MM, (oy + plane.port[1]) * MM),
                    float(abs(v_port)))
