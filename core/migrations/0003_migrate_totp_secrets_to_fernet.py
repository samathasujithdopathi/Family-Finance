import os

from django.conf import settings
from django.db import migrations, transaction

from core.crypto import (
    decrypt_legacy_xor_secret,
    decrypt_secret,
    encrypt_legacy_xor_secret,
    encrypt_secret,
    is_fernet_token,
)


def _legacy_key_candidates() -> list[str]:
    candidates: list[str] = []
    for env_raw in (
        getattr(settings, "FIELD_ENCRYPTION_KEY", "") or "",
        os.getenv("DJANGO_LEGACY_FIELD_ENCRYPTION_KEY", ""),
    ):
        for part in env_raw.split(","):
            if part.strip():
                candidates.append(part.strip())
    if getattr(settings, "SECRET_KEY", ""):
        candidates.append(settings.SECRET_KEY)
    return candidates


def migrate_totp_secrets_to_fernet(apps, schema_editor):
    UserTOTPDevice = apps.get_model("core", "UserTOTPDevice")
    legacy_devices = [
        dev
        for dev in UserTOTPDevice.objects.order_by("pk")
        if not is_fernet_token(dev.encrypted_secret)
    ]
    if not legacy_devices:
        return

    candidates = _legacy_key_candidates()
    with transaction.atomic():
        for dev in legacy_devices:
            try:
                plaintext = decrypt_legacy_xor_secret(dev.encrypted_secret, candidates)
            except ValueError as exc:
                raise RuntimeError(
                    f"Cannot migrate UserTOTPDevice(pk={dev.pk}) to Fernet: {exc}. "
                    "Set DJANGO_LEGACY_FIELD_ENCRYPTION_KEY and retry without "
                    "deleting MFA devices."
                ) from exc
            dev.encrypted_secret = encrypt_secret(plaintext)
            dev.save(update_fields=["encrypted_secret"])


def reverse_totp_secrets_to_legacy(apps, schema_editor):
    UserTOTPDevice = apps.get_model("core", "UserTOTPDevice")
    fernet_devices = [
        dev
        for dev in UserTOTPDevice.objects.order_by("pk")
        if is_fernet_token(dev.encrypted_secret)
    ]
    if not fernet_devices:
        return

    raw_fek = (getattr(settings, "FIELD_ENCRYPTION_KEY", "") or "").strip()
    primary = next((p.strip() for p in raw_fek.split(",") if p.strip()), "")
    if not primary:
        raise RuntimeError(
            "Cannot reverse Fernet TOTP migration without FIELD_ENCRYPTION_KEY."
        )
    with transaction.atomic():
        for dev in fernet_devices:
            plaintext = decrypt_secret(dev.encrypted_secret)
            dev.encrypted_secret = encrypt_legacy_xor_secret(plaintext, primary)
            dev.save(update_fields=["encrypted_secret"])


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0002_loginattempt_usertotpdevice_totprecoverycode"),
    ]

    operations = [
        migrations.RunPython(
            migrate_totp_secrets_to_fernet,
            reverse_code=reverse_totp_secrets_to_legacy,
        ),
    ]
