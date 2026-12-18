from django.core.management.base import BaseCommand
from django.db import transaction

from core.crypto import rotate_secret
from core.models import UserTOTPDevice


class Command(BaseCommand):
    help = (
        "Re-encrypt TOTP secrets under the primary DJANGO_FIELD_ENCRYPTION_KEY "
        "(first comma-separated key)."
    )

    def handle(self, *args, **options):
        rotated = 0
        unchanged = 0
        with transaction.atomic():
            for device in UserTOTPDevice.objects.select_for_update().order_by("pk"):
                updated, did_rotate = rotate_secret(device.encrypted_secret)
                if did_rotate:
                    device.encrypted_secret = updated
                    device.save(update_fields=["encrypted_secret"])
                    rotated += 1
                else:
                    unchanged += 1
        self.stdout.write(
            self.style.SUCCESS(
                f"Key rotation complete: {rotated} re-encrypted, "
                f"{unchanged} already on primary key."
            )
        )
