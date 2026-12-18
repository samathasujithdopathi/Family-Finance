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

from .models import IncomeEntry


class IncomeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user(
            username="inc_owner",
            password="Strong-Password-123",
        )
        cls.household, cls.owner_membership = bootstrap_household(
            name="Income Household",
            owner_user=cls.owner,
        )
        cls.owner_membership.must_change_password = False
        cls.owner_membership.save(update_fields=["must_change_password"])

        cls.member = User.objects.create_user(
            username="inc_member",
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
            username="inc_other_owner",
            password="Strong-Password-789",
        )
        cls.other_household = Household.objects.create(name="Other Income Household")
        cls.other_membership = HouseholdMembership.objects.create(
            household=cls.other_household,
            user=cls.other_owner,
            role=HouseholdMembership.Role.OWNER,
            is_active=True,
            must_change_password=False,
        )

        ensure_default_categories(cls.household, actor=cls.owner)
        ensure_default_categories(cls.other_household, actor=cls.other_owner)

        cls.salary = Category.objects.get(
            household=cls.household,
            category_type=Category.CategoryType.INCOME,
            name="Salary",
        )
        cls.bonus_expense_cat = Category.objects.get(
            household=cls.household,
            category_type=Category.CategoryType.EXPENSE,
            name="Groceries",
        )
        cls.bank = FinancialAccount.objects.create(
            household=cls.household,
            name="Salary Bank",
            account_type=FinancialAccount.AccountType.BANK,
            opening_balance=Decimal("1000.00"),
            opening_balance_date=date(2026, 1, 1),
            created_by=cls.owner,
        )
        cls.other_salary = Category.objects.get(
            household=cls.other_household,
            category_type=Category.CategoryType.INCOME,
            name="Salary",
        )
        cls.other_bank = FinancialAccount.objects.create(
            household=cls.other_household,
            name="Other Bank",
            account_type=FinancialAccount.AccountType.BANK,
            opening_balance=Decimal("500.00"),
            opening_balance_date=date(2026, 1, 1),
            created_by=cls.other_owner,
        )

    def test_create_edit_void_income_updates_cash_and_audit_trail(self):
        self.client.force_login(self.owner)
        create_resp = self.client.post(
            reverse("income_add"),
            {
                "transaction_date": "2026-03-05",
                "amount": "50000.25",
                "category": self.salary.pk,
                "account": self.bank.pk,
                "description": "March salary",
                "received_from": "Employer",
                "notes": "Direct deposit",
            },
        )
        entry = IncomeEntry.objects.get(household=self.household)
        self.assertRedirects(create_resp, reverse("income_detail", args=[entry.pk]))
        self.assertEqual(
            calculate_account_balance(self.bank).tracked_balance,
            Decimal("51000.25"),
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                household=self.household,
                actor=self.owner,
                action="income_entry.create",
                object_id=str(entry.pk),
            ).exists()
        )

        # Second member can edit the entry.
        self.client.force_login(self.member)
        edit_resp = self.client.post(
            reverse("income_edit", args=[entry.pk]),
            {
                "transaction_date": "2026-03-05",
                "amount": "51000.00",
                "category": self.salary.pk,
                "account": self.bank.pk,
                "description": "March salary adjusted",
                "received_from": "Employer",
                "notes": "Corrected",
            },
        )
        self.assertRedirects(edit_resp, reverse("income_detail", args=[entry.pk]))
        entry.refresh_from_db()
        self.assertEqual(entry.amount, Decimal("51000.00"))
        self.assertEqual(entry.created_by, self.owner)
        self.assertEqual(entry.updated_by, self.member)
        self.assertEqual(
            calculate_account_balance(self.bank).tracked_balance,
            Decimal("52000.00"),
        )

        # Voiding requires non-empty reason and reverts cash impact.
        bad_void = self.client.post(
            reverse("income_void", args=[entry.pk]), {"reason": "   "}
        )
        self.assertEqual(bad_void.status_code, 200)
        self.assertContains(bad_void, "reason is required")

        void_resp = self.client.post(
            reverse("income_void", args=[entry.pk]),
            {"reason": "Duplicate credit"},
        )
        self.assertRedirects(void_resp, reverse("income_detail", args=[entry.pk]))
        entry.refresh_from_db()
        self.assertTrue(entry.is_void)
        self.assertEqual(
            calculate_account_balance(self.bank).tracked_balance,
            Decimal("1000.00"),
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                household=self.household,
                actor=self.member,
                action="income_entry.void",
                object_id=str(entry.pk),
            ).exists()
        )

        # Voided entry cannot be edited.
        blocked_edit = self.client.get(reverse("income_edit", args=[entry.pk]))
        self.assertRedirects(blocked_edit, reverse("income_detail", args=[entry.pk]))

    def test_invalid_amounts_and_category_type_rejected(self):
        self.client.force_login(self.owner)
        for bad_amount in ("0", "-10.00"):
            resp = self.client.post(
                reverse("income_add"),
                {
                    "transaction_date": "2026-03-05",
                    "amount": bad_amount,
                    "category": self.salary.pk,
                    "account": self.bank.pk,
                },
            )
            self.assertEqual(resp.status_code, 200)
            self.assertFalse(
                IncomeEntry.objects.filter(household=self.household).exists()
            )

        bad_cat = self.client.post(
            reverse("income_add"),
            {
                "transaction_date": "2026-03-05",
                "amount": "100.00",
                "category": self.bonus_expense_cat.pk,
                "account": self.bank.pk,
            },
        )
        self.assertEqual(bad_cat.status_code, 200)
        self.assertFalse(IncomeEntry.objects.filter(household=self.household).exists())

    def test_editing_preserves_deactivated_category_and_account(self):
        entry = IncomeEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 3, 1),
            amount=Decimal("250.00"),
            category=self.salary,
            account=self.bank,
            created_by=self.owner,
        )
        self.salary.is_active = False
        self.salary.save(update_fields=["is_active"])
        self.bank.is_active = False
        self.bank.save(update_fields=["is_active"])

        self.client.force_login(self.owner)
        resp = self.client.post(
            reverse("income_edit", args=[entry.pk]),
            {
                "transaction_date": "2026-03-01",
                "amount": "275.00",
                "category": self.salary.pk,
                "account": self.bank.pk,
                "description": "Updated with inactive refs",
            },
        )
        self.assertRedirects(resp, reverse("income_detail", args=[entry.pk]))
        entry.refresh_from_db()
        self.assertEqual(entry.amount, Decimal("275.00"))

    def test_filters_pagination_and_invalid_query_params(self):
        entries = [
            IncomeEntry(
                household=self.household,
                transaction_date=date(2026, 4, (i % 28) + 1),
                amount=Decimal("100.00"),
                category=self.salary,
                account=self.bank,
                description=f"Entry {i}",
                created_by=self.owner if i % 2 == 0 else self.member,
            )
            for i in range(30)
        ]
        IncomeEntry.objects.bulk_create(entries)

        self.client.force_login(self.owner)
        page1 = self.client.get(reverse("income_list"))
        self.assertEqual(page1.status_code, 200)
        self.assertEqual(len(page1.context["entries"]), 25)
        self.assertEqual(page1.context["total_active_amount"], Decimal("3000.00"))

        page2 = self.client.get(f"{reverse('income_list')}?page=2")
        self.assertEqual(page2.status_code, 200)
        self.assertEqual(len(page2.context["entries"]), 5)

        member_filtered = self.client.get(
            f"{reverse('income_list')}?month=2026-04&creator={self.member.pk}"
        )
        self.assertEqual(member_filtered.status_code, 200)
        self.assertEqual(
            member_filtered.context["total_active_amount"], Decimal("1500.00")
        )

        # Malformed filter params must not raise HTTP 500.
        bad_filters = self.client.get(
            f"{reverse('income_list')}?month=2026-99&start=bad&end=bad&category=abc&account=xyz&creator=999999"
        )
        self.assertEqual(bad_filters.status_code, 200)

    def test_cross_household_isolation_and_security(self):
        h1_entry = IncomeEntry.objects.create(
            household=self.household,
            transaction_date=date(2026, 3, 10),
            amount=Decimal("1200.00"),
            category=self.salary,
            account=self.bank,
            created_by=self.owner,
        )

        # Anonymous -> redirect
        self.assertEqual(
            self.client.get(reverse("income_list")).status_code,
            302,
        )

        # Other household cannot read/edit/void by ID or link h1 refs.
        self.client.force_login(self.other_owner)
        self.assertEqual(
            self.client.get(reverse("income_detail", args=[h1_entry.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse("income_edit", args=[h1_entry.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("income_void", args=[h1_entry.pk]), {"reason": "Hack"}
            ).status_code,
            404,
        )
        tamper = self.client.post(
            reverse("income_add"),
            {
                "transaction_date": "2026-03-10",
                "amount": "500.00",
                "category": self.salary.pk,
                "account": self.bank.pk,
            },
        )
        self.assertEqual(tamper.status_code, 200)
        self.assertFalse(
            IncomeEntry.objects.filter(household=self.other_household).exists()
        )

        # CSRF enforced.
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        self.assertEqual(
            csrf_client.post(reverse("income_add"), {}).status_code,
            403,
        )
