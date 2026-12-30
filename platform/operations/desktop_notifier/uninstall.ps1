$ErrorActionPreference = "SilentlyContinue"

$targetDir = Join-Path $env:LOCALAPPDATA "BumjinITAMNotifier"
$startupDir = [Environment]::GetFolderPath("Startup")
$shortcutPath = Join-Path $startupDir "BumjinITAMNotifier.lnk"

$procs = Get-CimInstance Win32_Process | Where-Object {
    $_.CommandLine -and ($_.CommandLine -like "*BumjinITAMNotifier\notifier.ps1*")
}
foreach ($p in $procs) {
    Stop-Process -Id $p.ProcessId -Force
}
Start-Sleep -Milliseconds 300

if (Test-Path $shortcutPath) {
    Remove-Item -Path $shortcutPath -Force
}
if (Test-Path $targetDir) {
    Remove-Item -Path $targetDir -Recurse -Force
}

Write-Host ""
Write-Host "범진 IT PC 알림 앱이 제거되었습니다." -ForegroundColor Yellow
Start-Sleep -Seconds 2
