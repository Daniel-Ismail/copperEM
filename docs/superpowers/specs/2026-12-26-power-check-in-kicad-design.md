# Power check inside KiCad: design

**Why.** Daniel does not want to set anything up in a separate CopperEM window: the power check should run on the layout he has
open in KiCad, and the result should be on that layout.

**Goals.** One toolbar button in KiCad. A small window with the rails already filled in. Run solves the board as it is in KiCad
now and draws the voltage-drop map on it. Clear leaves the board and the view as they were.

**Not goals.** A docked panel in KiCad (its plugin API has none). Drawing the impedance curve on the board (it is a plot over
frequency). Solving without CopperEM installed. A signed-off result from unsaved edits.

**Must never happen.** A guessed load current. A map that outlives the copper it was solved for without saying so. A map in the
fabrication files. An edit of anything CopperEM did not draw.

## Approaches

1. **The small window is a second layout of the CopperEM app; the map is a KiCad reference image.** Reuses the engine, the
   link, the rail setup and every sign-off rule. *Chosen.*
2. A separate Python plugin with its own dialog. Smaller to install, but a second copy of the rail setup and the verdict rules,
   which can then disagree with the app's.
3. An in-process (SWIG) plugin with a docked panel. SWIG is deprecated and planned for removal in KiCad 11.

## Checked on KiCad 10.0.9 (demo board, seen from the front)

- A `ReferenceImage` is placed by its centre; its scale is `mm per pixel / (25.4 / 300)` for a PNG without a resolution.
- On screen the map is within one pixel (about 0.1 mm) of the zone it belongs to.
- One Ctrl+Z removes it and the board text is then identical. Gerbers with and without it are identical.
- With all layers visible the copper shows through and changes the colours, so the map is shown with the copper layers hidden.

## Parts

- **Link, `link.map.show`**: takes a map (one layer's voltage drop, or the plane impedance at one frequency), its place and top
  of scale, and the positions of the findings or the port. The link makes the PNG itself, with a ring at each finding, and marks it as CopperEM's inside the PNG. It replaces
  an earlier CopperEM map in the same undo step. It needs User.Comments enabled and never enables it.
- **View**: on show, the link remembers the visible layers and the active layer, then shows User.Comments, Edge.Cuts, the front
  silkscreen and courtyard. On clear it restores them, unless the user changed the layers meanwhile.
- **Link, `link.map.clear`**: removes only images with CopperEM's mark.
- **Board text**: the snapshot and the board hash leave CopperEM's own maps out, so drawing a map does not make its result
  `STALE`, while any other edit still does.
- **Small window**: KiCad's button opens CopperEM in it. Rails with their settings, Run, the verdict and its reasons, the layer
  whose map is shown, the findings (a click selects the parts in KiCad), Clear, and Full window.
- **Stale**: when the board changes, the window says so and the map is removed from the board.

Calls made without asking Daniel: the window layout, which layers stay visible, and that rail settings are saved in
`<board>.project.toml` beside the board on the first Run.
