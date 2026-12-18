from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core.crypto import compute_totp_code, decrypt_secret
from core.models import (
    AuditEvent,
    Household,
    HouseholdMembership,
    LoginAttempt,
    UserTOTPDevice,
)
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


class SecurityMfaAndThrottlingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user(
            username="sec_owner",
            password="Strong-Password-123",
        )
        cls.household, cls.membership = bootstrap_household(
            name="Security Household",
            owner_user=cls.owner,
        )
        cls.membership.must_change_password = False
        cls.membership.save(update_fields=["must_change_password"])

    def test_mfa_enrollment_verification_replay_recovery_and_disable(self):
        self.client.force_login(self.owner)
        setup_get = self.client.get(reverse("mfa_setup"))
        self.assertEqual(setup_get.status_code, 200)
        self.assertIn("no-store", setup_get["Cache-Control"])
        self.assertIn("Content-Security-Policy", setup_get)

        device = UserTOTPDevice.objects.get(user=self.owner, is_confirmed=False)
        secret = decrypt_secret(device.encrypted_secret)
        code, _ = compute_totp_code(secret)

        confirm_resp = self.client.post(reverse("mfa_setup"), {"code": code})
        self.assertEqual(confirm_resp.status_code, 200)
        self.assertContains(confirm_resp, "single-use recovery codes")
        device.refresh_from_db()
        self.assertTrue(device.is_confirmed)

        # Extract unused recovery codes (0 used below, 1 for disable).
        recovery_code = confirm_resp.context["recovery_codes"][0]
        disable_recovery_code = confirm_resp.context["recovery_codes"][1]
        self.client.logout()

        # Login with password -> redirected to MFA verify before full session login.
        login_resp = self.client.post(
            reverse("login"),
            {"username": "sec_owner", "password": "Strong-Password-123"},
        )
        self.assertRedirects(login_resp, reverse("mfa_verify"))
        self.assertNotIn("_auth_user_id", self.client.session)

        # Replay of the exact same TOTP step must fail.
        replay_resp = self.client.post(reverse("mfa_verify"), {"code": code})
        self.assertEqual(replay_resp.status_code, 200)
        self.assertContains(replay_resp, "Invalid verification")

        # Recovery code works once and logs in.
        rec_login = self.client.post(reverse("mfa_verify"), {"code": recovery_code})
        self.assertRedirects(rec_login, reverse("dashboard"))

        # Reusing same recovery code fails.
        self.client.logout()
        self.client.post(
            reverse("login"),
            {"username": "sec_owner", "password": "Strong-Password-123"},
        )
        reuse_resp = self.client.post(reverse("mfa_verify"), {"code": recovery_code})
        self.assertEqual(reuse_resp.status_code, 200)
        self.assertContains(reuse_resp, "Invalid verification")

        # Disable MFA requires valid password AND valid TOTP or unused recovery code.
        self.client.force_login(self.owner)
        bad_dis = self.client.post(
            reverse("mfa_disable"),
            {"password": "wrong", "code": disable_recovery_code},
        )
        self.assertContains(bad_dis, "incorrect")

        missing_code_dis = self.client.post(
            reverse("mfa_disable"),
            {"password": "Strong-Password-123", "code": ""},
        )
        self.assertEqual(missing_code_dis.status_code, 200)
        self.assertContains(missing_code_dis, "Enter a valid 6-digit")
        self.assertTrue(
            UserTOTPDevice.objects.filter(user=self.owner, is_confirmed=True).exists()
        )

        # Used recovery code (already spent at login) cannot disable MFA.
        replay_dis = self.client.post(
            reverse("mfa_disable"),
            {"password": "Strong-Password-123", "code": recovery_code},
        )
        self.assertEqual(replay_dis.status_code, 200)
        self.assertContains(replay_dis, "Enter a valid 6-digit")

        ok_dis = self.client.post(
            reverse("mfa_disable"),
            {"password": "Strong-Password-123", "code": disable_recovery_code},
        )
        self.assertRedirects(ok_dis, reverse("security_settings"))
        self.assertFalse(UserTOTPDevice.objects.filter(user=self.owner).exists())

    def test_login_throttling_locks_after_repeated_failures(self):
        for _ in range(5):
            resp = self.client.post(
                reverse("login"),
                {"username": "sec_owner", "password": "Wrong-Password-000"},
            )
            self.assertEqual(resp.status_code, 200)

        locked_resp = self.client.post(
            reverse("login"),
            {"username": "sec_owner", "password": "Strong-Password-123"},
        )
        self.assertEqual(locked_resp.status_code, 429)
        self.assertContains(
            locked_resp, "Too many failed login attempts", status_code=429
        )
        self.assertTrue(AuditEvent.objects.filter(action="auth.lockout").exists())

    @override_settings(ENFORCE_MANDATORY_MFA=True)
    def test_mandatory_mfa_enforced_for_owner_and_member(self):
        User = get_user_model()
        member = User.objects.create_user(
            username="sec_member",
            password="Temp-Member-Password-123",
        )
        member_membership = add_household_member(
            actor=self.owner,
            household=self.household,
            member_user=member,
        )
        self.assertTrue(member_membership.must_change_password)

        # Owner without confirmed MFA logs in -> forced to mfa_setup; modules blocked.
        owner_client = Client()
        owner_login = owner_client.post(
            reverse("login"),
            {"username": "sec_owner", "password": "Strong-Password-123"},
        )
        self.assertRedirects(owner_login, reverse("mfa_setup"))
        for protected in (
            reverse("dashboard"),
            reverse("finance_accounts"),
            reverse("security_settings"),
            reverse("household_detail", args=[self.household.pk]),
        ):
            self.assertRedirects(
                owner_client.get(protected),
                reverse("mfa_setup"),
                fetch_redirect_response=False,
            )

        # Enroll owner MFA -> access to dashboard & household detail unlocks.
        owner_client.get(reverse("mfa_setup"))
        owner_dev = UserTOTPDevice.objects.get(user=self.owner, is_confirmed=False)
        owner_code, _ = compute_totp_code(decrypt_secret(owner_dev.encrypted_secret))
        confirm_owner = owner_client.post(reverse("mfa_setup"), {"code": owner_code})
        self.assertEqual(confirm_owner.status_code, 200)
        owner_rec = confirm_owner.context["recovery_codes"][0]
        self.assertEqual(owner_client.get(reverse("dashboard")).status_code, 200)
        self.assertEqual(
            owner_client.get(
                reverse("household_detail", args=[self.household.pk])
            ).status_code,
            200,
        )

        # Disabling MFA under mandatory mode redirects to mfa_setup and re-locks.
        dis_resp = owner_client.post(
            reverse("mfa_disable"),
            {"password": "Strong-Password-123", "code": owner_rec},
        )
        self.assertRedirects(dis_resp, reverse("mfa_setup"))
        self.assertRedirects(
            owner_client.get(reverse("dashboard")),
            reverse("mfa_setup"),
            fetch_redirect_response=False,
        )

        # Member with must_change_password=True changes password first, then sets MFA.
        mem_client = Client()
        mem_login = mem_client.post(
            reverse("login"),
            {"username": "sec_member", "password": "Temp-Member-Password-123"},
        )
        self.assertRedirects(mem_login, reverse("password_change"))
        # HouseholdDetailView blocks member while must_change_password=True too.
        self.assertRedirects(
            mem_client.get(reverse("household_detail", args=[self.household.pk])),
            reverse("password_change"),
            fetch_redirect_response=False,
        )
        pw_done = mem_client.post(
            reverse("password_change"),
            {
                "old_password": "Temp-Member-Password-123",
                "new_password1": "Member-Vault-Pass-987!",
                "new_password2": "Member-Vault-Pass-987!",
            },
        )
        self.assertRedirects(pw_done, reverse("mfa_setup"))
        self.assertRedirects(
            mem_client.get(reverse("dashboard")),
            reverse("mfa_setup"),
            fetch_redirect_response=False,
        )

        mem_client.get(reverse("mfa_setup"))
        mem_dev = UserTOTPDevice.objects.get(user=member, is_confirmed=False)
        mem_code, _ = compute_totp_code(decrypt_secret(mem_dev.encrypted_secret))
        self.assertEqual(
            mem_client.post(reverse("mfa_setup"), {"code": mem_code}).status_code, 200
        )
        self.assertEqual(mem_client.get(reverse("dashboard")).status_code, 200)

    def test_password_change_and_mfa_disable_are_rate_limited(self):
        LoginAttempt.objects.all().delete()
        self.client.force_login(self.owner)

        for _ in range(5):
            resp = self.client.post(
                reverse("password_change"),
                {
                    "old_password": "Wrong-Old-Password-000",
                    "new_password1": "New-Strong-Pass-456!",
                    "new_password2": "New-Strong-Pass-456!",
                },
            )
            self.assertEqual(resp.status_code, 200)
        locked_pw = self.client.post(
            reverse("password_change"),
            {
                "old_password": "Strong-Password-123",
                "new_password1": "New-Strong-Pass-456!",
                "new_password2": "New-Strong-Pass-456!",
            },
        )
        self.assertEqual(locked_pw.status_code, 429)
        self.assertContains(
            locked_pw, "Too many failed password attempts", status_code=429
        )

        # Enroll MFA and verify 5 failed mfa_disable requests trigger HTTP 429.
        self.client.get(reverse("mfa_setup"))
        dev = UserTOTPDevice.objects.get(user=self.owner, is_confirmed=False)
        code, _ = compute_totp_code(decrypt_secret(dev.encrypted_secret))
        self.client.post(reverse("mfa_setup"), {"code": code})

        for _ in range(5):
            bad_dis = self.client.post(
                reverse("mfa_disable"),
                {"password": "Wrong-Password", "code": "000000"},
            )
            self.assertEqual(bad_dis.status_code, 200)

        locked_dis = self.client.post(
            reverse("mfa_disable"),
            {"password": "Strong-Password-123", "code": "000000"},
        )
        self.assertEqual(locked_dis.status_code, 429)
        self.assertContains(
            locked_dis, "Too many failed attempts to disable MFA", status_code=429
        )

    @override_settings(TRUST_PROXY_IP=True)
    def test_forged_x_forwarded_for_cannot_bypass_login_throttling(self):
        LoginAttempt.objects.all().delete()
        spoofed_hops = ["1.1.1.1", "2.2.2.2", "3.3.3.3", "4.4.4.4", "5.5.5.5"]
        for spoof in spoofed_hops:
            resp = self.client.post(
                reverse("login"),
                {"username": "sec_owner", "password": "Wrong-Password-000"},
                REMOTE_ADDR="172.18.0.10",
                HTTP_X_REAL_IP="203.0.113.10",
                HTTP_X_FORWARDED_FOR=f"{spoof}, 203.0.113.10",
            )
            self.assertEqual(resp.status_code, 200)

        # Switching forged leftmost XFF again still locks via proxy X-Real-IP.
        blocked = self.client.post(
            reverse("login"),
            {"username": "sec_owner", "password": "Strong-Password-123"},
            REMOTE_ADDR="172.18.0.10",
            HTTP_X_REAL_IP="203.0.113.10",
            HTTP_X_FORWARDED_FOR="9.9.9.9, 203.0.113.10",
        )
        self.assertEqual(blocked.status_code, 429)

        # Even without X-Real-IP, forged leftmost XFF cannot bypass rightmost hop.
        for spoof in spoofed_hops:
            resp = self.client.post(
                reverse("login"),
                {"username": "sec_owner", "password": "Wrong-Password-000"},
                REMOTE_ADDR="172.18.0.10",
                HTTP_X_FORWARDED_FOR=f"{spoof}, 203.0.113.99",
            )
            self.assertEqual(resp.status_code, 200)

        blocked_rightmost = self.client.post(
            reverse("login"),
            {"username": "sec_owner", "password": "Strong-Password-123"},
            REMOTE_ADDR="172.18.0.10",
            HTTP_X_FORWARDED_FOR="99.99.99.99, 203.0.113.99",
        )
        self.assertEqual(blocked_rightmost.status_code, 429)
