from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from core.models import Household, HouseholdMembership
from core.services import add_household_member, bootstrap_household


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
