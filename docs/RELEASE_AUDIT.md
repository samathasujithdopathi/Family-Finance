# Independent Production-Readiness Release Audit — Family Finance Vault V1

**Audit Date:** 2026-12-18 (`Asia/Kolkata`)  
**Audited Repository Commit:** `9c71f22` (`master`) — *Modules I-L: PWA, MFA/security hardening, backup/restore and deployment*  
**Verdict:** **NO-GO FOR PUBLIC PRODUCTION DEPLOYMENT** until the **1 CRITICAL** blocker, **5 HIGH** security/recovery gaps, and **dependency / operational** items listed below are remediated and re-verified on a Linux staging host with browser E2E checks.

---

## Executive Summary

Family Finance Vault V1 has a well-structured Django codebase with strong household isolation, Decimal-only financial arithmetic, clean migrations on PostgreSQL 17, and 69 passing Django unit/integration tests. However, an independent production-readiness audit of the live configuration, deployment stack, backup scripts, dependency tree, security controls, and historical calculation paths identified **1 CRITICAL release blocker**, **5 HIGH findings**, **8 MEDIUM findings**, and **3 LOW findings** that prevent declaring the system production-ready today.

| Severity | Count | Release Impact |
| --- | ---: | --- |
| **CRITICAL** | 1 | Production Docker container `HEALTHCHECK` breaks under `SECURE_SSL_REDIRECT = True` and production `ALLOWED_HOSTS` |
| **HIGH** | 5 | Spoofable `X-Forwarded-For` lockout bypass; `/admin/` lacks MFA/throttling; optional MFA & unthrottled password checks on `mfa_disable`/`PasswordChangeView`; `backup_db.sh` omits `private_uploads` and writes plaintext staging dumps; `backup_db.ps1` ignores `BACKUP_ENCRYPTION_PASSPHRASE` (plus no `restore_db.ps1` and Linux `.sh` scripts untested end-to-end) |
| **MEDIUM** | 8 | `python-dotenv 1.2.1` vulnerability (`PYSEC-2026-2270` / `CVE-2026-28684`, `gunicorn` unaudited on Linux); Playwright browser & mobile viewport E2E suite not executed; custom stream cipher + `SECRET_KEY` fallback; fail-open defaults & `internal: false` Docker network; stale `staticfiles_data` volume / unhashed PWA shell cache; `_loan_outstanding_as_of` post-snapshot gap; `_card_outstanding_as_of` retroactive shift; multi-period dashboard budget distortion |
| **LOW** | 3 | No DB constraint enforcing 2-active-member cap; `HouseholdDetailView` omits `must_change_password` redirect; replaced receipt uploads leave prior files on disk |

---

## 1. Repository State Verification

All repository hygiene checks were executed directly against the workspace prior to adding this report:

- **Git Commit History (`git log --oneline`, newest to oldest, 9 commits):**
  - `9c71f22` Modules I-L: PWA, MFA/security hardening, backup/restore and deployment
  - `a17fd97` Modules F-H: Complete dashboard, calendar reminders, historical analytics and import/export
  - `3be1e71` Module E: Investments, SIPs, activities and manual valuations
  - `9a62510` Module D: Credit cards, statements, payments and CSV card import
  - `7722dda` Module C: Loans, EMI schedules, prepayments and lender reconciliation
  - `59d0845` Module B: Monthly and category budgets
  - `f63bc9d` Phase 3B: Income, expenses, filters, voiding and audit trail
  - `1f826d6` Phase 3A: Financial accounts, categories and balance adjustments
  - `04b5102` Baseline: Django foundation and household security
- **Working Tree & Secret Exclusion:**
  - `git status --short` returned empty (clean working tree prior to writing `docs/RELEASE_AUDIT.md`).
  - `git check-ignore -v .env` confirmed `.gitignore:1:.env` excludes `.env`.
  - `git ls-files .env` returned empty.
  - Sensitive-extension scan (`git ls-files` for `.env`, `.pem`, `.key`, `.p12`, `.pfx`, `.sql`, `.dump`, `.bak`, `.sqlite3`) returned zero tracked secret/dump files (`.env.example` tracked as expected).
- **Migrations Verification (`python manage.py showmigrations` & `makemigrations --check --dry-run`):**
  - Every migration across all 12 installed Django apps (`admin`, `auth`, `cards`, `contenttypes`, `core`, `expenses`, `finance_accounts`, `income`, `investments`, `loans`, `reports`, `sessions`) is marked `[X]` applied against PostgreSQL 17.
  - `python manage.py makemigrations --check --dry-run` returned `No changes detected` (exit code `0`).

---

## 2. Executed Checks & Automated Test Results

| Check / Command | Result | Scope & Honest Notes |
| --- | --- | --- |
| `python manage.py check` | **Passed** (`0 issues`) | Clean Django system check |
| `python manage.py check --deploy --settings=config.settings.production` | **Passed** (`0 issues`) | Static production check passed, but does not detect runtime Docker `HEALTHCHECK` vs `SECURE_SSL_REDIRECT` / `ALLOWED_HOSTS` conflict or empty `CSRF_TRUSTED_ORIGINS` |
| `python manage.py showmigrations` | **Passed** | All migrations `[X]` applied on PostgreSQL 17 |
| `python manage.py makemigrations --check --dry-run` | **Passed** | `No changes detected` |
| `python manage.py test` | **Passed (`69 / 69` tests OK, `697.193s`)** | Executed live on PostgreSQL 17; zero failures or skipped tests reported |
| `ruff check .` | **Passed** | `All checks passed!` |
| `ruff format --check .` | **Passed** | `89 files already formatted` |
| `python -m pip check` | **Passed** | `No broken requirements found.` |
| `docker compose -f docker-compose.prod.yml config --quiet` | **Passed** (exit `0`) | Validated YAML syntax; emitted expected warning that `APP_DOMAIN` is unset locally |
| `pip-audit -r requirements-dev.txt` | **FAILED / Finding** (exit `1`) | Ran online in a temporary venv outside the workspace; reported `python-dotenv==1.2.1` vulnerable (`PYSEC-2026-2270`, fixed in `1.2.2`). `gunicorn==23.0.0 ; sys_platform != "win32"` was skipped on Windows |
| Playwright browser E2E suite | **Not Run** | `playwright` Python package, CLI binary, and `%LOCALAPPDATA%\ms-playwright` are not installed on this machine |

---

## 3. Dependency Security Audit

Online `pip-audit -r requirements-dev.txt` (executed on Windows against PyPI's vulnerability service) inspected `Django==6.1.4`, `psycopg[binary]==3.3.10`, `python-dotenv==1.2.1`, and `ruff==0.14.10` (plus transitive packages):

1. **`python-dotenv==1.2.1` — Vulnerable (`PYSEC-2026-2270` / `CVE-2026-28684`, Fixed in `1.2.2`) [MEDIUM]:**
   - **CVSS v3.1:** `6.6 (Medium)` (`CVSS:3.1/AV:L/AC:L/PR:L/UI:R/S:U/C:N/I:H/A:H`).
   - **Issue:** `set_key()` and `unset_key()` follow symlinks during `.env` rewrites, enabling local arbitrary file overwrite.
   - **Application Context & Upgrade:** Risk in the current app is low because runtime configuration only loads `.env` (`load_dotenv`), not `set_key()`/`unset_key()`, but `requirements.txt` (`line 3`) should be updated cleanly from `python-dotenv==1.2.1` to `python-dotenv==1.2.2`.
2. **`Django==6.1.4`, `psycopg[binary]==3.3.10`, `ruff==0.14.10`:**
   - Zero vulnerabilities reported by `pip-audit`. (`Django==6.1.4` incorporates the December 2, 2026 Django security patches.)
3. **`gunicorn==23.0.0 ; sys_platform != "win32"` — Incomplete Platform Coverage:**
   - Skipped by `pip-audit` on Windows due to its platform environment marker (`requirements.txt:4`). Advisory lookup indicates `gunicorn==23.0.0` (August 2024) predates the 2026 pure-Python ASGI parser CVEs (`CVE-2026-134820` / `CVE-2026-134821`, affecting `25.2.0`–`27.0.0` ASGI mode, whereas this app runs WSGI), but `pip-audit -r requirements.txt` **must** be executed inside the Linux Docker build/CI environment before production release.

---

## 4. Browser End-to-End Testing Status

Real browser E2E tests **could not be executed** (`ModuleNotFoundError: No module named 'playwright'`, no `playwright` CLI on `PATH`, and no local Playwright browser cache). As a result, Django's `69` server-side `Client` tests do **not** verify:

- Visual layout, responsive breakpoints, and mobile touch ergonomics on Chromium / Edge / iOS Safari / Android Chrome.
- Client-side PWA manifest installability, service-worker lifecycle (`/sw.js`), and offline shell rendering in a real browser.
- Interactive DOM behavior, form validation UX, TOTP QR/URI workflow, and real browser cookie/CSP enforcement over HTTPS.

---

## 5. Financial Correctness Review

### Verified Positive Controls
- **Decimal-Only Currency Math:** Inspected financial services (`finance_accounts/services.py`, `expenses/services.py`, `loans/services.py`, `cards/services.py`, `investments/services.py`, `reports/services.py`) consistently convert and quantize values with `Decimal` and `quantize_inr`, with no floating-point currency math.
- **No Credit-Card Double-Counting:**
  - Cash/bank account cash flow (`finance_accounts/services.py:254-259`) filters `ExpenseEntry` with `account__isnull=False` and explicitly excludes `PaymentMethod.CREDIT_CARD`.
  - Credit card purchases are tracked as `ExpenseEntry` items once (included in monthly budgets at `expenses/services.py:287-310` and dashboard expenses at `reports/services.py:422-458`).
  - Credit card bill settlement (`cards/services.py:147-202`) records a `CardPayment` that reduces `source_account` cash (`finance_accounts/services.py:316-335`) and lowers `CardStatement.remaining_due` (`cards/models.py:194-195`) without creating any `ExpenseEntry`.
- **Consistent EMI & Investment Treatment:**
  - Reducing-balance simulation methodology (`annual_interest_rate / 1200`) is documented in `loans/services.py:86-92, 475-481`; when interest rate or type is unknown, `generate_emi_schedule` refuses to guess principal/interest splits (`lines 100-107`).
  - `LoanPayment` reduces bank cash (`finance_accounts/services.py:294-314`) and is kept distinct from consumption `ExpenseEntry` totals (`reports/services.py:422-465`).
  - Investment outflows (`CONTRIBUTION`, `PURCHASE`, `FEE`) and inflows (`WITHDRAWAL`, `DIVIDEND_INTEREST`) update linked cash accounts (`finance_accounts/services.py:337-373`) while excluding investment contributions from consumption expenses (`reports/services.py:437-465`) and keeping manually entered `InvestmentValuation` snapshots distinct from transaction cost basis without fabricated market prices (`investments/services.py:178-230`).
- **Opening Balances & Soft-Void Preservation:** Account balance aggregation filters income, expenses, loan payments, card payments, investment movements, and signed `BalanceAdjustment` rows at `>= account.opening_balance_date` (`finance_accounts/services.py:249-344`, and zeroes pre-opening dates at `lines 393-401`), while voided (`is_void=True`) records are consistently excluded.

### Financial Calculation Findings (MEDIUM)
1. **Historical Loan Outstanding Ignores Post-Snapshot Payments (`reports/services.py:588-625`) [MEDIUM]:**
   - `_loan_outstanding_as_of(household, as_of_date)` takes the latest `LoanBalanceSnapshot` with `snapshot_date <= as_of_date` and returns `snap.outstanding_principal` verbatim, without subtracting `LoanPayment` principal reductions that occurred between `snap.snapshot_date` and `as_of_date`. Historical Net Worth charts after a mid-period reconciliation snapshot remain frozen until another snapshot is entered.
2. **Historical Card Liability Mutates Retroactively After Statement Generation (`reports/services.py:628-658`) [MEDIUM]:**
   - `_card_outstanding_as_of(household, as_of_date)` sums `statements.filter(generation_date__lte=as_of_date)` plus unbilled expenses filtered by `card_statement__isnull=True, transaction_date__lte=as_of_date`. When a later itemised statement (`generation_date > as_of_date`) is saved, `cards/services.py:118-128` updates `ExpenseEntry.card_statement = stmt`. Recomputing past `as_of_date` Net Worth afterward drops those purchases from `unbilled` while excluding the future statement, retroactively understating historical card debt.
3. **Multi-Period Dashboard Budget Calculation Distortion (`reports/services.py:511-528`) [MEDIUM]:**
   - For `quarter` and `year` views, `budget_planned` sums `MonthlyBudget.total_limit` only for months that have a configured budget (ignoring `carry_forward_amount`, unlike the monthly branch at `lines 503-510`), and subtracts full-period `total_expenses` across all months in the quarter/year even when only a subset of months had configured budgets.

---

## 6. Security & Privacy Findings

### Verified Positive Controls
- **Household Isolation & Access Control (`core/access.py`):** Views decorated with `@household_member_required` derive household membership strictly from `request.user`, reject inactive/missing memberships (`PermissionDenied`), enforce `must_change_password` before granting access, and fetch objects via `get_household_object(..., household=membership.household, ...)`.
- **Private File Uploads & Downloads (`core/uploads.py`, `expenses/views.py:83-91`):** Receipt uploads enforce a `2 MB` size limit, `.pdf`/`.png`/`.jpg`/`.jpeg` extension allowlist, and magic-byte header verification (`validate_receipt_upload`), store files with UUID names outside `STATIC_ROOT` under `PRIVATE_UPLOAD_ROOT`, guard path traversal via `resolve_private_upload_path`, and serve files via `FileResponse(..., as_attachment=True)` with `Cache-Control: no-store, private`.
- **Export / Import Protections (`reports/services.py:864-869, 1219-1421`, `reports/views.py:90-182`):** CSV exports neutralize spreadsheet formula injection (`sanitize_csv_cell`) and return `Cache-Control: no-store, private`; CSV imports validate rows, prevent credit-card + cash-account conflicts, check SHA-256 duplicate fingerprints, and never overwrite existing historical rows.
- **Headers & No-Store (`core/middleware.py`):** `SecurityHeadersAndNoStoreMiddleware` enforces strict CSP (`default-src 'self'`, `script-src 'self'`, `style-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`), `X-Content-Type-Options: nosniff`, `Permissions-Policy`, and `Cache-Control: no-store, private, max-age=0` on authenticated routes and `/login`, `/password`, `/mfa`, `/admin`.
- **Threat-Model Honesty (`docs/SECURITY.md:25-26`):** Explicitly documents that v1 provides transport/at-rest-backup protection rather than client-side zero-knowledge encryption.

### Security Findings

1. **[HIGH] Client-Spoofable `X-Forwarded-For` IP Extraction Bypasses Auth Throttling (`core/security.py:10-16`, `config/settings/production.py:16`, `Caddyfile:18-20`):**
   - When `TRUST_PROXY_IP = True` (always `True` in `production.py`), `get_client_ip` takes `xff.split(",")[0].strip()[:45]`. `Caddyfile` does not configure `trusted_proxies` or overwrite a client-forwarded header (`header_up X-Real-IP {remote_host}`), so Caddy preserves/appends to caller-supplied `X-Forwarded-For`. An attacker rotating a spoofed `X-Forwarded-For` header on each request bypasses `(identifier, ip_address)` lockout in `SecureLoginView` and `MFAVerifyView`.
2. **[HIGH] Django `/admin/` Route Exposed Without MFA or `LoginAttempt` Throttling (`config/urls.py:145`):**
   - `path("admin/", admin.site.urls)` exposes Django's built-in admin authentication, which bypasses `SecureLoginView`, `MFAVerifyView`, `LoginAttempt` throttling, and `must_change_password` checks. Any staff/superuser account provisioned later would bypass MFA and rate limiting on `/admin/login/`.
3. **[HIGH] Optional MFA Enrollment & Unthrottled Password Verification (`accounts/views.py:70-82, 184-199, 291-315`):**
   - `SecureLoginView.form_valid` allows login to proceed with password only if no confirmed `UserTOTPDevice` exists; MFA is never required or enforced at login.
   - `mfa_disable` (`accounts/views.py:291-315`) and `PasswordChangeView` (`lines 184-199`) verify the current password without `LoginAttempt` throttling, permitting unlimited password-guessing attempts from an unlocked/hijacked session (and `mfa_disable` only requires the password, not a TOTP/recovery code).
4. **[MEDIUM] Custom XOR Stream Cipher & Silent `SECRET_KEY` Fallback (`core/crypto.py:12-55`, `config/settings/base.py:127`):**
   - `encrypt_secret` / `decrypt_secret` implement custom SHA-256 counter-mode XOR + HMAC-SHA256 instead of standard `cryptography.fernet.Fernet` / AES-GCM, and `_derive_encryption_keys` silently falls back to `settings.SECRET_KEY` when `DJANGO_FIELD_ENCRYPTION_KEY` is empty. Rotating `SECRET_KEY` without a dedicated `DJANGO_FIELD_ENCRYPTION_KEY` breaks decryption of all stored TOTP secrets.
5. **[MEDIUM] Production Fail-Open Defaults & Unisolated Postgres Outbound Network (`config/settings/base.py:27-31`, `config/settings/production.py:17`, `docker-compose.prod.yml:58-60`):**
   - `ALLOWED_HOSTS` falls back to `["localhost", "127.0.0.1", "[::1]"]` if `DJANGO_ALLOWED_HOSTS` is unset even in `production.py`.
   - `CSRF_TRUSTED_ORIGINS` silently defaults to `[]` if `DJANGO_CSRF_TRUSTED_ORIGINS` is unset (breaking HTTPS POSTs behind Caddy or creating operator misconfiguration).
   - `docker-compose.prod.yml:60` sets `internal: false` on the shared `internal` network, contradicting `docs/OPERATIONS.md:5`: while PostgreSQL ports are not published to the host, `postgres` retains outbound network egress via that bridge network.
6. **[LOW] Minor Access & Storage Hygiene Gaps:**
   - `Core` DB schema (`core/models.py:38-45`) constrains one active `OWNER` per household, but has no DB-level constraint capping total active members at 2.
   - `HouseholdDetailView` (`accounts/views.py:349-356`) uses `require_household` without `must_change_password` enforcement.
   - Updating a receipt upload (`expenses/services.py:45-51`) writes a new UUID file without deleting the previous receipt file on disk.

---

## 7. Backup & Recovery Review

- **Positive:** `scripts/backup_db.sh` creates custom-format PostgreSQL dumps (`pg_dump -Fc`), encrypts using `openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt`, writes `.sha256` checksums, and prunes old backups; `scripts/restore_db.sh` verifies SHA-256 checksums before decrypting and restoring.
- **[HIGH] Incomplete Backup Scope & Plaintext Temp File (`scripts/backup_db.sh:19-27`, `docker-compose.prod.yml:32`):**
  - `backup_db.sh` writes an unencrypted temporary dump (`PLAIN_DUMP`) to disk before encrypting, leaving plaintext DB contents on disk if interrupted, and **omits** the `private_uploads` volume (`/app/private_uploads`, receipt attachments).
- **[HIGH] Broken Windows Passphrase Handling & Unverified Production Scripts (`scripts/backup_db.ps1:10,23`, `docs/TEST_REPORT.md:42`):**
  - `scripts/backup_db.ps1` validates that `$env:BACKUP_ENCRYPTION_PASSPHRASE` is set, then ignores it and encrypts with `core.crypto.encrypt_secret` (app key material rather than the backup passphrase). There is no `scripts/restore_db.ps1`.
  - Earlier restoration testing (`docs/TEST_REPORT.md:42`) exercised `pg_dump -Fc` + `core.crypto.encrypt_secret` + `pg_restore`, **not** `scripts/backup_db.sh` and `scripts/restore_db.sh` (OpenSSL + `dropdb`/`createdb`).
- **Off-VPS Storage Status:** `docs/OPERATIONS.md:28` documents off-VPS replication (`rclone`/`rsync`) manually; no automated off-VPS sync or external storage credential is configured (appropriately deferred until VPS provisioning approval).

---

## 8. Production Deployment Readiness

| Requirement | Status | Observed Evidence |
| --- | --- | --- |
| `DEBUG = False` | **Verified** | `config/settings/production.py:5` |
| `ALLOWED_HOSTS` configured safely | **Gap [MEDIUM]** | `config/settings/base.py:27-31` falls back to localhost list if env var missing; production needs explicit fail-fast validation |
| `CSRF_TRUSTED_ORIGINS` configured safely | **Gap [MEDIUM]** | `config/settings/production.py:17` defaults to `[]` if env var missing |
| HTTPS / HSTS / Secure cookies enforced | **Verified (with side-effect)** | `config/settings/production.py:8-9, 16`; causes CRITICAL Docker healthcheck failure below |
| Container `HEALTHCHECK` & readiness | **BLOCKER [CRITICAL]** | `Dockerfile:25-26` hits `http://127.0.0.1:8000/health/` without `X-Forwarded-Proto: https` or domain `Host`, failing under `SECURE_SSL_REDIRECT = True` and production `ALLOWED_HOSTS` |
| PostgreSQL not publicly exposed | **Partial [MEDIUM]** | No `ports:` published in `docker-compose.prod.yml`; however `networks.internal.internal: false` (`line 60`) still permits outbound egress from Postgres |
| Caddy reverse proxy config | **Partial [HIGH/MED]** | Security headers, static serving, and `X-Forwarded-Proto` present (`Caddyfile`), but misses proxy-enforced client IP header (`X-Real-IP` / `trusted_proxies`) and sets `max-age=604800` on unhashed static files |
| Static files volume across updates | **Gap [MEDIUM]** | Named volume `staticfiles_data:/app/staticfiles` (`docker-compose.prod.yml:33`) is populated only once from image build (`Dockerfile:18`), preventing static updates on subsequent deploys unless `collectstatic` runs at startup |
| Non-root container user & persistent volumes | **Verified** | `Dockerfile:21` runs as `appuser`; persistent `postgres_data`, `private_uploads`, `staticfiles_data`, `caddy_data`, `caddy_config` volumes defined |
| Secrets hardcoded | **Verified clean** | All runtime secrets sourced from env vars; `.env` excluded from Git |

---

## 9. Release Blockers & Recommended Remediation Plan

### Must-Fix Before Production Go-Live (Critical & High)

1. **[CRITICAL] Fix Container `HEALTHCHECK` vs HTTPS Redirect & `ALLOWED_HOSTS`:**
   - Exempt `/health/` and `/health/ready/` from `SECURE_SSL_REDIRECT` via `SECURE_REDIRECT_EXEMPT = [r"^health/"]` in `config/settings/production.py`, and either allow internal loopback health probes cleanly or have the `HEALTHCHECK` command pass the configured `Host` header (never expose `web:8000` publicly).
2. **[HIGH] Harden Reverse-Proxy Client IP Extraction:**
   - Configure Caddy (`Caddyfile`) to pass `header_up X-Real-IP {remote_host}` (and configure `trusted_proxies` cleanly) and update `core/security.py:get_client_ip` so client-supplied `X-Forwarded-For` values cannot spoof throttling keys.
3. **[HIGH] Restrict or Remove Django `/admin/`:**
   - Disable `admin.site.urls` in production (or gate behind an env flag and wrap `admin.site.login` with `SecureLoginView` + MFA + `LoginAttempt` throttling).
4. **[HIGH] Enforce MFA & Throttle Password Re-auth Actions:**
   - Require MFA enrollment for production household users after initial password change; enforce `LoginAttempt` throttling on `mfa_disable` and `PasswordChangeView` (plus require TOTP/recovery code verification to disable MFA).
5. **[HIGH] Complete & Verify Linux Encrypted Backups (DB + `private_uploads`):**
   - Stream `pg_dump` directly into `openssl enc` (avoiding plaintext `.dump` files on disk), include encrypted backups and restores for `private_uploads`, fix `scripts/backup_db.ps1` (or align it with passphrase-based encryption), and test `scripts/backup_db.sh` + `scripts/restore_db.sh` end-to-end on Linux.

### Should-Fix Before / With Staging Sign-Off (Medium & Low)

6. **[MEDIUM] Upgrade `python-dotenv` & Run Linux Container `pip-audit`:** Bump `python-dotenv==1.2.1` to `==1.2.2` (`PYSEC-2026-2270`) and execute `pip-audit -r requirements.txt` inside the Linux Docker image to audit `gunicorn`.
7. **[MEDIUM] Fix Production Startup Fail-Closed Checks & Encryption Implementation:** Require non-empty `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS`, and `DJANGO_FIELD_ENCRYPTION_KEY` when `DEBUG=False`, migrate `core/crypto.py` to `cryptography.fernet.Fernet` (`MultiFernet`), and split Compose networks so `postgres` sits on an `internal: true` network.
8. **[MEDIUM] Fix Static Asset Updates & PWA Cache Versioning:** Run `collectstatic --noinput` at container startup (or serve static files directly from the immutable web/caddy build with `ManifestStaticFilesStorage` and versioned `CACHE_NAME`).
9. **[MEDIUM] Fix Historical Net Worth & Multi-Period Budget Edge Cases:** Subtract post-snapshot `LoanPayment` principal in `_loan_outstanding_as_of`, match card expenses with `card_statement__isnull=True` or `card_statement__generation_date > as_of_date` in `_card_outstanding_as_of`, and align multi-period dashboard budget comparisons with partial/carry-forward budgets.
10. **[MEDIUM] Run Browser E2E Verification:** Install Playwright and verify desktop + mobile responsive rendering, PWA shell/offline behavior, MFA setup flow, and form validation against a staging build.
11. **[LOW] Minor Hardening:** Enforce `must_change_password` in `HouseholdDetailView` (or remove if unused), clean up replaced receipt files cleanly if desired, and add a DB-level constraint/trigger if strict schema enforcement of the 2-active-member limit is required.
