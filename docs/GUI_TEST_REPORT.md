# GUI, Visual & Accessibility Test Report — Family Finance Vault V1

**Test Date:** 2026-12-18 (`Asia/Kolkata`)  
**Host OS:** Windows (Automated Playwright Headless Runner against PostgreSQL 17 `test_family_finance` disposable database)  
**Target Data Policy:** **100% Synthetic Household Data Only** (`"Sharma Test Household"` & `"Kapoor Isolation Household"` created ephemerally and torn down on exit; real database and `.env` untouched)

---

## 1. Executive Summary

Automated real-browser testing was executed using **Playwright** and **`@axe-core/playwright`** across **Chromium `161.0.8219.4`** and **WebKit `27.2`** over 6 responsive viewports (`1920x1080` through `360x800`).

During the initial browser & accessibility pass, Playwright uncovered **4 concrete GUI / accessibility defects** (mobile `+535px` horizontal overflow on `/security/mfa/setup/`, 24 missing form labels on `/expenses/budgets/edit/`, broken semantic `<ul>`/`<li>` roles on flash messages in `base.html`, permanent `.main-nav a` focus outlines + tight confirmation spacing + awkward `.helptext` layout + duplicate HTML IDs across multi-form views). All **4** GUI/accessibility defects were fixed directly in the application templates, CSS, and view `auto_id` prefixes, and re-verified across both the full **69-test Django suite** and a clean end-to-end **Playwright confirmation pass**:

- **Playwright Functional Journeys:** **72 / 72** checks passed + **3 / 3** short-session expiry checks passed (`SESSION_COOKIE_AGE = 4` -> redirect to `/login/?next=/dashboard/`).
- **Accessibility (`axe-core`):** **33 / 33** page audits (`31` Chromium + `2` WebKit) passed with **`0` violations**.
- **Layout / Geometry Audit:** **`0` issues** across all `6` Chromium viewports and `4` WebKit viewports (`0px` horizontal overflow, `0` clipped texts, `0` overlapping controls, `0` sub-12px fonts, `0` duplicate DOM IDs).
- **Runtime Diagnostics:** **`0` unexpected console errors**, **`0` uncaught `pageerror` exceptions**, **`0` failed network requests**, **`0` unexpected HTTP `>= 400` responses**.
- **Visual Evidence:** **35** full-page screenshots saved under `docs/gui-test-evidence/`.

> **Important Simulation Boundary:** All mobile/tablet checks below used **automated headless desktop/emulated viewport sizing** in Chromium and WebKit on Windows (`1920x1080` to `360x800`). **No physical Android or iPhone hardware testing was performed.** Real-device Safari iOS A2HS ("Add to Home Screen") and Android Chrome WebAPK installation still require verification on physical devices over HTTPS staging before public release. Separately, backend/infrastructure release blockers documented in [RELEASE_AUDIT.md](file:///d:/family_finance_copilot_pack/docs/RELEASE_AUDIT.md) remain outside the scope of these GUI fixes.

---

## 2. Test Environment & Browser Matrix

| Component | Exact Version / Configuration |
| --- | --- |
| Chromium Engine | `161.0.8219.4` (Playwright `chromium-1260` / headless shell) |
| WebKit Engine | `27.2` (Playwright `webkit-2413`) |
| Accessibility Engine | `@axe-core/playwright` (`axe-core`) |
| Django / Python / DB | Django `6.1.4`, Python `3.12.10`, PostgreSQL `17` (isolated disposable `test_*` DB via `StaticLiveServerThread` on `http://localhost:<ephemeral-port>`) |

### Viewports Tested

| Viewport Label | Dimensions | Browsers Tested | Outcome |
| --- | --- | --- | --- |
| Desktop | `1920 x 1080` | Chromium | `0` layout issues across all major screens |
| Laptop | `1366 x 768` | Chromium, WebKit | `0` layout issues |
| Tablet | `768 x 1024` | Chromium, WebKit | `0` layout issues |
| Android-style mobile | `390 x 844` | Chromium | `0` layout issues |
| Small mobile | `360 x 800` | Chromium, WebKit | `0` layout issues (after fixing MFA `<code>` wrap) |
| iPhone-style viewport | `393 x 852` | Chromium, WebKit | `0` layout issues |

---

## 3. Defects Found, Fixed & Re-Verified

| # | Severity | Defect Discovered in Browser Run | Fix Applied | Post-Fix Verification |
| --- | --- | --- | --- | --- |
| 1 | **HIGH** | Unbreakable `<code>` OTPAuth URI on `/security/mfa/setup/` caused **`+535px` horizontal overflow** (`docSw=895` at `360px` viewport) | Added `code { overflow-wrap: anywhere; word-break: break-word; max-width: 100%; }` and mobile `@media (max-width: 600px)` spacing in [app.css](file:///d:/family_finance_copilot_pack/static/css/app.css) | `0px` horizontal overflow in `360x800` audit & [28-security-mfa-setup-mobile-360x800.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/28-security-mfa-setup-mobile-360x800.png) |
| 2 | **HIGH** | **`axe-core` Critical (`label`, 24 nodes)** on `/expenses/budgets/edit/`: category limit inputs and carry-forward checkboxes inside table cells had no accessible `<label>` | Added `<label class="sr-only" for="...">` bindings in [budget_form.html](file:///d:/family_finance_copilot_pack/templates/expenses/budget_form.html#L30-L31) with `.sr-only` utility class in [app.css](file:///d:/family_finance_copilot_pack/static/css/app.css) | `0` violations on `budget_edit` (`axe-core`) |
| 3 | **HIGH** | **`axe-core` Serious (`listitem`) & Minor (`aria-allowed-role`)** on every page rendering flash messages: `<ul class="messages" role="status">` broke `<ul> -> <li>` ARIA semantics | Wrapped `<ul class="messages">` inside `<div role="status" aria-live="polite">` in [base.html](file:///d:/family_finance_copilot_pack/templates/base.html) | `0` violations across `accounts_list`, `budget_detail`, `card_detail`, `investment_detail`, and all other views |
| 4 | **MEDIUM** | Permanent `outline: 2px solid #0969da` applied to `.main-nav a` even when unfocused; forced-password-change rendered 13 bouncing nav links with no logout button; no header logout on non-dashboard views; `.helptext` cramped next to `<select>`; duplicate DOM `id`s across multi-form `loans/detail.html` and `investments/detail.html` | Fixed `.main-nav a:focus-visible` rule, added `<header class="site-header">` with `Log out` action and `must_change_password` notice in [base.html](file:///d:/family_finance_copilot_pack/templates/base.html) & [app.css](file:///d:/family_finance_copilot_pack/static/css/app.css); set unique `auto_id` prefixes in [views.py](file:///d:/family_finance_copilot_pack/loans/views.py#L94-L108) & [views.py](file:///d:/family_finance_copilot_pack/investments/views.py#L69-L74); bumped SW shell cache to `ffv-shell-v2` in [urls.py](file:///d:/family_finance_copilot_pack/config/urls.py#L87) | Keyboard `Tab` test passed, `0` duplicate DOM IDs, clean nav/header screenshots, `69/69` Django tests OK |

---

## 4. End-to-End Test Coverage & Results (`72 + 3` Passed)

### Chromium Complete Journeys (`synth_owner` & `synth_member`)
- **Authentication, Forced Password Change & Throttling:** Root `/` redirect to `/login/`, invalid login error message, forced `/password/change/` redirect, mismatched password validation error, successful password rotation to `/dashboard/`, Owner & Member logout, and brute-force lockout (`HTTP 429`) against isolated `other_owner` test account.
- **Session Expiry (`SESSION_COOKIE_AGE = 4`):** Logged in on `/dashboard/`, waited `8.5s` past cookie expiry (`expires` timestamp + async SW load), reloaded `/dashboard/`, verified redirect to `/login/?next=/dashboard/`.
- **Navigation & Keyboard Focus:** Verified all `13` main nav links (`Dashboard`, `Accounts`, `Adjustments`, `Categories`, `Income`, `Expenses`, `Budgets`, `Loans`, `Credit Cards`, `Investments`, `Reports`, `Reminders`, `Security`) load cleanly + `Tab` moves focus to interactive controls (`focused=a`).
- **Financial Accounts, Adjustments & Categories:** Bank/Cash/Wallet creation, invalid 5-digit masked reference validation, case-insensitive duplicate account & category rejection, edit persistence, deactivation confirmation screens (`/finance/accounts/<pk>/deactivate/`, `/finance/categories/<pk>/deactivate/`), zero-amount adjustment error, positive (`+1250.50`) and negative (`-250.00`) adjustments.
- **Income, Expenses & Receipts:** Invalid `0` amount error, income creation/edit, invalid `CREDIT_CARD` + bank account cross-field rejection, spoofed PNG magic-byte rejection, valid PNG receipt upload & private attachment download (`70` bytes verified).
- **Monthly Budgets:** Category limit alerts (`EXCEEDED` badge), `Copy prior month's budget`, and `/expenses/budgets/history/`.
- **Loans & EMIs:** Loan creation, EMI schedule generation (`Generate future schedule`), installment editing, linked EMI payment, manual balance snapshot reconciliation, `Early repayment calculator` savings output, payment void confirmation (`/loans/payments/<pk>/void/`), and `/loans/calendar/`.
- **Credit Cards:** Card creation, unlinked credit-card purchase, Card CSV import invalid-row preview & valid commit, statement generation/edit, bill settlement without double-counting, card payment void confirmation, and `/cards/report/`.
- **Investments:** Investment creation (`SIP`), contribution activity linked to bank account, manual valuation snapshot, activity void confirmation (`/investments/activities/<pk>/void/`).
- **Dashboard, Analytics, Reminders, Exports & Bulk Import / Pagination:** `month` / `quarter` / `fy` dashboard period switching, 5-year / 10-year analytics, reminders screen, CSV (`income`, `expenses`, `accounts`) and JSON household exports, invalid CSV import preview error, 26-row CSV import + duplicate preview warning, and `/expenses/` pagination (`Next` / `Previous`, `Page 2 of 2`).
- **Cross-Household Isolation & MFA Lifecycle:** Verified `HTTP 404` when `synth_owner` requests Household B `/expenses/<id>/`; tested `/security/mfa/setup/` invalid TOTP error, valid TOTP enrollment, recovery code generation, logout -> `/mfa/verify/` invalid/recovery login, and `/security/mfa/disable/` wrong-password error & clean disable.
- **Member Account Journey (`synth_member`):** Logged in as second household member, confirmed shared `"Sharma Test Household"` dashboard & `"HDFC Family Savings"` account visibility, added member income & expense, filtered expenses by `Member`, verified blank/whitespace void reason error, and confirmed voiding on `/expenses/<pk>/void/`.

### Cross-Browser WebKit (`27.2`) Journeys
- Verified owner login, dashboard & expenses mobile viewports (`1366x768`, `768x1024`, `393x852`, `360x800`), iPhone-viewport (`393x852`) expense creation, `/manifest.webmanifest` (`200 OK`), `navigator.serviceWorker` API availability, `axe-core` accessibility (`0` violations), and logout (`0` layout issues, `0` app runtime console errors).
- *Note on Playwright WebKit Full-Page Screenshot Hook:* Direct WebKit probe confirmed that calling Playwright's `page.screenshot({ fullPage: true })` injects an internal helper stylesheet that WebKit's strict `style-src 'self'` CSP rejects in the console, while real WebKit page navigation/submission without the screenshot helper produces **`0` CSP/console errors**.

### PWA Manifest, Service Worker & Offline Fallback (`Chromium 161`)
- `/manifest.webmanifest`: `200 OK`, `"name": "Family Finance Vault"`, `"start_url": "/dashboard/"`, `"display": "standalone"`, `192x192` & `512x512` PNG icons verified `200 OK`.
- Service worker (`/sw.js`): `swState = "activated"`, cache `ffv-shell-v2` contains **only** `/static/css/app.css`, `/static/js/app.js`, `/static/icons/icon-192.png`, `/static/icons/icon-512.png`, `/offline/` (`privateCacheLeak = false`).
- Offline test (`context.setOffline(true)` -> `/dashboard/`): rendered `/offline/` (`"Connection required"`) with zero private financial data leaked.

---

## 5. Automated Accessibility (`axe-core`) Summary

All **33** audited page renders (`31` Chromium + `2` WebKit) returned **`0` accessibility violations** after fixes:

- **Chromium (`0` violations on all 31 pages):** `login`, `password_change`, `dashboard`, `account_deactivate`, `accounts_list`, `adjustments`, `categories`, `income_form`, `income_list`, `expense_form`, `expenses_list`, `budget_edit`, `budget_detail`, `budget_history`, `loan_form`, `loan_detail`, `emi_calendar`, `card_form`, `card_detail`, `card_report`, `investment_form`, `investment_detail`, `analytics`, `reminders`, `exports`, `csv_import`, `security_settings`, `mfa_setup`, `mfa_verify`, `offline`, `expense_void`.
- **WebKit (`0` violations on both audited pages using dedicated `bypassCSP` accessibility context so `axe` stylesheet injection runs cleanly under WebKit):** `webkit-dashboard`, `webkit-expenses-mobile`.

---

## 6. Screenshot Evidence Inventory (`docs/gui-test-evidence/`)

All **35** screenshots below were generated during the verified post-fix Playwright run using synthetic household data:

| Area | Screenshot Evidence |
| --- | --- |
| Auth & Onboarding | [01-login-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/01-login-desktop.png), [02-login-error-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/02-login-error-desktop.png), [03-password-change-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/03-password-change-desktop.png) |
| Responsive Dashboard (`6` Viewports) | [04-dashboard-desktop-1920x1080.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/04-dashboard-desktop-1920x1080.png), [05-dashboard-laptop-1366x768.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/05-dashboard-laptop-1366x768.png), [06-dashboard-tablet-768x1024.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/06-dashboard-tablet-768x1024.png), [07-dashboard-mobile-390x844.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/07-dashboard-mobile-390x844.png), [08-dashboard-small-mobile-360x800.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/08-dashboard-small-mobile-360x800.png), [09-dashboard-iphone-393x852.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/09-dashboard-iphone-393x852.png) |
| Accounts, Adjustments & Categories | [10-accounts-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/10-accounts-desktop.png), [11-adjustments-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/11-adjustments-desktop.png), [12-categories-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/12-categories-desktop.png) |
| Income, Expenses, Validation & Receipts | [13-income-list-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/13-income-list-desktop.png), [14-expense-form-validation-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/14-expense-form-validation-desktop.png), [15-expenses-list-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/15-expenses-list-desktop.png), [16-expense-detail-receipt-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/16-expense-detail-receipt-desktop.png) |
| Monthly Budgets | [17-budget-detail-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/17-budget-detail-desktop.png), [18-budget-edit-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/18-budget-edit-desktop.png) |
| Loans, Cards & Investments | [19-loans-detail-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/19-loans-detail-desktop.png), [20-emi-calendar-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/20-emi-calendar-desktop.png), [21-cards-detail-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/21-cards-detail-desktop.png), [22-card-import-preview-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/22-card-import-preview-desktop.png), [23-card-report-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/23-card-report-desktop.png), [24-investments-detail-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/24-investments-detail-desktop.png) |
| Reports, Reminders, Exports & Imports | [25-analytics-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/25-analytics-desktop.png), [26-reminders-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/26-reminders-desktop.png), [27-exports-import-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/27-exports-import-desktop.png) |
| MFA, Member View, Confirmation & Offline PWA | [28-security-mfa-setup-mobile-360x800.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/28-security-mfa-setup-mobile-360x800.png), [29-mfa-recovery-codes-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/29-mfa-recovery-codes-desktop.png), [30-mfa-verify-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/30-mfa-verify-desktop.png), [31-member-expenses-filtered-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/31-member-expenses-filtered-desktop.png), [32-confirmation-void-expense-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/32-confirmation-void-expense-desktop.png), [33-pwa-offline-shell-desktop.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/33-pwa-offline-shell-desktop.png) |
| WebKit Mobile (`393x852`) | [34-webkit-dashboard-iphone-393x852.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/34-webkit-dashboard-iphone-393x852.png), [35-webkit-expenses-mobile-393x852.png](file:///d:/family_finance_copilot_pack/docs/gui-test-evidence/35-webkit-expenses-mobile-393x852.png) |

---

## 7. Unresolved Issues & Non-Simulated Verification Gaps

1. **Physical Mobile Device Testing Not Performed:** Viewport emulation (`390x844`, `360x800`, `393x852`) on Windows Playwright Chromium and WebKit does **not** verify actual iOS Safari (A2HS, virtual keyboard behavior, date/month native pickers, FaceID/autofill) or physical Android Chrome WebAPK installation over real HTTPS.
2. **HTML5 Native Validation vs Custom Error UX:** Browser native `required`/`min` attributes block empty/zero submission until triggered cleanly by user typing or bypassed (e.g., server-side errors were exercised after removing `min`/`maxlength` constraints where browser validation otherwise intercepts).
3. **Interactive Dialog Modals:** The application uses dedicated Django confirmation pages (e.g., `account_deactivate`, `category_deactivate`, `expense_void`, `mfa_disable`) rather than JavaScript modals (`<dialog>`). All dedicated confirmation pages were exercised end-to-end.
4. **Non-GUI Release Blockers Still Open:** All critical/high GUI & accessibility defects were resolved and re-verified (`0` open GUI/axe issues), **however** production deployment remains blocked by the non-GUI security/infrastructure/backup items documented in [RELEASE_AUDIT.md](file:///d:/family_finance_copilot_pack/docs/RELEASE_AUDIT.md) (notably Docker `HEALTHCHECK` vs HTTPS redirect/hosts, reverse-proxy `X-Forwarded-For` handling, `/admin/` exposure, optional MFA enrollment, and `private_uploads` backup coverage).

---

## 8. Post-Fix Regression & Static Checks

All checks below ran **after** the final template/CSS/view edits:

- `python manage.py test` -> **Passed (`69` tests ran in `145.429s`, `OK`)** on PostgreSQL 17
- `python manage.py check --deploy --settings=config.settings.production` -> **Passed (`0 issues`)**
- `ruff check .` -> **Passed (`All checks passed!`)**
- `ruff format --check .` -> **Passed (`89 files already formatted`)**
