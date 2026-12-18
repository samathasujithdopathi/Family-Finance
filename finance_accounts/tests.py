from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import Client, TestCase
from django.urls import reverse

from core.models import AuditEvent, Household, HouseholdMembership
from core.services import add_household_member, bootstrap_household
from expenses.models import ExpenseEntry
from income.models import IncomeEntry

from .models import BalanceAdjustment, Category, FinancialAccount
from .services import (
    DEFAULT_CATEGORIES,
    calculate_account_balance,
    calculate_household_cash_summary,
    ensure_default_categories,
    record_balance_adjustment,
)


class FinanceFoundationTestMixin:
    def setUpHouseholds(self):
        User = get_user_model()
        self.owner = User.objects.create_user(
            username="owner_h1",
            password="Strong-Password-123",
        )
        self.household, self.owner_membership = bootstrap_household(
            name="Household Alpha",
            owner_user=self.owner,
        )
        self.owner_membership.must_change_password = False
        self.owner_membership.save(update_fields=["must_change_password"])

        self.member = User.objects.create_user(
            username="member_h1",
            password="Strong-Password-456",
        )
        self.member_membership = add_household_member(
            actor=self.owner,
            household=self.household,
            member_user=self.member,
        )
        self.member_membership.must_change_password = False
        self.member_membership.save(update_fields=["must_change_password"])

        self.other_owner = User.objects.create_user(
            username="owner_h2",
            password="Strong-Password-789",
        )
        self.other_household = Household.objects.create(name="Household Beta")
        self.other_membership = HouseholdMembership.objects.create(
            household=self.other_household,
            user=self.other_owner,
            role=HouseholdMembership.Role.OWNER,
            is_active=True,
            must_change_password=False,
        )

        self.outsider = User.objects.create_user(
            username="outsider",
            password="Strong-Password-000",
        )


class FinancialAccountAndCategoryTests(FinanceFoundationTestMixin, TestCase):
    def setUp(self):
        self.setUpHouseholds()
        self.client.force_login(self.owner)

    def test_account_creation_and_editing_by_owner_and_member(self):
        create_resp = self.client.post(
            reverse("account_add"),
            {
                "name": "HDFC Savings",
                "account_type": FinancialAccount.AccountType.BANK,
                "institution_name": "HDFC Bank",
                "masked_reference": "4321",
                "opening_balance": "15000.50",
                "opening_balance_date": "2026-01-01",
                "is_active": "on",
            },
        )
        self.assertRedirects(create_resp, reverse("finance_accounts"))

        account = FinancialAccount.objects.get(
            household=self.household, name="HDFC Savings"
        )
        self.assertEqual(account.opening_balance, Decimal("15000.50"))
        self.assertEqual(account.created_by, self.owner)
        self.assertEqual(account.updated_by, self.owner)
        self.assertTrue(
            AuditEvent.objects.filter(
                household=self.household,
                actor=self.owner,
                action="financial_account.create",
                model_label="finance_accounts.FinancialAccount",
                object_id=str(account.pk),
            ).exists()
        )

        self.client.force_login(self.member)
        edit_resp = self.client.post(
            reverse("account_edit", args=[account.pk]),
            {
                "name": "HDFC Joint Savings",
                "account_type": FinancialAccount.AccountType.BANK,
                "institution_name": "HDFC Bank",
                "masked_reference": "4321",
                "opening_balance": "15000.50",
                "opening_balance_date": "2026-01-01",
                "is_active": "on",
            },
        )
        self.assertRedirects(edit_resp, reverse("finance_accounts"))

        account.refresh_from_db()
        self.assertEqual(account.name, "HDFC Joint Savings")
        self.assertEqual(account.created_by, self.owner)
        self.assertEqual(account.updated_by, self.member)
        update_event = AuditEvent.objects.get(
            household=self.household,
            actor=self.member,
            action="financial_account.update",
            object_id=str(account.pk),
        )
        self.assertIn("name", update_event.metadata["changed_fields"])

    def test_masked_reference_rejects_full_numbers_or_non_digits(self):
        for bad_ref in ("123456", "abcd"):
            with self.subTest(bad_ref=bad_ref):
                resp = self.client.post(
                    reverse("account_add"),
                    {
                        "name": f"Acct {bad_ref}",
                        "account_type": FinancialAccount.AccountType.BANK,
                        "masked_reference": bad_ref,
                        "opening_balance": "0.00",
                        "opening_balance_date": "2026-01-01",
                        "is_active": "on",
                    },
                )
                self.assertEqual(resp.status_code, 200)
                self.assertFalse(
                    FinancialAccount.objects.filter(name=f"Acct {bad_ref}").exists()
                )

    def test_duplicate_account_rejected_case_insensitively_within_household(self):
        FinancialAccount.objects.create(
            household=self.household,
            name="Cash Wallet",
            account_type=FinancialAccount.AccountType.CASH,
            opening_balance=Decimal("500.00"),
            opening_balance_date=date(2026, 1, 1),
            created_by=self.owner,
            updated_by=self.owner,
        )

        resp = self.client.post(
            reverse("account_add"),
            {
                "name": "cash wallet",
                "account_type": FinancialAccount.AccountType.CASH,
                "opening_balance": "100.00",
                "opening_balance_date": "2026-01-01",
                "is_active": "on",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "already exists")
        self.assertEqual(
            FinancialAccount.objects.filter(household=self.household).count(), 1
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                FinancialAccount.objects.create(
                    household=self.household,
                    name="CASH WALLET",
                    account_type=FinancialAccount.AccountType.CASH,
                    opening_balance=Decimal("100.00"),
                    opening_balance_date=date(2026, 1, 1),
                    created_by=self.owner,
                )

        # Same account name is allowed in an unrelated household.
        other_acct = FinancialAccount.objects.create(
            household=self.other_household,
            name="Cash Wallet",
            account_type=FinancialAccount.AccountType.CASH,
            opening_balance=Decimal("200.00"),
            opening_balance_date=date(2026, 1, 1),
            created_by=self.other_owner,
        )
        self.assertEqual(other_acct.household, self.other_household)

    def test_account_deactivation_preserves_record_and_creates_audit_event(self):
        account = FinancialAccount.objects.create(
            household=self.household,
            name="Old Wallet",
            account_type=FinancialAccount.AccountType.WALLET,
            opening_balance=Decimal("250.00"),
            opening_balance_date=date(2026, 1, 1),
            created_by=self.owner,
        )
        get_resp = self.client.get(reverse("account_deactivate", args=[account.pk]))
        self.assertEqual(get_resp.status_code, 200)
        self.assertContains(get_resp, "Old Wallet")

        post_resp = self.client.post(reverse("account_deactivate", args=[account.pk]))
        self.assertRedirects(post_resp, reverse("finance_accounts"))

        account.refresh_from_db()
        self.assertFalse(account.is_active)
        self.assertEqual(account.updated_by, self.owner)
        self.assertTrue(
            AuditEvent.objects.filter(
                household=self.household,
                actor=self.owner,
                action="financial_account.deactivate",
                object_id=str(account.pk),
            ).exists()
        )

    def test_default_categories_idempotency(self):
        created_first = ensure_default_categories(self.household, actor=self.owner)
        expected_total = len(DEFAULT_CATEGORIES["INCOME"]) + len(
            DEFAULT_CATEGORIES["EXPENSE"]
        )
        self.assertEqual(len(created_first), expected_total)
        self.assertEqual(
            Category.objects.filter(household=self.household).count(), expected_total
        )

        created_second = ensure_default_categories(self.household, actor=self.member)
        self.assertEqual(created_second, [])
        self.assertEqual(
            Category.objects.filter(household=self.household).count(), expected_total
        )

        # Case variant should not duplicate on subsequent seeding.
        salary = Category.objects.get(
            household=self.household,
            category_type=Category.CategoryType.INCOME,
            name="Salary",
        )
        salary.name = "salary"
        salary.save(update_fields=["name"])
        self.assertEqual(ensure_default_categories(self.household), [])

    def test_category_creation_duplicate_prevention_and_deactivation(self):
        resp = self.client.post(
            reverse("category_add"),
            {
                "name": "Freelance",
                "category_type": Category.CategoryType.INCOME,
                "is_active": "on",
            },
        )
        self.assertRedirects(resp, reverse("categories"))
        cat = Category.objects.get(household=self.household, name="Freelance")
        self.assertTrue(
            AuditEvent.objects.filter(
                household=self.household,
                action="category.create",
                object_id=str(cat.pk),
            ).exists()
        )

        dup_resp = self.client.post(
            reverse("category_add"),
            {
                "name": "freelance",
                "category_type": Category.CategoryType.INCOME,
                "is_active": "on",
            },
        )
        self.assertEqual(dup_resp.status_code, 200)
        self.assertContains(dup_resp, "already exists")

        # Same name under EXPENSE type is allowed.
        other_type_resp = self.client.post(
            reverse("category_add"),
            {
                "name": "Freelance",
                "category_type": Category.CategoryType.EXPENSE,
                "is_active": "on",
            },
        )
        self.assertRedirects(other_type_resp, reverse("categories"))

        deact_resp = self.client.post(reverse("category_deactivate", args=[cat.pk]))
        self.assertRedirects(deact_resp, reverse("categories"))
        cat.refresh_from_db()
        self.assertFalse(cat.is_active)
        self.assertTrue(
            AuditEvent.objects.filter(
                household=self.household,
                action="category.deactivate",
                object_id=str(cat.pk),
            ).exists()
        )

    def test_category_type_cannot_change_when_referenced_by_transactions(self):
        ensure_default_categories(self.household, actor=self.owner)
        unreferenced = Category.objects.create(
            household=self.household,
            name="Side Gig",
            category_type=Category.CategoryType.INCOME,
            created_by=self.owner,
        )
        ok_resp = self.client.post(
            reverse("category_edit", args=[unreferenced.pk]),
            {
                "name": "Side Gig",
                "category_type": Category.CategoryType.EXPENSE,
                "is_active": "on",
            },
        )
        self.assertRedirects(ok_resp, reverse("categories"))
        unreferenced.refresh_from_db()
        self.assertEqual(unreferenced.category_type, Category.CategoryType.EXPENSE)

        account = FinancialAccount.objects.create(
            household=self.household,
            name="Main Bank",
            account_type=FinancialAccount.AccountType.BANK,
            opening_balance=Decimal("1000.00"),
            opening_balance_date=date(2026, 1, 1),
            created_by=self.owner,
        )
        salary = Category.objects.get(
            household=self.household,
            category_type=Category.CategoryType.INCOME,
            name="Salary",
        )
        IncomeEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 1, 5),
            amount=Decimal("50000.00"),
            category=salary,
            account=account,
            created_by=self.owner,
        )

        blocked_resp = self.client.post(
            reverse("category_edit", args=[salary.pk]),
            {
                "name": "Salary",
                "category_type": Category.CategoryType.EXPENSE,
                "is_active": "on",
            },
        )
        self.assertEqual(blocked_resp.status_code, 200)
        self.assertContains(blocked_resp, "cannot be changed")
        salary.refresh_from_db()
        self.assertEqual(salary.category_type, Category.CategoryType.INCOME)

        groceries = Category.objects.get(
            household=self.household,
            category_type=Category.CategoryType.EXPENSE,
            name="Groceries",
        )
        ExpenseEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 1, 6),
            amount=Decimal("450.00"),
            category=groceries,
            account=account,
            payment_method=ExpenseEntry.PaymentMethod.DEBIT_CARD,
            created_by=self.owner,
        )
        groceries.category_type = Category.CategoryType.INCOME
        with self.assertRaises(ValidationError):
            groceries.full_clean()


class BalanceAdjustmentAndCalculationTests(FinanceFoundationTestMixin, TestCase):
    def setUp(self):
        self.setUpHouseholds()
        ensure_default_categories(self.household, actor=self.owner)
        self.bank = FinancialAccount.objects.create(
            household=self.household,
            name="Primary Bank",
            account_type=FinancialAccount.AccountType.BANK,
            opening_balance=Decimal("10000.00"),
            opening_balance_date=date(2026, 2, 10),
            created_by=self.owner,
        )
        self.cash = FinancialAccount.objects.create(
            household=self.household,
            name="Home Cash",
            account_type=FinancialAccount.AccountType.CASH,
            opening_balance=Decimal("2000.10"),
            opening_balance_date=date(2026, 2, 10),
            created_by=self.owner,
        )
        self.salary_cat = Category.objects.get(
            household=self.household,
            category_type=Category.CategoryType.INCOME,
            name="Salary",
        )
        self.groceries_cat = Category.objects.get(
            household=self.household,
            category_type=Category.CategoryType.EXPENSE,
            name="Groceries",
        )
        self.client.force_login(self.member)

    def test_positive_and_negative_balance_adjustments_and_immutability(self):
        resp_pos = self.client.post(
            reverse("account_adjustments", args=[self.bank.pk]),
            {
                "account": self.bank.pk,
                "adjustment_date": "2026-02-12",
                "amount": "250.75",
                "reason": "Reconciled unrecorded bank interest",
            },
        )
        self.assertRedirects(
            resp_pos, reverse("account_adjustments", args=[self.bank.pk])
        )
        self.assertEqual(
            calculate_account_balance(self.bank).tracked_balance,
            Decimal("10250.75"),
        )

        # Correction via opposite negative adjustment instead of deleting history.
        resp_neg = self.client.post(
            reverse("balance_adjustments"),
            {
                "account": self.bank.pk,
                "adjustment_date": "2026-02-13",
                "amount": "-50.25",
                "reason": "Correction for bank fee",
            },
        )
        self.assertRedirects(resp_neg, reverse("balance_adjustments"))

        summary = calculate_account_balance(self.bank)
        self.assertEqual(summary.adjustment_total, Decimal("200.50"))
        self.assertEqual(summary.tracked_balance, Decimal("10200.50"))
        self.assertEqual(BalanceAdjustment.objects.filter(account=self.bank).count(), 2)

        adj = BalanceAdjustment.objects.filter(account=self.bank).first()
        audit = AuditEvent.objects.get(
            household=self.household,
            action="balance_adjustment.create",
            object_id=str(adj.pk),
        )
        self.assertEqual(audit.actor, self.member)
        self.assertNotIn("amount", audit.metadata)

        adj.amount = Decimal("999.00")
        with self.assertRaises(ValidationError):
            adj.save()

    def test_zero_adjustment_and_blank_reason_rejected(self):
        zero_resp = self.client.post(
            reverse("balance_adjustments"),
            {
                "account": self.bank.pk,
                "adjustment_date": "2026-02-12",
                "amount": "0.00",
                "reason": "Zero test",
            },
        )
        self.assertEqual(zero_resp.status_code, 200)
        self.assertContains(zero_resp, "non-zero")

        blank_reason_resp = self.client.post(
            reverse("balance_adjustments"),
            {
                "account": self.bank.pk,
                "adjustment_date": "2026-02-12",
                "amount": "10.00",
                "reason": "   ",
            },
        )
        self.assertEqual(blank_reason_resp.status_code, 200)
        self.assertContains(blank_reason_resp, "reason is required")

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                BalanceAdjustment.objects.bulk_create(
                    [
                        BalanceAdjustment(
                            household=self.household,
                            account=self.bank,
                            adjustment_date=date(2026, 2, 12),
                            amount=Decimal("0.00"),
                            reason="Bypass attempt",
                            created_by=self.owner,
                        )
                    ]
                )

    def test_decimal_balance_calculation_opening_boundaries_void_and_credit_card(self):
        # Strictly BEFORE opening_balance_date (2026-02-10) -> must be excluded.
        IncomeEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 2, 9),
            amount=Decimal("5000.00"),
            category=self.salary_cat,
            account=self.bank,
            created_by=self.owner,
        )
        ExpenseEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 2, 9),
            amount=Decimal("400.00"),
            category=self.groceries_cat,
            account=self.bank,
            payment_method=ExpenseEntry.PaymentMethod.BANK_TRANSFER,
            created_by=self.owner,
        )
        BalanceAdjustment.objects.create(
            household=self.household,
            account=self.bank,
            adjustment_date=date(2026, 2, 9),
            amount=Decimal("300.00"),
            reason="Pre-opening adjustment",
            created_by=self.owner,
        )

        # ON opening_balance_date (2026-02-10) -> must be included.
        IncomeEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 2, 10),
            amount=Decimal("1000.20"),
            category=self.salary_cat,
            account=self.bank,
            created_by=self.owner,
        )
        # AFTER opening_balance_date -> included.
        ExpenseEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 2, 15),
            amount=Decimal("250.10"),
            category=self.groceries_cat,
            account=self.bank,
            payment_method=ExpenseEntry.PaymentMethod.DEBIT_CARD,
            created_by=self.member,
        )
        # Voided income and voided expense -> excluded.
        IncomeEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 2, 16),
            amount=Decimal("9999.00"),
            category=self.salary_cat,
            account=self.bank,
            is_void=True,
            void_reason="Duplicate entry",
            created_by=self.owner,
        )
        ExpenseEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 2, 16),
            amount=Decimal("888.00"),
            category=self.groceries_cat,
            account=self.bank,
            payment_method=ExpenseEntry.PaymentMethod.CASH,
            is_void=True,
            void_reason="Entered by mistake",
            created_by=self.owner,
        )
        # Credit-card expense -> must NOT reduce bank cash even if account linked.
        ExpenseEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 2, 18),
            amount=Decimal("1500.00"),
            category=self.groceries_cat,
            account=self.bank,
            payment_method=ExpenseEntry.PaymentMethod.CREDIT_CARD,
            created_by=self.owner,
        )
        record_balance_adjustment(
            household=self.household,
            actor=self.owner,
            account=self.bank,
            adjustment_date=date(2026, 2, 20),
            amount=Decimal("-100.05"),
            reason="Bank charges reconciliation",
        )

        # Decimal precision check on cash account (0.10 + 0.20 = 0.30).
        IncomeEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 2, 10),
            amount=Decimal("0.20"),
            category=self.salary_cat,
            account=self.cash,
            created_by=self.owner,
        )

        bank_summary = calculate_account_balance(self.bank)
        self.assertIsInstance(bank_summary.tracked_balance, Decimal)
        # 10000.00 + 1000.20 - 250.10 - 100.05 = 10650.05
        self.assertEqual(bank_summary.income_total, Decimal("1000.20"))
        self.assertEqual(bank_summary.cash_bank_expense_total, Decimal("250.10"))
        self.assertEqual(bank_summary.adjustment_total, Decimal("-100.05"))
        self.assertEqual(bank_summary.tracked_balance, Decimal("10650.05"))

        # As-of-date before opening_balance_date returns 0.00.
        self.assertEqual(
            calculate_account_balance(
                self.bank, as_of_date=date(2026, 2, 9)
            ).tracked_balance,
            Decimal("0.00"),
        )

        # Inactive account excluded from active_tracked_cash total.
        inactive = FinancialAccount.objects.create(
            household=self.household,
            name="Closed Account",
            account_type=FinancialAccount.AccountType.OTHER,
            opening_balance=Decimal("999.00"),
            opening_balance_date=date(2026, 2, 1),
            is_active=False,
            created_by=self.owner,
        )
        household_cash = calculate_household_cash_summary(self.household)
        self.assertEqual(len(household_cash.account_summaries), 3)
        # 10650.05 + (2000.10 + 0.20 = 2000.30) = 12650.35
        self.assertEqual(household_cash.active_tracked_cash, Decimal("12650.35"))
        self.assertEqual(
            calculate_account_balance(inactive).tracked_balance, Decimal("999.00")
        )

    def test_protected_records_cannot_be_deleted(self):
        adj = record_balance_adjustment(
            household=self.household,
            actor=self.owner,
            account=self.bank,
            adjustment_date=date(2026, 2, 12),
            amount=Decimal("50.00"),
            reason="Initial reconciliation",
        )
        with self.assertRaises(ProtectedError):
            self.bank.delete()

        IncomeEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 2, 12),
            amount=Decimal("100.00"),
            category=self.salary_cat,
            account=self.cash,
            created_by=self.owner,
        )
        with self.assertRaises(ProtectedError):
            self.salary_cat.delete()

        self.assertTrue(BalanceAdjustment.objects.filter(pk=adj.pk).exists())


class SecurityAndHouseholdIsolationTests(FinanceFoundationTestMixin, TestCase):
    def setUp(self):
        self.setUpHouseholds()
        ensure_default_categories(self.household, actor=self.owner)
        ensure_default_categories(self.other_household, actor=self.other_owner)
        self.h1_account = FinancialAccount.objects.create(
            household=self.household,
            name="Alpha Bank",
            account_type=FinancialAccount.AccountType.BANK,
            opening_balance=Decimal("5000.00"),
            opening_balance_date=date(2026, 1, 1),
            created_by=self.owner,
        )
        self.h2_account = FinancialAccount.objects.create(
            household=self.other_household,
            name="Beta Bank",
            account_type=FinancialAccount.AccountType.BANK,
            opening_balance=Decimal("9000.00"),
            opening_balance_date=date(2026, 1, 1),
            created_by=self.other_owner,
        )
        self.h1_category = Category.objects.filter(household=self.household).first()

    def test_anonymous_and_inactive_and_non_member_access_denied(self):
        protected_urls = (
            reverse("finance_accounts"),
            reverse("account_add"),
            reverse("account_edit", args=[self.h1_account.pk]),
            reverse("account_deactivate", args=[self.h1_account.pk]),
            reverse("account_adjustments", args=[self.h1_account.pk]),
            reverse("balance_adjustments"),
            reverse("categories"),
            reverse("category_add"),
            reverse("category_edit", args=[self.h1_category.pk]),
            reverse("category_deactivate", args=[self.h1_category.pk]),
        )
        for url in protected_urls:
            anon_resp = self.client.get(url)
            self.assertRedirects(
                anon_resp,
                f"{reverse('login')}?next={url}",
                fetch_redirect_response=False,
            )

        self.client.force_login(self.outsider)
        for url in protected_urls:
            self.assertEqual(self.client.get(url).status_code, 403)

        self.owner_membership.is_active = False
        self.owner_membership.save(update_fields=["is_active"])
        self.client.force_login(self.owner)
        for url in protected_urls:
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_forced_password_change_blocks_finance_routes(self):
        self.member_membership.must_change_password = True
        self.member_membership.save(update_fields=["must_change_password"])
        self.client.force_login(self.member)

        for url in (
            reverse("finance_accounts"),
            reverse("account_add"),
            reverse("categories"),
            reverse("balance_adjustments"),
        ):
            self.assertRedirects(self.client.get(url), reverse("password_change"))

        post_resp = self.client.post(
            reverse("account_add"),
            {
                "name": "Blocked Account",
                "account_type": FinancialAccount.AccountType.CASH,
                "opening_balance": "100.00",
                "opening_balance_date": "2026-01-01",
                "is_active": "on",
            },
        )
        self.assertRedirects(post_resp, reverse("password_change"))
        self.assertFalse(
            FinancialAccount.objects.filter(name="Blocked Account").exists()
        )

    def test_cross_household_isolation_on_urls_and_submitted_ids(self):
        self.client.force_login(self.other_owner)

        # Cannot access household 1 accounts or categories by ID.
        self.assertEqual(
            self.client.get(
                reverse("account_edit", args=[self.h1_account.pk])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("account_deactivate", args=[self.h1_account.pk])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("account_adjustments", args=[self.h1_account.pk])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("category_edit", args=[self.h1_category.pk])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("category_deactivate", args=[self.h1_category.pk])
            ).status_code,
            404,
        )

        # Submitting household 1's account PK to household 2's adjustment form fails.
        tamper_resp = self.client.post(
            reverse("balance_adjustments"),
            {
                "account": self.h1_account.pk,
                "adjustment_date": "2026-02-01",
                "amount": "500.00",
                "reason": "Cross-household tamper",
            },
        )
        self.assertEqual(tamper_resp.status_code, 200)
        self.assertFalse(
            BalanceAdjustment.objects.filter(account=self.h1_account).exists()
        )

        # Query param ?account=<h1_account_pk> does not leak household 1 data.
        list_resp = self.client.get(
            f"{reverse('balance_adjustments')}?account={self.h1_account.pk}"
        )
        self.assertEqual(list_resp.status_code, 200)
        self.assertNotContains(list_resp, "Alpha Bank")

        # Submitting spoofed household field creates record only under active household.
        self.client.post(
            reverse("account_add"),
            {
                "household": self.household.pk,
                "name": "Spoof Test",
                "account_type": FinancialAccount.AccountType.CASH,
                "opening_balance": "50.00",
                "opening_balance_date": "2026-02-01",
                "is_active": "on",
            },
        )
        created = FinancialAccount.objects.get(name="Spoof Test")
        self.assertEqual(created.household, self.other_household)

        # Service-level household mismatch rejected too.
        with self.assertRaises(ValidationError):
            record_balance_adjustment(
                household=self.other_household,
                actor=self.other_owner,
                account=self.h1_account,
                adjustment_date=date(2026, 2, 1),
                amount=Decimal("10.00"),
                reason="Mismatch",
            )

    def test_csrf_enforced_on_finance_mutations(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        for url in (
            reverse("account_add"),
            reverse("account_deactivate", args=[self.h1_account.pk]),
            reverse("category_add"),
            reverse("balance_adjustments"),
        ):
            self.assertEqual(csrf_client.post(url, {}).status_code, 403)
