# Product Requirements & Technical Specification
## Family Finance Vault

**Document purpose:** Product and engineering source of truth for implementation with VS Code Copilot.

**Product type:** Private, household-shared personal finance tracker delivered as an installable Progressive Web App (PWA).

**Primary users:** Two authorised household members (the owner and spouse).

**Locale defaults:** India; INR (₹); `Asia/Kolkata`; English.

**Version:** 1.0 — initial build specification.

---

## 1. Product vision

Build a private, reliable, long-lived household finance application that lets two authorised people record and review income, spending, budgets, loans, EMIs, credit-card statements and payments, investments, savings and available cash. It must work on Android, iPhone and Windows through a responsive browser and be installable as a PWA.

The application must preserve financial history for many years. It must support monthly, annual and multi-year comparisons so the household can understand how spending, debt repayment, savings and investing habits change over time.

This is a record-keeping and reporting tool. It must not give investment, lending, tax or legal advice, and it must not connect to bank accounts automatically in version 1.

## 2. Product principles

1. **Privacy first:** only explicitly provisioned household accounts can sign in; no public registration.
2. **One application:** one Django project and one PostgreSQL database. Avoid a separate frontend framework, backend framework, hosted auth service or microservices.
3. **Data integrity:** use proper relational models, transactions, constraints, audit history and tested calculations.
4. **Long-term continuity:** retain historical records, provide exports and test backup restoration.
5. **Transparent calculations:** every dashboard metric must have a documented formula and avoid double-counting.
6. **Secure by default:** deny access unless explicitly authorised; protect data in transit, at rest and in backups.
7. **Low maintenance:** use Django features and a small, pinned dependency set.

## 3. Scope

### 3.1 Version 1 must include

- Two individually authenticated users sharing one household.
- A responsive dashboard and installable PWA shell.
- Income records.
- Cash/bank account records and opening balances.
- Expense records with categories and payment methods.
- Monthly budgets, category budgets and actual-versus-budget reporting.
- Loans and EMI schedules, including due dates and payment history.
- Credit cards, statement cycles, bill-generation dates, due dates, statement amounts and payment history.
- Investment accounts/assets, contributions, withdrawals and valuation snapshots.
- Monthly, yearly and multi-year reports.
- In-app upcoming-payment calendar and reminders.
- CSV import with preview/validation and CSV/JSON export.
- Audit history and soft-void/correction of historical entries.
- Automated backups and a documented restore procedure.
- VPS deployment configuration and production security checklist.
- Automated tests for financial calculations, permissions, security-sensitive flows and the principal user journeys.

### 3.2 Explicitly out of scope for version 1

- Automatic bank-account aggregation or open-banking integrations.
- Storing bank login credentials, UPI PINs, CVVs or full credit-card numbers.
- Executing payments, initiating transfers or placing investment orders.
- Tax filing, investment recommendations, credit scoring or financial advice.
- Native Android/iOS apps built separately from the PWA.
- Offline viewing or editing of financial records.
- Multi-currency accounting. Design so it can be added later, but v1 uses INR only.
- Email/SMS/WhatsApp provider integration. Provide in-app reminders first; external delivery can be added later.

## 4. User roles and access model

### 4.1 Household model

- Create a `Household` record.
- Each authorised user has an individual Django account and a membership in the household.
- Both members can view and edit shared household financial data.
- Track `created_by`, `updated_by`, timestamps and household ownership on relevant records.
- Structure models so a record belongs to exactly one household and every query is scoped to the current user's active household.
- A user with no active membership must not access household data.

### 4.2 Provisioning

- No public sign-up page or public account-creation API.
- Provision the first owner and second member using a secure management command or an authenticated owner-only invitation flow. For v1, prefer a management command so no email provider is required.
- Create only the two intended users unless a deliberate future product decision changes the limit.
- Never use default passwords. Generate or request a one-time password through an interactive terminal prompt, force a password change on first sign-in, and do not write credentials to logs.
- Provide a secure staff/administrative recovery procedure over SSH. Do not expose an unprotected admin or debug interface.

### 4.3 Authorisation rules

- Authentication alone is not sufficient: verify household membership for every household-owned object.
- Apply household scoping in views/services and test it for detail pages, updates, deletes/voids, search, exports, imports, reports and downloads.
- Never trust a submitted `household_id`, owner ID or account ID from the browser. Derive ownership from the authenticated user.
- Return a safe 404 or 403 for unauthorised object access without disclosing whether another household's record exists.
- Both authorised members have shared read/write access in v1. Keep a role field for future expansion, but do not add complex permission tiers now.

## 5. Technology and architecture

### 5.1 Required stack

- **Backend and page rendering:** Django (Python), using Django templates, views, forms, ORM and built-in authentication/session facilities.
- **Database:** PostgreSQL.
- **Frontend:** semantic HTML, responsive CSS and minimal vanilla JavaScript. No React or separate SPA.
- **PWA:** web app manifest and a minimal service worker for the app shell only.
- **Production application server:** a production WSGI or ASGI server such as Gunicorn; never Django `runserver` in production.
- **Reverse proxy and HTTPS:** Caddy or an equivalent reverse proxy with automatic TLS.
- **Deployment:** Docker Compose is acceptable for reproducibility; keep the number of services minimal (Django app, PostgreSQL, reverse proxy). Do not add Redis or a task queue unless a demonstrated requirement needs it.
- **Testing:** Django's built-in test framework. Add Playwright only for a small number of browser end-to-end smoke tests if supported by the development environment.
- **Code quality:** Ruff for lint/format. Dependency audit tooling may be used in the final release check.

### 5.2 Version policy

At project creation, check the official Django download and supported-versions pages. Choose a supported stable release compatible with the selected Python and PostgreSQL versions; prefer the supported LTS release when practical. Pin Django and all runtime dependencies in a lock/requirements file. Do not use Django development/nightly builds. Upgrade to security patch releases and document the upgrade process.

As of 16 December 2026, Django's official download page lists 6.1.4 as the latest official release and 5.2.20 as the maintained LTS series. Re-check at implementation time because this information changes. Official source: https://www.djangoproject.com/download/.

### 5.3 Application structure

Use a clear modular Django project. Suggested apps (adjust only if it keeps the implementation simpler):

- `core` — household, membership, base mixins, audit events, common utilities.
- `accounts` — cash/bank account records and opening balances.
- `income` — income sources and income entries.
- `expenses` — categories, expense entries and budgets.
- `loans` — loan records, EMI schedule and payment records.
- `cards` — credit cards, statement periods, card transactions and payments.
- `investments` — investment products/accounts, activity and valuation snapshots.
- `reports` — dashboard queries, summaries and exports.

Avoid unnecessary apps if a smaller structure is clearer. Keep business calculations in testable service functions, not duplicated across templates and views.

### 5.4 Environments and configuration

- Separate development and production settings, or use a clean environment-based settings approach.
- Read secrets from environment variables or a protected environment file outside source control.
- Commit `.env.example` with placeholder names only, never real values.
- `DEBUG=False` in production; configure `ALLOWED_HOSTS`, CSRF trusted origins and secure cookies explicitly.
- Never commit `SECRET_KEY`, DB passwords, backup encryption keys, TOTP recovery codes or user credentials.
- Provide clear local setup instructions and a repeatable deployment procedure.

## 6. Core functional requirements

### 6.1 Dashboard

Show a selected month and year (default to the current month in `Asia/Kolkata`) with:

- Total household income.
- Total expenses, including purchases made by credit card, grouped by transaction date.
- EMI amounts due and paid in the selected month.
- Credit-card statement totals, paid amounts and pending amounts.
- Investment contributions and withdrawals.
- Budget total, actual spending and budget remaining.
- Estimated cash available across tracked cash/bank accounts.
- Upcoming EMIs and credit-card due dates.
- Savings/surplus indicators and charts for income, expenses and investments.

Every number must link to a detail or report page. Display empty states clearly; never present missing data as zero without an indication that records may be incomplete.

### 6.2 Accounts and opening balances

- Support cash, savings/current bank accounts and other manually tracked cash-equivalent accounts.
- Store account nickname, institution name (optional), account type, opening balance, opening-balance date, active status and last four digits only where useful.
- Do not store internet-banking usernames/passwords, card CVVs, UPI PINs or full card/account numbers.
- Allow the user to enter a starting balance on the date tracking begins and later record balance adjustments with reason and audit trail.
- Label derived balances as **tracked/estimated balances**. They are only accurate if the user enters all relevant transactions and reconciliations.

### 6.3 Income

- Record amount, date, source/category, received-into account, description and optional notes.
- Support both household members' income and identify who entered the record.
- Allow salary, bonus, business income, interest, rent, refunds and other user-defined categories.
- Provide monthly and annual totals by source and member.

### 6.4 Expenses

- Record amount, transaction date, category, description, payment method, paying account/card and optional notes/receipt reference.
- Include common categories such as groceries, rent, utilities, transport, healthcare, education, shopping, dining, travel, subscriptions and miscellaneous. Allow household-managed categories.
- Support recurring expense labels but do not silently create paid transactions without user confirmation.
- Distinguish transaction date from payment/settlement date where relevant.
- Support filters by month, date range, category, payment method and household member.
- Store only safe metadata for uploaded files; validate type and size, keep uploads outside executable paths and prevent public access.

### 6.5 Monthly budget

- Create a total monthly budget and optional per-category limits.
- Support copying a prior month's budget as a starting point without changing old months.
- Show planned amount, actual expenses and remaining/over-budget amount.
- Calculate category actuals from expense transaction dates, including card purchases.
- A budget edit must not rewrite past expenses or historical reports.

### 6.6 Loans and EMIs

- Store lender/nickname, loan type, original principal, start date, original/known tenure, annual interest rate (optional if unknown), EMI amount, due day, next due date, status and notes.
- Store each scheduled installment separately, with due date, expected amount, principal component (optional), interest component (optional), amount paid, paid date, source account, status and reference.
- Allow manual schedule entry and optional schedule generation for a fixed EMI when the required inputs are known.
- Do not invent principal/interest splits or outstanding balances. Allow the user to enter actual splits or periodic lender-provided outstanding-balance snapshots.
- Support partial payments, missed payments, early payments, changed EMI and variable interest rate through explicit schedule updates. Preserve old schedule/payment history.
- Provide upcoming EMI calendar and paid/pending/overdue reports.

### 6.7 Credit cards and statements

- Store issuer, nickname, last four digits only, statement-generation day, payment due-day rule, status and optional credit limit.
- For each statement, store billing period start/end, generation date, due date, total amount due, minimum amount due, amount paid, paid date(s), status and optional statement reference/file.
- Handle statement/due dates near month-end safely (e.g. a configured day 31 in a shorter month). Store actual dates on each statement; do not repeatedly infer a due date from a day number after the statement has been created.
- Record card purchases as expenses and link them to a card and, where possible, the relevant statement.
- Allow statement totals to be recorded even when line-item transactions are not yet imported. Clearly mark such a statement as **not itemised**; do not invent expense categories from a statement total.
- Record card bill payments as liability settlements, not new expenses. Payment may be partial and may be linked to a bank/cash account and statement.
- Show generated amount, total paid, remaining due, minimum due, due date and payment status.
- Prevent double-counting: a card purchase is an expense once; paying that card statement is not another expense.

### 6.8 Investment tracking

- Support asset types such as mutual funds, stocks, ETFs, fixed deposits, PPF, EPF, NPS, gold and other manually defined investments.
- Record investment name/provider (optional), owner/member, account/reference nickname, asset type and status.
- Record contributions/purchases, withdrawals/sales, dividends/interest and fees with dates and amounts. Capture source cash/bank account where appropriate.
- Record valuation snapshots by date and value, with optional units and unit price where relevant.
- Show total contributions, withdrawals, latest entered valuation and simple gain/loss (latest valuation minus net contributions) with a clear note that this is not a time-weighted or money-weighted return.
- Do not claim live market valuation. No market-data API in v1.

### 6.9 Historical reports

Provide month, quarter, financial-year and calendar-year views, plus custom date ranges. Financial year defaults to April–March for India but must be clearly labelled and configurable if necessary.

Required trends:

- Income versus expenses.
- Spending by category.
- Budget versus actual by month.
- EMI/debt payments and outstanding balances where supplied.
- Credit-card bill generation, payment and pending balances.
- Investment contributions and entered valuations.
- Savings/surplus trend.
- Annual comparisons and multi-year changes.

Never compare partial periods without labelling them. Use stored historical records, not current values copied backwards.

### 6.10 Reminders and calendar

- In-app calendar/list for upcoming EMI due dates and credit-card payment dates.
- Reminder states: upcoming, due today, paid, overdue, dismissed.
- Avoid duplicate reminders for the same bill/date.
- Browser notifications may be optional and permission-based; in-app reminders must work without granting notification permission.
- External email/SMS providers are not part of v1.

### 6.11 Import and export

- CSV import must have a preview and validation step before saving.
- Show invalid rows and reasons; never silently skip invalid rows.
- Include duplicate detection using a stable fingerprint where feasible; ask for confirmation before importing potential duplicates.
- Support exporting relevant household data to CSV and full structured export to JSON.
- Exports must be authenticated, household-scoped and tested against cross-household access.
- Export historical records, categories and relevant references so the data can be migrated later.

## 7. Accounting and calculation rules (critical)

Copilot must implement these definitions consistently and add tests for them. Do not use one ambiguous "remaining amount" formula for every purpose.

### 7.1 Budget remaining

`budget_remaining = monthly_budget_limit - eligible_expenses_for_month`

Eligible expenses are expense transactions grouped by their transaction date and category, regardless of whether they were paid in cash, bank or credit card. A negative amount means the budget has been exceeded.

### 7.2 Credit-card accounting

- A card purchase contributes to expense totals on the purchase transaction date.
- A card payment contributes to cash/bank outflow and reduces the card liability/statement due.
- A card payment must not contribute to expense totals again.
- Statement totals are a billing summary, not an additional expense if the underlying purchases have already been recorded.
- If only a total statement is entered and purchases are not itemised, report it as an unitemised card statement and do not also treat it as detailed category spend.

### 7.3 EMI and investment distinctions

- EMI payments are shown as debt cash outflow/commitment, separate from ordinary discretionary expenses.
- If principal/interest split is known, show the components separately. Do not fabricate the split.
- Investment contributions are savings/investment cash outflows, not ordinary consumer expenses.
- Investment withdrawals are cash inflows from investments, not salary/income.

### 7.4 Estimated monthly surplus

Show a clearly labelled planning metric:

`estimated_surplus = income_received - recorded_expenses - EMI_payments - investment_contributions`

Do not subtract credit-card statement payments again because the underlying card purchases are already included in recorded expenses. Show the assumptions and a data-completeness note beside the metric. If the user has not recorded all expenses, EMI payments or investments, the figure is incomplete.

### 7.5 Tracked available cash

Calculate cash/bank balances from opening balances and recorded cash movements only. Include income deposits, cash/bank-paid expenses, EMI payments, card bill settlements, investment contributions/withdrawals and recorded transfers. A card purchase does not reduce bank cash until the card bill is paid. Internal transfers between tracked household cash/bank accounts must not change the combined household cash total.

Label this as **tracked available cash**, not verified bank balance. Provide a manual reconciliation/adjustment flow with audit history. Document the formula in code and UI help text.

### 7.6 Money/date precision

- Use `DecimalField` and Python `Decimal` for all money. Never use float for money.
- Set a consistent INR precision and rounding policy; do not mix rounding approaches.
- Use local date fields for financial dates and `Asia/Kolkata` for local display and reminders.
- Store timestamps in timezone-aware form.
- Test month ends, leap years, April–March financial year boundaries and time-zone conversions.

## 8. Data model guidance

Copilot should design and document the final schema before adding all modules. At minimum, model the following concepts with explicit foreign keys, constraints and indexes:

- `Household`
- `HouseholdMembership` (user, household, role/status)
- `AuditEvent` (actor, action, model/object reference, timestamp, safe metadata; do not store secret or unnecessary financial payloads)
- `FinancialAccount` (household, type, nickname, opening balance/date, status)
- `IncomeCategory` and `IncomeEntry`
- `ExpenseCategory` and `ExpenseEntry`
- `MonthlyBudget` and `BudgetCategoryLimit`
- `Loan` and `LoanInstallment` (or equivalent explicit schedule/payment design)
- `CreditCard`, `CardStatement`, `CardTransaction`/card-linked expense and `CardPayment`
- `InvestmentAccount`/`InvestmentAsset`, `InvestmentActivity` and `InvestmentValuation`
- `Reminder` or a derived reminder service (avoid storing redundant schedule data unnecessarily)

Requirements:

- Household-owned records must have a household foreign key and indexes for common household/date filters.
- Add uniqueness constraints for appropriate business keys (e.g. one budget per household/month; unique membership per user/household; unique statement cycle per card where appropriate).
- Use `PROTECT`/`RESTRICT` or soft-voiding for records referenced by historical transactions. Do not cascade-delete financial history.
- Keep source-of-truth transaction records; derive summaries rather than storing mutable monthly totals unless there is a tested snapshot requirement.
- Use `transaction.atomic()` for multi-record financial operations.
- Add created/updated timestamps and actor references where appropriate.
- Document model relationships and the financial formulas.

## 9. Privacy, security and operational controls

### 9.1 Application security

- Use Django authentication and password validators; store passwords only through Django's password hashing system.
- Add login throttling/temporary lockout using a maintained, compatible small dependency or a carefully tested approach. Never log passwords or tokens.
- Add MFA/TOTP if it can be implemented with a maintained compatible package without destabilising the core. If deferred from the first usable build, record it explicitly as a security release blocker before real financial data is entered.
- Enforce CSRF on state-changing browser requests. Do not exempt financial actions.
- Use Django template auto-escaping; validate input server-side; do not construct SQL from user input.
- Use secure, HTTP-only, SameSite cookies; secure cookies in production; short, configurable inactivity/session lifetime; session rotation on login and password change.
- Configure HTTPS redirect, HSTS after HTTPS verification, secure proxy headers only for a trusted reverse proxy, `ALLOWED_HOSTS`, CSRF origins and `DEBUG=False` in production.
- Set security headers including a suitable Content Security Policy where practical; avoid unsafe inline scripts.
- Limit request body and upload size. Validate allowed file types; do not execute uploaded files; store uploads privately.
- Do not cache authenticated HTML, account pages, report pages, exports or financial API responses in browser or service-worker caches.
- Avoid third-party analytics, ad scripts, tracking pixels, external fonts or unnecessary JavaScript CDNs.

### 9.2 Household privacy

- All household data is private and never public/indexable.
- Every list, detail, create, update, void, import, export and report endpoint must enforce membership.
- Add automated negative tests for changing object IDs/URLs and attempting to access another household's data.
- Provide logout, password change and session revocation/recovery procedures.
- Do not expose financial data in application logs, error pages, analytics or exception traces.

### 9.3 Encryption and threat model

For v1:

- Enforce HTTPS for all browser traffic.
- Use encrypted VPS storage where the provider supports it; verify rather than assume this feature exists.
- Encrypt database backups and uploaded financial documents before storing them outside the VPS.
- Keep encryption keys separate from the backup files and outside source control.
- Restrict database network access to the private Docker network/localhost; do not publish PostgreSQL to the internet.
- Restrict SSH to keys, disable password SSH login where operationally safe, use a firewall, keep OS/packages patched and configure intrusion/login protection.

Important limitation: ordinary HTTPS, database permissions and disk encryption do not make the application zero-knowledge. A VPS root administrator or compromised application server may access data while the app is running. Do not claim that hosting-provider administrators are cryptographically unable to see data. Full client-side/zero-knowledge encryption is a separate advanced design: it affects server-side reporting, search, backups and account recovery, so it must be designed and threat-modelled explicitly rather than added as a casual field-encryption package.

### 9.4 PWA privacy

- Provide `manifest.webmanifest`, appropriate icons, theme colour and installable app metadata.
- Service worker may cache only versioned static app-shell assets and a generic offline page.
- Never cache authenticated pages, private reports, form submissions, JSON data, exports or uploaded documents.
- Do not store private financial data in localStorage, IndexedDB or Cache API.
- When offline, show a clear message that financial information requires a secure connection. Do not imply that offline changes were saved.
- Support responsive layouts, keyboard navigation, touch targets and semantic controls.

### 9.5 VPS operations and backups

- Use a production server, not `runserver`.
- Run the application as a non-root user.
- Keep PostgreSQL on a private network and expose only HTTPS (and tightly restricted SSH) publicly.
- Set resource limits where practical; configure health checks and restart policy.
- Use automated encrypted backups stored outside the VPS. Retain daily and periodic longer-term backups according to a documented schedule.
- Back up database and private uploads. Keep a separate copy of recovery instructions and encryption keys.
- Test restoration into a separate environment before production use and periodically thereafter.
- Define update/patch routine, monitoring for disk space and service availability, and an incident/recovery checklist.

## 10. User experience and accessibility

- Clean, calm, readable design; avoid a cluttered dashboard.
- Mobile-first responsive layouts; forms must work with touch and desktop keyboard/mouse.
- Use consistent navigation: Dashboard, Transactions, Budget, Loans & EMIs, Credit Cards, Investments, Reports, Reminders, Settings.
- Provide month/year selectors and clear date labels.
- Show validation errors beside fields and preserve safe user input after validation failure.
- Confirm high-impact actions such as voiding a record, importing transactions or exporting all data.
- Use accessible labels, semantic HTML, visible focus, sufficient contrast and sensible empty/loading/error states.
- Never show a raw exception or stack trace to the user.

## 11. Testing requirements and definition of done

### 11.1 Required automated tests

Use Django's built-in test runner and `TestCase`/`TransactionTestCase`. Add a small Playwright suite for a few critical browser journeys if feasible.

**Authentication/security**

- Login/logout and invalid credential handling.
- Password validation and password-change session behaviour.
- No public registration route.
- Anonymous users are redirected/denied from all private pages.
- Session cookies/security settings are correct under production configuration.
- CSRF enforced on create/update/void/payment/import actions.
- Login throttling/lockout if implemented.

**Authorisation/isolation**

- Both household members can see and edit shared records.
- A user outside the household cannot access any record, report, import or export.
- Manipulating IDs, URL parameters, submitted foreign keys or form data cannot change household ownership or access another household's records.
- Users without membership are denied.

**Financial correctness**

- Decimal calculations and rounding.
- Budget remaining and over-budget calculations.
- Card purchase counted once as expense; card payment not counted as a second expense.
- Partial card payments and remaining statement due.
- Statement generation and due-date month-end handling (28/29/30/31), including leap years.
- EMI due dates, partial payments, payment status and manual principal/interest handling.
- Loan principal/interest not fabricated when unknown.
- Investment contributions, withdrawals and valuation gain/loss.
- Cash/bank balance movement, internal transfers and reconciliation adjustments.
- No cross-month or cross-year leakage in reports.
- `Asia/Kolkata` dates, daylight/time-zone handling where applicable and April–March financial-year boundaries.

**Data integrity and imports/exports**

- Required fields, constraints, duplicate detection and invalid CSV rows.
- Transaction rollback if a multi-record operation fails.
- Void/correction retains history and audit event.
- Household-scoped CSV/JSON exports.
- Export/import round-trip for supported fields without precision loss.

**PWA and UI**

- Manifest loads and required icons exist.
- Service worker caches static resources only; private URLs/data are never cached.
- Mobile layout smoke tests at common Android/iPhone viewport sizes and desktop browser size.
- Forms keyboard-accessible and have labels; validation states are visible.

**Deployment/security**

- `python manage.py check --deploy` against production settings.
- `DEBUG=False`, correct host/CSRF settings, HTTPS and secure cookie configuration.
- Database not exposed publicly.
- Secrets absent from git and logs.
- Backup creation and restoration test completed.
- Migrations apply cleanly to a fresh database and an existing test database.

### 11.2 Final commands (adapt to actual project tooling)

Run and record results for:

```bash
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
python manage.py check --deploy --settings=<project>.settings.production
ruff check .
ruff format --check .
```

Also run a dependency audit (for example, `pip-audit`) and the Playwright critical-path suite if configured. Do not mark a command as passed unless its exit status is successful. Document any command that could not run and why.

### 11.3 Definition of done

The product is not done merely because pages render. It is done only when:

- Every v1 module in scope is implemented and has clear empty, loading and error states.
- All calculation rules in Section 7 have automated tests.
- Household isolation tests pass for every data-access route.
- Critical user journeys pass in browser tests or are documented as manually verified on real devices.
- Production security checks pass; no known critical/high security issue remains unresolved.
- Database migrations are clean and repeatable.
- A backup has been restored successfully into a separate test environment.
- CSV/JSON exports work and preserve historical data.
- Setup, deployment, backup, restore, update and user-provisioning documentation is complete.
- The final test report lists commands, pass/fail counts, known limitations and any manual checks.

## 12. Delivery documentation

Create and maintain:

- `README.md` — project overview and quick local setup.
- `docs/PRODUCT_SPEC.md` — this specification.
- `docs/ARCHITECTURE.md` — final component and model relationships.
- `docs/SECURITY.md` — threat model, security controls and limitations.
- `docs/OPERATIONS.md` — VPS deployment, updates, backup, restore and recovery procedures.
- `docs/TEST_REPORT.md` — final tests, results and remaining limitations.
- `.env.example` — names/placeholders only.

Keep documentation concise and update it when implementation changes. Never duplicate long sections of this specification into multiple files.

---

## 13. Official references

Use version-matched official documentation. Verify current versions at implementation time.

- Django releases and support: https://www.djangoproject.com/download/
- Django deployment checklist: https://docs.djangoproject.com/en/stable/howto/deployment/checklist/
- Django security: https://docs.djangoproject.com/en/stable/topics/security/
- Django authentication: https://docs.djangoproject.com/en/stable/topics/auth/
- Django database documentation: https://docs.djangoproject.com/en/stable/ref/databases/
- MDN PWA overview and offline operation: https://developer.mozilla.org/en-US/docs/Web/Progressive_web_apps/Guides/Offline_and_background_operation
- MDN PWA best practices: https://developer.mozilla.org/en-US/docs/Web/Progressive_web_apps/Guides/Best_practices
