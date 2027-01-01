CopperEM checks the power integrity of KiCad boards: DC IR drop and PDN impedance, with a sign-off report for each rail.

**This is an early version.** Check results that matter against a measurement or another tool before you rely on them. The report
says `NOT SIGNED OFF`, with the reason, whenever a result is not validated.

### New in 0.1.3

- **Power tree**: all converters of a board (LDO, buck, boost, buck-boost), the fuses, 0 Ω links and diodes between them, and one
  shared ground, solved together. Open it with *Power tree…* under *Analysis setup*. CopperEM reads the tree from your board;
  you enter what the board does not hold (efficiencies, resistances), check each part and confirm it. Each load is then
  checked at its own worst combination of load currents, because full load everywhere is not always the worst case.
- **Ground drop for buck converters**: a rail that starts at an inductor or a 0 Ω link now takes a *Return source*, the regulator
  whose ground pads take the return current. CopperEM suggests it, and the ground drop can then count in the rail's budget.
  Before, it was left out. For rails set up earlier, fill in *Return source* yourself, or press *Use U1* (your regulator's name)
  in the KiCad window.
- **Set up rails for me… reads the type of converter from the circuit**: buck, boost, 4-switch buck-boost, inverting, SEPIC,
  flyback or LDO. If the board does not show whether a converter is a buck or a boost, it asks instead of guessing. The types
  other than buck are tested on small example circuits, not yet on real boards: check the suggested source.
- **Fixed**: on a boost converter, the input inductor could be suggested as the source of the input supply. If you set up such a
  rail with 0.1.2, check its source.
- **Fixed**: on boards with teardrops, CopperEM took every trace with a teardrop for a copper pour. Such traces were missing
  over the heatmap and could not be clicked there. In the impedance check a teardrop could stand in for a plane, or make a
  capacitor's connection look wider than its trace. If your board has teardrops, run its impedance checks again.
- **Fixed**: a routing layer with some ground poured on it was listed as `GND`. Now only a ground plane is.

**Known limits.** Without a power tree, each rail's ground return is solved on its own: current that other rails send through the
same ground is not included, so the real ground drop can be higher; an LDO's whole load current is returned at its ground pin; and
the input rail of a boost converter stays `NOT SIGNED OFF`. The power tree removes these three limits. It covers one supply and
one ground at a time, no negative supplies and no converters in parallel. It does not know an LDO's dropout voltage: compare
the lowest input voltage it shows with the datasheet. It agrees with hand calculations, but it has not been
compared with a measured board yet. A project saved with a power tree cannot be opened by CopperEM 0.1.2 or older.

### Install

| System | File |
|---|---|
| Windows 10 and 11 | `CopperEM_*_x64-setup.exe` (or the `.msi` for managed PCs) |
| Windows, without installing | `CopperEM_*_x64-portable.zip`: extract the whole zip, then start `CopperEM.exe` |
| Ubuntu 22.04+, Debian 12+ | `CopperEM_*_amd64.deb` |
| Other 64-bit Linux | `CopperEM_*_amd64.AppImage` (needs FUSE 2) |

The Windows files are **not code-signed yet**, the portable version included, so Windows may show "Windows
protected your PC". Compare the file's SHA-256 with `SHA256SUMS.txt` first (`Get-FileHash <file>` in PowerShell,
`sha256sum <file>` on Linux), then choose *More info* and *Run anyway*.

For the KiCad 10 plugin, start CopperEM and choose *Tools > Install KiCad plugin…*.

### Licences

CopperEM is free to use, also for commercial work, but may not be resold or redistributed: see `LICENSE.txt`.

*Help > About* lists the third-party software in CopperEM. The `lgpl-sources`, `appimage-sources` and `openems-sources` files are
the source code of the LGPL libraries it uses and of openEMS, which comes with it as a separate program under the GPL; you do
not need them to run CopperEM.
