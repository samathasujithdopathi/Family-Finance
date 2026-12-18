#!/usr/bin/env python3
"""
Cross-platform streaming authenticated backup encryption helper.

Uses PBKDF2-HMAC-SHA256 + chunked AES-256-GCM AEAD keyed strictly by
BACKUP_ENCRYPTION_PASSPHRASE (never Django SECRET_KEY or field encryption keys).
Never stages plaintext dumps or tarballs on disk.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import struct
import subprocess
import sys
from pathlib import Path
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

MAGIC = b"FFVENC1\x00"
HEADER_STRUCT = struct.Struct(">8s16sII8s")
RECORD_STRUCT = struct.Struct(">BI12s")
DEFAULT_ITERATIONS = 480_000
DEFAULT_CHUNK_SIZE = 65_536
MIN_ITERATIONS = 100_000


def _get_passphrase() -> bytes:
    raw = os.environ.get("BACKUP_ENCRYPTION_PASSPHRASE", "")
    if not raw.strip():
        raise SystemExit(
            "BACKUP_ENCRYPTION_PASSPHRASE environment variable is required."
        )
    return raw.encode("utf-8")


def _derive_key(passphrase: bytes, salt: bytes, iterations: int) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=iterations,
    )
    return kdf.derive(passphrase)


def _encrypt_to_fh(src: BinaryIO, dst: BinaryIO, chunk_size: int) -> str:
    passphrase = _get_passphrase()
    salt = os.urandom(16)
    iterations = DEFAULT_ITERATIONS
    key = _derive_key(passphrase, salt, iterations)
    aesgcm = AESGCM(key)

    sha256 = hashlib.sha256()
    header = HEADER_STRUCT.pack(MAGIC, salt, iterations, chunk_size, b"\x00" * 8)
    dst.write(header)
    sha256.update(header)

    idx = 0
    cur = src.read(chunk_size)
    while True:
        nxt = src.read(chunk_size)
        is_final = 1 if not nxt else 0
        nonce = os.urandom(12)
        aad = MAGIC + struct.pack(">QB", idx, is_final)
        ct = aesgcm.encrypt(nonce, cur, aad)
        rec_hdr = RECORD_STRUCT.pack(is_final, len(ct), nonce)
        dst.write(rec_hdr)
        dst.write(ct)
        sha256.update(rec_hdr)
        sha256.update(ct)
        if is_final:
            break
        cur = nxt
        idx += 1
    dst.flush()
    return sha256.hexdigest()


def _encrypt_stream(
    src: BinaryIO, out_path: Path, *, chunk_size: int = DEFAULT_CHUNK_SIZE
) -> str:
    if str(out_path) == "-":
        return _encrypt_to_fh(src, sys.stdout.buffer, chunk_size)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f"{out_path.name}.tmp.{os.getpid()}")

    try:
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as dst:
            digest = _encrypt_to_fh(src, dst, chunk_size)
            os.fsync(dst.fileno())
        if os.name == "posix":
            os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, out_path)
        if os.name == "posix":
            os.chmod(out_path, 0o600)
    except BaseException:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise

    sha_path = Path(f"{out_path}.sha256")
    sha_tmp = sha_path.with_name(f"{sha_path.name}.tmp.{os.getpid()}")
    try:
        fd = os.open(sha_tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="ascii", newline="\n") as sfh:
            sfh.write(f"{digest}  {out_path.name}\n")
        os.replace(sha_tmp, sha_path)
        if os.name == "posix":
            os.chmod(sha_path, 0o600)
    except BaseException:
        try:
            if sha_tmp.exists():
                sha_tmp.unlink()
        except OSError:
            pass
        raise
    return digest


def _verify_sha256_file(enc_path: Path) -> None:
    sha_path = Path(f"{enc_path}.sha256")
    if not sha_path.is_file():
        raise SystemExit(f"Missing integrity checksum file: {sha_path}")
    line = sha_path.read_text(encoding="ascii").strip()
    expected = line.split()[0].lower() if line else ""
    actual = hashlib.sha256()
    with enc_path.open("rb") as fh:
        while block := fh.read(DEFAULT_CHUNK_SIZE):
            actual.update(block)
    if actual.hexdigest().lower() != expected:
        raise SystemExit(f"SHA-256 checksum mismatch for {enc_path.name}.")


def _decrypt_fh(fh: BinaryIO, dst: BinaryIO | None) -> int:
    passphrase = _get_passphrase()
    total_bytes = 0
    hdr_bytes = fh.read(HEADER_STRUCT.size)
    if len(hdr_bytes) != HEADER_STRUCT.size:
        raise SystemExit("Corrupted backup header (truncated).")
    magic, salt, iterations, chunk_size, _ = HEADER_STRUCT.unpack(hdr_bytes)
    if magic != MAGIC:
        raise SystemExit("Unrecognized backup file magic header.")
    if iterations < MIN_ITERATIONS or chunk_size <= 0 or chunk_size > 16 * 1024 * 1024:
        raise SystemExit("Unsupported or unsafe backup header parameters.")

    key = _derive_key(passphrase, salt, iterations)
    aesgcm = AESGCM(key)
    idx = 0
    saw_final = False

    while True:
        rec_hdr = fh.read(RECORD_STRUCT.size)
        if not rec_hdr:
            break
        if len(rec_hdr) != RECORD_STRUCT.size:
            raise SystemExit("Corrupted backup chunk header.")
        is_final, ct_len, nonce = RECORD_STRUCT.unpack(rec_hdr)
        if is_final not in (0, 1) or ct_len < 16 or ct_len > chunk_size + 16:
            raise SystemExit("Invalid encrypted chunk framing.")
        ct = fh.read(ct_len)
        if len(ct) != ct_len:
            raise SystemExit("Truncated encrypted chunk payload.")

        aad = MAGIC + struct.pack(">QB", idx, is_final)
        try:
            plain = aesgcm.decrypt(nonce, ct, aad)
        except InvalidTag as exc:
            raise SystemExit(
                "Backup authentication failed (wrong passphrase or tampered data)."
            ) from exc

        if dst is not None:
            dst.write(plain)
        total_bytes += len(plain)
        idx += 1
        if is_final == 1:
            saw_final = True
            trailing = fh.read(1)
            if trailing:
                raise SystemExit("Unexpected trailing data after final chunk.")
            break

    if not saw_final:
        raise SystemExit("Truncated backup stream (missing final authenticated chunk).")

    if dst is not None:
        dst.flush()
    return total_bytes


def _decrypt_stream(
    enc_path: Path,
    dst: BinaryIO | None,
    *,
    verify_sha: bool = True,
    in_stream: BinaryIO | None = None,
) -> int:
    if str(enc_path) == "-":
        if verify_sha and in_stream is None:
            verify_sha = False
        src_stream = in_stream if in_stream is not None else sys.stdin.buffer
        return _decrypt_fh(src_stream, dst)

    if verify_sha:
        _verify_sha256_file(enc_path)
    with enc_path.open("rb") as fh:
        return _decrypt_fh(fh, dst)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Authenticated backup encryption tool")
    sub = parser.add_subparsers(dest="mode", required=True)

    enc_p = sub.add_parser("encrypt", help="Encrypt stdin to .enc file")
    enc_p.add_argument("--out", required=True, type=Path)

    enc_cmd_p = sub.add_parser(
        "encrypt-cmd", help="Run producer command and stream stdout directly into .enc"
    )
    enc_cmd_p.add_argument("--out", required=True, type=Path)
    enc_cmd_p.add_argument("cmd", nargs=argparse.REMAINDER)

    dec_p = sub.add_parser("decrypt", help="Verify and decrypt .enc file to stdout")
    dec_p.add_argument("--in", dest="in_path", required=True, type=Path)
    dec_p.add_argument("--skip-sha", action="store_true")

    dec_cmd_p = sub.add_parser(
        "decrypt-cmd", help="Verify and stream decrypted bytes into consumer stdin"
    )
    dec_cmd_p.add_argument("--in", dest="in_path", required=True, type=Path)
    dec_cmd_p.add_argument("--skip-sha", action="store_true")
    dec_cmd_p.add_argument("cmd", nargs=argparse.REMAINDER)

    ver_p = sub.add_parser("verify", help="Verify checksum and full AEAD decryption")
    ver_p.add_argument("--in", dest="in_path", required=True, type=Path)
    ver_p.add_argument("--skip-sha", action="store_true")

    args = parser.parse_args(argv)

    if args.mode == "encrypt":
        _encrypt_stream(sys.stdin.buffer, args.out)
        return 0

    if args.mode == "encrypt-cmd":
        cmd = (
            [c for c in args.cmd if c != "--"]
            if args.cmd and args.cmd[0] == "--"
            else args.cmd
        )
        if not cmd:
            raise SystemExit("Producer command required after --")
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
        assert proc.stdout is not None
        try:
            _encrypt_stream(proc.stdout, args.out)
        finally:
            proc.stdout.close()
        rc = proc.wait()
        if rc != 0:
            for artifact in (args.out, Path(f"{args.out}.sha256")):
                try:
                    if artifact.exists():
                        artifact.unlink()
                except OSError:
                    pass
            raise SystemExit(f"Producer command failed with exit code {rc}")
        return 0

    if args.mode == "decrypt":
        _decrypt_stream(args.in_path, sys.stdout.buffer, verify_sha=not args.skip_sha)
        return 0

    if args.mode == "decrypt-cmd":
        cmd = (
            [c for c in args.cmd if c != "--"]
            if args.cmd and args.cmd[0] == "--"
            else args.cmd
        )
        if not cmd:
            raise SystemExit("Consumer command required after --")
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        assert proc.stdin is not None
        try:
            _decrypt_stream(args.in_path, proc.stdin, verify_sha=not args.skip_sha)
        except BaseException:
            proc.kill()
            proc.wait()
            raise
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass
        rc = proc.wait()
        if rc != 0:
            raise SystemExit(f"Consumer command failed with exit code {rc}")
        return 0

    if args.mode == "verify":
        nbytes = _decrypt_stream(args.in_path, None, verify_sha=not args.skip_sha)
        label = "stdin" if str(args.in_path) == "-" else args.in_path.name
        print(f"VERIFIED {label} ({nbytes} plaintext bytes)")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
