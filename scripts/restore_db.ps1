param(
    [Parameter(Mandatory = $true)]
    [string]$EncryptedDumpPath,
    [Parameter(Mandatory = $true)]
    [string]$PostgresContainer,
    [Parameter(Mandatory = $true)]
    [string]$TargetDb,
    [string]$PostgresUser = "family_finance",
    [string]$EncryptedUploadsPath = "",
    [string]$TargetUploadsDir = ""
)

$ErrorActionPreference = "Stop"
if (-not $env:BACKUP_ENCRYPTION_PASSPHRASE) {
    throw "Set BACKUP_ENCRYPTION_PASSPHRASE environment variable before restoring backup."
}

$cipherScript = Join-Path $PSScriptRoot "backup_cipher.py"
if (-not (Test-Path $EncryptedDumpPath)) {
    throw "Encrypted dump file not found: $EncryptedDumpPath"
}

python $cipherScript verify --in $EncryptedDumpPath
if ($LASTEXITCODE -ne 0) { throw "Encrypted dump integrity verification failed." }

$safeDbIdent = $TargetDb.Replace('"', '""')
docker exec $PostgresContainer psql -U $PostgresUser -d postgres -c "DROP DATABASE IF EXISTS `"$safeDbIdent`";"
if ($LASTEXITCODE -ne 0) { throw "Failed to drop scratch/target database $TargetDb." }
docker exec $PostgresContainer psql -U $PostgresUser -d postgres -c "CREATE DATABASE `"$safeDbIdent`";"
if ($LASTEXITCODE -ne 0) { throw "Failed to create scratch/target database $TargetDb." }

python $cipherScript decrypt-cmd --in $EncryptedDumpPath -- docker exec -i $PostgresContainer pg_restore -U $PostgresUser -d $TargetDb --no-owner --no-privileges
if ($LASTEXITCODE -ne 0) { throw "Encrypted pg_restore failed." }

Write-Host "Restored encrypted DB backup into: $TargetDb"

if ($EncryptedUploadsPath -and (Test-Path $EncryptedUploadsPath)) {
    if (-not $TargetUploadsDir) {
        throw "Provide -TargetUploadsDir when restoring encrypted private uploads."
    }
    python $cipherScript verify --in $EncryptedUploadsPath
    if ($LASTEXITCODE -ne 0) { throw "Encrypted uploads integrity verification failed." }

    New-Item -ItemType Directory -Force -Path $TargetUploadsDir | Out-Null
    python -c "import io, pathlib, sys, tarfile; sys.path.insert(0, str(pathlib.Path(sys.argv[1]).parent)); from backup_cipher import _decrypt_stream; buf = io.BytesIO(); _decrypt_stream(pathlib.Path(sys.argv[2]), buf, verify_sha=True); buf.seek(0); tf = tarfile.open(fileobj=buf, mode='r:'); tf.extractall(path=sys.argv[3], filter='data'); tf.close()" $cipherScript $EncryptedUploadsPath $TargetUploadsDir
    if ($LASTEXITCODE -ne 0) { throw "Encrypted uploads restore failed." }
    Write-Host "Restored private uploads into: $TargetUploadsDir"
}
