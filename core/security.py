from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import AuditEvent, LoginAttempt


def get_client_ip(request) -> str:
    """Extract client IP via REMOTE_ADDR (or X-Forwarded-For behind trusted proxy)."""
    if getattr(settings, "TRUST_PROXY_IP", False):
        xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if xff:
            return xff.split(",")[0].strip()[:45]
    return (request.META.get("REMOTE_ADDR") or "unknown")[:45]


def get_throttle_status(identifier: str, ip_address: str) -> tuple[bool, int]:
    """Return (is_locked, remaining_seconds) for identifier+IP."""
    attempt = LoginAttempt.objects.filter(
        identifier=identifier.lower()[:150],
        ip_address=ip_address[:45],
    ).first()
    if attempt is None or attempt.locked_until is None:
        return False, 0
    now = timezone.now()
    if attempt.locked_until > now:
        remaining = int((attempt.locked_until - now).total_seconds()) + 1
        return True, remaining
    return False, 0


@transaction.atomic
def record_failed_auth_attempt(
    *, identifier: str, ip_address: str, household=None
) -> bool:
    """Increment failure count and lock out on limit breach without logging secrets."""
    limit = getattr(settings, "LOGIN_FAILURE_LIMIT", 5)
    lock_seconds = getattr(settings, "LOGIN_LOCKOUT_SECONDS", 900)
    norm_id = (identifier or "").strip().lower()[:150]
    norm_ip = (ip_address or "unknown").strip()[:45]

    attempt, _ = LoginAttempt.objects.select_for_update().get_or_create(
        identifier=norm_id,
        ip_address=norm_ip,
    )
    now = timezone.now()
    if attempt.locked_until and attempt.locked_until <= now:
        attempt.failed_count = 0
        attempt.locked_until = None

    attempt.failed_count += 1
    locked_now = False
    if attempt.failed_count >= limit:
        attempt.locked_until = now + timedelta(seconds=lock_seconds)
        locked_now = True
    attempt.save()

    if locked_now:
        AuditEvent.objects.create(
            household=household,
            actor=None,
            action="auth.lockout",
            model_label="core.LoginAttempt",
            object_id=str(attempt.pk),
            metadata={"failed_count": attempt.failed_count},
        )
    return locked_now


@transaction.atomic
def clear_failed_auth_attempts(*, identifier: str, ip_address: str) -> None:
    LoginAttempt.objects.filter(
        identifier=(identifier or "").strip().lower()[:150],
        ip_address=(ip_address or "unknown").strip()[:45],
    ).delete()
