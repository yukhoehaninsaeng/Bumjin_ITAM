$ErrorActionPreference = "Stop"

$srcDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$targetDir = Join-Path $env:LOCALAPPDATA "BumjinITAMNotifier"
$startupDir = [Environment]::GetFolderPath("Startup")
$shortcutPath = Join-Path $startupDir "BumjinITAMNotifier.lnk"

$configPath = Join-Path $srcDir "config.json"
if (-not (Test-Path $configPath)) {
    throw "config.json 파일을 찾을 수 없습니다. 포털에서 다시 다운로드해 주세요."
}

$procs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
    $_.CommandLine -and ($_.CommandLine -like "*BumjinITAMNotifier\notifier.ps1*")
}
foreach ($p in $procs) {
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
}
Start-Sleep -Milliseconds 400

New-Item -ItemType Directory -Path $targetDir -Force | Out-Null
foreach ($name in @("notifier.ps1", "config.json", "bumjinicon.png", "uninstall.bat", "uninstall.ps1")) {
    $src = Join-Path $srcDir $name
    if (Test-Path $src) {
        Copy-Item -Path $src -Destination (Join-Path $targetDir $name) -Force
    }
}
$oldVbs = Join-Path $targetDir "launch.vbs"
if (Test-Path $oldVbs) {
    Remove-Item -Path $oldVbs -Force -ErrorAction SilentlyContinue
}

# Reset cursor state when installing/re-installing so new user/server starts cleanly
$statePath = Join-Path $targetDir "state.json"
if (Test-Path $statePath) {
    Remove-Item -Path $statePath -Force -ErrorAction SilentlyContinue
}
New-Item -ItemType File -Path (Join-Path $targetDir ".welcome") -Force | Out-Null

$psExe = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$notifierPath = Join-Path $targetDir "notifier.ps1"
$wsh = New-Object -ComObject WScript.Shell
$lnk = $wsh.CreateShortcut($shortcutPath)
$lnk.TargetPath = $psExe
$lnk.Arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -STA -File "' + $notifierPath + '"'
$lnk.WorkingDirectory = $targetDir
$lnk.WindowStyle = 7
$lnk.Description = "Bumjin ITAM Desktop Notifier"
$lnk.Save()

Start-Process -FilePath $psExe -ArgumentList @(
    "-NoProfile",
    "-ExecutionPolicy", "Bypass",
    "-WindowStyle", "Hidden",
    "-STA",
    "-File", $notifierPath
) -WorkingDirectory $targetDir -WindowStyle Hidden

Write-Host ""
Write-Host "==================================================" -ForegroundColor Cyan
Write-Host " 범진 IT PC 알림 앱 설치가 완료되었습니다." -ForegroundColor Green
Write-Host " - 설치 경로: $targetDir"
Write-Host " - 자동 실행: Windows 시작프로그램에 등록됨"
Write-Host " - 트레이(시계 옆 ^)의 'IT' 아이콘에서 제어할 수 있습니다."
Write-Host "==================================================" -ForegroundColor Cyan
Start-Sleep -Seconds 2
