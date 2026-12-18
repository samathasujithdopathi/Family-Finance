# GUI, Visual & Accessibility Test Report — Family Finance Vault V1

- **Test Date:** 2026-12-18 (`Asia/Kolkata`)
- **Host OS:** Windows (Automated Playwright Headless Runner against PostgreSQL 17 `test_family_finance` disposable database)
- **Target Data Policy:** **100% Synthetic Household Data Only** (`"Sharma Test Household"` & `"Kapoor Isolation Household"` created ephemerally and torn down on exit; live PostgreSQL data and `.env` untouched)

---

## 1. Executive Summary

Automated real-browser end-to-end testing was re-executed after completing all Stage A–C remediations using **Playwright** and **`@axe-core/playwright`** across **Chromium `161.0.8219.4`** and **WebKit `27.2`** over 6 responsive viewports (`1920x1080` through `360x800`):

- **Playwright Functional Journeys:** **75 / 75** browser steps passed + **3 / 3** short-session expiry checks passed (`SESSION_COOKIE_AGE = 4` -> redirect to `/login/?next=/dashboard/`).
- **Accessibility (`axe-core`):** **34 / 34** audited page renders (`32` Chromium + `2` WebKit) passed with **`0` violations**.
- **Layout / Geometry Audit:** **`0` issues** across all `6` Chromium viewports and `4` WebKit viewports (`0px` horizontal overflow, `0` clipped texts, `0` overlapping controls, `0` sub-12px fonts, `0` duplicate DOM IDs).
- **Runtime Diagnostics:** **`0` unexpected console errors**, **`0` uncaught `pageerror` exceptions**, **`0` failed network requests**, **`0` unexpected HTTP `>= 400` responses**.
- **Visual Evidence:** **36** unique full-page screenshots captured under `docs/gui-test-evidence/` (including [36-mfa-disable-desktop.png](gui-test-evidence/36-mfa-disable-desktop.png) covering the hardened password + TOTP/recovery confirmation flow).

> **Important Simulation Boundary:** All mobile and tablet checks below used **automated headless browser/viewport emulation** in Chromium and WebKit on Windows (`1920x1080` to `360x800`). **No physical Android or iPhone hardware testing was performed.** Physical-device Safari iOS A2HS ("Add to Home Screen"), native date/month pickers, and physical Android Chrome WebAPK installation still require verification over an HTTPS staging domain once deployed on the Ubuntu VPS.

---

## 2. Test Environment & Browser Matrix

| Component | Exact Version / Configuration |
| --- | --- |
| Chromium Engine | `161.0.8219.4` (Playwright headless shell) |
| WebKit Engine | `27.2` (Playwright WebKit) |
| Accessibility Engine | `@axe-core/playwright` (`axe-core`) |
| Django / Python / DB | Django `6.1.4`, Python `3.12`, PostgreSQL `17` (isolated disposable `test_*` DB via `StaticFilesHandler` live test server on ephemeral `localhost` port) |

### Viewports Tested

| Viewport Label | Dimensions | Browsers Tested | Outcome |
| --- | --- | --- | --- |
| Desktop | `1920 x 1080` | Chromium | `0` layout issues across all major screens & confirmation views |
| Laptop | `1366 x 768` | Chromium, WebKit | `0` layout issues |
| Tablet | `768 x 1024` | Chromium, WebKit | `0` layout issues |
| Android-style mobile | `390 x 844` | Chromium | `0` layout issues |
| Small mobile | `360 x 800` | Chromium, WebKit | `0` layout issues |
| iPhone-style viewport | `393 x 852` | Chromium, WebKit | `0` layout issues |

---

## 3. Defects Found, Fixed & Re-Verified

### GUI & Accessibility Defects Fixed Before Remediation Sprint

| # | Severity | Defect Discovered in Browser Run | Fix Applied | Post-Fix Verification |
| --- | --- | --- | --- | --- |
| 1 | **HIGH** | Unbreakable `<code>` OTPAuth URI on `/security/mfa/setup/` caused `+535px` horizontal overflow at `360px` | Added `code { overflow-wrap: anywhere; word-break: break-word; max-width: 100%; }` and mobile spacing rules in `static/css/app.css` | `0px` horizontal overflow at `360x800` ([28-security-mfa-setup-mobile-360x800.png](gui-test-evidence/28-security-mfa-setup-mobile-360x800.png)) |
| 2 | **HIGH** | `axe-core` Critical (`label`, 24 nodes) on `/expenses/budgets/edit/` | Added `<label class="sr-only" for="...">` bindings in `templates/expenses/budget_form.html` and `.sr-only` CSS utility | `0` violations on `budget_edit` |
| 3 | **HIGH** | `axe-core` Serious (`listitem`) & Minor (`aria-allowed-role`) on `<ul class="messages" role="status">` | Moved status live-region wrapper to `<div role="status" aria-live="polite">` in `templates/base.html` | `0` violations across all flash-message screens |
| 4 | **MEDIUM** | Permanent focus outline on unfocused `.main-nav a`, missing header logout / forced-setup cue, duplicate form DOM IDs on `loans/detail.html` and `investments/detail.html` | Switched to `:focus-visible`, added consistent `<header class="site-header">` with `Log out` and onboarding status context, added form `auto_id` prefixes | Keyboard `Tab` focus passed; `0` duplicate DOM IDs; clean header screenshots |

### Additional Post-Remediation Security & Reporting UI Verified

- **Django `/admin/` disabled (`HTTP 404`):** Confirmed `/admin/` returns `404` in live browser navigation.
- **Hardened MFA Disable Screen (`mfa_disable`):** Verified [36-mfa-disable-desktop.png](gui-test-evidence/36-mfa-disable-desktop.png) rejects wrong passwords, rejects previously spent recovery codes, succeeds only with valid password + unused recovery code (or TOTP), and passes `axe-core` with `0` violations.
- **Quarterly Dashboard Partial-Budget Display:** Verified switching dashboard period to `quarter` renders partial budget coverage transparency (`1/3 months budgeted`) cleanly without breaking layout.
- **Executive Ledger UI, Mobile Optimization & PWA Diagnostics (`DESIGN.md` + Google Stitch `taste-design`):** Applied warm-stone (`#F4F3EF` / `#FFFFFF`) and botanical pine-obsidian (`#10201C` / `#152923` / `#0F6B50` / `#D4A85A`) color grading with `taste-design` sans-serif dashboard display typography, `100dvh` viewport sizing, `viewport-fit=cover` safe-area insets, `44px` mobile touch targets, `16px` non-zooming mobile inputs, compact `~64px` top header (`Menu` drawer toggle + `Log out`), zero-overlap 5-tab quick-navigation strip (`Home`, `Accounts`, `Income`, `Expenses`, `Budgets`), regenerated pine-and-brass PNG icons (`any` and `maskable` entries separated), favicon link eliminating `/favicon.ico` 404s, live **App & offline status (PWA)** diagnostics on `/security/`, and network-first `/static/` & `/offline/` caching in `/sw.js` (`ffv-shell-639d94d62278`). Verified all `36` refreshed screenshots (`0` layout issues across all `6` viewports, `0` `axe-core` violations across `34` audits).
- **Content-Hashed PWA Shell Cache:** Verified `/sw.js` registers active cache `ffv-shell-639d94d62278` in Chromium with zero private routes cached.

---

## 4. End-to-End Test Coverage (`75 + 3` Passed)

### Chromium Complete Journeys (`synth_owner` & `synth_member`)
- **Authentication, Forced Password Change & Throttling:** Root `/` redirect to `/login/`, invalid login error, forced `/password/change/`, mismatched password validation error, successful password rotation to `/dashboard/`, Owner & Member logout, and brute-force lockout (`HTTP 429`) against isolated `other_owner`.
- **Session Expiry (`SESSION_COOKIE_AGE = 4`):** Verified cookie expiration redirects authenticated reload cleanly to `/login/?next=/dashboard/`.
- **Navigation & Keyboard Focus:** Verified all `13` main nav links (`Dashboard`, `Accounts`, `Adjustments`, `Categories`, `Income`, `Expenses`, `Budgets`, `Loans`, `Credit Cards`, `Investments`, `Reports`, `Reminders`, `Security`) load cleanly + keyboard `Tab` focus check.
- **Financial Accounts, Adjustments & Categories:** Bank/Cash/Wallet creation, invalid 5-digit reference validation error, case-insensitive duplicate rejection, edit persistence, deactivation confirmations, zero-amount adjustment error, and signed adjustments (`+1250.50` / `-250.00`).
- **Income, Expenses & Receipts:** Invalid `0` amount error, income creation/edit, invalid `CREDIT_CARD` + bank account cross-field rejection, spoofed PNG magic-byte rejection, valid PNG receipt upload & download (`70` bytes verified).
- **Monthly Budgets:** Category limit alert (`EXCEEDED`), `Copy prior month's budget`, and `/expenses/budgets/history/`.
- **Loans, Cards & Investments:** Loan + EMI schedule generation, installment edit, EMI payment, balance snapshot reconciliation, `Early repayment calculator`, loan payment void confirmation, card purchase + CSV preview/commit + statement + payment without double-counting + payment void confirmation, SIP investment + contribution + manual valuation + activity void confirmation.
- **Dashboard, Analytics, Reminders, Exports & Bulk Import / Pagination:** `month` / `quarter` (with partial budget transparency) / `fy` views, 5/10-year analytics, reminders screen, CSV & JSON exports, CSV import invalid-row preview + 26-row import + duplicate warning, and `/expenses/` pagination (`Page 2 of 2`).
- **Cross-Household Isolation & MFA Lifecycle:** Verified `HTTP 404` on cross-household `/expenses/<id>/`, `HTTP 404` on `/admin/`, `/security/mfa/setup/` invalid/valid TOTP enrollment + recovery codes, `/mfa/verify/` invalid & single-use recovery code login, and `/security/mfa/disable/` password + spent-code rejection + unused-code disable.
- **Member Account Journey (`synth_member`):** Shared household dashboard & account visibility, member income & expense entry, member filtering, whitespace void-reason rejection, and soft-void confirmation.

### Cross-Browser WebKit (`27.2`) Journeys
- Verified owner login, dashboard & expenses across `1366x768`, `768x1024`, `393x852` (iPhone viewport), and `360x800` viewports, iPhone-viewport expense form submission, `/manifest.webmanifest` (`200 OK`), `navigator.serviceWorker` API availability, `axe-core` audit (`0` violations), and logout (`0` layout issues, `0` runtime console errors).
- *Playwright WebKit Screenshot Hook Note:* Playwright's internal `fullPage: true` screenshot injector injects a temporary helper stylesheet caught by strict `style-src 'self'` CSP in WebKit console hooks (`suppressWebkitShotCsp`); normal WebKit navigation and form flows execute cleanly with zero CSP errors.

### PWA Manifest, Service Worker & Offline Fallback (`Chromium 161`)
- `/manifest.webmanifest` (`200 OK`) and both icons (`192x192`, `512x512` PNG) loaded cleanly.
- `/sw.js` active (`ffv-shell-639d94d62278`), using network-first with cache fallback for `/static/css/app.css`, `/static/js/app.js`, icons, and `/offline/` (`privateCacheLeak = false`).
- Offline mode (`setOffline(true)` -> `/dashboard/`): rendered `/offline/` (`"Connection required"`) with zero private financial data exposed.

---

## 5. Screenshot Evidence Inventory (`docs/gui-test-evidence/`)

All **36** unique screenshots below were generated during the verified post-remediation Playwright run using synthetic household data:

| Area | Screenshot Evidence |
| --- | --- |
| Auth & Onboarding | [01-login-desktop.png](gui-test-evidence/01-login-desktop.png), [02-login-error-desktop.png](gui-test-evidence/02-login-error-desktop.png), [03-password-change-desktop.png](gui-test-evidence/03-password-change-desktop.png) |
| Responsive Dashboard (`6` Viewports) | [04-dashboard-desktop-1920x1080.png](gui-test-evidence/04-dashboard-desktop-1920x1080.png), [05-dashboard-laptop-1366x768.png](gui-test-evidence/05-dashboard-laptop-1366x768.png), [06-dashboard-tablet-768x1024.png](gui-test-evidence/06-dashboard-tablet-768x1024.png), [07-dashboard-mobile-390x844.png](gui-test-evidence/07-dashboard-mobile-390x844.png), [08-dashboard-small-mobile-360x800.png](gui-test-evidence/08-dashboard-small-mobile-360x800.png), [09-dashboard-iphone-393x852.png](gui-test-evidence/09-dashboard-iphone-393x852.png) |
| Accounts, Adjustments & Categories | [10-accounts-desktop.png](gui-test-evidence/10-accounts-desktop.png), [11-adjustments-desktop.png](gui-test-evidence/11-adjustments-desktop.png), [12-categories-desktop.png](gui-test-evidence/12-categories-desktop.png) |
| Income, Expenses, Validation & Receipts | [13-income-list-desktop.png](gui-test-evidence/13-income-list-desktop.png), [14-expense-form-validation-desktop.png](gui-test-evidence/14-expense-form-validation-desktop.png), [15-expenses-list-desktop.png](gui-test-evidence/15-expenses-list-desktop.png), [16-expense-detail-receipt-desktop.png](gui-test-evidence/16-expense-detail-receipt-desktop.png) |
| Monthly Budgets | [17-budget-detail-desktop.png](gui-test-evidence/17-budget-detail-desktop.png), [18-budget-edit-desktop.png](gui-test-evidence/18-budget-edit-desktop.png) |
| Loans, Cards & Investments | [19-loans-detail-desktop.png](gui-test-evidence/19-loans-detail-desktop.png), [20-emi-calendar-desktop.png](gui-test-evidence/20-emi-calendar-desktop.png), [21-cards-detail-desktop.png](gui-test-evidence/21-cards-detail-desktop.png), [22-card-import-preview-desktop.png](gui-test-evidence/22-card-import-preview-desktop.png), [23-card-report-desktop.png](gui-test-evidence/23-card-report-desktop.png), [24-investments-detail-desktop.png](gui-test-evidence/24-investments-detail-desktop.png) |
| Reports, Reminders, Exports & Imports | [25-analytics-desktop.png](gui-test-evidence/25-analytics-desktop.png), [26-reminders-desktop.png](gui-test-evidence/26-reminders-desktop.png), [27-exports-import-desktop.png](gui-test-evidence/27-exports-import-desktop.png) |
| MFA, Member View, Confirmation & Offline PWA | [28-security-mfa-setup-mobile-360x800.png](gui-test-evidence/28-security-mfa-setup-mobile-360x800.png), [29-mfa-recovery-codes-desktop.png](gui-test-evidence/29-mfa-recovery-codes-desktop.png), [30-mfa-verify-desktop.png](gui-test-evidence/30-mfa-verify-desktop.png), [36-mfa-disable-desktop.png](gui-test-evidence/36-mfa-disable-desktop.png), [31-member-expenses-filtered-desktop.png](gui-test-evidence/31-member-expenses-filtered-desktop.png), [32-confirmation-void-expense-desktop.png](gui-test-evidence/32-confirmation-void-expense-desktop.png), [33-pwa-offline-shell-desktop.png](gui-test-evidence/33-pwa-offline-shell-desktop.png) |
| WebKit Mobile (`393x852`) | [34-webkit-dashboard-iphone-393x852.png](gui-test-evidence/34-webkit-dashboard-iphone-393x852.png), [35-webkit-expenses-mobile-393x852.png](gui-test-evidence/35-webkit-expenses-mobile-393x852.png) |

---

## 6. Post-Remediation Regression & Static Checks

- `python manage.py test --noinput` -> **Passed (`88 / 88` OK, `194.534s`)** on PostgreSQL 17
- `python manage.py check` -> **Passed (`0 issues`)**
- `ruff check .` -> **Passed (`All checks passed!`)**
- `ruff format --check .` -> **Passed (`92 files already formatted`)**
