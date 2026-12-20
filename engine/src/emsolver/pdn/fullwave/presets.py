"""Mesh presets of the full-wave check (spec §6.7, decided by Daniel 2026-12-20): Fast, Standard and Fine.

openEMS runs on the CPU only, so a check's wall time is set by its cells, its time step and the simulated time. The
time step is set by the smallest cells: on a board with 17 um inner copper, 75 um cores and vias, Fine's 17-25 um z
cells and 20 um xy cells (the via lines) give about 0.045 ps (demo board); the simulated time a check needs (its ports
50 dB down: the 2D model with the ports' strap loop predicts 23.7 ns on the demo board, runner.predict_ringdown; the
Fast run rang down at 24.0 ns, 29 min from the start on 4 cores) is then about 526,000 steps.
The coarser presets lengthen the step and cut the cells (the demo board's quick check, U1 excited, f_top 1 GHz;
Task 20a):

- fine: the §6.3 rule as built (mesh.py): min_space 20 um, 3 cells across each dielectric, copper as solid layers,
  every concave corner and narrow feature refined (within mesh.BUDGET, else the corners near a port). Its models,
  meshes and run-cache keys are those of Tasks 17-19: the recorded validation runs stay valid (lines are added at
  escape edges, which cases 6 and 7 have none of). Demo: 3.94 M cells, dt 0.045 ps.
- standard: lines merged at 75 um, 2 cells across each dielectric, the copper as zero-thickness sheets (an inner
  layer's thickness taken out of the stack, so every dielectric keeps its thickness; a layer inside a plane pair
  is filled with the pair's dielectric instead, its metal on the face that bounds a cavity (solid when both do), so
  every cavity keeps the 2D model's d metal to metal; an outer layer over no cavity keeps its height, so the pads'
  loops do; geometry._sheets), some lines kept exactly (mesh._pinned: the port boxes' faces, which a 0.18 mm pad gap
  would otherwise lose, and a rail strap's edges around a post through it, which merged into the post's and shorted
  the port), then lines at the escapes' edges (every preset) and at the via prisms' and antipads' faces, thinned to
  min_space (merged, an irregular via field touched the other net's plane), refinement as fine. Demo: 1.46 M
  cells, dt 0.105 ps.
- fast: lines merged at 100 um (the demo's 0201 pad gaps of 0.18 mm keep two distinct faces), 1 cell across each
  dielectric, sheets, lines kept as on standard, refinement as fine. Refining only the corners and narrow features
  near the ports (spec §6.7's first sketch of Fast) saved 1.0 % of the demo's cells and read case 7's L resonance at
  2.07 GHz 3.34 % high, past §6.6's 3 % (refined: +1.78 %), so every preset refines every corner within the budget
  (ruling R20.1; that rule was removed). Demo: 0.71 M cells, dt 0.122 ps (openEMS's own; 0.128 ps before U1's
  GND escapes had lines across: two 100 um cells in a row beside its post, Task 20a fix round 2).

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
    pin_ports: bool  # port box faces, rail straps' edges around posts, via and antipad faces kept (mesh._pinned)


PRESETS: dict[str, Preset] = {
    "fast": Preset("fast", 100e-6, 1, True, True),
    "standard": Preset("standard", 75e-6, 2, True, True),
    "fine": Preset("fine", 20e-6, 3, False, False),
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
