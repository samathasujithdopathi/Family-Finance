# Operations, Deployment, Backup & Recovery — Family Finance Vault

## Production Stack (Ubuntu VPS)

- **Containers:** `postgres:17-alpine` (internal Docker network only, no published ports), `web` (Python 3.12 non-root `appuser` running Gunicorn WSGI), `caddy:2-alpine` (ports `80`/`443`, automatic HTTPS TLS, reverse proxy to `web:8000`).
- **Files:** `Dockerfile`, `docker-compose.prod.yml`, `Caddyfile`, `config/settings/production.py`.

## VPS Hardening Checklist

1. **SSH:** Disable password authentication (`PasswordAuthentication no`), permit key-based login only, disable root SSH login (`PermitRootLogin no`).
2. **Firewall (`ufw`):** Allow only SSH (`22/tcp` or custom restricted IP), HTTP (`80/tcp`), and HTTPS (`443/tcp`). Never expose PostgreSQL (`5432`/`5433`) publicly.
3. **Environment secrets (`.env`):** Set strong random `DJANGO_SECRET_KEY`, `DJANGO_FIELD_ENCRYPTION_KEY`, `POSTGRES_PASSWORD`, `BACKUP_ENCRYPTION_PASSPHRASE`, real `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS`, and `APP_DOMAIN`. Restrict file permissions (`chmod 600 .env`).
4. **Initial deployment:**
   ```bash
   docker compose -f docker-compose.prod.yml up -d --build
   docker compose -f docker-compose.prod.yml exec web python manage.py migrate --noinput
   docker compose -f docker-compose.prod.yml exec web python manage.py check --deploy --settings=config.settings.production
   docker compose -f docker-compose.prod.yml exec web python manage.py bootstrap_household
   docker compose -f docker-compose.prod.yml exec web python manage.py add_household_member
   ```
5. **In-app reminder check cron (optional):**
   `0 8 * * * cd /opt/family_finance && docker compose -f docker-compose.prod.yml exec -T web python manage.py check_reminders`

## Automated Encrypted Backups & Off-VPS Storage

- Run `scripts/backup_db.sh` daily via cron or systemd timer (also back up `private_uploads` volume as encrypted tarballs).
- Backups are dumped with `pg_dump -Fc`, encrypted with AES-256-CBC PBKDF2 (`openssl enc`), checksummed (`.sha256`), and pruned after retention (`RETENTION_DAYS=30`).
- **Off-VPS requirement:** Sync encrypted `.enc` and `.sha256` files off the VPS daily (`rclone copy` or `rsync` to external encrypted object storage/NAS). Keep `BACKUP_ENCRYPTION_PASSPHRASE` separately in a password manager — never store the passphrase alongside the off-VPS backup files.

## Restore & Verification Procedure

Test restoration periodically into a separate scratch database (never overwrite production blindly):
```bash
export BACKUP_ENCRYPTION_PASSPHRASE="..."
export POSTGRES_USER="family_finance"
./scripts/restore_db.sh /var/backups/family_finance/db_YYYYMMDDTHHMMSSZ.dump.enc family_finance_restore_test
```
Verify restored table counts (`core_household`, `income_incomeentry`, `expenses_expenseentry`, etc.) and drop `family_finance_restore_test` after verification.

## Updates & Rollback

1. Take an immediate pre-upgrade encrypted backup (`./scripts/backup_db.sh`).
2. Pull verified release commit, rebuild `web`, and inspect migrations (`python manage.py showmigrations`).
3. Run `docker compose -f docker-compose.prod.yml up -d --build web` and `python manage.py migrate --noinput`, then verify `https://$APP_DOMAIN/health/ready/`.
4. To roll back, check out the previous Git tag/commit, rebuild `web`, and restore the pre-upgrade encrypted backup only if an irreversible schema change occurred.
