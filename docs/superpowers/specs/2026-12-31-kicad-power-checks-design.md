# Power checks in the KiCad window: design

Dec 31, 2026. Approved by Daniel as six additions, all to be built, in this order. The plugin suggests changes and never
edits copper. It stays a small window on top of KiCad: KiCad 10 has no docked panel for plugins.

| # | Addition | Delivered in |
| --- | --- | --- |
| 1 | Power tree and shared ground | first pull request |
| 2 | Via and neck-down map | first pull request |
| 3 | Fix suggestions with the new drop calculated | second |
| 4 | Before and after | second |
| 5 | Capacitor placement help | third |
| 6 | Basic SI on the layout | with the basic SI solver (pull request 23) |

## 1. Power tree and shared ground

The rail list gets a first entry, **All rails on one ground**. With it chosen:

- **Setup** shows what is on the tree and what is still missing or unconfirmed. **Edit power tree** opens the Power tree window
  of the app, and KiCad's small window grows for it, as it already does for "Set up rails". One editor, one set of rules.
  A second, narrower editor was the other option; two forms for the same sign-off inputs would drift apart.
- **Run** reads KiCad's board, solves the tree and draws the map. Impedance is per rail, so it is not run here.
- **Result** lists every rail with its worst load, its total and its budget, then what is over a current limit anywhere on
  the tree. A click on a rail opens that rail.

With several loaded rails on one ground and no tree, a single-rail result says that the other rails' ground current is
missing and offers the tree. This matters because a ground rise solved alone can read too low (1.1 mV against 1.7 mV on the
Kria board).

A tree run needs every net of the tree judged, also those with no rail in the project (a converter's output before its 0R
link), so the engine reports current findings for them too.

## 2. Via and neck-down map

The share of its current limit that each via and each piece of copper carries, on the layout, 0 to 100 %.

- **Vias:** as today, IPC-2221 on the plating's cross-section, 10 K rise.
- **Copper:** IPC-2221, `I = k dT^0.44 A^0.725`, `k` 0.048 outside and 0.024 inside, 10 K. `A` needs a width. The width at a
  point is the diameter of the largest disc that fits inside the copper and covers the point; the current is the mean density
  in that disc times its diameter. In a straight track both are exact. Beside a via or an inside corner, where the density at
  a point grows without limit as the mesh gets finer, the mean stays finite.
- Copper wider than 10 mm is judged on 10 mm discs.
- **Limits of the method:** IPC-2221 is for long tracks. A short neck between two pours is cooled by them and runs cooler than
  this says, so it is a warning and never a fail. Whether the drop is acceptable is a separate question, answered by the budget.
- New finding `COPPER-CURRENT`: one per neck over its limit, with the current, the limit and the width that would carry it.

Approaches considered: density per mm against a fixed limit (what most viewers show; wrong for both narrow and wide copper,
since the IPC limit is not proportional to width), and a thermal solve (needs cooling data nobody has at layout time).

## 3. Fix suggestions

On a button, for the worst rail or the whole tree. The engine changes a copy of the board, solves again and reports the
change; the board in KiCad is not touched.

- **Candidates:** vias over their limit or with the largest share of the loss get parallel vias of the same size; necks over
  their limit or with the largest share of the loss get wider copper.
- **Room:** a new via must sit on this net's copper on the layers it joins and keep clear of other nets' tracks, pads, vias
  and the board edge; added copper keeps clear of other nets. If nothing fits, the suggestion says so.
- **Result:** the worst load's total before and after, for each candidate alone and for all together, on the same mesh.
- The clearance is an assumption shown with the result, and KiCad's DRC has the last word.

## 4. Before and after

The window keeps the previous result and, after the next run, shows each load's change. A reference can be pinned. If a
setting changed between the two runs, the comparison says so, because then the layout is not the only cause.

## 5. Capacitor placement help

From the impedance result: which capacitors have a long loop to the load, how much of it is the mounting (pads to planes) and
how much the distance, and for the worst ones the peak impedance with the capacitor moved or mounted better, solved again.

## 6. Basic SI on the layout

Click a trace in KiCad: impedance, delay and a broken reference plane, from the basic SI solver.

A third page of the small window, **Signal**, which needs no rail. A click counts only while that page is open, so selecting copper
for other work starts nothing. The board is read again only when KiCad's board changed. The copper read for one trace is kept for
the next. Of several clicks the last one wins. A net without a target is shown and never judged; a pair is taken from the two names
and said to be. The drawing marks the breaks and not the impedance: a colour scale of ohms invites a verdict that no target backs.

## Rules for all six

- A board read live from KiCad is never signed off.
- A result or a map never outlives the board or the settings it was solved with.
- User.Comments only, one undo step, never enabled by CopperEM.
