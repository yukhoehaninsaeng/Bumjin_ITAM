param(
    [int]$Port = 1881,
    [switch]$UseSqlite,
    [switch]$ImportLegacy,
    [switch]$NoWorkers,
    [switch]$WithTicketMail,
    [switch]$InstallOnly
)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$venvPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$reqFile = Join-Path $PSScriptRoot 'requirements.txt'
$reqStamp = Join-Path $PSScriptRoot '.venv\.requirements.stamp'

if (-not (Test-Path $venvPython)) {
    Write-Host '[1/6] Creating Python virtual environment...'
    py -m venv .venv
    if ($LASTEXITCODE -ne 0) {
        python -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Python 3.11+ is required.' }
    }
}

$needInstall = -not (Test-Path $reqStamp)
if (-not $needInstall -and (Test-Path $reqFile)) {
    $needInstall = (Get-Item $reqFile).LastWriteTimeUtc -gt (Get-Item $reqStamp).LastWriteTimeUtc
}
if ($needInstall) {
    Write-Host '[2/6] Installing/updating Python packages...'
    & $venvPython -m pip install -r $reqFile
    if ($LASTEXITCODE -ne 0) { throw 'pip install failed.' }
    Set-Content -Path $reqStamp -Value (Get-Date -Format 'o')
} else {
    Write-Host '[2/6] Python packages are up to date.'
}

if ($UseSqlite) {
    $env:ITAM_DEBUG = '1'
    $env:ITAM_DEV_SQLITE = '1'
} else {
    if (-not $env:ITAM_DEBUG) { $env:ITAM_DEBUG = '1' }
}

if (-not $env:DJANGO_SECRET_KEY) {
    $secretKeyFile = Join-Path $PSScriptRoot '.django_secret.key'
    if (-not (Test-Path $secretKeyFile)) {
        & $venvPython -c "import secrets; open(r'$secretKeyFile','w',encoding='utf-8').write(secrets.token_urlsafe(48))"
    }
    $env:DJANGO_SECRET_KEY = (Get-Content $secretKeyFile -Raw).Trim()
}

$settingsKeyFile = Join-Path $PSScriptRoot '.settings.key'
if (-not (Test-Path $settingsKeyFile)) {
    Write-Host '[3/6] Generating settings encryption key (.settings.key)...'
    & $venvPython manage.py init_settings_key
    if ($LASTEXITCODE -ne 0) { throw 'init_settings_key failed.' }
} else {
    Write-Host '[3/6] Using existing .settings.key.'
}
$env:ITAM_SETTINGS_KEY = (Get-Content $settingsKeyFile -Raw).Trim()

Write-Host '[4/6] Running database migrations and collectstatic...'
& $venvPython manage.py migrate --noinput
if ($LASTEXITCODE -ne 0) { throw 'migrate failed.' }
& $venvPython manage.py collectstatic --noinput
if ($LASTEXITCODE -ne 0) { throw 'collectstatic failed.' }

$legacyDir = Join-Path $PSScriptRoot 'data\ldap-legacy'
$legacyMarker = Join-Path $PSScriptRoot 'data\.legacy_imported'
$legacyLeases = Join-Path $legacyDir 'ldap_expiry.csv'
if (($ImportLegacy -or ((Test-Path $legacyLeases) -and -not (Test-Path $legacyMarker))) -and (Test-Path $legacyLeases)) {
    Write-Host '[5/6] Importing legacy VPN CSV/JSON data...'
    $importArgs = @('manage.py', 'import_directory_legacy', '--leases', $legacyLeases, '--apply')
    $hist = Join-Path $legacyDir 'ldap_history.csv'
    $proc = Join-Path $legacyDir 'gw_processed.json'
    $excl = Join-Path $legacyDir 'gw_excluded.json'
    if (Test-Path $hist) { $importArgs += @('--history', $hist) }
    if (Test-Path $proc) { $importArgs += @('--processed', $proc) }
    if (Test-Path $excl) { $importArgs += @('--excluded', $excl) }
    & $venvPython @importArgs
    if ($LASTEXITCODE -ne 0) { throw 'import_directory_legacy failed.' }
    Set-Content -Path $legacyMarker -Value (Get-Date -Format 'o')
} else {
    Write-Host '[5/6] Legacy data import skipped (already imported or no data\ldap-legacy\ldap_expiry.csv).'
}

if ($InstallOnly) {
    Write-Host 'Install and migration complete.'
    exit 0
}

$workerProcs = @()
try {
    if (-not $NoWorkers) {
        Write-Host '[6/6] Starting VPN/LDAP background worker (every 300s)...'
        $workerProcs += Start-Process -FilePath $venvPython -ArgumentList @('manage.py', 'process_directory_access', '--apply', '--watch', '--interval', '300') -WorkingDirectory $PSScriptRoot -PassThru -NoNewWindow
        if ($WithTicketMail) {
            Write-Host 'Starting ticket mail worker (every 60s)...'
            $workerProcs += Start-Process -FilePath $venvPython -ArgumentList @('manage.py', 'process_ticket_mail', '--watch', '--interval', '60') -WorkingDirectory $PSScriptRoot -PassThru -NoNewWindow
        }
    }

    Write-Host ""
    Write-Host "BUMJIN ITAM Platform running at http://127.0.0.1:$Port (Ctrl+C to stop)"
    Write-Host "Tip: First time? Run in another terminal: .\.venv\Scripts\python.exe manage.py createsuperuser && .\.venv\Scripts\python.exe manage.py bootstrap_system_admin <username>"
    Write-Host ""
    & $venvPython manage.py runserver "0.0.0.0:$Port"
}
finally {
    foreach ($p in $workerProcs) {
        if ($p -and -not $p.HasExited) {
            Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
        }
    }
}
