from django.db import transaction

from .models import AuditEvent, Household, HouseholdMembership


class MembershipError(Exception):
    pass


@transaction.atomic
def bootstrap_household(*, name, owner_user):
    if Household.objects.exists() or HouseholdMembership.objects.exists():
        raise MembershipError("The household system is already initialized")

    if HouseholdMembership.objects.filter(user=owner_user).exists():
        raise MembershipError("The owner is already assigned")

    household = Household.objects.create(name=name)
    membership = HouseholdMembership.objects.create(
        household=household,
        user=owner_user,
        role=HouseholdMembership.Role.OWNER,
        is_active=True,
        must_change_password=True,
    )
    AuditEvent.objects.create(
        household=household,
        actor=owner_user,
        action="household.bootstrap",
        model_label="core.Household",
        object_id=str(household.pk),
    )
    return household, membership


@transaction.atomic
def add_household_member(*, actor, household, member_user):
    actor_membership = (
        HouseholdMembership.objects.select_for_update()
        .select_related("household")
        .filter(
            user=actor,
            household=household,
            role=HouseholdMembership.Role.OWNER,
            is_active=True,
        )
    )
    if not actor_membership.exists():
        raise PermissionError

    if HouseholdMembership.objects.filter(user=member_user).exists():
        raise MembershipError("This user already belongs to a household")

    active_count = (
        HouseholdMembership.objects.select_for_update()
        .filter(
            household=household,
            is_active=True,
        )
        .count()
    )
    if active_count >= 2:
        raise MembershipError("A household can have at most two active members")

    membership = HouseholdMembership.objects.create(
        household=household,
        user=member_user,
        role=HouseholdMembership.Role.MEMBER,
        is_active=True,
        must_change_password=True,
    )
    AuditEvent.objects.create(
        household=household,
        actor=actor,
        action="membership.create",
        model_label="core.HouseholdMembership",
        object_id=str(membership.pk),
    )
    return membership
