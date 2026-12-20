"""Mesh presets of the full-wave check (spec §6.7, decided by Daniel 2026-12-20): Fast, Standard and Fine.

openEMS runs on the CPU only, so a check's wall time is set by its cells, its time step and the simulated time. The
time step is set by the smallest cells: on a board with 17 um inner copper, 75 um cores and vias, Fine's 17-25 um z
cells and 20 um xy cells (the via lines) give about 0.045 ps (demo board); the simulated time a check needs (its ports
50 dB down: the 2D model predicts 18.7 ns on the demo board, runner.predict_ringdown) is then about 460,000 steps.
The coarser presets lengthen the step and cut the cells (the demo board's quick check, U1 excited, f_top 1 GHz;
Task 20a):

- fine: the §6.3 rule as built (mesh.py): min_space 20 um, 3 cells across each dielectric, copper as solid layers,
  every concave corner and narrow feature refined (within mesh.BUDGET, else the corners near a port). Its models,
  meshes and run-cache keys are those of Tasks 17-19: the recorded validation runs stay valid. Demo: 4.05 M cells,
  dt 0.045 ps.
- standard: lines merged at 75 um, 2 cells across each dielectric, the copper as zero-thickness sheets (an inner
  layer's thickness taken out of the stack, so every dielectric keeps its thickness and every cavity is exact; an
  outer layer over no cavity keeps its height, so the pads' loops do; geometry._sheets), some lines kept exactly
  (mesh._pinned: the port boxes' faces, which a 0.18 mm pad gap would otherwise lose, and a rail strap's edges
  around a post through it, which merged into the post's and shorted the port), refinement as fine. Demo: 1.40 M
  cells, dt 0.107 ps.
- fast: lines merged at 100 um (the demo's 0201 pad gaps of 0.18 mm keep two distinct faces), 1 cell across each
  dielectric, sheets, lines kept as on standard, refinement as fine. Refining only the corners and narrow features
  near the ports (corners "ports", within mesh.PORT_NEAR_M of a port's box: spec §6.7's first sketch of Fast) saved
  1.0 % of the demo's cells and read case 7's L resonance at 2.07 GHz 3.34 % high, past §6.6's 3 % (refined:
  +1.78 %), so Fast refines every corner within the budget too; the rule stays an option. Demo: 0.72 M cells, dt
  0.128 ps (openEMS's own).

Every preset is validated on its own (validation cases 6 and 7, the same thresholds; fullwave_validated(preset)): a
preset that fails is labelled UNVALIDATED wherever it is used. This module has no dependencies (geometry.py and
mesh.py read it)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Preset:
    name: str
    min_space: float  # m: x and y lines closer than this are merged (build_fw_model checks the straps at it)
    cells_per_dielectric: int  # at least this many cells across every dielectric (mesh z)
    sheets: bool  # copper layers as zero-thickness sheets (geometry._sheets)
    corners: str  # "budget": every corner and narrow feature (within mesh.BUDGET); "ports": those near a port
    pin_ports: bool  # every port box face, and a rail strap's edges around a post through it, a line exactly


PRESETS: dict[str, Preset] = {
    "fast": Preset("fast", 100e-6, 1, True, "budget", True),
    "standard": Preset("standard", 75e-6, 2, True, "budget", True),
    "fine": Preset("fine", 20e-6, 3, False, "budget", False),
}
PRESET_NAMES = ("fast", "standard", "fine")  # coarse to fine
DEFAULT_PRESET = "fine"  # a model built without a preset (Tasks 17-19)


def get_preset(name: str) -> Preset:
    """The preset of that name; FullwaveError for any other."""
    try:
        return PRESETS[name]
    except (KeyError, TypeError):
        from . import FullwaveError

        raise FullwaveError(f"unknown mesh preset {name!r}: one of {', '.join(PRESET_NAMES)}") from None
