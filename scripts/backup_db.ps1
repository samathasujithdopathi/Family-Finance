param(
    [Parameter(Mandatory = $true)]
    [string]$PostgresContainer,
    [string]$PostgresUser = "family_finance",
    [string]$PostgresDb = "family_finance",
    [string]$BackupDir = ".\backups"
)

$ErrorActionPreference = "Stop"
if (-not $env:BACKUP_ENCRYPTION_PASSPHRASE) {
    throw "Set BACKUP_ENCRYPTION_PASSPHRASE environment variable before running backup."
}

New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null
$timestamp = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ")
$plainDump = Join-Path $BackupDir "db_$timestamp.dump"
$encDump = Join-Path $BackupDir "db_$timestamp.dump.enc"

docker exec $PostgresContainer pg_dump -U $PostgresUser -d $PostgresDb -Fc > $plainDump
if ($LASTEXITCODE -ne 0) { throw "pg_dump failed" }

# Encrypt via Python AES-compatible authenticated stream in core.crypto when OpenSSL is absent.
python -c "import pathlib, sys; from core.crypto import encrypt_secret; data = pathlib.Path(sys.argv[1]).read_bytes(); import base64; pathlib.Path(sys.argv[2]).write_text(encrypt_secret(base64.b64encode(data).decode('ascii')), encoding='ascii')" $plainDump $encDump
Remove-Item $plainDump -Force

$hash = (Get-FileHash -Algorithm SHA256 $encDump).Hash.ToLower()
"$hash  $(Split-Path -Leaf $encDump)" | Set-Content "$encDump.sha256"
Write-Host "Encrypted backup created: $encDump"
