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
$arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$runner`" -ConfigPath `"$ConfigPath`""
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
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 4)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Language School SQLite/media and optional source backup' -Force | Out-Null
Write-Host "وظیفهٔ بکاپ خودکار ثبت شد: $TaskName"
