[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$ConfigPath,
    [string]$TaskName = 'Language School - Automatic Backup'
)
$ErrorActionPreference = 'Stop'
$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
$config = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
if (-not $config.schedule_enabled) {
    if ($existing) { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false }
    Write-Host 'زمان‌بندی خودکار غیرفعال شد.'
    exit 0
}
$runner = Join-Path $PSScriptRoot 'run-scheduled-backup.ps1'
if (-not (Test-Path -LiteralPath $runner -PathType Leaf)) { throw "run-scheduled-backup.ps1 پیدا نشد: $runner" }
$arguments = "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$runner`" -ConfigPath `"$ConfigPath`""
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arguments
$time = [datetime]::Today.Add([timespan]::Parse([string]$config.time))
if ($config.frequency -eq 'weekly') {
    $days = @('Sunday','Monday','Tuesday','Wednesday','Thursday','Friday','Saturday')
    $day = $days[[int]$config.weekday]
    $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $day -At $time
} else {
    $trigger = New-ScheduledTaskTrigger -Daily -At $time
}
$currentUser = "$env:USERDOMAIN\$env:USERNAME"
if ($env:USERNAME -eq 'SYSTEM') {
    $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Limited
} elseif ($env:USERNAME -eq 'LOCAL SERVICE') {
    $principal = New-ScheduledTaskPrincipal -UserId 'NT AUTHORITY\LOCAL SERVICE' -LogonType ServiceAccount -RunLevel Limited
} elseif ($env:USERNAME -eq 'NETWORK SERVICE') {
    $principal = New-ScheduledTaskPrincipal -UserId 'NT AUTHORITY\NETWORK SERVICE' -LogonType ServiceAccount -RunLevel Limited
} else {
    $principal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Limited
}
# نوبت‌های اضافه در همان روز
$extraTriggers = @()
if ($config.frequency -eq 'daily' -and $config.multiple_times_enabled) {
    foreach ($item in @($config.extra_times | Where-Object { $_ })) {
        $extraTriggers += New-ScheduledTaskTrigger -Daily -At ([datetime]::Today.Add([timespan]::Parse([string]$item)))
    }
}
# اجرای هر ساعت برای جبران نوبت ازدست‌رفته؛ خود اسکریپت تشخیص می‌دهد بکاپ لازم است یا نه.
$catchUp = New-ScheduledTaskTrigger -Once -At ((Get-Date).AddMinutes(5)) -RepetitionInterval (New-TimeSpan -Minutes 30) -RepetitionDuration (New-TimeSpan -Days 3650)
# جبران نوبت ازدست‌رفته بلافاصله بعد از روشن‌شدن سیستم/ورود کاربر (۲ دقیقه صبر تا درایوها آماده شوند).
$bootTriggers = @()
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($principal.LogonType -eq 'ServiceAccount' -or $isAdmin) {
    $startup = New-ScheduledTaskTrigger -AtStartup
    $startup.Delay = 'PT2M'
    $bootTriggers += $startup
}
if ($principal.LogonType -ne 'ServiceAccount') {
    $logon = New-ScheduledTaskTrigger -AtLogOn -User $currentUser
    $logon.Delay = 'PT2M'
    $bootTriggers += $logon
}
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -WakeToRun -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 4)
$description = 'Language School SQLite/media and optional source backup'
try {
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger (@($trigger) + $extraTriggers + @($catchUp) + $bootTriggers) -Principal $principal -Settings $settings -Description $description -Force | Out-Null
} catch {
    if (-not $bootTriggers.Count) { throw }
    # دسترسی ثبت تریگر راه‌اندازی/ورود نبود؛ بدون آن‌ها ثبت می‌شود (جبران توسط زمان‌بند داخلی سرور و تکرار ۳۰ دقیقه‌ای انجام می‌شود).
    Write-Warning "ثبت تریگر راه‌اندازی/ورود ممکن نشد: $($_.Exception.Message)"
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger (@($trigger) + $extraTriggers + @($catchUp)) -Principal $principal -Settings $settings -Description $description -Force | Out-Null
}
Write-Host "وظیفهٔ بکاپ خودکار ثبت شد: $TaskName"
