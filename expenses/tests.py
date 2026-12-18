import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core.models import AuditEvent, Household, HouseholdMembership
from core.services import add_household_member, bootstrap_household
from core.uploads import resolve_private_upload_path
from finance_accounts.models import Category, FinancialAccount
from finance_accounts.services import (
    calculate_account_balance,
    ensure_default_categories,
)

from .models import BudgetCategoryLimit, ExpenseEntry, MonthlyBudget
from .services import get_monthly_budget_report


class ExpenseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user(
            username="exp_owner",
            password="Strong-Password-123",
        )
        cls.household, cls.owner_membership = bootstrap_household(
            name="Expense Household",
            owner_user=cls.owner,
        )
        cls.owner_membership.must_change_password = False
        cls.owner_membership.save(update_fields=["must_change_password"])

        cls.member = User.objects.create_user(
            username="exp_member",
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
            username="exp_other_owner",
            password="Strong-Password-789",
        )
        cls.other_household = Household.objects.create(name="Other Expense Household")
        cls.other_membership = HouseholdMembership.objects.create(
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
        cls.salary_income_cat = Category.objects.get(
            household=cls.household,
            category_type=Category.CategoryType.INCOME,
            name="Salary",
        )
        cls.bank = FinancialAccount.objects.create(
            household=cls.household,
            name="Checking Bank",
            account_type=FinancialAccount.AccountType.BANK,
            opening_balance=Decimal("10000.00"),
            opening_balance_date=date(2026, 1, 1),
            created_by=cls.owner,
        )

    def test_cash_vs_credit_card_expense_and_list_rendering(self):
        self.client.force_login(self.owner)
        cash_resp = self.client.post(
            reverse("expense_add"),
            {
                "transaction_date": "2026-03-04",
                "settlement_date": "2026-03-05",
                "amount": "1250.50",
                "category": self.groceries.pk,
                "payment_method": ExpenseEntry.PaymentMethod.DEBIT_CARD,
                "account": self.bank.pk,
                "merchant": "Supermarket",
                "description": "Weekly groceries",
                "receipt_reference": "REC-101",
                "notes": "Paid at checkout",
            },
        )
        cash_entry = ExpenseEntry.objects.get(
            household=self.household, merchant="Supermarket"
        )
        self.assertRedirects(cash_resp, reverse("expense_detail", args=[cash_entry.pk]))
        self.assertEqual(
            calculate_account_balance(self.bank).tracked_balance,
            Decimal("8749.50"),
        )

        # Credit-card expense must not link bank account or reduce bank cash.
        bad_card = self.client.post(
            reverse("expense_add"),
            {
                "transaction_date": "2026-03-06",
                "amount": "400.00",
                "category": self.groceries.pk,
                "payment_method": ExpenseEntry.PaymentMethod.CREDIT_CARD,
                "account": self.bank.pk,
            },
        )
        self.assertEqual(bad_card.status_code, 200)
        self.assertContains(bad_card, "must not link")

        card_resp = self.client.post(
            reverse("expense_add"),
            {
                "transaction_date": "2026-03-06",
                "amount": "750.00",
                "category": self.groceries.pk,
                "payment_method": ExpenseEntry.PaymentMethod.CREDIT_CARD,
                "merchant": "Online Mart",
            },
        )
        card_entry = ExpenseEntry.objects.get(
            household=self.household, merchant="Online Mart"
        )
        self.assertRedirects(card_resp, reverse("expense_detail", args=[card_entry.pk]))
        # Bank cash remains unchanged after credit-card purchase.
        self.assertEqual(
            calculate_account_balance(self.bank).tracked_balance,
            Decimal("8749.50"),
        )

        # Verify list template renders expenses (regression for entries context bug).
        list_resp = self.client.get(reverse("expense_list"))
        self.assertEqual(list_resp.status_code, 200)
        self.assertContains(list_resp, "Supermarket")
        self.assertContains(list_resp, "Online Mart")
        self.assertEqual(list_resp.context["total_active_amount"], Decimal("2000.50"))
        self.assertEqual(list_resp.context["cash_bank_total"], Decimal("1250.50"))
        self.assertEqual(list_resp.context["credit_card_total"], Decimal("750.00"))

    def test_cash_method_requires_account_and_edit_void_audit(self):
        self.client.force_login(self.member)
        missing_acct = self.client.post(
            reverse("expense_add"),
            {
                "transaction_date": "2026-03-07",
                "amount": "150.00",
                "category": self.groceries.pk,
                "payment_method": ExpenseEntry.PaymentMethod.BANK_TRANSFER,
            },
        )
        self.assertEqual(missing_acct.status_code, 200)
        self.assertContains(missing_acct, "Select the paying cash or bank account")

        self.client.post(
            reverse("expense_add"),
            {
                "transaction_date": "2026-03-07",
                "amount": "150.00",
                "category": self.groceries.pk,
                "payment_method": ExpenseEntry.PaymentMethod.CASH,
                "account": self.bank.pk,
                "merchant": "Corner Shop",
            },
        )
        entry = ExpenseEntry.objects.get(
            household=self.household, merchant="Corner Shop"
        )
        self.assertEqual(
            calculate_account_balance(self.bank).tracked_balance,
            Decimal("9850.00"),
        )

        void_resp = self.client.post(
            reverse("expense_void", args=[entry.pk]),
            {"reason": "Cancelled order"},
        )
        self.assertRedirects(void_resp, reverse("expense_detail", args=[entry.pk]))
        entry.refresh_from_db()
        self.assertTrue(entry.is_void)
        self.assertEqual(
            calculate_account_balance(self.bank).tracked_balance,
            Decimal("10000.00"),
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                household=self.household,
                actor=self.member,
                action="expense_entry.void",
                object_id=str(entry.pk),
            ).exists()
        )
        self.assertRedirects(
            self.client.get(reverse("expense_edit", args=[entry.pk])),
            reverse("expense_detail", args=[entry.pk]),
        )

    def test_filters_pagination_and_cross_household_isolation(self):
        ExpenseEntry.objects.bulk_create(
            [
                ExpenseEntry(
                    household=self.household,
                    transaction_date=date(2026, 5, (i % 28) + 1),
                    amount=Decimal("50.00"),
                    category=self.groceries,
                    account=None if i % 3 == 0 else self.bank,
                    payment_method=(
                        ExpenseEntry.PaymentMethod.CREDIT_CARD
                        if i % 3 == 0
                        else ExpenseEntry.PaymentMethod.CASH
                    ),
                    created_by=self.owner if i % 2 == 0 else self.member,
                )
                for i in range(28)
            ]
        )

        self.client.force_login(self.owner)
        p1 = self.client.get(reverse("expense_list"))
        self.assertEqual(len(p1.context["entries"]), 25)
        p2 = self.client.get(f"{reverse('expense_list')}?page=2")
        self.assertEqual(len(p2.context["entries"]), 3)

        card_only = self.client.get(
            f"{reverse('expense_list')}?payment_method=CREDIT_CARD"
        )
        self.assertEqual(card_only.status_code, 200)
        self.assertEqual(card_only.context["active_count"], 10)

        bad_query = self.client.get(
            f"{reverse('expense_list')}?month=bad&start=x&end=y&category=bad&payment_method=CRYPTO&creator=abc"
        )
        self.assertEqual(bad_query.status_code, 200)

        # Cross-household denial
        h1_entry = ExpenseEntry.objects.filter(household=self.household).first()
        self.client.force_login(self.other_owner)
        self.assertEqual(
            self.client.get(reverse("expense_detail", args=[h1_entry.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("expense_void", args=[h1_entry.pk]), {"reason": "Nope"}
            ).status_code,
            404,
        )

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        self.assertEqual(csrf_client.post(reverse("expense_add"), {}).status_code, 403)

    def test_replacing_receipt_cleans_up_unreferenced_old_file_only_after_commit(self):
        with tempfile.TemporaryDirectory() as tmp_uploads:
            with override_settings(PRIVATE_UPLOAD_ROOT=Path(tmp_uploads)):
                self.client.force_login(self.owner)
                png_1 = SimpleUploadedFile(
                    "r1.png", b"\x89PNG\r\n\x1a\nOLD", content_type="image/png"
                )
                self.client.post(
                    reverse("expense_add"),
                    {
                        "transaction_date": "2026-06-10",
                        "amount": "250.00",
                        "category": self.groceries.pk,
                        "payment_method": ExpenseEntry.PaymentMethod.CASH,
                        "account": self.bank.pk,
                        "receipt_upload": png_1,
                    },
                )
                entry = ExpenseEntry.objects.get(
                    household=self.household, amount="250.00"
                )
                old_rel = entry.receipt_file_path
                old_abs = resolve_private_upload_path(old_rel)
                self.assertIsNotNone(old_abs)

                # Validation failure on edit must keep old receipt intact.
                bad_file = SimpleUploadedFile(
                    "bad.txt", b"not-a-receipt", content_type="text/plain"
                )
                bad_resp = self.client.post(
                    reverse("expense_edit", args=[entry.pk]),
                    {
                        "transaction_date": "2026-06-10",
                        "amount": "250.00",
                        "category": self.groceries.pk,
                        "payment_method": ExpenseEntry.PaymentMethod.CASH,
                        "account": self.bank.pk,
                        "receipt_upload": bad_file,
                    },
                )
                self.assertEqual(bad_resp.status_code, 200)
                self.assertTrue(old_abs.exists())

                # Valid PDF replacement removes unreferenced old receipt on commit.
                pdf_2 = SimpleUploadedFile(
                    "r2.pdf", b"%PDF-1.4\nNEW", content_type="application/pdf"
                )
                with self.captureOnCommitCallbacks(execute=True):
                    ok_resp = self.client.post(
                        reverse("expense_edit", args=[entry.pk]),
                        {
                            "transaction_date": "2026-06-10",
                            "amount": "275.00",
                            "category": self.groceries.pk,
                            "payment_method": ExpenseEntry.PaymentMethod.CASH,
                            "account": self.bank.pk,
                            "receipt_upload": pdf_2,
                        },
                    )
                self.assertEqual(ok_resp.status_code, 302)
                entry.refresh_from_db()
                self.assertFalse(old_abs.exists())
                new_abs = resolve_private_upload_path(entry.receipt_file_path)
                self.assertIsNotNone(new_abs)
                self.assertTrue(new_abs.exists())

                # Historically referenced receipt shared by another (even voided) entry
                # must NOT be removed when one entry replaces its path.
                shared_rel = entry.receipt_file_path
                voided_clone = ExpenseEntry.objects.create(
                    household=self.household,
                    transaction_date=date(2026, 6, 11),
                    amount=Decimal("99.00"),
                    category=self.groceries,
                    account=self.bank,
                    payment_method=ExpenseEntry.PaymentMethod.CASH,
                    receipt_file_path=shared_rel,
                    is_void=True,
                    void_reason="Historical copy",
                    created_by=self.owner,
                )
                self.assertTrue(voided_clone.is_void)
                png_3 = SimpleUploadedFile(
                    "r3.png", b"\x89PNG\r\n\x1a\nTHIRD", content_type="image/png"
                )
                with self.captureOnCommitCallbacks(execute=True):
                    self.client.post(
                        reverse("expense_edit", args=[entry.pk]),
                        {
                            "transaction_date": "2026-06-10",
                            "amount": "275.00",
                            "category": self.groceries.pk,
                            "payment_method": ExpenseEntry.PaymentMethod.CASH,
                            "account": self.bank.pk,
                            "receipt_upload": png_3,
                        },
                    )
                self.assertTrue(new_abs.exists())


class MonthlyBudgetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user(
            username="bdg_owner",
            password="Strong-Password-123",
        )
        cls.household, cls.owner_membership = bootstrap_household(
            name="Budget Household",
            owner_user=cls.owner,
        )
        cls.owner_membership.must_change_password = False
        cls.owner_membership.save(update_fields=["must_change_password"])

        cls.member = User.objects.create_user(
            username="bdg_member",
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
            username="bdg_other",
            password="Strong-Password-789",
        )
        cls.other_household = Household.objects.create(name="Other Budget Household")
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
        cls.rent = Category.objects.get(
            household=cls.household,
            category_type=Category.CategoryType.EXPENSE,
            name="Rent",
        )
        cls.utilities = Category.objects.get(
            household=cls.household,
            category_type=Category.CategoryType.EXPENSE,
            name="Utilities",
        )
        cls.bank = FinancialAccount.objects.create(
            household=cls.household,
            name="Budget Bank",
            account_type=FinancialAccount.AccountType.BANK,
            opening_balance=Decimal("50000.00"),
            opening_balance_date=date(2026, 1, 1),
            created_by=cls.owner,
        )

    def test_budget_actuals_utilisation_alerts_and_card_inclusion(self):
        self.client.force_login(self.owner)
        resp = self.client.post(
            f"{reverse('budget_edit')}?month=2026-03",
            {
                "target_month": "2026-03",
                "total_limit": "20000.00",
                "alert_threshold_percent": "80",
                "notes": "March family plan",
                f"cat_limit_{self.groceries.pk}": "5000.00",
                f"cat_limit_{self.rent.pk}": "10000.00",
            },
        )
        self.assertRedirects(resp, f"{reverse('budget_detail')}?month=2026-03")
        budget = MonthlyBudget.objects.get(household=self.household, year=2026, month=3)
        self.assertEqual(budget.total_limit, Decimal("20000.00"))
        self.assertEqual(
            AuditEvent.objects.filter(
                household=self.household,
                action="monthly_budget.create",
                object_id=str(budget.pk),
            ).count(),
            1,
        )

        # Bank expense + credit-card expense both count toward category/monthly actuals.
        ExpenseEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 3, 2),
            amount=Decimal("10000.00"),
            category=self.rent,
            account=self.bank,
            payment_method=ExpenseEntry.PaymentMethod.BANK_TRANSFER,
            created_by=self.owner,
        )
        ExpenseEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 3, 10),
            amount=Decimal("4200.00"),
            category=self.groceries,
            account=None,
            payment_method=ExpenseEntry.PaymentMethod.CREDIT_CARD,
            created_by=self.member,
        )
        # Voided and adjacent-month expenses must not count.
        ExpenseEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 3, 12),
            amount=Decimal("9000.00"),
            category=self.groceries,
            account=self.bank,
            payment_method=ExpenseEntry.PaymentMethod.CASH,
            is_void=True,
            void_reason="Duplicate",
            created_by=self.owner,
        )
        ExpenseEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 4, 1),
            amount=Decimal("3000.00"),
            category=self.groceries,
            account=self.bank,
            payment_method=ExpenseEntry.PaymentMethod.CASH,
            created_by=self.owner,
        )
        # Unbudgeted category spending also appears.
        ExpenseEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 3, 15),
            amount=Decimal("2500.00"),
            category=self.utilities,
            account=self.bank,
            payment_method=ExpenseEntry.PaymentMethod.BANK_TRANSFER,
            created_by=self.owner,
        )

        report = get_monthly_budget_report(self.household, 2026, 3)
        self.assertEqual(report.actual_total, Decimal("16700.00"))
        self.assertEqual(report.remaining_total, Decimal("3300.00"))
        self.assertEqual(report.utilisation_percent, Decimal("83.50"))
        self.assertEqual(report.alert_status, "APPROACHING")

        by_cat = {row.category_id: row for row in report.category_rows}
        self.assertEqual(by_cat[self.groceries.pk].actual_spent, Decimal("4200.00"))
        self.assertEqual(by_cat[self.groceries.pk].remaining, Decimal("800.00"))
        self.assertEqual(by_cat[self.groceries.pk].alert_status, "APPROACHING")
        self.assertEqual(
            by_cat[self.rent.pk].alert_status, "EXCEEDED" if False else "APPROACHING"
        )
        self.assertEqual(by_cat[self.utilities.pk].alert_status, "UNBUDGETED")

        # Exceed budget -> negative remaining & EXCEEDED status.
        ExpenseEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 3, 20),
            amount=Decimal("4000.00"),
            category=self.groceries,
            account=self.bank,
            payment_method=ExpenseEntry.PaymentMethod.CASH,
            created_by=self.owner,
        )
        exceeded = get_monthly_budget_report(self.household, 2026, 3)
        self.assertEqual(exceeded.remaining_total, Decimal("-700.00"))
        self.assertEqual(exceeded.alert_status, "EXCEEDED")

    def test_copy_prior_month_and_explicit_carry_forward(self):
        self.client.force_login(self.member)
        # Create Dec 2025 budget: 10,000 limit, 7,500 spent -> 2,500 unspent.
        self.client.post(
            f"{reverse('budget_edit')}?month=2025-12",
            {
                "target_month": "2025-12",
                "total_limit": "10000.00",
                "alert_threshold_percent": "80",
                f"cat_limit_{self.groceries.pk}": "4000.00",
            },
        )
        ExpenseEntry.objects.create(
            household=self.household,
            transaction_date=date(2025, 12, 31),
            amount=Decimal("3000.00"),
            category=self.groceries,
            account=self.bank,
            payment_method=ExpenseEntry.PaymentMethod.CASH,
            created_by=self.member,
        )
        ExpenseEntry.objects.create(
            household=self.household,
            transaction_date=date(2025, 12, 15),
            amount=Decimal("4500.00"),
            category=self.rent,
            account=self.bank,
            payment_method=ExpenseEntry.PaymentMethod.BANK_TRANSFER,
            created_by=self.owner,
        )

        # Copy 2025-12 -> 2026-01 (rollover year boundary).
        copy_resp = self.client.post(
            reverse("budget_copy"), {"target_month": "2026-01"}
        )
        self.assertRedirects(copy_resp, f"{reverse('budget_detail')}?month=2026-01")

        jan_budget = MonthlyBudget.objects.get(
            household=self.household, year=2026, month=1
        )
        self.assertFalse(jan_budget.carry_forward_enabled)
        jan_report_no_cf = get_monthly_budget_report(self.household, 2026, 1)
        self.assertEqual(jan_report_no_cf.carry_forward_amount, Decimal("0.00"))
        self.assertEqual(jan_report_no_cf.effective_total, Decimal("10000.00"))

        # Enable carry-forward on Jan 2026 and raise limit; Dec 2025 stays unchanged.
        self.client.post(
            f"{reverse('budget_edit')}?month=2026-01",
            {
                "target_month": "2026-01",
                "total_limit": "12000.00",
                "alert_threshold_percent": "80",
                "carry_forward_enabled": "on",
                f"cat_limit_{self.groceries.pk}": "4500.00",
                f"cat_cf_{self.groceries.pk}": "on",
            },
        )
        dec_budget = MonthlyBudget.objects.get(
            household=self.household, year=2025, month=12
        )
        self.assertEqual(dec_budget.total_limit, Decimal("10000.00"))
        self.assertEqual(
            BudgetCategoryLimit.objects.get(
                budget=dec_budget, category=self.groceries
            ).limit_amount,
            Decimal("4000.00"),
        )

        jan_report_cf = get_monthly_budget_report(self.household, 2026, 1)
        self.assertEqual(jan_report_cf.carry_forward_amount, Decimal("2500.00"))
        self.assertEqual(jan_report_cf.effective_total, Decimal("14500.00"))
        jan_by_cat = {r.category_id: r for r in jan_report_cf.category_rows}
        # Groceries prior unspent: 4000 - 3000 = 1000 -> effective 4500 + 1000 = 5500.
        self.assertEqual(
            jan_by_cat[self.groceries.pk].effective_limit, Decimal("5500.00")
        )

        # History view includes both months.
        hist_resp = self.client.get(reverse("budget_history"))
        self.assertEqual(hist_resp.status_code, 200)
        self.assertContains(hist_resp, "2026-01")
        self.assertContains(hist_resp, "2025-12")

    def test_budget_household_isolation_and_security(self):
        MonthlyBudget.objects.create(
            household=self.household,
            year=2026,
            month=6,
            total_limit=Decimal("30000.00"),
            created_by=self.owner,
        )
        self.client.force_login(self.other_owner)
        other_view = self.client.get(f"{reverse('budget_detail')}?month=2026-06")
        self.assertEqual(other_view.status_code, 200)
        self.assertIsNone(other_view.context["report"].budget)

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        self.assertEqual(csrf_client.post(reverse("budget_copy"), {}).status_code, 403)

    def test_receipt_upload_validation_and_private_isolation(self):
        self.client.force_login(self.owner)
        bad_ext = SimpleUploadedFile(
            "bad.exe", b"MZ...", content_type="application/octet-stream"
        )
        resp_bad_ext = self.client.post(
            reverse("expense_add"),
            {
                "transaction_date": "2026-06-01",
                "amount": "120.00",
                "category": self.groceries.pk,
                "payment_method": ExpenseEntry.PaymentMethod.CASH,
                "account": self.bank.pk,
                "receipt_upload": bad_ext,
            },
        )
        self.assertEqual(resp_bad_ext.status_code, 200)
        self.assertContains(resp_bad_ext, "Allowed receipt types")

        spoofed_png = SimpleUploadedFile(
            "fake.png", b"NOT_A_PNG_HEADER", content_type="image/png"
        )
        resp_spoof = self.client.post(
            reverse("expense_add"),
            {
                "transaction_date": "2026-06-01",
                "amount": "120.00",
                "category": self.groceries.pk,
                "payment_method": ExpenseEntry.PaymentMethod.CASH,
                "account": self.bank.pk,
                "receipt_upload": spoofed_png,
            },
        )
        self.assertEqual(resp_spoof.status_code, 200)
        self.assertContains(resp_spoof, "does not match")

        valid_pdf = SimpleUploadedFile(
            "bill.pdf",
            b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n",
            content_type="application/pdf",
        )
        ok_resp = self.client.post(
            reverse("expense_add"),
            {
                "transaction_date": "2026-06-01",
                "amount": "240.00",
                "category": self.groceries.pk,
                "payment_method": ExpenseEntry.PaymentMethod.CASH,
                "account": self.bank.pk,
                "receipt_upload": valid_pdf,
            },
        )
        entry = ExpenseEntry.objects.get(
            household=self.household, amount=Decimal("240.00")
        )
        self.assertRedirects(ok_resp, reverse("expense_detail", args=[entry.pk]))
        self.assertTrue(entry.receipt_file_path.endswith(".pdf"))

        dl_ok = self.client.get(reverse("expense_receipt_download", args=[entry.pk]))
        self.assertEqual(dl_ok.status_code, 200)
        self.assertIn("no-store", dl_ok["Cache-Control"])

        # Unrelated household cannot download private receipt.
        self.client.force_login(self.other_owner)
        dl_denied = self.client.get(
            reverse("expense_receipt_download", args=[entry.pk])
        )
        self.assertEqual(dl_denied.status_code, 404)
