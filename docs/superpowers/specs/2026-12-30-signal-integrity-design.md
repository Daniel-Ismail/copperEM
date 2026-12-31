# Basic signal integrity: design

Dec 30, 2026 · @Daniel Ismail

CopperEM will calculate the impedance and delay of every signal trace from the board’s real copper and stackup, and check them against limits you confirm. Daniel approved this design on Dec 30, 2026.

## What the trial showed

I wrote a throwaway 2D field solver and tested it against cases with known answers. It was accurate enough to build on.

| Case | Known answer from | Largest error |
| --- | --- | --- |
| Stripline, four widths | Exact formula | 0.15% |
| Coupled stripline pair, three spacings | Exact formula | 0.23% |
| Square coax | Exact value | 0.03% |
| Microstrip, four widths | Hammerstad-Jensen formula, itself approximate | 0.31% |

The error halved each time the mesh was made twice as fine, so the finished solver can estimate and reduce it.

### Why a formula is not enough

These results are for a 0.182 mm trace on the Kria’s top layer, 0.12 mm above its ground plane, with a dielectric constant of 4.3.

| What is included | Impedance |
| --- | --- |
| Flat trace, no thickness, no solder mask | 57.7 Ω |
| Real 35 µm copper | 53.5 Ω |
| Copper and 10 µm of solder mask | 52.0 Ω |
| Same, with dielectric 10% thinner or thicker | 49.0 to 54.8 Ω |
| Same, with trace 20 µm wider or narrower | 49.4 to 55.0 Ω |
| Same, with grounded copper 0.1 mm away on both sides | 45.7 Ω |

Nearby ground copper matters as much as the stackup, so the check must use the copper that is really on the board.

### On the Kria board

- **A possible mismatch on the clock pairs.** Their net class is named `Clocks_100Ohm`. On the top layer they calculate to 100 Ω. On the inner layers, at 0.107 mm wide with a 0.335 mm gap, they calculate to about 120 Ω. That assumes the stackup saved in the board file is the one that was built.
- **Equal length is not equal delay.** A signal takes about 6.0 ps/mm on the outer layers and 6.8 ps/mm on the inner ones. Two 50 mm traces, one on each, differ by about 40 ps.
- **Missing planes.** About 630 mm of the 9,200 mm of track in the two controlled net classes has no copper on the next layer above or below it. Some of that is power wiring that shares the class.

## What it checks

| Check | What you enter | What you get |
| --- | --- | --- |
| Impedance | A target and tolerance for a net, pair or net class | Impedance along the whole trace, single-ended or differential, and where it leaves the limit |
| Reference plane | Nothing | Every place where the plane under a trace is missing or split, or where a trace changes planes with no ground via nearby |
| Delay | Nothing | Travel time from pin to pin, with each layer at its own speed |
| Length matching | A group and its limit, in ps or mm | The spread in the group, which net is too long or short, and by how much |

**CopperEM suggests, you confirm.** It finds differential pairs and buses from net names and KiCad net classes. If a class name contains a value, such as `Clocks_100Ohm`, it offers that as the target with the reason shown. It never makes up a target, a tolerance or a matching limit.

**What this adds to KiCad.** KiCad 10 can tune tracks by delay, but [its tuning profiles use a delay per millimetre that you type in](https://docs.kicad.org/doxygen/tuning__profile__parameters__user__defined_8cpp_source.html). CopperEM calculates that number from your stackup and shows it for each layer, so you can also type it into KiCad.

## How it is calculated

1. **Follow the net.** Build the path from pad to pad through tracks, arcs and vias. Branches are kept separate, so a stub is not added to the length of the main path.
2. **Cut the board across the trace.** At short steps along the path, take the real copper around it: planes, ground pours beside it, and the other half of a pair.
3. **Solve each different cross-section once.** The solver finds the capacitance with the dielectrics and again with air in their place. Those two numbers give both impedance and speed.
4. **Repeat on a finer mesh.** The result must settle within 0.5%, or it is marked not converged.
5. **Add up the delay** along each path, and compare the paths in a group.

The physics behind step 3, where `C` is the capacitance per metre, `C_air` is the same with air, and `c` is the speed of light:

```latex
Z_0 = \frac{1}{c\sqrt{C \, C_{air}}} \qquad t_{delay} = \frac{1}{c}\sqrt{\frac{C}{C_{air}}}
```

### Details that change the answer

- **Solder mask.** CopperEM skips it when it reads a board today, so the reader must be extended. If the board file has no dielectric constant for the mask, CopperEM uses 3.3, which is KiCad’s own default (KiCad leaves the value out of the file when it is unchanged), and marks it as assumed.
- **Trace shape.** Etching leaves a trace narrower on one side. You can enter the difference. Without it, the trace is treated as rectangular, which read 0.7 Ω low in the trial for an 18 µm difference.
- **Power planes.** A power plane counts as a reference, with a note, because the return current then depends on the decoupling capacitors.
- **Series parts.** An AC coupling capacitor or series resistor splits one signal into two nets. CopperEM suggests joining them, and you confirm.
- **Chip packages.** Delay inside a chip is added if KiCad has it on the pad. Otherwise the report says it is missing.

### What it leaves out

- **Skin effect.** Current also flows slightly inside the copper, which raises impedance and delay a little. For the trace above I estimate 0.9% at 1 GHz and 3% at 100 MHz.
- **Neighbouring signals.** They are ignored, and a warning appears when one is close. In the trial, quiet neighbours lowered the impedance by 1% at a gap of one trace width, and by 4% at 0.1 mm.
- **Vias.** Only the length of via the signal travels through is counted, at the speed of the dielectric. This reads low, because via pads slow the signal. Unused via stubs are listed with their length.
- **Tightly folded tuning loops.** Coupling between the folds makes the signal arrive earlier than its length suggests. These get a warning.

## What you see

A new **Signal integrity** tab keeps the board as the largest element. Traces are coloured by impedance or by delay. Clicking a trace shows its cross-section and values on the right, and the results table sits in the dock below.

```
 Net classification | Board | PDN | Signal integrity | 3D view
+------------------------------------------+---------------------+
|                                          | GTR_REFCLK0  pair   |
|                                          | In4.Cu  0.107/0.335 |
|      board, traces coloured              |  ================   |
|      by impedance                        |      ==    ==       |
|                                          |  ================   |
|                                          | 119.8 ohm           |
|                                          | target 100 +/- 10%  |
+------------------------------------------+---------------------+
| Net / group      Target    Result       Delay     Status       |
| GTR_REFCLK0      100 diff  120 In4.Cu   ...       Fail         |
| Ethernet bus     50        ...          ...       Not run      |
+----------------------------------------------------------------+
```

*The target and tolerance here are examples.* The same results go into the sign-off report.

## Sign-off rules

- **Pass:** the calculated impedance is inside your tolerance along the whole path, and every group is inside its matching limit.
- **Pass with a warning:** the calculated value is inside, but normal variation in the fab’s dielectric or trace width could push it out.
- **Fail:** the impedance is outside your tolerance, or a group is outside its limit.
- **Not signed off:** a target is not confirmed, the stackup is missing, the mesh has not settled, or the plane under the trace is broken. You can accept a broken plane with a written reason, which the report shows.

### Short stretches

A trace often has to narrow for a millimetre between the pads of a chip. Failing every such spot would make the check useless, but ignoring them would be unsafe.

If you enter the signal’s rise time, CopperEM calculates how large a reflection each short stretch can cause. It passes when the sum of those reflections is no larger than the one your tolerance already allows. Without a rise time, every stretch counts in full.

```latex
\rho = \min\left( \frac{T_d}{2\,t_r}\left|\frac{Z_1}{Z_0}-\frac{Z_0}{Z_1}\right|,\ \left|\frac{Z_1-Z_0}{Z_1+Z_0}\right| \right)
```

Here `Z1` and `Td` are the stretch’s impedance and delay, `Z0` is the target, and `tr` is the full rise time. I compared this with an exact calculation for 25 combinations. It never read low by more than rounding, and read at most 5% high.

## Approaches considered

1. **2D field solver on the board’s real copper (recommended).** It handles solder mask, trace thickness, pairs and nearby pours in one method, and finds missing planes. One cross-section took about 0.3 s in the trial. It cannot describe vias, connectors or bends accurately.
2. **Standard formulas for each net class.** This is quick to build. But each formula covers one ideal shape, and it would use the width you intended instead of the copper that is there.
3. **openEMS on every trace.** It includes vias and bends, but each run is far slower, so it does not suit a whole board. It is better used to check the 2D solver, and later for the paid high-speed links.

The solver would be new code of ours, using the NumPy and SciPy libraries CopperEM already includes. It adds no cost and no new licence.

## How it will be proved

1. **Exact cases:** the stripline, coupled stripline and coax cases above, within 0.5%, on every change to the code.
2. **openEMS:** a trace and a pair with real thickness and solder mask, within 2%. No exact formula covers those.
3. **Delay and matching:** small test boards with paths worked out by hand, including branches, arcs, vias and series parts.
4. **Kria board:** every net in its two controlled classes, with run time recorded.
5. **One measured board:** an impedance test coupon report from a fab, or your own measurement. Until then the documentation says the method is checked by calculation only.

## Room for the paid part

The free part saves two things in a documented format: the electrical values of each cross-section, and the path of each net. IBIS models, reflections, eye diagrams, crosstalk and S-parameters can start from those files, in the separate private code. The free checks have no accuracy limit and no locked settings.

## Build order

1. Solver, solder mask reading and the exact cases
2. Net paths, plane check, delay and matching
3. Project file, sign-off rules and report
4. Signal integrity tab
5. openEMS comparison, Kria example and documentation

Projects with signal integrity settings are saved as a new file version, so an older CopperEM refuses them instead of dropping the settings. Other projects do not change.

## Not in the first version

- Accurate via, connector and bend models
- Loss along the trace
- Reading KiCad’s custom length and skew rules
- Cross-hatched planes and flex boards

## Choices to check

1. The verdict uses the calculated value. Fab variation gives a warning, not a fail.
2. A broken plane holds sign-off until you fix it or accept it with a reason.
3. Short stretches are excused only when you enter a rise time.
4. Targets, tolerances and matching limits always come from you.
5. Neighbouring signals give a warning only, because crosstalk belongs to the paid part.

## Changed while building (2026-12-31)

- Solder mask without a dielectric constant in the board file: 3.3, not 3.5. KiCad's own default is 3.3, and KiCad leaves the value out of the file only when it is that.
- The plane check looks at each hole as a whole, with the plane that carries the trace on each side of it. A hole is harmless only when one connected piece of the same plane carries the trace past it. Sampling point by point missed splits crossed at an angle.
- An accepted broken plane keeps its length: a longer one asks again.
- More cases hold the sign-off: a missing or stale zone fill of any net, a dielectric without a constant in the file, another signal between a trace and its plane, a pair with one half over the other, a group whose receiver is not reached.
- Trace width: the net's own pours, teardrops and parallel tracks count.
- Via tails and branches shorter than 1.5 mm are listed with the path but are no finding.
