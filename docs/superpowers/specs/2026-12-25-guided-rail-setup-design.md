# Guided rail setup: design

**Why.** On a first run the Analysis setup form asks for a source, sinks and a port without saying what they are. A connector
entered as source, sink and port at once gives an error about terminals, and no way forward.

**What.** One window, *Set up rails for me…*: the supply nets found on the board on the left, and for each one four plain
questions on the right (voltage, where the power comes in, which parts draw current, where impedance is checked), with an
answer suggested from the board and the reason for it.

**Rules**

- (Changed 2027-01-01, see 2027-01-01-load-currents-jumpers-design.md: a current is suggested, but never as confirmed.)
  A load current is never suggested, shown as a default or remembered as confirmed. A rail is added only when every ticked load
  has a current above zero; leaving a part out is an explicit act (untick).
- Where the board does not decide (several possible sources, no voltage in the net name), the field stays empty and says why.
- The source is never offered as a load of its own rail.
- Nothing about sign-off changes: net classes and models still need their confirmation, and the GND return stays in the budget.
  When the source or a load has no ground pad, the window says that the rail will stay "Not signed off".
- A rail already in the project changes only when the user edits it in the window, and keeps its other settings.

**Approaches considered**

1. A window over suggestions from the engine (chosen): all parts, pins and classes are in the engine already, and the rules are
   testable on the Kria board, whose hand-made project is the reference.
2. Prefilling the existing form: smaller, but a prefilled form does not show what is a guess and what is known, and it handles one
   rail at a time.
3. Looking currents up in datasheets: needs the datasheet reader planned for a later milestone.

**Labels and hints.** Fields carry the professional term (Source, Sinks, Impedance port); an `i` beside each explains what it is, what
to enter and an example. Analysis setup and the window share the texts (`app/src/panels/hints.ts`).

**Not included.** Solving every rail in one run.
