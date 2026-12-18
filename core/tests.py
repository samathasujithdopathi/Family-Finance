import importlib
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from .crypto import (
    decrypt_secret,
    encrypt_legacy_xor_secret,
    encrypt_secret,
    is_fernet_token,
)
from .models import HouseholdMembership, TOTPRecoveryCode, UserTOTPDevice
from .security import get_client_ip
from .services import MembershipError, add_household_member, bootstrap_household


class HouseholdSecurityTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.owner = self.User.objects.create_user(
            username="owner",
            password="Test-Password-Strong-123",
        )

    def test_household_and_owner_membership_creation(self):
        household, membership = bootstrap_household(
            name="Primary Household",
            owner_user=self.owner,
        )

        self.assertEqual(household.name, "Primary Household")
        self.assertEqual(membership.role, HouseholdMembership.Role.OWNER)
        self.assertTrue(membership.is_active)

    def test_second_member_membership_creation(self):
        household, _ = bootstrap_household(
            name="Primary Household",
            owner_user=self.owner,
        )
        member = self.User.objects.create_user(
            username="member",
            password="Test-Password-Strong-456",
        )

        membership = add_household_member(
            actor=self.owner,
            household=household,
            member_user=member,
        )

        self.assertEqual(membership.role, HouseholdMembership.Role.MEMBER)
        self.assertEqual(membership.household, household)
        self.assertEqual(
            HouseholdMembership.objects.filter(
                household=household, is_active=True
            ).count(),
            2,
        )

    def test_duplicate_membership_is_rejected(self):
        household, _ = bootstrap_household(
            name="Primary Household",
            owner_user=self.owner,
        )

        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                HouseholdMembership.objects.create(
                    household=household,
                    user=self.owner,
                    role=HouseholdMembership.Role.MEMBER,
                )

    def test_maximum_two_active_members_is_enforced_by_service(self):
        household, _ = bootstrap_household(
            name="Primary Household",
            owner_user=self.owner,
        )
        first = self.User.objects.create_user(
            username="member1",
            password="Test-Password-Strong-456",
        )
        second = self.User.objects.create_user(
            username="member2",
            password="Test-Password-Strong-789",
        )
        add_household_member(actor=self.owner, household=household, member_user=first)

        with self.assertRaises(MembershipError):
            add_household_member(
                actor=self.owner, household=household, member_user=second
            )

        # PostgreSQL partial unique constraint blocks concurrent/direct ORM bypasses.
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                HouseholdMembership.objects.create(
                    household=household,
                    user=second,
                    role=HouseholdMembership.Role.MEMBER,
                    is_active=True,
                )

        # Role check constraint rejects arbitrary non-OWNER/MEMBER roles.
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                HouseholdMembership.objects.create(
                    household=household,
                    user=second,
                    role="ADMIN",
                    is_active=True,
                )

        # Inactive historical member preserves audit record while allowing replacement.
        m1 = HouseholdMembership.objects.get(household=household, user=first)
        m1.is_active = False
        m1.save(update_fields=["is_active"])
        m2 = add_household_member(
            actor=self.owner, household=household, member_user=second
        )
        self.assertTrue(m2.is_active)

    def test_inactive_member_is_denied_by_access_helper(self):
        household, membership = bootstrap_household(
            name="Primary Household",
            owner_user=self.owner,
        )
        membership.is_active = False
        membership.save(update_fields=["is_active"])

        from core.access import get_active_membership

        with self.assertRaises(PermissionDenied):
            get_active_membership(self.owner)

    def test_non_owner_cannot_add_member(self):
        household, _ = bootstrap_household(
            name="Primary Household",
            owner_user=self.owner,
        )
        member = self.User.objects.create_user(
            username="member",
            password="Test-Password-Strong-456",
        )
        add_household_member(actor=self.owner, household=household, member_user=member)
        outsider = self.User.objects.create_user(
            username="outsider",
            password="Test-Password-Strong-789",
        )

        with self.assertRaises(PermissionError):
            add_household_member(
                actor=member, household=household, member_user=outsider
            )


class ClientIpAndBackupCipherTests(SimpleTestCase):
    def test_get_client_ip_ignores_forged_headers_when_proxy_untrusted(self):
        factory = RequestFactory()
        req = factory.get(
            "/login/",
            REMOTE_ADDR="198.51.100.7",
            HTTP_X_REAL_IP="1.2.3.4",
            HTTP_X_FORWARDED_FOR="5.6.7.8, 9.10.11.12",
        )
        with override_settings(TRUST_PROXY_IP=False):
            self.assertEqual(get_client_ip(req), "198.51.100.7")

    def test_get_client_ip_uses_proxy_headers_safely_when_trusted(self):
        factory = RequestFactory()
        with override_settings(TRUST_PROXY_IP=True):
            req_real = factory.get(
                "/login/",
                REMOTE_ADDR="172.18.0.2",
                HTTP_X_REAL_IP="203.0.113.55",
                HTTP_X_FORWARDED_FOR="1.1.1.1, 203.0.113.55",
            )
            self.assertEqual(get_client_ip(req_real), "203.0.113.55")

            # Without X-Real-IP, uses rightmost valid hop (proxy-appended).
            req_xff = factory.get(
                "/login/",
                REMOTE_ADDR="172.18.0.2",
                HTTP_X_FORWARDED_FOR="8.8.8.8, garbage, [2001:db8::1]:44321",
            )
            self.assertEqual(get_client_ip(req_xff), "2001:db8::1")

    def test_backup_cipher_aead_roundtrip_and_tamper_detection(self):
        from scripts import backup_cipher

        payload = b"FFV-SYNTHETIC-BACKUP-" * 5000  # > 1 chunk (65536 bytes)
        with tempfile.TemporaryDirectory() as tmp:
            enc_path = Path(tmp) / "test.dump.enc"
            sha_path = Path(f"{enc_path}.sha256")
            env_ok = {"BACKUP_ENCRYPTION_PASSPHRASE": "Test-Backup-Passphrase-!99"}
            with mock.patch.dict(os.environ, env_ok):
                backup_cipher._encrypt_stream(io.BytesIO(payload), enc_path)
                self.assertTrue(enc_path.is_file())
                self.assertTrue(sha_path.is_file())

                out_buf = io.BytesIO()
                dec_len = backup_cipher._decrypt_stream(
                    enc_path, out_buf, verify_sha=True
                )
                self.assertEqual(dec_len, len(payload))
                self.assertEqual(out_buf.getvalue(), payload)

            # Wrong passphrase fails AEAD authentication.
            with mock.patch.dict(
                os.environ, {"BACKUP_ENCRYPTION_PASSPHRASE": "Wrong-Passphrase-!00"}
            ):
                with self.assertRaises(SystemExit) as wrong_ctx:
                    backup_cipher._decrypt_stream(
                        enc_path, io.BytesIO(), verify_sha=True
                    )
                self.assertIn("authentication failed", str(wrong_ctx.exception).lower())

            # SHA-256 mismatch is rejected.
            orig_bytes = enc_path.read_bytes()
            enc_path.write_bytes(orig_bytes[:-1] + bytes([orig_bytes[-1] ^ 0xFF]))
            with mock.patch.dict(os.environ, env_ok):
                with self.assertRaises(SystemExit) as sha_ctx:
                    backup_cipher._decrypt_stream(
                        enc_path, io.BytesIO(), verify_sha=True
                    )
                self.assertIn("checksum mismatch", str(sha_ctx.exception).lower())

                # Even with --skip-sha, AEAD tag rejects bit flip.
                with self.assertRaises(SystemExit) as aead_ctx:
                    backup_cipher._decrypt_stream(
                        enc_path, io.BytesIO(), verify_sha=False
                    )
                self.assertIn("authentication failed", str(aead_ctx.exception).lower())

                # Truncating stream before final chunk is rejected.
                hdr_sz = backup_cipher.HEADER_STRUCT.size
                enc_path.write_bytes(orig_bytes[: hdr_sz + 40])
                with self.assertRaises(SystemExit):
                    backup_cipher._decrypt_stream(
                        enc_path, io.BytesIO(), verify_sha=False
                    )

    def test_backup_cipher_stdio_streaming(self):
        script = Path(__file__).resolve().parent.parent / "scripts" / "backup_cipher.py"
        payload = b"FFV-STDIO-STREAM-" * 512
        env = {**os.environ, "BACKUP_ENCRYPTION_PASSPHRASE": "Stdio-Stream-Pass!99"}
        enc_proc = subprocess.run(
            [sys.executable, str(script), "encrypt", "--out", "-"],
            input=payload,
            capture_output=True,
            env=env,
            check=True,
        )
        ver_proc = subprocess.run(
            [sys.executable, str(script), "verify", "--in", "-", "--skip-sha"],
            input=enc_proc.stdout,
            capture_output=True,
            env=env,
            check=True,
        )
        self.assertIn(b"VERIFIED stdin", ver_proc.stdout)
        dec_proc = subprocess.run(
            [sys.executable, str(script), "decrypt", "--in", "-", "--skip-sha"],
            input=enc_proc.stdout,
            capture_output=True,
            env=env,
            check=True,
        )
        self.assertEqual(dec_proc.stdout, payload)


class FernetCryptoAndRotationTests(TestCase):
    @override_settings(
        FIELD_ENCRYPTION_KEY="dedicated-primary-key-32-bytes-ok",
        SECRET_KEY="unrelated-django-secret-key-value",
    )
    def test_fernet_roundtrip_and_no_secret_key_fallback(self):
        token = encrypt_secret("JBSWY3DPEHPK3PXP")
        self.assertTrue(is_fernet_token(token))
        self.assertEqual(decrypt_secret(token), "JBSWY3DPEHPK3PXP")

        # Tampering with token rejects decryption.
        bad_token = token[:-4] + ("AAAA" if token[-4:] != "AAAA" else "BBBB")
        with self.assertRaises(ValueError):
            decrypt_secret(bad_token)

        # Removing FIELD_ENCRYPTION_KEY fails closed without falling back to SECRET_KEY.
        with override_settings(FIELD_ENCRYPTION_KEY=""):
            with self.assertRaises(ImproperlyConfigured):
                encrypt_secret("JBSWY3DPEHPK3PXP")
            with self.assertRaises(ImproperlyConfigured):
                decrypt_secret(token)

    def test_legacy_xor_migration_preserves_devices_and_supports_rotation(self):
        User = get_user_model()
        owner = User.objects.create_user(
            username="b2_owner",
            password="Strong-Password-123",
        )
        member = User.objects.create_user(
            username="b2_member",
            password="Strong-Password-456",
        )
        old_fek = "legacy-explicit-fek-1234567890"
        old_secret = "legacy-django-secret-key-fallback"
        owner_secret = "JBSWY3DPEHPK3PXP"
        member_secret = "KRSXG5CTMVRXEZLU"

        owner_dev = UserTOTPDevice.objects.create(
            user=owner,
            encrypted_secret=encrypt_legacy_xor_secret(owner_secret, old_fek),
            is_confirmed=True,
        )
        rec = TOTPRecoveryCode.objects.create(
            device=owner_dev,
            code_hash="pbkdf2_sha256$1$hash",
        )
        member_dev = UserTOTPDevice.objects.create(
            user=member,
            encrypted_secret=encrypt_legacy_xor_secret(member_secret, old_secret),
            is_confirmed=True,
        )

        mig_mod = importlib.import_module(
            "core.migrations.0003_migrate_totp_secrets_to_fernet"
        )
        from django.apps import apps as django_apps

        with override_settings(FIELD_ENCRYPTION_KEY=old_fek, SECRET_KEY=old_secret):
            mig_mod.migrate_totp_secrets_to_fernet(django_apps, None)

        owner_dev.refresh_from_db()
        member_dev.refresh_from_db()
        self.assertTrue(owner_dev.is_confirmed)
        self.assertTrue(member_dev.is_confirmed)
        self.assertTrue(TOTPRecoveryCode.objects.filter(pk=rec.pk).exists())
        self.assertTrue(is_fernet_token(owner_dev.encrypted_secret))
        self.assertTrue(is_fernet_token(member_dev.encrypted_secret))

        # Changing SECRET_KEY no longer affects decrypted secrets after migration.
        with override_settings(
            FIELD_ENCRYPTION_KEY=old_fek,
            SECRET_KEY="completely-rotated-django-secret",
        ):
            self.assertEqual(decrypt_secret(owner_dev.encrypted_secret), owner_secret)
            self.assertEqual(decrypt_secret(member_dev.encrypted_secret), member_secret)

        # MultiFernet rotation: set new,old -> rotate -> remove old key.
        new_fek = "rotated-primary-fek-9876543210"
        with override_settings(FIELD_ENCRYPTION_KEY=f"{new_fek},{old_fek}"):
            self.assertEqual(decrypt_secret(owner_dev.encrypted_secret), owner_secret)
            out = io.StringIO()
            call_command("rotate_encryption_keys", stdout=out)
            self.assertIn("2 re-encrypted", out.getvalue())

            # Second run is idempotent.
            out2 = io.StringIO()
            call_command("rotate_encryption_keys", stdout=out2)
            self.assertIn("0 re-encrypted", out2.getvalue())

        owner_dev.refresh_from_db()
        member_dev.refresh_from_db()
        with override_settings(FIELD_ENCRYPTION_KEY=new_fek):
            self.assertEqual(decrypt_secret(owner_dev.encrypted_secret), owner_secret)
            self.assertEqual(decrypt_secret(member_dev.encrypted_secret), member_secret)
