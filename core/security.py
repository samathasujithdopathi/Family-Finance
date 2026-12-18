import ipaddress
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import AuditEvent, LoginAttempt


def _parse_valid_ip(raw_value: str) -> str | None:
    """Parse an IP literal (stripping optional :port) or return None if invalid."""
    candidate = (raw_value or "").strip()
    if not candidate:
        return None
    if candidate.startswith("[") and "]" in candidate:
        candidate = candidate[1 : candidate.index("]")]
    elif ":" in candidate and candidate.count(":") == 1 and "." in candidate:
        candidate = candidate.split(":", 1)[0].strip()
    try:
        return str(ipaddress.ip_address(candidate))[:45]
    except ValueError:
        return None


def get_client_ip(request) -> str:
    """
    Extract client IP safely without trusting client-spoofable leftmost XFF hops.

    When TRUST_PROXY_IP is False, always returns REMOTE_ADDR. When True (behind
    trusted Caddy reverse proxy), prefers proxy-overwritten X-Real-IP, else the
    rightmost valid hop in X-Forwarded-For, falling back to REMOTE_ADDR.
    """
    raw_remote = (request.META.get("REMOTE_ADDR") or "").strip()
    remote_addr = _parse_valid_ip(raw_remote) or (raw_remote or "unknown")[:45]
    if not getattr(settings, "TRUST_PROXY_IP", False):
        return remote_addr

    x_real_ip = _parse_valid_ip(request.META.get("HTTP_X_REAL_IP", ""))
    if x_real_ip:
        return x_real_ip

    xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if xff:
        for hop in reversed(xff.split(",")):
            parsed = _parse_valid_ip(hop)
            if parsed:
                return parsed

    return remote_addr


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
