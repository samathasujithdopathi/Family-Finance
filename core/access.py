from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect

from .models import HouseholdMembership, UserTOTPDevice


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


def has_confirmed_mfa(user) -> bool:
    if not user or not user.is_authenticated:
        return False
    return UserTOTPDevice.objects.filter(user=user, is_confirmed=True).exists()


def require_household(user, household_id):
    membership = get_active_membership(user)
    if str(membership.household_id) != str(household_id):
        raise PermissionDenied
    return membership


def get_household_object(user, model, **filters):
    membership = get_active_membership(user)
    return get_object_or_404(model, household=membership.household, **filters)


def household_member_required(view_func=None, *, require_mfa: bool = True):
    """Require login, active membership, password rotation, and (in prod) MFA."""

    def _decorator(fn):
        @wraps(fn)
        @login_required
        def _wrapped(request, *args, **kwargs):
            membership = get_active_membership(request.user)
            if membership.must_change_password:
                return redirect("password_change")
            if (
                require_mfa
                and getattr(settings, "ENFORCE_MANDATORY_MFA", False)
                and not has_confirmed_mfa(request.user)
            ):
                messages.info(
                    request,
                    "Two-factor authentication enrollment is required before "
                    "accessing household financial modules.",
                )
                return redirect("mfa_setup")
            request.household_membership = membership
            return fn(request, *args, **kwargs)

        return _wrapped

    if view_func is not None:
        return _decorator(view_func)
    return _decorator
