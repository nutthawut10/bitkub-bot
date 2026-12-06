# Bitkub Bot automated MySQL backup script (14-day retention)
$ErrorActionPreference = 'Stop'
$ProjectDir = Split-Path -Parent $PSScriptRoot
$EnvFile = Join-Path $ProjectDir '.env'
$BackupDir = Join-Path $ProjectDir 'backups'

if (-not (Test-Path $BackupDir)) {
    New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
}

# Parse DATABASE_URL from .env
$DbUrl = $env:DATABASE_URL
if (-not $DbUrl -and (Test-Path $EnvFile)) {
    Get-Content $EnvFile | ForEach-Object {
        if ($_ -match '^\s*DATABASE_URL\s*=\s*(.+?)\s*$') {
            $DbUrl = $Matches[1].Trim('"').Trim("'")
        }
    }
}

$Timestamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$SqlPath = Join-Path $BackupDir "bitkub_bot_$Timestamp.sql"
$ZipPath = Join-Path $BackupDir "bitkub_bot_$Timestamp.zip"

# Locate mysqldump
$Mysqldump = (Get-Command mysqldump -ErrorAction SilentlyContinue).Source
if (-not $Mysqldump) {
    $Candidates = @(
        'C:\Program Files\MariaDB 11.2\bin\mysqldump.exe',
        'C:\Program Files\MySQL\MySQL Server 8.0\bin\mysqldump.exe',
        'C:\xampp\mysql\bin\mysqldump.exe'
    )
    foreach ($c in $Candidates) {
        if (Test-Path $c) { $Mysqldump = $c; break }
    }
}

if ($DbUrl -and $DbUrl -match 'mysql(\+\w+)?://([^:]+):([^@]*)@([^:/]+)(?::(\d+))?/([^?]+)' -and $Mysqldump) {
    $DbUser = [Uri]::UnescapeDataString($Matches[2])
    $DbPass = [Uri]::UnescapeDataString($Matches[3])
    $DbHost = $Matches[4]
    $DbPort = if ($Matches[5]) { $Matches[5] } else { '3306' }
    $DbName = $Matches[6]

    $env:MYSQL_PWD = $DbPass
    try {
        & $Mysqldump --host=$DbHost --port=$DbPort --user=$DbUser --single-transaction --routines --triggers $DbName | Out-File -FilePath $SqlPath -Encoding utf8
    } finally {
        Remove-Item Env:MYSQL_PWD -ErrorAction SilentlyContinue
    }
    Compress-Archive -Path $SqlPath -DestinationPath $ZipPath -Force
    Remove-Item $SqlPath -Force
    Write-Output "BACKUP_OK: $ZipPath"
} else {
    # Fallback: SQLite copy or Python JSON dump
    $PythonExe = (Get-Command python -ErrorAction SilentlyContinue).Source
    if (-not $PythonExe) { $PythonExe = 'python' }
    & $PythonExe -c "import os, json; from app import create_app, db; from sqlalchemy import inspect, text; app=create_app(); ctx=app.app_context(); ctx.push(); insp=inspect(db.engine); data={t:[dict(r._mapping) for r in db.session.execute(text(f'SELECT * FROM {t}'))] for t in insp.get_table_names()}; open(r'$SqlPath.json','w',encoding='utf-8').write(json.dumps(data, default=str))"
    Compress-Archive -Path "$SqlPath.json" -DestinationPath $ZipPath -Force
    Remove-Item "$SqlPath.json" -Force
    Write-Output "BACKUP_FALLBACK_OK: $ZipPath"
}

# Prune backups older than 14 days
Get-ChildItem -Path $BackupDir -Filter 'bitkub_bot_*.zip' | Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-14) } | Remove-Item -Force
