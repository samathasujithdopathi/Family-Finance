#!/usr/bin/env bash
set -euo pipefail
umask 077

# Streaming AES-256-GCM authenticated backup of PostgreSQL + private_uploads.
# Never writes unencrypted database dumps or upload tarballs to persistent disk.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/family_finance}"
RETENTION_DAYS="${RETENTION_DAYS:-30}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"

: "${BACKUP_ENCRYPTION_PASSPHRASE:?BACKUP_ENCRYPTION_PASSPHRASE must be set}"
: "${POSTGRES_USER:?POSTGRES_USER must be set}"
: "${POSTGRES_DB:?POSTGRES_DB must be set}"

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

ENC_DUMP="$BACKUP_DIR/db_${TIMESTAMP}.dump.enc"
ENC_UPLOADS="$BACKUP_DIR/uploads_${TIMESTAMP}.tar.enc"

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

encrypt_stdin_to_file() {
  local out_file="$1"
  if has_host_cipher; then
    python3 "$SCRIPT_DIR/backup_cipher.py" encrypt --out "$out_file"
    return
  fi
  local tmp_file="${out_file}.tmp.$$"
  rm -f "$tmp_file"
  if ! run_container_cipher encrypt --out - > "$tmp_file"; then
    rm -f "$tmp_file"
    return 1
  fi
  chmod 600 "$tmp_file"
  mv "$tmp_file" "$out_file"
  (cd "$(dirname "$out_file")" && sha256sum "$(basename "$out_file")" > "$(basename "$out_file").sha256")
  chmod 600 "$out_file" "${out_file}.sha256"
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

if [ -n "${POSTGRES_CONTAINER:-}" ]; then
  docker exec "$POSTGRES_CONTAINER" \
    pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc | encrypt_stdin_to_file "$ENC_DUMP"
else
  docker compose -f "$COMPOSE_FILE" exec -T postgres \
    pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc | encrypt_stdin_to_file "$ENC_DUMP"
fi

if [ -n "${UPLOADS_SOURCE_DIR:-}" ]; then
  tar -C "$UPLOADS_SOURCE_DIR" -cf - . | encrypt_stdin_to_file "$ENC_UPLOADS"
elif [ -n "${WEB_CONTAINER:-}" ]; then
  docker exec "$WEB_CONTAINER" \
    tar -C /app/private_uploads -cf - . | encrypt_stdin_to_file "$ENC_UPLOADS"
else
  docker compose -f "$COMPOSE_FILE" exec -T web \
    tar -C /app/private_uploads -cf - . | encrypt_stdin_to_file "$ENC_UPLOADS"
fi

chmod 600 "$ENC_DUMP" "${ENC_DUMP}.sha256" "$ENC_UPLOADS" "${ENC_UPLOADS}.sha256"

# Verify SHA-256 and full AEAD decryption integrity in memory (no plaintext written).
verify_encrypted_file "$ENC_DUMP"
verify_encrypted_file "$ENC_UPLOADS"

# Prune historical encrypted backups and checksums past retention window.
find "$BACKUP_DIR" \( -name "db_*.dump.enc*" -o -name "uploads_*.tar.enc*" \) \
  -mtime +"$RETENTION_DAYS" -delete

echo "Encrypted DB backup verified: $ENC_DUMP"
echo "Encrypted uploads backup verified: $ENC_UPLOADS"
echo "Sync $BACKUP_DIR off-VPS to external encrypted storage."
