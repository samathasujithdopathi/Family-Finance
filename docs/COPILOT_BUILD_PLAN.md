# Copilot Build Plan — low-token phase prompts

Use these prompts in Copilot Agent mode, one at a time. The detailed requirements live in `PRODUCT_SPEC.md`; do not paste that file into each prompt. Keep the same repository and conversation where practical. Review each diff and commit after a phase passes.

## Global rule for every phase

Copilot must inspect relevant existing code, implement only the named phase, run focused tests, fix its own failures, and report: (1) changed files, (2) commands actually run, (3) test results, (4) anything deferred. No full-file dumps, no unrelated refactors, no claims of tests passing without running them. If a requirement is ambiguous but non-blocking, use the defaults in `PRODUCT_SPEC.md` and record the assumption.

## Phase 0 — inspect and plan only

```text
Read `.github/copilot-instructions.md`, then only the relevant overview and architecture sections of `docs/PRODUCT_SPEC.md`, and this build plan. Inspect the repository. Do not write application code. Identify current files, missing setup, major implementation risks and any genuine contradictions. Propose a concise phase plan, dependency list and exact local test commands. Confirm the intended one-Django-project/PostgreSQL architecture. Stop after the report.
```

## Phase 1 — scaffold and local development

```text
Implement Phase 1 only: create the minimal Django project, environment-based settings, PostgreSQL configuration, initial app structure, `.env.example`, requirements/lock file, Ruff configuration, base templates/static styling, health check, README quick-start and initial migrations. Verify current supported Django/Python compatibility before pinning versions. Do not implement finance modules yet. Run setup checks and focused tests. Follow the product spec; keep dependencies minimal.
```

Acceptance: fresh local setup works from documented commands; secrets are not committed; `manage.py check` passes; migrations apply to an empty PostgreSQL database.

## Phase 2 — household, authentication and access isolation

```text
Implement Phase 2 only: custom user configuration if needed, Household, HouseholdMembership, audit foundation, login/logout/password change, forced password change for newly provisioned users, secure user-provisioning management command, no public registration, and central household-access helpers. Add a test fixture with two separate households. Test anonymous denial, two members sharing one household, users without membership, and cross-household ID/URL tampering. Do not build financial modules yet. Run only auth/permission tests and relevant Django checks.
```

Acceptance: only provisioned users can sign in; both household members share the same household; a user from another household cannot read or modify any household object through direct URLs or submitted IDs.

## Phase 3 — accounts, categories, income, expenses and dashboard foundation

```text
Implement Phase 3 only: tracked cash/bank accounts and opening balances, income categories/entries, expense categories/entries, payment method/account links, void-with-audit flow, and a basic month dashboard. Use Decimal everywhere. Implement and document tracked available cash and expense totals as specified. Add household/date filters and tests for account balance movement, cash versus card expense handling, month boundaries and cross-household isolation. Do not implement loans, statements or investments yet.
```

Acceptance: income and expenses can be created, edited safely and voided with audit history; monthly totals are correct; card-paid expenses do not reduce cash/bank balances until settlement.

## Phase 4 — monthly budgets

```text
Implement Phase 4 only: monthly total budgets, category limits, copy-prior-month workflow, actual-versus-budget views and budget remaining calculations. Actual spending must derive from expense transaction dates, including card purchases, and must not include a card payment a second time. Add focused tests for over-budget amounts, empty budgets, month/year boundaries and household isolation.
```

Acceptance: each household has at most one budget per month; previous months remain unchanged when a new month is copied or edited.

## Phase 5 — loans and EMI schedules

```text
Implement Phase 5 only: loan records, installment schedules, due dates, paid/partial/overdue states, payment records and upcoming EMI view. Permit manually supplied principal/interest components and lender balance snapshots; never invent them. Support schedule changes without overwriting past installments. Add focused tests for due-day month ends, leap years, partial payments, schedule edits, cash impact and household isolation.
```

Acceptance: due and paid amounts are correct; past schedule/payment records remain preserved; EMI cash outflow is separate from ordinary expense totals.

## Phase 6 — credit cards and statement lifecycle

```text
Implement Phase 6 only: credit card metadata using last four digits only, statement periods, generated dates, actual due dates, total/minimum due, card purchases linked to expenses, partial/full payments and outstanding calculations. Include an unitemised-statement state. Prevent double-counting: purchases are expenses once; statement payments are liability settlements, not expenses. Test statement-day 28/29/30/31 rules, month ends, partial payments, duplicate prevention, cash-account impact and household isolation.
```

Acceptance: each statement has an explicit period, generation date and due date; amount paid and balance due are correct; total statement amount is not added as a second expense when line items exist.

## Phase 7 — investments

```text
Implement Phase 7 only: investment accounts/assets, contribution, withdrawal, dividend/interest and fee activities, source cash-account links, valuation snapshots and simple gain/loss based on latest entered valuation minus net contributions. Clearly label valuations as manually entered and gain/loss as not an annualised or time-weighted return. Test cash movements, date filters, historical valuations and household isolation. Do not add market-data APIs or investment advice.
```

Acceptance: contribution and withdrawal history is retained; no live valuation or unsupported return claim appears.

## Phase 8 — reports, reminders, imports and exports

```text
Implement Phase 8 only: monthly/yearly/financial-year/multi-year reports, upcoming EMI/card due reminders, CSV import preview/validation/duplicate review, CSV exports and household-scoped JSON export. Reuse tested service calculations; do not duplicate formulas in templates. Test April-March financial-year boundaries, partial periods, invalid CSV rows, duplicate imports, precision-preserving exports and cross-household access. Avoid external email/SMS dependencies.
```

Acceptance: historical comparisons use dated source records; imports never silently discard invalid rows; all exports require authentication and household membership.

## Phase 9 — responsive PWA and usability

```text
Implement Phase 9 only: responsive navigation/layout for Android, iPhone and Windows, PWA manifest/icons/install metadata, accessible forms and a service worker that caches only static versioned app-shell assets plus a generic offline page. Explicitly bypass all authenticated pages, form submissions, reports, JSON responses, exports and uploads. Do not put financial data in localStorage, IndexedDB or Cache API. Add manifest/service-worker tests and a small browser smoke suite if Playwright is configured.
```

Acceptance: the app is installable where browsers support it; no authenticated/private response is cached; offline state clearly says financial records require a connection.

## Phase 10 — security hardening and VPS operations

```text
Implement Phase 10 only: production settings, production WSGI/ASGI server, reverse proxy/HTTPS configuration, Docker Compose if used, private PostgreSQL network, non-root app process, firewall/SSH instructions, upload restrictions, security headers, login throttling and MFA/TOTP if included in the security plan. Add encrypted off-VPS backup and restore scripts/instructions, health checks, update procedure and `docs/SECURITY.md` / `docs/OPERATIONS.md`. Never deploy to a real VPS or touch production data. Run `check --deploy` against production settings and tests for sensitive configuration. Do not claim the VPS is zero-knowledge.
```

Acceptance: production checklist is documented and passes in the test configuration; database is not publicly exposed; backup and restore are repeatable; secret values are not in source control.

## Phase 11 — comprehensive final test and release audit

Run only after all implementation phases are complete. This is the one full regression run; do not reprint product requirements.

```text
Perform the final verification for Family Finance Vault. First inspect the test suite and project configuration; do not rewrite working modules. Run all automated tests, Django system checks, migration checks, Ruff lint/format checks, dependency audit and configured Playwright smoke tests. Run `check --deploy` using production settings. Inspect access-control coverage for every list/detail/create/update/void/search/report/import/export route. Inspect all financial formulas for Decimal precision and double-counting. Verify the PWA service worker never caches private data. Run the documented backup and restore procedure in a separate test environment if available. Fix only defects found, add regression tests for each fix, then rerun the relevant focused tests and the full suite once more. Create `docs/TEST_REPORT.md` with exact commands, pass/fail counts, security findings, manual device checks still required and known limitations. Do not claim any test or restore succeeded unless you ran it and observed success. Do not deploy or use real household financial data.
```

## Final manual acceptance (before real data)

- [ ] Two separate accounts work on the same household.
- [ ] Android Chrome, iPhone Safari and Windows Chrome/Edge can log in and use core pages.
- [ ] All financial records are private behind login.
- [ ] Direct-object-ID and export isolation tests pass.
- [ ] The credit-card purchase/payment example does not double-count expenses.
- [ ] EMI, budget and investment figures match hand-calculated test examples.
- [ ] Historical month/year reports preserve earlier data.
- [ ] CSV export is readable and JSON export is complete.
- [ ] No financial data is cached offline.
- [ ] Production HTTPS/security checklist passes.
- [ ] Encrypted off-server backup is restored successfully in a separate test environment.
- [ ] Test report and operations guide are complete.

## Token-saving tips

- Keep the same Copilot chat for one phase at a time, but start a fresh chat if context becomes long; tell it to read the two repository instruction/spec files and name the exact phase.
- Do not ask “explain everything again.” Ask for a diff summary and command output summary.
- Do not ask it to run the full suite after every small file edit; run focused tests during phases and one complete suite at Phase 11.
- Commit after each accepted phase so a bad change can be reverted without asking Copilot to reconstruct code.
- Avoid having Copilot regenerate lock files, requirements or large documentation files unless dependencies or requirements changed.
