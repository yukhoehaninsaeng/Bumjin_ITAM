$ErrorActionPreference = "Stop"

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

try {
    [System.Windows.Forms.Application]::SetUnhandledExceptionMode([System.Windows.Forms.UnhandledExceptionMode]::CatchException)
    [System.Windows.Forms.Application]::Add_ThreadException({ param($s, $e) })
} catch {}
[System.Windows.Forms.Application]::EnableVisualStyles()
[System.Net.ServicePointManager]::Expect100Continue = $false

if (-not ([System.Management.Automation.PSTypeName]'BumjinToastForm').Type) {
    Add-Type -ReferencedAssemblies @("System.Windows.Forms", "System.Drawing", "System.Net") -TypeDefinition @"
using System;
using System.Net;
using System.Windows.Forms;

public class BumjinToastForm : Form {
    protected override bool ShowWithoutActivation {
        get { return true; }
    }
    protected override CreateParams CreateParams {
        get {
            CreateParams cp = base.CreateParams;
            cp.ExStyle |= 0x08000000 | 0x00000080 | 0x00000008; // WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
            return cp;
        }
    }
}

public class BumjinWebClient : WebClient {
    public int TimeoutMs { get; set; }
    public BumjinWebClient() {
        TimeoutMs = 4000;
    }
    protected override WebRequest GetWebRequest(Uri address) {
        WebRequest req = base.GetWebRequest(address);
        if (req != null) {
            req.Timeout = TimeoutMs;
        }
        return req;
    }
}
"@
}

$appDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$configPath = Join-Path $appDir "config.json"
$statePath = Join-Path $appDir "state.json"
$welcomeFlag = Join-Path $appDir ".welcome"
$startupDir = [Environment]::GetFolderPath("Startup")
$startupShortcut = if ($startupDir) { Join-Path $startupDir "BumjinITAMNotifier.lnk" } else { "" }

if (-not (Test-Path $configPath)) {
    [System.Windows.Forms.MessageBox]::Show("config.json 설정 파일이 없습니다. IT 포털에서 PC 알림 앱을 다시 설치해 주세요.", "범진 IT 알림") | Out-Null
    exit 1
}

$config = Get-Content -Path $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
$serverUrl = ([string]$config.server_url).TrimEnd("/")
$area = if ($config.area -eq "admin") { "admin" } else { "portal" }
$userName = if ($config.user_name) { [string]$config.user_name } else { [string]$config.username }
$token = [string]$config.token
$pollMs = if ($config.poll_interval_sec -and [int]$config.poll_interval_sec -ge 5) { [int]$config.poll_interval_sec * 1000 } else { 10000 }
$areaLabel = if ($area -eq "admin") { "운영자" } else { "직원 포털" }
$defaultPortalPath = if ($area -eq "admin") { "/admin/tickets" } else { "/portal/requests?queue=open" }

# Single-instance mutex per Windows user
$mutexCreated = $false
$mutex = [System.Threading.Mutex]::new($true, "Local\BumjinITAMNotifier_" + $env:USERNAME, [ref]$mutexCreated)
if (-not $mutexCreated) {
    exit 0
}

# Load or initialize local state
$script:state = [ordered]@{
    server_url = $serverUrl
    username = [string]$config.username
    area = $area
    last_cursor = $null
    muted = $false
    snooze_until = $null
}

if (Test-Path $statePath) {
    try {
        $loaded = Get-Content -Path $statePath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($loaded.server_url -eq $serverUrl -and $loaded.username -eq $config.username -and $loaded.area -eq $area) {
            if ($null -ne $loaded.last_cursor) { $script:state.last_cursor = [int64]$loaded.last_cursor }
            if ($null -ne $loaded.muted) { $script:state.muted = [bool]$loaded.muted }
            if ($loaded.snooze_until) { $script:state.snooze_until = [string]$loaded.snooze_until }
        }
    } catch {}
}

function Save-NotifierState {
    try {
        $json = $script:state | ConvertTo-Json
        [System.IO.File]::WriteAllText($statePath, $json, (New-Object System.Text.UTF8Encoding($false)))
    } catch {}
}

function New-ChimeBytes {
    $sampleRate = 22050
    $notes = @(
        @{ Freq = 659.25; Ms = 110 },
        @{ Freq = 880.00; Ms = 180 }
    )
    $samples = New-Object System.Collections.Generic.List[Int16]
    foreach ($n in $notes) {
        $count = [int]($sampleRate * ($n.Ms / 1000.0))
        for ($i = 0; $i -lt $count; $i++) {
            $t = $i / [double]$sampleRate
            $env = 1.0
            if ($i -lt 300) { $env = $i / 300.0 }
            elseif ($i -gt ($count - 900)) { $env = [Math]::Max(0.0, ($count - $i) / 900.0) }
            $val = [Math]::Sin(2.0 * [Math]::PI * $n.Freq * $t) * $env * 0.22
            $samples.Add([Int16]([Math]::Round($val * 32767)))
        }
    }
    $ms = New-Object System.IO.MemoryStream
    $bw = New-Object System.IO.BinaryWriter($ms)
    $dataBytes = $samples.Count * 2
    $bw.Write([System.Text.Encoding]::ASCII.GetBytes("RIFF"))
    $bw.Write([Int32](36 + $dataBytes))
    $bw.Write([System.Text.Encoding]::ASCII.GetBytes("WAVE"))
    $bw.Write([System.Text.Encoding]::ASCII.GetBytes("fmt "))
    $bw.Write([Int32]16)
    $bw.Write([Int16]1)
    $bw.Write([Int16]1)
    $bw.Write([Int32]$sampleRate)
    $bw.Write([Int32]($sampleRate * 2))
    $bw.Write([Int16]2)
    $bw.Write([Int16]16)
    $bw.Write([System.Text.Encoding]::ASCII.GetBytes("data"))
    $bw.Write([Int32]$dataBytes)
    foreach ($s in $samples) { $bw.Write($s) }
    $bw.Flush()
    return ,$ms.ToArray()
}

$script:chimeBytes = New-ChimeBytes
$script:chimeStream = New-Object System.IO.MemoryStream(, $script:chimeBytes)
$script:soundPlayer = New-Object System.Media.SoundPlayer($script:chimeStream)
try { $script:soundPlayer.Load() } catch {}

function Play-ChimeSound {
    if ($script:state.muted) { return }
    try {
        $script:soundPlayer.Play()
    } catch {
        try { [System.Media.SystemSounds]::Asterisk.Play() } catch {}
    }
}

function Is-Snoozed {
    if (-not $script:state.snooze_until) { return $false }
    try {
        $until = [DateTimeOffset]::Parse($script:state.snooze_until)
        if ($until -gt [DateTimeOffset]::Now) { return $true }
        $script:state.snooze_until = $null
        Save-NotifierState
    } catch {
        $script:state.snooze_until = $null
    }
    return $false
}

function Open-PortalUrl([string]$relativePath) {
    $path = if ($relativePath -and $relativePath.StartsWith("/")) { $relativePath } else { $defaultPortalPath }
    $target = "$serverUrl$path"
    try {
        Start-Process $target | Out-Null
    } catch {}
}

function New-TrayIcon([bool]$isError) {
    $bmp = New-Object System.Drawing.Bitmap(32, 32)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.Clear([System.Drawing.Color]::Transparent)
    $bgBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(23, 60, 96))
    $g.FillEllipse($bgBrush, 1, 1, 29, 29)
    $font = New-Object System.Drawing.Font("Malgun Gothic", 10.5, [System.Drawing.FontStyle]::Bold)
    $sf = New-Object System.Drawing.StringFormat
    $sf.Alignment = [System.Drawing.StringAlignment]::Center
    $sf.LineAlignment = [System.Drawing.StringAlignment]::Center
    $g.DrawString("IT", $font, [System.Drawing.Brushes]::White, (New-Object System.Drawing.RectangleF(0, 1, 31, 30)), $sf)
    if ($isError) {
        $dotBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(239, 68, 68))
        $g.FillEllipse($dotBrush, 20, 1, 10, 10)
        $dotBrush.Dispose()
    }
    $bgBrush.Dispose()
    $font.Dispose()
    $sf.Dispose()
    $g.Dispose()
    $hIcon = $bmp.GetHicon()
    $icon = [System.Drawing.Icon]::FromHandle($hIcon)
    $bmp.Dispose()
    return $icon
}

$script:activeToasts = New-Object System.Collections.ArrayList

function Reposition-Toasts {
    $areaRect = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
    $bottom = $areaRect.Bottom - 16
    for ($i = $script:activeToasts.Count - 1; $i -ge 0; $i--) {
        $f = $script:activeToasts[$i]
        if ($f -and -not $f.IsDisposed) {
            $x = $areaRect.Right - $f.Width - 16
            $y = $bottom - $f.Height
            $f.Location = New-Object System.Drawing.Point($x, $y)
            $bottom = $y - 10
        }
    }
}

function Show-BumjinToast([string]$titleText, [string]$bodyText, [string]$targetPath, [switch]$Silent) {
    if (-not $Silent) { Play-ChimeSound }

    while ($script:activeToasts.Count -ge 3) {
        $oldest = $script:activeToasts[0]
        $script:activeToasts.RemoveAt(0)
        if ($oldest -and -not $oldest.IsDisposed) {
            $oldest.Close()
        }
    }

    $toast = New-Object BumjinToastForm
    $toast.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::None
    $toast.StartPosition = [System.Windows.Forms.FormStartPosition]::Manual
    $toast.Size = New-Object System.Drawing.Size(376, 152)
    $toast.BackColor = [System.Drawing.Color]::FromArgb(203, 213, 225)
    $toast.TopMost = $true
    $toast.ShowInTaskbar = $false

    $inner = New-Object System.Windows.Forms.Panel
    $inner.Location = New-Object System.Drawing.Point(1, 1)
    $inner.Size = New-Object System.Drawing.Size(374, 150)
    $inner.BackColor = [System.Drawing.Color]::White
    $inner.Cursor = [System.Windows.Forms.Cursors]::Hand

    $header = New-Object System.Windows.Forms.Panel
    $header.Location = New-Object System.Drawing.Point(0, 0)
    $header.Size = New-Object System.Drawing.Size(374, 28)
    $header.BackColor = [System.Drawing.Color]::FromArgb(221, 37, 76)
    $header.Cursor = [System.Windows.Forms.Cursors]::Hand

    $badge = New-Object System.Windows.Forms.Label
    $badge.Text = if ($area -eq "admin") { "BUMJIN IT · 운영 알림" } else { "BUMJIN IT · 지원 알림" }
    $badge.Font = New-Object System.Drawing.Font("Malgun Gothic", 8.5, [System.Drawing.FontStyle]::Bold)
    $badge.ForeColor = [System.Drawing.Color]::White
    $badge.Location = New-Object System.Drawing.Point(10, 5)
    $badge.Size = New-Object System.Drawing.Size(220, 18)

    $timeLbl = New-Object System.Windows.Forms.Label
    $timeLbl.Text = (Get-Date -Format "HH:mm")
    $timeLbl.Font = New-Object System.Drawing.Font("Malgun Gothic", 8)
    $timeLbl.ForeColor = [System.Drawing.Color]::FromArgb(255, 228, 233)
    $timeLbl.TextAlign = [System.Drawing.ContentAlignment]::MiddleRight
    $timeLbl.Location = New-Object System.Drawing.Point(258, 4)
    $timeLbl.Size = New-Object System.Drawing.Size(78, 20)

    $closeBtn = New-Object System.Windows.Forms.Label
    $closeBtn.Text = "✕"
    $closeBtn.Font = New-Object System.Drawing.Font("Malgun Gothic", 9, [System.Drawing.FontStyle]::Bold)
    $closeBtn.ForeColor = [System.Drawing.Color]::White
    $closeBtn.TextAlign = [System.Drawing.ContentAlignment]::MiddleCenter
    $closeBtn.Location = New-Object System.Drawing.Point(342, 2)
    $closeBtn.Size = New-Object System.Drawing.Size(28, 24)
    $closeBtn.Cursor = [System.Windows.Forms.Cursors]::Hand

    $iconPath = Join-Path $appDir "bumjinicon.png"
    $hasIcon = Test-Path $iconPath
    $textLeft = if ($hasIcon) { 68 } else { 14 }
    $textWidth = if ($hasIcon) { 292 } else { 346 }
    $picBox = $null
    $loadedImg = $null
    if ($hasIcon) {
        try {
            $imgBytes = [System.IO.File]::ReadAllBytes($iconPath)
            $imgMs = New-Object System.IO.MemoryStream(, $imgBytes)
            $loadedImg = [System.Drawing.Image]::FromStream($imgMs)
            $picBox = New-Object System.Windows.Forms.PictureBox
            $picBox.Location = New-Object System.Drawing.Point(12, 40)
            $picBox.Size = New-Object System.Drawing.Size(46, 46)
            $picBox.SizeMode = [System.Windows.Forms.PictureBoxSizeMode]::Zoom
            $picBox.Image = $loadedImg
            $picBox.Cursor = [System.Windows.Forms.Cursors]::Hand
        } catch { $picBox = $null }
    }

    $titleLbl = New-Object System.Windows.Forms.Label
    $titleLbl.Text = $titleText
    $titleLbl.Font = New-Object System.Drawing.Font("Malgun Gothic", 9.5, [System.Drawing.FontStyle]::Bold)
    $titleLbl.ForeColor = [System.Drawing.Color]::FromArgb(15, 23, 42)
    $titleLbl.Location = New-Object System.Drawing.Point($textLeft, 38)
    $titleLbl.Size = New-Object System.Drawing.Size($textWidth, 22)
    $titleLbl.AutoEllipsis = $true

    $bodyLbl = New-Object System.Windows.Forms.Label
    $bodyLbl.Text = $bodyText
    $bodyLbl.Font = New-Object System.Drawing.Font("Malgun Gothic", 8.8)
    $bodyLbl.ForeColor = [System.Drawing.Color]::FromArgb(71, 85, 105)
    $bodyLbl.Location = New-Object System.Drawing.Point($textLeft, 62)
    $bodyLbl.Size = New-Object System.Drawing.Size($textWidth, 38)
    $bodyLbl.AutoEllipsis = $true

    $openActionBtn = New-Object System.Windows.Forms.Button
    $openActionBtn.Text = if ($targetPath -like "*/knowledge*") { "공지 바로가기" } else { "티켓 바로가기" }
    $openActionBtn.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
    $openActionBtn.FlatAppearance.BorderColor = [System.Drawing.Color]::FromArgb(203, 213, 225)
    $openActionBtn.BackColor = [System.Drawing.Color]::FromArgb(248, 250, 252)
    $openActionBtn.ForeColor = [System.Drawing.Color]::FromArgb(15, 23, 42)
    $openActionBtn.Font = New-Object System.Drawing.Font("Malgun Gothic", 8.5, [System.Drawing.FontStyle]::Bold)
    $openActionBtn.Location = New-Object System.Drawing.Point(12, 108)
    $openActionBtn.Size = New-Object System.Drawing.Size(170, 30)
    $openActionBtn.Cursor = [System.Windows.Forms.Cursors]::Hand

    $dismissActionBtn = New-Object System.Windows.Forms.Button
    $dismissActionBtn.Text = "닫기"
    $dismissActionBtn.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
    $dismissActionBtn.FlatAppearance.BorderColor = [System.Drawing.Color]::FromArgb(203, 213, 225)
    $dismissActionBtn.BackColor = [System.Drawing.Color]::FromArgb(248, 250, 252)
    $dismissActionBtn.ForeColor = [System.Drawing.Color]::FromArgb(71, 85, 105)
    $dismissActionBtn.Font = New-Object System.Drawing.Font("Malgun Gothic", 8.5)
    $dismissActionBtn.Location = New-Object System.Drawing.Point(192, 108)
    $dismissActionBtn.Size = New-Object System.Drawing.Size(170, 30)
    $dismissActionBtn.Cursor = [System.Windows.Forms.Cursors]::Hand

    $header.Controls.AddRange(@($badge, $timeLbl, $closeBtn))
    $inner.Controls.AddRange(@($header, $titleLbl, $bodyLbl, $openActionBtn, $dismissActionBtn))
    if ($picBox) { $inner.Controls.Add($picBox) }
    $toast.Controls.Add($inner)

    $autoTimer = New-Object System.Windows.Forms.Timer
    $autoTimer.Interval = 12000
    $toastsRef = $script:activeToasts

    $dismissAction = {
        try {
            if ($autoTimer) { $autoTimer.Stop(); $autoTimer.Dispose() }
            if ($toastsRef) { $null = $toastsRef.Remove($toast) }
            if ($toast -and -not $toast.IsDisposed) { $toast.Close() }
            Reposition-Toasts
        } catch {}
    }.GetNewClosure()

    $openAction = {
        try {
            Open-PortalUrl $targetPath
            & $dismissAction
        } catch {}
    }.GetNewClosure()

    $closeBtn.Add_Click({ & $dismissAction }.GetNewClosure())
    $dismissActionBtn.Add_Click({ & $dismissAction }.GetNewClosure())
    $openActionBtn.Add_Click($openAction)
    $clickCtrls = @($inner, $header, $badge, $timeLbl, $titleLbl, $bodyLbl)
    if ($picBox) { $clickCtrls += $picBox }
    foreach ($ctrl in $clickCtrls) {
        $ctrl.Add_Click($openAction)
        $ctrl.Add_MouseEnter({ try { if ($autoTimer) { $autoTimer.Stop() } } catch {} }.GetNewClosure())
        $ctrl.Add_MouseLeave({
            try {
                if ($toast -and -not $toast.IsDisposed -and -not $toast.Bounds.Contains([System.Windows.Forms.Control]::MousePosition)) {
                    if ($autoTimer) { $autoTimer.Start() }
                }
            } catch {}
        }.GetNewClosure())
    }
    $autoTimer.Add_Tick($dismissAction)
    $toast.Add_FormClosed({
        try {
            if ($autoTimer) { $autoTimer.Stop(); $autoTimer.Dispose() }
            if ($loadedImg) { $loadedImg.Dispose() }
            if ($toastsRef) { $null = $toastsRef.Remove($toast) }
            Reposition-Toasts
        } catch {}
    }.GetNewClosure())

    $null = $toastsRef.Add($toast)
    $toast.Show()
    Reposition-Toasts
    $autoTimer.Start()
}

# Build Tray Icon and Menu
$iconOk = New-TrayIcon $false
$iconErr = New-TrayIcon $true

$tray = New-Object System.Windows.Forms.NotifyIcon
$tray.Icon = $iconOk
$tray.Text = "범진 IT 알림 · $userName"
$tray.Visible = $true

$menu = New-Object System.Windows.Forms.ContextMenuStrip
$miUser = New-Object System.Windows.Forms.ToolStripMenuItem("사용자: $userName ($areaLabel)")
$miUser.Enabled = $false
$miStatus = New-Object System.Windows.Forms.ToolStripMenuItem("상태: 서버 연결 확인 중...")
$miStatus.Enabled = $false

$miOpen = New-Object System.Windows.Forms.ToolStripMenuItem("IT 포털 열기")
$miOpen.Add_Click({ Open-PortalUrl $defaultPortalPath })

$miTest = New-Object System.Windows.Forms.ToolStripMenuItem("테스트 알림 띄우기")
$miTest.Add_Click({
    Show-BumjinToast "[테스트] 범진 IT 데스크톱 알림" "브라우저가 닫혀 있어도 PC 우측 하단에 카카오톡처럼 실시간 알림이 표시됩니다." $defaultPortalPath
})

$miMute = New-Object System.Windows.Forms.ToolStripMenuItem("알림 소리 끄기")
$miMute.CheckOnClick = $true
$miMute.Checked = [bool]$script:state.muted
$miMute.Add_Click({
    $script:state.muted = $miMute.Checked
    Save-NotifierState
})

$miSnooze = New-Object System.Windows.Forms.ToolStripMenuItem("1시간 방해 금지")
$miSnooze.CheckOnClick = $true
$miSnooze.Checked = (Is-Snoozed)
$miSnooze.Add_Click({
    if ($miSnooze.Checked) {
        $script:state.snooze_until = [DateTimeOffset]::Now.AddHours(1).ToString("o")
    } else {
        $script:state.snooze_until = $null
    }
    Save-NotifierState
})

$miAutostart = New-Object System.Windows.Forms.ToolStripMenuItem("Windows 시작 시 자동 실행")
$miAutostart.CheckOnClick = $true
$miAutostart.Checked = ($startupShortcut -and (Test-Path $startupShortcut))
$miAutostart.Add_Click({
    if (-not $startupShortcut) { return }
    if ($miAutostart.Checked) {
        $psExe = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
        $wsh = New-Object -ComObject WScript.Shell
        $lnk = $wsh.CreateShortcut($startupShortcut)
        $lnk.TargetPath = $psExe
        $lnk.Arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -STA -File "' + (Join-Path $appDir "notifier.ps1") + '"'
        $lnk.WorkingDirectory = $appDir
        $lnk.WindowStyle = 7
        $lnk.Description = "Bumjin ITAM Desktop Notifier"
        $lnk.Save()
    } else {
        if (Test-Path $startupShortcut) {
            Remove-Item -Path $startupShortcut -Force -ErrorAction SilentlyContinue
        }
    }
})

$miExit = New-Object System.Windows.Forms.ToolStripMenuItem("종료")
$miExit.Add_Click({
    $pollTimer.Stop()
    $taskCheckTimer.Stop()
    $tray.Visible = $false
    $tray.Dispose()
    [System.Windows.Forms.Application]::ExitThread()
})

$menu.Items.AddRange(@(
    $miUser,
    $miStatus,
    (New-Object System.Windows.Forms.ToolStripSeparator),
    $miOpen,
    $miTest,
    $miMute,
    $miSnooze,
    $miAutostart,
    (New-Object System.Windows.Forms.ToolStripSeparator),
    $miExit
))
$tray.ContextMenuStrip = $menu
$tray.Add_DoubleClick({ Open-PortalUrl $defaultPortalPath })

# Async non-blocking polling loop
$script:pollClient = New-Object BumjinWebClient
$script:pollClient.Encoding = [System.Text.Encoding]::UTF8
$script:pendingTask = $null
$script:consecutiveErrors = 0

function Start-EventPoll {
    if ($null -ne $script:pendingTask) { return }
    try {
        $script:pollClient.Headers.Clear()
        $script:pollClient.Headers.Add("X-Desktop-Token", $token)
        $script:pollClient.Headers.Add("Accept", "application/json")
        $url = if ($null -ne $script:state.last_cursor) {
            "$serverUrl/api/v1/$area/ticket-events?since_id=$($script:state.last_cursor)"
        } else {
            "$serverUrl/api/v1/$area/ticket-events"
        }
        $script:pendingTask = $script:pollClient.DownloadStringTaskAsync([Uri]$url)
    } catch {
        $script:pendingTask = $null
    }
}

$taskCheckTimer = New-Object System.Windows.Forms.Timer
$taskCheckTimer.Interval = 250
$taskCheckTimer.Add_Tick({
    if ($null -eq $script:pendingTask -or -not $script:pendingTask.IsCompleted) { return }
    $task = $script:pendingTask
    $script:pendingTask = $null

    if ($task.IsFaulted -or $task.IsCanceled) {
        $script:consecutiveErrors++
        $tray.Icon = $iconErr
        $miStatus.Text = "상태: 서버 연결 재시도 중 ($($script:consecutiveErrors))"
        return
    }

    try {
        $payload = $task.Result | ConvertFrom-Json
        $data = $payload.data
        $hadCursor = ($null -ne $script:state.last_cursor)
        $script:consecutiveErrors = 0
        $tray.Icon = $iconOk
        $miStatus.Text = "상태: 실시간 감시 중 (" + (Get-Date -Format "HH:mm:ss") + ")"

        if ($null -ne $data.cursor) {
            $script:state.last_cursor = [int64]$data.cursor
            Save-NotifierState
        }

        $snoozed = Is-Snoozed
        $miSnooze.Checked = $snoozed
        if ($hadCursor -and -not $snoozed -and $data.events -and $data.events.Count -gt 0) {
            $events = @($data.events)
            $totalCount = $events.Count
            $toShow = if ($totalCount -gt 3) { $events[($totalCount - 3)..($totalCount - 1)] } else { $events }
            $idx = 0
            foreach ($ev in $toShow) {
                $silent = ($idx -gt 0)
                Show-BumjinToast ([string]$ev.title) ([string]$ev.body) ([string]$ev.url) -Silent:$silent
                $idx++
            }
        }
    } catch {
        $script:consecutiveErrors++
        $tray.Icon = $iconErr
        $miStatus.Text = "상태: 응답 처리 오류"
    }
})

$pollTimer = New-Object System.Windows.Forms.Timer
$pollTimer.Interval = $pollMs
$pollTimer.Add_Tick({ Start-EventPoll })

$taskCheckTimer.Start()
$pollTimer.Start()
Start-EventPoll

if (Test-Path $welcomeFlag) {
    Remove-Item -Path $welcomeFlag -Force -ErrorAction SilentlyContinue
    Show-BumjinToast "범진 IT PC 알림이 시작되었습니다" "$userName님, 이제 브라우저를 꺼놓아도 문의·답변·처리 알림이 화면에 표시됩니다." $defaultPortalPath
}

$appContext = New-Object System.Windows.Forms.ApplicationContext
[System.Windows.Forms.Application]::Run($appContext)
$mutex.ReleaseMutex()
$mutex.Dispose()
