CopperEM checks the power integrity of KiCad boards: DC IR drop and PDN impedance, with a sign-off report for each rail.

**This is an early version.** Check results that matter against a measurement or another tool before you rely on them. The report
says `NOT SIGNED OFF`, with the reason, whenever a result is not validated.

### New in 0.1.1

- **Portable Windows version**: extract a zip and start CopperEM, without installing.
- **Fixed**: when KiCad had started CopperEM on Windows, *Tools > Install* and *Remove KiCad plugin* failed because the plugin's
  folder was in use. After updating, start CopperEM from the Start menu once and choose *Tools > Install KiCad plugin…*.
- The Windows installers no longer download anything. CopperEM needs Microsoft's WebView2, which Windows 11 and most Windows 10
  PCs have; when it is missing, CopperEM says so and shows the download link.
- Windows now shows the publisher as Daniel Ismail. If you installed 0.1.0 into a folder of your own, uninstall it first.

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
