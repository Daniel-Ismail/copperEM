# Packs the Microsoft Store package (MSIX) from the portable zip, so it holds the same files as the installers.
#
#   tools\release\msix_windows.ps1 <CopperEM_*_x64-portable.zip> <CopperEM_*_x64-store.msix>
#
# The package is not signed: the Store signs it after certification. Its identity is in app/src-tauri/windows/store.json
# and must be the one Partner Center shows for the reserved name (docs/microsoft-store.md).
param([Parameter(Mandatory)][string]$Portable, [Parameter(Mandatory)][string]$Msix)
$ErrorActionPreference = 'Stop'
$zip = (Resolve-Path $Portable).Path
$out = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Msix)
$tauri = (Resolve-Path (Join-Path $PSScriptRoot '..\..\app\src-tauri')).Path
$id = Get-Content (Join-Path $tauri 'windows\store.json') -Raw | ConvertFrom-Json

# The Store refuses a version that starts with 0 and keeps the fourth number for itself. So the Store's major number is ours
# plus one (0.1.0 is 1.1.0.0, 1.0.0 is 2.0.0.0): the order of versions stays right when 1.0.0 follows 0.x.
$v = [version](Get-Content (Join-Path $tauri 'tauri.conf.json') -Raw | ConvertFrom-Json).version
$version = "$($v.Major + 1).$($v.Minor).$($v.Build).0"

$makeappx = Get-Item "${env:ProgramFiles(x86)}\Windows Kits\10\bin\10.*\x64\makeappx.exe" |
  Sort-Object { [version]$_.Directory.Parent.Name } | Select-Object -Last 1
if (-not $makeappx) { throw 'makeappx.exe not found: install the Windows SDK' }

$work = Join-Path ([IO.Path]::GetTempPath()) "copperem-msix-$PID"
try {
  Expand-Archive $zip $work
  $root = Join-Path $work 'CopperEM'
  Remove-Item (Join-Path $root 'README.txt') # about the portable version
  New-Item -ItemType Directory (Join-Path $root 'icons') | Out-Null
  foreach ($icon in 'StoreLogo.png', 'Square150x150Logo.png', 'Square44x44Logo.png') {
    Copy-Item (Join-Path $tauri "icons\$icon") (Join-Path $root 'icons')
  }
  $xml = Get-Content (Join-Path $tauri 'windows\AppxManifest.xml') -Raw
  $values = @{ NAME = $id.identityName; PUBLISHER = $id.publisher; PUBLISHER_DISPLAY_NAME = $id.publisherDisplayName; VERSION = $version }
  foreach ($key in $values.Keys) { $xml = $xml.Replace("@$key@", [Security.SecurityElement]::Escape($values[$key])) }
  [IO.File]::WriteAllText((Join-Path $root 'AppxManifest.xml'), $xml)
  New-Item -ItemType Directory -Force (Split-Path $out) | Out-Null
  & $makeappx.FullName pack /o /d $root /p $out | Select-Object -Last 5
  if ($LASTEXITCODE -ne 0) { throw "makeappx ended with code $LASTEXITCODE" }
  "store package: $out, version $version, $([math]::Round((Get-Item $out).Length / 1MB, 1)) MB"
}
finally { Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue }
