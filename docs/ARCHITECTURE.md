# Architecture — Family Finance Vault

Single-application Django (`6.1.4`) + PostgreSQL (`17`) full-stack system using Django templates, semantic HTML/CSS, and minimal vanilla JS. Currency is `INR` (`Decimal(14, 2)`, `ROUND_HALF_UP`), local timezone `Asia/Kolkata`.

## Application Modules

- `core` — `Household`, `HouseholdMembership` (max 2 active members, 1 active `OWNER`), `AuditEvent`, `LoginAttempt`, `UserTOTPDevice`, `TOTPRecoveryCode`, central access helpers (`core/access.py`), date boundary utilities (`core/dates.py`), TOTP/authenticated encryption helpers (`core/crypto.py`), private upload validation (`core/uploads.py`), security headers/no-store middleware (`core/middleware.py`).
- `accounts` — Authentication (`SecureLoginView`, `LogoutView`, `PasswordChangeView`), MFA setup/verify/disable, security audit view, and household dashboard (`/dashboard/`).
- `finance_accounts` — `FinancialAccount` (`BANK`, `CASH`, `WALLET`, `OTHER`), `Category` (`INCOME`, `EXPENSE`), `BalanceAdjustment` (immutable signed reconciliations), default category seeding, and tracked cash calculation services.
- `income` — `IncomeEntry` with filtering, pagination, editing, and soft-voiding (`is_void`, `void_reason`, `AuditEvent`).
- `expenses` — `ExpenseEntry` (cash/bank vs `CREDIT_CARD`, optional private receipt upload), `MonthlyBudget`, and `BudgetCategoryLimit` with explicit carry-forward and alerts.
- `loans` — `Loan`, `LoanInstallment`, `LoanPayment` (EMIs and partial prepayments), `LoanBalanceSnapshot` (manual lender reconciliation), EMI calendar, and reducing-balance early-repayment simulator.
- `cards` — `CreditCard` (last 4 digits only), `CardStatement` (itemised or marked not itemised), `CardPayment` (bill settlement without expense double-counting), and CSV purchase import preview/validation.
- `investments` — `InvestmentAccount` (`MUTUAL_FUND`, `SIP`, `STOCK`, `ETF`, `FIXED_DEPOSIT`, `PPF`, `EPF`, `NPS`, `GOLD`, `OTHER`), `InvestmentActivity`, and manual `InvestmentValuation` snapshots.
- `reports` — Period dashboard aggregation (month/quarter/calendar year/India April–March FY), derived reminders (`ReminderDismissal`), 5/10-year historical analytics & net worth history, CSV/JSON exports, and household CSV imports.

## Key Financial Formulas

- **Tracked available cash (per account):**
  `opening_balance + SUM(non-void IncomeEntry) + SUM(non-void InvestmentActivity inflows: WITHDRAWAL, DIVIDEND_INTEREST) - SUM(non-void non-CREDIT_CARD ExpenseEntry) - SUM(non-void LoanPayment) - SUM(non-void CardPayment) - SUM(non-void InvestmentActivity outflows: CONTRIBUTION, PURCHASE, FEE) + SUM(BalanceAdjustment)`
  *(Only entries on or after each account's `opening_balance_date` are included.)*
- **Monthly budget remaining:** `effective_limit - SUM(non-void ExpenseEntry in month across all payment methods including CREDIT_CARD)` *(excludes `CardPayment`)*.
- **Estimated monthly/period surplus:** `total_income - total_expenses - loan_emi_payments - investment_contributions`.
- **Credit card outstanding:** `SUM(statement remaining_due) + SUM(unbilled card ExpenseEntry) - SUM(unallocated non-void CardPayment)`.
- **Investment unrealised gain/loss:** `latest manual valuation - (contributions + purchases - withdrawals)` *(point-in-time difference; not annualised or time-weighted return)*.
- **Estimated net worth:** `active_tracked_cash + total_entered_investment_valuations - active_loan_outstanding - credit_card_outstanding`.
