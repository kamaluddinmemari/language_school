$ErrorActionPreference = 'Stop'
$runner = Join-Path $PSScriptRoot 'run-backup.ps1'
if (-not (Test-Path -LiteralPath $runner -PathType Leaf)) { throw "run-backup.ps1 در کنار نصب‌کننده نیست: $runner" }

Add-Type -AssemblyName System.Windows.Forms
function Select-Folder([string]$Description) {
    $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
    $dialog.Description = $Description
    $dialog.ShowNewFolderButton = $true
    if ($dialog.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { throw 'انتخاب پوشه لغو شد.' }
    return $dialog.SelectedPath
}
$project = Select-Folder 'پوشهٔ اصلی پروژه را انتخاب کنید (یا مستقیماً پوشهٔ language-school را)'
$destination = Select-Folder 'پوشهٔ بکاپ روزانه را انتخاب کنید؛ در صورت امکان روی درایو جدا یا دیسک خارجی'
$time = Read-Host 'ساعت اجرای روزانه را به شکل 24 ساعته وارد کنید؛ نمونه 02:30'
if ($time -notmatch '^([01]\d|2[0-3]):[0-5]\d$') { throw 'قالب ساعت باید مانند 02:30 باشد.' }

$escapedRunner = $runner.Replace("'", "''")
$escapedProject = $project.Replace("'", "''")
$escapedDestination = $destination.Replace("'", "''")
$command = "& '$escapedRunner' -Mode Backup -ProjectRoot '$escapedProject' -Destination '$escapedDestination' -NoPrompt"
$logPath = (Join-Path $destination 'scheduled-backup.log').Replace("'", "''")
$command = "$command *>> '$logPath'"
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command `"$command`""
$at = [datetime]::Today.Add([timespan]::Parse($time))
$trigger = New-ScheduledTaskTrigger -Daily -At $at
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 3)
$name = 'Language School - Daily Data Backup'
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'SQLite snapshot + media ZIP backup with SHA-256 verification' -Force | Out-Null
Write-Host "زمان‌بندی روزانه نصب شد: $time" -ForegroundColor Green
Write-Host "پوشهٔ مقصد: $destination"
Write-Host "نام تسک: $name"
Write-Host 'برای اجرای فوری، run-backup.ps1 را با Mode=Backup باز کنید. وظیفهٔ زمان‌بندی‌شده تحت حساب ویندوز فعلی اجرا می‌شود.'
