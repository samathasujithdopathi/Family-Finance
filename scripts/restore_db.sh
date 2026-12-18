#!/usr/bin/env bash
set -euo pipefail
umask 077

# Verify, decrypt in-stream, and restore encrypted PostgreSQL backup (+ optional private_uploads).
# Usage:
#   ./scripts/restore_db.sh /path/to/db_TIMESTAMP.dump.enc target_db_name [/path/to/uploads_TIMESTAMP.tar.enc] [target_uploads_dir]

ENC_FILE="${1:?Provide encrypted db_*.dump.enc path}"
TARGET_DB="${2:?Provide target PostgreSQL database name}"
ENC_UPLOADS="${3:-}"
TARGET_UPLOADS_DIR="${4:-}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"

: "${BACKUP_ENCRYPTION_PASSPHRASE:?BACKUP_ENCRYPTION_PASSPHRASE must be set}"
: "${POSTGRES_USER:?POSTGRES_USER must be set}"

has_host_cipher() {
  command -v python3 >/dev/null 2>&1 && python3 -c "import cryptography" 2>/dev/null
}

run_container_cipher() {
  if [ -n "${CIPHER_DOCKER_CONTAINER:-}" ]; then
    docker exec -i -e BACKUP_ENCRYPTION_PASSPHRASE="$BACKUP_ENCRYPTION_PASSPHRASE" \
      "$CIPHER_DOCKER_CONTAINER" python /app/scripts/backup_cipher.py "$@"
  else
    docker compose -f "$COMPOSE_FILE" exec -T \
      -e BACKUP_ENCRYPTION_PASSPHRASE="$BACKUP_ENCRYPTION_PASSPHRASE" \
      web python /app/scripts/backup_cipher.py "$@"
  fi
}

verify_encrypted_file() {
  local enc_file="$1"
  if has_host_cipher; then
    python3 "$SCRIPT_DIR/backup_cipher.py" verify --in "$enc_file"
    return
  fi
  (cd "$(dirname "$enc_file")" && sha256sum -c "$(basename "$enc_file").sha256")
  run_container_cipher verify --in - --skip-sha < "$enc_file"
}

decrypt_encrypted_file() {
  local enc_file="$1"
  if has_host_cipher; then
    python3 "$SCRIPT_DIR/backup_cipher.py" decrypt --in "$enc_file"
    return
  fi
  (cd "$(dirname "$enc_file")" && sha256sum -c "$(basename "$enc_file").sha256") >&2
  run_container_cipher decrypt --in - --skip-sha < "$enc_file"
}

pg_exec() {
  if [ -n "${POSTGRES_CONTAINER:-}" ]; then
    docker exec -i "$POSTGRES_CONTAINER" "$@"
  else
    docker compose -f "$COMPOSE_FILE" exec -T postgres "$@"
  fi
}

verify_encrypted_file "$ENC_FILE"

# Wait: pass via stdin so psql expands :'target_db' and \gexec cleanly.
printf "SELECT format('DROP DATABASE IF EXISTS %%I', :'target_db') \\gexec\nSELECT format('CREATE DATABASE %%I', :'target_db') \\gexec\n" | \
  pg_exec psql -U "$POSTGRES_USER" -d postgres -v ON_ERROR_STOP=1 -v target_db="$TARGET_DB"

decrypt_encrypted_file "$ENC_FILE" | \
  pg_exec pg_restore -U "$POSTGRES_USER" -d "$TARGET_DB" --no-owner --no-privileges

echo "Restored encrypted DB backup into scratch/target database: $TARGET_DB"

if [ -n "$ENC_UPLOADS" ]; then
  verify_encrypted_file "$ENC_UPLOADS"
  if [ -n "$TARGET_UPLOADS_DIR" ]; then
    mkdir -p "$TARGET_UPLOADS_DIR"
    chmod 700 "$TARGET_UPLOADS_DIR"
    decrypt_encrypted_file "$ENC_UPLOADS" | tar -C "$TARGET_UPLOADS_DIR" -xf -
    echo "Restored private uploads into directory: $TARGET_UPLOADS_DIR"
  elif [ -n "${WEB_CONTAINER:-}" ]; then
    decrypt_encrypted_file "$ENC_UPLOADS" | \
      docker exec -i "$WEB_CONTAINER" tar -C /app/private_uploads -xf -
    echo "Restored private uploads into container: $WEB_CONTAINER"
  else
    decrypt_encrypted_file "$ENC_UPLOADS" | \
      docker compose -f "$COMPOSE_FILE" exec -T web tar -C /app/private_uploads -xf -
    echo "Restored private uploads into compose web service"
  fi
fi
