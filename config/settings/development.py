from .base import *  # noqa: F403

DEBUG = True
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False

# Local development convenience only; production enforces fail-closed env checks
# and core.crypto never falls back to DJANGO_SECRET_KEY.
if not FIELD_ENCRYPTION_KEY:  # noqa: F405
    FIELD_ENCRYPTION_KEY = "dev-only-insecure-field-encryption-key-replace-in-prod"
