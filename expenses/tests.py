from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from core.models import AuditEvent, Household, HouseholdMembership
from core.services import add_household_member, bootstrap_household
from finance_accounts.models import Category, FinancialAccount
from finance_accounts.services import (
    calculate_account_balance,
    ensure_default_categories,
)

from .models import ExpenseEntry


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
