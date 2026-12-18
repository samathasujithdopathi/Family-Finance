from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404

from .models import HouseholdMembership


def get_active_membership(user):
    if not user or not user.is_authenticated:
        raise PermissionDenied

    try:
        membership = HouseholdMembership.objects.select_related("household").get(
            user=user
        )
    except HouseholdMembership.DoesNotExist:
        raise PermissionDenied

    if not membership.is_active:
        raise PermissionDenied

    return membership


def require_household(user, household_id):
    membership = get_active_membership(user)
    if str(membership.household_id) != str(household_id):
        raise PermissionDenied
    return membership


def get_household_object(user, model, **filters):
    membership = get_active_membership(user)
    return get_object_or_404(model, household=membership.household, **filters)
