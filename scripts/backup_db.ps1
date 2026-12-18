param(
    [Parameter(Mandatory = $true)]
    [string]$PostgresContainer,
    [string]$PostgresUser = "family_finance",
    [string]$PostgresDb = "family_finance",
    [string]$BackupDir = ".\backups",
    [string]$UploadsPath = ".\private_uploads",
    [int]$RetentionDays = 30
)

$ErrorActionPreference = "Stop"
if (-not $env:BACKUP_ENCRYPTION_PASSPHRASE) {
    throw "Set BACKUP_ENCRYPTION_PASSPHRASE environment variable before running backup."
}

$cipherScript = Join-Path $PSScriptRoot "backup_cipher.py"
New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null
$timestamp = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ")
$encDump = Join-Path $BackupDir "db_$timestamp.dump.enc"
$encUploads = Join-Path $BackupDir "uploads_$timestamp.tar.enc"

# Stream pg_dump directly into AES-256-GCM encryption via BACKUP_ENCRYPTION_PASSPHRASE (zero plaintext dump on disk).
python $cipherScript encrypt-cmd --out $encDump -- docker exec $PostgresContainer pg_dump -U $PostgresUser -d $PostgresDb -Fc
if ($LASTEXITCODE -ne 0) { throw "Encrypted database backup failed." }

python $cipherScript verify --in $encDump
if ($LASTEXITCODE -ne 0) { throw "Encrypted database backup verification failed." }

if (Test-Path $UploadsPath) {
    python -c "import io, os, pathlib, sys, tarfile; sys.path.insert(0, str(pathlib.Path(sys.argv[1]).parent)); from backup_cipher import _encrypt_stream; buf = io.BytesIO(); tf = tarfile.open(fileobj=buf, mode='w'); root = pathlib.Path(sys.argv[2]); [tf.add(p, arcname=p.relative_to(root).as_posix()) for p in root.rglob('*')]; tf.close(); buf.seek(0); _encrypt_stream(buf, pathlib.Path(sys.argv[3]))" $cipherScript $UploadsPath $encUploads
    if ($LASTEXITCODE -ne 0) { throw "Encrypted private uploads backup failed." }

    python $cipherScript verify --in $encUploads
    if ($LASTEXITCODE -ne 0) { throw "Encrypted private uploads verification failed." }
    Write-Host "Encrypted uploads backup verified: $encUploads"
}

$cutoff = (Get-Date).AddDays(-$RetentionDays)
Get-ChildItem -Path $BackupDir -File | Where-Object {
    ($_.Name -like "db_*.dump.enc*" -or $_.Name -like "uploads_*.tar.enc*") -and $_.LastWriteTimeUtc -lt $cutoff.ToUniversalTime()
} | Remove-Item -Force

Write-Host "Encrypted DB backup verified: $encDump"
