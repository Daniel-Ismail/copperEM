# Crosstalk and noise emission on the Signal page: design

Jan 1, 2027. Daniel asked for it: basic crosstalk and noise emission in the KiCad window, "not extensively like the CopperEM
app, but basic SI that will help with EMC". Built on basic SI on the layout (pull request 27).

**Goal.** A trace clicked in KiCad also shows which neighbours disturb it and whether its own loop can radiate too much, while
the layout can still be changed. **Not a goal:** an EMC pass, IBIS models, reflections, eye diagrams, cables. Those stay with the
paid part. **It would fail** if a reader took a low number for a laboratory pass, or if it filled in a value the user never gave.

## Approaches considered

| | For | Against |
| --- | --- | --- |
| Distance rules (3W, 20H) | instant | wrong between two planes and beside ground copper; says nothing about how much |
| **The field solver of the impedance check, and a loop formula on the real copper (chosen)** | same accuracy as the impedance, seconds per trace | a cross-section knows no vias, pads or bends |
| openEMS for each trace | includes vias and bends | minutes to hours per trace |

## Crosstalk

- Neighbours: signal tracks along the trace within 5 plane distances (3 mm at most), on its layer and on the layers next to it up
  to the first plane. The six nearest at each place.
- Each cross-section with its neighbours is solved. Near end `(Cm Zv + Lm/Za) / (2 (tv + ta))`; far end
  `(Cm Zv - Lm/Za) / 2` per metre over the rise time: weak coupling, both ends matched.
- The halves of a pair, known by its names, count with opposite signs, as victim and as neighbour.
- No rise time is assumed. Without one the near end is given for the fastest edge, with the edge that reaches it.
- Shown, never judged: what a receiver takes is not on the board.
- Left out: stretches without a plane (said with their length), vias, pads, pours of other signals, the etch difference.

## Noise emission

- Without input: the loop area (length times height over the plane), the length shielded between two planes that both reach 2
  plane distances past the trace, and for each break the area of the return current's shorter way around the hole.
- With the swing, the full rise time and the frequency: the largest harmonic between 30 MHz and 6 GHz against CISPR 32 class B
  (30 and 37 dBuV/m at 10 m below and above 230 MHz; 50 and 54 at 3 m from 1 and 3 GHz).
- Field of a matched trace over a large plane in its strongest direction, all parts in phase, doubled by the ground of the test
  site. A pair: what its spacing and its skew leave.
- A break with no way around it in its plane gives no number.
- **Over** the limit is a warning. Less than 20 dB **under** it is "too close to rule out", because a line that is not matched
  resonates. Lower than that: "unlikely to be the problem". The page always says that this is no EMC pass or fail.

## Checked against

Exact coupled striplines (near end within 2 %, far end 0), even and odd mode delays of coupled microstrip (far end within 3 %), a
direct sum over current elements for the field, the textbook loop formula, hand-made boards, and the Kria board in KiCad 10.0.9.
**Not** compared with a measured board.

## My calls

1. The values are entered per net and kept for the session, not in the project file.
2. Nothing here changes a verdict or the sign-off report.
