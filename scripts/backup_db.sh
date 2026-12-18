#!/usr/bin/env bash
set -euo pipefail

# Encrypted PostgreSQL + private_uploads backup script for Ubuntu VPS.
# Requires BACKUP_ENCRYPTION_PASSPHRASE in environment (never committed).

BACKUP_DIR="${BACKUP_DIR:-/var/backups/family_finance}"
RETENTION_DAYS="${RETENTION_DAYS:-30}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"

: "${BACKUP_ENCRYPTION_PASSPHRASE:?BACKUP_ENCRYPTION_PASSPHRASE must be set}"
: "${POSTGRES_USER:?POSTGRES_USER must be set}"
: "${POSTGRES_DB:?POSTGRES_DB must be set}"

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

PLAIN_DUMP="$BACKUP_DIR/db_${TIMESTAMP}.dump"
ENC_DUMP="$BACKUP_DIR/db_${TIMESTAMP}.dump.enc"

docker compose -f "$COMPOSE_FILE" exec -T postgres \
  pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > "$PLAIN_DUMP"

openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt \
  -in "$PLAIN_DUMP" -out "$ENC_DUMP" -pass env:BACKUP_ENCRYPTION_PASSPHRASE
rm -f "$PLAIN_DUMP"

sha256sum "$ENC_DUMP" > "${ENC_DUMP}.sha256"
chmod 600 "$ENC_DUMP" "${ENC_DUMP}.sha256"

# Prune backups older than retention window.
find "$BACKUP_DIR" -name "db_*.dump.enc*" -mtime +"$RETENTION_DAYS" -delete

echo "Encrypted backup created: $ENC_DUMP"
echo "Sync $BACKUP_DIR off-VPS to encrypted remote storage (e.g. rclone copy)."
