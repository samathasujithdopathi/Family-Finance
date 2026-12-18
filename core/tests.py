from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.test import TestCase

from .models import HouseholdMembership
from .services import MembershipError, add_household_member, bootstrap_household


class HouseholdSecurityTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.owner = self.User.objects.create_user(
            username="owner",
            password="Test-Password-Strong-123",
        )

    def test_household_and_owner_membership_creation(self):
        household, membership = bootstrap_household(
            name="Primary Household",
            owner_user=self.owner,
        )

        self.assertEqual(household.name, "Primary Household")
        self.assertEqual(membership.role, HouseholdMembership.Role.OWNER)
        self.assertTrue(membership.is_active)

    def test_second_member_membership_creation(self):
        household, _ = bootstrap_household(
            name="Primary Household",
            owner_user=self.owner,
        )
        member = self.User.objects.create_user(
            username="member",
            password="Test-Password-Strong-456",
        )

        membership = add_household_member(
            actor=self.owner,
            household=household,
            member_user=member,
        )

        self.assertEqual(membership.role, HouseholdMembership.Role.MEMBER)
        self.assertEqual(membership.household, household)
        self.assertEqual(
            HouseholdMembership.objects.filter(
                household=household, is_active=True
            ).count(),
            2,
        )

    def test_duplicate_membership_is_rejected(self):
        household, _ = bootstrap_household(
            name="Primary Household",
            owner_user=self.owner,
        )

        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                HouseholdMembership.objects.create(
                    household=household,
                    user=self.owner,
                    role=HouseholdMembership.Role.MEMBER,
                )

    def test_maximum_two_active_members_is_enforced_by_service(self):
        household, _ = bootstrap_household(
            name="Primary Household",
            owner_user=self.owner,
        )
        first = self.User.objects.create_user(
            username="member1",
            password="Test-Password-Strong-456",
        )
        second = self.User.objects.create_user(
            username="member2",
            password="Test-Password-Strong-789",
        )
        add_household_member(actor=self.owner, household=household, member_user=first)

        with self.assertRaises(MembershipError):
            add_household_member(
                actor=self.owner, household=household, member_user=second
            )

    def test_inactive_member_is_denied_by_access_helper(self):
        household, membership = bootstrap_household(
            name="Primary Household",
            owner_user=self.owner,
        )
        membership.is_active = False
        membership.save(update_fields=["is_active"])

        from core.access import get_active_membership

        with self.assertRaises(PermissionDenied):
            get_active_membership(self.owner)

    def test_non_owner_cannot_add_member(self):
        household, _ = bootstrap_household(
            name="Primary Household",
            owner_user=self.owner,
        )
        member = self.User.objects.create_user(
            username="member",
            password="Test-Password-Strong-456",
        )
        add_household_member(actor=self.owner, household=household, member_user=member)
        outsider = self.User.objects.create_user(
            username="outsider",
            password="Test-Password-Strong-789",
        )

        with self.assertRaises(PermissionError):
            add_household_member(
                actor=member, household=household, member_user=outsider
            )
