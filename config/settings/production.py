import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F403

DEBUG = False
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = True
SECURE_REDIRECT_EXEMPT = [r"^health(?:/ready)?/$"]
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_HSTS_SECONDS = int(os.getenv("SECURE_HSTS_SECONDS", "31536000"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
TRUST_PROXY_IP = True
ENABLE_DJANGO_ADMIN = False
ENFORCE_MANDATORY_MFA = True

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage",
    },
}

_RAW_ALLOWED_HOSTS = os.getenv("DJANGO_ALLOWED_HOSTS", "")
ALLOWED_HOSTS = [host.strip() for host in _RAW_ALLOWED_HOSTS.split(",") if host.strip()]

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.getenv("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

_PLACEHOLDER_MARKERS = (
    "replace-with",
    "placeholder",
    "changeme",
    "dev-only",
)


def _is_placeholder(value: str) -> bool:
    lowered = value.strip().lower()
    return any(marker in lowered for marker in _PLACEHOLDER_MARKERS)


def _is_build_collectstatic() -> bool:
    return (
        len(sys.argv) >= 2
        and Path(sys.argv[0]).name == "manage.py"
        and sys.argv[1] == "collectstatic"
    )


def _validate_production_configuration() -> None:
    if _is_build_collectstatic():
        return

    errors: list[str] = []

    secret_key = (SECRET_KEY or "").strip()  # noqa: F405
    if len(secret_key) < 32 or _is_placeholder(secret_key):
        errors.append(
            "DJANGO_SECRET_KEY must be at least 32 characters and not a placeholder."
        )

    if not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS:
        errors.append(
            "DJANGO_ALLOWED_HOSTS must list explicit hostnames in production "
            "(empty or '*' is forbidden)."
        )

    if not CSRF_TRUSTED_ORIGINS or any(
        not origin.startswith("https://") for origin in CSRF_TRUSTED_ORIGINS
    ):
        errors.append(
            "DJANGO_CSRF_TRUSTED_ORIGINS must be non-empty and use https:// origins."
        )

    raw_fek = os.getenv("DJANGO_FIELD_ENCRYPTION_KEY", "").strip()
    fek_items = [item.strip() for item in raw_fek.split(",") if item.strip()]
    if (
        not fek_items
        or any(len(k) < 16 or _is_placeholder(k) for k in fek_items)
        or any(k == secret_key for k in fek_items)
    ):
        errors.append(
            "DJANGO_FIELD_ENCRYPTION_KEY must be set to dedicated non-placeholder "
            "key material (>= 16 chars) distinct from DJANGO_SECRET_KEY."
        )

    pg_password = (DATABASES["default"].get("PASSWORD") or "").strip()  # noqa: F405
    if (
        not pg_password
        or _is_placeholder(pg_password)
        or pg_password.lower() == "postgres"
    ):
        errors.append(
            "POSTGRES_PASSWORD must be set to a non-placeholder secret in production."
        )

    backup_passphrase = os.getenv("BACKUP_ENCRYPTION_PASSPHRASE", "").strip()
    if len(backup_passphrase) < 12 or _is_placeholder(backup_passphrase):
        errors.append(
            "BACKUP_ENCRYPTION_PASSPHRASE must be at least 12 characters and not a "
            "placeholder."
        )

    if errors:
        raise ImproperlyConfigured(
            "Production startup blocked (fail-closed): " + " ".join(errors)
        )


_validate_production_configuration()
