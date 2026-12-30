# Power tree and shared ground: design

Dec 29, 2026 · @Daniel Ismail

CopperEM will model the board’s power chain as one tree, solve all its rails over one shared ground, and sign each rail off at its worst load combination. This is a design for review, and nothing is built yet. It corrects the first proposal after tests against the solver code and the Kria K26 board.

## What the tests changed

The core idea holds. On a simple ground strip, the existing solver matched hand calculations to four digits for an LDO, a buck and a boost. Six parts of the first proposal did not hold:

| First proposal | What the tests and the board showed | Design |
| --- | --- | --- |
| Every converter is the same block | The path also has fuses, 0R links, ideal diodes and inductors | Two blocks: converter and series link |
| The GND pin carries the difference | True in total, but the direction matters, and it is not always at the chip. In a non-synchronous buck, the catch diode’s ground pad carries it | Return pads and 0 V reference are set separately |
| Solve all loads together | Full load can hide the worst case. In a two-buck strip example, a load’s ground rise was 0.59 mV with both on and 1.96 mV with the other off | Sign-off uses the worst load combination |
| One efficiency value | Low efficiency is worse for the input rail, but high efficiency can be worse for ground | A minimum and a maximum |
| One ground for all rails | The Kria’s PoE converter is isolated, with different input and output grounds | An isolated output starts its own tree |
| One source per rail | The Kria’s main bus has three possible feeds through ideal diodes | You choose the active feed, and the report names it |

### Today’s ground result can read low

PR 18 states that the ground rise reads high, never low. That is true for one rail alone, but not when several rails share the ground:

| Kria load | Today, rail alone | Shared ground | Change |
| --- | --- | --- | --- |
| PS\_1V2 at U17 | 1.11 mV | 1.68 mV | +52% |
| PS\_3V3 at U17 | 1.90 mV | 2.25 mV | +18% |
| PS\_3V3 at J12 | 1.70 mV | 1.59 mV | −7% |
| SOM\_5V0 at the SOM connector | 2.25 mV | 1.69 mV | −25% |

U17 is on both rails, and their return currents lift each other’s ground. The error is small here: about 0.6 mV against a 36 mV budget on PS\_1V2. It matters more on boards with thin ground copper or high current.

These runs use the example project’s three rails and estimated load currents. They assume a 12 V supply at J11 and 90% efficiency. On the finest mesh, 0.1 mm, the shared values still moved by up to 5%.

## The model

### Converter

A converter has an input, an output, return pads, a 0 V reference and a sense point.

- **LDO:** `I_in = I_out + I_q`, where `I_q` is its own operating current.
- **Switching:** `I_in = V_out × I_out ÷ (η × V_in) + I_q`, where `V_in` is the solved voltage between its input and its own ground.
- **Return pads:** they take `I_out − I_in` out of the ground copper.

The return formula is Kirchhoff’s current law for the whole converter, so the duty cycle is not needed. The input and output capacitors carry only ripple current, which averages to zero.

| Ideal converter, 1 A out | I\_in | Taken from ground | Meaning |
| --- | --- | --- | --- |
| LDO, 5 V to 3.3 V | 1.00 A | 0 A | The load current returns to the input supply |
| Buck, 5 V to 3.3 V | 0.66 A | +0.34 A | Part of the load current returns here |
| Boost, 5 V to 12 V | 2.40 A | −1.40 A | The converter pushes current into ground |

For an inverting converter, `V_out` and `I_out` are both negative. At −5 V and 1 A from 5 V, it pushes 2 A into ground.

**Return pads.** These are the chip’s ground pads when its low-side switch is internal. Otherwise they are the ground pads of the catch diode, the low-side MOSFET or its current-sense resistor. In an inverting converter they are the inductor’s. A converter’s return pads are treated as joined, as today, and a load’s current is split equally between its pads.

**0 V reference.** This stays at the chip, because that is the ground its feedback compares against.

**Input.** In a boost, the input current enters at the inductor, not at the chip’s input pin.

**Sense point.** The regulator holds its set voltage where the feedback divider connects. The loop corrects the drop before that point, but not after it. On the Kria’s 5 V rail, the feedback connects before the 0R link R161, so the link’s drop reaches the load. CopperEM leaves that drop out today.

### Series link

A fuse, 0R link, ferrite bead, inductor, load switch or diode has a resistance. A diode also has a forward voltage. The same current enters and leaves, and the part’s own small ground current is ignored.

A 0R part is not 0 Ω. [A common chip-resistor datasheet](https://cdn.sparkfun.com/assets/f/9/4/2/a/25168-resistor.pdf) allows its jumpers up to 50 mΩ, which is 150 mV at 3 A. The Kria 5 V rail’s whole budget is 100 mV. The Kria uses a high-current jumper, so its real value should be much lower, but it must be entered.

### Load

A load draws its current from the rail and returns the same current at its own ground pads. It has a maximum current and an optional minimum, which is 0 A by default.

## Worst case

One rail’s return current can cancel another’s. If the second rail switches off, the first load’s ground rise grows. A check at full load only would miss this.

Copper is linear, so CopperEM can calculate how much 1 A at each part changes the drop at every load. For each checked load, it then uses:

- the **maximum** of every load current that makes the drop worse
- the **minimum** of every load current that helps
- for each converter, the end of its possible `I_in ÷ I_out` range that is worse, from its efficiency limits and its solved input voltage range

This gives an upper limit, not an exact operating point. The input current of a switching converter is not linear, so the true worst case can lie between full load and no load. Using the whole `I_in ÷ I_out` range covers those points too. The result can read slightly high, but not low within this model.

The board map shows the full-load case. The table and the verdict use the worst case, and name the loads taken at their minimum.

## How it is solved

1. **Copper:** for each net, solve the drop for 1 A at each part that carries current.
2. **Currents:** work from the loads up to the supply. A switching converter draws more current when its input voltage falls, so repeat until the currents settle.
3. **Worst case:** combine the 1 A results for each load, as above.
4. **Mesh check:** repeat on a mesh twice as fine, and once more if needed.
5. **Maps:** solve once more with the full-load currents.

In a test of step 2, the repeated calculation matched the exact formula, even with a 0.3 Ω input path. If the path is too resistive to deliver the power, no solution exists. CopperEM then reports that the supply collapses and gives no voltage.

**Run time.** A 1 A solve of the Kria ground took about 2.5 s at 0.2 mm on one processor core. For 30 parts on ground, I estimate six to eight minutes on one core, including the 0.1 mm check. Running solves in parallel should shorten that. The matrix setup must be reused between solves, which today’s code does not do.

## What you see

```
J11  12 V  supply
└─ U58  ideal diode   20 mΩ ✓
   └─ DC_MAIN_BUS
      ├─ U48  buck  5.0 V   η 88–94 % ✓
      │  └─ R161  0R link   ? mΩ  ← enter
      │     └─ SOM_5V0
      │        └─ J_SOM240_1   3.0 A ✓
      └─ U52  buck  1.2 V   ← confirm
         └─ R156  0R link   2 mΩ ✓
            └─ PS_1V2
               └─ U17   0.5 A ✓
```

*The values are examples.* CopperEM fills in the parts and connections from the converter detection in PR 20, with the reason for each. It never guesses a current, an efficiency or a resistance.

You confirm the tree once per board. If a later board change affects a confirmed part, only that part asks again. Each rail shows its drop in three parts: copper, links and ground.

## Sign-off rules

A rail is **Not signed off** when any of these applies to it, or to anything between it and the supply:

- A converter or link is not confirmed.
- An efficiency range, link resistance or load current is missing.
- More than one feed is active, or the tree has a loop.
- The mesh has not converged.

**Other parts on the same ground count too.** Every converter and likely load that CopperEM detects on that ground must be entered or marked **ignored**. Until then, all rails on that ground stay open, because a missing current could change their results. The report lists the ignored parts.

**Ground always counts** in the budget of a rail in the tree. If a load’s ground sits below its converter’s reference, the table shows it, but it does not reduce the drop used for the verdict. A load that can rise above its set voltage by more than the budget also fails.

**Copper thickness.** The ±10% band is calculated again for the copper only, because link resistances don’t change with it. As today, it gives a warning and does not decide the verdict.

**One mesh rule changes.** Today the rail and the ground must each converge within 2%. In the tree, each load’s total drop must converge within 2%, because the total is compared with the budget. On SOM\_5V0 the ground misses its limit today at 4.4%, which is only about 0.2% of the total drop.

Rails outside a tree keep today’s method and rules.

## Approaches considered

1. **One tree with 1 A solves (recommended).** It gives the worst case and shows which load causes each drop. It needs one solve for each part on ground.
2. **Repeat today’s solver with updated currents.** This is less to build and faster, but covers only one load case, so it can miss the worst one.
3. **Add up today’s separate ground results.** CopperEM already shows this for information. It returns each rail’s whole current to its own regulator, which is not the real split for any converter type.

## Project file

```toml
version = 2

[[converter]]
ref = "U48"
type = "buck"
input = { ref = "U48", net = "DC_MAIN_BUS" }
output = { ref = "L2", net = "SOM_5V_OUT" }
voltage = 5.0
efficiency = [0.88, 0.94]
return = { ref = "U48" }
reference = { ref = "U48" }
sense = { ref = "R165" }
confirmed = true

[[link]]
ref = "R161"
r_ohm = 0.002
confirmed = true
```

A project with a tree is saved as version 2. An older CopperEM refuses to open it, instead of dropping the tree without a warning. Projects without a tree stay at version 1 and give the same results as before.

## How it will be proved

1. **Hand calculations:** LDO, buck, boost and inverting converters on a simple strip, within 1%.
2. **Current balance:** the supply current equals the total that the tree draws, within 0.01%.
3. **Same answer as today:** one rail, with its converter’s input current set to zero, gives today’s ground result.
4. **Worst case:** on a small tree, a sweep of load currents, including partial loads, never exceeds the calculated limit.
5. **Kria board:** all nine bucks in one tree.
6. **One measured board:** needed before the documentation calls the method validated.

## Not in the first version

- Several converters or phases feeding one rail
- Two ground nets joined by a net tie or 0R link; rails across them stay Not signed off
- Negative supplies in the app, although the solver test covers the inverting case
- Efficiency curves over load
- Changes to the impedance (PDN) solver

One layout effect is also not modelled. If the feedback divider’s ground is away from the chip’s ground, the voltage between them is multiplied by the divider ratio at the output. Connect the divider’s ground at the chip’s own ground pin.

## Build order

1. Solver: both blocks, shared ground, worst case and the hand-calculation tests
2. Project file version 2, sign-off rules and report
3. Tree window, filled in from the detection
4. Kria example and documentation

## Choices to check

1. The verdict uses the worst load combination, with a default minimum of 0 A.
2. The 2% mesh limit applies to each load’s total drop.
3. Every link needs a resistance, 0R parts included.
4. Every detected converter and likely load on the ground must be entered or marked ignored.
5. Multiphase converters and joined grounds wait for a later version.
