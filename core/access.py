from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect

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


def household_member_required(view_func):
    """Require login, active household membership, and cleared password change."""

    @wraps(view_func)
    @login_required
    def _wrapped(request, *args, **kwargs):
        membership = get_active_membership(request.user)
        if membership.must_change_password:
            return redirect("password_change")
        request.household_membership = membership
        return view_func(request, *args, **kwargs)

    return _wrapped
