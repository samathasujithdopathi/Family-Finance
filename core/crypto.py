import base64
import hashlib
import hmac
import os
import secrets
import struct
import time

from django.conf import settings


def _derive_encryption_keys() -> tuple[bytes, bytes]:
    raw = (getattr(settings, "FIELD_ENCRYPTION_KEY", "") or settings.SECRET_KEY).encode(
        "utf-8"
    )
    enc_key = hashlib.sha256(b"ffv-enc:" + raw).digest()
    mac_key = hashlib.sha256(b"ffv-mac:" + raw).digest()
    return enc_key, mac_key


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    blocks: list[bytes] = []
    counter = 0
    while sum(len(b) for b in blocks) < length:
        blocks.append(
            hashlib.sha256(enc_key + nonce + struct.pack(">I", counter)).digest()
        )
        counter += 1
    return b"".join(blocks)[:length]


def encrypt_secret(plaintext: str) -> str:
    """Encrypt and MAC-authenticate a short secret at rest using app key material."""
    enc_key, mac_key = _derive_encryption_keys()
    nonce = os.urandom(16)
    data = plaintext.encode("utf-8")
    stream = _keystream(enc_key, nonce, len(data))
    cipher = bytes(a ^ b for a, b in zip(data, stream))
    tag = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(nonce + tag + cipher).decode("ascii")


def decrypt_secret(token: str) -> str:
    """Verify MAC and decrypt a stored secret."""
    enc_key, mac_key = _derive_encryption_keys()
    raw = base64.urlsafe_b64decode(token.encode("ascii"))
    if len(raw) < 48:
        raise ValueError("Invalid encrypted secret token.")
    nonce, tag, cipher = raw[:16], raw[16:48], raw[48:]
    expected_tag = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        raise ValueError("Secret authentication tag mismatch.")
    stream = _keystream(enc_key, nonce, len(cipher))
    plain = bytes(a ^ b for a, b in zip(cipher, stream))
    return plain.decode("utf-8")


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
