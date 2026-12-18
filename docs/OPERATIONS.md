# Operations, Deployment, Backup & Recovery — Family Finance Vault

## 1. Production Stack (Ubuntu VPS)

- **Containers (`docker-compose.prod.yml`):**
  - `postgres` (`postgres:17-alpine`): connected exclusively to `db_internal` (`internal: true`), zero host ports published, persistent `postgres_data` volume.
  - `web` (Python 3.12 non-root `appuser` running Gunicorn WSGI via `scripts/entrypoint.sh`): connected only to `app_internal` (`internal: true`) and `db_internal`; mounts `private_uploads:/app/private_uploads` and `staticfiles_data:/app/staticfiles`; `.dockerignore` blocks `.env`, `.git`, local backups, and uploads from entering the image.
  - `caddy` (`caddy:2-alpine`): binds ports `80`/`443` on `edge`, reaches `web:8000` over `app_internal`, serves hashed static assets from `staticfiles_data:/srv/static:ro`, manages automatic TLS (`caddy_data`/`caddy_config`), and injects `X-Forwarded-Proto` + overwritten `X-Real-IP {remote_host}`.
- **Healthcheck & static refresh:**
  - `Dockerfile` `HEALTHCHECK` queries `http://127.0.0.1:8000/health/ready/` using an explicit host from `DJANGO_ALLOWED_HOSTS` (with `SECURE_REDIRECT_EXEMPT = [r"^health(?:/ready)?/$"]` in `config/settings/production.py`).
  - `scripts/entrypoint.sh` executes `python manage.py collectstatic --noinput --clear` automatically before starting `gunicorn` so `staticfiles_data` updates cleanly with `ManifestStaticFilesStorage` hashed files on every deploy.

## 2. VPS Hardening & Initial Deployment

1. **SSH:** Disable password authentication (`PasswordAuthentication no`), permit key-based login only, disable root SSH login (`PermitRootLogin no`).
2. **Firewall (`ufw`):** Allow only SSH (`22/tcp` or restricted admin IP), HTTP (`80/tcp`), and HTTPS (`443/tcp`). Never expose PostgreSQL (`5432`/`5433`) publicly.
3. **Production `.env` (`chmod 600 .env`, never committed to Git):**
   Configure real non-placeholder values for all required fail-closed production variables:
   - `DJANGO_SECRET_KEY`: >= 50 random characters (avoids `security.W009`, distinct from FEK)
   - `DJANGO_FIELD_ENCRYPTION_KEY`: >= 16 random characters (dedicated key for `MultiFernet` TOTP secret encryption; supports comma-separated `<new>,<old>` keys during rotation)
   - `DJANGO_ALLOWED_HOSTS`: exact hostname(s), e.g. `finance.example.com` (`*` forbidden)
   - `DJANGO_CSRF_TRUSTED_ORIGINS`: explicit `https://` origin(s), e.g. `https://finance.example.com`
   - `APP_DOMAIN`: `finance.example.com`
   - `POSTGRES_DB`, `POSTGRES_USER`, strong `POSTGRES_PASSWORD`
   - `BACKUP_ENCRYPTION_PASSPHRASE`: >= 12 random characters stored separately from backup files
4. **Initial deployment:**
   ```bash
   docker compose -f docker-compose.prod.yml up -d --build
   docker compose -f docker-compose.prod.yml exec web python manage.py migrate --noinput
   docker compose -f docker-compose.prod.yml exec web python manage.py check --deploy --settings=config.settings.production
   docker compose -f docker-compose.prod.yml exec web python manage.py bootstrap_household
   docker compose -f docker-compose.prod.yml exec web python manage.py add_household_member
   ```
   Wait for `docker inspect --format "{{.State.Health.Status}}" <web-container>` to report `healthy`, then verify `https://$APP_DOMAIN/health/ready/` returns `{"status": "ok", "database": "ok"}`. First login by each user enforces password rotation followed by mandatory TOTP authenticator enrollment (`/security/mfa/setup/`).
5. **In-app reminder check cron (optional):**
   `0 8 * * * cd /opt/family_finance && docker compose -f docker-compose.prod.yml exec -T web python manage.py check_reminders`

## 3. Streaming Authenticated Backups & Off-VPS Storage

- **`scripts/backup_cipher.py`:** Streams `stdin` -> PBKDF2-HMAC-SHA256 (`480,000` iterations) -> chunked `AES-256-GCM` AEAD -> `.enc` + `.enc.sha256` sidecars using `BACKUP_ENCRYPTION_PASSPHRASE` cleanly without writing any unencrypted dumps or tarballs to persistent disk. Supports `--out -` / `--in -` for container-backed runs where host Python lacks `cryptography`.
- **Linux (`scripts/backup_db.sh`):**
  ```bash
  export BACKUP_ENCRYPTION_PASSPHRASE="..."
  export POSTGRES_USER="family_finance"
  export POSTGRES_DB="family_finance"
  export BACKUP_DIR="/var/backups/family_finance"
  ./scripts/backup_db.sh
  ```
  Streams PostgreSQL custom-format dump (`pg_dump -Fc`) into `db_<timestamp>.dump.enc` AND `private_uploads` tarball into `uploads_<timestamp>.tar.enc` (`chmod 600` files inside `chmod 700` `$BACKUP_DIR`), verifies SHA-256 checksums + full AEAD decryption integrity on both artifacts, and prunes files older than `RETENTION_DAYS` (`30`).
- **Windows (`scripts/backup_db.ps1`):**
  ```powershell
  $env:BACKUP_ENCRYPTION_PASSPHRASE = "..."
  .\scripts\backup_db.ps1 -PostgresContainer <pg_container> -PostgresUser family_finance -PostgresDb family_finance -BackupDir .\backups -UploadsPath .\private_uploads
  ```
- **Off-VPS requirement:** Sync `.enc` and `.enc.sha256` artifacts off the VPS daily (`rclone copy` or `rsync` to encrypted external storage / home NAS). Keep `BACKUP_ENCRYPTION_PASSPHRASE` and `DJANGO_FIELD_ENCRYPTION_KEY` in a separate password manager — never store passphrases with backups.

## 4. Combined Recovery & Verification Procedure

Always verify recovery periodically into a **separate** scratch database and scratch uploads directory (never restore blindly over production):

**Linux (`scripts/restore_db.sh`):**
```bash
export BACKUP_ENCRYPTION_PASSPHRASE="..."
export POSTGRES_USER="family_finance"
./scripts/restore_db.sh \
  /var/backups/family_finance/db_YYYYMMDDTHHMMSSZ.dump.enc \
  family_finance_restore_test \
  /var/backups/family_finance/uploads_YYYYMMDDTHHMMSSZ.tar.enc \
  /tmp/ffv_restore_uploads_test
```
Verify restored table counts (`core_household`, `income_incomeentry`, `expenses_expenseentry`, etc.) and receipt file integrity, then remove `/tmp/ffv_restore_uploads_test` and drop `family_finance_restore_test`.

**Windows (`scripts/restore_db.ps1`):**
```powershell
$env:BACKUP_ENCRYPTION_PASSPHRASE = "..."
.\scripts\restore_db.ps1 `
  -EncryptedDumpPath .\backups\db_YYYYMMDDTHHMMSSZ.dump.enc `
  -PostgresContainer <pg_container> `
  -TargetDb family_finance_restore_test `
  -PostgresUser family_finance `
  -EncryptedUploadsPath .\backups\uploads_YYYYMMDDTHHMMSSZ.tar.enc `
  -TargetUploadsDir .\restore_uploads_test
```

## 5. Key Rotation, Updates & Rollback

- **Encryption key rotation:** Set `DJANGO_FIELD_ENCRYPTION_KEY="<NEW_KEY>,<OLD_KEY>"`, restart `web`, run `docker compose -f docker-compose.prod.yml exec web python manage.py rotate_encryption_keys`, confirm `0 re-encrypted` on re-run, remove `<OLD_KEY>`, and restart `web`.
- **Application upgrades:**
  1. Run an immediate pre-upgrade encrypted backup (`./scripts/backup_db.sh`).
  2. Pull the verified release commit and inspect pending migrations (`docker compose -f docker-compose.prod.yml exec web python manage.py showmigrations`).
  3. Run `docker compose -f docker-compose.prod.yml up -d --build web` (`scripts/entrypoint.sh` refreshes `staticfiles_data` automatically), run `migrate --noinput`, confirm container `healthy`, and verify `https://$APP_DOMAIN/health/ready/`.
- **Rollback:** Check out the previous verified Git commit, rebuild `web`, and restore pre-upgrade DB + uploads from the encrypted backup only if an incompatible schema change was applied.
