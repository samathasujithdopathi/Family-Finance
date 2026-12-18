# Security Architecture & Threat Model — Family Finance Vault

## Access Control & Authentication

- **No public registration:** Accounts are provisioned exclusively via interactive CLI commands (`bootstrap_household`, `add_household_member`) enforcing a maximum of 2 active members per household (`OWNER` + `MEMBER`).
- **Mandatory password rotation:** Newly provisioned accounts have `must_change_password=True`, enforced by `household_member_required` across all private views.
- **MFA / TOTP:** RFC 6238 6-digit TOTP (`core/crypto.py`) with step replay protection (`last_verified_step`), encrypted TOTP shared secrets at rest, and 8 single-use PBKDF2-hashed recovery codes (`TOTPRecoveryCode`).
- **Login & MFA throttling:** DB-backed `LoginAttempt` tracking locks after `LOGIN_FAILURE_LIMIT` (default `5`) consecutive failures for `LOGIN_LOCKOUT_SECONDS` (default `900` seconds) per `(identifier, IP)` and records `auth.lockout` audit events without logging passwords or secrets.
- **Session & cookie hygiene:** `SESSION_COOKIE_AGE = 1800` (30-minute sliding inactivity timeout), `SESSION_COOKIE_HTTPONLY = True`, `SameSite = Lax`, and `SESSION_COOKIE_SECURE = True` / `CSRF_COOKIE_SECURE = True` / HSTS in `config.settings.production`.

## Household Data Isolation & Historical Integrity

- Every financial model stores a `household` foreign key (`on_delete=models.PROTECT`).
- Every view derives the active household solely from `request.user` via `core.access` (`get_active_membership`, `get_household_object`, `household_member_required`) and never trusts submitted household, account, or category IDs.
- Financial entries are soft-voided (`is_void=True`, mandatory `void_reason`) rather than deleted, with immutable `BalanceAdjustment` history and `core.AuditEvent` entries (no raw financial amounts or secrets in audit payloads).

## Input, Upload, Export & PWA Protections

- **Uploads:** Private receipt uploads (`core/uploads.py`) and CSV imports cap file size (`2 MB` receipts / `1 MB` CSV), verify file extension and magic bytes (`PDF`, `PNG`, `JPG/JPEG`), store files under `PRIVATE_UPLOAD_ROOT` outside `STATIC_ROOT`, and serve them only through household-scoped authenticated downloads (`Cache-Control: no-store`).
- **Exports:** CSV exports neutralize spreadsheet formula injection (`=`, `+`, `-`, `@`, `\t`, `\r`); JSON exports serialize exact `Decimal` strings and exclude credentials/tokens.
- **Browser / PWA caching:** `SecurityHeadersAndNoStoreMiddleware` sets strict `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `Permissions-Policy`, and `Cache-Control: no-store, private` on authenticated and auth pages. `/sw.js` caches only `/static/` assets and `/offline/`, bypassing all authenticated pages and financial data.

## Threat Model & Limitations

- Ordinary HTTPS (Caddy automatic TLS), private PostgreSQL networking, and encrypted off-VPS backups protect data in transit, against casual network attackers, and against external DB exposure — **they do not provide zero-knowledge hosting**. A VPS root administrator or compromised application host can observe runtime memory and unencrypted database tables while the server is running.
- True zero-knowledge client-side encryption is **not** claimed in v1. Implementing end-to-end client-side encryption requires browser-side WebCrypto key derivation, device key wrapping, household key sharing between two users, recovery-phrase escrow, and moving analytics/filtering to client-side or searchable encrypted indexes.
