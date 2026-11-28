[CmdletBinding()]
param(
    [ValidateSet('Backup', 'Restore')]
    [string]$Mode,
    [string]$ProjectRoot,
    [string]$Destination,
    [string]$ArchivePath,
    [ValidateSet('quick', 'full')][string]$BackupType = 'quick',
    [switch]$NoPrompt
)

$ErrorActionPreference = 'Stop'
$tool = Join-Path $PSScriptRoot 'backup.py'
if (-not (Test-Path -LiteralPath $tool -PathType Leaf)) { throw "ابزار backup.py در کنار این اسکریپت پیدا نشد: $tool" }

function Select-Folder([string]$Description) {
    Add-Type -AssemblyName System.Windows.Forms
    $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
    $dialog.Description = $Description
    $dialog.ShowNewFolderButton = $true
    if ($dialog.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { throw 'انتخاب پوشه لغو شد.' }
    return $dialog.SelectedPath
}

function Invoke-BackupPython([string[]]$Arguments) {
    $configPath = Join-Path $PSScriptRoot 'backup-config.json'
    if (Test-Path -LiteralPath $configPath -PathType Leaf) {
        try {
            $config = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
            $configuredPython = [string]$config.python_executable
            if ($configuredPython -and (Test-Path -LiteralPath $configuredPython -PathType Leaf)) { & $configuredPython @Arguments; return $LASTEXITCODE }
        } catch { }
    }
    $python = Get-Command python -ErrorAction SilentlyContinue
    if ($python) { & $python.Source @Arguments; return $LASTEXITCODE }
    $launcher = Get-Command py -ErrorAction SilentlyContinue
    if ($launcher) { & $launcher.Source -3 @Arguments; return $LASTEXITCODE }
    throw 'Python 3 روی این ویندوز نصب نیست. Python 3 را از python.org نصب و دوباره اجرا کنید.'
}

if (-not $Mode) {
    if ($NoPrompt) { throw 'در حالت NoPrompt پارامتر Mode لازم است.' }
    $choice = Read-Host 'برای بکاپ B و برای بازیابی R را وارد کنید'
    if ($choice -match '^[Rr]') { $Mode = 'Restore' } else { $Mode = 'Backup' }
}
if (-not $ProjectRoot) {
    if ($NoPrompt) { throw 'پارامتر ProjectRoot در حالت NoPrompt لازم است.' }
    $ProjectRoot = Select-Folder 'پوشهٔ اصلی پروژه را انتخاب کنید (یا مستقیماً پوشهٔ language-school را)'
}

if ($Mode -eq 'Backup') {
    if (-not $Destination) {
        if ($NoPrompt) { throw 'پارامتر Destination برای بکاپ زمان‌بندی‌شده لازم است.' }
        $Destination = Select-Folder 'پوشهٔ دلخواه ذخیرهٔ فایل ZIP پشتیبان را انتخاب کنید؛ ترجیحاً درایو دیگری'
    }
    $arguments = @($tool, 'backup', '--project-root', $ProjectRoot, '--destination', $Destination, '--mode', $BackupType)
    $configPath = Join-Path $PSScriptRoot 'backup-config.json'
    if (Test-Path -LiteralPath $configPath -PathType Leaf) { $arguments += @('--config-path', $configPath) }
    $exitCode = Invoke-BackupPython $arguments
    if ($exitCode -ne 0) { throw "تهیهٔ پشتیبان ناموفق بود (کد $exitCode)." }
    exit 0
}

if (-not $ArchivePath) {
    if ($NoPrompt) { throw 'پارامتر ArchivePath برای بازیابی در حالت NoPrompt لازم است.' }
    Add-Type -AssemblyName System.Windows.Forms
    $picker = New-Object System.Windows.Forms.OpenFileDialog
    $picker.Title = 'فایل ZIP پشتیبان را انتخاب کنید'
    $picker.Filter = 'بکاپ سامانه (*.zip;*.enc)|*.zip;*.enc|همهٔ فایل‌ها (*.*)|*.*'
    $picker.Multiselect = $false
    if ($picker.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { throw 'انتخاب فایل پشتیبان لغو شد.' }
    $ArchivePath = $picker.FileName
}

if (-not $NoPrompt) {
    Write-Host ''
    Write-Host 'هشدار: بازیابی، دیتابیس و پوشهٔ رسانهٔ فعلی را با داده‌های داخل فایل پشتیبان جایگزین می‌کند؛ اگر ZIP از نوع full باشد، فایل‌های سورس پروژه نیز جایگزین می‌شوند.' -ForegroundColor Yellow
    Write-Host 'پیش از ادامه، سرور/برنامهٔ Django را متوقف کنید.' -ForegroundColor Yellow
    $confirm = Read-Host 'برای تأیید دقیقاً RESTORE بنویسید'
    if ($confirm -cne 'RESTORE') { throw 'بازیابی لغو شد.' }
}
$arguments = @($tool, 'restore', '--project-root', $ProjectRoot, '--archive', $ArchivePath, '--yes')
$exitCode = Invoke-BackupPython $arguments
if ($exitCode -ne 0) { throw "بازیابی ناموفق بود (کد $exitCode)." }
exit 0
