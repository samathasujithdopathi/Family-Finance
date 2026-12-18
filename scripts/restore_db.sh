#!/usr/bin/env bash
set -euo pipefail

# Decrypt and restore an encrypted PostgreSQL backup into a target database.
# Usage: ./scripts/restore_db.sh /path/to/db_TIMESTAMP.dump.enc target_db_name

ENC_FILE="${1:?Provide encrypted .dump.enc path}"
TARGET_DB="${2:?Provide target PostgreSQL database name}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"

: "${BACKUP_ENCRYPTION_PASSPHRASE:?BACKUP_ENCRYPTION_PASSPHRASE must be set}"
: "${POSTGRES_USER:?POSTGRES_USER must be set}"

sha256sum -c "${ENC_FILE}.sha256"

TMP_DUMP="$(mktemp)"
trap 'rm -f "$TMP_DUMP"' EXIT

openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 \
  -in "$ENC_FILE" -out "$TMP_DUMP" -pass env:BACKUP_ENCRYPTION_PASSPHRASE

docker compose -f "$COMPOSE_FILE" exec -T postgres \
  psql -U "$POSTGRES_USER" -d postgres -c "DROP DATABASE IF EXISTS \"$TARGET_DB\";"
docker compose -f "$COMPOSE_FILE" exec -T postgres \
  psql -U "$POSTGRES_USER" -d postgres -c "CREATE DATABASE \"$TARGET_DB\";"

docker compose -f "$COMPOSE_FILE" exec -T postgres \
  pg_restore -U "$POSTGRES_USER" -d "$TARGET_DB" --no-owner --no-privileges < "$TMP_DUMP"

echo "Restored backup into database: $TARGET_DB"
