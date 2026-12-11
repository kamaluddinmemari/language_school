[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$ConfigPath)
$ErrorActionPreference = 'Stop'
$config = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
if (-not $config.schedule_enabled) { exit 0 }
$localLogDir = Join-Path $env:LOCALAPPDATA 'LanguageSchoolBackup'
New-Item -ItemType Directory -Path $localLogDir -Force | Out-Null
$localLog = Join-Path $localLogDir 'scheduled-backup.log'
# آخرین نوبتی که طبق تنظیمات باید بکاپ گرفته می‌شد
$now = Get-Date
$slot = $now.Date.Add([timespan]::Parse([string]$config.time))
if ($config.frequency -eq 'weekly') {
    $slot = $slot.AddDays(-((([int]$now.DayOfWeek) - ([int]$config.weekday) + 7) % 7))
    if ($slot -gt $now) { $slot = $slot.AddDays(-7) }
} else {
    $times = @([string]$config.time)
    if ($config.multiple_times_enabled) { $times += @($config.extra_times | Where-Object { $_ }) }
    # نزدیک‌ترین نوبت گذشته بین همهٔ ساعت‌های روز
    $slot = $times | ForEach-Object {
        $candidate = $now.Date.Add([timespan]::Parse([string]$_))
        if ($candidate -gt $now) { $candidate.AddDays(-1) } else { $candidate }
    } | Sort-Object | Select-Object -Last 1
}
$isCatchUp = $now -gt $slot.AddMinutes(10)
$catchUpReason = if ($isCatchUp) { "اجرای جبرانی نوبت $($slot.ToString('yyyy-MM-dd HH:mm'))؛ علت: نوبت برنامه‌ریزی‌شده در ساعت مقرر انجام نشده بود (احتمالاً خاموش یا در دسترس نبودن سیستم)." } else { '' }
$projectRoot = [string]$config.project_root
$progressDir = Join-Path (Split-Path $projectRoot -Parent) '.system_backup_jobs'
New-Item -ItemType Directory -Path $progressDir -Force | Out-Null
$progressFile = Join-Path $progressDir 'automatic.json'
$historyFile = Join-Path $progressDir 'backup-history.jsonl'
# نوبت‌های قبل از لحظهٔ فعال‌سازی/تغییر زمان‌بندی «ازدست‌رفته» حساب نمی‌شوند.
if ($config.schedule_since) {
    $since = [datetime]::MinValue
    if ([datetime]::TryParseExact([string]$config.schedule_since, 's', [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::None, [ref]$since) -and $slot -le $since) { exit 0 }
}
# هم‌زمان فقط یک نمونه از این اسکریپت اجرا شود (قفل تا پایان پردازه نگه داشته می‌شود).
try {
    $script:runnerLock = [System.IO.File]::Open((Join-Path $progressDir 'scheduled-runner.lock'), [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
} catch { exit 0 }
function ConvertTo-LocalDate($Value) {
    $parsed = [datetime]::MinValue
    if ($Value -is [datetime]) { $parsed = $Value }
    elseif (-not [datetime]::TryParse([string]$Value, [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::AssumeLocal, [ref]$parsed)) { return $null }
    if ($parsed.Kind -eq [DateTimeKind]::Utc) { return $parsed.ToLocalTime() }
    return $parsed
}
# اگر زمان‌بند داخلی Django همین الان بکاپ می‌گیرد، تکرارش نکن.
$activeLock = Join-Path $progressDir 'active.lock'
if (Test-Path -LiteralPath $activeLock -PathType Leaf) {
    try {
        $activeId = ((Get-Content -LiteralPath $activeLock -Raw -ErrorAction Stop).Trim() -split '\|')[0]
        $activeJob = Get-Content -LiteralPath (Join-Path $progressDir "$activeId.json") -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json
        if ($activeJob.state -in @('queued', 'running')) {
            $stamp = ConvertTo-LocalDate $(if ($activeJob.updated_at) { $activeJob.updated_at } else { $activeJob.created_at })
            if ($stamp -and ((Get-Date) - $stamp).TotalMinutes -lt 15) { exit 0 }
        }
    } catch { }
}
$details = New-Object System.Collections.Generic.List[string]
function Write-History([string]$State, [string]$Message, [string]$ErrorText = '', $Result = $null, $ReturnCode = $null) {
    try {
        $mode = if ($config.schedule_mode) { [string]$config.schedule_mode } else { [string]$config.mode }
        $text = if ($State -eq 'completed') { '' } else { ($details | Select-Object -Last 300) -join "`n" }
        $entry = [ordered]@{
            time = (Get-Date).ToString('yyyy-MM-ddTHH:mm:sszzz', [Globalization.CultureInfo]::InvariantCulture)
            started_at = $now.ToString('s', [Globalization.CultureInfo]::InvariantCulture)
            duration_seconds = [int]((Get-Date) - $now).TotalSeconds
            source = 'automatic'; state = $State; mode = $mode
            destination = [string]$config.destination
            output = $Result.output; output_size = $Result.output_size
            message = $Message; error = $ErrorText; details = $text
            return_code = $ReturnCode; job_id = 'automatic'
            computer = $env:COMPUTERNAME; windows_user = $env:USERNAME
        }
        $json = ($entry | ConvertTo-Json -Compress) + "`n"
        [System.IO.File]::AppendAllText($historyFile, $json, (New-Object System.Text.UTF8Encoding($false)))
    } catch { Write-Warning "ثبت تاریخچه ناموفق بود: $_" }
}
# هر خطای متوقف‌کننده (فلش جدا، نبود Python و ...) در تاریخچه ثبت می‌شود.
trap {
    $failureMessage = if ($isCatchUp) { "بکاپ جبرانی ناموفق ماند. $catchUpReason" } else { 'بکاپ خودکار انجام نشد.' }
    Write-History 'failed' $failureMessage ($_ | Out-String)
    break
}
$stateFile = Join-Path $localLogDir 'last-success.txt'
$sharedStateFile = Join-Path $progressDir 'scheduled-last-success.txt'
foreach ($candidateState in @($stateFile, $sharedStateFile)) {
    if (-not (Test-Path -LiteralPath $candidateState -PathType Leaf)) { continue }
    $last = [datetime]::MinValue
    $text = (Get-Content -LiteralPath $candidateState -Raw).Trim()
    if ([datetime]::TryParseExact($text, 's', [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::None, [ref]$last)) {
        # تاریخ آینده (ساعت اشتباه سیستم) نباید بکاپ‌های بعدی را متوقف کند.
        if ($last -ge $slot -and $last -le $now) { exit 0 }
    }
}
$destination = [string]$config.destination
$destinationLog = $null
if (Test-Path -LiteralPath $destination -PathType Container) { $destinationLog = Join-Path $destination 'scheduled-backup.log' }
function Write-BackupLog([string]$Message) {
    $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $Message"
    Add-Content -LiteralPath $localLog -Value $line -Encoding UTF8
    if ($destinationLog) { Add-Content -LiteralPath $destinationLog -Value $line -Encoding UTF8 }
}
$tool = Join-Path $PSScriptRoot 'backup.py'
if (-not (Test-Path -LiteralPath $tool -PathType Leaf)) { Write-BackupLog "ERROR: backup.py پیدا نشد: $tool"; throw "backup.py پیدا نشد: $tool" }
if (-not $destinationLog) { Write-BackupLog "ERROR: مقصد در دسترس نیست؛ ممکن است فلش جدا شده باشد: $destination"; throw "مسیر مقصد در دسترس نیست: $destination" }
$selectedMode = if ($config.schedule_mode) { $config.schedule_mode } else { $config.mode }
$mode = if ($selectedMode -eq 'full') { 'full' } else { 'quick' }
$pythonPath = [string]$config.python_executable
$pythonExe = $null
$launcher = $null
if ($pythonPath -and (Test-Path -LiteralPath $pythonPath -PathType Leaf)) { $pythonExe = $pythonPath }
if (-not $pythonExe) { $pythonCommand = Get-Command python -ErrorAction SilentlyContinue; if ($pythonCommand) { $pythonExe = $pythonCommand.Source } }
if (-not $pythonExe) { $launcher = Get-Command py -ErrorAction SilentlyContinue }
if (-not $pythonExe -and -not $launcher) { Write-BackupLog 'ERROR: Python 3 پیدا نشد.'; throw 'Python 3 پیدا نشد.' }
if ($isCatchUp) { Write-BackupLog $catchUpReason }
Write-BackupLog "شروع بکاپ زمان‌بندی‌شده ($mode) به مقصد $destination"
# اگر اجرای قبلی وسط کار قطع شده (خاموشی سیستم و ...) همین‌جا ثبت می‌شود.
$previous = $null
try { $previous = Get-Content -LiteralPath $progressFile -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json } catch { }
if ($previous -and $previous.state -eq 'running') {
    Write-History 'failed' 'بکاپ خودکار قبلی نیمه‌کاره قطع شده بود.' "آخرین مرحله: $($previous.message) ($($previous.percent)%) در $($previous.updated_at)"
}
Remove-Item -LiteralPath $progressFile, "$progressFile.cancel" -Force -ErrorAction SilentlyContinue
$env:PYTHONIOENCODING = 'utf-8'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
$pythonArgs = @($tool, 'backup', '--project-root', $projectRoot, '--destination', $destination, '--mode', $mode, '--config-path', $ConfigPath, '--progress-file', $progressFile)
if (-not $pythonExe) { $pythonExe = $launcher.Source; $pythonArgs = @('-3') + $pythonArgs }
# در PowerShell 5.1 هر خروجی stderr با حالت Stop کل اسکریپت را قطع می‌کند.
$ErrorActionPreference = 'Continue'
& $pythonExe @pythonArgs 2>&1 | ForEach-Object {
    $text = "$_"
    if ($text -like '`[`[PROGRESS`]`]*') { $lastStep = $text }
    else {
        $details.Add($text)
        try { Write-BackupLog $text } catch { }
    }
}
$exitCode = $LASTEXITCODE
$result = $null
try { $result = Get-Content -LiteralPath $progressFile -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json } catch { }
if ($exitCode -eq 0) {
    $successMessage = if ($isCatchUp) { "بکاپ خودکار جبرانی با موفقیت کامل شد. $catchUpReason" } else { 'بکاپ خودکار با موفقیت کامل شد.' }
    Write-History 'completed' $successMessage '' $result 0
}
else {
    if ($lastStep) { $details.Add("آخرین مرحلهٔ ثبت‌شده: $lastStep") }
    $failState = if ($result.state -eq 'cancelled') { 'cancelled' } else { 'failed' }
    $reason = if ($result.error) { [string]$result.error } else { "کد خروج $exitCode" }
    $failureMessage = if ($isCatchUp) { "بکاپ خودکار جبرانی ناموفق بود. $catchUpReason" } else { 'بکاپ خودکار ناموفق بود.' }
    Write-History $failState $failureMessage $reason $result $exitCode
}
if ($exitCode -eq 0) {
    $stamp = $now.ToString('s', [Globalization.CultureInfo]::InvariantCulture)
    Set-Content -LiteralPath $stateFile -Value $stamp -Encoding ASCII
    Set-Content -LiteralPath $sharedStateFile -Value $stamp -Encoding ASCII
    Write-BackupLog $(if ($isCatchUp) { "بکاپ زمان‌بندی‌شده با اجرای جبرانی موفق شد؛ علت: نوبت قبلی در $($slot.ToString('yyyy-MM-dd HH:mm')) اجرا نشده بود." } else { 'بکاپ زمان‌بندی‌شده با موفقیت تمام شد.' })
}
else { Write-BackupLog "ERROR: بکاپ ناموفق بود؛ کد خروج $exitCode" }
exit $exitCode
