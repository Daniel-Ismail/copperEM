# signals.json

The data behind the signal integrity report: every cross-section with its values per metre, and every net's path. `emsolver run`
writes it as `signals.json`, the app as `<report>.signals.json`. Another tool can build a circuit model of each signal from it.

Units: mm, ps, ohm, and µm inside `sections`. In `sections` z grows downwards from the top of the board.

| Key | Meaning |
|---|---|
| `format` | 1. A change that breaks a reader raises it |
| `engine`, `board`, `sha256` | engine version, board file name, SHA-256 of the board text |
| `signed` | true when every check passes |
| `layers` | copper layers from the top; a piece names its layer by its place here |
| `references` | the nets taken as planes |
| `layer_delay_ps_mm` | mean delay per mm of the calculated traces on each layer |
| `sections` | `[{signals, refs, slabs, coats, z0, eps_eff, c_pf_m, l_nh_m, delta, converged}]`, below |
| `fields`, `nets` | `nets: [{net, signal, pieces}]`; every piece is a row in the order of `fields` |
| `paths` | `[{nets, ends, unreached, breaks}]`, one per signal; a pair is one signal |
| `checks` | the verdict of each target member (`kind` `impedance`) and matching group (`match`) |
| `findings`, `warnings` | as in `dc.result` ([rpc.md](rpc.md)) |
| `accepted`, `unused_accepted` | broken planes accepted with a reason; accepted places without a break any more |

**A piece** is a straight bit of a track along which the cross-section does not change:

`x0, y0, x1, y1, width, layer, z, z_diff, delay_ps, section, own, flags`

- `z`: impedance to the planes, the other half of a pair floating out of the way (`null` in a pad). `z_diff`: of the pair here, or `null`.
- `delay_ps`: of this piece. `section`: index into `sections`, -1 for none. `own`: which of the section's `signals` this net is.
- `flags`: 1 in a pad or the clearance round the net's own via, 2 beside its partner, 4 without a reference plane.

**A section**: `signals` and `refs` are rectangles `[x0, z0, x1, z1]` in µm; a plane that covers the whole width is a line
(`z0 = z1`), as no field passes it. `slabs`: `[z0, z1, εr]`. `coats` (solder mask): `[z, thickness, εr, up]`. `c_pf_m` and `l_nh_m` are the
Maxwell capacitance and the inductance matrix of the signals with every reference at 0 V, in pF/m and nH/m (lossless, no field inside
the copper). `z0`, `eps_eff`: of each signal alone. `delta`: largest change of an impedance between the last two meshes.

**An end** of a path: `start` and `end` (`U1.5`), `delay_ps`, `length_mm`, `package_ps` (pad to die, from KiCad), `vias_mm`, `by_layer_mm`, `steps` in
order (`{kind, net, layer, layer2?, ref?, length_mm, width_mm, edge}`: track, via, series part) and `stubs` (branches off the path, not counted in the
delay). `unreached`: pins without a path, and why.

**A check**: `status` is `pass`, `warn` (passes with a warning), `fail` or `held` (not signed off: `held` says why). `passed` compares the
calculated values alone. Impedance: `z_min`, `z_max`, `z_mean` (by length), `out` (each stretch outside, with the reflection `rho` it can
cause when a rise time is set), `skew_ps`. Match: `spread` in `unit`, and `rows` with each signal's `off`.
