# CopperEM and KiCad

CopperEM links to a running KiCad PCB Editor. You press **Open in CopperEM** in KiCad and the board opens in CopperEM;
from then on a selection in one shows in the other, you can solve the board as it is in KiCad right now (unsaved edits
included), and CopperEM can refill KiCad's zones or mark its findings on the board when you ask it to.

Everything here is optional. CopperEM solves saved `.kicad_pcb` files with KiCad closed, and nothing that goes wrong
with KiCad or the link stops it from doing so: the link runs in its own process, and its problems show in the status
bar and the Solver log only.

**Supported:** KiCad 10.0 or later (tested with 10.0.9), on Windows and Linux. macOS is not supported yet.

## Install

1. In CopperEM: **Tools > Install KiCad plugin…**. The dialog lists the KiCad plugin folders it found (one per installed
   KiCad 10 or later; on Linux `$XDG_DATA_HOME/kicad/10.0/plugins`, by default `~/.local/share/kicad/10.0/plugins`; on Windows
   `Documents\KiCad\10.0\plugins`, where Documents is your known Documents folder, which may be redirected; or under
   `KICAD_DOCUMENTS_HOME` when you set it). Press **Install**. It writes one folder, `dev.copperem.kicad`, into each.
   Installing again replaces it.
2. **Restart KiCad.** KiCad looks for plugins when it starts.
3. In KiCad: **Preferences > Plugins > Enable KiCad API** must be on. The link talks to KiCad through this API.
4. Open a board in the PCB Editor. The toolbar now has an **Open in CopperEM** button (a copper "C").

**Tools > Remove KiCad plugin** deletes the `dev.copperem.kicad` folders and nothing else.

The add-on folder holds `plugin.json`, the button's icons, a small launcher program (`copperem-kicad`,
`copperem-kicad.exe` on Windows) and `launch.json`, which says which CopperEM to start. If you move, reinstall or
update CopperEM, install the plugin again (not after an update from the Microsoft Store: Windows keeps the Store version's
start command at one path). A plugin installed by a CopperEM older than this version hands off through
the roaming app data folder on Windows, which CopperEM no longer reads: install the plugin again after updating.

## Check the power on the layout

You do not need the CopperEM workbench for this. Press the **Open in CopperEM** button in KiCad's PCB Editor: a small window opens and stays above
KiCad.

1. **Set up rails** (the first time): CopperEM lists the supplies it found, with voltage, source and loads where the board tells. Enter
   the load currents; the board file does not hold them and CopperEM never guesses them. The rails are kept in
   `<board>.project.toml` beside the board on the first run. A file of that name that is not this board's is never overwritten.
2. **Setup** holds every value the check uses. Voltage, source, loads and limits are in view. **Advanced** has the load step, f_max,
   the impedance port, the return net and the regulator's output R and L; **Capacitors** has C, ESR, ESL and the capacitance left at
   the DC voltage for each group, once a run has found them. A value that cannot be used stays on screen, marked, and blocks Run.
   Until the regulator and capacitor values are entered or confirmed, they are assumptions and the result is not signed off.
3. **Run on this layout** solves the board as it is in KiCad now, unsaved edits included, and draws the voltage-drop map on it, with
   a ring at each finding. The **Result** page shows the verdict, the findings (click one to select its parts and vias in KiCad) and the
   impedance over frequency.
4. Choose another layer, or **Plane impedance**, in the list under the verdict. The impedance map is at the frequency of the cursor
   on the curve, or at the worst frequency until you move it.
   **Current limit** shows how close the copper and vias are to the current IPC-2221 allows for a 10 K rise: dark red is at the limit
   or over it, with a ring. **GND rise** shows the voltage of the ground above the rail's source.
5. **Clear** removes the map and shows your layers again.

**All rails on one ground.** Rails that share a ground lift each other's ground voltage, and a rail solved alone does not see that: on
the Kria K26 board one load has 1.1 mV of ground rise with its own rail alone and 1.7 mV with three rails. When the result says that
more rails return through the same ground, choose **All rails on one ground** in the rail list. **Set up power tree** opens the
power tree read from your board, in a larger window: enter the efficiencies and resistances the board does not
hold, check each part and confirm it. **Run on this layout** then solves every rail together, at the worst load combination of each.
The result lists the rails, the tightest first; click one for its own page and its impedance. The current maps then cover every net of
the tree, with the whole current of the ground.

**Suggest fixes** (under the findings) works out what to change where a current limit is passed: how many vias to add and where, or how
far to widen the copper. Each change is made on a copy of the board and solved again, so the new share of the limit and the new
drop are calculated, not estimated; so is the effect of all of them together. Click one for a close-up of it on the layout, the new vias and copper
outlined in white.
CopperEM never changes your copper. New copper keeps 0.2 mm from other nets and 0.5 mm from the board edge and may only push back the
ground pour, never another supply or a switching node. Your own design rules can be stricter: refill the zones and run DRC after the
change, then run again. "No room" means that something beside it is in the way.

**Check capacitors** (under the impedance curve) lists the capacitors with the longest loop to the load. The loop is the inductance that
limits what a capacitor can do at high frequency. It has two parts: the mounting (the tracks and vias from its pads to the planes) and the
planes between it and the load. More vias, close to the pads and with the supply's next to the ground's, shorten the first; moving the
capacitor closer shortens the second. CopperEM looks for room for both, solves the impedance again for the most promising ones, and shows
the highest impedance before and after. Click one for a close-up of the place on the layout. A capacitor near the supply or near another
part is not moved: it is there for them, and moving a converter's output capacitor can make the converter unstable. On a dense board there
is often no room, and it says so. It does not know the height or the courtyard of the parts: check that the place is really free, run DRC,
then run again.

**Before and after**: from the second run on, the result shows what changed since the run before: each load's drop, the places over a
current limit and the highest impedance. **Compare later runs with this** keeps one run as the reference. When a setting changed too, it
says so. The runs are kept until you close the window or open another board.

The current limits are warnings, not failures. IPC-2221 is a rule for long tracks: a neck of a few millimetres between wide copper is
cooled by that copper and runs cooler than the rule says. A long narrow stretch over its limit is the one to widen.

The map is a reference image on **User.Comments** (which must be enabled in Board Setup > Board Editor Layers). KiCad never plots
reference images, so it cannot get into the Gerbers. The copper layers are hidden while it is shown, because they would change its
colours. When the board or the rail changes, the result reads **Out of date** and the map is removed. KiCad shows the board as
modified while a map is on it. Press Clear before you close the window; a map left behind goes the next time you press the button.

**Full window** opens the whole workbench with the same board and results.

## Check a trace on the layout

Open the **Signal** page of the small window and click a trace in KiCad. No setup is needed. CopperEM reads the board as it is now,
saved or not, and shows:

- **Impedance** of the clicked track, and the range over the whole net. A net whose name has a partner (`_P`/`_N`, `+`/`-`, `DP`/`DM`)
  is calculated as a differential pair, and the window says so.
- **Delay** of the clicked track, and from pin to pin when tracks join two parts. For a pair, also the difference between its halves.
- **Reference plane**: every stretch where the copper the return current runs in is missing. Click one for a close-up, or press **Show
  the whole trace**: blue where the plane is there, dark red where it is missing. **Clear** removes the drawing and brings the copper
  layers back. The return current of a fast signal runs straight under the trace. Where the plane is missing it has to go around, which
  adds inductance, crosstalk and radiation.

- **Crosstalk**: the traces that disturb this one, the strongest first, in % of their voltage swing. Without a rise time each value is
  the most any edge can cause, with the edge that reaches it. Enter the **Neighbour's rise time** for the near and the far end at that
  speed. Click a neighbour to see in dark red where it runs beside the trace.
- **Noise emission**: the loop area between the trace and its plane, how much of the trace is shielded between two planes, and the
  detour of the return current around each break. Enter the signal's **voltage swing**, **rise time** and **frequency** for an estimate
  of the field against the CISPR 32 Class B limit.

**The emission estimate is no EMC pass or fail.** Over the limit, this trace needs work. Less than 20 dB under it, the trace cannot be
ruled out, because a line that is not matched radiates more. Further under, its own loop is unlikely to be the problem, but cables,
connectors, chips, vias and power planes are not included, and cables often radiate most. The values you enter belong to the net and
are kept until CopperEM is closed.

Without a target the impedance is shown and not judged: CopperEM does not guess the impedance you want. Set targets in the full window
under **Set up signal integrity**, and the Signal page holds the trace against them. A live board is never signed off: save it and run
the signal integrity check on the file for that.

The first trace on a large board takes about 20 s, most of it to read the board and its copper. The next ones take a few seconds until
the board changes. Losses, connectors and the shape of bends and vias are not in the calculation.

## Open in CopperEM

Press **Open in CopperEM** in KiCad's PCB Editor (the button of the small window above; **Full window** shows the workbench):

- CopperEM starts, or the CopperEM window that is already open comes forward, and links to that KiCad. On Linux the
  open window is reused only when the desktop has a D-Bus session bus (any normal desktop session does); without one a
  second window opens.
- If CopperEM has no board open, or a different board from KiCad's, it opens KiCad's board (the saved file). When you
  have unsaved changes in CopperEM it asks Save, Discard or Cancel first; Cancel keeps your board (the status bar then
  reads `other board open`).
- If CopperEM already has KiCad's board open, it stays as it is (your rails, settings and results too).
- If KiCad's board was never saved, there is no file to open: use **Solve live board**.

The status bar shows the link:

| Status bar | Meaning |
|---|---|
| `KiCad link: off` | Not linked. Press Open in CopperEM in KiCad. |
| `KiCad link: connecting…` | The link is starting. |
| `KiCad link: KiCad <version> · <board file name>` | Linked, and KiCad has the same board open as CopperEM. Every KiCad action works. |
| `KiCad link: other board open (<board file name>)` | Linked, but KiCad shows a different board (or an unsaved one) than CopperEM. Cross-probing and the KiCad actions are off; Solve live board still works and solves KiCad's board. |
| `KiCad link: lost` | KiCad closed, crashed or its API was turned off. CopperEM tries again every 2 s and links again by itself when KiCad is back. |
| `KiCad link: KiCad <version> not supported` | KiCad older than 10.0. |

## What each action does

**Cross-probe** (the checkbox in the toolbar, on by default; shown while linked). Select a part, via, net or zone in
CopperEM and KiCad selects the same items and zooms to them; select items in KiCad and CopperEM selects them (KiCad's
selection is read every 250 ms). Only while both have the same board open. Clicking a via selects just that via in
KiCad, not its whole net. Clearing the selection in CopperEM does not clear KiCad's.

**Select in KiCad** (a finding's row in the Findings dock). Selects the finding's parts and vias in KiCad and zooms to
them, for example the load and the vias on the worst IR-drop path.

**Select top vias in KiCad** (the Vias section of the right panel, after a DC run). Selects the 10 vias that carry the
most current in the shown result.

**Solve live board** (toolbar button and Analysis menu, while linked or when another board is open). Takes KiCad's board
exactly as it is now, unsaved edits included, keeps a compressed copy of it (`.copperem/snapshots` next to the project
file, or CopperEM's cache folder without a project), opens that copy and runs Run all (DC and PDN for the active rail)
on it. When it is the board you already have open, your rails and settings stay; when it replaces another board,
CopperEM asks about unsaved changes first, and you then choose the rail net and press Run all. The results carry the
**`LIVE`** badge.

- While a `LIVE` result is shown, CopperEM checks KiCad's board for changes (at most every 2 s, less often for a big
  board). When the board changes in KiCad, or the link is lost, the result turns **`STALE`**. Press Solve live board
  again for a current result.
- A `LIVE` result is never signed off (see the safety rules).
- If the link process does not hand over KiCad's board within 90 s, CopperEM stops waiting, says so in the Solver log,
  and Run all, Export and Solve live board are available again (Stop run and restart engine also clears it).
- Saving the project after Solve live board writes KiCad's board file into the project, never the snapshot. If
  KiCad's board was never saved, CopperEM refuses to save the project: "Save the board in KiCad first: a project
  cannot point at an unsaved KiCad board".

**Refill zones in KiCad** (next to a `ZONE-FILL` finding, and next to the `ZONE-STALE` and `ZONE-UNFILLED` lines of the
Solver log: the board's own warnings, logged each time the board is opened, and the rail's DC and PDN warnings). KiCad refills every zone of the board, as its own Fill All Zones does. On a live board CopperEM then
solves the live board again. On a file board the refill is in KiCad only: save the board in KiCad,
then press Reload on the banner CopperEM shows when the board file changes, and solve again. A refill that takes
longer than 60 s is reported as not finished (KiCad may still finish it); if the link process itself does not answer
within 75 s, CopperEM stops waiting and says so. The refill is one undo step in KiCad.

**Place markers in KiCad** (Tools menu, while linked). For every finding with a position, KiCad gets a circle and a
text `CopperEM <finding> <value>` on the **User.Comments** layer, grouped as `CopperEM markers`. Placing again replaces
the earlier markers. In KiCad, the first Ctrl+Z ungroups the new markers and the second removes them. User.Comments
must be enabled on the board (Board Setup > Board Editor Layers); CopperEM never turns a layer on.

**Clear markers in KiCad** (Tools menu). Removes CopperEM's markers: a User.Comments text starting with `CopperEM `
together with the circle CopperEM drew for it. Your own items on User.Comments are never removed, even inside the
`CopperEM markers` group.

**KiCad net classes and stackup** (automatic, once per board while linked). CopperEM reads KiCad's net classes. When a
class name says what its nets are (for example `Power`, `VCC`, `DDR`, `USB`, `Analog`), those nets are classified by
it, with the reason `KiCad net class '<name>'`; your own class overrides still win, and `Default` or a name that says
nothing changes nothing. CopperEM also compares KiCad's stackup with the board's; any difference is written to the
Solver log as `Stackup differs from KiCad: …` and the status bar shows `Stackup differs from KiCad`.

## Safety rules

- **CopperEM never edits copper items or any other board item.** It never moves, adds or deletes a track, via, pad,
  zone outline or footprint, never turns a layer on or off, never saves or reverts the board.
- **Only three things change the board:** Refill zones in KiCad (KiCad's own zone refill, which rewrites the copper fill of
  the zones), Place markers in KiCad / Clear markers in KiCad (circles and texts on User.Comments), and the map of the power check
  (an image on User.Comments). Each happens only when you press its button, except that a map is removed on its own when it is out
  of date. Each is one undo step in KiCad, except Place markers, which takes
  two (Ctrl+Z ungroups the markers, then removes them).
- **A `LIVE` result is never signed off.** Unless it fails, its verdict is Not signed off (`NOT SIGNED OFF` in the
  report) with the reason "solved live from KiCad (board not saved)", and the report's source reads "LIVE from KiCad
  (unsaved edits possible)". Sign off from the saved board file.
- **Zone fills that are detected as stale or missing are never signed off.** CopperEM checks the fill stored in the
  board on every open and flags a zone (`ZONE-STALE`) whose fill overlaps another net's pads, tracks, arcs or vias,
  reaches past the zone's own outline (the outline was shrunk or moved, or a cutout added, after the last fill), or lies
  inside a keepout area that forbids zone fills on that layer; and a zone with no fill at all (`ZONE-UNFILLED`). Each
  gives an `unvalidated` warning on the rail's DC and PDN results (the result is tagged `UNVALIDATED`, the rail is Not
  signed off and the report says NOT SIGNED OFF) until you refill the zones in KiCad and solve again (save in KiCad
  first for a file board; Solve live board after a refill does it for you). Small differences at an edge are allowed:
  up to 0.01 mm² per zone and layer, and 5 µm at an outline or keepout edge.
- **Not every stale fill can be seen in the file.** A fill that is stale only because a clearance grew (a larger
  clearance rule or net class) or because copper of the zone's own net changed is not detected. Before you sign off,
  press **Refill zones in KiCad** (or KiCad's Fill All Zones, B), save, and solve again.
- **KiCad's API token stays out of logs.** KiCad gives the button's program a token for its API. It reaches CopperEM
  through a file only your user can read, which CopperEM deletes as soon as it has read it (and ignores if it is older
  than 60 s). The token never appears on a command line, in a log, a report or CopperEM's window. The file is written to
  local storage that does not roam or sit on a network share: on Linux `$XDG_RUNTIME_DIR/dev.copperem.app/kicad-handoff`
  (a per-user memory folder; `~/.local/share/dev.copperem.app/kicad-handoff` when that variable is not set), on Windows
  `%LOCALAPPDATA%\dev.copperem.app\kicad-handoff`. When CopperEM starts it deletes any such file older than 60 s
  that was never read (a launch that failed), and logs only how many it deleted.
- **Local only.** The link talks to KiCad's API on this computer (a local socket or named pipe) and nothing else.

## Troubleshooting

**There is no Open in CopperEM button.** Restart KiCad after installing, check Preferences > Plugins > Enable KiCad API,
and check that Tools > Install KiCad plugin… lists the folder of your KiCad version as `installed`. Reinstall after
moving CopperEM.

**The button does nothing.** The launcher writes a line starting with `CopperEM launcher:` to KiCad's error output when
it fails (on Linux, start KiCad from a terminal to see it): usually CopperEM was moved or uninstalled (install the
plugin again), or the hand-off folder (see "KiCad's API token stays out of logs") is not private to your user.

**By link state:**

- `off`: the Solver log says why, in a line starting with `KiCad link:` (with the error code, see below). Pressing
  the button changes nothing: see above. "the link did not answer within 30 s": KiCad (or the link) hung while
  connecting; close any open dialog in KiCad and press Open in CopperEM again.
- `other board open (…)`: open that board in CopperEM (or press Open in CopperEM again with nothing unsaved), or keep
  going and use Solve live board.
- `lost`: KiCad closed, crashed or its API was turned off. Reopen KiCad or turn the API back on; the link comes back by
  itself within a few seconds. If KiCad now runs as another instance, or the Solver log says `link stopped: …` (the
  link process itself ended), press Open in CopperEM again.
- `not supported`: update KiCad to 10.0 or later. File-based solving works meanwhile.

**By error code** (in the Solver log, after the message):

| Code | Meaning | What to do |
|---|---|---|
| 2001 | KiCad not reachable | KiCad closed or crashed, its API is off, or another KiCad instance answers. Start KiCad, turn on Preferences > Plugins > Enable KiCad API, press Open in CopperEM. |
| 2002 | KiCad version not supported | KiCad older than 10.0: update KiCad. |
| 2003 | Not supported by this KiCad | This KiCad lacks one feature (it stays off until the link connects again); the rest works. Update KiCad. |
| 2004 | No board open in KiCad | Open the board in KiCad's PCB Editor (or the board was closed or replaced meanwhile). |
| 2005 | User.Comments layer is off | Enable User.Comments in Board Setup > Board Editor Layers, then place the markers again. |
| 2006 | KiCad busy (timeout) | KiCad did not answer in time (3 s; 30 s to read the board, 60 s for a refill) or is not ready: close open dialogs in KiCad and try again. |
| 2007 | Not connected | The link is not connected to KiCad: press Open in CopperEM. |
