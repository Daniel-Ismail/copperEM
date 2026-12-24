param($kind)
$ErrorActionPreference = 'Stop'
Get-ChildItem dist -Recurse -File | ForEach-Object { "$($_.Name) $([math]::Round($_.Length/1MB,1)) MB" }
gh release download v0.1.0 -p "*.$kind" -D old
$old = (Get-Item "old\*.$kind").FullName; $new = (Get-ChildItem dist -Recurse -Filter "*.$kind").FullName
if ($kind -eq 'exe') { Start-Process $old '/S' -Wait } else { Start-Process msiexec.exe "/i `"$old`" /qn" -Wait }
function Keys { Get-ChildItem HKCU:\Software, HKLM:\Software -ErrorAction SilentlyContinue | Where-Object { $_.PSChildName -match 'CopperEM|Daniel' } | ForEach-Object { $_.Name; Get-ChildItem $_.PSPath -Recurse | ForEach-Object { "   $($_.Name): $($_.Property -join ',')" } } }
"--- 0.1.0"; Keys
./tools/release/smoke_windows.ps1 $new
"--- after"; Keys
Get-ChildItem $env:LOCALAPPDATA | Where-Object Name -match 'copper' | ForEach-Object FullName
