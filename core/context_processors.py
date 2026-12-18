from django.conf import settings
from django.core.exceptions import PermissionDenied

from core.access import get_active_membership, has_confirmed_mfa


def household_security_state(request):
    """Expose whether an authenticated user is gated on security setup."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {"nav_blocked_reason": None, "mandatory_mfa_enabled": False}

    mandatory = bool(getattr(settings, "ENFORCE_MANDATORY_MFA", False))
    try:
        membership = get_active_membership(user)
    except PermissionDenied:
        return {"nav_blocked_reason": None, "mandatory_mfa_enabled": mandatory}

    if membership.must_change_password:
        return {"nav_blocked_reason": "password", "mandatory_mfa_enabled": mandatory}
    if mandatory and not has_confirmed_mfa(user):
        return {"nav_blocked_reason": "mfa", "mandatory_mfa_enabled": mandatory}
    return {"nav_blocked_reason": None, "mandatory_mfa_enabled": mandatory}
