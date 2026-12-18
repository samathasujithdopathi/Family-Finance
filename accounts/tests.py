from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from core.models import Household, HouseholdMembership
from core.services import add_household_member, bootstrap_household
from expenses.models import ExpenseEntry
from finance_accounts.models import Category, FinancialAccount
from finance_accounts.services import ensure_default_categories
from income.models import IncomeEntry


class AuthenticationAndIsolationTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.owner = self.User.objects.create_user(
            username="owner",
            password="Test-Password-Strong-123",
        )
        self.household, self.owner_membership = bootstrap_household(
            name="Household One",
            owner_user=self.owner,
        )
        self.owner_membership.must_change_password = False
        self.owner_membership.save(update_fields=["must_change_password"])

        self.member = self.User.objects.create_user(
            username="member",
            password="Test-Password-Strong-456",
        )
        add_household_member(
            actor=self.owner,
            household=self.household,
            member_user=self.member,
        )
        self.member_membership = HouseholdMembership.objects.get(user=self.member)
        self.member_membership.must_change_password = False
        self.member_membership.save(update_fields=["must_change_password"])

        self.other_owner = self.User.objects.create_user(
            username="other-owner",
            password="Test-Password-Strong-789",
        )
        self.other_household = Household.objects.create(name="Household Two")
        self.other_membership = HouseholdMembership.objects.create(
            household=self.other_household,
            user=self.other_owner,
            role=HouseholdMembership.Role.OWNER,
        )
        self.other_membership.must_change_password = False
        self.other_membership.save(update_fields=["must_change_password"])

    def test_successful_login_and_dashboard(self):
        login = self.client.post(
            reverse("login"),
            {"username": "owner", "password": "Test-Password-Strong-123"},
        )

        self.assertRedirects(login, reverse("dashboard"))
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "owner")
        self.assertContains(response, "Household One")

    def test_forced_password_change_redirects_before_dashboard(self):
        self.owner_membership.must_change_password = True
        self.owner_membership.save(update_fields=["must_change_password"])

        response = self.client.post(
            reverse("login"),
            {"username": "owner", "password": "Test-Password-Strong-123"},
        )

        self.assertRedirects(response, reverse("password_change"))
        dashboard = self.client.get(reverse("dashboard"))
        self.assertRedirects(dashboard, reverse("password_change"))

    def test_invalid_login_uses_generic_message(self):
        response = self.client.post(
            reverse("login"),
            {"username": "missing-user", "password": "wrong-password"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Unable to log in")

    def test_logout_requires_post(self):
        self.client.login(username="owner", password="Test-Password-Strong-123")
        response = self.client.post(reverse("logout"))

        self.assertRedirects(response, reverse("login"))
        dashboard = self.client.get(reverse("dashboard"))
        self.assertRedirects(
            dashboard,
            f"{reverse('login')}?next={reverse('dashboard')}",
        )

    def test_logout_get_is_not_accepted(self):
        self.client.login(username="owner", password="Test-Password-Strong-123")
        response = self.client.get(reverse("logout"))

        self.assertEqual(response.status_code, 405)

    def test_password_change_updates_hash_and_clears_force_flag(self):
        self.owner_membership.must_change_password = True
        self.owner_membership.save(update_fields=["must_change_password"])
        self.client.login(username="owner", password="Test-Password-Strong-123")

        old_hash = self.owner.password
        response = self.client.post(
            reverse("password_change"),
            {
                "old_password": "Test-Password-Strong-123",
                "new_password1": "Replacement-Password-Strong-456",
                "new_password2": "Replacement-Password-Strong-456",
            },
        )

        self.assertRedirects(response, reverse("dashboard"))
        self.owner.refresh_from_db()
        self.owner_membership.refresh_from_db()
        self.assertNotEqual(self.owner.password, old_hash)
        self.assertTrue(self.owner.password.startswith("pbkdf2_sha256$"))
        self.assertFalse(self.owner_membership.must_change_password)

    def test_anonymous_dashboard_redirected_to_login(self):
        response = self.client.get(reverse("dashboard"))

        self.assertRedirects(
            response,
            f"{reverse('login')}?next={reverse('dashboard')}",
        )

    def test_two_members_share_household_dashboard(self):
        for username, password in (
            ("owner", "Test-Password-Strong-123"),
            ("member", "Test-Password-Strong-456"),
        ):
            with self.subTest(username=username):
                self.client.logout()
                self.assertTrue(self.client.login(username=username, password=password))
                response = self.client.get(reverse("dashboard"))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Household One")

    def test_other_household_is_denied_via_household_id(self):
        self.client.login(username="owner", password="Test-Password-Strong-123")
        response = self.client.get(
            reverse("household_detail", args=[self.other_household.pk])
        )

        self.assertEqual(response.status_code, 403)

    def test_unauthenticated_household_detail_is_denied(self):
        response = self.client.get(
            reverse("household_detail", args=[self.household.pk])
        )

        self.assertEqual(response.status_code, 302)

    def test_inactive_membership_is_denied(self):
        self.owner_membership.is_active = False
        self.owner_membership.save(update_fields=["is_active"])
        self.client.login(username="owner", password="Test-Password-Strong-123")

        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 403)

    def test_no_public_registration_url(self):
        self.assertFalse(
            hasattr(self, "register") or reverse("login").startswith("/register")
        )
        response = self.client.get("/register/")
        self.assertEqual(response.status_code, 404)

    def test_csrf_protection_on_password_change(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.login(username="owner", password="Test-Password-Strong-123")
        response = csrf_client.post(
            reverse("password_change"),
            {
                "old_password": "Test-Password-Strong-123",
                "new_password1": "Replacement-Password-Strong-456",
                "new_password2": "Replacement-Password-Strong-456",
            },
        )

        self.assertEqual(response.status_code, 403)


class DashboardPhase3BTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user(
            username="dash_owner",
            password="Strong-Password-123",
        )
        cls.household, cls.membership = bootstrap_household(
            name="Dashboard Household",
            owner_user=cls.owner,
        )
        cls.membership.must_change_password = False
        cls.membership.save(update_fields=["must_change_password"])

        cls.other_owner = User.objects.create_user(
            username="dash_other",
            password="Strong-Password-456",
        )
        cls.other_household = Household.objects.create(name="Other Dash Household")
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
            name="Main Bank",
            account_type=FinancialAccount.AccountType.BANK,
            opening_balance=Decimal("5000.00"),
            opening_balance_date=date(2024, 1, 1),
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

        # Leap-day Feb 29 vs March 1 boundary records.
        IncomeEntry.objects.create(
            household=cls.household,
            transaction_date=date(2024, 2, 29),
            amount=Decimal("20000.00"),
            category=cls.salary,
            account=cls.bank,
            created_by=cls.owner,
        )
        ExpenseEntry.objects.create(
            household=cls.household,
            transaction_date=date(2024, 2, 29),
            amount=Decimal("1500.00"),
            category=cls.groceries,
            account=cls.bank,
            payment_method=ExpenseEntry.PaymentMethod.BANK_TRANSFER,
            created_by=cls.owner,
        )
        ExpenseEntry.objects.create(
            household=cls.household,
            transaction_date=date(2024, 2, 29),
            amount=Decimal("500.00"),
            category=cls.groceries,
            account=None,
            payment_method=ExpenseEntry.PaymentMethod.CREDIT_CARD,
            created_by=cls.owner,
        )
        # Voided and next-month entries must not leak into 2024-02.
        IncomeEntry.objects.create(
            household=cls.household,
            transaction_date=date(2024, 2, 29),
            amount=Decimal("9999.00"),
            category=cls.salary,
            account=cls.bank,
            is_void=True,
            void_reason="Voided",
            created_by=cls.owner,
        )
        ExpenseEntry.objects.create(
            household=cls.household,
            transaction_date=date(2024, 3, 1),
            amount=Decimal("700.00"),
            category=cls.groceries,
            account=cls.bank,
            payment_method=ExpenseEntry.PaymentMethod.CASH,
            created_by=cls.owner,
        )

    def test_dashboard_month_boundaries_card_vs_cash_and_isolation(self):
        self.client.force_login(self.owner)
        resp = self.client.get(f"{reverse('dashboard')}?month=2024-02")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["total_income"], Decimal("20000.00"))
        self.assertEqual(resp.context["total_expenses"], Decimal("2000.00"))
        self.assertEqual(resp.context["net_cash_flow"], Decimal("18000.00"))
        # Bank cash: 5000 + 20000 - 1500 (Feb) - 700 (Mar) = 22800.00
        self.assertEqual(resp.context["active_tracked_cash"], Decimal("22800.00"))

        # Invalid month parameter falls back safely without 500.
        bad_month = self.client.get(f"{reverse('dashboard')}?month=2024-13")
        self.assertEqual(bad_month.status_code, 200)

        # Other household sees zero and not household 1's figures.
        self.client.force_login(self.other_owner)
        other_resp = self.client.get(f"{reverse('dashboard')}?month=2024-02")
        self.assertEqual(other_resp.status_code, 200)
        self.assertEqual(other_resp.context["total_income"], Decimal("0.00"))
        self.assertEqual(other_resp.context["total_expenses"], Decimal("0.00"))
        self.assertEqual(other_resp.context["active_tracked_cash"], Decimal("0.00"))
