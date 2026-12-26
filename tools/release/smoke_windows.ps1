# Installs a Windows installer silently (or extracts the portable zip), runs the engine's self-test and the app (which must
# start its engine and keep both running), then uninstalls it. For a throwaway machine (a CI runner).
#
#   tools\release\smoke_windows.ps1 <CopperEM_*-setup.exe | CopperEM_*.msi | CopperEM_*_x64-portable.zip>
param([Parameter(Mandatory)][string]$Installer)
$ErrorActionPreference = 'Stop'
$file = (Resolve-Path $Installer).Path
$msi = $file.EndsWith('.msi')
$zip = $file.EndsWith('.zip')

function Run([string]$exe, [string]$arguments) {
  $p = Start-Process -FilePath $exe -ArgumentList $arguments -Wait -PassThru
  if ($p.ExitCode -ne 0) { throw "$exe $arguments ended with code $($p.ExitCode)" }
}
function EngineProcess([string]$engine) { Get-Process -Name emsolver -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $engine } }

if ($msi) { Run 'msiexec.exe' "/i `"$file`" /qn /norestart"; $dir = Join-Path $env:ProgramFiles 'CopperEM' }
elseif ($zip) {
  # A path with a space and a non-ASCII letter, as in a user's own folder. Not in TEMP: that is a short 8.3 path on the
  # runners, which would not match the process's path below.
  $parent = Join-Path $env:USERPROFILE "copperem smoke $([char]0xE9)"
  Expand-Archive $file $parent
  $dir = Join-Path $parent 'CopperEM'
}
else { Run $file '/S'; $dir = Join-Path $env:LOCALAPPDATA 'CopperEM' }
$app = Join-Path $dir $(if ($zip) { 'CopperEM.exe' } else { 'em-solver-app.exe' })
$engine = Join-Path $dir 'engine\emsolver.exe'
foreach ($f in $app, $engine, (Join-Path $dir 'copperem-kicad.exe'), (Join-Path $dir 'THIRD_PARTY_NOTICES.txt'), (Join-Path $dir 'LICENSE.txt'), (Join-Path $dir 'openems\COPYING.txt')) {
  if (-not (Test-Path $f)) { Get-ChildItem $dir -ErrorAction SilentlyContinue | Out-Host; throw "$f was not installed" }
}

if (-not $msi -and -not $zip) {
  # An update must not keep files of the old engine (windows/hooks.nsh).
  $stale = Join-Path $dir 'engine\_internal\stale-from-an-old-version.dll'
  Set-Content $stale 'x'
  Run $file '/S'
  if (Test-Path $stale) { throw 'installing over the old version kept a file of the old engine' }
  'smoke: an update replaces the whole engine'
}

# What Windows shows in Settings > Apps, and the Start menu entry: Store certification looks for both.
function Entry { @(Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*', 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' -ErrorAction SilentlyContinue |
  Where-Object { $_.PSObject.Properties['DisplayName'] -and $_.DisplayName -eq 'CopperEM' }) }
function Shortcuts { @(Get-ChildItem "$env:APPDATA\Microsoft\Windows\Start Menu", "$env:ProgramData\Microsoft\Windows\Start Menu" -Recurse -Filter 'CopperEM*.lnk') }
if (-not $zip) {
  $conf = Get-Content (Join-Path $PSScriptRoot '..\..\app\src-tauri\tauri.conf.json') -Raw | ConvertFrom-Json
  $entry = Entry
  if ($entry.Count -ne 1) { throw "expected one entry in Settings > Apps, found $($entry.Count)" }
  if ($entry[0].DisplayVersion -ne $conf.version) { throw "Settings > Apps shows version $($entry[0].DisplayVersion)" }
  if ($entry[0].Publisher -ne $conf.bundle.publisher) { throw "Settings > Apps shows publisher $($entry[0].Publisher)" }
  if (-not $entry[0].UninstallString) { throw 'Settings > Apps has no uninstall command' }
  if (-not (Shortcuts)) { throw 'no Start menu entry' }
  "smoke: Settings > Apps shows CopperEM $($entry[0].DisplayVersion) by $($entry[0].Publisher), and the Start menu has it"
}

$selftest = (& $engine selftest) -join "`n"
$selftest
if ($LASTEXITCODE -ne 0) { throw 'the engine self-test failed' }
'smoke: engine self-test passed'
# The self-test runs a small field simulation with the openEMS that was installed with CopperEM, and leaves it out if there is none.
if (-not $selftest.Contains('"openems": {"ok": true}')) { throw 'the engine did not find the openEMS installed with it' }
'smoke: the built-in openEMS ran a simulation'

$p = Start-Process -FilePath $app -PassThru
$deadline = (Get-Date).AddSeconds(90)
while (-not (EngineProcess $engine)) {
  if ($p.HasExited) { throw "the app ended with code $($p.ExitCode)" }
  if ((Get-Date) -gt $deadline) { throw 'the app did not start its engine within 90 s' }
  Start-Sleep 1
}
Start-Sleep 10
if ($p.HasExited -or -not (EngineProcess $engine)) { throw 'the app or its engine ended within 10 s' }
'smoke: the app runs with its engine'
Stop-Process -Id $p.Id -Force
$deadline = (Get-Date).AddSeconds(20)
while (EngineProcess $engine) { if ((Get-Date) -gt $deadline) { throw 'the engine outlived the app' }; Start-Sleep 1 }
'smoke: the engine ended with the app'

if ($msi) { Run 'msiexec.exe' "/x `"$file`" /qn /norestart" }
elseif ($zip) {
  # nothing holds the folder once the app has ended: deleting it is the uninstall
  Remove-Item $parent -Recurse -Force
}
else {
  Run (Join-Path $dir 'uninstall.exe') '/S'
  # the NSIS uninstaller continues in a copy of itself
  $deadline = (Get-Date).AddSeconds(60)
  while ((Test-Path $dir) -and (Get-Date) -lt $deadline) { Start-Sleep 1 }
}
if (Test-Path $dir) { Get-ChildItem $dir -Recurse | Out-Host; throw "the uninstaller left $dir behind" }
if (-not $zip -and ((Entry) -or (Shortcuts))) { throw 'the uninstaller left its entry in Settings > Apps or the Start menu' }
foreach ($key in 'HKCU:\Software\Daniel Ismail', 'HKLM:\Software\Daniel Ismail', 'HKCU:\Software\CopperEM', 'HKLM:\Software\CopperEM') {
  if (Test-Path $key) { throw "the uninstaller left $key behind" }
}
'smoke: uninstalled'
