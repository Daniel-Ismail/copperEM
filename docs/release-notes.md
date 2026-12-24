CopperEM checks the power integrity of KiCad boards: DC IR drop and PDN impedance, with a sign-off report for each rail.

**This is an early version.** Check results that matter against a measurement or another tool before you rely on them. The report
says `NOT SIGNED OFF`, with the reason, whenever a result is not validated.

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

*Help > About* lists the third-party software in CopperEM. The `lgpl-sources` and `appimage-sources` files are the source code of
the LGPL libraries it uses; you do not need them to run CopperEM.
