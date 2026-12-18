import base64
import binascii
import hashlib
import hmac
import os
import secrets
import struct
import time

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

FERNET_PREFIX = "fernet:v1:"
_HKDF_SALT = b"ffv-field-encryption-v1"
_HKDF_INFO = b"totp-fernet-key"


def is_fernet_token(token: str) -> bool:
    return (token or "").startswith(FERNET_PREFIX)


def _configured_key_items() -> list[str]:
    raw = (getattr(settings, "FIELD_ENCRYPTION_KEY", "") or "").strip()
    items = [part.strip() for part in raw.split(",") if part.strip()]
    if not items:
        raise ImproperlyConfigured(
            "DJANGO_FIELD_ENCRYPTION_KEY must be configured; "
            "falling back to DJANGO_SECRET_KEY is disabled."
        )
    return items


def _derive_fernet_for_material(secret_material: str) -> Fernet:
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_HKDF_SALT,
        info=_HKDF_INFO,
    )
    key_bytes = hkdf.derive(secret_material.encode("utf-8"))
    return Fernet(base64.urlsafe_b64encode(key_bytes))


def _get_fernets() -> list[Fernet]:
    return [_derive_fernet_for_material(item) for item in _configured_key_items()]


def _get_multifernet() -> MultiFernet:
    return MultiFernet(_get_fernets())


def encrypt_secret(plaintext: str) -> str:
    """Encrypt and authenticate a short secret using configured Fernet keys."""
    token = _get_multifernet().encrypt(plaintext.encode("utf-8")).decode("ascii")
    return f"{FERNET_PREFIX}{token}"


def decrypt_secret(token: str) -> str:
    """Verify and decrypt a Fernet-protected secret using configured keys only."""
    mf = _get_multifernet()
    if not token or not is_fernet_token(token):
        raise ValueError("Invalid or unmigrated encrypted secret token format.")
    raw_token = token[len(FERNET_PREFIX) :].encode("ascii")
    try:
        return mf.decrypt(raw_token).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Encrypted secret authentication failed.") from exc


def rotate_secret(token: str) -> tuple[str, bool]:
    """
    Re-encrypt an active Fernet token under the primary key if rotated.

    Returns (possibly_updated_token, was_rotated).
    """
    fernets = _get_fernets()
    if not token or not is_fernet_token(token):
        raise ValueError("Invalid encrypted secret token format.")
    raw_token = token[len(FERNET_PREFIX) :].encode("ascii")
    try:
        fernets[0].decrypt(raw_token)
        return token, False
    except InvalidToken:
        pass
    try:
        rotated = MultiFernet(fernets).rotate(raw_token).decode("ascii")
    except InvalidToken as exc:
        raise ValueError(
            "Unable to rotate secret; none of the configured keys match."
        ) from exc
    return f"{FERNET_PREFIX}{rotated}", True


def _derive_legacy_xor_keys(raw_material: str) -> tuple[bytes, bytes]:
    raw = raw_material.encode("utf-8")
    enc_key = hashlib.sha256(b"ffv-enc:" + raw).digest()
    mac_key = hashlib.sha256(b"ffv-mac:" + raw).digest()
    return enc_key, mac_key


def _legacy_xor_keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    blocks: list[bytes] = []
    counter = 0
    while sum(len(b) for b in blocks) < length:
        blocks.append(
            hashlib.sha256(enc_key + nonce + struct.pack(">I", counter)).digest()
        )
        counter += 1
    return b"".join(blocks)[:length]


def encrypt_legacy_xor_secret(plaintext: str, key_material: str) -> str:
    """Legacy XOR+HMAC secret encoder retained only for reversible migrations/tests."""
    enc_key, mac_key = _derive_legacy_xor_keys(key_material)
    nonce = os.urandom(16)
    data = plaintext.encode("utf-8")
    stream = _legacy_xor_keystream(enc_key, nonce, len(data))
    cipher = bytes(a ^ b for a, b in zip(data, stream))
    tag = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(nonce + tag + cipher).decode("ascii")


def decrypt_legacy_xor_secret(token: str, candidate_materials: list[str]) -> str:
    """Decrypt pre-B2 legacy XOR+HMAC tokens using explicit candidate keys."""
    try:
        raw = base64.urlsafe_b64decode(token.encode("ascii"))
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Invalid legacy encrypted secret encoding.") from exc
    if len(raw) < 48:
        raise ValueError("Invalid legacy encrypted secret length.")
    nonce, tag, cipher = raw[:16], raw[16:48], raw[48:]

    seen: set[str] = set()
    for material in candidate_materials:
        cand = (material or "").strip()
        if not cand or cand in seen:
            continue
        seen.add(cand)
        enc_key, mac_key = _derive_legacy_xor_keys(cand)
        expected_tag = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
        if hmac.compare_digest(tag, expected_tag):
            stream = _legacy_xor_keystream(enc_key, nonce, len(cipher))
            plain = bytes(a ^ b for a, b in zip(cipher, stream))
            return plain.decode("utf-8")

    raise ValueError(
        "Legacy secret authentication tag mismatch for all candidate keys."
    )


def generate_totp_secret() -> str:
    """Generate a 160-bit base32 TOTP shared secret."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii")


def compute_totp_code(
    secret: str, *, for_time: int | None = None, step: int = 30
) -> tuple[str, int]:
    """Compute 6-digit RFC 6238 TOTP code and time-step index."""
    counter = (int(time.time()) if for_time is None else int(for_time)) // step
    key = base64.b32decode(secret.upper().encode("ascii"), casefold=True)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (
        struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    ) % 1000000
    return f"{code_int:06d}", counter


def verify_totp_code(
    secret: str,
    code: str,
    *,
    for_time: int | None = None,
    window: int = 1,
    last_step: int | None = None,
) -> int | None:
    """
    Verify a 6-digit TOTP code with replay protection.

    Returns the matched time-step integer on success, or None on failure/replay.
    """
    cleaned = (code or "").strip().replace(" ", "")
    if not (len(cleaned) == 6 and cleaned.isdigit()):
        return None
    now = int(time.time()) if for_time is None else int(for_time)
    base_step = now // 30
    for offset in range(-window, window + 1):
        step_idx = base_step + offset
        if last_step is not None and step_idx <= last_step:
            continue
        expected, _ = compute_totp_code(secret, for_time=step_idx * 30)
        if hmac.compare_digest(cleaned, expected):
            return step_idx
    return None


def build_otpauth_uri(*, username: str, issuer: str, secret: str) -> str:
    from urllib.parse import quote

    label = quote(f"{issuer}:{username}")
    return (
        f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}"
        "&algorithm=SHA1&digits=6&period=30"
    )
