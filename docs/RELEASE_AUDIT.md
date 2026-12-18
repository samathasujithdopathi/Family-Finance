# Post-Remediation Production Release Audit — Family Finance Vault V1

- **Audit & Remediation Date:** 2026-12-18 (`Asia/Kolkata`)
- **Audited Codebase Checkpoint:** `6b90253` (`master`, Stage C checkpoint) + Stage D Playwright & documentation deliverables
- **Verdict:** **GO FOR STAGING / PRE-PUBLIC VPS PROVISIONING (0 Critical / 0 High / 0 Medium Repository Blockers Open)** — subject only to the explicit non-deployed operator prerequisites listed in Section 6 (target Ubuntu VPS `.env`/DNS/TLS provisioning, off-VPS backup target setup, and physical mobile device spot verification, intentionally withheld per project stop rules).

---

## 1. Executive Summary & Remediation Matrix

Every finding identified in the original pre-remediation release audit (`9c71f22`) has been remediated, covered by automated tests, and re-verified across Django (`88 / 88` tests on PostgreSQL 17), Docker Desktop Linux containers, Windows & Linux backup/restoration drills, online Windows & Linux `pip-audit` checks, and Chromium/WebKit Playwright GUI & `axe-core` suites:

| ID | Orig. Severity | Original Finding | Remediation Implemented | Status & Evidence |
| --- | --- | --- | --- | --- |
| **A1** | **CRITICAL** | Docker `HEALTHCHECK` broke under `SECURE_SSL_REDIRECT=True` & production `ALLOWED_HOSTS` | Exempted `^health(?:/ready)?/$` via `SECURE_REDIRECT_EXEMPT` in `config/settings/production.py`; updated `Dockerfile` `HEALTHCHECK` to send a valid `Host` from `DJANGO_ALLOWED_HOSTS` | **RESOLVED** — Live container reached `healthy` (`ExitCode 0`), `/health/ready/` returned `200`, HTTP `/login/` redirected `301` -> HTTPS, invalid Host returned `400`; unit test in `config/tests.py` |
| **A2** | **HIGH** | Spoofable `X-Forwarded-For` header bypassed IP login throttling | Added `header_up X-Real-IP {remote_host}` to `Caddyfile`; hardened `core/security.py:get_client_ip` with IP validation, `TRUST_PROXY_IP` gate, `X-Real-IP` priority, and rightmost-hop XFF fallback | **RESOLVED** — Unit tested in `core/tests.py` and `accounts/tests.py` (`429` persists across forged leftmost XFF hops) |
| **A3** | **HIGH** | Django `/admin/` exposed without MFA or `LoginAttempt` throttling | Disabled `ENABLE_DJANGO_ADMIN = False` in `production.py`; gated `/admin/` URLs behind `DEBUG and ENABLE_DJANGO_ADMIN` in `config/urls.py` | **RESOLVED** — Returns `404` in Django tests, production Docker probe, and Playwright suite |
| **A4** | **HIGH** | Optional MFA enforcement; unthrottled `mfa_disable`/`PasswordChangeView`; no TOTP check on disable | Enforced `ENFORCE_MANDATORY_MFA = True` in `production.py` across `@household_member_required`, `PasswordChangeView`, and `HouseholdDetailView`; required password + TOTP/recovery code on `mfa_disable`; added `LoginAttempt` throttling (HTTP `429`) on `PasswordChangeView` and `mfa_disable`; prevented MFA replay | **RESOLVED** — Verified for both `owner` and `member` in `accounts/tests.py` and Playwright (`mfa_disable` spent/bad code rejection + re-enable gate) |
| **A5** | **HIGH** | Linux `backup_db.sh` wrote plaintext dump to disk & omitted `private_uploads`; `restore_db.sh` untested | Created streaming AEAD cipher `scripts/backup_cipher.py` (`PBKDF2-HMAC-SHA256` `480k` + chunked `AES-256-GCM`), updated `backup_db.sh`/`restore_db.sh` (`--out -`/`--in -` stdio support, zero plaintext disk files, both DB + `private_uploads`, `psql` heredoc `gexec` fix) | **RESOLVED** — Executed end-to-end in Linux `docker:27-cli` container against scratch DB & uploads dir; wrong passphrase rejected; `700`/`600` perms & zero unencrypted artifacts verified |
| **A6** | **HIGH** | Windows `backup_db.ps1` ignored `BACKUP_ENCRYPTION_PASSPHRASE` and had no `restore_db.ps1` | Rewrote `scripts/backup_db.ps1` and created `scripts/restore_db.ps1` using `backup_cipher.py` + `BACKUP_ENCRYPTION_PASSPHRASE` for both DB & `private_uploads` | **RESOLVED** — Executed end-to-end on Windows against ephemeral `postgres:17-alpine` (`STAGE_A_WINDOWS_BACKUP_SUCCESS`, receipt SHA-256 verified) |
| **B1** | **MEDIUM** | `python-dotenv==1.2.1` `PYSEC-2026-2270`; `gunicorn` unaudited on Linux; base container `pip 25.0.1` CVEs | Upgraded `requirements.txt` to `python-dotenv==1.2.2`; pinned `pip-audit==2.10.1` in `requirements-dev.txt`; upgraded base `pip>=26.3.1` in `Dockerfile` | **RESOLVED** — `No known vulnerabilities found` on both Windows `pip-audit -r requirements-dev.txt` AND inside built Linux production Docker image (`pip 26.3.1`, `Django 6.1.4`, `psycopg 3.3.10`, `python-dotenv 1.2.2`, `cryptography 51.0.1`, `gunicorn 23.0.0`) |
| **B2** | **MEDIUM** | Custom XOR stream cipher + silent `SECRET_KEY` fallback | Replaced `core/crypto.py` with `cryptography` `Fernet`/`MultiFernet` (`HKDF-SHA256`, `fernet:v1:`); removed `SECRET_KEY` fallback (`ImproperlyConfigured`); added non-destructive `core/migrations/0003_migrate_totp_secrets_to_fernet.py` + `rotate_encryption_keys` command; added dev-only fallback in `development.py` and `.dockerignore` | **RESOLVED** — Tested legacy XOR migration (both FEK & pre-B2 `SECRET_KEY` records preserved without device reset), tamper rejection, and MultiFernet rotation in `core/tests.py` + Stage C5 container restore |
| **B3** | **MEDIUM** | Fail-open `ALLOWED_HOSTS`/`CSRF_TRUSTED_ORIGINS`/`FEK` defaults in `production.py` | Enforced fail-closed startup checks across `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS` (`https://`), `DJANGO_FIELD_ENCRYPTION_KEY`, `DJANGO_SECRET_KEY`, `POSTGRES_PASSWORD`, `BACKUP_ENCRYPTION_PASSPHRASE` | **RESOLVED** — Tested across 13 failure permutations in `config/tests.py` + live Docker container exit `1` probe + `check --deploy` (`0 issues` with 52-char secret) |
| **B4** | **MEDIUM** | `docker-compose.prod.yml` single unisolated bridge network (`internal: false`) | Split Compose networks into `edge`, `app_internal` (`internal: true`), and `db_internal` (`internal: true`); `postgres` attached strictly to `db_internal` with zero host ports | **RESOLVED** — Verified via `docker compose config --format json` assertions |
| **B5** | **MEDIUM** | Named `staticfiles_data` volume froze old assets across upgrades; unhashed PWA cache `v2` | Added `scripts/entrypoint.sh` (`collectstatic --noinput --clear` on `gunicorn` startup), enabled `ManifestStaticFilesStorage` in `production.py`, and computed content-hashed `CACHE_NAME = "ffv-shell-<12hex>"` in `config/urls.py` | **RESOLVED** — Tested in live Docker container with pre-seeded stale file (`stale_old.css` purged, `ffv-shell-dd532f6c4d3f` + `/static/css/app.777aebb7b898.css` verified) & `config/tests.py` |
| **C1** | **MEDIUM** | `_loan_outstanding_as_of` ignored post-snapshot principal payments | Subtracted post-snapshot (`payment_date > snap.snapshot_date, <= as_of_date`) recorded principal/prepayment reductions cleanly without fabricating unsplit EMI breakdowns (`reports/services.py`) | **RESOLVED** — Verified against hand-calculated reference scenarios in `reports/tests.py` |
| **C2** | **MEDIUM** | `_card_outstanding_as_of` mutated historical liability after future statements linked expenses | Filtered unbilled card expenses by `Q(card_statement__isnull=True) | Q(card_statement__generation_date__gt=as_of_date)` in `reports/services.py` | **RESOLVED** — Verified June 30 liability remains invariant after July 5 itemised statement generation (`reports/tests.py`) |
| **C3** | **MEDIUM** | Quarterly/yearly budgets ignored carry-forward & charged unbudgeted months against partial budgets | Implemented `_compute_multi_month_budget_summary` tracking external pre-period carry-forward (without double-counting in-period limits), budgeted-month-only actuals, unbudgeted exclusion totals, and transparent `dashboard.html` labels | **RESOLVED** — Verified against hand-calculated Q2/Q1/yearly cases in `reports/tests.py` + Chromium quarterly dashboard UI test |
| **C4** | **LOW** | No 2-active-member DB constraint; `HouseholdDetailView` skipped forced password gate; replaced receipt files orphaned on disk | Added `core/migrations/0004_...` (`one_active_member_per_household`, `household_membership_role_valid`); gated `HouseholdDetailView` on `must_change_password` & mandatory MFA; added `delete_unreferenced_receipt` via `transaction.on_commit` | **RESOLVED** — DB `IntegrityError` constraint tests, `HouseholdDetailView` tests, and `captureOnCommitCallbacks` + rollback/shared-void preservation tests all pass |
| **C5 / D** | **MEDIUM** | Backup DB + uploads combined recovery & Playwright E2E/GUI testing unexecuted | Verified combined PostgreSQL + `private_uploads` encrypted backup/restore into a second isolated web container (`C5_RESTORED_WEB_DOWNLOAD_AND_CRYPTO_OK`); ran Playwright Chromium `161.0.8219.4` + WebKit `27.2` + `axe-core` across 6 viewports (`75/75` + `3/3` session expiry, `0` violations, `0` layout errors) | **RESOLVED** — Documented in [GUI_TEST_REPORT.md](GUI_TEST_REPORT.md) with 36 screenshots in `gui-test-evidence/` |

---

## 2. Repository State & Milestone Commits

- **Git Milestone History (`git log --oneline`, newest to oldest):**
  - `6b90253` Stage C: Fix historical loan/card liabilities, quarterly/yearly budgets, member cap constraint, receipt cleanup, and verified combined recovery
  - `466115b` Stage B: Upgrade dotenv, migrate crypto to Fernet/MultiFernet, enforce fail-closed prod settings, isolate DB network, hash static/SW assets
  - `d809cf8` Stage A: Remediate Critical and High security findings (healthcheck, proxy IP throttling, admin lock, mandatory MFA, AEAD backups)
  - `f700e71` Checkpoint: GUI/accessibility fixes and initial release/GUI audit reports
  - `9c71f22` Modules I-L: PWA, MFA/security hardening, backup/restore and deployment
  - `a17fd97` Modules F-H: Complete dashboard, calendar reminders, historical analytics and import/export
  - `3be1e71` Module E: Investments, SIPs, activities and manual valuations
  - `9a62510` Module D: Credit cards, statements, payments and CSV card import
  - `7722dda` Module C: Loans, EMI schedules, prepayments and lender reconciliation
  - `59d0845` Module B: Monthly and category budgets
  - `f63bc9d` Phase 3B: Income, expenses, filters, voiding and audit trail
  - `1f826d6` Phase 3A: Financial accounts, categories and balance adjustments
  - `04b5102` Baseline: Django foundation and household security
- **Secret Exclusion:** `git check-ignore -v .env` -> `.gitignore:1:.env`; `.env` is untracked and `.dockerignore` blocks `.env`, `.env.*` (except `.env.example`), `.git/`, `backups/`, `private_uploads/`, and scratch artifacts from Docker image builds.
- **Database Migrations (`showmigrations` & `makemigrations --check --dry-run`):** All migrations across all 12 apps (`admin`, `auth`, `cards`, `contenttypes`, `core 0001..0004`, `expenses 0001..0006`, `finance_accounts 0001`, `income 0001..0003`, `investments 0001`, `loans 0001`, `reports 0001`, `sessions 0001`) are applied `[X]` on PostgreSQL 17 with `No changes detected`.

---

## 3. Executed Verification Summary

| Check | Exact Command / Environment | Observed Outcome |
| --- | --- | --- |
| Django system & deploy checks | `python manage.py check`; `python manage.py check --deploy --settings=config.settings.production` (with 52-char non-placeholder env vars) | **Passed (`0 issues`)** |
| Migrations | `python manage.py showmigrations`; `python manage.py makemigrations --check --dry-run`; `python manage.py migrate --noinput` | **Passed** (`No changes detected`, `No migrations to apply.`) |
| Full Django test suite | `python manage.py test --noinput` on PostgreSQL 17 | **Passed (`88 / 88` OK, `200.032s`)** |
| Lint & format | `ruff check .`; `ruff format --check .` | **Passed** (`All checks passed!`, `92 files already formatted`) |
| Dependency audit (Windows) | `pip-audit -r requirements-dev.txt` (`pip-audit 2.10.1`) | **Passed** (`No known vulnerabilities found`) |
| Dependency audit (Linux image) | Built `Dockerfile` (`python:3.12-slim`, `pip>=26.3.1`, `requirements.txt`) + `pip-audit` | **Passed** (`No known vulnerabilities found` across `Django 6.1.4`, `psycopg 3.3.10`, `python-dotenv 1.2.2`, `cryptography 51.0.1`, `gunicorn 23.0.0`, `pip 26.3.1`) |
| Docker Compose & Prod checks | `docker compose -f docker-compose.prod.yml config -q` + JSON network assertions; Stage A/B/C5 isolated Docker container runs | **Passed** (`B4_COMPOSE_ISOLATION_OK`, fail-closed exit `1`, `healthy` status, `stale_old.css` purged, `ffv-shell-dd532f6c4d3f`) |
| Backup & recovery drills | Stage A5 Linux `backup_db.sh`/`restore_db.sh`, Stage A6 Windows `backup_db.ps1`/`restore_db.ps1`, Stage C5 combined PG + `private_uploads` + HTTP receipt download & TOTP decrypt | **Passed** (wrong passphrase rejected, zero unencrypted temp files on disk, SHA-256 receipt & DB integrity verified) |
| Playwright Browser E2E & Accessibility | Chromium `161.0.8219.4` + WebKit `27.2` + `@axe-core/playwright` across 6 viewports + session-expiry check | **Passed** (`75 / 75` journeys, `3 / 3` session expiry, `34 / 34` axe audits with `0` violations, `0` layout issues, `0` errors; see [GUI_TEST_REPORT.md](GUI_TEST_REPORT.md)) |

---

## 4. Financial Correctness Summary

Verified by unit/integration tests and code inspection across all modules:
- `Decimal` + `quantize_inr` currency math throughout; zero float arithmetic.
- Income increases tracked cash on receiving account (`>= opening_balance_date`).
- Cash/bank expenses reduce tracked account cash; credit card purchases count as expenses once (included in budgets and analytics) without immediately reducing bank cash.
- Credit card bill payments (`CardPayment`) reduce source bank cash and lower statement dues without generating `ExpenseEntry` rows.
- Loan EMI principal/interest splits are never fabricated when unsplit (`principal_paid=None, interest_paid=None`), and `_loan_outstanding_as_of` cleanly deducts post-snapshot principal payments/prepayments.
- Credit card historical liabilities (`_card_outstanding_as_of`) preserve past unbilled purchases even after later itemised statements are generated.
- Investment contributions are tracked separately from consumption expenses, and manual valuations remain strictly separated from cost basis without invented prices.
- Multi-month quarterly/yearly budgets account cleanly for external carry-forward without double-counting intra-period budgets and exclude expenses occurring in unbudgeted months.

---

## 5. Remaining Limitations & Operational Scope Boundaries

1. **Public Infrastructure Intentionally Not Provisioned Here:** Per project boundaries, no VPS was provisioned, no DNS records were changed, no external cloud storage credentials were configured, and Caddy Let's Encrypt ACME issuance against a public domain was not executed live (tested locally via Docker HTTP/X-Forwarded-Proto & Compose validation only).
2. **Physical Mobile Devices Not Tested:** Responsive mobile testing (`390x844`, `360x800`, `393x852`) ran under headless desktop Chromium and WebKit emulation; physical Android Chrome and iPhone Safari A2HS testing must still be performed by the household owner over the production HTTPS domain.
3. **Not Zero-Knowledge Hosting:** As documented honestly in [SECURITY.md](SECURITY.md), server-side TLS, Fail-closed secrets, Fernet TOTP secret encryption, isolated DB networking, and AEAD off-VPS backups do not conceal unencrypted application tables from a compromised VPS root host.

---

## 6. Final Verdict

- **Technical Codebase & Remediation Verdict:** **All Critical (1), High (5), Medium (8), and Low (3) repository defects resolved cleanly** (`0` open repository findings).
- **Production Release Gate:** **READY FOR OPERATOR STAGING / VPS DEPLOYMENT** after completing the manual operator steps in [OPERATIONS.md](OPERATIONS.md) (provision hardened Ubuntu VPS + UFW + `.env` secrets including `>=50`-char `DJANGO_SECRET_KEY`, start Compose stack, configure daily off-VPS `.enc` sync, and spot-check physical iPhone/Android browser access over TLS).
