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
foreach ($f in $app, $engine, (Join-Path $dir 'copperem-kicad.exe'), (Join-Path $dir 'THIRD_PARTY_NOTICES.txt'), (Join-Path $dir 'LICENSE.txt')) {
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

& $engine selftest
if ($LASTEXITCODE -ne 0) { throw 'the engine self-test failed' }
'smoke: engine self-test passed'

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
  while ((Test-Path $engine) -and (Get-Date) -lt $deadline) { Start-Sleep 1 }
}
if (Test-Path $engine) { throw 'the uninstaller left the engine behind' }
'smoke: uninstalled'
