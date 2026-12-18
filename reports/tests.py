import json
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from cards.forms import CardStatementForm
from cards.models import CardStatement, CreditCard
from cards.services import record_card_payment, save_card_statement
from core.models import AuditEvent, Household, HouseholdMembership
from core.services import add_household_member, bootstrap_household
from expenses.models import ExpenseEntry, MonthlyBudget
from expenses.services import save_monthly_budget
from finance_accounts.models import Category, FinancialAccount
from finance_accounts.services import ensure_default_categories
from income.models import IncomeEntry
from investments.models import (
    InvestmentAccount,
    InvestmentActivity,
    InvestmentValuation,
)
from loans.models import Loan, LoanBalanceSnapshot, LoanInstallment, LoanPayment

from .models import ReminderDismissal
from .services import (
    _card_outstanding_as_of,
    _loan_outstanding_as_of,
    get_complete_dashboard_summary,
    get_historical_analytics,
    get_household_reminders,
)


class ReportsAndDashboardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user(
            username="rep_owner",
            password="Strong-Password-123",
        )
        cls.household, cls.owner_membership = bootstrap_household(
            name="Reports Household",
            owner_user=cls.owner,
        )
        cls.owner_membership.must_change_password = False
        cls.owner_membership.save(update_fields=["must_change_password"])

        cls.member = User.objects.create_user(
            username="rep_member",
            password="Strong-Password-456",
        )
        cls.member_membership = add_household_member(
            actor=cls.owner,
            household=cls.household,
            member_user=cls.member,
        )
        cls.member_membership.must_change_password = False
        cls.member_membership.save(update_fields=["must_change_password"])

        cls.other_owner = User.objects.create_user(
            username="rep_other",
            password="Strong-Password-789",
        )
        cls.other_household = Household.objects.create(name="Other Reports Household")
        HouseholdMembership.objects.create(
            household=cls.other_household,
            user=cls.other_owner,
            role=HouseholdMembership.Role.OWNER,
            is_active=True,
            must_change_password=False,
        )

        ensure_default_categories(cls.household, actor=cls.owner)
        ensure_default_categories(cls.other_household, actor=cls.other_owner)

        cls.bank = FinancialAccount.objects.create(
            household=cls.household,
            name="Master Bank",
            account_type=FinancialAccount.AccountType.BANK,
            opening_balance=Decimal("100000.00"),
            opening_balance_date=date(2025, 1, 1),
            created_by=cls.owner,
        )
        cls.salary = Category.objects.get(
            household=cls.household,
            category_type=Category.CategoryType.INCOME,
            name="Salary",
        )
        cls.groceries = Category.objects.get(
            household=cls.household,
            category_type=Category.CategoryType.EXPENSE,
            name="Groceries",
        )

        # Income in FY24-25 (2025-03-31) vs FY25-26 (2025-04-01) and 2026-06.
        IncomeEntry.objects.create(
            household=cls.household,
            transaction_date=date(2025, 3, 31),
            amount=Decimal("40000.00"),
            category=cls.salary,
            account=cls.bank,
            created_by=cls.owner,
        )
        IncomeEntry.objects.create(
            household=cls.household,
            transaction_date=date(2025, 4, 1),
            amount=Decimal("50000.00"),
            category=cls.salary,
            account=cls.bank,
            created_by=cls.owner,
        )
        IncomeEntry.objects.create(
            household=cls.household,
            transaction_date=date(2026, 6, 5),
            amount=Decimal("60000.00"),
            category=cls.salary,
            account=cls.bank,
            created_by=cls.owner,
        )

        # Cash expense & Credit card purchase in 2026-06; card payment in 2026-07.
        ExpenseEntry.objects.create(
            household=cls.household,
            transaction_date=date(2026, 6, 10),
            amount=Decimal("8000.00"),
            category=cls.groceries,
            account=cls.bank,
            payment_method=ExpenseEntry.PaymentMethod.BANK_TRANSFER,
            merchant='=HYPERLINK("http://bad","Market")',
            created_by=cls.owner,
        )
        cls.card = CreditCard.objects.create(
            household=cls.household,
            nickname="Main Visa",
            issuer="HDFC",
            last_four="8888",
            statement_day=20,
            due_day=5,
            created_by=cls.owner,
        )
        cls.stmt = CardStatement.objects.create(
            household=cls.household,
            card=cls.card,
            billing_period_start=date(2026, 5, 21),
            billing_period_end=date(2026, 6, 20),
            generation_date=date(2026, 6, 20),
            due_date=date(2026, 7, 5),
            total_amount_due=Decimal("2000.00"),
            created_by=cls.owner,
        )
        ExpenseEntry.objects.create(
            household=cls.household,
            transaction_date=date(2026, 6, 12),
            amount=Decimal("2000.00"),
            category=cls.groceries,
            account=None,
            payment_method=ExpenseEntry.PaymentMethod.CREDIT_CARD,
            credit_card=cls.card,
            card_statement=cls.stmt,
            created_by=cls.member,
        )
        record_card_payment(
            household=cls.household,
            actor=cls.owner,
            card=cls.card,
            statement=cls.stmt,
            payment_date=date(2026, 7, 2),
            amount=Decimal("2000.00"),
            source_account=cls.bank,
        )

        # Loan & EMI in 2026-06.
        cls.loan = Loan.objects.create(
            household=cls.household,
            name="House Loan",
            loan_type=Loan.LoanType.HOME,
            original_principal=Decimal("100000.00"),
            current_outstanding_principal=Decimal("90000.00"),
            start_date=date(2026, 1, 1),
            emi_amount=Decimal("10000.00"),
            due_day=15,
            created_by=cls.owner,
        )
        cls.inst = LoanInstallment.objects.create(
            household=cls.household,
            loan=cls.loan,
            installment_number=1,
            due_date=date(2026, 6, 15),
            expected_amount=Decimal("10000.00"),
        )
        LoanPayment.objects.create(
            household=cls.household,
            loan=cls.loan,
            installment=cls.inst,
            payment_date=date(2026, 6, 15),
            amount=Decimal("10000.00"),
            principal_paid=Decimal("7000.00"),
            interest_paid=Decimal("3000.00"),
            source_account=cls.bank,
            created_by=cls.owner,
        )

        # Investment contribution & manual valuation in 2026-06.
        cls.inv = InvestmentAccount.objects.create(
            household=cls.household,
            name="Index MF",
            asset_type=InvestmentAccount.AssetType.SIP,
            is_sip=True,
            sip_amount=Decimal("5000.00"),
            sip_day=20,
            created_by=cls.owner,
        )
        InvestmentActivity.objects.create(
            household=cls.household,
            investment=cls.inv,
            activity_type=InvestmentActivity.ActivityType.CONTRIBUTION,
            activity_date=date(2026, 6, 20),
            amount=Decimal("5000.00"),
            source_account=cls.bank,
            created_by=cls.owner,
        )
        InvestmentValuation.objects.create(
            household=cls.household,
            investment=cls.inv,
            valuation_date=date(2026, 6, 30),
            market_value=Decimal("5500.00"),
            source_note="AMC June 2026",
            created_by=cls.owner,
        )
        save_monthly_budget(
            household=cls.household,
            actor=cls.owner,
            year=2026,
            month=6,
            total_limit=Decimal("15000.00"),
            alert_threshold_percent=80,
            carry_forward_enabled=False,
            notes="",
            category_limits={},
        )

    def test_complete_dashboard_periods_surplus_and_net_worth(self):
        self.client.force_login(self.owner)
        resp = self.client.get(f"{reverse('dashboard')}?period=month&month=2026-06")
        self.assertEqual(resp.status_code, 200)
        summary = resp.context["summary"]
        self.assertEqual(summary["total_income"], Decimal("60000.00"))
        self.assertEqual(summary["total_expenses"], Decimal("10000.00"))
        self.assertEqual(summary["emi_paid_total"], Decimal("10000.00"))
        self.assertEqual(summary["investment_contributions_period"], Decimal("5000.00"))
        # Surplus = 60000 - 10000 - 10000 - 5000 = 35000.00
        self.assertEqual(summary["estimated_surplus"], Decimal("35000.00"))
        self.assertEqual(summary["budget_remaining"], Decimal("5000.00"))
        # Cash: 100k + 150k - 8k - 2k(card pay) - 10k - 5k = 225,000.00.
        self.assertEqual(summary["active_tracked_cash"], Decimal("225000.00"))
        # Net worth: 225000 + 5500 - 90000 - 0 = 140500.00
        self.assertEqual(summary["net_worth"], Decimal("140500.00"))

        # July 2026 has card payment 2,000 -> expenses must still be 0!
        july = self.client.get(f"{reverse('dashboard')}?period=month&month=2026-07")
        self.assertEqual(july.context["total_expenses"], Decimal("0.00"))

        # Quarter & India FY views work cleanly.
        q_resp = self.client.get(
            f"{reverse('dashboard')}?period=quarter&year=2026&quarter=2"
        )
        self.assertEqual(q_resp.context["total_income"], Decimal("60000.00"))
        fy24 = self.client.get(f"{reverse('dashboard')}?period=fy&fy=2024")
        self.assertEqual(fy24.context["total_income"], Decimal("40000.00"))
        fy25 = self.client.get(f"{reverse('dashboard')}?period=fy&fy=2025")
        self.assertEqual(fy25.context["total_income"], Decimal("50000.00"))

    def test_reminders_dismiss_restore_and_management_command(self):
        upcoming_inst = LoanInstallment.objects.create(
            household=self.household,
            loan=self.loan,
            installment_number=2,
            due_date=date(2026, 12, 22),
            expected_amount=Decimal("10000.00"),
        )
        reminders = get_household_reminders(self.household, as_of=date(2026, 12, 18))
        keys = [r.reminder_key for r in reminders]
        expected_key = f"emi:{upcoming_inst.pk}"
        self.assertIn(expected_key, keys)
        # Deduplicated keys.
        self.assertEqual(len(keys), len(set(keys)))

        self.client.force_login(self.member)
        self.client.post(
            reverse("reminder_dismiss"),
            {"reminder_key": expected_key, "due_date": "2026-12-22"},
        )
        self.assertTrue(
            ReminderDismissal.objects.filter(
                household=self.household, reminder_key=expected_key
            ).exists()
        )
        after_dismiss = get_household_reminders(
            self.household, as_of=date(2026, 12, 18)
        )
        self.assertNotIn(expected_key, [r.reminder_key for r in after_dismiss])

        self.client.post(reverse("reminder_restore"), {"reminder_key": expected_key})
        self.assertFalse(
            ReminderDismissal.objects.filter(
                household=self.household, reminder_key=expected_key
            ).exists()
        )

        call_command("check_reminders")
        self.assertTrue(
            AuditEvent.objects.filter(
                household=self.household, action="reminders.check"
            ).exists()
        )

    def test_historical_analytics_exports_and_csv_import(self):
        analytics_5 = get_historical_analytics(
            self.household, horizon_years=5, today=date(2026, 12, 18)
        )
        self.assertEqual(len(analytics_5["annual_rows"]), 5)
        analytics_10 = get_historical_analytics(
            self.household, horizon_years=10, today=date(2026, 12, 18)
        )
        self.assertEqual(len(analytics_10["annual_rows"]), 10)
        # FY 2024-25 has 2025-03-31 (40k); FY 2025-26 has 2025-04-01 (50k).
        by_fy = {r["label"]: r for r in analytics_5["fy_rows"]}
        self.assertEqual(by_fy["FY 2024-25"]["income"], Decimal("40000.00"))
        self.assertEqual(by_fy["FY 2025-26"]["income"], Decimal("50000.00"))

        # Historical net worth in 2025 must not copy 2026 valuations backwards.
        by_year = {r["year"]: r for r in analytics_5["annual_rows"]}
        # 2025 cash: 100k + 40k + 50k = 190k; no 2026 loan/investment yet.
        self.assertEqual(by_year[2025]["net_worth"], Decimal("190000.00"))

        self.client.force_login(self.owner)
        csv_resp = self.client.get(f"{reverse('export_csv')}?dataset=expenses")
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn("no-store", csv_resp["Cache-Control"])
        # Formula-injection neutralized with leading single quote.
        self.assertIn("'=HYPERLINK", csv_resp.content.decode("utf-8"))

        json_resp = self.client.get(reverse("export_json"))
        self.assertEqual(json_resp.status_code, 200)
        data = json.loads(json_resp.content.decode("utf-8"))
        self.assertEqual(data["household"]["name"], "Reports Household")
        self.assertEqual(data["accounts"][0]["opening_balance"], "100000.00")

        # Household CSV import validation + duplicate detection.
        bad_csv = (
            "date,amount,category,account,payment_method\n"
            "2026-08-01,-5,Groceries,Master Bank,CASH\n"
        )
        bad_imp = self.client.post(
            reverse("csv_import"),
            {"dataset": "expenses", "csv_text": bad_csv, "action": "commit"},
        )
        self.assertEqual(bad_imp.status_code, 200)
        self.assertContains(bad_imp, "greater than zero")

        good_csv = (
            "date,amount,category,payment_method,account,merchant,description\n"
            "2026-08-05,333.25,Groceries,BANK_TRANSFER,Master Bank,Shop,Monthly rice\n"
        )
        ok_imp = self.client.post(
            reverse("csv_import"),
            {"dataset": "expenses", "csv_text": good_csv, "action": "commit"},
        )
        self.assertRedirects(ok_imp, reverse("expense_list"))
        self.assertTrue(
            ExpenseEntry.objects.filter(
                household=self.household, amount=Decimal("333.25")
            ).exists()
        )
        dup_imp = self.client.post(
            reverse("csv_import"),
            {"dataset": "expenses", "csv_text": good_csv, "action": "commit"},
        )
        self.assertEqual(dup_imp.status_code, 200)
        self.assertContains(dup_imp, "Potential duplicate")

    def test_reports_exports_and_imports_cross_household_isolation(self):
        self.client.force_login(self.other_owner)
        json_resp = self.client.get(reverse("export_json"))
        data = json.loads(json_resp.content.decode("utf-8"))
        self.assertEqual(data["household"]["name"], "Other Reports Household")
        self.assertEqual(data["income"], [])
        self.assertEqual(data["expenses"], [])
        self.assertEqual(data["loans"], [])
        self.assertEqual(data["credit_cards"], [])
        self.assertEqual(data["investments"], [])

        analytics_resp = self.client.get(reverse("analytics"))
        self.assertNotContains(analytics_resp, "60000.00")

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        self.assertEqual(csrf_client.post(reverse("csv_import"), {}).status_code, 403)


class StageCHistoricalAndBudgetAccuracyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user(
            username="stagec_owner",
            password="Strong-Password-123",
        )
        cls.household, cls.membership = bootstrap_household(
            name="StageC Household",
            owner_user=cls.owner,
        )
        cls.membership.must_change_password = False
        cls.membership.save(update_fields=["must_change_password"])
        ensure_default_categories(cls.household, actor=cls.owner)
        cls.groceries = Category.objects.get(
            household=cls.household,
            category_type=Category.CategoryType.EXPENSE,
            name="Groceries",
        )
        cls.bank = FinancialAccount.objects.create(
            household=cls.household,
            name="StageC Bank",
            account_type=FinancialAccount.AccountType.BANK,
            opening_balance=Decimal("200000.00"),
            opening_balance_date=date(2025, 1, 1),
            created_by=cls.owner,
        )

    def test_historical_loan_outstanding_applies_post_snapshot_payments_only(self):
        loan = Loan.objects.create(
            household=self.household,
            name="Car Loan",
            loan_type=Loan.LoanType.CAR,
            original_principal=Decimal("100000.00"),
            current_outstanding_principal=Decimal("66500.00"),
            start_date=date(2025, 1, 1),
            emi_amount=Decimal("5000.00"),
            due_day=10,
            created_by=self.owner,
        )
        LoanBalanceSnapshot.objects.create(
            household=self.household,
            loan=loan,
            snapshot_date=date(2025, 6, 15),
            outstanding_principal=Decimal("80000.00"),
            source_note="Lender statement June 15",
            created_by=self.owner,
        )
        # Same-day or earlier payment is already baked into snapshot.
        LoanPayment.objects.create(
            household=self.household,
            loan=loan,
            payment_date=date(2025, 6, 15),
            amount=Decimal("5000.00"),
            principal_paid=Decimal("3000.00"),
            interest_paid=Decimal("2000.00"),
            source_account=self.bank,
            created_by=self.owner,
        )
        # Post-snapshot split EMI payment reduces principal by 3500.
        LoanPayment.objects.create(
            household=self.household,
            loan=loan,
            payment_date=date(2025, 6, 25),
            amount=Decimal("5000.00"),
            principal_paid=Decimal("3500.00"),
            interest_paid=Decimal("1500.00"),
            source_account=self.bank,
            created_by=self.owner,
        )
        # Voided post-snapshot payment is ignored.
        LoanPayment.objects.create(
            household=self.household,
            loan=loan,
            payment_date=date(2025, 6, 28),
            amount=Decimal("9999.00"),
            principal_paid=Decimal("9999.00"),
            interest_paid=Decimal("0.00"),
            is_void=True,
            void_reason="Reversed",
            source_account=self.bank,
            created_by=self.owner,
        )
        # Post-snapshot pure principal prepayment (10000).
        LoanPayment.objects.create(
            household=self.household,
            loan=loan,
            payment_date=date(2025, 7, 5),
            amount=Decimal("10000.00"),
            is_prepayment=True,
            source_account=self.bank,
            created_by=self.owner,
        )
        # Unsplit normal EMI without principal/interest breakdown stays unsplit.
        LoanPayment.objects.create(
            household=self.household,
            loan=loan,
            payment_date=date(2025, 7, 10),
            amount=Decimal("5000.00"),
            is_prepayment=False,
            source_account=self.bank,
            created_by=self.owner,
        )

        self.assertEqual(
            _loan_outstanding_as_of(self.household, date(2025, 6, 20)),
            Decimal("80000.00"),
        )
        self.assertEqual(
            _loan_outstanding_as_of(self.household, date(2025, 6, 30)),
            Decimal("76500.00"),
        )
        self.assertEqual(
            _loan_outstanding_as_of(self.household, date(2025, 7, 15)),
            Decimal("66500.00"),
        )

    def test_historical_card_outstanding_invariant_across_later_statement_gen(self):
        card = CreditCard.objects.create(
            household=self.household,
            nickname="StageC Sapphire",
            issuer="ICICI",
            last_four="4321",
            statement_day=5,
            due_day=25,
            created_by=self.owner,
        )
        ExpenseEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 6, 15),
            amount=Decimal("5000.00"),
            category=self.groceries,
            account=None,
            payment_method=ExpenseEntry.PaymentMethod.CREDIT_CARD,
            credit_card=card,
            created_by=self.owner,
        )

        # Before July statement exists, June 30 card liability is Rs 5000.
        self.assertEqual(
            _card_outstanding_as_of(self.household, date(2026, 6, 30)),
            Decimal("5000.00"),
        )

        # Generate itemised statement on July 5 covering June 6..July 5.
        stmt_form = CardStatementForm(
            data={
                "billing_period_start": "2026-06-06",
                "billing_period_end": "2026-07-05",
                "generation_date": "2026-07-05",
                "due_date": "2026-07-25",
                "total_amount_due": "5000.00",
                "minimum_amount_due": "250.00",
                "is_itemised": True,
            },
            household=self.household,
            card=card,
        )
        self.assertTrue(stmt_form.is_valid(), stmt_form.errors)
        save_card_statement(
            household=self.household,
            actor=self.owner,
            card=card,
            form=stmt_form,
        )

        # Past liability on June 30 MUST remain 5000.00 (not erased to 0.00).
        self.assertEqual(
            _card_outstanding_as_of(self.household, date(2026, 6, 30)),
            Decimal("5000.00"),
        )
        # Liability after statement generation on July 10 remains 5000 (not 10000).
        self.assertEqual(
            _card_outstanding_as_of(self.household, date(2026, 7, 10)),
            Decimal("5000.00"),
        )

    def test_quarterly_and_yearly_budgets_handle_carry_forward_and_partial_months(self):
        # March 2026 (pre-Q2): limit 10000, spent 7000 -> unused 3000.
        MonthlyBudget.objects.create(
            household=self.household,
            year=2026,
            month=3,
            total_limit=Decimal("10000.00"),
            carry_forward_enabled=False,
            created_by=self.owner,
        )
        ExpenseEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 3, 12),
            amount=Decimal("7000.00"),
            category=self.groceries,
            account=self.bank,
            payment_method=ExpenseEntry.PaymentMethod.BANK_TRANSFER,
            created_by=self.owner,
        )
        # April 2026 (in Q2): limit 10000 + March CF 3000, spent 11000.
        MonthlyBudget.objects.create(
            household=self.household,
            year=2026,
            month=4,
            total_limit=Decimal("10000.00"),
            carry_forward_enabled=True,
            created_by=self.owner,
        )
        ExpenseEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 4, 15),
            amount=Decimal("11000.00"),
            category=self.groceries,
            account=self.bank,
            payment_method=ExpenseEntry.PaymentMethod.BANK_TRANSFER,
            created_by=self.owner,
        )
        # May 2026 (in Q2): UNBUDGETED month, spent 4500.
        ExpenseEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 5, 18),
            amount=Decimal("4500.00"),
            category=self.groceries,
            account=self.bank,
            payment_method=ExpenseEntry.PaymentMethod.CASH,
            created_by=self.owner,
        )
        # June 2026 (in Q2): limit 10000, CF False, spent 6000.
        MonthlyBudget.objects.create(
            household=self.household,
            year=2026,
            month=6,
            total_limit=Decimal("10000.00"),
            carry_forward_enabled=False,
            created_by=self.owner,
        )
        ExpenseEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 6, 20),
            amount=Decimal("6000.00"),
            category=self.groceries,
            account=self.bank,
            payment_method=ExpenseEntry.PaymentMethod.BANK_TRANSFER,
            created_by=self.owner,
        )

        q2 = get_complete_dashboard_summary(
            self.household,
            {"period": "quarter", "year": "2026", "quarter": "2"},
        )
        self.assertEqual(q2["total_expenses"], Decimal("21500.00"))
        self.assertTrue(q2["has_budget"])
        self.assertEqual(q2["budget_carry_forward"], Decimal("3000.00"))
        self.assertEqual(q2["budget_planned"], Decimal("23000.00"))
        self.assertEqual(q2["budget_actual_applicable"], Decimal("17000.00"))
        self.assertEqual(q2["budget_unbudgeted_expenses"], Decimal("4500.00"))
        self.assertEqual(q2["budget_remaining"], Decimal("6000.00"))
        self.assertEqual(q2["budget_budgeted_months"], 2)
        self.assertEqual(q2["budget_total_months"], 3)
        self.assertTrue(q2["budget_is_partial"])
        self.assertEqual(q2["budget_status"], "OK")

        # Q1 2027 consecutive in-period carry-forward does NOT double-count limits.
        for month_num, cf_enabled, spent in (
            (1, False, Decimal("6000.00")),
            (2, True, Decimal("12000.00")),
            (3, True, Decimal("5000.00")),
        ):
            MonthlyBudget.objects.create(
                household=self.household,
                year=2027,
                month=month_num,
                total_limit=Decimal("10000.00"),
                carry_forward_enabled=cf_enabled,
                created_by=self.owner,
            )
            ExpenseEntry.objects.create(
                household=self.household,
                transaction_date=date(2027, month_num, 10),
                amount=spent,
                category=self.groceries,
                account=self.bank,
                payment_method=ExpenseEntry.PaymentMethod.BANK_TRANSFER,
                created_by=self.owner,
            )

        q1_27 = get_complete_dashboard_summary(
            self.household,
            {"period": "quarter", "year": "2027", "quarter": "1"},
        )
        self.assertEqual(q1_27["budget_carry_forward"], Decimal("0.00"))
        self.assertEqual(q1_27["budget_planned"], Decimal("30000.00"))
        self.assertEqual(q1_27["budget_actual_applicable"], Decimal("23000.00"))
        self.assertEqual(q1_27["budget_remaining"], Decimal("7000.00"))
        self.assertFalse(q1_27["budget_is_partial"])

        # Calendar year 2028 with no budgets reports UNCONFIGURED.
        y_28 = get_complete_dashboard_summary(
            self.household,
            {"period": "year", "year": "2028"},
        )
        self.assertFalse(y_28["has_budget"])
        self.assertEqual(y_28["budget_status"], "UNCONFIGURED")
        self.assertEqual(y_28["budget_total_months"], 12)
