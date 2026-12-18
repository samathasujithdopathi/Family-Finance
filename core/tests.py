import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from .models import HouseholdMembership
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
