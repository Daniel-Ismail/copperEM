# Packs the portable Windows version: a zip with one folder that runs from where it is extracted.
#
#   tools\release\portable_windows.ps1 <CopperEM_*.msi> <CopperEM_*_x64-portable.zip>
#
# The files come out of the finished .msi (an administrative install only unpacks it), so the portable version holds exactly
# what the installer installs, and a file added to the bundle later cannot be forgotten here.
param([Parameter(Mandatory)][string]$Msi, [Parameter(Mandatory)][string]$Zip)
$ErrorActionPreference = 'Stop'
$msiPath = (Resolve-Path $Msi).Path
$zipPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Zip)
$work = Join-Path ([IO.Path]::GetTempPath()) "copperem-portable-$PID"
$unpacked = Join-Path $work 'msi'
$root = Join-Path $work 'CopperEM'
New-Item -ItemType Directory $unpacked | Out-Null
try {
  $p = Start-Process msiexec.exe -ArgumentList "/a `"$msiPath`" /qn TARGETDIR=`"$unpacked`"" -Wait -PassThru
  if ($p.ExitCode -ne 0) { throw "msiexec /a ended with code $($p.ExitCode)" }
  $app = @(Get-ChildItem $unpacked -Recurse -Filter 'em-solver-app.exe')
  if ($app.Count -ne 1) { throw "expected one em-solver-app.exe in the .msi, found $($app.Count)" }
  Move-Item $app[0].Directory.FullName $root
  # Without a Start menu entry, people start the file itself: give it the name they look for.
  Rename-Item (Join-Path $root 'em-solver-app.exe') 'CopperEM.exe'
  Copy-Item (Join-Path $PSScriptRoot 'portable-readme.txt') (Join-Path $root 'README.txt')
  foreach ($f in 'engine\emsolver.exe', 'openems\openEMS.exe', 'openems\COPYING.txt', 'copperem-kicad.exe', 'kicad-plugin\plugin.json', 'LICENSE.txt', 'THIRD_PARTY_NOTICES.txt') {
    if (-not (Test-Path (Join-Path $root $f))) { throw "$f is not in the .msi" }
  }
  New-Item -ItemType Directory -Force (Split-Path $zipPath) | Out-Null
  if (Test-Path $zipPath) { Remove-Item $zipPath }
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  [IO.Compression.ZipFile]::CreateFromDirectory($root, $zipPath, [IO.Compression.CompressionLevel]::Optimal, $true)
  "portable: $zipPath, $([math]::Round((Get-Item $zipPath).Length / 1MB, 1)) MB"
}
finally { Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue }
