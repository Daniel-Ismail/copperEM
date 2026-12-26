CopperEM, portable version for Windows 10 and 11 (64-bit)

START
  1. Extract the whole zip first. CopperEM.exe does not work from inside the zip: it needs the folders next to it.
  2. Start CopperEM.exe.

  This version is not code-signed yet, so Windows may show "Windows protected your PC". Compare the SHA-256 of the zip with
  SHA256SUMS.txt on the release page first (in PowerShell: Get-FileHash <file>), then choose More info and Run anyway.

  CopperEM needs the Microsoft Edge WebView2 Runtime. Windows 11 and most Windows 10 PCs have it. If CopperEM says it is
  missing, install it from https://developer.microsoft.com/microsoft-edge/webview2/

  Nothing else has to be installed for the calculations: openEMS, which the full-wave check runs, is in the folder "openems".

KICAD PLUGIN
  Tools > Install KiCad plugin... remembers where this folder is. If you move or rename the folder, install the plugin again.

UPDATE
  Extract the new version into a new folder and delete the old one. Do not extract over the old version: files of the old
  engine would stay. Then install the KiCad plugin again.

REMOVE
  Choose Tools > Remove KiCad plugin if you installed it, close CopperEM, and delete this folder. CopperEM's window data and
  settings are in %LOCALAPPDATA%\dev.copperem.app, not in this folder; delete that folder too to remove every trace.

LICENCE
  LICENSE.txt. The licences of the software in CopperEM are in THIRD_PARTY_NOTICES.txt.
