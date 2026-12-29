# Return source: design

**Why.** A buck converter's rail starts at its output inductor, or at a 0R link behind it. Neither has a pad on the ground net, so
the engine had no 0 V point for the GND return, left the ground drop out and kept the rail "Not signed off".

**What.** A rail can name a separate *return source*: `return_source = { ref = "U1" }`. Its pads on the reference net are the 0 V of
the GND return solve. CopperEM suggests it from the board; the user confirms or changes it.

**Which part: the regulator, not its output capacitor**

- A capacitor carries no direct current. Returning the load current to it is a wrong DC circuit, and because it is nearer to the load
  the ground drop reads low. On the Kria K26 board the three rails read 11 % to 39 % lower at output capacitors than at the regulator.
  A capacitor is therefore refused.
- The regulator holds its output against its own ground pads, so the rise above them is what the load loses.
- In a switching regulator a part I_in of the load current goes on to the input supply through the same ground copper. Taking all of
  it back at the regulator reads the rise slightly high, never low: the real case is the solved one plus I_in fed in at the
  regulator's pads and taken out at the input, and a point where current is fed in is the highest of the net. The test
  `test_the_whole_current_into_the_regulator_is_never_below_the_real_split` checks this against direct solves of the split.
  This holds for one rail alone. Each rail's return is solved on its own, and the return currents of other rails through the same
  ground are not included: they can raise the real rise above the solved one.

**Rules**

- Suggested by following the supply back through series parts and the inductor to the part with the switch pin, the output pin, or
  the connector the supply enters at. Several candidates, or a regulator without a pad on the return net: nothing is suggested, and
  the reason is shown.
- A saved rail is never changed on its own: the KiCad window offers *Use U1*, and the engine's message names what is missing.
- Changing the source clears the return source, so one given for the old source cannot stay behind.
- A return source that is not on the board, has no pad on the return net, is a capacitor or is a load of the rail is a setup error.
- Sign-off rules are unchanged: the return's own mesh convergence and warnings count as before.

**Approaches considered**

1. A separate return source per rail (chosen): small, explicit in the project file, visible in the report.
2. Guessing the regulator silently inside the solve: no setup, but a sign-off number would rest on a guess nobody saw.
3. Solving the real current split, with the input supply as a second return: closest to the board, but it needs the converter's
   input current and efficiency, which the board file does not hold.

**Not included.** The copper between the regulator and the rail's source (inductor to 0R link) is in no rail's drop, as before.
