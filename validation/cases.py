"""Synthetic boards with closed-form answers, shared by the validation suite and unit tests.

All dimensions in metres. Boards are built directly as emsolver.model objects, so these
cases test the solvers, not the KiCad importer.
"""

from __future__ import annotations

from emsolver.model import Board, CopperLayer, Dielectric, Stackup


def two_layer_stackup(t_top: float = 35e-6, t_bot: float = 35e-6, gap: float = 1.5e-3, eps_r: float = 4.5) -> Stackup:
    return Stackup([CopperLayer("F.Cu", 0, t_top), CopperLayer("B.Cu", 1, t_bot)], [Dielectric(gap, eps_r, 0.02)])


def board_with(*, pads=(), tracks=(), arcs=(), vias=(), zones=(), footprints=(), stackup: Stackup | None = None,
               nets=None) -> Board:
    """Assemble a Board from parts; nets default to every net used by the parts."""
    st = stackup or two_layer_stackup()
    if nets is None:
        seen: dict[str, None] = {}
        for item in (*pads, *tracks, *arcs, *vias, *zones):
            if item.net:
                seen[item.net] = None
        nets = list(seen)
    return Board("<synthetic>", "0" * 64, [], st, list(nets), list(pads), list(tracks), list(arcs), list(vias),
                 list(zones), list(footprints), [])
