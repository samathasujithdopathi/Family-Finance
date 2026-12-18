from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from core.models import AuditEvent, Household, HouseholdMembership
from core.services import add_household_member, bootstrap_household
from expenses.models import ExpenseEntry
from expenses.services import get_monthly_budget_report, save_monthly_budget
from finance_accounts.models import Category, FinancialAccount
from finance_accounts.services import (
    calculate_account_balance,
    ensure_default_categories,
    get_monthly_cashflow_summary,
)

from .models import CardPayment, CardStatement, CreditCard
from .services import calculate_card_balance, compute_cycle_dates


class CreditCardModuleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user(
            username="card_owner",
            password="Strong-Password-123",
        )
        cls.household, cls.owner_membership = bootstrap_household(
            name="Card Household",
            owner_user=cls.owner,
        )
        cls.owner_membership.must_change_password = False
        cls.owner_membership.save(update_fields=["must_change_password"])

        cls.member = User.objects.create_user(
            username="card_member",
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
            username="card_other",
            password="Strong-Password-789",
        )
        cls.other_household = Household.objects.create(name="Other Card Household")
        HouseholdMembership.objects.create(
            household=cls.other_household,
            user=cls.other_owner,
            role=HouseholdMembership.Role.OWNER,
            is_active=True,
            must_change_password=False,
        )

        ensure_default_categories(cls.household, actor=cls.owner)
        ensure_default_categories(cls.other_household, actor=cls.other_owner)

        cls.groceries = Category.objects.get(
            household=cls.household,
            category_type=Category.CategoryType.EXPENSE,
            name="Groceries",
        )
        cls.dining = Category.objects.get(
            household=cls.household,
            category_type=Category.CategoryType.EXPENSE,
            name="Entertainment",
        )
        cls.bank = FinancialAccount.objects.create(
            household=cls.household,
            name="Card Payment Bank",
            account_type=FinancialAccount.AccountType.BANK,
            opening_balance=Decimal("50000.00"),
            opening_balance_date=date(2024, 1, 1),
            created_by=cls.owner,
        )

    def test_cycle_dates_month_ends_and_leap_year(self):
        card = CreditCard(
            household=self.household,
            nickname="MonthEnd Card",
            issuer="ICICI",
            last_four="9876",
            statement_day=31,
            due_day=15,
            created_by=self.owner,
        )
        # Leap-year Feb 2024 statement -> period Feb 1..Feb 29, due Mar 15
        p_start, p_end, gen, due = compute_cycle_dates(card, 2024, 2)
        self.assertEqual(p_start, date(2024, 2, 1))
        self.assertEqual(p_end, date(2024, 2, 29))
        self.assertEqual(gen, date(2024, 2, 29))
        self.assertEqual(due, date(2024, 3, 15))

        # Non-leap Feb 2025 -> period Feb 1..Feb 28
        _, p_end_25, _, _ = compute_cycle_dates(card, 2025, 2)
        self.assertEqual(p_end_25, date(2025, 2, 28))

        # Same-month due rule (statement day 5, due day 25)
        card2 = CreditCard(
            household=self.household,
            nickname="EarlyCycle",
            issuer="Axis",
            last_four="1111",
            statement_day=5,
            due_day=25,
            created_by=self.owner,
        )
        s2, e2, g2, d2 = compute_cycle_dates(card2, 2025, 1)
        self.assertEqual(s2, date(2024, 12, 6))
        self.assertEqual(e2, date(2025, 1, 5))
        self.assertEqual(g2, date(2025, 1, 5))
        self.assertEqual(d2, date(2025, 1, 25))

    def test_no_double_counting_partial_payments_and_cash_impact(self):
        self.client.force_login(self.owner)
        # Reject non-4-digit card number.
        bad_card = self.client.post(
            reverse("card_add"),
            {
                "nickname": "Bad Card",
                "issuer": "HDFC",
                "last_four": "123456",
                "statement_day": "20",
                "due_day": "10",
                "status": CreditCard.Status.ACTIVE,
            },
        )
        self.assertEqual(bad_card.status_code, 200)
        self.assertFalse(CreditCard.objects.filter(nickname="Bad Card").exists())

        resp = self.client.post(
            reverse("card_add"),
            {
                "nickname": "HDFC Millennia",
                "issuer": "HDFC",
                "last_four": "4321",
                "statement_day": "20",
                "due_day": "5",
                "credit_limit": "150000.00",
                "status": CreditCard.Status.ACTIVE,
            },
        )
        card = CreditCard.objects.get(
            household=self.household, nickname="HDFC Millennia"
        )
        self.assertRedirects(resp, reverse("card_detail", args=[card.pk]))

        # Record 2 card purchases in March 2026 (unbilled): 3,000 + 2,000 = 5,000.
        self.client.post(
            reverse("expense_add"),
            {
                "transaction_date": "2026-03-05",
                "amount": "3000.00",
                "category": self.groceries.pk,
                "payment_method": ExpenseEntry.PaymentMethod.CREDIT_CARD,
                "credit_card": card.pk,
                "merchant": "Fresh Mart",
            },
        )
        self.client.post(
            reverse("expense_add"),
            {
                "transaction_date": "2026-03-10",
                "amount": "2000.00",
                "category": self.dining.pk,
                "payment_method": ExpenseEntry.PaymentMethod.CREDIT_CARD,
                "credit_card": card.pk,
                "merchant": "Cinema",
            },
        )
        # Bank cash untouched (50,000); card outstanding = 5,000 unbilled.
        self.assertEqual(
            calculate_account_balance(self.bank).tracked_balance,
            Decimal("50000.00"),
        )
        self.assertEqual(
            calculate_card_balance(card).outstanding_balance, Decimal("5000.00")
        )

        # Statement covering 2026-02-21..2026-03-20 for 5,000 auto-links both.
        self.client.post(
            reverse("card_statement_add", args=[card.pk]),
            {
                "billing_period_start": "2026-02-21",
                "billing_period_end": "2026-03-20",
                "generation_date": "2026-03-20",
                "due_date": "2026-04-05",
                "total_amount_due": "5000.00",
                "minimum_amount_due": "500.00",
                "is_itemised": "on",
            },
        )
        stmt = CardStatement.objects.get(card=card)
        bal = calculate_card_balance(card)
        self.assertEqual(bal.statement_due, Decimal("5000.00"))
        self.assertEqual(bal.unbilled_spend, Decimal("0.00"))
        self.assertEqual(bal.outstanding_balance, Decimal("5000.00"))

        # Add an unbilled purchase after statement end (2026-03-25: 1,200).
        self.client.post(
            reverse("expense_add"),
            {
                "transaction_date": "2026-03-25",
                "amount": "1200.00",
                "category": self.groceries.pk,
                "payment_method": ExpenseEntry.PaymentMethod.CREDIT_CARD,
                "credit_card": card.pk,
            },
        )

        # Make partial payment in April 2026 (3,500) from bank account.
        self.client.force_login(self.member)
        self.client.post(
            reverse("card_record_payment", args=[card.pk]),
            {
                "statement": stmt.pk,
                "payment_date": "2026-04-03",
                "amount": "3500.00",
                "source_account": self.bank.pk,
                "reference": "NEFT-99",
            },
        )
        stmt.refresh_from_db()
        self.assertEqual(stmt.amount_paid, Decimal("3500.00"))
        self.assertEqual(stmt.remaining_due, Decimal("1500.00"))
        # Due date 2026-04-05 is past current date (2026-12-18), so status is OVERDUE.
        self.assertEqual(stmt.status, CardStatement.Status.OVERDUE)

        # Card outstanding = 1,500 stmt due + 1,200 unbilled = 2,700.
        self.assertEqual(
            calculate_card_balance(card).outstanding_balance, Decimal("2700.00")
        )
        # Bank cash dropped by 3,500 -> 46,500.00.
        self.assertEqual(
            calculate_account_balance(self.bank).tracked_balance,
            Decimal("46500.00"),
        )

        # Verify NO double-counting: March expenses = 6,200; April expenses = 0!
        march_summary = get_monthly_cashflow_summary(self.household, 2026, 3)
        april_summary = get_monthly_cashflow_summary(self.household, 2026, 4)
        self.assertEqual(march_summary.total_expenses, Decimal("6200.00"))
        self.assertEqual(april_summary.total_expenses, Decimal("0.00"))

        save_monthly_budget(
            household=self.household,
            actor=self.owner,
            year=2026,
            month=4,
            total_limit=Decimal("10000.00"),
            alert_threshold_percent=80,
            carry_forward_enabled=False,
            notes="",
            category_limits={},
        )
        april_budget = get_monthly_budget_report(self.household, 2026, 4)
        self.assertEqual(april_budget.actual_total, Decimal("0.00"))

        # Voiding payment restores bank cash and statement due.
        pay = CardPayment.objects.get(statement=stmt)
        self.client.post(
            reverse("card_payment_void", args=[pay.pk]),
            {"reason": "Bounced transfer"},
        )
        stmt.refresh_from_db()
        self.assertEqual(stmt.remaining_due, Decimal("5000.00"))
        self.assertEqual(
            calculate_account_balance(self.bank).tracked_balance,
            Decimal("50000.00"),
        )

        # Future due date with partial payment shows PARTIAL.
        future_stmt = CardStatement.objects.create(
            household=self.household,
            card=card,
            billing_period_start=date(2027, 2, 21),
            billing_period_end=date(2027, 3, 20),
            generation_date=date(2027, 3, 20),
            due_date=date(2027, 4, 5),
            total_amount_due=Decimal("4000.00"),
            created_by=self.owner,
        )
        self.client.post(
            reverse("card_record_payment", args=[card.pk]),
            {
                "statement": future_stmt.pk,
                "payment_date": "2027-03-25",
                "amount": "1000.00",
                "source_account": self.bank.pk,
            },
        )
        future_stmt.refresh_from_db()
        self.assertEqual(future_stmt.status, CardStatement.Status.PARTIAL)

    def test_unitemised_statement_and_csv_import_validation_duplicates(self):
        card = CreditCard.objects.create(
            household=self.household,
            nickname="SBI SimplySave",
            issuer="SBI",
            last_four="5555",
            statement_day=15,
            due_day=5,
            created_by=self.owner,
        )
        # Unitemised statement must not fabricate ExpenseEntry records.
        self.client.force_login(self.owner)
        self.client.post(
            reverse("card_statement_add", args=[card.pk]),
            {
                "billing_period_start": "2026-04-16",
                "billing_period_end": "2026-05-15",
                "generation_date": "2026-05-15",
                "due_date": "2026-06-05",
                "total_amount_due": "8000.00",
            },
        )
        self.assertFalse(
            ExpenseEntry.objects.filter(
                household=self.household, credit_card=card
            ).exists()
        )
        report = self.client.get(f"{reverse('card_spending_report')}?month=2026-05")
        self.assertContains(report, "not itemised")

        # CSV with an invalid row must NOT save anything.
        bad_csv = (
            "date,amount,category,merchant,description\n"
            "2026-05-01,250.00,Groceries,Store A,Milk\n"
            "bad-date,-10,UnknownCat,Store B,Bad\n"
        )
        preview_bad = self.client.post(
            reverse("card_csv_import", args=[card.pk]),
            {"csv_text": bad_csv, "action": "commit"},
        )
        self.assertEqual(preview_bad.status_code, 200)
        self.assertContains(preview_bad, "Invalid date")
        self.assertFalse(
            ExpenseEntry.objects.filter(
                household=self.household, credit_card=card
            ).exists()
        )

        # Valid CSV imports cleanly; re-importing same CSV flags duplicate.
        good_csv = (
            "date,amount,category,merchant,description\n"
            "2026-05-02,425.50,Groceries,Supermart,Vegetables\n"
        )
        ok_import = self.client.post(
            reverse("card_csv_import", args=[card.pk]),
            {"csv_text": good_csv, "action": "commit"},
        )
        self.assertRedirects(ok_import, reverse("card_detail", args=[card.pk]))
        self.assertEqual(
            ExpenseEntry.objects.filter(
                household=self.household, credit_card=card
            ).count(),
            1,
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                household=self.household, action="card_csv.import"
            ).exists()
        )

        dup_preview = self.client.post(
            reverse("card_csv_import", args=[card.pk]),
            {"csv_text": good_csv, "action": "commit"},
        )
        self.assertEqual(dup_preview.status_code, 200)
        self.assertContains(dup_preview, "Potential duplicate")
        self.assertEqual(
            ExpenseEntry.objects.filter(
                household=self.household, credit_card=card
            ).count(),
            1,
        )

    def test_cross_household_isolation_and_csrf(self):
        card = CreditCard.objects.create(
            household=self.household,
            nickname="Private Card",
            issuer="HDFC",
            last_four="2222",
            statement_day=10,
            due_day=28,
            created_by=self.owner,
        )
        self.client.force_login(self.other_owner)
        self.assertEqual(
            self.client.get(reverse("card_detail", args=[card.pk])).status_code, 404
        )
        self.assertEqual(
            self.client.post(
                reverse("card_record_payment", args=[card.pk]), {}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("card_csv_import", args=[card.pk]), {}
            ).status_code,
            404,
        )

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        self.assertEqual(csrf_client.post(reverse("card_add"), {}).status_code, 403)
