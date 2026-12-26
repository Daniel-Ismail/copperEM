# Installs the Store package and checks what differs from a normal installation: the engine runs inside the package, and the
# KiCad plugin, whose launcher runs outside it, still reaches the app. Then uninstalls it. For a throwaway machine only (a CI
# runner): it makes the machine trust a test certificate and writes a KiCad plugin folder into Documents.
#
#   tools\release\smoke_msix.ps1 <CopperEM_*_x64-store.msix>
param([Parameter(Mandatory)][string]$Msix)
$ErrorActionPreference = 'Stop'
if ($env:CI -ne 'true') { throw 'this script changes the machine it runs on: only for CI' }

function WaitFor([string]$what, [int]$seconds, [scriptblock]$test) {
  $deadline = (Get-Date).AddSeconds($seconds)
  while (-not (& $test)) { if ((Get-Date) -gt $deadline) { throw "timed out: $what" }; Start-Sleep 1 }
}
function InPackage([string]$name) { @(Get-CimInstance Win32_Process -Filter "Name = '$name'" | Where-Object { $_.ExecutablePath -like "$dir\*" }) }
function Page([string]$what, [string]$argument = '') {
  $r = & node (Join-Path $PSScriptRoot 'smoke_page.mjs') $what $argument
  if ($LASTEXITCODE -ne 0) {
    Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'copperem|emsolver|webview2' } |
      Format-List ProcessId, ParentProcessId, Name, ExecutablePath, CommandLine | Out-String -Width 1000 | Out-Host
    throw "smoke_page.mjs $what failed"
  }
  $r
}

# Microsoft's own pre-submission check. Its one optional finding is about Windows in S mode: CopperEM starts its engine.
$kit = "${env:ProgramFiles(x86)}\Windows Kits\10\App Certification Kit\appcert.exe"
$report = Join-Path ([IO.Path]::GetTempPath()) 'copperem-certification.xml'
& $kit reset | Out-Null
& $kit test -appxpackagepath (Resolve-Path $Msix).Path -reportoutputpath $report | Select-Object -Last 1
$result = ([xml](Get-Content $report -Raw)).REPORT
foreach ($test in $result.SelectNodes('//TEST')) {
  if ($test.RESULT.InnerText -eq 'PASS') { continue }
  "  $($test.RESULT.InnerText) (optional: $($test.OPTIONAL)): $($test.NAME)"
  $test.SelectNodes('.//MESSAGE') | Select-Object -First 10 | ForEach-Object { "    $($_.TEXT)" }
}
if ($result.OVERALL_RESULT -ne 'PASS') { throw "the Windows App Certification Kit says $($result.OVERALL_RESULT)" }
'smoke: the Windows App Certification Kit passes the package'

# Windows installs only signed packages: sign a copy with a certificate made here, as the Store does with its own.
$work = New-Item -ItemType Directory (Join-Path $env:USERPROFILE 'copperem-msix-smoke')
$file = Join-Path $work 'CopperEM.msix'
Copy-Item (Resolve-Path $Msix).Path $file
Add-Type -AssemblyName System.IO.Compression.FileSystem
$z = [IO.Compression.ZipFile]::OpenRead($file)
$reader = [IO.StreamReader]::new($z.GetEntry('AppxManifest.xml').Open())
$identity = ([xml]$reader.ReadToEnd()).Package.Identity
$reader.Dispose(); $z.Dispose()
$cert = New-SelfSignedCertificate -Type Custom -Subject $identity.Publisher -KeyUsage DigitalSignature -CertStoreLocation Cert:\CurrentUser\My `
  -TextExtension '2.5.29.37={text}1.3.6.1.5.5.7.3.3', '2.5.29.19={text}'
$cer = Join-Path $work 'test.cer'
Export-Certificate -Cert $cert -FilePath $cer | Out-Null
Import-Certificate $cer -CertStoreLocation Cert:\LocalMachine\TrustedPeople | Out-Null
$signtool = Get-Item "${env:ProgramFiles(x86)}\Windows Kits\10\bin\10.*\x64\signtool.exe" |
  Sort-Object { [version]$_.Directory.Parent.Name } | Select-Object -Last 1
& $signtool.FullName sign /fd SHA256 /sha1 $cert.Thumbprint $file
if ($LASTEXITCODE -ne 0) { throw 'signing failed' }
Add-AppxPackage $file
$package = Get-AppxPackage $identity.Name
$dir = $package.InstallLocation
$family = $package.PackageFamilyName
"smoke: installed $($package.PackageFullName)"

# The solver libraries load and compute inside the package. The command has no exit code of its own, so it writes one.
$log = Join-Path $work 'selftest.txt'
$cmd = Join-Path $work 'selftest.cmd'
Set-Content $cmd "@`"$dir\engine\emsolver.exe`" selftest > `"$log`" 2>&1`r`n@>> `"$log`" echo exit code %errorlevel%"
Invoke-CommandInDesktopPackage -PackageFamilyName $family -AppId CopperEM -Command cmd.exe -Args "/c `"$cmd`""
WaitFor 'the engine self-test' 120 { (Test-Path $log) -and ((Get-Content $log -Raw) -match 'exit code \d') }
Get-Content $log | Out-Host
if ((Get-Content $log -Raw) -notmatch 'exit code 0\b') { throw 'the engine self-test failed inside the package' }
'smoke: engine self-test passed inside the package'
if (-not (Get-Content $log -Raw).Contains('"openems": {"ok": true}')) { throw 'the engine did not find the openEMS in the package' }
'smoke: the built-in openEMS ran a simulation inside the package'

# Start it as the KiCad launcher will. The debugging port lets smoke_page.mjs read the window and press its buttons.
# By policy: the environment variable for this did not reach the packaged app.
$policy = 'HKLM:\Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments'
New-Item $policy -Force | Out-Null
Set-ItemProperty $policy 'CopperEM.exe' '--remote-debugging-port=9333 --remote-allow-origins=*'
$alias = Join-Path $env:LOCALAPPDATA "Microsoft\WindowsApps\$family\copperem.exe"
Start-Process $alias
Page 'wait' 'Ready · engine'
if ((InPackage 'emsolver.exe').Count -eq 0) { throw 'the engine does not run from the package' }
'smoke: the app runs with its engine'

$kicad = Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'KiCad\10.0\plugins\dev.copperem.kicad'
Page 'invoke' 'kicad_plugin_install'
$launch = Get-Content (Join-Path $kicad 'launch.json') -Raw | ConvertFrom-Json
if ($launch.app -ne $alias) { throw "launch.json starts $($launch.app), not $alias" }
'smoke: the KiCad plugin is installed'

# KiCad's button, without KiCad: the launcher gets a socket nobody listens on. A hand-off that arrives is read and deleted at
# once, and the app then runs a link process for that socket. KiCad starts the launcher in the plugin folder, so this does too.
function HandOff([string]$state) {
  $env:KICAD_API_SOCKET = 'ipc://copperem-smoke-nobody-listens'
  $env:KICAD_API_TOKEN = 'smoke-token'
  $p = Start-Process (Join-Path $kicad 'copperem-kicad.exe') -WorkingDirectory $kicad -NoNewWindow -Wait -PassThru
  Remove-Item Env:KICAD_API_SOCKET, Env:KICAD_API_TOKEN
  if ($p.ExitCode -ne 0) { throw "the launcher ended with code $($p.ExitCode)" }
  WaitFor "the hand-off file is read ($state)" 60 { -not (Get-ChildItem $launch.handoff_dir -Filter 'kicad-*.json') }
  Page 'link'
  if ((InPackage 'CopperEM.exe').Count -ne 1) { throw "expected one CopperEM ($state)" }
  "smoke: a hand-off from KiCad arrives ($state)"
}
function StopApp {
  InPackage 'CopperEM.exe' | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
  WaitFor 'the engine ends with the app' 20 { (InPackage 'emsolver.exe').Count -eq 0 }
}
HandOff 'CopperEM is open'
StopApp
'smoke: the engine ended with the app'
HandOff 'KiCad starts CopperEM'

Page 'invoke' 'kicad_plugin_remove'
if (Test-Path $kicad) { throw 'the KiCad plugin was not removed' }
StopApp
Remove-AppxPackage $package.PackageFullName
if (Get-AppxPackage $identity.Name) { throw 'the package is still installed' }
if (Test-Path (Join-Path $env:LOCALAPPDATA "Packages\$family\LocalState")) { throw 'uninstalling left data behind' }
'smoke: uninstalled'
