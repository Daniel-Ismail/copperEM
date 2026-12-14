<!-- Exported from the Claude Doc https://claude.ai/artifact/Qw8qhXVnQMUH6WjdWArNjW (approved by Daniel, 2026-12-14). The doc is the living copy; this file is the snapshot the plan argues from. -->
# CopperEM KiCad plugin design

Dec 14, 2026 · @Daniel Ismail

A small KiCad 10 add-on plus a link inside CopperEM, so the two programs work as one: open the board from KiCad in one click, cross-probe both ways, solve the board you are editing, and catch stale zone fills. CopperEM keeps working on files when KiCad or the link is not there.

## What you get

- **Open in CopperEM button** on KiCad's PCB Editor toolbar. One click opens the current board in CopperEM, starting it if needed or reusing the window that is already open, and links the two.
- **Cross-probing, both ways.** Click a finding, hotspot, net, via or part in CopperEM and KiCad selects that copper and zooms to it. Select tracks, pads, a zone or a footprint in KiCad and CopperEM highlights the same nets or parts and frames them.
- **Solve live board.** Solves what is in KiCad right now, unsaved edits included, without saving. Results are tagged LIVE (see Safety rules).
- **Zone-fill check.** Every solve checks whether zone fills look stale: a fill crossing another net's copper, or a zone with no fill. You get a finding with the why and the fix, and when linked a **Refill zones in KiCad** button, then a re-solve.
- **Link status** in the status bar and About box: off, linked (KiCad version and board), or a different board open in KiCad.
- **Install KiCad plugin** in CopperEM's Tools menu puts the add-on in KiCad 10's plugin folder, and **Remove KiCad plugin** takes it out. Restart KiCad once afterwards.

One-time KiCad setting: **Preferences → Plugins → Enable KiCad API**. KiCad requires it for any plugin of this kind, and CopperEM tells you when it is off.

## Your five additions, checked against the real KiCad

1. **Stackup and net classes from KiCad.** The stackup already travels inside the board text, from a file or live, and the engine reads it: thickness, εr and loss tangent per dielectric. What the link adds is KiCad's **net classes**. They live in the project file, not the board file, so file-based solving never saw them. They feed the net classifier and suggest rails. The link also compares KiCad's stackup with what the engine read and warns if they differ. *Checked: stackup and net classes both read correctly from KiCad 10.0.9.*
2. **A snapshot of every live solve.** Each LIVE result stores the SHA-256 of the exact board text it solved, plus a compressed copy of that text next to the CopperEM project (one copy per distinct board). The report prints the hash. When the board in KiCad changes afterwards, the LIVE result is marked STALE. The A/B compare isn't built yet; it will read these snapshots. *Checked: the hash is stable across reads of an unchanged board.*
3. **Findings back to KiCad as a selection.** Each finding gets **Select in KiCad**: a via-current finding selects those vias, a PDN finding selects the decaps it names, and an IR-drop hotspot selects the nearest pads and vias of that rail. The results panel also gets **Select the vias with the most current**. *Adapted:* "decaps whose mounting loop is too long" needs a per-decap mounting-inductance estimate from the layout. The engine doesn't compute that yet (today a decap's ESL is one number with mounting included), so it comes with the next engine round and will use the same selection path.
4. **Markers on User.Comments, only when you press the button.** **Place markers in KiCad** draws a circle and a short label per finding (for example "CopperEM IR-001 35.5 mV") on User.Comments, in one undo step, then groups them as "CopperEM markers". **Clear markers** removes the group and everything in it. Markers never go on copper. If User.Comments is turned off on your board, CopperEM will not turn it on, because KiCad's call for that can delete content and cannot be undone; it tells you where to enable it instead. Placing markers marks the board as modified in KiCad, and whether to save them is up to you. *Checked: create, one-step undo and removal all work on 10.0.9. The group is a second undo step, because KiCad can only group items that already exist.*
5. **Version handshake.** On connect the link reads KiCad's version and API version (10.0.9 and 10.0.8 here). Below 10.0 it refuses with a clear message and CopperEM stays in file mode. Within 10.x, a call that this KiCad doesn't support turns off just that feature, with a note, instead of failing halfway.

## How it works

Three pieces, each small, and the solver never talks to KiCad.

| Piece | Runs where | Job |
| --- | --- | --- |
| **KiCad add-on** (`plugin.json`, icons and a small native launcher; no Python needed) | Started by KiCad when you press the button | Passes KiCad's connection details to CopperEM through a private file, starts CopperEM or brings the open window forward, and exits at once |
| **Link process** (`emsolver link`, same bundled engine binary, its own process) | Started by CopperEM next to the solver | Talks to KiCad through the official `kicad-python` library (MIT): selection both ways, live board text, refill zones, zoom |
| **CopperEM app** | As today | Link status, cross-probe, Solve live board, the zone-fill finding and its Refill button |

What KiCad 10's plugin API offers today, checked against `kicad-python` 0.9.3 (built for KiCad 10.0.8): read and set the selection, get the whole board as file text including unsaved edits, read the stackup and net classes, refill zones, add and remove items in one undo step, and run editor actions such as zoom. It has no "selection changed" event, so CopperEM checks KiCad's selection four times a second while linked. That is cheap and only acts when the selection changes.

Copper is matched by the unique IDs KiCad stores on every track, via, pad, zone and footprint. The engine will start reading those IDs from the board file, so a click selects exactly that item, not a guess by position.

**Checked against a real KiCad 10.0.9 running here:** reading and setting the selection, zoom to selection, refill zones (0.5 s on the demo), and the live board text, which CopperEM's engine already parses. Two things this turned up, both in the plan: KiCad refuses the demo board because of a test-only token, and the demo board has no item IDs, so KiCad invents new ones on every load. The demo and test boards will be re-saved by KiCad itself, which also checks the importer against files KiCad really writes.

**Also checked:** KiCad shows the add-on's toolbar button and starts a native launcher with the API socket and a session token in its environment. Two things changed the design. KiCad refuses a launcher outside the add-on's folder, and a Python add-on makes KiCad download packages on first use. So the add-on carries a small native launcher (no download, no Python on your machine), and the Plugin & Content Manager zip is dropped: the Tools menu installer is the way in.

## Safety rules

1. **A link failure never blocks solving.** The link is its own process; if it crashes, hangs or KiCad closes, the status bar says so and file-based solving carries on untouched.
2. **Live results are never signed off.** A result solved from unsaved KiCad edits is tagged LIVE everywhere it shows, and the report says NOT SIGNED OFF with the reason "board not saved", because nobody could reproduce it from a file.
3. **Stale fills are never signed off.** If the zone-fill check finds a likely stale or missing fill, results carry the UNVALIDATED tag and the report says NOT SIGNED OFF until the fills are refreshed and the board is solved again.
4. **CopperEM never edits your board on its own.** It can ask KiCad for two changes only, each only when you press its button: a zone refill, and markers on User.Comments (never copper). Each one is an undo step in KiCad.
5. **Wrong board, no cross-probe.** If KiCad has a different board open from the one in CopperEM, cross-probing turns off and the status bar says which board KiCad has.
6. **Local only.** The link uses KiCad's local socket on your machine. Nothing goes over the network.

## Testing

- **Real KiCad 10.** KiCad publishes official KiCad 10 container images. Integration tests start the real PCB Editor headless (virtual display, API enabled), open the demo board, and check every link call against it: selection both ways, live board text, refill, zoom. They run in CI on Linux on every PR, so a KiCad update that changes the API shows up as a red check.
- **Fakes for speed.** Unit tests use a fake KiCad for the link and a fake link for the app, including KiCad closing mid-call, a busy KiCad during refill, and a different board open.
- **The add-on itself:** `plugin.json` is checked against KiCad's schema, and the launcher is tested on Linux and Windows CI (finding CopperEM, starting it, handing over to a running window, paths with spaces).
- **End to end.** The desktop acceptance run gains steps with the real KiCad: click a finding and see KiCad's selection change; select in KiCad and see CopperEM highlight it.
- **The toolbar button:** on Linux the end-to-end run presses it in the real KiCad window and checks that CopperEM opens linked. On Windows it is checked by hand once per release.

## Decisions and one question

Calls I made, which you can overrule:

| Decision | Why |
| --- | --- |
| KiCad 10.0 and later only | The API needed (board as text, refill, selection) is complete in 10; KiCad 9 support would double the testing |
| The link runs as its own process, not inside the solver | A crash in KiCad's connection library cannot take a solve down with it |
| Selection is checked 4 times a second while linked | KiCad's API has no selection event; polling is the only reliable way |
| LIVE results and stale fills are never signed off | A sign-off must be reproducible from a saved, correctly filled board |
| Zone fills are checked on every solve, file or live | A stale pour silently changes IR drop; this costs well under a second |
| Installed from CopperEM's Tools menu; no Plugin & Content Manager package | KiCad only starts launchers inside the add-on folder, so the installer must write where CopperEM is installed; a package from the manager cannot know that |

**Platforms:** Windows and Linux first (Daniel, 14 Dec). macOS later; it needs a CopperEM macOS build first.

**Status:** approved by Daniel on 14 Dec with the five additions above. Built with a reviewer on every task, like the app.
