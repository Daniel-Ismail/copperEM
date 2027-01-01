# Kria K26 devboard: a real test design

[Antmicro's open-source Kria K26 devboard](https://github.com/antmicro/kria-k26-devboard) (commit
`9ead4dfc5b29fa9308206ccdfe013dd8f6d93b67`, rev 1.2.5, Apache-2.0, see [NOTICE.md](NOTICE.md)). It is the carrier board for
the AMD Kria K26 SOM: 8 copper layers (35/18/18/18/18/18/18/35 µm), 804 nets, 660 footprints, 20 447 tracks, 1901 vias
and 110 filled zones, saved by KiCad 7.

The synthetic demo (`examples/demo`) proves the solvers against closed-form answers. This board proves the tool on what
users really open: an older file format, a large 8-layer geometry, library-style part values (`C_100n_0402`), regulators
no name rule knows (AP62301), hierarchical net names and a designer's own net classes.

## Use

```bash
python examples/kria-k26/unpack.py                                   # once: writes the 52 MB .kicad_pcb (git-ignored)
emsolver run examples/kria-k26/kria-k26.project.toml -o out/kria     # three rails, reports in out/kria
```

Signals (`kria-k26-signals.project.toml`): impedance of its 100 Ω and USB 2.0 pairs, and matching of its Ethernet and USB buses, about
two minutes. The tolerances, the 90 Ω and the matching limits are assumptions of the example, so nothing in it is confirmed or signed
off. The buses match within 21 ps. The `Clocks_100Ohm` pairs calculate to about 100 Ω on F.Cu and about 120 Ω on the inner layers, with the
stackup in the board file.

In the app: `npm run dev`, then open `http://localhost:5173/?project=/abs/path/to/examples/kria-k26/kria-k26.project.toml`.

The board is stored zstd-compressed (7 MB). `unpack.py` writes the plain `.kicad_pcb` the project names and checks its
SHA-256 (`9af35d1d…`, also the board id the engine gives it). The app treats every `.zst` board as a live KiCad
snapshot, which is never signed off, so the project does not name the compressed file.

## Rails

| Rail | V | Source | Return source | Loads (estimates) | DC budget | Z_target |
|---|---|---|---|---|---|---|
| SOM_5V0 | 5.0 | R161 (0R from the 5 V buck) | U48 | J_SOM240_1 (SOM connector) 3.0 A | 2 % | 66.7 mΩ to 50 MHz |
| PS_3V3 | 3.3 | R162 | U49 | U17 (USB7016 hub) 0.3 A, J12 (M.2 key E) 1.0 A | 3 % | 165 mΩ to 100 MHz |
| PS_1V2 | 1.2 | R156 | U52 | U17 core 0.5 A | 3 % | 120 mΩ to 100 MHz |

The load currents are engineering estimates for a test design, not measurements. Decap ESR, ESL and DC-bias derating
and the VRM model are the engine's defaults (unconfirmed), so no rail is signed off. `computed_mount_l` is on: each
decap's mounting loop inductance comes from its pads and vias. Every rail is fed through a 0R link, which has no GND
pad, so `return_source` names the buck regulator behind it. `gnd_in_budget` is on: the GND rise above that regulator's
pads counts in the drop budget.

## Reference run

Engine 0.1.2, 2026-12-27, Linux x86-64, Python 3.13, 4 cores:

```
SOM_5V0  DC   worst drop 43.9 mV at J_SOM240_1 (band 39.9 mV to 48.7 mV), budget 100.0 mV: PASS; with GND rise 46.1 mV at J_SOM240_1  [converged, delta 0.6 %]
         PDN  FAIL: |Z| = 75.10 mOhm at 50 MHz exceeds Z_target 66.67 mOhm; first plane mode 398 MHz
PS_3V3  DC   worst drop 16.2 mV at J12 (band 14.7 mV to 18.0 mV), budget 99.0 mV: PASS; with GND rise 17.9 mV at J12  [converged, delta 0.8 %]
        PDN  NOT SIGNED OFF: |Z| <= 165.00 mOhm up to 100 MHz; first plane mode 192 MHz
PS_1V2  DC   worst drop 11.3 mV at U17 (band 10.3 mV to 12.6 mV), budget 36.0 mV: PASS; with GND rise 12.4 mV at U17  [converged, delta 0.1 %]
        PDN  FAIL: |Z| = 229.97 mOhm at 100 MHz exceeds Z_target 120.00 mOhm; first plane mode 597 MHz
```

SOM_5V0's GND return did not converge in that engine: its worst rise still changes by 4.4 % at the last refinement
(limit 2 %). The fine-grid check added since finds the change to come from the pads of U48, and 0.8 % left with finer
cells there, so the return now counts as converged, with a caution that says so. The rise itself is unchanged.
Since gaps narrower than a cell keep the copper apart (`dc/pieces.py`), SOM_5V0's drop reads 44.0 mV instead of 43.9 mV
(cells an eighth as large give 44.0 mV); the other two rails change by less than 0.1 %, and 0.5 % is left in that check.

Exit code 1: SOM_5V0's and PS_1V2's PDN fail their targets with default decap and VRM models. PS_3V3's |Z| is within
its target, and its PDN line reads NOT SIGNED OFF (as its report does): its decap and VRM models and its net class are
unconfirmed, and its result carries UNVALIDATED notes. Every rail runs on the
2D plane model: each regulator link is a node of the F.Cu rail plate it is soldered to, and every decap is a port,
through its own vias or through the copper paths outside the plates, including the three with vias on one net and
only off-plate copper on the other (J_SOM240_1, C46, C56). J_SOM240_1's rail pads join their plate through thermal
spokes drawn as 0.2 mm tracks, a form the 2D model reads low. The run flags it by that copper (it flags spokes stored
in a zone's fill too, by the zone's pad connection or the plate copper round the pad): it carries a caution, and
SOM_5V0 would not be signed off on it even if its checks passed.
[docs/kria-k26-plane-model.md](../../docs/kria-k26-plane-model.md) compares each rail with the legacy model and lists
the limits that touch it. The full numbers are locked in `engine/tests/data/kria_k26_reference.json`.

## The whole power tree

`kria-k26-power-tree.project.toml` has all nine buck converters in one power tree with one shared ground:

```bash
emsolver run examples/kria-k26/kria-k26-power-tree.project.toml -o out/kria-tree
```

The converters, their feedback points and the 0R links were read from the board (`tree.detect`). These values are
**assumed**, because no board file holds them: 85 to 95 % efficiency, 12 V at J11, 40 mΩ for the ideal diode U58 (LTC4358,
its largest on-resistance at 5 A), 0.5 mΩ for the 0R parts, and every load current. The parts listed under `ignored` have no current entered.

What it shows: PS_1V2's ground rise at U17 is about 1.7 mV with only the three rails above on the shared ground, and 1.1 mV
when that rail is solved alone. The return currents of the other rails lift the same copper.

## Tests on this board

- `engine/tests/test_kria_k26.py` (default suite, about 2.5 min): parse counts and stackup, classification, decap
  detection, the reference solve of every rail, every regulator and decap in the plane model, computed mounting L,
  the GND return with and without its return source, and what the app asks the engine on open (project.open, board.geometry of all 8 layers under
  80 MB, 3D scene and plane map per rail). Its timing check, each path island and bridge built in under 5 s
  (`test_island_build_time`), is marked `perf`: the default suite deselects it and the CI perf job
  (`python -m pytest -m perf`) runs it.
- `engine/tests/test_kria_kicad.py` (`-m kicad`, real KiCad 10.0.9 in Docker): KiCad 10 opens the KiCad 7 board, the
  live snapshot is the same board as the file (nets, items, uuids, fills) and solves to the same DC drop within 0.1 %,
  net classes and stackup read from KiCad, decaps selected in KiCad by uuid.
- `app/e2e/kria.spec.ts` (Playwright, real app and engine): open, draw all 8 layers, run all, the same DC drop and decap
  groups as the reference, no console errors, screenshots in `app/test-results/kria/`.
- `engine/tests/test_kria_tree.py` (about 1.5 min) and `app/e2e/power-tree.spec.ts`: the power tree read from the board, then
  the three rails solved on one ground, by the engine and in the app.

After a deliberate change of the physics: `EMSOLVER_REGEN_KRIA=1 python -m pytest engine/tests/test_kria_k26.py -k
reference`, then review the diff of the reference.
