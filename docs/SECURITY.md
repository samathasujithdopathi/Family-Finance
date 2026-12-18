# Security Architecture & Threat Model — Family Finance Vault

## 1. Access Control & Authentication

- **No public registration:** Accounts are provisioned exclusively via interactive management commands (`bootstrap_household`, `add_household_member`) enforcing a strict maximum of two active members per household (`OWNER` + `MEMBER`).
- **Database-level membership cap:** `core.models.HouseholdMembership` enforces PostgreSQL constraints `household_membership_role_valid` (`OWNER`/`MEMBER` only), `one_active_owner_per_household`, and `one_active_member_per_household`, preventing concurrent or ORM bypasses from adding more than two active accounts per household while preserving inactive historical membership records.
- **Mandatory password rotation:** Newly provisioned accounts receive `must_change_password=True`, enforced by `household_member_required` and `HouseholdDetailView` across all household views.
- **Mandatory MFA in production (`ENFORCE_MANDATORY_MFA = True`):**
  - `config/settings/production.py` requires confirmed RFC 6238 TOTP MFA (`UserTOTPDevice`) for both owner and member accounts before granting access to household financial modules (`core/access.py`).
  - `SecureLoginView` and `PasswordChangeView.get_success_url` route unenrolled users to `/security/mfa/setup/` immediately after password verification/rotation.
  - TOTP verification enforces monotonic step replay protection (`last_verified_step`) and supports 8 single-use PBKDF2-hashed recovery codes (`TOTPRecoveryCode`).
  - Disabling/resetting MFA (`/security/mfa/disable/`) requires **both** the current password **and** a valid TOTP code or unused recovery code. Under `ENFORCE_MANDATORY_MFA = True`, disabling MFA redirects immediately to `/security/mfa/setup/` and keeps financial views locked until a new device is confirmed.
- **Throttling across auth & re-auth endpoints:** Database-backed `LoginAttempt` throttling locks out after `LOGIN_FAILURE_LIMIT` (default `5`) consecutive failures for `LOGIN_LOCKOUT_SECONDS` (default `900` seconds) across `SecureLoginView`, `MFAVerifyView`, `PasswordChangeView` (`old_password` failures), and `mfa_disable` (HTTP `429`), recording `auth.lockout` `AuditEvent` entries without storing plaintext credentials.
- **Reverse-proxy IP trust hardening:** When `TRUST_PROXY_IP = True` in production, `Caddyfile` overwrites `X-Real-IP` with Caddy's actual peer `{remote_host}`. `core/security.py:get_client_ip` parses/validates `HTTP_X_REAL_IP` first, falling back only to the **rightmost** valid IP in `X-Forwarded-For` (proxy-appended hop) and never trusting client-spoofable leftmost hops. When `TRUST_PROXY_IP = False`, proxy headers are ignored and `REMOTE_ADDR` is used directly.
- **Django Admin disabled in production:** `config/settings/production.py` forces `ENABLE_DJANGO_ADMIN = False`, and `config/urls.py` mounts `/admin/` only when both `DEBUG = True` and `ENABLE_DJANGO_ADMIN = True` are set.
- **Session & cookie hygiene:** `SESSION_COOKIE_AGE = 1800` (30-minute sliding inactivity timeout), `SESSION_COOKIE_HTTPONLY = True`, `SameSite = Lax`, and `SESSION_COOKIE_SECURE = True` / `CSRF_COOKIE_SECURE = True` / `SECURE_SSL_REDIRECT = True` / HSTS (`31536000` seconds, preload) in production.

## 2. Cryptographic Protection, Key Backup & Rotation

- **TOTP secrets at rest (`core/crypto.py`):** Encrypted with `cryptography.fernet.MultiFernet` using keys derived via `HKDF-SHA256` from `DJANGO_FIELD_ENCRYPTION_KEY` (stored with `fernet:v1:` token prefix inside `UserTOTPDevice.encrypted_secret`).
- **No `SECRET_KEY` fallback:** `core/crypto.py` raises `ImproperlyConfigured` if `FIELD_ENCRYPTION_KEY` is empty and never falls back to `DJANGO_SECRET_KEY`. Development convenience fallback exists strictly inside `config/settings/development.py` (`DEBUG = True`).
- **Non-destructive legacy upgrade:** Migration `core/migrations/0003_migrate_totp_secrets_to_fernet.py` converts pre-existing legacy tokens to `fernet:v1:` atomically without deleting or resetting `UserTOTPDevice` or `TOTPRecoveryCode` records (`DJANGO_LEGACY_FIELD_ENCRYPTION_KEY` supported if historical keys differ).
- **Backup encryption separation:** Encrypted database and upload backups (`scripts/backup_cipher.py`) use chunked streaming PBKDF2-HMAC-SHA256 (`480,000` iterations) + `AES-256-GCM` authenticated encryption keyed strictly by `BACKUP_ENCRYPTION_PASSPHRASE` — completely independent from `DJANGO_SECRET_KEY` and `DJANGO_FIELD_ENCRYPTION_KEY`.
- **Fail-closed production startup:** `config/settings/production.py` validates non-empty, non-placeholder values at startup for `DJANGO_SECRET_KEY` (>= 32 chars, recommend >= 50 chars to satisfy `security.W009`), `DJANGO_ALLOWED_HOSTS` (no `*`), `DJANGO_CSRF_TRUSTED_ORIGINS` (`https://` origins only), `DJANGO_FIELD_ENCRYPTION_KEY` (>= 16 chars per key, distinct from `DJANGO_SECRET_KEY`), `POSTGRES_PASSWORD`, and `BACKUP_ENCRYPTION_PASSPHRASE` (>= 12 chars). Startup aborts with `ImproperlyConfigured` if any check fails (skipped only during build-time `manage.py collectstatic`).
- **Key backup & rotation procedure:**
  1. Store `DJANGO_FIELD_ENCRYPTION_KEY` and `BACKUP_ENCRYPTION_PASSPHRASE` separately in the household password manager alongside the PostgreSQL credentials.
  2. To rotate `DJANGO_FIELD_ENCRYPTION_KEY` without breaking enrolled authenticator devices, prepend the new key: `DJANGO_FIELD_ENCRYPTION_KEY="<NEW_KEY>,<OLD_KEY>"`.
  3. Restart the `web` service so `MultiFernet` accepts both keys and encrypts new tokens under `<NEW_KEY>`.
  4. Run `python manage.py rotate_encryption_keys` inside the `web` container to re-encrypt all stored `UserTOTPDevice` records onto `<NEW_KEY>` atomically.
  5. Confirm an idempotent second run prints `0 re-encrypted`, then remove `<OLD_KEY>` from `.env` and restart `web`.

## 3. Household Data Isolation & Historical Integrity

- Every financial model stores a `household` foreign key (`on_delete=models.PROTECT`).
- Every view derives the active household solely from `request.user` via `core.access` (`get_active_membership`, `get_household_object`, `household_member_required`) and never trusts submitted household, account, or category IDs.
- Financial entries are soft-voided (`is_void=True`, mandatory `void_reason`) rather than deleted, with immutable `BalanceAdjustment` history and `core.AuditEvent` entries (no raw financial amounts or secrets in audit payloads).

## 4. Network, Upload, Export & PWA Protections

- **Dual-internal container network isolation (`docker-compose.prod.yml`):** `postgres` attaches solely to `db_internal` (`internal: true`) with zero published host ports and zero internet egress; `web` connects only to `app_internal` (`internal: true`) and `db_internal`; `caddy` bridges `edge` (ports `80`/`443`) to `app_internal`.
- **Docker build exclusion (`.dockerignore`):** Excludes `.env`, `.git`, local `backups/`, `private_uploads/`, and scratch artifacts from the Docker build context.
- **Uploads & safe cleanup:** Private receipt uploads (`core/uploads.py`) and CSV imports cap file size (`2 MB` receipts / `1 MB` CSV), validate extensions and magic bytes (`PDF`, `PNG`, `JPG/JPEG`), store files under `PRIVATE_UPLOAD_ROOT` outside `STATIC_ROOT` using UUID names, guard against path traversal, and serve downloads with `Cache-Control: no-store, private`. Replaced receipt files are deleted only inside `transaction.on_commit` via `delete_unreferenced_receipt` after confirming zero `ExpenseEntry` rows (active or voided) reference the old path.
- **Exports:** CSV exports neutralize spreadsheet formula injection (`=`, `+`, `-`, `@`, `\t`, `\r`); JSON exports serialize exact `Decimal` strings and exclude credentials/tokens.
- **Headers & PWA caching:** `SecurityHeadersAndNoStoreMiddleware` enforces strict CSP (`default-src 'self'`, `script-src 'self'`, `style-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`), `X-Content-Type-Options: nosniff`, `Permissions-Policy`, and `Cache-Control: no-store, private, max-age=0` on authenticated/auth routes. Production serves hashed static files via `ManifestStaticFilesStorage`, and `/sw.js` uses a content-hashed `CACHE_NAME` (`ffv-shell-<12hex>`) caching strictly static shell files and `/offline/`, never private pages or transaction data.

## 5. Threat Model & Limitations

- Ordinary HTTPS (Caddy automatic TLS), isolated PostgreSQL networking, mandatory TOTP MFA, Fernet field encryption of TOTP seeds, and streaming `AES-256-GCM` backups protect data in transit, at rest in external backups, and against casual/web attackers — **they do not provide zero-knowledge hosting**. A compromised VPS root host can observe runtime memory and PostgreSQL tables while the server runs.
- True zero-knowledge client-side encryption is **not** claimed in v1. Implementing end-to-end client-side encryption requires browser-side WebCrypto key derivation, device key wrapping, household key sharing between two users, recovery-phrase escrow, and moving analytics/filtering to client-side or searchable encrypted indexes.
