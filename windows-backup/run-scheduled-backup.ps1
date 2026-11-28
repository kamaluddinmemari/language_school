[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$ConfigPath)
$ErrorActionPreference = 'Stop'
$config = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
if (-not $config.schedule_enabled) { exit 0 }
$localLogDir = Join-Path $env:LOCALAPPDATA 'LanguageSchoolBackup'
New-Item -ItemType Directory -Path $localLogDir -Force | Out-Null
$localLog = Join-Path $localLogDir 'scheduled-backup.log'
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
$projectRoot = [string]$config.project_root
$progressDir = Join-Path (Split-Path $projectRoot -Parent) '.system_backup_jobs'
New-Item -ItemType Directory -Path $progressDir -Force | Out-Null
$progressFile = Join-Path $progressDir 'automatic.json'
$pythonPath = [string]$config.python_executable
$pythonExe = $null
$launcher = $null
if ($pythonPath -and (Test-Path -LiteralPath $pythonPath -PathType Leaf)) { $pythonExe = $pythonPath }
if (-not $pythonExe) { $pythonCommand = Get-Command python -ErrorAction SilentlyContinue; if ($pythonCommand) { $pythonExe = $pythonCommand.Source } }
if (-not $pythonExe) { $launcher = Get-Command py -ErrorAction SilentlyContinue }
if (-not $pythonExe -and -not $launcher) { Write-BackupLog 'ERROR: Python 3 پیدا نشد.'; throw 'Python 3 پیدا نشد.' }
Write-BackupLog "شروع بکاپ زمان‌بندی‌شده ($mode) به مقصد $destination"
if ($pythonExe) {
    & $pythonExe $tool backup --project-root $projectRoot --destination $destination --mode $mode --config-path $ConfigPath --progress-file $progressFile 2>&1 | Tee-Object -FilePath $localLog -Append | Tee-Object -FilePath $destinationLog -Append
} else {
    & $launcher.Source -3 $tool backup --project-root $projectRoot --destination $destination --mode $mode --config-path $ConfigPath --progress-file $progressFile 2>&1 | Tee-Object -FilePath $localLog -Append | Tee-Object -FilePath $destinationLog -Append
}
$exitCode = $LASTEXITCODE
if ($exitCode -eq 0) { Write-BackupLog 'بکاپ زمان‌بندی‌شده با موفقیت تمام شد.' }
else { Write-BackupLog "ERROR: بکاپ ناموفق بود؛ کد خروج $exitCode" }
exit $exitCode
