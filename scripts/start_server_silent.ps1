# Bitkub Bot silent auto-starter for Windows Task Scheduler (BitkubBot-AutoStart)
$ErrorActionPreference = 'SilentlyContinue'
$ProjectDir = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectDir

# Skip if already healthy on port 4500
try {
    $resp = Invoke-WebRequest -Uri 'http://127.0.0.1:4500/health' -UseBasicParsing -TimeoutSec 3
    if ($resp.StatusCode -eq 200) {
        exit 0
    }
} catch {}

$env:OPEN_BROWSER = '0'
$env:PYTHONUNBUFFERED = '1'

$LogDir = Join-Path $ProjectDir 'logs'
if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}
$OutLog = Join-Path $LogDir 'waitress_stdout.log'
$ErrLog = Join-Path $LogDir 'waitress_stderr.log'

$PythonExe = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $PythonExe) { $PythonExe = 'python' }

Start-Process -FilePath $PythonExe `
    -ArgumentList '-u', 'run.py' `
    -WorkingDirectory $ProjectDir `
    -WindowStyle Hidden `
    -RedirectStandardOutput $OutLog `
    -RedirectStandardError $ErrLog
